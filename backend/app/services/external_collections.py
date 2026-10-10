"""Import editorial collections owned by the MangaLibre system account."""

from __future__ import annotations

import re
import secrets
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Collection, CollectionItem, Title, TitleNameKey, User
from app.services.collection_service import MAX_ITEMS_PER_COLLECTION, make_slug
from app.services.title_match import is_weak_name, normalized_name

OWNER_USERNAME = "MangaLibre"
OWNER_EMAIL = "collections@mangalibre.invalid"
REMANGA_API = "https://api.remanga.org"
REMANGA_SITE = "https://remanga.org"
MANGADEX_API = "https://api.mangadex.org"
MANGADEX_SITE = "https://mangadex.org"
MANGADEX_LIST_RE = re.compile(r"(?:^|/list/)([0-9a-f]{8}-[0-9a-f-]{27,})", re.I)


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
