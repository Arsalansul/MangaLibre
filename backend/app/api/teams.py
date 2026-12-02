"""Everything a translation team does on this site.

Two audiences share the router: the public team page, which anyone may read, and
the team's own upload area, which only its members may touch. The split is the
`require_team_member` dependency and nothing else.

Uploaded chapters are ordinary `source_key='local'` releases, so nothing here
teaches the reader, the source picker or read progress that some chapters are
ours -- the `local` provider does all of that, and this module only feeds it.
"""
from __future__ import annotations

from app.services.content_moderation import apply_automatic_moderation, public_title_clause

import hashlib
import io
import re
import uuid
from datetime import datetime, timezone
from pathlib import PurePosixPath

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from PIL import Image, UnidentifiedImageError
from sqlalchemy import delete as sql_delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

import httpx

from app.core.config import Settings, get_settings
from app.core.team_auth import get_team_by_slug, require_team_member
from app.database.session import get_db, release_connection
from app.models.models import (
    LOCAL_TITLE_PREFIX,
    ChapterPage,
    Genre,
    LogicalChapter,
    SourceRelease,
    SourceTitleMapping,
    Team,
    TeamLink,
    Title,
    is_local_title,
)
from app.schemas.schemas import (
    ChapterPagePublic,
    ExternalTitleCandidate,
    ExternalTitleDraft,
    ExternalTitleLookupResponse,
    PageOrderRequest,
    TeamLinkInput,
    TeamLinkPublic,
    TeamListResponse,
    TeamPublic,
    TeamReleaseListResponse,
    TeamReleaseResponse,
    TeamReleaseUpdate,
    TeamTitleCreate,
    TeamTitleNames,
    TeamUpdate,
    TitleListResponse,
    TitleResponse,
)
from app.services.chapter_providers.local import SOURCE_KEY
from app.services.genres import resolve_genre_id
from app.services.storage import LocalDiskStorage, StorageBackend, absolute_media_url, get_storage
from app.services.title_metadata import ShikimoriCatalogue
from app.services.upload_service import (
    UploadRejected,
    record_chapter_pages,
    storage_key,
    store_chapter_pages,
)

# Imported rather than reimplemented: the loose-image route has to apply exactly
# the same rules as the archive route, and two copies of image validation would
# drift the moment one of them is fixed.
from app.services.upload_service import _inspect  # noqa: PLC2701

router = APIRouter()

TITLE_LOAD_OPTIONS = (selectinload(Title.genres), selectinload(Title.authors))
_AVATAR_KINDS = ("avatar", "banner")
_MAX_TEAM_IMAGE_BYTES = 5 * 1024 * 1024
_IMAGE_SUFFIXES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
# Mirrors the pattern the page-bytes router will accept back.
STORED_IMAGE_FILENAME = re.compile(r"^[0-9a-f]{16}\.(jpg|png|webp|gif)$")


# ─── stats ───

async def _team_stats(db: AsyncSession, team_ids: list[int]) -> dict[int, tuple[int, int]]:
    """Titles and chapters a team has uploaded, counted over its releases."""
    if not team_ids:
        return {}
    rows = (await db.execute(
        select(
            SourceRelease.team_id,
            func.count(func.distinct(LogicalChapter.title_id)),
            func.count(SourceRelease.id),
        )
        .join(LogicalChapter, LogicalChapter.id == SourceRelease.logical_chapter_id)
        .where(SourceRelease.team_id.in_(team_ids))
        .group_by(SourceRelease.team_id)
    )).all()
    return {team_id: (titles, chapters) for team_id, titles, chapters in rows}


def _team_public(team: Team, stats: tuple[int, int], storage: StorageBackend) -> TeamPublic:
    titles_count, chapters_count = stats
    return TeamPublic(
        id=team.id,
        slug=team.slug,
        name=team.name,
        description=team.description or "",
        avatar_url=_absolute_image_url(storage, team.avatar_url),
        banner_url=_absolute_image_url(storage, team.banner_url),
        is_verified=team.is_verified,
        links=[TeamLinkPublic.model_validate(link) for link in team.links],
        titles_count=titles_count,
        chapters_count=chapters_count,
    )


async def _team_response(db: AsyncSession, team: Team, storage: StorageBackend) -> TeamPublic:
    # Re-read rather than trust the instance in hand: a write may have replaced
    # the link rows the caller loaded before it.
    fresh = await db.scalar(
        select(Team).where(Team.id == team.id).options(selectinload(Team.links))
    )
    stats = await _team_stats(db, [team.id])
    return _team_public(fresh or team, stats.get(team.id, (0, 0)), storage)


# ─── public ───

@router.get("", response_model=TeamListResponse)
@router.get("/", response_model=TeamListResponse, include_in_schema=False)
async def list_teams(
    page: int = Query(1, ge=1),
    per_page: int = Query(24, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    total = await db.scalar(select(func.count(Team.id))) or 0
    teams = (await db.scalars(
        select(Team)
        .options(selectinload(Team.links))
        # Verified teams first: the list is a directory, and the ones the site
        # vouches for are the ones a reader is looking for.
        .order_by(Team.is_verified.desc(), Team.name)
        .offset((page - 1) * per_page)
        .limit(per_page)
    )).all()
    stats = await _team_stats(db, [team.id for team in teams])
    return TeamListResponse(
        total=total,
        items=[_team_public(team, stats.get(team.id, (0, 0)), storage) for team in teams],
    )


@router.get("/{slug}", response_model=TeamPublic)
async def get_team(
    team: Team = Depends(get_team_by_slug),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    return await _team_response(db, team, storage)


@router.get("/{slug}/titles", response_model=TitleListResponse)
async def list_team_titles(
    page: int = Query(1, ge=1),
    per_page: int = Query(24, ge=1, le=100),
    team: Team = Depends(get_team_by_slug),
    db: AsyncSession = Depends(get_db),
):
    """The titles this team has uploaded to, newest contribution first."""
    contributed = (
        select(
            LogicalChapter.title_id.label("title_id"),
            func.max(SourceRelease.id).label("latest_release_id"),
        )
        .join(SourceRelease, SourceRelease.logical_chapter_id == LogicalChapter.id)
        .join(Title, Title.id == LogicalChapter.title_id)
        .where(SourceRelease.team_id == team.id)
        .where(public_title_clause())
        .group_by(LogicalChapter.title_id)
        .subquery()
    )
    total = await db.scalar(select(func.count()).select_from(contributed)) or 0
    titles = (await db.scalars(
        select(Title)
        .join(contributed, contributed.c.title_id == Title.id)
        .where(public_title_clause())
        .options(*TITLE_LOAD_OPTIONS)
        .order_by(contributed.c.latest_release_id.desc())
        .offset((page - 1) * per_page)
        .limit(per_page)
    )).all()
    return TitleListResponse(total=total, items=list(titles))


# ─── team profile ───

@router.patch("/{slug}", response_model=TeamPublic)
async def update_team(
    payload: TeamUpdate,
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    if payload.name is not None:
        team.name = payload.name.strip()
    if payload.description is not None:
        team.description = payload.description.strip()
    await db.commit()
    return await _team_response(db, team, storage)


@router.put("/{slug}/links", response_model=list[TeamLinkPublic])
async def replace_team_links(
    payload: list[TeamLinkInput],
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
):
    """The editor hands back the final list, so the whole set is replaced."""
    if len(payload) > 20:
        raise HTTPException(status_code=400, detail="Слишком много ссылок")
    await db.execute(sql_delete(TeamLink).where(TeamLink.team_id == team.id))
    links = [
        TeamLink(team_id=team.id, kind=item.kind, url=item.url, label=item.label, position=position)
        for position, item in enumerate(payload)
    ]
    db.add_all(links)
    await db.commit()
    return [TeamLinkPublic.model_validate(link) for link in links]


def _team_image_url(
    storage: StorageBackend,
    team_id: int,
    kind: str,
    key: str,
    filename: str,
) -> str:
    """What gets written to the row. Local disk serves these back through the API.

    The path is stored without an origin on purpose: the domain is configuration,
    and moving the site to one must not mean rewriting every row. S3 hands out an
    absolute URL of its own, and that is stored as it comes.

    The storage protocol's `public_url` only knows how to address a page row, so
    a team image cannot go through it on the local backend.
    """
    if isinstance(storage, LocalDiskStorage):
        return f"/api/uploads/teams/{team_id}/{kind}/{filename}"
    return storage.public_url(key, content_hash=filename.split(".")[0], page_id=0)


def _absolute_image_url(storage: StorageBackend, stored: str | None) -> str | None:
    """The storage helper, with the request's backend rather than the global one."""
    return absolute_media_url(stored, storage)


def team_image_key(team_id: int, kind: str, filename: str) -> str:
    return f"teams/{team_id}/{kind}-{filename}"


def _inspect_stored_image(data: bytes) -> tuple[str, str]:
    """Content type and content-addressed filename, or a 400 explaining why not."""
    if not data:
        raise HTTPException(status_code=400, detail="Файл пуст")
    if len(data) > _MAX_TEAM_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="Изображение больше 5 МБ")
    try:
        with Image.open(io.BytesIO(data)) as image:
            image_format = (image.format or "").upper()
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise HTTPException(status_code=400, detail="Не удалось прочитать изображение") from exc
    content_type = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif"}.get(image_format)
    if content_type is None:
        raise HTTPException(status_code=400, detail="Неподдерживаемый формат изображения")
    return content_type, f"{hashlib.sha256(data).hexdigest()[:16]}{_IMAGE_SUFFIXES[content_type]}"


async def _store_team_image(
    db: AsyncSession,
    storage: StorageBackend,
    team: Team,
    kind: str,
    file: UploadFile,
) -> str:
    data = await file.read()
    content_type, filename = _inspect_stored_image(data)
    key = team_image_key(team.id, kind, filename)
    await storage.put(key, data, content_type)

    previous = _previous_image_key(team, kind)
    setattr(team, f"{kind}_url", _team_image_url(storage, team.id, kind, key, filename))
    await db.commit()
    if previous and previous != key:
        # After the commit: a replaced image nobody points at any more is worth
        # reclaiming, but not at the risk of deleting the one still in the row.
        # The commit also hands the pooled connection back, so this one needs
        # no `release_connection` -- true of every `storage.delete` in this
        # file, and only because each sits after a commit. Move one above its
        # commit and it starts holding a slot across the bucket.
        await storage.delete([previous])
    return _absolute_image_url(storage, getattr(team, f"{kind}_url")) or ""


def _previous_image_key(team: Team, kind: str) -> str | None:
    current = getattr(team, f"{kind}_url") or ""
    filename = current.rsplit("/", 1)[-1]
    if not STORED_IMAGE_FILENAME.match(filename):
        return None
    return team_image_key(team.id, kind, filename)


@router.post("/{slug}/avatar")
async def upload_team_avatar(
    file: UploadFile = File(...),
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    return {"avatar_url": await _store_team_image(db, storage, team, "avatar", file)}


@router.post("/{slug}/banner")
async def upload_team_banner(
    file: UploadFile = File(...),
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    return {"banner_url": await _store_team_image(db, storage, team, "banner", file)}


# ─── titles the catalogue does not carry ───

def title_cover_key(title_id: int, filename: str) -> str:
    return f"titles/{title_id}/cover-{filename}"


def _title_cover_url(storage: StorageBackend, title_id: int, key: str, filename: str) -> str:
    """Site-relative on disk, absolute on S3 -- the same split team avatars use."""
    if isinstance(storage, LocalDiskStorage):
        return f"/api/uploads/titles/{title_id}/cover/{filename}"
    return storage.public_url(key, content_hash=filename.split(".")[0], page_id=0)


def _require_verified(team: Team) -> None:
    """What the verified mark actually buys.

    Any member team may upload chapters, because a chapter hangs off a title the
    catalogue already vouches for and a bad one is one release to delete. A new
    title is a different thing: it is a catalogue entry every reader sees, it is
    what duplicates are made of, and nothing reviews it before it appears. Until
    there is a moderation queue, the mark is the gate instead.
    """
    if not team.is_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Заводить новые тайтлы могут только проверенные команды. Напишите администратору.",
        )


def _catalogue(settings: Settings) -> ShikimoriCatalogue:
    return ShikimoriCatalogue(
        settings.SHIKIMORI_BASE_URL,
        user_agent=settings.SHIKIMORI_USER_AGENT,
        timeout=settings.SHIKIMORI_TIMEOUT_SECONDS,
    )


_CATALOGUE_UNREACHABLE = (
    "Справочник не отвечает. "
    "Попробуйте ещё раз или заполните поля вручную"
)


@router.get("/{slug}/titles/lookup", response_model=ExternalTitleLookupResponse)
async def lookup_external_titles(
    q: str = Query(..., min_length=2, max_length=200),
    team: Team = Depends(require_team_member),
    settings: Settings = Depends(get_settings),
):
    """Names an outside metadata catalogue knows, for a title ours does not."""
    _require_verified(team)
    catalogue = _catalogue(settings)
    try:
        candidates = await catalogue.search(q.strip())
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=_CATALOGUE_UNREACHABLE) from exc
    finally:
        await catalogue.aclose()
    return ExternalTitleLookupResponse(items=[
        ExternalTitleCandidate(
            source=catalogue.key,
            source_id=candidate.source_id,
            name=candidate.name,
            original_name=candidate.original_name,
            type=candidate.type,
            year=candidate.year,
            cover_url=candidate.cover_url,
        )
        for candidate in candidates
    ])


@router.get("/{slug}/titles/lookup/{source_id}", response_model=ExternalTitleDraft)
async def external_title_draft(
    source_id: str,
    team: Team = Depends(require_team_member),
    settings: Settings = Depends(get_settings),
):
    """Everything the catalogue knows, as a form the team is about to correct."""
    _require_verified(team)
    catalogue = _catalogue(settings)
    try:
        metadata = await catalogue.fetch(source_id)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=_CATALOGUE_UNREACHABLE) from exc
    finally:
        await catalogue.aclose()
    if metadata is None:
        raise HTTPException(
            status_code=404,
            detail="Справочник не знает этого тайтла",
        )
    return ExternalTitleDraft(
        source=catalogue.key,
        source_id=metadata.source_id,
        title=metadata.title,
        localized_titles=metadata.localized_titles,
        alt_titles=metadata.alt_titles,
        description=metadata.description,
        type=metadata.type,
        status=metadata.status,
        year=metadata.year,
        genres=metadata.genres,
        cover_url=metadata.cover_url,
    )


async def _mirror_cover(
    db: AsyncSession,
    storage: StorageBackend,
    settings: Settings,
    title: Title,
    cover_url: str,
) -> None:
    """Copy the catalogue's cover into our own storage, or leave the title bare.

    A failure here does not fail the request: the team has just filled in a form
    by hand and losing that over a slow image would be the wrong trade. The
    cover can be uploaded afterwards.
    """
    catalogue = _catalogue(settings)
    try:
        downloaded = await catalogue.download_cover(cover_url)
    except httpx.HTTPError:
        downloaded = None
    finally:
        await catalogue.aclose()
    if downloaded is None:
        return
    data, _ = downloaded
    try:
        content_type, filename = _inspect_stored_image(data)
    except HTTPException:
        return
    key = title_cover_key(title.id, filename)
    await storage.put(key, data, content_type)
    title.cover_image = _title_cover_url(storage, title.id, key, filename)
    await db.commit()


@router.post("/{slug}/titles", response_model=TitleResponse, status_code=status.HTTP_201_CREATED)
async def create_team_title(
    payload: TeamTitleCreate,
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
    settings: Settings = Depends(get_settings),
):
    """A catalogue entry for a work MangaDex has never carried.

    The row is a Title like any other -- the reader, the source picker and the
    filters cannot tell the difference -- and the only thing marking it out is
    the synthetic id it carries instead of a MangaDex one. See LOCAL_TITLE_PREFIX.
    """
    _require_verified(team)

    if payload.source and payload.source_id:
        existing = await db.scalar(
            select(SourceTitleMapping.title_id).where(
                SourceTitleMapping.source_key == payload.source,
                SourceTitleMapping.source_title_id == payload.source_id,
            )
        )
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Этот тайтл уже есть на сайте (id {existing})",
            )

    # Resolved before the Title exists. Appending to `title.genres` on a row that
    # has already been flushed makes SQLAlchemy load the collection first, and a
    # lazy load on an async session raises rather than waits.
    # A label outside the catalogue vocabulary is dropped rather than added
    # to it: the filter lists a fixed set, and one team must not extend it.
    # A list, not a generator: `await` would make a generator expression an
    # async one, which dict.fromkeys cannot read.
    resolved = [
        await resolve_genre_id(db, name)
        for name in dict.fromkeys(genre.strip() for genre in payload.genres if genre.strip())
    ]
    genres = [
        await db.get(Genre, genre_id)
        for genre_id in dict.fromkeys(gid for gid in resolved if gid is not None)
    ]

    title = Title(
        mangadex_id=f"{LOCAL_TITLE_PREFIX}{uuid.uuid4().hex}",
        title=payload.title.strip(),
        localized_titles={code: name.strip() for code, name in payload.localized_titles.items() if name.strip()},
        alt_titles=[name.strip() for name in payload.alt_titles if name.strip()],
        description=payload.description.strip(),
        type=payload.type,
        status=payload.status,
        year=payload.year,
        content_rating="suggestive" if payload.is_adult else "safe",
        is_adult=payload.is_adult,
        available_chapter_languages=[],
        chapter_counts_by_language={},
        genres=genres,
    )
    apply_automatic_moderation(title, genre_names=[genre.name for genre in genres])
    db.add(title)
    await db.flush()

    if payload.source and payload.source_id:
        db.add(SourceTitleMapping(
            title_id=title.id,
            source_key=payload.source,
            source_title_id=payload.source_id,
            confirmed=True,
        ))

    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Этот тайтл уже есть на сайте",
        ) from exc

    if payload.cover_url:
        # Load-bearing that the commit above is the last thing to touch the
        # database: `_mirror_cover` downloads somebody else's image and then
        # uploads it, and a query added between here and there would hold a
        # pooled connection for both. Pinned by a test rather than left to
        # whoever edits this next.
        await _mirror_cover(db, storage, settings, title, payload.cover_url)

    return await _title_response(db, title.id)


@router.post("/{slug}/titles/{title_id}/cover", response_model=TitleResponse)
async def upload_title_cover(
    title_id: int,
    file: UploadFile = File(...),
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    """Only for titles a team brought in.

    A MangaDex title's cover comes from MangaDex and stays there: replacing it
    here would be one team deciding what the whole catalogue shows for a work
    they do not own.
    """
    _require_verified(team)
    title = await db.get(Title, title_id)
    if title is None or not is_local_title(title.mangadex_id):
        raise HTTPException(status_code=404, detail="Тайтл не найден")

    data = await file.read()
    content_type, filename = _inspect_stored_image(data)
    key = title_cover_key(title.id, filename)
    # Nothing is pending here, so this publishes nothing; it only ends the
    # transaction the lookup above opened, before the bucket gets the bytes.
    await release_connection(db)
    await storage.put(key, data, content_type)
    previous = _previous_cover_key(title)
    title.cover_image = _title_cover_url(storage, title.id, key, filename)
    await db.commit()
    if previous and previous != key:
        await storage.delete([previous])
    return await _title_response(db, title.id)


async def _title_the_team_translates(db: AsyncSession, team: Team, title_id: int) -> Title:
    """A title is the team's to describe once the team's chapters are on it.

    The same relation `list_team_titles` publishes as this team's titles. A
    title outside it answers 404 rather than 403, because whether some other
    team uploads to it is not ours to confirm.
    """
    hosted = await db.scalar(
        select(SourceRelease.id)
        .join(LogicalChapter, LogicalChapter.id == SourceRelease.logical_chapter_id)
        .where(SourceRelease.team_id == team.id, LogicalChapter.title_id == title_id)
        .limit(1)
    )
    title = (
        await db.scalar(
            select(Title)
            .where(Title.id == title_id)
            .options(selectinload(Title.genres))
        )
        if hosted is not None
        else None
    )
    if title is None:
        raise HTTPException(status_code=404, detail="Тайтл не найден")
    return title


@router.patch("/{slug}/titles/{title_id}/names", response_model=TitleResponse)
async def add_title_names(
    title_id: int,
    payload: TeamTitleNames,
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
):
    """Give a title a name in a language the catalogue never gave it.

    MangaDex carries a great many works under a romaji name and nothing else,
    and a title with no Russian name cannot be found by a reader searching in
    Russian -- which is every reader here, and it is also how the title reads
    everywhere on the site. The team translating it knows the Russian name;
    this is where they write it down. The search column follows by trigger.

    Adding only. A name already on the row is left exactly as it is: one team
    must not be able to rename a work for the whole catalogue, and nothing here
    records who wrote which name, so there is no undo but this rule.
    """
    _require_verified(team)
    title = await _title_the_team_translates(db, team, title_id)

    localized = dict(title.localized_titles or {})
    taken = sorted(code for code in payload.localized_titles if (localized.get(code) or "").strip())
    if taken:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="У тайтла уже есть название на этом языке: " + ", ".join(taken),
        )
    localized.update(payload.localized_titles)

    # Every name the title already answers to, so that adding one it has is a
    # no-op rather than a duplicate row in the search column.
    known = {(title.title or "").casefold()}
    known.update(name.casefold() for name in localized.values())
    known.update(name.casefold() for name in (title.alt_titles or []))
    added: list[str] = []
    for name in payload.alt_titles:
        if name.casefold() in known:
            continue
        known.add(name.casefold())
        added.append(name)

    if not payload.localized_titles and not added:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Нечего добавлять: эти названия у тайтла уже есть.",
        )

    title.localized_titles = localized
    title.alt_titles = [*(title.alt_titles or []), *added]
    apply_automatic_moderation(title, genre_names=[genre.name for genre in title.genres])
    await db.commit()
    return await _title_response(db, title.id)


def _previous_cover_key(title: Title) -> str | None:
    filename = (title.cover_image or "").rsplit("/", 1)[-1]
    if not STORED_IMAGE_FILENAME.match(filename):
        return None
    return title_cover_key(title.id, filename)


async def _title_response(db: AsyncSession, title_id: int) -> TitleResponse:
    """Re-read with the relationships the response serializes."""
    fresh = await db.scalar(
        select(Title).where(Title.id == title_id).options(*TITLE_LOAD_OPTIONS)
    )
    return TitleResponse.model_validate(fresh)


async def _refresh_local_chapter_counts(db: AsyncSession, title: Title) -> None:
    """Keep a title only we carry from reading as having no chapters.

    The catalogue's "at least N chapters" filter counts from
    `chapter_counts_by_language`, which the MangaDex sync writes and nothing
    else does, so a title whose only chapters are a team's own would count zero
    and drop out of the default listing. Recomputed for local titles only:
    doing it for a MangaDex title would replace what the sync knows about
    hundreds of chapters with our handful.
    """
    if not is_local_title(title.mangadex_id):
        return
    rows = (await db.execute(
        select(SourceRelease.language, func.count(func.distinct(LogicalChapter.chapter_number)))
        .join(LogicalChapter, LogicalChapter.id == SourceRelease.logical_chapter_id)
        .where(
            LogicalChapter.title_id == title.id,
            SourceRelease.source_key == SOURCE_KEY,
            SourceRelease.is_available.is_(True),
        )
        .group_by(SourceRelease.language)
    )).all()
    counts = {language: count for language, count in rows}
    title.chapter_counts_by_language = counts
    title.available_chapter_languages = sorted(counts)
    title.chapter_count_hint = max(counts.values(), default=0) or None


# ─── uploads ───

def _release_response(release: SourceRelease, logical: LogicalChapter, title: Title) -> TeamReleaseResponse:
    return TeamReleaseResponse(
        release_id=release.id,
        title_id=title.id,
        title_name=title.title,
        title_cover=title.cover_image,
        chapter_number=logical.chapter_number,
        volume_number=logical.volume_number or None,
        name=release.name,
        language=release.language,
        pages_count=release.pages_count,
        is_available=release.is_available,
        created_at=release.created_at,
        updated_at=release.updated_at,
    )


async def _load_release(db: AsyncSession, team: Team, release_id: int) -> tuple[SourceRelease, LogicalChapter, Title]:
    """A release another team owns is 404 -- confirming it exists is not ours to do."""
    row = (await db.execute(
        select(SourceRelease, LogicalChapter, Title)
        .join(LogicalChapter, LogicalChapter.id == SourceRelease.logical_chapter_id)
        .join(Title, Title.id == LogicalChapter.title_id)
        .where(SourceRelease.id == release_id, SourceRelease.team_id == team.id)
    )).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Глава не найдена")
    return row


async def _logical_chapter_for(db: AsyncSession, title_id: int, chapter_number: str) -> LogicalChapter:
    """The chapter a release hangs off, created on first use.

    Never carries a volume from an upload. The volume lives on the logical
    chapter, which every source shares, so a team setting it would relabel the
    same chapter for readers of MangaDex too -- and there is no volume-specific
    logical chapter to move a release to, because the identity is the chapter
    number alone. Whichever catalogue source knows the volume fills it in; the
    team screens only ever read it back.
    """
    logical = await db.scalar(
        select(LogicalChapter).where(
            LogicalChapter.title_id == title_id,
            LogicalChapter.chapter_number == chapter_number,
        )
    )
    if logical is None:
        logical = LogicalChapter(title_id=title_id, chapter_number=chapter_number, volume_number="")
        db.add(logical)
        await db.flush()
    return logical


@router.get("/{slug}/uploads", response_model=TeamReleaseListResponse)
async def list_team_uploads(
    title_id: int | None = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(30, ge=1, le=100),
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
):
    query = (
        select(SourceRelease, LogicalChapter, Title)
        .join(LogicalChapter, LogicalChapter.id == SourceRelease.logical_chapter_id)
        .join(Title, Title.id == LogicalChapter.title_id)
        .where(SourceRelease.team_id == team.id)
    )
    count_query = (
        select(func.count(SourceRelease.id))
        .join(LogicalChapter, LogicalChapter.id == SourceRelease.logical_chapter_id)
        .where(SourceRelease.team_id == team.id)
    )
    if title_id is not None:
        query = query.where(LogicalChapter.title_id == title_id)
        count_query = count_query.where(LogicalChapter.title_id == title_id)

    total = await db.scalar(count_query) or 0
    rows = (await db.execute(
        query.order_by(SourceRelease.id.desc()).offset((page - 1) * per_page).limit(per_page)
    )).all()
    return TeamReleaseListResponse(
        total=total,
        items=[_release_response(release, logical, title) for release, logical, title in rows],
    )


@router.post("/{slug}/uploads", status_code=status.HTTP_201_CREATED)
async def upload_chapter(
    file: UploadFile = File(...),
    title_id: int = Form(...),
    chapter_number: str = Form(..., min_length=1, max_length=32),
    language: str = Form(..., pattern="^(ru|en|ja|ko|zh)$"),
    name: str | None = Form(None, max_length=200),
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
    settings: Settings = Depends(get_settings),
):
    title = await db.get(Title, title_id)
    if title is None:
        raise HTTPException(status_code=404, detail="Тайтл не найден")

    # Whether the title exists is the only question worth a pooled connection
    # before the bucket gets the archive. Everything else this route writes is
    # cheap, and none of it can be published until the pages are stored.
    await release_connection(db)

    # The external id doubles as the bucket prefix. It has to: no release row
    # exists yet, so there is no id to key the objects on -- which is the whole
    # reason the bytes can be written outside a transaction. Using one value
    # for both also means a path in the bucket maps back to a row by eye.
    prefix = uuid.uuid4().hex
    try:
        stored = await store_chapter_pages(
            await file.read(), prefix, storage=storage, settings=settings
        )
    except UploadRejected as exc:
        # No rollback, and that is the point: nothing has been written to the
        # database at all, so a rejected archive can no longer leave even a
        # rolled-back logical chapter behind it.
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        logical = await _logical_chapter_for(db, title_id, chapter_number.strip())
        release = SourceRelease(
            logical_chapter_id=logical.id,
            source_key=SOURCE_KEY,
            source_chapter_id=prefix,
            language=language,
            # The credit the reader sees under the chapter. The local provider
            # passes this field through untouched, so it has to be right at
            # upload time.
            translator=team.name,
            name=(name or "").strip() or None,
            team_id=team.id,
            published_at=datetime.now(timezone.utc),
            is_available=True,
        )
        db.add(release)
        await db.flush()
        await _ensure_local_mapping(db, title_id)
        pages = await record_chapter_pages(db, release, stored)
        await _refresh_local_chapter_counts(db, title)
        await db.commit()
    except IntegrityError as exc:
        # Nothing held a lock while the archive went to the bucket, so in that
        # window somebody else can have taken this chapter number, or an admin
        # merge can have taken the title away. Before the split the loser of
        # that race blocked on the index for the length of the winner's upload
        # and then got a 500; now it finds out at once.
        await db.rollback()
        # The rows lost, so the bytes are garbage. The session is idle here,
        # so this holds no connection either.
        await storage.delete([page.storage_key for page in stored])
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Эта глава уже загружена, обновите страницу",
        ) from exc

    return {"release_id": release.id, "pages_count": len(pages)}


async def _ensure_local_mapping(db: AsyncSession, title_id: int) -> None:
    """The provider finds a title through this row, so the first upload creates it."""
    existing = await db.scalar(
        select(SourceTitleMapping.id).where(
            SourceTitleMapping.title_id == title_id,
            SourceTitleMapping.source_key == SOURCE_KEY,
        )
    )
    if existing is None:
        db.add(SourceTitleMapping(
            title_id=title_id,
            source_key=SOURCE_KEY,
            source_title_id=str(title_id),
            confirmed=True,
        ))
        await db.flush()


@router.patch("/{slug}/uploads/{release_id}", response_model=TeamReleaseResponse)
async def update_release(
    release_id: int,
    payload: TeamReleaseUpdate,
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
):
    release, logical, title = await _load_release(db, team, release_id)

    if payload.chapter_number is not None and payload.chapter_number.strip() != logical.chapter_number:
        # The logical chapter is the identity every source shares, so a renumber
        # moves the release to another one. The old one stays: other sources may
        # still hang off it, and read progress is recorded against it.
        logical = await _logical_chapter_for(db, title.id, payload.chapter_number.strip())
        release.logical_chapter_id = logical.id
    if payload.name is not None:
        release.name = payload.name.strip() or None
    if payload.language is not None:
        release.language = payload.language
    if payload.is_available is not None:
        release.is_available = payload.is_available

    await db.flush()
    await _refresh_local_chapter_counts(db, title)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Такая глава уже загружена") from exc
    await db.refresh(release)
    await db.refresh(logical)
    return _release_response(release, logical, title)


@router.delete("/{slug}/uploads/{release_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_release(
    release_id: int,
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    release, _, title = await _load_release(db, team, release_id)
    keys = list(await db.scalars(
        select(ChapterPage.storage_key).where(ChapterPage.release_id == release.id)
    ))
    await db.delete(release)
    await db.flush()
    await _refresh_local_chapter_counts(db, title)
    await db.commit()
    # Objects go after the rows: the other order can leave rows serving pages
    # that no longer exist, which is worse than bytes nobody points at. It also
    # means no connection is held across the bucket, since the commit above
    # gave it back.
    if keys:
        await storage.delete(keys)
    return None


# ─── pages ───

def _pages_response(pages: list[ChapterPage], storage: StorageBackend) -> list[ChapterPagePublic]:
    return [
        ChapterPagePublic(
            id=page.id,
            position=page.position,
            url=storage.public_url(page.storage_key, content_hash=page.content_hash, page_id=page.id),
            width=page.width,
            height=page.height,
        )
        for page in sorted(pages, key=lambda page: page.position)
    ]


async def _release_pages(db: AsyncSession, release_id: int) -> list[ChapterPage]:
    return list(await db.scalars(
        select(ChapterPage).where(ChapterPage.release_id == release_id).order_by(ChapterPage.position)
    ))


async def _repack(db: AsyncSession, release: SourceRelease, ordered: list[ChapterPage]) -> None:
    """Renumber 0..n-1 without tripping the (release_id, position) constraint.

    Positions are parked out of the way first: assigning them in place would
    collide with a row that still holds the number being handed out.
    """
    for offset, page in enumerate(ordered):
        page.position = -1 - offset
    await db.flush()
    for position, page in enumerate(ordered):
        page.position = position
    # The reader's progress bar counts against pages_count, so it moves with them.
    release.pages_count = len(ordered)
    await db.flush()


@router.get("/{slug}/uploads/{release_id}/pages", response_model=list[ChapterPagePublic])
async def list_release_pages(
    release_id: int,
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    release, _, _ = await _load_release(db, team, release_id)
    return _pages_response(await _release_pages(db, release.id), storage)


@router.post("/{slug}/uploads/{release_id}/pages", response_model=list[ChapterPagePublic])
async def add_release_pages(
    release_id: int,
    files: list[UploadFile] = File(...),
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
    settings: Settings = Depends(get_settings),
):
    """Loose images, appended after the last page -- the fix for a missing page."""
    release, _, _ = await _load_release(db, team, release_id)
    existing = await _release_pages(db, release.id)
    if len(existing) + len(files) > settings.MAX_UPLOAD_PAGES:
        raise HTTPException(
            status_code=400,
            detail=f"В главе не может быть больше {settings.MAX_UPLOAD_PAGES} страниц",
        )

    # Before the loop, not inside it: the puts are one per file and each is a
    # round trip to the bucket, so this is the longest a route in this file
    # holds a connection short of `upload_chapter`.
    #
    # The cost is that the window between reading the positions above and
    # inserting at them below is now as long as the upload, so two appends to
    # the same release can collide on (release_id, position) -- which is why
    # the commit below answers 409 instead of dying. A SELECT takes no lock, so
    # the collision was already possible; this only makes it likelier.
    await release_connection(db)

    added: list[ChapterPage] = []
    position = len(existing)
    for upload in files:
        data = await upload.read()
        if len(data) > settings.MAX_UPLOAD_PAGE_BYTES:
            raise HTTPException(
                status_code=400,
                detail=f"Страница больше {settings.MAX_UPLOAD_PAGE_BYTES // (1024 * 1024)} МБ",
            )
        filename = upload.filename or f"page-{position}"
        if PurePosixPath(filename).suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
            raise HTTPException(status_code=400, detail=f"«{filename}» — не изображение поддерживаемого формата")
        try:
            content_type, width, height = _inspect(filename, data)
        except UploadRejected as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        content_hash = hashlib.sha256(data).hexdigest()
        # The release's own id, so every page of a chapter uploaded before
        # the prefix change stays under the one prefix it started with.
        key = storage_key(str(release.id), position, content_hash, filename)
        await storage.put(key, data, content_type)
        added.append(ChapterPage(
            release_id=release.id,
            position=position,
            storage_key=key,
            content_hash=content_hash,
            content_type=content_type,
            byte_size=len(data),
            width=width,
            height=height,
        ))
        position += 1

    db.add_all(added)
    release.pages_count = len(existing) + len(added)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Страницы главы изменились, откройте её заново",
        ) from exc
    return _pages_response(existing + added, storage)


@router.patch("/{slug}/uploads/{release_id}/pages/order", response_model=list[ChapterPagePublic])
async def reorder_release_pages(
    release_id: int,
    payload: PageOrderRequest,
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    release, _, _ = await _load_release(db, team, release_id)
    pages = {page.id: page for page in await _release_pages(db, release.id)}
    if sorted(payload.page_ids) != sorted(pages):
        # A partial order would silently drop or duplicate pages; the client
        # already holds the whole list, so it sends the whole list.
        raise HTTPException(status_code=400, detail="Нужно передать все страницы главы ровно один раз")

    ordered = [pages[page_id] for page_id in payload.page_ids]
    await _repack(db, release, ordered)
    await db.commit()
    return _pages_response(ordered, storage)


@router.delete("/{slug}/uploads/{release_id}/pages/{page_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_release_page(
    release_id: int,
    page_id: int,
    team: Team = Depends(require_team_member),
    db: AsyncSession = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
):
    release, _, _ = await _load_release(db, team, release_id)
    pages = await _release_pages(db, release.id)
    removed = next((page for page in pages if page.id == page_id), None)
    if removed is None:
        raise HTTPException(status_code=404, detail="Страница не найдена")

    key = removed.storage_key
    await db.delete(removed)
    await _repack(db, release, [page for page in pages if page.id != page_id])
    await db.commit()
    await storage.delete([key])
    return None
