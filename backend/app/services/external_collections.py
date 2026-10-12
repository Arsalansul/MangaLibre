"""Import editorial collections owned by the MangaLibre system account."""

from __future__ import annotations

import asyncio
import re
import secrets
from html import unescape
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Awaitable, Callable, Iterable
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.models import (
    Collection, CollectionItem, SourceTitleMapping, Title, TitleNameKey, User,
)
from app.services.collection_service import MAX_ITEMS_PER_COLLECTION, make_slug
from app.services.title_match import is_weak_name, normalized_name

OWNER_USERNAME = "MangaLibre"
OWNER_EMAIL = "collections@mangalibre.invalid"
REMANGA_API = "https://api.remanga.org"
REMANGA_SITE = "https://remanga.org"
MANGADEX_API = "https://api.mangadex.org"
MANGADEX_SITE = "https://mangadex.org"
MANGADEX_LIST_RE = re.compile(r"(?:^|/list/)([0-9a-f]{8}-[0-9a-f-]{27,})", re.I)
MANGABUFF_SITE = "https://mangabuff.ru"
MANGABUFF_COLLECTION_PATH_RE = re.compile(r"/collections/([0-9]+)/*$")
MANGABUFF_BULK_REQUEST_INTERVAL = 1.5
MANGABUFF_RETRY_ATTEMPTS = 5
MANGABUFF_DEFAULT_RETRY_AFTER = 60.0


@dataclass(slots=True)
class ImportResult:
    source_key: str
    source_collection_id: str
    name: str
    collection_id: int | None
    imported: int
    missing: int
    ambiguous: int
    skipped: str | None = None


MangaBuffProgress = Callable[[int, int, ImportResult | None], Awaitable[None] | None]


async def ensure_mangalibre_owner(db: AsyncSession) -> User:
    owner = (await db.execute(select(User).where(User.username == OWNER_USERNAME))).scalar_one_or_none()
    if owner is not None:
        if not owner.profile_is_public:
            owner.profile_is_public = True
        return owner
    owner = User(
        username=OWNER_USERNAME,
        email=OWNER_EMAIL,
        # Deliberately not a bcrypt hash: this identity cannot authenticate.
        hashed_password=f"!system:{secrets.token_hex(24)}",
        profile_is_public=True,
        profile_show_activity=False,
        profile_show_library=False,
        profile_show_ratings=False,
    )
    db.add(owner)
    await db.flush()
    return owner


async def _replace_collection(
    db: AsyncSession, *, source_key: str, source_collection_id: str,
    source_url: str, name: str, description: str, title_ids: list[int],
) -> Collection:
    owner = await ensure_mangalibre_owner(db)
    collection = (await db.execute(select(Collection).where(
        Collection.source_key == source_key,
        Collection.source_collection_id == source_collection_id,
    ))).scalar_one_or_none()
    if collection is None:
        collection = Collection(
            owner_id=owner.id,
            slug=make_slug(name),
            name=name[:120],
            description=(description or "")[:4000],
            visibility="public",
            source_key=source_key,
            source_collection_id=source_collection_id,
            source_url=source_url,
            synced_at=datetime.now(timezone.utc),
        )
        db.add(collection)
        await db.flush()
    collection.owner_id = owner.id
    collection.name = name[:120]
    collection.description = (description or "")[:4000]
    collection.visibility = "public"
    collection.source_url = source_url
    collection.synced_at = datetime.now(timezone.utc)
    await db.execute(delete(CollectionItem).where(CollectionItem.collection_id == collection.id))
    await db.flush()
    for position, title_id in enumerate(title_ids[:MAX_ITEMS_PER_COLLECTION]):
        db.add(CollectionItem(collection_id=collection.id, title_id=title_id, position=position))
    await db.commit()
    return collection


async def _match_remanga_titles(db: AsyncSession, cards: Iterable[dict]) -> tuple[list[int], int, int]:
    prepared: list[tuple[dict, set[str]]] = []
    all_keys: set[str] = set()
    for card in cards:
        names = [card.get("main_name"), card.get("secondary_name")]
        names.extend(part.strip() for part in (card.get("another_name") or "").split("/") if part.strip())
        keys = {normalized_name(name) for name in names if isinstance(name, str) and normalized_name(name)}
        prepared.append((card, keys))
        all_keys.update(keys)
    rows = (await db.execute(select(TitleNameKey.name_key, TitleNameKey.title_id).where(
        TitleNameKey.name_key.in_(all_keys)
    ))).all() if all_keys else []
    by_key: dict[str, set[int]] = {}
    for key, title_id in rows:
        by_key.setdefault(key, set()).add(title_id)

    resolved: list[int] = []
    missing = ambiguous = 0
    used: set[int] = set()
    for card, keys in prepared:
        votes: Counter[int] = Counter()
        for key in keys:
            weight = 1 if is_weak_name(key) else 2
            votes.update({title_id: weight for title_id in by_key.get(key, ())})
        if not votes:
            missing += 1
            continue
        best = votes.most_common()
        top_score = best[0][1]
        candidates = [title_id for title_id, score in best if score == top_score]
        if len(candidates) > 1 and card.get("issue_year"):
            years = dict((await db.execute(select(Title.id, Title.year).where(Title.id.in_(candidates)))).all())
            candidates = [title_id for title_id in candidates if years.get(title_id) == card["issue_year"]]
        if len(candidates) != 1:
            ambiguous += 1
            continue
        if candidates[0] not in used:
            used.add(candidates[0])
            resolved.append(candidates[0])
    return resolved, missing, ambiguous


async def import_remanga_collections(
    db: AsyncSession, *, client: httpx.AsyncClient | None = None,
    max_pages: int | None = None,
) -> list[ImportResult]:
    own_client = client is None
    client = client or httpx.AsyncClient(base_url=REMANGA_API, timeout=30, headers={"Accept": "application/json"})
    results: list[ImportResult] = []
    try:
        page = 1
        while True:
            response = await client.get("/api/v2/titles/collections/", params={"page": page})
            response.raise_for_status()
            payload = response.json()
            for summary in payload.get("results") or []:
                source_id = str(summary.get("id"))
                detail_response = await client.get(f"/api/v2/titles/collections/{source_id}/")
                detail_response.raise_for_status()
                data = detail_response.json()
                cards = data.get("titles") or []
                if not data.get("is_published", False):
                    continue
                title_ids, missing, ambiguous = await _match_remanga_titles(db, cards)
                if not title_ids:
                    results.append(ImportResult("remanga", source_id, data.get("name") or source_id,
                                                None, 0, missing, ambiguous, "no local titles matched"))
                    continue
                collection = await _replace_collection(
                    db, source_key="remanga", source_collection_id=source_id,
                    source_url=f"{REMANGA_SITE}/collections/{source_id}",
                    name=data.get("name") or f"ReManga {source_id}",
                    description=data.get("description") or "", title_ids=title_ids,
                )
                results.append(ImportResult("remanga", source_id, collection.name, collection.id,
                                            min(len(title_ids), MAX_ITEMS_PER_COLLECTION), missing, ambiguous))
            if not payload.get("next") or (max_pages is not None and page >= max_pages):
                break
            page = int(payload["next"])
    finally:
        if own_client:
            await client.aclose()
    return results


def mangadex_list_id(value: str) -> str:
    match = MANGADEX_LIST_RE.search(value.strip())
    if not match:
        raise ValueError("Expected a MangaDex public list URL or UUID")
    return match.group(1).lower()


async def import_mangadex_list(
    db: AsyncSession, value: str, *, client: httpx.AsyncClient | None = None,
) -> ImportResult:
    list_id = mangadex_list_id(value)
    own_client = client is None
    client = client or httpx.AsyncClient(base_url=MANGADEX_API, timeout=30, headers={"Accept": "application/json"})
    try:
        response = await client.get(f"/list/{list_id}")
        response.raise_for_status()
        data = response.json().get("data") or {}
    finally:
        if own_client:
            await client.aclose()
    attributes = data.get("attributes") or {}
    if attributes.get("visibility") != "public":
        raise ValueError("MangaDex list is not public")
    manga_ids = [item.get("id") for item in data.get("relationships") or [] if item.get("type") == "manga"]
    local = dict((await db.execute(select(Title.mangadex_id, Title.id).where(
        Title.mangadex_id.in_(manga_ids)
    ))).all()) if manga_ids else {}
    title_ids = [local[manga_id] for manga_id in manga_ids if manga_id in local]
    name = attributes.get("name") or f"MangaDex {list_id}"
    if not title_ids:
        return ImportResult("mangadex-list", list_id, name, None, 0, len(manga_ids), 0,
                            "no local titles matched")
    collection = await _replace_collection(
        db, source_key="mangadex-list", source_collection_id=list_id,
        source_url=f"{MANGADEX_SITE}/list/{list_id}", name=name,
        description="Публичная подборка MangaDex", title_ids=title_ids,
    )
    return ImportResult("mangadex-list", list_id, collection.name, collection.id,
                        min(len(title_ids), MAX_ITEMS_PER_COLLECTION), len(manga_ids) - len(title_ids), 0)


def mangabuff_collection_id(value: str) -> str:
    parts = urlsplit(value.strip())
    if parts.scheme not in {"http", "https"} or (parts.hostname or "").lower() not in {
        "mangabuff.ru", "www.mangabuff.ru", "wss2.mangabuff.ru",
    }:
        raise ValueError("Expected a MangaBuff collection URL")
    match = MANGABUFF_COLLECTION_PATH_RE.fullmatch(parts.path)
    if not match:
        raise ValueError("Expected a MangaBuff collection URL")
    return match.group(1)


def _html_text(value: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", value)).split())


def _tag_text(document: str, tag: str) -> str:
    match = re.search(fr"<{tag}\b[^>]*>(.*?)</{tag}>", document, re.I | re.S)
    return _html_text(match.group(1)) if match else ""


def _meta_content(document: str, key: str) -> str:
    for tag in re.findall(r"<meta\b[^>]*>", document, re.I):
        attributes = {
            name.lower(): unescape(value)
            for name, _quote, value in re.findall(
                r"([:\w-]+)\s*=\s*([\"'])(.*?)\2", tag, re.I | re.S
            )
        }
        if attributes.get("name", "").lower() == key or attributes.get("property", "").lower() == key:
            return attributes.get("content", "").strip()
    return ""


def _mangabuff_cards(document: str) -> list[tuple[str, str]]:
    cards: dict[str, str] = {}
    for match in re.finditer(
        r'<a\b[^>]*href=(["\'])(.*?)\1[^>]*>(.*?)</a>', document, re.I | re.S
    ):
        url = urljoin(MANGABUFF_SITE, unescape(match.group(2)))
        parts = urlsplit(url)
        if parts.hostname not in {"mangabuff.ru", "www.mangabuff.ru", "wss2.mangabuff.ru"}:
            continue
        if not re.fullmatch(r"/manga/[^/]+", parts.path):
            continue
        if parts.path in {"/manga/top"}:
            continue
        canonical = f"{MANGABUFF_SITE}{parts.path}"
        name = _html_text(match.group(3))
        if canonical not in cards or (not cards[canonical] and name):
            cards[canonical] = name
    return list(cards.items())


def _mangabuff_collection_ids(document: str) -> list[str]:
    ids: list[str] = []
    seen: set[str] = set()
    for match in re.finditer(r'href=(["\'])(.*?)\1', document, re.I | re.S):
        parts = urlsplit(urljoin(MANGABUFF_SITE, unescape(match.group(2))))
        if (parts.hostname or "").lower() not in {
            "mangabuff.ru", "www.mangabuff.ru", "wss2.mangabuff.ru",
        }:
            continue
        collection = MANGABUFF_COLLECTION_PATH_RE.fullmatch(parts.path)
        if collection and collection.group(1) not in seen:
            seen.add(collection.group(1))
            ids.append(collection.group(1))
    return ids


def _mangabuff_last_page(document: str) -> int:
    pages = [1]
    for match in re.finditer(r'href=(["\'])(.*?)\1', document, re.I | re.S):
        parts = urlsplit(urljoin(MANGABUFF_SITE, unescape(match.group(2))))
        if parts.path.rstrip("/") != "/collections":
            continue
        value = (parse_qs(parts.query).get("page") or [""])[0]
        if value.isdigit():
            pages.append(int(value))
    return max(pages)


async def _login_mangabuff(client: httpx.AsyncClient) -> None:
    settings = get_settings()
    if not (settings.MANGABUFF_LOGIN and settings.MANGABUFF_PASSWORD):
        raise ValueError("MangaBuff credentials are not configured")
    login = await client.get(f"{MANGABUFF_SITE}/login")
    login.raise_for_status()
    csrf = re.search(r'<meta name="csrf-token" content="([^"]+)"', login.text)
    if csrf is None:
        raise ValueError("MangaBuff login page has no CSRF token")
    auth = await client.post(
        f"{MANGABUFF_SITE}/login",
        data={"email": settings.MANGABUFF_LOGIN, "password": settings.MANGABUFF_PASSWORD},
        headers={
            "X-CSRF-TOKEN": csrf.group(1),
            "X-Requested-With": "XMLHttpRequest",
            "Referer": str(login.url),
        },
    )
    auth.raise_for_status()
    try:
        accepted = auth.json().get("status") is True
    except ValueError:
        accepted = False
    if not accepted:
        raise ValueError("MangaBuff login was refused")


async def _mangabuff_get(
    client: httpx.AsyncClient, url: str, *, params: dict | None = None,
    request_interval: float = 0,
) -> httpx.Response:
    """GET a MangaBuff page without turning a bulk pass into a traffic burst."""
    for attempt in range(MANGABUFF_RETRY_ATTEMPTS):
        if request_interval > 0:
            await asyncio.sleep(request_interval)
        response = await client.get(url, params=params)
        if response.status_code != 429:
            response.raise_for_status()
            return response
        if attempt == MANGABUFF_RETRY_ATTEMPTS - 1:
            response.raise_for_status()
        retry_after = response.headers.get("Retry-After", "").strip()
        try:
            delay = max(float(retry_after), MANGABUFF_DEFAULT_RETRY_AFTER)
        except ValueError:
            delay = MANGABUFF_DEFAULT_RETRY_AFTER * (attempt + 1)
        await asyncio.sleep(min(delay, 300.0))
    raise RuntimeError("MangaBuff retry loop ended unexpectedly")


async def _import_mangabuff_collection_page(
    db: AsyncSession, collection_id: str, client: httpx.AsyncClient, *,
    request_interval: float = 0,
) -> ImportResult:
    source_url = f"{MANGABUFF_SITE}/collections/{collection_id}"
    response = await _mangabuff_get(
        client, source_url, request_interval=request_interval,
    )
    if response.is_redirect or urlsplit(str(response.url)).path == "/login":
        raise ValueError("MangaBuff collection is unavailable")
    response.raise_for_status()
    name = _tag_text(response.text, "h1")
    cards = _mangabuff_cards(response.text)
    if not name or not cards:
        raise ValueError("MangaBuff collection page has an unsupported format")
    title_ids, missing, ambiguous = await _match_mangabuff_titles(db, cards)
    if not title_ids:
        return ImportResult("mangabuff", collection_id, name, None, 0, missing, ambiguous,
                            "no local titles matched")
    collection = await _replace_collection(
        db, source_key="mangabuff", source_collection_id=collection_id,
        source_url=source_url, name=name,
        description=_meta_content(response.text, "description"), title_ids=title_ids,
    )
    return ImportResult("mangabuff", collection_id, collection.name, collection.id,
                        min(len(title_ids), MAX_ITEMS_PER_COLLECTION), missing, ambiguous)


async def _match_mangabuff_titles(
    db: AsyncSession, cards: list[tuple[str, str]],
) -> tuple[list[int], int, int]:
    urls = [url for url, _name in cards]
    mapped = dict((await db.execute(
        select(SourceTitleMapping.source_title_id, SourceTitleMapping.title_id).where(
            SourceTitleMapping.source_key == "mwx-mangabuff",
            SourceTitleMapping.source_title_id.in_(urls),
        )
    )).all()) if urls else {}
    keys = {normalized_name(name) for url, name in cards if url not in mapped and normalized_name(name)}
    keyed_rows = (await db.execute(
        select(TitleNameKey.name_key, TitleNameKey.title_id).where(TitleNameKey.name_key.in_(keys))
    )).all() if keys else []
    by_key: dict[str, set[int]] = {}
    for key, title_id in keyed_rows:
        by_key.setdefault(key, set()).add(title_id)

    resolved: list[int] = []
    used: set[int] = set()
    missing = ambiguous = 0
    for url, name in cards:
        candidates = {mapped[url]} if url in mapped else by_key.get(normalized_name(name), set())
        if not candidates:
            missing += 1
            continue
        if len(candidates) != 1:
            ambiguous += 1
            continue
        title_id = next(iter(candidates))
        if title_id not in used:
            used.add(title_id)
            resolved.append(title_id)
    return resolved, missing, ambiguous


async def import_mangabuff_collection(
    db: AsyncSession, value: str, *, client: httpx.AsyncClient | None = None,
) -> ImportResult:
    collection_id = mangabuff_collection_id(value)
    own_client = client is None
    client = client or httpx.AsyncClient(
        timeout=30, follow_redirects=False,
        headers={"Accept": "text/html,application/json", "User-Agent": "MangaLibre"},
    )
    try:
        await _login_mangabuff(client)
        return await _import_mangabuff_collection_page(db, collection_id, client)
    finally:
        if own_client:
            await client.aclose()


async def import_mangabuff_collections(
    db: AsyncSession, *, client: httpx.AsyncClient | None = None,
    progress: MangaBuffProgress | None = None, max_pages: int | None = None,
    request_interval: float = MANGABUFF_BULK_REQUEST_INTERVAL,
) -> list[ImportResult]:
    """Import the complete public MangaBuff collection catalogue.

    The catalogue currently spans hundreds of pages. Authentication is therefore
    deliberately shared by the whole pass, while collection failures are isolated:
    one deleted or malformed page must not discard the thousands already imported.
    """
    own_client = client is None
    client = client or httpx.AsyncClient(
        timeout=30, follow_redirects=False,
        headers={"Accept": "text/html,application/json", "User-Agent": "MangaLibre"},
    )
    results: list[ImportResult] = []
    try:
        await _login_mangabuff(client)
        first = await _mangabuff_get(
            client, f"{MANGABUFF_SITE}/collections", request_interval=request_interval,
        )
        total_pages = _mangabuff_last_page(first.text)
        if max_pages is not None:
            total_pages = min(total_pages, max_pages)
        seen: set[str] = set()
        for page_number in range(1, total_pages + 1):
            response = first if page_number == 1 else await _mangabuff_get(
                client, f"{MANGABUFF_SITE}/collections", params={"page": page_number},
                request_interval=request_interval,
            )
            for collection_id in _mangabuff_collection_ids(response.text):
                if collection_id in seen:
                    continue
                seen.add(collection_id)
                try:
                    result = await _import_mangabuff_collection_page(
                        db, collection_id, client, request_interval=request_interval,
                    )
                except Exception:
                    await db.rollback()
                    result = ImportResult(
                        "mangabuff", collection_id, collection_id, None, 0, 0, 0,
                        "collection could not be imported",
                    )
                results.append(result)
                if progress is not None:
                    update = progress(page_number, total_pages, result)
                    if update is not None:
                        await update
    finally:
        if own_client:
            await client.aclose()
    return results
