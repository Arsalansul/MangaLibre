"""One provider instance per explicitly verified MWX source."""
from __future__ import annotations

import asyncio
import calendar
import html
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from jose import jwt

from app.core.config import get_settings
from app.services.chapter_providers.base import (
    CatalogMetadata, ChapterBatch, ChapterPages, ProviderCapabilities, SourceChapter,
    SourceLimits, SourceTitleCandidate, parse_source_datetime, run_blocking,
)
from app.services.chapter_providers.mwx_session import (
    SESSION_TRUST_SECONDS, MwxSession,
)
from app.services.mwx_transport import (
    HostAllowList, SourceImageClient, fetch_public, fetch_public_async, normalize_public_url,
    source_headers,
)
from app.services.source_failures import (
    SourceTitleRedirectedToSearch,
    SourceDeadlineExceeded, SourceLoginRefused, UnexpectedSourcePageError,
)
from app.vendor.mwx.engine import Engine, ParserError, load_source

logger = logging.getLogger(__name__)

PARSER_DIR = Path(__file__).resolve().parents[2] / "vendor" / "mwx" / "parsers"
MANIFEST = PARSER_DIR.parent / "sources.json"
# How long a caller waits for one operation. A different quantity from the
# thread's own budget below, and deliberately related to chapter_refresh's
# SOURCE_REFRESH_TIMEOUT_SECONDS = 90, which sits above it so the source's own
# timeout wins the race and names the source that failed.
MWX_OPERATION_TIMEOUT_SECONDS = 60
# How long a worker thread may hold one of a source's two html slots. A thread
# cannot be cancelled, so without this the slot is held for as long as the
# source's own socket timeouts allow: a unicomics chapter is up to five hundred
# sequential page fetches, which is hours, and two of those take the source to
# zero capacity for every reader and every sweep pass meanwhile.
#
# Above every caller's own bound -- 60s here, 90s in mwx_catalog, 12s for a
# reader's pages -- so nothing a caller would have waited for is truncated.
# Below that, a walk that would have landed is thrown away instead.
MWX_WALK_BUDGET_SECONDS = 90
# Search and rating issue exactly one fetch each, so nothing legitimate there
# costs the walk budget, and a hung one must not rent half a source's html
# capacity long after the searcher gave up at twelve seconds.
MWX_SINGLE_FETCH_BUDGET_SECONDS = 45
VOLUME_LOCAL_CHAPTER_SOURCES = frozenset({
    "mangabuff", "mangahere", "mangakatana", "mangatown", "yaoipoisk",
})
DUPLICATE_CHAPTER_SOURCES = frozenset({"mangapoisk", "weebcentral"})
UNNUMBERED_EXTRA_SOURCES = frozenset({"mangapoisk", "yaoipoisk"})

MANGAPOISK_HOST_REPLACEMENTS = {
    "mangapoisk.me": "mangapoisk.dev",
    "mangapoisk.net": "mangapoisk.dev",
    "static2.mangapoisk.me": "static2.mangapoisk.dev",
    "static2.mangapoisk.net": "static2.mangapoisk.dev",
    "static3.mangapoisk.me": "static3.mangapoisk.dev",
    "static3.mangapoisk.net": "static3.mangapoisk.dev",
}


def canonical_mwx_url(parser: str, url: str) -> str:
    """Move legacy provider URLs to the host the adapter currently serves.

    Source identifiers are persisted, so a provider domain change cannot be
    deployed atomically with every database row. Rewrite URLs at the provider
    boundary so that old mappings and releases remain usable.
    """
    if parser != "mangapoisk" or not isinstance(url, str):
        return url
    parts = urlsplit(url)
    # Leave invalid credential-bearing URLs untouched so the shared public URL
    # validator rejects them; rewriting the netloc must never sanitize them.
    if parts.username is not None or parts.password is not None:
        return url
    replacement = MANGAPOISK_HOST_REPLACEMENTS.get((parts.hostname or "").lower())
    if replacement is None:
        return url
    netloc = replacement
    if parts.port is not None:
        netloc = f"{netloc}:{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def mwx_url_identity(parser: str, url: str) -> str:
    # MangaPoisk mappings and releases are keyed by URL. Keep the persisted
    # .net identity while the transport uses the current domain.
    if parser == "mangapoisk":
        parts = urlsplit(url)
        if parts.netloc == "mangapoisk.dev":
            return parts._replace(netloc="mangapoisk.net").geturl()
    return url


def plain(value: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", value or "")).split())


_RU_MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4,
    "мая": 5, "июня": 6, "июля": 7, "августа": 8,
    "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}


_RELATIVE_UNITS = {
    "second": "seconds", "seconds": "seconds", "sec": "seconds", "secs": "seconds",
    "minute": "minutes", "minutes": "minutes", "min": "minutes", "mins": "minutes",
    "hour": "hours", "hours": "hours", "hr": "hours", "hrs": "hours",
    "day": "days", "days": "days", "week": "weeks", "weeks": "weeks",
    "month": "months", "months": "months", "year": "years", "years": "years",
    "секунда": "seconds", "секунды": "seconds", "секунд": "seconds",
    "минута": "minutes", "минуты": "minutes", "минут": "minutes",
    "час": "hours", "часа": "hours", "часов": "hours",
    "день": "days", "дня": "days", "дней": "days",
    "неделя": "weeks", "недели": "weeks", "недель": "weeks",
    "месяц": "months", "месяца": "months", "месяцев": "months",
    "год": "years", "года": "years", "лет": "years",
}
_RELATIVE_PART = re.compile(
    r"(?P<count>\d+|a|an|one)\s*(?P<unit>" +
    "|".join(sorted(map(re.escape, _RELATIVE_UNITS), key=len, reverse=True)) + r")\b",
    re.I,
)


def _subtract_calendar_months(value: datetime, months: int) -> datetime:
    target = value.year * 12 + value.month - 1 - months
    year, zero_based_month = divmod(target, 12)
    month = zero_based_month + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _relative_published_at(text: str, now: datetime) -> datetime | None:
    normalized = text.casefold().replace("ё", "е").strip()
    if normalized in {"yesterday", "вчера"}:
        return now - timedelta(days=1)
    normalized = re.sub(r"^(?:about|approximately|around|около)\s+", "", normalized)
    normalized = re.sub(r"\s+(?:ago|назад)$", "", normalized).strip()
    matches = list(_RELATIVE_PART.finditer(normalized))
    if not matches:
        return None
    remainder = _RELATIVE_PART.sub("", normalized)
    if re.sub(r"[\s,;+]*(?:and|и)?[\s,;+]*", "", remainder):
        return None

    amounts = {unit: 0 for unit in set(_RELATIVE_UNITS.values())}
    for match in matches:
        raw_count = match.group("count").casefold()
        count = 1 if raw_count in {"a", "an", "one"} else int(raw_count)
        amounts[_RELATIVE_UNITS[match.group("unit").casefold().replace("ё", "е")]] += count
    result = _subtract_calendar_months(
        now, amounts["months"] + amounts["years"] * 12,
    )
    return result - timedelta(
        weeks=amounts["weeks"], days=amounts["days"], hours=amounts["hours"],
        minutes=amounts["minutes"], seconds=amounts["seconds"],
    )


def mwx_published_at(value: str | None, *, now: datetime | None = None) -> datetime | None:
    """Parse an absolute date or freeze a source's relative age at import time."""
    text = plain(value or "").strip()
    if not text:
        return None
    parsed = parse_source_datetime(text)
    if parsed is not None:
        return parsed
    normalized_meridiem = re.sub(r"\b([ap])\.m\.", r"\1m", text, flags=re.I)
    normalized_meridiem = re.sub(r",\s*noon$", ", 12:00 pm", normalized_meridiem, flags=re.I)
    normalized_meridiem = re.sub(r",\s*midnight$", ", 12:00 am", normalized_meridiem, flags=re.I)
    normalized_meridiem = re.sub(
        r"\b(Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.",
        lambda match: "Sep" if match.group(1).casefold() == "sept" else match.group(1),
        normalized_meridiem,
        flags=re.I,
    )
    for pattern in (
        "%d.%m.%Y", "%b %d,%Y", "%b-%d-%Y", "%B %d, %Y, %I:%M %p",
        "%b %d, %Y, %I:%M %p",
    ):
        try:
            return datetime.strptime(normalized_meridiem, pattern).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    russian = re.fullmatch(r"(\d{1,2})\s+([а-яё]+)\s+(\d{4})", text.casefold())
    if russian and (month := _RU_MONTHS.get(russian.group(2))):
        try:
            return datetime(
                int(russian.group(3)), month, int(russian.group(1)), tzinfo=timezone.utc,
            )
        except ValueError:
            return None
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    else:
        current = current.astimezone(timezone.utc)
    return _relative_published_at(text, current)


def is_unnumbered_extra(item: dict, parser: str) -> bool:
    return parser in UNNUMBERED_EXTRA_SOURCES and "[extra]" in plain(item.get("title", "")).casefold()


def is_placeholder_chapter(item: dict, parser: str) -> bool:
    """Identify source UI rows that are not published chapters."""
    if parser != "mangarawclub":
        return False
    label = plain(item.get("title", "")).casefold()
    if re.search(r"\bcoming[_\s-]*soon\b", label):
        return True
    path = urlsplit(item.get("link", "")).path.casefold()
    if "-chapter-" not in path:
        return False
    chapter_slug = path.rsplit("-chapter-", 1)[1]
    chapter_slug = re.sub(r"-(?:eng|raw)-li/?$", "", chapter_slug)
    # A damaged Manga Geko row can contain an image/CDN or another site's URL
    # where the chapter number belongs. That injected URL can itself contain a
    # number, so looking for a digit anywhere admits rows such as
    # `chapter-https-arenascans-net-work-68-eng-li`. Real numbered reader
    # routes start with the chapter identity; prologues are the one known
    # textual form and carry their zero at the end.
    if re.match(r"[0-9]+(?:-[0-9]+)?(?:-|/?$)", chapter_slug):
        return False
    return not bool(re.search(r"(?:^|-)prologue-0(?:-|/?$)", chapter_slug))


# Fewer votes than this is not an aggregate, and this is the number that keeps
# Manga Geko out of the ratings. Every one of its title pages publishes
# `ratingValue=5, ratingCount=1, bestRating=5` -- a placeholder next to the
# words "After 20 chapters ratings will be unlocked" -- which normalizes to a
# perfect 10 and is why 1027 titles were seeded at exactly (10.0, 1).
#
# Two rather than something larger: MangaPoisk and YaoiPoisk have never
# published a count below two, so this discards only what is provably a
# placeholder. MangaDex titles with a single genuine vote are not affected --
# they come through `mangadex_service.get_rating` and never reach this.
#
# A source that answers None here is skipped rather than fatal: `process_next`
# moves on to the next source in `RATING_SOURCES`.
MIN_RATING_VOTES = 2


def aggregate_rating_from_html(page: str) -> tuple[float, int] | None:
    """Read schema.org/JSON aggregate ratings and normalize them to 10."""
    decoded = page
    for _ in range(3):
        decoded = html.unescape(decoded)
    decoded = decoded.replace(r"\/", "/").replace(r'\"', '"')

    values: dict[str, float] = {}
    for tag in re.findall(r"<meta\b[^>]*>", decoded, re.I):
        prop = re.search(r"itemprop=[\"'](ratingValue|ratingCount|bestRating)[\"']", tag, re.I)
        content = re.search(r"content=[\"']([0-9]+(?:[.,][0-9]+)?)[\"']", tag, re.I)
        if prop and content:
            values[prop.group(1).casefold()] = float(content.group(1).replace(",", "."))

    if "ratingvalue" not in values or "ratingcount" not in values:
        for field in ("ratingValue", "ratingCount", "bestRating"):
            match = re.search(
                rf'[\"\']?{field}[\"\']?\s*:\s*[\"\']?([0-9]+(?:[.,][0-9]+)?)',
                decoded,
                re.I,
            )
            if match:
                values[field.casefold()] = float(match.group(1).replace(",", "."))

    value = values.get("ratingvalue")
    count = int(values.get("ratingcount", 0))
    best = values.get("bestrating", 10.0)
    if value is None or count < MIN_RATING_VOTES or best <= 0:
        return None
    normalized = value * 10.0 / best
    if not 0 <= normalized <= 10:
        return None
    return round(normalized, 4), count


def chapter_number(item: dict, *, single: bool = False, parser: str | None = None) -> tuple[str, str | None]:
    label = plain(item.get("title", ""))
    number_pattern = r"([0-9]+(?:[.,][0-9]+)?)"
    path = urlsplit(item.get("link", "")).path
    # Yagami's visible labels are work-specific ("Сцена", "Акт", bonuses),
    # while the reader URL always carries volume, chapter and an optional
    # fractional component. It also preserves unnumbered-looking extras as
    # chapter 0, so the URL is safer than guessing from the label.
    if parser == "yagami":
        path_identity = re.search(
            r"/read/[^/]+/([0-9]+)/([0-9]+)(?:/([0-9]+))?/?$",
            path,
        )
        if path_identity:
            volume = format(Decimal(path_identity.group(1)).normalize(), "f")
            number = format(Decimal(path_identity.group(2)).normalize(), "f")
            if path_identity.group(3):
                number = f"{number}.{path_identity.group(3)}"
            return number, volume
    # MangaPoisk occasionally renders a run of chapter rows with an empty
    # title, while its stable `/chapter/{volume}-{chapter}` identity remains
    # intact. Use that identity only when there is no label to contradict it.
    if not label and parser in {"mangapoisk", "yaoipoisk"}:
        path_identity = re.search(
            r"/chapter/(-?[0-9]+(?:[.,][0-9]+)?)-(-?[0-9]+(?:[.,][0-9]+)?)/?$",
            path,
        )
        if path_identity:
            volume = format(Decimal(path_identity.group(1).replace(",", ".")).normalize(), "f")
            number = format(Decimal(path_identity.group(2).replace(",", ".")).normalize(), "f")
            return number, volume
    # MangaRawClub represents decimal chapters as `chapter-7-5-eng-li` while
    # its visible label is merely `Chapters 7 5 eng li`.  Reading the label
    # makes 7.5 collide with chapter 7 and prevents the whole title from
    # refreshing.
    decimal_slug = (
        re.search(r"-chapter-([0-9]+)-([0-9]+)-(?:eng|raw)-", path)
        if parser == "mangarawclub" else None
    )
    if decimal_slug:
        return f"{decimal_slug.group(1)}.{decimal_slug.group(2)}", None
    # Manga Geko labels prologues as `Chapters manga prologue 0 eng li` and
    # carries the same identity in the reader slug. The ordinary matcher
    # expects the number immediately after "Chapter", so this valid row used
    # to stop the entire title refresh.
    if parser == "mangarawclub" and re.search(
        r"(?:^|[-_/\s])prologue[-_/\s]*0(?:[-_/\s]|$)",
        f"{path} {label}",
        re.I,
    ):
        return "0", None
    # MangaKatana has three URL shapes for the same chapter identity:
    # `/c315.10`, `/v7c10`, and `/c0-v2`.  The latter two are commonly used
    # when the visible label says only "Final Chapter" or "Chapter Extra",
    # so the label cannot supply the missing number.  Keep MangaKatana's raw
    # decimal suffix (it is a sequence token, not a decimal fraction) and
    # retain the volume carried on either side of the chapter token.
    if parser == "mangakatana":
        path_identity = re.search(
            r"/(?:v([0-9]+(?:[.,][0-9]+)?)/?)?c"
            r"([0-9]+(?:[.,][0-9]+)?)"
            r"(?:-v([0-9]+(?:[.,][0-9]+)?))?(?:/|$)",
            path,
            re.I,
        )
        if path_identity:
            raw_number = path_identity.group(2).replace(",", ".")
            number = raw_number if "." in raw_number else format(Decimal(raw_number).normalize(), "f")
            raw_volume = path_identity.group(1) or path_identity.group(3)
            volume = raw_volume.replace(",", ".") if raw_volume else None
            return number, volume
    # Hentai2Read's final path segment is the stable chapter identity. Labels
    # contain story subtitles such as "4 - ... Teacher Chapter 2", where the
    # generic label matcher would incorrectly choose the 2. Prologues use the
    # same stable scheme without a numeric segment and precede chapter 1.
    if parser == "hentai2read":
        path_identity = re.search(r"/([0-9]+(?:[.,][0-9]+)?)/?$", path)
        if path_identity:
            return format(Decimal(path_identity.group(1).replace(",", ".")).normalize(), "f"), None
        if re.search(r"/prologue/?$", path, re.I):
            return "0", None
    # UniComics appends a letter to supplemental issues which share the
    # preceding issue's integer (for example `#6A` and an URL ending in
    # `-6a`).  The generic `#6` matcher used to discard that suffix, making
    # both rows chapter 6 and parking the whole title as ambiguous.  Encode
    # A/B/... as decimal supplements so the catalogue keeps them distinct and
    # orders them immediately after the base issue.
    if parser == "unicomics":
        negative_issue = re.search(
            r"#\s*(-[0-9]+(?:[.,][0-9]+)?)\b", label, re.I,
        )
        if negative_issue:
            return format(
                Decimal(negative_issue.group(1).replace(",", ".")).normalize(),
                "f",
            ), None
        lettered_issue = re.search(
            r"#\s*([0-9]+)\s*([a-z])\b", label, re.I,
        ) or re.search(r"-([0-9]+)([a-z])/?$", path, re.I)
        if lettered_issue:
            suffix = ord(lettered_issue.group(2).casefold()) - ord("a") + 1
            return f"{lettered_issue.group(1)}.{suffix}", None
    # /c180.2/ is authoritative even if its subtitle mentions "Betsubara #7".
    match = re.search(r"/c" + number_pattern + r"(?:/|$)", path)
    if not match:
        match = re.search(r"(?:chapters?|chap\.?|ch\.?|глава|выпуск|эпизод|episode|#)\s*:?\s*" + number_pattern, label, re.I)
    if not match and parser == "mangapoisk":
        match = re.search(
            r"(?:глава|chapter|ch\.?)\s*:?\s*(-[0-9]+(?:[.,][0-9]+)?)",
            label,
            re.I,
        )
    if not match:
        match = re.search(r"第\s*" + number_pattern + r"\s*[話话回章]", label)
    if not match:
        match = re.match(r"^" + number_pattern + r"(?:\s|[.:\-]|$)", label)
    # Weeb Central preserves source-specific chapter labels such as
    # "Duel 59". Its catalogue orders these as ordinary numbered chapters,
    # and the final numeric token is the only chapter identifier available.
    if not match and parser == "weebcentral":
        match = re.search(number_pattern + r"\s*$", label)
    if not match:
        if single and re.search(r"one.?shot|сингл", label, re.I):
            return "oneshot", None
        # UniComics uses the work's title as the only release label for single
        # issue specials. With exactly one parsed row there is no competing
        # numbering scheme to guess between, and the reader needs a stable
        # numeric identity just like the site's numbered issues.
        if single and parser == "unicomics":
            return "1", None
        raise ParserError(f"Cannot determine actual chapter number: {label[:100]}")
    raw_number = match.group(1).replace(",", ".")
    # MangaKatana uses the fractional token as a sequence identifier: c315.10
    # and c315.1 are two distinct chapters. Decimal normalization would merge
    # them and make the whole source refresh fail.
    number = raw_number if parser == "mangakatana" and "." in raw_number else format(Decimal(raw_number).normalize(), "f")
    volume = re.search(r"(?:volume|vol\.?|том)\s*:?\s*" + number_pattern, label, re.I)
    return number, volume.group(1).replace(",", ".") if volume else None


class MwxEngine(Engine):
    def __init__(self, parser: str, *, hosts: frozenset[str] | None, timeout=20,
                 session: MwxSession | None = None,
                 deadline: float | None = None, clock=time.monotonic):
        super().__init__(load_source(parser, PARSER_DIR), timeout=timeout,
                         max_iterator_pages=100, allow_sensitive_headers=False)
        self.parser = parser
        self.hosts = hosts
        self.visited: set[str] = set()
        # Without a session this engine is its own, which is what every caller
        # outside MwxChapterProvider gets and exactly today's behaviour: one
        # sign-in per engine, discarded with it.
        self.session = session or MwxSession()
        # A `time.monotonic()` stamp after which this engine starts nothing
        # new. None means unbounded, which is what a script or a test building
        # an engine directly gets -- today's behaviour unchanged. The clock is
        # injectable so a test can prove a walk stops without sleeping through
        # one -- it has to share time.monotonic()'s origin, because the clamp
        # inside fetch_public reads the same stamp against the real clock.
        # Stamped by the caller *inside* the thread: run_blocking waits
        # for the slot before the thread starts, and a budget already spent on
        # that queue would truncate work that had not begun.
        self.deadline = deadline
        self._clock = clock
        self._generation, jar = self.session.adopt(deadline=deadline)
        self._mangabuff_publication_dates: dict[str, str] = {}
        # Already signed in if somebody else did it: a fresh engine that starts
        # out believing itself anonymous would sign in again, which is the
        # whole defect.
        self._mangabuff_authenticated = self._generation > 0
        # A few image hosts occasionally drop a TLS handshake. Retry connection
        # setup only; application errors and parser failures still surface.
        # The jar is this engine's own -- see mwx_session on why it may not be
        # shared -- and httpx keeps a bare CookieJar by reference.
        self.client = httpx.Client(timeout=httpx.Timeout(timeout, connect=30), follow_redirects=False,
                                   transport=httpx.HTTPTransport(retries=2),
                                   cookies=jar)

    def _authenticate_mangabuff(self, *, renew: bool = False) -> None:
        if self._mangabuff_authenticated and not renew:
            return
        settings = get_settings()
        if not (settings.MANGABUFF_LOGIN and settings.MANGABUFF_PASSWORD):
            return
        # The generation we hold is what tells the session whether this is a
        # first sign-in, a renewal of a dead one, or a race another thread has
        # already won -- in which case it hands back cookies and asks for no
        # requests at all.
        self._generation = self.session.sign_in(
            self._generation, self._perform_mangabuff_login,
            self.client.cookies.jar, deadline=self.deadline,
        )
        self._mangabuff_authenticated = True

    def _perform_mangabuff_login(self) -> None:
        settings = get_settings()
        login_page = self.client.get("https://mangabuff.ru/login")
        if login_page.is_redirect:
            destination = urlsplit(urljoin(str(login_page.url), login_page.headers.get("location", "")))
            if (
                destination.scheme == "https"
                and destination.hostname == "mangabuff.ru"
                and destination.path.rstrip("/") == ""
            ):
                # MangaBuff redirects an already authenticated reader away
                # from the login form.  A shared source session can reach
                # this branch while renewing after a stale page response;
                # treating it as an HTTP failure takes the whole provider
                # offline even though the cookie is still accepted.
                logger.info("MangaBuff session is already authenticated")
                return
        login_page.raise_for_status()
        token = re.search(
            r'<meta name="csrf-token" content="([^"]+)"',
            login_page.text,
        )
        if token is None:
            raise SourceLoginRefused(
                "mangabuff: форма авторизации не содержит CSRF-токен"
            )
        response = self.client.post(
            "https://mangabuff.ru/login",
            data={
                "email": settings.MANGABUFF_LOGIN,
                "password": settings.MANGABUFF_PASSWORD,
            },
            headers={
                "X-CSRF-TOKEN": token.group(1),
                "X-Requested-With": "XMLHttpRequest",
                "Referer": str(login_page.url),
            },
        )
        response.raise_for_status()
        try:
            accepted = response.json().get("status") is True
        except ValueError:
            accepted = False
        if not accepted:
            # Never the response body: `_stop_source` writes str(exc) into a
            # database column and into Telegram, and a session cookie would
            # only have to be forwarded once.
            raise SourceLoginRefused("mangabuff: серверная авторизация не удалась")
        logger.info("Signed in to %s", self.parser)

    def fetch(self, url, section=None):
        self._check_deadline()
        if self._needs_sign_in(url):
            self._authenticate_mangabuff()
        text, final = self._fetch_once(url, section)
        if self._signed_out(url, final, text):
            # Renewed here rather than in manga(): this is the only place that
            # has the body, it costs one request instead of re-walking the
            # title, and it covers chapter() -- the reader's path -- too.
            # Exactly once, because a source that answers this way twice is
            # not a source we are signed out of.
            self._authenticate_mangabuff(renew=True)
            text, final = self._fetch_once(url, section)
        # MangaKatana has been observed returning HTTP 200 with the literal
        # body "maintenance" for every title. Letting the legacy recipe see
        # that body turns a site-wide outage into one terminal parser error
        # and one GitHub issue per mapping. Keep this check deliberately
        # exact: ordinary pages may mention the word in their content.
        if text.strip().casefold() == "maintenance":
            raise UnexpectedSourcePageError(
                f"{self.parser}: источник временно находится на обслуживании"
            )
        text = self._expand_mangabuff_chapters(text, final)
        self._keep_page(text, final)
        return text, final

    def _expand_mangabuff_chapters(
        self, text: str, final_url: str, *, retry_stale_csrf: bool = True,
    ) -> str:
        """Join MangaBuff's initial chapter page with its lazy-loaded remainder."""
        if (
            self.parser != "mangabuff"
            or not re.fullmatch(r"/manga/[^/]+/?", urlsplit(final_url).path)
        ):
            return text
        list_start = text.find('class="chapters__list">')
        list_end = text.find('<div class="col l3 l12">', list_start)
        if list_start < 0 or list_end < 0:
            return text

        remainder = ""
        if 'class="load-chapters-trigger"' in text:
            manga_id = re.search(r'class="manga"[^>]*data-id="([0-9]+)"', text)
            csrf = re.search(r'<meta name="csrf-token" content="([^"]+)"', text)
            if manga_id is None or csrf is None:
                return text
            self._check_deadline()
            response = self.client.post(
                "https://mangabuff.ru/chapters/load",
                data={"manga_id": manga_id.group(1)},
                headers={
                    "X-CSRF-TOKEN": csrf.group(1),
                    "X-Requested-With": "XMLHttpRequest",
                    "Referer": final_url,
                },
            )
            if response.status_code == 419 and retry_stale_csrf:
                # Laravel binds the page token to its session. A long-lived
                # MangaBuff identity can remain accepted for ordinary GETs
                # while the lazy-list token has expired, making the first
                # POST fail with 419. Renew at most once, then re-fetch the
                # title so the retry uses a token and cookie from the same
                # session instead of parking an otherwise healthy mapping.
                self._authenticate_mangabuff(renew=True)
                refreshed, refreshed_url = self._fetch_once(
                    final_url, "manga_complete",
                )
                return self._expand_mangabuff_chapters(
                    refreshed, refreshed_url, retry_stale_csrf=False,
                )
            response.raise_for_status()
            try:
                remainder = response.json().get("content", "")
            except ValueError as exc:
                raise UnexpectedSourcePageError(
                    "mangabuff: lazy chapter endpoint returned invalid JSON"
                ) from exc
            if not isinstance(remainder, str):
                raise UnexpectedSourcePageError(
                    "mangabuff: lazy chapter endpoint returned invalid content"
                )
        # The endpoint currently returns HTML with quotes escaped once more
        # than the title response. Normalize both halves before feeding the
        # legacy token recipe so fields beyond the href (notably the date) are
        # visible under the same markup contract.
        initial = re.sub(r'\\+"', '"', text[list_start:list_end])
        remainder = re.sub(r'\\+"', '"', remainder)
        # Keep the old recipe contract intact. This synthetic block lets the
        # parser consume both generations of MangaBuff markup without dropping
        # chapters that only arrive through the site's IntersectionObserver.
        expanded = (
            text
            + '\n<div class="reader-chapters">'
            + initial
            + remainder
            + '</div><div>Настройки</div>'
        )
        synthetic = initial + remainder
        self._mangabuff_publication_dates = {
            normalize_public_url(link, frozenset({"mangabuff.ru"})): published_at
            for link, published_at in re.findall(
                r'<a href="([^"]+)" class="chapters__item"[^>]*'
                r'data-chapter-date="([^"]+)"',
                synthetic,
            )
        }
        return expanded

    def _check_deadline(self) -> None:
        """Checked before each request, which is where a walk can still stop.

        The number of requests is the term that runs away -- five hundred
        pages of a unicomics chapter, a hundred pages of a chapter-list
        iterator -- and every one of them arrives here first, because the four
        recipe walks in the vendored engine reach the network only through
        `fetch`. What a single request then does is bounded further down, by
        the per-hop clamp in `fetch_public`.
        """
        if self.deadline is not None and self._clock() >= self.deadline:
            # Names the parser and nothing else: source_sweep records the text
            # of a failure and the alert bot forwards it.
            raise SourceDeadlineExceeded(
                f"{self.parser}: source walk ran past its time budget"
            )

    def _needs_sign_in(self, url) -> bool:
        return bool(self.parser == "mangabuff" and re.fullmatch(
            r"/manga/[^/]+/[0-9]+/[0-9]+/?", urlsplit(url).path
        ))

    def _signed_out(self, url, final, text) -> bool:
        """Did the page come back without the block the sign-in exists to open?

        Its absence is precisely what makes manga() raise "главы не найдены",
        and that verdict is terminal: the mapping is parked and a person gets
        a bug report per title. An expired session is not a bug, so it must be
        answered before the parser ever sees the page.
        """
        if not self._mangabuff_authenticated or not self._needs_sign_in(url):
            return False
        if self.session.minted_within(SESSION_TRUST_SECONDS,
                                      deadline=self.deadline):
            # Signed in seconds ago, so the list really is empty. Without this
            # floor a genuinely chapterless title buys a sign-in every refresh.
            return False
        if urlsplit(final).path.rstrip("/") == "/login":
            return True
        anchor = self._chapter_list_anchor()
        return bool(anchor) and anchor not in text

    def _chapter_list_anchor(self) -> str:
        """The recipe's own marker, so a recipe update carries the detector.

        Spelling it here instead would leave a string that looks like a
        constant and silently stops matching the day the site is re-scraped.
        """
        section = self.source.data.get("manga_complete") or {}
        chapters = section.get("add_chapter")
        if isinstance(chapters, list):
            chapters = chapters[0] if chapters else None
        return chapters.get("start", "") if isinstance(chapters, dict) else ""

    def _fetch_once(self, url, section=None):
        try:
            headers = source_headers(self.source.data, section)
            # MangaHere removes the entire chapter list behind a client-side
            # age confirmation. This fixed, non-secret preference is safe to
            # add here; arbitrary parser-supplied cookies remain blocked by
            # mwx_transport.SAFE_HEADERS.
            if self.parser == "mangahere":
                headers["cookie"] = "isAdult=1"
            data, final, _ = fetch_public(self.client, url, hosts=self.hosts,
                                         headers=headers, visited=self.visited,
                                         deadline=self.deadline)
        except httpx.HTTPStatusError as exc:
            cloudflare_refusal = (
                self.parser == "mangarawclub"
                and exc.response.status_code == 403
                and (
                    "cloudflare" in exc.response.headers.get("server", "").casefold()
                    or "cf-ray" in exc.response.headers
                )
            )
            if cloudflare_refusal:
                # Manga Geko's edge refuses the whole site from some regions,
                # including its root and catalogue routes. A Cloudflare 403 is
                # therefore not evidence that the one title URL is stale. Keep
                # it retryable instead of parking every viewed mapping and
                # opening one parser issue per title.
                raise UnexpectedSourcePageError(
                    "mangarawclub: Cloudflare temporarily refused the source"
                ) from exc
            if (self.parser == "manga-shi" and exc.response.status_code == 404
                    and "/chapters/" in url and re.search(r"[?&]page=(?:[2-9]|[1-9][0-9]+)(?:&|$)", url)):
                return "", url
            raise
        if (
            self.parser == "mangatown"
            and re.fullmatch(r"/manga/[^/]+/?", urlsplit(url).path)
            and urlsplit(final).path.rstrip("/") == "/search"
        ):
            # A missing title can redirect to search and end in HTTP 200.
            # Keep it out of sync so that it cannot hide the saved releases.
            raise SourceTitleRedirectedToSearch("MangaTown title redirected to search")
        return data.decode(self.source.data.get("encoding") or "utf-8", errors="replace"), final

    def _keep_page(self, text, final) -> None:
        # Kept from the title page only: the chapter-list pages fetched
        # afterwards would otherwise overwrite it. See manga() below.
        path = urlsplit(final).path
        manga_page = (
            self.parser in {"mangabuff", "mangahere", "mangatown", "mangarawclub"}
            and re.fullmatch(r"/manga/[^/]+/?", path)
        )
        hentai2read_page = (
            self.parser == "hentai2read"
            and re.fullmatch(r"/[^/]+/?", path)
        )
        weebcentral_page = (
            self.parser == "weebcentral"
            and re.fullmatch(r"/series/[^/]+/[^/]+/?", path)
        )
        unicomics_page = (
            self.parser == "unicomics"
            and re.fullmatch(r"/comics/series/[^/]+/?", path)
        )
        if manga_page or hentai2read_page or unicomics_page or weebcentral_page:
            self.title_html = text
        if self.parser == "yaoipoisk" and urlsplit(final).path.endswith("/chaptersList"):
            self.chapter_list_html = text
        if self.parser == "mangarawclub" and re.fullmatch(
            r"/manga/[^/]+/all-chapters/?", urlsplit(final).path
        ):
            self.chapter_list_html = text

    def _unicomics_title_page_chapters(self) -> list[dict[str, str]]:
        """Read only issues which still have an online reader link.

        A UniComics series may keep a stale "read from the first issue" button
        after that issue has been removed. The old MWX recipe follows that
        button merely to discover the modal chapter list, so one missing first
        issue hides every later issue. The series page already carries the same
        availability decision on each card; parsing those links avoids probing
        dead issue URLs and does not resurrect description-only releases.
        """
        page = getattr(self, "title_html", "")
        starts = [match.start() for match in re.finditer(
            r'<div class="comic-card">', page
        )]
        chapters: list[dict[str, str]] = []
        for index, start in enumerate(starts):
            end = starts[index + 1] if index + 1 < len(starts) else len(page)
            card = page[start:end]
            link_match = re.search(
                r'<a href="([^"]*/comics/online/[^"]+)"[^>]*>\s*Читать онлайн\s*</a>',
                card,
                re.I,
            )
            if not link_match:
                continue
            link = urljoin(self.source.host, html.unescape(link_match.group(1)))
            names = [plain(value) for value in re.findall(
                r'<div class="comic-title-(?:ru|en)">(.*?)</div>', card, re.S
            )]
            title = " | ".join(name for name in names if name)
            chapters.append({
                "link": link,
                "title": title or urlsplit(link).path.rsplit("/", 1)[-1],
                "uniq": urlsplit(link).path.rsplit("/", 1)[-1],
            })
        return chapters

    def manga(self, url, *, include_chapters=True):
        # MangaBuff used to expose the complete list only after following the
        # title page's "Read" link, hence the legacy chapters_from_page recipe.
        # The title response now contains the authoritative (and lazily
        # expanded above) list, while the reader page contains only a handful
        # of navigation links. Feeding that reader page to add_chapter makes
        # every healthy title look empty. Restore the recipe after each call
        # so repeated calls on one engine still see its original config.
        manga_section = self.source.data.get("manga_complete")
        chapter_page = None
        if (
            self.parser == "mangabuff"
            and include_chapters
            and isinstance(manga_section, dict)
        ):
            chapter_page = manga_section.pop("chapters_from_page", None)
        try:
            try:
                result = super().manga(url, include_chapters=include_chapters)
            finally:
                if chapter_page is not None:
                    manga_section["chapters_from_page"] = chapter_page
            if self.parser == "mangabuff" and include_chapters:
                for chapter in result.get("chapters", ()):
                    chapter["published_at"] = self._mangabuff_publication_dates.get(
                        normalize_public_url(chapter.get("link", ""), self.hosts or frozenset()),
                        "",
                    )
        except httpx.HTTPStatusError as exc:
            request_path = urlsplit(str(exc.request.url)).path
            chapters = (
                self._unicomics_title_page_chapters()
                if (
                    include_chapters
                    and self.parser == "unicomics"
                    and exc.response.status_code == 404
                    and request_path.startswith("/comics/online/")
                )
                else []
            )
            if not chapters:
                raise
            result = super().manga(url, include_chapters=False)
            result["chapters"] = chapters
        except ParserError as exc:
            # These sites keep valid title cards after removing every chapter
            # and say so explicitly in the HTML. An empty publication is a
            # successful answer, not a broken recipe worth disabling and
            # reporting to Telegram.
            empty_markers = {
                "hentai2read": (
                    "No chapters found for this manga!",
                    "it's not available for reading",
                ),
                "mangabuff": (">Нет глав</button>",),
                "mangahere": ("No Chapters.",),
                "mangatown": (
                    "No Manga Chapter",
                    "has been licensed, it is not available in MangaTown",
                ),
                "weebcentral": ("This series is currently unavailable",),
            }
            title_html = getattr(self, "title_html", "").casefold()
            source_declares_empty = any(
                marker.casefold() in title_html
                for marker in empty_markers.get(self.parser, ())
            )
            yaoipoisk_empty = (
                self.parser == "yaoipoisk"
                and "chapters-infinite-pagination" in getattr(self, "chapter_list_html", "")
                and "chapter-item" not in getattr(self, "chapter_list_html", "")
            )
            mangarawclub_empty = (
                self.parser == "mangarawclub"
                and 'class="chapter-list"' in getattr(self, "chapter_list_html", "")
                and "data-chapterno" not in getattr(self, "chapter_list_html", "")
            )
            # Some sources occasionally answer a title request with a temporary
            # 200 page that contains neither the chapter container nor one of
            # the explicit empty/licensed messages above. The generic engine can
            # only report "no chapters", which chapter_refresh treats as a
            # permanent parser defect. A page without the recipe's own anchor
            # proves no such thing: retry it instead of parking the pair.
            unrecognized_title_page = (
                self.parser in {"hentai2read", "mangahere", "mangakatana", "mangatown"}
                and "главы не найдены" in str(exc)
                and not source_declares_empty
                and self._chapter_list_anchor().casefold() not in title_html
            )
            if unrecognized_title_page:
                raise UnexpectedSourcePageError(
                    f"{self.parser}: временная страница не содержит блока глав"
                ) from exc
            if (
                include_chapters
                and "главы не найдены" in str(exc)
                and (
                    source_declares_empty
                    or yaoipoisk_empty
                    or mangarawclub_empty
                )
            ):
                result = super().manga(url, include_chapters=False)
                result["chapters"] = []
            else:
                raise
        if self.parser == "mangabuff":
            # MangaBuff lists alternative names in a block no recipe field
            # addresses, and import duplicate detection
            # (app/scripts/import_mwx_title.py) reads alt_titles to decide
            # whether a work is already in the catalogue.
            block = re.search(r'<h3 class="manga__name-alt">(.*?)</h3>',
                              getattr(self, "title_html", ""), re.S)
            result["alt_titles"] = [
                html.unescape(name).strip() for name in
                re.findall(r"<span>(.*?)</span>", block.group(1) if block else "", re.S)
            ]
            # The recipe has add_tags and no add_genres, so the engine leaves
            # genres empty -- and mwx_metadata builds the snapshot from genres
            # alone. The /genres/ links are the genre subset of a tag block
            # that also carries two dozen content labels.
            result["genres"] = list(dict.fromkeys(
                html.unescape(name).strip() for name in re.findall(
                    r'<a href="https://mangabuff\.ru/genres/[^"]+" class="tags__item">([^<]+)</a>',
                    getattr(self, "title_html", ""))))
        if self.parser in {"mangapoisk", "unicomics", "mangarawclub", "weebcentral"}:
            # These recipes extract genre/category links into tags. The neutral
            # snapshot consumes genres, so carry those labels across this boundary.
            # Keep tags intact and let metadata_snapshot validate/bound the list.
            result["genres"] = [
                *result.get("genres", []), *result.get("tags", []),
            ]
        return result

    def chapter(self, url):
        if self.parser == "mangapoisk":
            text, _ = self.fetch(url, self.source.data["chapter_complete"])
            decoded = html.unescape(text)
            page_url = r'(https://static[23]\.mangapoisk\.(?:dev|net|me)/pages/[^"\\]+)'
            links = re.findall(r'"link":"' + page_url + '"', decoded)
            if not links:
                links = re.findall(r'\ssrc="' + page_url + '"', decoded)
            pages = list(dict.fromkeys(canonical_mwx_url(self.parser, link) for link in links))
            if not 1 <= len(pages) <= 500:
                raise ParserError("MangaPoisk chapter has no valid embedded page list")
            return pages
        if self.parser != "unicomics":
            return super().chapter(url)
        text, final = self.fetch(url, self.source.data["chapter_complete"])
        paginator = re.search(r'new Paginator\("paginator1",\s*(\d+),\s*\d+,\s*\d+,\s*"([^"]+)"', text)
        if not paginator or not 1 <= int(paginator.group(1)) <= 500:
            raise ParserError("Invalid UniComics page count")
        from urllib.parse import urljoin
        from app.vendor.mwx.engine import get_string
        section = self.source.data["page_complete"]
        pages = []
        for index in range(1, int(paginator.group(1)) + 1):
            page, base = (text, final) if index == 1 else self.fetch(urljoin(final, paginator.group(2)) + str(index), section)
            image = get_string(page, section["image"])
            if not image:
                raise ParserError(f"UniComics page {index} has no image")
            pages.append(urljoin(base, image))
        return pages

    def close(self):
        # The jar this engine ends with is worth more than the one it started
        # with: the site pushes the session's expiry forward on every response.
        # With the deadline, so an operation that has already run out of time
        # drops the refreshed expiry instead of waiting for the lock: this runs
        # in the `finally` of every entry point, still holding the slot.
        self.session.remember(self._generation, self.client.cookies.jar,
                              deadline=self.deadline)
        self.client.close()


class MwxChapterProvider:
    # An MWX source reports a title's name, cover, authors, status and tags off
    # its own catalogue page, which is everything a catalogue row is made of --
    # and the cover, the part a reader actually sees missing, is re-served from
    # our own proxy rather than hotlinked, so it survives the source.
    may_create_titles = True

    def __init__(self, spec: dict):
        self.spec = spec
        self.parser = spec["parser"]
        self.key = "mwx-" + self.parser
        self.name = spec["name"]
        self.language = spec["language"]
        self.html_hosts = frozenset(spec["html_hosts"])
        # html_hosts stays exact on purpose: it is the identity side -- its
        # normalized URLs become SourceTitleMapping.source_title_id -- and it
        # also normalizes URLs arriving from the database and from callers.
        # Only image CDNs shard.
        known = {"image_hosts", "image_host_shards", "cover_hosts", "cover_host_shards"}
        unknown = {key for key in spec
                   if (key.startswith("image_host") or key.startswith("cover_host")) and key not in known}
        if unknown:
            raise ValueError(f"{self.key}: unrecognised image host keys {sorted(unknown)}")
        self.image_hosts = HostAllowList.from_spec(spec["image_hosts"], spec.get("image_host_shards", ()))
        # Covers come from their own CDN at nine of the eighteen sources, and
        # mangatown serves its covers from mangahere's, so this cannot be
        # derived from image_hosts -- it is its own observed list.
        self.cover_hosts = HostAllowList.from_spec(spec["cover_hosts"], spec.get("cover_host_shards", ()))
        self.capabilities = ProviderCapabilities(provides_pages=True, allows_embedding=False,
            allows_proxying=True, supported_languages=frozenset({self.language}), chapter_page_size=None)
        settings = get_settings()
        # Two budgets, not one: html_hosts and image_hosts are different
        # machines for all but three of the sources. The image side is taken in
        # the API layer (app/api/mwx.py), where the blocking fetch is called.
        self.limits = SourceLimits.create(
            html=settings.MWX_SOURCE_HTML_CONCURRENCY,
            image=settings.MWX_SOURCE_IMAGE_CONCURRENCY,
        )
        # Derived from the semaphore rather than configured, so the pool can
        # never quietly become a third ceiling below the one that is supposed
        # to bind. The headroom absorbs a connection being replaced while its
        # slot is still held.
        self.image_client = SourceImageClient(
            connections=settings.MWX_SOURCE_IMAGE_CONCURRENCY + 4,
            keepalive=settings.MWX_SOURCE_IMAGE_CONCURRENCY,
        )
        # One identity per source, outliving the engines. Every provider gets
        # one so the four construction sites below stay free of per-parser
        # conditionals; for a source without a login it never signs in and
        # hands out an empty jar. See mwx_session.MwxSession.
        self.session = MwxSession()
        self._config: dict | None = None

    def _source_config(self) -> dict:
        """Parsed once per provider: load_source re-reads and re-parses JSON.

        Cheap while this ran in a thread, a blocking file read on the event
        loop once the image path went async -- twenty times a chapter.
        """
        if self._config is None:
            self._config = load_source(self.parser, PARSER_DIR).data
        return self._config

    def _engine(self, *, budget: float) -> MwxEngine:
        """Every entry point below runs in a thread, so every one gets a budget.

        Built here rather than four times over: the fifth entry point is the
        one that would forget, and an engine without a deadline is exactly the
        thread that holds a source's slot for hours.
        """
        return MwxEngine(self.parser, hosts=self.html_hosts, session=self.session,
                         deadline=time.monotonic() + budget)

    def _run(self, operation, url, **kwargs):
        engine = self._engine(budget=MWX_WALK_BUDGET_SECONDS)
        try:
            url = canonical_mwx_url(self.parser, url)
            result = getattr(engine, operation)(normalize_public_url(url, self.html_hosts), **kwargs)
            if operation == "manga" and self.parser == "mangapoisk":
                result["link"] = mwx_url_identity(self.parser, result["link"])
            return result
        finally:
            engine.close()

    async def get_metadata(self, url, *, include_chapters=True):
        return await run_blocking(
            self._run, "manga", url, include_chapters=include_chapters,
            slot=self.limits.html_slots, timeout=MWX_OPERATION_TIMEOUT_SECONDS,
        )

    async def catalog_metadata(self, source_title_id, *, fallback_title=None):
        # Imported here and not at module scope because `mwx_metadata` imports
        # this class to recognise its own providers, and the snapshot builder
        # reaches into `self.language` and `self.spec`.
        from app.services.mwx_metadata import metadata_snapshot

        metadata = await self.get_metadata(source_title_id, include_chapters=False)
        # The parser's normalized `link`, not the URL we asked with: the two
        # differ for a source that redirects, and the mapping has to be keyed
        # by the one `get_chapters` will be handed back later.
        return CatalogMetadata(
            source_title_id=metadata["link"],
            snapshot=metadata_snapshot(self, metadata),
            raw=metadata,
        )

    def _rating(self, url):
        engine = self._engine(budget=MWX_SINGLE_FETCH_BUDGET_SECONDS)
        try:
            section = engine.source.data.get("manga_complete")
            if isinstance(section, list):
                section = section[0]
            if not isinstance(section, dict):
                return None
            url = canonical_mwx_url(self.parser, url)
            page, _ = engine.fetch(normalize_public_url(url, self.html_hosts), section)
            return aggregate_rating_from_html(page)
        finally:
            engine.close()

    async def get_rating(self, url):
        return await run_blocking(
            self._rating, url,
            slot=self.limits.html_slots, timeout=MWX_OPERATION_TIMEOUT_SECONDS,
        )

    def _catalog(self, max_pages, start_page):
        engine = self._engine(budget=MWX_WALK_BUDGET_SECONDS)
        try:
            rows = engine.catalog(max_pages=max_pages, start_page=start_page)
            if self.parser == "mangapoisk":
                for row in rows:
                    row["link"] = mwx_url_identity(self.parser, row["link"])
            return rows
        finally:
            engine.close()

    async def get_catalog(self, max_pages=1, start_page=1):
        # No timeout of its own: mwx_catalog bounds this at 90s, and a second
        # ceiling here would only decide which of the two reports the failure.
        return await run_blocking(
            self._catalog, max_pages, start_page, slot=self.limits.html_slots
        )

    @property
    def supports_title_search(self):
        section = load_source(self.parser, PARSER_DIR).data.get("manga_search_complete")
        return (
            isinstance(section, dict)
            and isinstance(section.get("add_manga"), dict)
            and "$query$" in str(section.get("search_link", ""))
            and str(section.get("query_type", "GET")).upper() == "GET"
        )

    async def search_titles(self, query: str, *, page: int = 1):
        if not self.supports_title_search:
            raise ParserError(f"{self.name}: поиск тайтлов не поддерживается")
        # Bounded by api/search.py at 12s; see get_catalog.
        rows = await run_blocking(self._search, query, slot=self.limits.html_slots)
        return tuple(SourceTitleCandidate(
            source_id=mwx_url_identity(self.parser, item["link"]),
            title=plain(item["title"]), cover_url=item.get("cover") or None,
        ) for item in rows)

    def _search(self, query):
        engine = self._engine(budget=MWX_SINGLE_FETCH_BUDGET_SECONDS)
        try:
            return engine.search(query)
        finally:
            engine.close()

    def chapters_from_metadata(self, metadata):
        chapters = metadata["chapters"]
        publication_now = datetime.now(timezone.utc)
        # Some UniComics series are a small ordered set of specials rather
        # than numbered issues (for example, a book followed by its artbook).
        # When every row is unnumbered, the source order is the only stable
        # identity it exposes. Mixed lists still go through the strict parser
        # below so one malformed card cannot silently renumber normal issues.
        if self.parser == "unicomics" and len(chapters) > 1:
            all_unnumbered = True
            for candidate in chapters:
                try:
                    chapter_number(candidate, parser=self.parser)
                except ParserError:
                    continue
                all_unnumbered = False
                break
            if all_unnumbered:
                return tuple(SourceChapter(
                    source_id=normalize_public_url(candidate["link"], self.html_hosts),
                    chapter_number=str(position),
                    language=self.language,
                    title=plain(candidate.get("title", "")),
                    pages_count=1,
                    published_at=mwx_published_at(
                        candidate.get("published_at"), now=publication_now,
                    ),
                ) for position, candidate in enumerate(chapters, 1))
        # UniComics sometimes appends a named epilogue after an otherwise
        # numbered run. The title and URL contain no issue number, but its
        # position after the highest numbered issue is explicit. Give these
        # recognised trailing releases decimal supplements without weakening
        # strict handling for arbitrary malformed cards.
        unicomics_trailing_numbers = {}
        if self.parser == "unicomics":
            regular_numbers = []
            for candidate in chapters:
                try:
                    candidate_number, _ = chapter_number(
                        candidate, single=len(chapters) == 1, parser=self.parser,
                    )
                    regular_numbers.append(Decimal(candidate_number))
                except ParserError:
                    continue
            if regular_numbers:
                base = max(regular_numbers)
                suffix = 1
                occupied = set(regular_numbers)
                for candidate in chapters:
                    label = plain(candidate.get("title", ""))
                    path = urlsplit(candidate.get("link", "")).path
                    if not re.search(r"(?:epilogue|epilog|эпилог)", f"{label} {path}", re.I):
                        continue
                    number = base + Decimal(suffix) / Decimal(10)
                    while number in occupied:
                        suffix += 1
                        number = base + Decimal(suffix) / Decimal(10)
                    unicomics_trailing_numbers[candidate.get("link", "")] = format(
                        number.normalize(), "f",
                    )
                    occupied.add(number)
                    suffix += 1
        items = {}
        numbers = set()
        number_urls = {}
        yaoipoisk_regular_numbers = set()
        if self.parser == "yaoipoisk":
            for candidate in chapters:
                path = urlsplit(candidate.get("link", "")).path
                if not re.search(r"/chapter/([1-9][0-9]+)-([1-9])/?$", path):
                    try:
                        yaoipoisk_regular_numbers.add(chapter_number(
                            candidate, single=len(chapters) == 1, parser=self.parser,
                        )[0])
                    except ParserError:
                        if is_unnumbered_extra(candidate, self.parser):
                            continue
                        raise
        for item in chapters:
            # Manga Geko includes a `coming_soon` card in the same collection
            # as real releases. It has no chapter identity and must not turn a
            # healthy title into a permanent parser failure.
            if is_placeholder_chapter(item, self.parser):
                continue
            url = mwx_url_identity(self.parser, normalize_public_url(item["link"], self.html_hosts))
            number = unicomics_trailing_numbers.get(item.get("link", ""))
            volume = None
            try:
                if number is None:
                    number, volume = chapter_number(
                        item, single=len(chapters) == 1, parser=self.parser,
                    )
            except ParserError:
                # MangaPoisk and YaoiPoisk publish unnumbered prose/bonus entries as
                # `[extra]`. They cannot be merged or ordered reliably, but one
                # such row must not discard hundreds of normal chapters.
                if is_unnumbered_extra(item, self.parser):
                    continue
                raise
            if self.parser == "yaoipoisk":
                # YaoiPoisk has occasional reversed identifiers such as
                # /chapter/45-4 rendered as "Том 45 Глава 4" between chapters
                # 44 and 46. Treat the large first component as the chapter;
                # otherwise it collides with the real chapter 4 and prevents
                # the entire title from syncing.
                reversed_id = re.search(r"/chapter/([1-9][0-9]+)-([1-9])/?$", urlsplit(url).path)
                if reversed_id and number == reversed_id.group(2) and volume == reversed_id.group(1):
                    if reversed_id.group(1) in yaoipoisk_regular_numbers:
                        # The normal publication exists too; this is a corrupt
                        # duplicate row from the source catalogue.
                        continue
                    number, volume = reversed_id.group(1), None
            release = SourceChapter(
                source_id=url,
                chapter_number=number,
                volume_number=volume,
                language=self.language,
                title=plain(item.get("title", "")),
                pages_count=1,
                published_at=mwx_published_at(item.get("published_at"), now=publication_now),
            )
            if number in numbers and url not in items:
                if self.parser == "mangarawclub":
                    previous_url = number_urls[number]
                    previous = items[previous_url]
                    corrected = re.search(
                        r"(?:^|[-_.\s])fix(?:ed)?(?:[-_.\s]|$)",
                        f"{release.title} {urlsplit(url).path}",
                        re.I,
                    )
                    previous_corrected = re.search(
                        r"(?:^|[-_.\s])fix(?:ed)?(?:[-_.\s]|$)",
                        f"{previous.title} {urlsplit(previous_url).path}",
                        re.I,
                    )
                    if corrected and not previous_corrected:
                        del items[previous_url]
                        items[url] = release
                        number_urls[number] = url
                        continue
                    if previous_corrected and not corrected:
                        continue
                    # Manga Geko also republishes old chapters without a
                    # `fixed` marker. Its feed is newest-first, so the first
                    # row is the current release and the later row is its
                    # obsolete duplicate. One such re-upload must not stop
                    # every chapter on the title from refreshing.
                    continue
                # MangaPoisk occasionally repeats a normal chapter under an
                # incorrect volume. Weeb Central prepends newer editions of a
                # few chapters before its complete feed. Both lists are
                # canonical-first, so retain the first release instead of
                # making a valid title fail as ambiguous.
                if self.parser in DUPLICATE_CHAPTER_SOURCES:
                    continue
                # These sites contain two numbering schemes. Most titles use a
                # normal global chapter number, but some restart at chapter 1
                # in every volume. Once that pattern is proven by a collision,
                # the page order is the only global identity the source gives
                # us. Their feeds are newest-first, so reverse them and assign
                # the publication sequence used by other sources.
                if self.parser in VOLUME_LOCAL_CHAPTER_SOURCES:
                    ordered = []
                    seen_urls = set()
                    for position, candidate in enumerate(reversed(chapters), 1):
                        candidate_url = normalize_public_url(candidate["link"], self.html_hosts)
                        if candidate_url in seen_urls:
                            continue
                        seen_urls.add(candidate_url)
                        try:
                            _, candidate_volume = chapter_number(
                                candidate, single=len(chapters) == 1, parser=self.parser,
                            )
                        except ParserError:
                            candidate_volume = None
                        ordered.append(SourceChapter(
                            source_id=candidate_url,
                            chapter_number=str(len(ordered) + 1),
                            volume_number=candidate_volume,
                            language=self.language,
                            title=plain(candidate.get("title", "")),
                            pages_count=1,
                            published_at=mwx_published_at(
                                candidate.get("published_at"), now=publication_now,
                            ),
                        ))
                    return tuple(ordered)
                raise ParserError(f"Ambiguous chapter number {number}; source needs an adapter")
            items[url] = release
            numbers.add(number)
            number_urls[number] = url
        return tuple(items.values())

    async def get_chapters(self, source_title_id, *, languages, limit=100, offset=0):
        if languages and self.language not in languages:
            return ChapterBatch((), 0)
        items = self.chapters_from_metadata(await self.get_metadata(source_title_id))
        return ChapterBatch(items[offset:offset + limit], len(items))

    async def get_pages(self, source_chapter_id):
        # Bounded by catalog.get_source_release_pages at 12s; see get_catalog.
        pages = await run_blocking(
            self._run, "chapter", source_chapter_id, slot=self.limits.html_slots
        )
        return ChapterPages(source_chapter_id, tuple(self.image_url(url, source_chapter_id) for url in pages))

    def image_url(self, url, chapter_url):
        url = canonical_mwx_url(self.parser, url)
        chapter_url = canonical_mwx_url(self.parser, chapter_url)
        url = normalize_public_url(url, self.image_hosts)
        chapter_url = normalize_public_url(chapter_url, self.html_hosts)
        settings = get_settings()
        token = jwt.encode({"url": url, "chapter": chapter_url, "source": self.key,
            "aud": "mwx-image", "exp": int(time.time()) + 3600}, settings.SECRET_KEY, algorithm="HS256")
        parts = urlsplit(settings.NYORA_IMAGE_PUBLIC_URL)
        origin = f"{parts.scheme}://{parts.netloc}" if parts.netloc else ""
        return f"{origin}/api/mwx/images/{token}"

    async def fetch_image(self, url, chapter_url):
        url = canonical_mwx_url(self.parser, url)
        chapter_url = canonical_mwx_url(self.parser, chapter_url)
        normalize_public_url(chapter_url, self.html_hosts)
        config = self._source_config()
        headers = source_headers(config, config.get("chapter_complete"))
        return await fetch_public_async(self.image_client.get(), url, hosts=self.image_hosts,
                                        headers=headers, image=True)

    def normalize_cover_url(self, url):
        return normalize_public_url(canonical_mwx_url(self.parser, url), self.cover_hosts)

    async def fetch_cover(self, url, title_url):
        url = self.normalize_cover_url(url)
        title_url = canonical_mwx_url(self.parser, title_url)
        normalize_public_url(title_url, self.html_hosts)
        config = self._source_config()
        # Cover CDNs are rarely the chapter image hosts, which is why this list
        # is separate -- but it is a list. The URL is chosen by the parsed title
        # page, so without one a source decides what bytes this origin serves,
        # and nginx holds a cover for a week: an unchecked answer outlives the
        # request that fetched it. The source Referer keeps hotlink-protected
        # covers working.
        headers = source_headers(config, referer=config["host"])
        return await fetch_public_async(self.image_client.get(), url, hosts=self.cover_hosts,
                                        headers=headers, image=True)

    async def close(self):
        await self.image_client.aclose()


def build_mwx_providers():
    return tuple(MwxChapterProvider(spec) for spec in json.loads(MANIFEST.read_text("utf-8")) if spec.get("enabled"))


class MwxSearchProvider:
    """One expandable search facade over all enabled MWX resources."""

    key = "mwx"
    name = "MWX"

    def __init__(self, providers):
        self._providers = {
            provider.parser: provider for provider in providers
            if provider.supports_title_search
        }

    def sources(self):
        return tuple({
            "key": parser,
            "name": provider.name,
            "language": provider.language,
        } for parser, provider in sorted(self._providers.items()))

    def get_source(self, source: str):
        try:
            return self._providers[source]
        except KeyError as exc:
            raise LookupError(f"MWX source {source!r} is not available for search") from exc

    async def search_titles(self, query: str, *, source: str, page: int = 1):
        return await self.get_source(source).search_titles(query, page=page)
