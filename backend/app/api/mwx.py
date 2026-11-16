"""Image proxy for enabled MWX providers only, with source-bound signed URLs."""
import asyncio
import logging
from typing import Annotated

import httpx
from fastapi import APIRouter, HTTPException, Query
from jose import JWTError, jwt
from sqlalchemy import select

from app.core.config import get_settings
from app.database.session import async_session
from app.models.models import SourceTitleMapping, Title
from app.services.content_moderation import public_title_clause
from app.services.chapter_providers import chapter_provider_registry, is_mwx_provider
from app.services.image_proxy import ImagePolicy, image_budget, image_response
from app.services.mwx_transport import MAX_IMAGE_BYTES, normalize_public_url

router = APIRouter()
# Process-wide ceiling on third-party image traffic. The fetch itself is async
# now, so this no longer queues behind the thread pool -- but decoding each
# image still runs there (mwx_transport._validated_body), which is why
# app/main.py sizes that pool above this number.
_image_slots = asyncio.Semaphore(get_settings().MWX_IMAGE_CONCURRENCY)
logger = logging.getLogger(__name__)

# These two routes keep buffering rather than streaming, unlike every other
# image this site relays. Eighteen scraped third-party hosts is a different
# trust question from MangaDex's own CDN or this site's own bridge: the body
# is re-decoded with Pillow and the served Content-Type comes from the
# decoder, so a source cannot make this origin hand a browser a document it
# labelled as an image. That costs one image of memory per slot, which is
# what MWX_IMAGE_CONCURRENCY exists to bound. Only the transfer differs --
# the budget, the response headers and the error vocabulary are shared.
#
# max_bytes is stated here for the record and enforced by fetch_public_async
# against the same constant; the streaming path is the one that reads it off
# the policy.
_IMAGE_POLICY = ImagePolicy(
    name="mwx-page", max_bytes=MAX_IMAGE_BYTES, cache_control="private, max-age=300"
)
_COVER_POLICY = ImagePolicy(
    name="mwx-cover", max_bytes=MAX_IMAGE_BYTES, cache_control="public, max-age=3600"
)


def _image_budget(provider):
    """Per-source first, process-wide second -- the order is the point.

    The other way round, a task queued behind a popular source's own limit sat
    on a process-wide slot while it waited, so one busy source could hold every
    slot and no other source got served at all.
    """
    return image_budget(provider.limits.image_slots, _image_slots)


async def _fetch_image(provider, url: str, chapter: str):
    """Retry a transient CDN failure before returning a broken reader page."""
    for attempt in range(2):
        try:
            # Acquired inside the loop: holding two ceilings across the backoff
            # would queue for the source that needs them most while doing nothing.
            async with _image_budget(provider):
                return await provider.fetch_image(url, chapter)
        except httpx.HTTPError as exc:
            retryable = not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code in {
                408, 425, 429, 500, 502, 503, 504,
            }
            if attempt or not retryable:
                raise
            await asyncio.sleep(0.25)


@router.get("/images/{token}")
async def mwx_image(token: str):
    try:
        if len(token) > 8192:
            raise ValueError("Token too long")
        data = jwt.decode(token, get_settings().SECRET_KEY, algorithms=["HS256"], audience="mwx-image",
                          options={"require_exp": True, "require_aud": True})
        provider = chapter_provider_registry.get(data["source"])
        if not is_mwx_provider(provider):
            raise ValueError("Not an enabled MWX provider")
        url, chapter = data["url"], data["chapter"]
        if not isinstance(url, str) or not isinstance(chapter, str):
            raise ValueError("Invalid page URL")
    except (JWTError, ValueError, KeyError, TypeError, LookupError):
        raise HTTPException(404, "Page link is invalid or expired")
    try:
        # No budget taken here: _fetch_image takes it per attempt, and an
        # asyncio.Semaphore is not re-entrant, so holding one here as well
        # would halve capacity and undo the ordering above.
        content, _, media_type = await _fetch_image(provider, url, chapter)
    except (httpx.HTTPError, ValueError, OSError) as exc:
        logger.warning("MWX image proxy failed for source=%s host=%s", provider.key,
                       httpx.URL(url).host, exc_info=True)
        raise HTTPException(502, "Source image is unavailable") from exc
    return image_response(content, media_type, _IMAGE_POLICY)


def _registered_mwx(source_key: str):
    """The provider behind a stored mapping, or None if it is no longer built."""
    try:
        provider = chapter_provider_registry.get(source_key)
    except LookupError:
        return None
    return provider if is_mwx_provider(provider) else None


@router.get("/covers/{title_id}")
async def mwx_cover(
    title_id: int,
    source: Annotated[str | None, Query()] = None,
):
    return await mwx_cover_response(
        title_id, require_public=True, source_key=source,
    )


async def mwx_cover_response(
    title_id: int, *, require_public: bool, source_key: str | None = None,
):
    """Proxy one title's cover from whichever mwx source still has it.

    No `Depends(get_db)`: that session would be held across `fetch_cover`
    below, and a cold catalogue page asks for about thirty covers at once, so
    ordinary browsing -- not an outage -- would be enough to empty the request
    pool while every one of those connections sat idle waiting on a CDN.
    """
    async with async_session() as db:
        filters = [
            SourceTitleMapping.title_id == title_id,
            SourceTitleMapping.source_key.like("mwx-%"),
        ]
        if require_public:
            filters.append(public_title_clause())
        if source_key is not None:
            filters.append(SourceTitleMapping.source_key == source_key)
        mappings = (await db.execute(select(
            SourceTitleMapping.source_key,
            SourceTitleMapping.metadata_snapshot,
            SourceTitleMapping.source_title_id,
        ).join(Title, Title.id == SourceTitleMapping.title_id).where(
            *filters,
        # Which sibling wins the pick below is a visible decision, so it is
        # made by an ordering rather than by whatever order the database
        # happened to return rows in.
        ).order_by(SourceTitleMapping.id))).all()
    mapping = next(
        (row for row in mappings
         # A row whose source this build no longer registers must not win the
         # pick: the failure below answers 404, nginx holds that for ten
         # minutes, and a sibling mwx source with a perfectly good cover would
         # be hidden behind it for every visitor.
         if (row.metadata_snapshot or {}).get("cover_image") and _registered_mwx(row.source_key)),
        None,
    )
    if mapping is None:
        raise HTTPException(404, "Cover is unavailable")
    try:
        provider = chapter_provider_registry.get(mapping.source_key)
        if not is_mwx_provider(provider):
            raise ValueError("Not an enabled MWX provider")
        cover_url = normalize_public_url(mapping.metadata_snapshot["cover_image"],
                                         provider.cover_hosts)
    except (ValueError, KeyError, LookupError) as exc:
        # A host this source is not known to serve covers from is a verdict, not
        # an outage, and 502 is not cacheable: the catalogue would ask the
        # backend for the same rejected row on every single page view. 404 is
        # held for ten minutes by nginx/includes/app.conf, so a source that
        # moves its cover CDN costs six requests an hour, not one per visitor.
        logger.warning("MWX cover rejected for source=%s title_id=%s", mapping.source_key, title_id)
        raise HTTPException(404, "Cover is unavailable") from exc
    try:
        # Covers are CDN traffic like pages are, and a cold catalogue page asks
        # for about thirty at once. Taken after the host verdict, so a rejected
        # row never occupies a slot the readers are queueing for.
        async with _image_budget(provider):
            content, _, media_type = await provider.fetch_cover(cover_url, mapping.source_title_id)
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code not in (404, 410):
            raise HTTPException(502, "Source cover is unavailable") from exc
        # The source dropped this cover. Permanent like a rejected host, and
        # answered the same way for the same reason: as a 502 it would send
        # every visitor of this catalogue page back through the image budget to
        # be told 404 again, because only the 404 is the one nginx can hold.
        logger.warning("MWX cover is gone upstream for source=%s title_id=%s",
                       mapping.source_key, title_id)
        raise HTTPException(404, "Cover is unavailable") from exc
    except (httpx.HTTPError, ValueError, OSError, KeyError, LookupError) as exc:
        raise HTTPException(502, "Source cover is unavailable") from exc
    return image_response(content, media_type, _COVER_POLICY)
