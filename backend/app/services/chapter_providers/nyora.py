from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

from app.services.authors import author_names
from app.services.chapter_providers.base import (
    CatalogMetadata,
    ChapterBatch,
    ChapterPages,
    FeedEntry,
    ProviderCapabilities,
    SourceChapter,
    SourceTitleCandidate,
    parse_source_datetime,
)
from app.services.chapter_providers.mwx import plain
from app.services.genres import normalize_genre_name

# What the bridge calls a title's state, in the catalogue's own words. An entry
# missing here -- Kotatsu also has UPCOMING and RESTRICTED -- is left as None
# rather than guessed at: "we do not know" is a value the catalogue understands,
# and a wrong "completed" stops a reader waiting for the next chapter.
_STATES = {
    "ONGOING": "ongoing",
    "FINISHED": "completed",
    "ABANDONED": "cancelled",
    "PAUSED": "hiatus",
}

_KEY_SEPARATORS = re.compile(r"[^a-z0-9]+")
_LANGUAGE = re.compile(r"^[a-z]{2,3}(?:-[a-z]{2,4})?$")


@dataclass(frozen=True, slots=True)
class NyoraSourceSpec:
    """One Nyora source enabled for this deployment.

    Written in configuration as ``<nyora source id>@<language>``, for example
    ``parser:READMANGA_RU@ru``.  The language is not discoverable offline — the
    bridge only reports it in its catalogue — and `get_chapters` needs it before
    any request, so it is declared rather than probed.
    """

    source_id: str
    language: str

    @property
    def key(self) -> str:
        """Provider key derived from the source id, never invented by hand.

        The key ends up in `source_releases.source_key`, so it has to stay
        identical across restarts; deriving it removes the chance of a typo in
        configuration silently orphaning already stored releases.
        """
        name = self.source_id.split(":", 1)[-1].lower()
        return f"nyora-{_KEY_SEPARATORS.sub('-', name).strip('-')}"

    @property
    def name(self) -> str:
        """The site's name as a reader would recognise it.

        Only the shouted identifier survives configuration (``MANGABALL_EN``),
        so restore a readable form from it rather than shipping a hand-kept
        table of pretty names that silently goes stale as sources come and go.
        """
        name = self.source_id.split(":", 1)[-1]
        suffix = f"_{self.language.upper()}"
        if name.upper().endswith(suffix):
            name = name[: -len(suffix)]
        return " ".join(word.capitalize() for word in _KEY_SEPARATORS.sub(" ", name.lower()).split())

    @classmethod
    def parse(cls, spec: str) -> "NyoraSourceSpec":
        source_id, separator, language = spec.strip().rpartition("@")
        if not separator or not source_id or not _LANGUAGE.match(language):
            raise ValueError(
                f"Invalid Nyora source {spec!r}; expected '<source id>@<language>', "
                "for example 'parser:READMANGA_RU@ru'"
            )
        return cls(source_id=source_id, language=language)


class NyoraChapterProvider:
    """A single Nyora source routed through the isolated bridge.

    The bridge owns the native parser and proxies ephemeral page images, so this
    service stores release metadata and source URLs only, never image bytes.
    One instance serves one source; `build_nyora_providers` turns the configured
    list into instances.

    `base_url` is the bridge on the internal network; `public_url` is where the
    browser fetches page images from, which is this API's own Nyora proxy rather
    than the bridge.
    """

    def __init__(
        self,
        spec: NyoraSourceSpec,
        *,
        base_url: str,
        public_url: str,
        timeout: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ):
        self.spec = spec
        self.key = spec.key
        self.name = spec.name
        self.source_id = spec.source_id
        self.capabilities = ProviderCapabilities(
            provides_pages=True,
            allows_embedding=False,
            allows_proxying=True,
            supported_languages=frozenset({spec.language}),
            # `/details` returns the whole chapter list or nothing.
            chapter_page_size=None,
        )
        self.base_url = base_url.rstrip("/")
        self.public_url = public_url.rstrip("/")
        self._owns_client = client is None
        self.client = client or httpx.AsyncClient(timeout=timeout)

    @staticmethod
    def _number(value: object) -> str:
        """Keep Nyora's JSON `1.0` and MangaDex's `1` as one logical chapter.

        This is the key `LogicalChapter` merges translations on, and it trusts
        whatever numbering the source reports.  A source that numbers chapters
        sequentially instead of by their real number therefore will not line up
        with other sources — check a title against MangaDex before enabling one.
        """
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value) if value is not None else "0"

    async def _candidates(self, path: str, **params: object) -> tuple[SourceTitleCandidate, ...]:
        response = await self.client.get(
            f"{self.base_url}{path}",
            params={"source_id": self.source_id, **params},
        )
        response.raise_for_status()
        return tuple(
            SourceTitleCandidate(
                source_id=str(item["url"]),
                title=str(item["title"]),
                cover_url=item.get("large_cover_url") or item.get("cover_url"),
            )
            for item in response.json().get("entries", [])
            if item.get("url") and item.get("title")
        )

    async def search_titles(self, query: str, *, page: int = 1) -> tuple[SourceTitleCandidate, ...]:
        return await self._candidates("/search", query=query, page=page)

    async def list_popular(self, *, page: int = 1) -> tuple[SourceTitleCandidate, ...]:
        """Walk the source's own listing instead of asking it a question.

        Mapping a source to the catalogue by searching it once per local title
        would be tens of thousands of requests against someone else's site, and
        plenty of these parsers return nothing for a text search anyway. The
        listing is the cheap direction: a few pages name the titles the source
        actually carries, and those are matched against the catalogue locally.
        """
        return await self._candidates("/popular", page=page)

    async def list_latest(self, *, page: int = 1) -> tuple[SourceTitleCandidate, ...]:
        """What the source just published, as opposed to what it carries.

        A separate method rather than a flag on `list_popular`, because a caller
        that confused the two would look like it was working: on the sources
        measured the two listings share nothing, so a release walk handed the
        popular listing makes a full pass and never sees a new chapter.
        """
        try:
            return await self._candidates("/latest", page=page)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            # A bridge image older than this backend -- the only way a routed
            # path answers 404, since an unknown source comes back as a 502.
            # Deliberately not a fallback to /popular and not an empty tuple:
            # either would turn a half-finished deploy into a walk that reports
            # success and finds nothing.
            raise LookupError(
                f"The Nyora bridge at {self.base_url} does not serve /latest; "
                "deploy the bridge before the backend"
            ) from exc

    async def latest_releases(self, *, page: int = 1) -> tuple[FeedEntry, ...]:
        """The updates page in the shape every feed walker reads.

        `chapters` stays empty because the bridge's own listing is a list of
        works: Kotatsu's `manga.latest` names what a source just published to,
        not which chapter it published. So a walker cannot tell from this alone
        whether a title has something new, and falls back to asking -- which is
        what it does for this source today anyway.
        """
        return tuple(
            FeedEntry(candidate=candidate)
            for candidate in await self.list_latest(page=page)
        )

    async def get_chapters(
        self,
        source_title_id: str,
        *,
        languages: frozenset[str],
        limit: int = 100,
        offset: int = 0,
    ) -> ChapterBatch:
        if languages and self.spec.language not in languages:
            return ChapterBatch((), 0)
        response = await self.client.get(
            f"{self.base_url}/details",
            params={"source_id": self.source_id, "url": source_title_id},
        )
        response.raise_for_status()
        chapters = response.json().get("chapters", [])
        items = tuple(
            SourceChapter(
                # Nyora needs the source chapter URL, so it is deliberately
                # the stable source identifier stored in SourceRelease.
                source_id=str(item["url"]),
                chapter_number=self._number(item.get("number")),
                language=self.spec.language,
                title=item.get("title") or None,
                volume_number=(self._number(item["volume"]) if item.get("volume") not in (None, 0, "0") else None),
                translator=item.get("scanlator") or None,
                # `/details` does not report page counts and asking `/pages` per
                # chapter would mean one parser run per row at sync time. Record
                # "non-empty, count unknown"; the reader gets the real list from
                # get_pages().
                pages_count=1,
                # SDK dataclasses serialize Python fields as snake_case, but
                # accepting the engine's camelCase keeps the bridge tolerant of
                # older payloads and makes the contract explicit.
                published_at=parse_source_datetime(
                    item.get("upload_date", item.get("uploadDate"))
                ),
                # Unlike MangaPdf, this provider proxies pages itself
                # (allows_proxying=True), so no external_url: setting one would
                # make the reader open the source site instead of the in-app
                # reader backed by get_pages()/the Nyora bridge image proxy.
            )
            for item in chapters
            if item.get("url")
        )
        return ChapterBatch(items=items[offset:offset + limit], total=len(items))

    async def catalog_metadata(
        self, source_title_id: str, *, fallback_title: str | None = None
    ) -> CatalogMetadata:
        """One title as the candidate queue needs to see it.

        The same `/details` call `get_chapters` makes, because the bridge
        answers with the work and its chapter list together and there is no
        cheaper half to ask for.

        `cover_image` is deliberately dropped rather than passed through. The
        bridge reports covers as `http://127.0.0.1:<port>/image?u=...` into a
        helper process whose port is chosen afresh on every start, so the value
        is not an address anything else can resolve -- least of all a browser.
        That is the whole reason this provider does not set
        `may_create_titles`: a row created from this snapshot would have no
        cover and no way to grow one, while a row it is *matched* to already
        has one from the source that created it.
        """
        response = await self.client.get(
            f"{self.base_url}/details",
            params={"source_id": self.source_id, "url": source_title_id},
        )
        response.raise_for_status()
        payload = response.json()
        manga = payload.get("manga") or {}
        title = plain(str(manga.get("title") or "")).strip()
        if not title:
            # MANGAFREAK answers in full -- description, tags, cover, the whole
            # chapter list -- and leaves this one field empty for every work.
            # Refusing the answer costs the work entirely, so the name the
            # queue filed the candidate under stands in. Raising when there is
            # no name at all stays: a title imported under "" is worse than a
            # candidate that failed.
            title = plain(str(fallback_title or "")).strip()
        if not title:
            raise LookupError(f"{self.key} не описывает тайтл {source_title_id}")
        # Every alternative name the bridge reports, under either spelling of
        # the field: Kotatsu renamed `altTitle` to `altTitles` mid-life and a
        # bridge is not guaranteed to be newer than this backend.
        alternatives = manga.get("alt_titles") or manga.get("alt_title") or []
        if isinstance(alternatives, str):
            alternatives = [alternatives]
        names = list(dict.fromkeys(
            cleaned for name in [title, *alternatives]
            if (cleaned := plain(str(name))).strip()
        ))
        # One string per entry, each of which may name several people
        # ("Bibi, GOJI Shouji"), so they are rejoined and split once by the
        # rules the rest of the catalogue already uses.
        authors = author_names(", ".join(
            str(author) for author in manga.get("authors") or [] if author
        ))
        genres = list(dict.fromkeys(
            normalized for tag in manga.get("tags") or []
            if isinstance(tag, dict) and (normalized := normalize_genre_name(
                plain(str(tag.get("title") or ""))
            ))
        ))
        language = self.spec.language
        from app.services.content_rating import from_genres, most_restrictive
        content_rating = most_restrictive(
            "suggestive" if manga.get("is_nsfw") else "safe",
            from_genres(genres),
        )
        return CatalogMetadata(
            # The bridge's own identifier for the work, not the one we asked
            # with: it is what `get_chapters` takes, and a source that
            # normalizes or redirects would otherwise be mapped under an
            # address its own chapter lookup rejects.
            source_title_id=str(manga.get("url") or source_title_id),
            snapshot={
                "title": names[0],
                "language": language,
                "localized_title": names[0],
                "alt_titles": names,
                "description": plain(str(manga.get("description") or "")) or None,
                "cover_image": None,
                "status": _STATES.get(str(manga.get("state") or "").upper()),
                "content_rating": content_rating,
                "is_adult": content_rating in {"suggestive", "explicit"},
                "genres": genres,
                "authors": authors,
                # Nyora identifies a work by an opaque id of its own, which is
                # already the mapping key and is not what `titles.mangadex_id`
                # holds, so there is nothing to carry here.
                "external_title_id": None,
                "localized_titles": {language: names[0]},
                "languages": [language],
                "type": None,
                "year": None,
                # Free: the chapter list came back in the same response, so the
                # count costs nothing beyond reading it.
                "chapter_count_hint": len(payload.get("chapters") or []) or None,
                # The bridge reports who made a work but not who did what.
                "credits": [],
            },
            raw=manga,
        )

    async def get_pages(self, source_chapter_id: str) -> ChapterPages:
        response = await self.client.get(
            f"{self.base_url}/pages",
            params={"source_id": self.source_id, "chapter_url": source_chapter_id},
        )
        response.raise_for_status()
        # The bridge answers with its own '/images/<token>' paths. They are
        # rebased onto the browser-facing proxy (this API), never onto the
        # bridge itself, which stays unreachable from outside the Compose
        # network -- so the token layout has to stay identical on both sides.
        pages = tuple(
            urljoin(f"{self.public_url}/", str(path).lstrip("/"))
            for path in response.json().get("pages", [])
            if isinstance(path, str) and path.startswith("/images/")
        )
        if not pages:
            # An empty list is not a readable chapter. Some Nyora parsers hide
            # their startup failure behind a successful bridge response; do
            # not cache that response or send the reader to a blank page.
            raise ValueError(f"{self.key} returned no chapter pages")
        return ChapterPages(source_chapter_id=source_chapter_id, pages=pages)

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()


def build_nyora_providers(
    specs: list[str] | tuple[str, ...],
    *,
    base_url: str,
    public_url: str,
    timeout: float = 30.0,
) -> tuple[NyoraChapterProvider, ...]:
    """Turn configured ``<source id>@<language>`` entries into providers."""
    providers = []
    seen: set[str] = set()
    for spec in specs:
        parsed = NyoraSourceSpec.parse(spec)
        if parsed.key in seen:
            raise ValueError(f"Nyora source {parsed.source_id!r} is configured twice")
        seen.add(parsed.key)
        providers.append(NyoraChapterProvider(
            parsed,
            base_url=base_url,
            public_url=public_url,
            timeout=timeout,
        ))
    return tuple(providers)
