"""Durable public-visibility decisions for catalogue titles.

Source ratings are useful evidence, but several sources label explicit works as
safe.  This module is the second, source-independent gate: it inspects every
piece of text we store and quarantines a title before any public surface can
return it.  Administrators can override false positives without rewriting the
source metadata that caused them.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from typing import Iterable

from sqlalchemy import and_

from app.models.models import Title
from app.services.content_rating import PUBLIC_VALUES

PUBLIC = "public"
QUARANTINED = "quarantined"
BLOCKED = "blocked"
STATUSES = (PUBLIC, QUARANTINED, BLOCKED)

# These are unambiguous catalogue/content labels.  `sex` is deliberately a
# title-only signal: prose can discuss sex education, discrimination or sexual
# violence without being pornography, while a work carrying SEX as one of its
# names should be reviewed before publication.
FORBIDDEN_TERMS = (
    "hentai", "хентай", "ヘンタイ",
    "porn", "porno", "pornographic", "pornography",
    "порно", "порнография", "порнографический", "порнографическая",
    "erotica", "erotic", "эротика", "эротический", "эротическая",
    "smut", "incest", "инцест",
)
TITLE_ONLY_TERMS = ("sex", "секс")
SOURCE_TEXT_FIELDS = (
    "title", "localized_title", "localized_titles", "alt_titles",
    "description", "genres", "tags",
)


def _normalise(value: object) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).casefold().replace("ё", "е")


def _pattern(terms: Iterable[str], *, allow_compound: bool = False) -> re.Pattern[str]:
    alternatives = []
    for term in sorted(terms, key=len, reverse=True):
        escaped = re.escape(_normalise(term)).replace(r"\ ", r"\s+")
        alternatives.append(escaped)
    suffix = "" if allow_compound else r"(?!\w)"
    return re.compile(r"(?<!\w)(?:" + "|".join(alternatives) + r")" + suffix, re.IGNORECASE)


FORBIDDEN_PATTERN = _pattern(FORBIDDEN_TERMS, allow_compound=True)
TITLE_ONLY_PATTERN = _pattern(TITLE_ONLY_TERMS)


def _strings(value: object) -> Iterable[str]:
    if isinstance(value, str):
        if value.strip():
            yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            yield from _strings(item)


def has_forbidden_name(*values: object) -> bool:
    return any(
        TITLE_ONLY_PATTERN.search(_normalise(text))
        or FORBIDDEN_PATTERN.search(_normalise(text))
        for value in values
        for text in _strings(value)
    )


def _source_strings(snapshots: Iterable[object]) -> Iterable[str]:
    """Ignore transport fields such as source URLs, hosts and cover URLs."""
    for snapshot in snapshots:
        if not isinstance(snapshot, dict):
            continue
        for field in SOURCE_TEXT_FIELDS:
            yield from _strings(snapshot.get(field))


def find_forbidden_content(
    title: Title,
    *,
    genre_names: Iterable[object] | None = None,
    source_snapshots: Iterable[object] | None = None,
) -> list[dict[str, str]]:
    """Return compact, auditable evidence without storing whole source texts."""
    fields: list[tuple[str, object, re.Pattern[str]]] = [
        ("title", title.title, TITLE_ONLY_PATTERN),
        ("localized_title", title.localized_titles or {}, TITLE_ONLY_PATTERN),
        ("alternative_title", title.alt_titles or [], TITLE_ONLY_PATTERN),
    ]
    # Every field also gets the unambiguous vocabulary.
    fields += [
        ("title", title.title, FORBIDDEN_PATTERN),
        ("localized_title", title.localized_titles or {}, FORBIDDEN_PATTERN),
        ("alternative_title", title.alt_titles or [], FORBIDDEN_PATTERN),
        ("description", title.description or "", FORBIDDEN_PATTERN),
        ("genre", list(genre_names if genre_names is not None else (
            genre.name for genre in getattr(title, "genres", [])
        )), FORBIDDEN_PATTERN),
    ]
    hits: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for field, raw, pattern in fields:
        for text in _strings(raw):
            match = pattern.search(_normalise(text))
            if not match:
                continue
            key = (field, match.group(0))
            if key in seen:
                continue
            seen.add(key)
            hits.append({"field": field, "term": match.group(0), "excerpt": text[:240]})
            if len(hits) >= 20:
                return hits
    for text in _source_strings(source_snapshots or []):
        match = FORBIDDEN_PATTERN.search(_normalise(text))
        if not match:
            continue
        key = ("source_metadata", match.group(0))
        if key in seen:
            continue
        seen.add(key)
        hits.append({"field": "source_metadata", "term": match.group(0), "excerpt": text[:240]})
        if len(hits) >= 20:
            break
    return hits


def apply_automatic_moderation(
    title: Title,
    *,
    genre_names: Iterable[object] | None = None,
    source_snapshots: Iterable[object] | None = None,
) -> list[dict[str, str]]:
    hits = find_forbidden_content(
        title, genre_names=genre_names, source_snapshots=source_snapshots,
    )
    title.moderation_checked_at = datetime.now(timezone.utc)
    if title.moderation_override:
        return hits
    title.moderation_status = QUARANTINED if hits else PUBLIC
    title.moderation_reason = "forbidden_metadata" if hits else None
    title.moderation_evidence = hits
    return hits


def public_title_clause():
    """One SQL policy for catalogue, search, profiles, feeds and the reader."""
    return and_(
        Title.content_rating.in_(PUBLIC_VALUES),
        Title.moderation_status == PUBLIC,
    )


def is_title_public(title: Title) -> bool:
    return (
        title.content_rating in PUBLIC_VALUES
        and title.moderation_status == PUBLIC
    )
