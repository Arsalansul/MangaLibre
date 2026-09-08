"""Metadata for a title MangaDex has never heard of.

A team that scanlates something the catalogue does not carry has nowhere to hang
its chapters: a release points at a logical chapter, a logical chapter points at
a Title row, and Title rows have only ever arrived from a MangaDex sync. Rather
than hand a translator a blank form and ask for a description, a year and a
genre list, we look the name up in an outside catalogue and hand back a filled
form to correct.

Shikimori is that catalogue, chosen by elimination: AniList answers 403 ("the
API has been temporarily disabled"), Jikan fails its own upstream often enough
to be unusable, and Shikimori is the only one of the three that both answers and
knows the Russian name -- which is the name a Russian-language team searches
for. It is consulted for metadata and covers only; no chapter of anything is
read from it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

# Shikimori's own vocabulary on the left, this catalogue's on the right. Only
# the two it agrees with us about are mapped: light novels and doujinshi are not
# separate types here, and calling them manga is closer than inventing a type
# nothing else in the database uses.
_KIND_TO_TYPE = {"manhwa": "manhwa", "manhua": "manhua"}
_STATUS_TO_STATUS = {
    "anons": "ongoing",
    "ongoing": "ongoing",
    "released": "completed",
    "paused": "hiatus",
    "discontinued": "cancelled",
}
# The plain-text `description` still carries Shikimori's own markup, mostly
# [character] and [spoiler] wrappers around otherwise readable prose.
_MARKUP = re.compile(r"\[/?[^\]\n]{0,80}?\]")
_BLANK_LINES = re.compile(r"\n{3,}")
# Pulling a tag out of the middle of a sentence leaves the spaces that sat
# on either side of it.
_RUN_OF_SPACES = re.compile(r"[ \t]{2,}")
# What Shikimori serves in place of a cover it does not have. Mirroring it
# would fill the catalogue with copies of the same grey placeholder.
_MISSING_COVER = "/assets/globals/missing"
_COVER_TYPES = {"image/jpeg", "image/png", "image/webp"}
_MAX_COVER_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class TitleCandidate:
    """One search hit -- enough for a translator to tell two similar names apart."""

    source_id: str
    name: str
    original_name: str
    type: str
    year: int | None
    cover_url: str | None


@dataclass(frozen=True, slots=True)
class TitleMetadata:
    """A filled-in form rather than a title.

    Nothing here is written to the database as it stands: the team sees every
    field and corrects it first, because an outside catalogue describes the work
    and not the translation, and it is routinely wrong about which of several
    names a Russian reader would search for.
    """

    source_id: str
    title: str
    localized_titles: dict[str, str]
    alt_titles: list[str]
    description: str
    type: str
    status: str
    year: int | None
    genres: list[str]
    cover_url: str | None


def _year(value: str | None) -> int | None:
    """Shikimori dates are ISO-ish strings, and often just a year."""
    head = (value or "")[:4]
    return int(head) if head.isdigit() else None


def _one_name(value: object) -> str:
    """A name field, whether the API sent a string or a list of them.

    /api/mangas/{id} answers `english` and `japanese` as arrays -- and as an
    array holding a single null when it has no such name -- while the same keys
    are plain strings in a search hit. Both shapes reduce to one name here.
    """
    for candidate in value if isinstance(value, list) else [value]:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return ""


def _names(value: object) -> list[str]:
    """Every usable name in a field that may hold one, several, or a null."""
    items = value if isinstance(value, list) else [value]
    return [item.strip() for item in items if isinstance(item, str) and item.strip()]


def _clean(text: str | None) -> str:
    if not text:
        return ""
    lines = [_RUN_OF_SPACES.sub(" ", line).strip() for line in _MARKUP.sub("", text).split("\n")]
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()


class ShikimoriCatalogue:
    """Read-only metadata lookups against Shikimori's public API."""

    key = "shikimori"
    name = "Shikimori"

    def __init__(
        self,
        base_url: str,
        *,
        user_agent: str,
        timeout: float = 15.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._owns_client = client is None
        # Redirects are followed because shikimori.one answers 301 to
        # shikimori.io, and the User-Agent is not optional: the API rejects a
        # request without one outright.
        self.client = client or httpx.AsyncClient(timeout=timeout, follow_redirects=True)
        self.client.headers.update({"User-Agent": user_agent, "Accept": "application/json"})

    def _image_url(self, image: dict | None) -> str | None:
        path = (image or {}).get("original") or (image or {}).get("preview")
        if not path or _MISSING_COVER in path:
            return None
        return path if path.startswith("http") else f"{self.base_url}{path}"

    async def search(self, query: str, *, limit: int = 12) -> list[TitleCandidate]:
        response = await self.client.get(
            f"{self.base_url}/api/mangas",
            params={"search": query, "limit": max(1, min(limit, 50))},
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, list):
            return []
        return [
            TitleCandidate(
                source_id=str(item["id"]),
                name=_one_name(item.get("russian")) or _one_name(item.get("name")),
                original_name=_one_name(item.get("name")),
                type=_KIND_TO_TYPE.get(item.get("kind") or "", "manga"),
                year=_year(item.get("aired_on")),
                cover_url=self._image_url(item.get("image")),
            )
            for item in payload
            if isinstance(item, dict) and item.get("id")
        ]

    async def fetch(self, source_id: str) -> TitleMetadata | None:
        response = await self.client.get(f"{self.base_url}/api/mangas/{source_id}")
        if response.status_code == 404:
            return None
        response.raise_for_status()
        item = response.json()
        if not isinstance(item, dict) or not item.get("id"):
            return None

        russian = _one_name(item.get("russian"))
        original = _one_name(item.get("name"))
        english = _one_name(item.get("english"))
        # Russian first: the reader this site is built for searches in Russian,
        # and the romaji name is what the alternatives list is for.
        localized = {code: value for code, value in (("ru", russian), ("en", english or original)) if value}
        alternatives = [english, original, *_names(item.get("japanese")), *_names(item.get("synonyms"))]

        return TitleMetadata(
            source_id=str(item["id"]),
            title=russian or original,
            localized_titles=localized,
            alt_titles=[name for name in dict.fromkeys(alternatives) if name and name != (russian or original)],
            description=_clean(item.get("description")),
            type=_KIND_TO_TYPE.get(item.get("kind") or "", "manga"),
            status=_STATUS_TO_STATUS.get(item.get("status") or "", "ongoing"),
            year=_year(item.get("aired_on")),
            # The English name, not the Russian one: it slugifies onto the genre
            # rows the database is seeded with, so a title created here lands in
            # the same genre filter as every title MangaDex brought in.
            genres=[genre["name"] for genre in item.get("genres") or [] if genre.get("name")],
            cover_url=self._image_url(item.get("image")),
        )

    async def download_cover(self, url: str) -> tuple[bytes, str] | None:
        """The cover, mirrored rather than hotlinked.

        A borrowed <img src> to a catalogue we do not control breaks the day it
        adds a referrer check, and every reader pays for the lookup. Five
        megabytes is the same ceiling a team's own avatar has.
        """
        if not url.startswith(f"{self.base_url}/"):
            return None
        try:
            response = await self.client.get(url)
            response.raise_for_status()
        except httpx.HTTPError:
            return None
        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type not in _COVER_TYPES or len(response.content) > _MAX_COVER_BYTES:
            return None
        return response.content, content_type

    async def aclose(self) -> None:
        if self._owns_client:
            await self.client.aclose()
