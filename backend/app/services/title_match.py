"""Deciding which local title a source card is, and how sure we are of it.

Matching by name alone answers "could this be the same work" and nothing more.
Two works called "Hero" collide, and the collision used to be handed to an
administrator as a bare pair of ids. The scoring below adds the facts that
actually separate them -- author, description, genres, status -- so the same
pair arrives ranked, with the reason attached, and the cases where one
candidate is far ahead of the rest never reach the queue at all.

What the score must never do is read a contradiction into two sites that are
merely writing in different alphabets, because a queue entry decided that way
would be decided by the source's language rather than by the work.

The same comparison answers the queue's other question. Often enough the source
card is not ambiguous at all and the two local candidates are one work the
catalogue imported twice, in which case no choice between them is the right
one and the pair itself is what has to be fixed.

The weights come from measuring the catalogue rather than from taste: over
~5000 confirmed source-to-title pairs the description separates strongly
(median trigram overlap 0.71 against 0.01 for pairs known to be different),
genres barely (0.05 against 0.00) and status agrees on only three quarters of
true pairs. That is why a description can carry a decision, genres and status
can only break a tie, and nothing here subtracts for a missing value: a
quarter of genuinely identical works describe themselves differently on two
sites, and penalising them would bury the right answer.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.models.models import Title
from app.services.authors import author_keys

# Below this length a latin name carries no weight on its own. Measured over
# the catalogue: a key of seven characters or fewer points at more than one
# unrelated title in 5.4%-26% of cases against 0.7%-4% for longer ones,
# because "Hero", "Emma" and "Again" are names many works share. Writing
# systems without an alphabet are exempt -- four Japanese characters already
# spell out a phrase.
WEAK_NAME_LENGTH = 8

# What each signal is worth. A name can never reach the auto-accept threshold
# by itself: an exact title is precisely the evidence a collision already has.
NAME_EXACT = 0.45
NAME_PARTIAL = 0.30
NAME_WEAK = 0.15
AUTHOR_AGREE = 0.30
AUTHOR_CONFLICT = -0.25
DESCRIPTION_WEIGHT = 0.30
GENRE_AGREE = 0.05
STATUS_AGREE = 0.05

# Overlap below which two texts are not saying the same thing. Set above the
# ninth decile of pairs known to be different (0.151), so noise cannot score.
DESCRIPTION_FLOOR = 0.30
GENRE_FLOOR = 0.30

# A leader is taken without asking only when it is both convincing on its own
# and clearly ahead of the runner-up. Either alone is not enough: two copies of
# the same metadata score identically, and a lone mediocre candidate is exactly
# the case a human should see.
AUTO_ACCEPT_SCORE = 0.70
AUTO_ACCEPT_MARGIN = 0.25

# Which alphabet a text is written in. A Russian summary and an English one
# share no trigrams whatever they say, and "Такаги Ясуо" and "Yasuo Takagi" are
# one person spelled in two systems. Comparing across systems answers a
# question that was never asked, so these signals report "no data" instead --
# which costs the candidate nothing and, more importantly, proves nothing
# against it.
_SCRIPTS = (
    ("cyrillic", re.compile(r"[\u0400-\u04FF]")),
    ("cjk", re.compile(r"[\u3040-\u30FF\u4E00-\u9FFF\uAC00-\uD7AF]")),
    ("latin", re.compile(r"[A-Za-z]")),
)


def dominant_script(value: str | None) -> str | None:
    """The writing system most of a text is in, or None when it has no letters."""
    if not value:
        return None
    counts = [(len(pattern.findall(value)), name) for name, pattern in _SCRIPTS]
    found, name = max(counts)
    return name if found else None


def comparable_text(left: str | None, right: str | None) -> bool:
    """Whether comparing these two texts can mean anything at all."""
    return dominant_script(left) == dominant_script(right)


def normalized_name(value: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value).casefold())


def is_weak_name(key: str) -> bool:
    return len(key) < WEAK_NAME_LENGTH and key.isascii()


def title_names(title: Title) -> set[str]:
    values = [title.title, *(title.localized_titles or {}).values()]
    for alternative in title.alt_titles or []:
        values.extend(alternative.values() if isinstance(alternative, dict) else [alternative])
    return {normalized_name(value) for value in values if isinstance(value, str) and normalized_name(value)}


def author_index_for(titles) -> dict[int, set[str]]:
    return {title.id: author_keys(author.name for author in title.authors) for title in titles}


def group_key_for(snapshot: dict | None, fallback: str | None) -> str | None:
    """The name under which every source card for one work is filed together.

    Normalised rather than literal: four sites spell the same work four ways,
    and an administrator should answer the question once.
    """
    name = (snapshot or {}).get("title") or fallback or ""
    return normalized_name(name) or None


def match_local_titles(snapshot: dict, name_index: dict, authors_by_title: dict) -> set[int]:
    """The local titles one source card could be.

    A name is the primary evidence, but the short latin ones are shared by
    unrelated works, so a card matching on nothing else has to agree about the
    author too. Agreement only ever narrows an existing set, and an empty
    result falls back to the wider one: an author the source did not publish
    must leave the case for an administrator rather than quietly become a
    second copy of a title the catalogue already has.
    """
    strong: set[int] = set()
    weak: set[int] = set()
    for name in snapshot["alt_titles"]:
        key = normalized_name(name)
        if not key:
            continue
        found = name_index.get(key, set())
        if is_weak_name(key):
            weak |= found
        else:
            strong |= found
    matches = strong or weak
    if len(matches) < 2:
        return matches
    keys = author_keys(snapshot.get("authors"))
    if not keys:
        return matches
    agreed = {title_id for title_id in matches if authors_by_title.get(title_id, set()) & keys}
    return agreed or matches


def _trigrams(value: str | None) -> set[str]:
    if not value:
        return set()
    text = re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", value).casefold()).strip()
    return {text[index:index + 3] for index in range(len(text) - 2)}


def jaccard(left: set, right: set) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def description_overlap(left: str | None, right: str | None) -> float:
    """How much two summaries are the same text, from 0 to 1."""
    return jaccard(_trigrams(left), _trigrams(right))


@dataclass
class MatchScore:
    """One candidate title, its score, and what produced it."""

    title_id: int
    score: float
    signals: dict[str, str]

    def as_dict(self) -> dict:
        return {"title_id": self.title_id, "score": round(self.score, 3), "signals": self.signals}


def _name_signal(snapshot: dict, names: set[str]) -> tuple[str, float]:
    shared = {key for name in snapshot.get("alt_titles", [])
              if (key := normalized_name(name)) and key in names}
    if not shared:
        return "none", 0.0
    primary = normalized_name(snapshot.get("title") or "")
    if primary in shared and not is_weak_name(primary):
        return "exact", NAME_EXACT
    if any(not is_weak_name(key) for key in shared):
        return "partial", NAME_PARTIAL
    return "weak", NAME_WEAK


def _compared(left, right, agreed: bool) -> str:
    """How to report a signal one side may simply not know."""
    if not left or not right:
        return "unknown"
    return "match" if agreed else "differ"


def score_match(snapshot: dict, title: Title) -> MatchScore:
    """How well the source card and this local title agree, in [0, 1]."""
    signals: dict[str, str] = {}
    signals["name"], score = _name_signal(snapshot, title_names(title))

    source_names = snapshot.get("authors") or []
    local_names = [author.name for author in title.authors]
    source_authors = author_keys(source_names)
    local_authors = author_keys(local_names)
    agreed = bool(source_authors & local_authors)
    signals["authors"] = _compared(source_authors, local_authors, agreed)
    if signals["authors"] == "differ" and not comparable_text(
            " ".join(source_names), " ".join(local_names)):
        signals["authors"] = "unknown"
    if signals["authors"] == "match":
        score += AUTHOR_AGREE
    elif signals["authors"] == "differ":
        score += AUTHOR_CONFLICT

    overlap = jaccard(_trigrams(snapshot.get("description")), _trigrams(title.description))
    signals["description"] = _compared(
        snapshot.get("description"), title.description, overlap >= DESCRIPTION_FLOOR)
    if not comparable_text(snapshot.get("description"), title.description):
        signals["description"] = "unknown"
    if signals["description"] == "match":
        score += DESCRIPTION_WEIGHT * overlap

    source_genres = {name.casefold() for name in snapshot.get("genres") or []}
    local_genres = {genre.name.casefold() for genre in title.genres}
    genre_overlap = jaccard(source_genres, local_genres)
    signals["genres"] = _compared(source_genres, local_genres, genre_overlap >= GENRE_FLOOR)
    if signals["genres"] == "match":
        score += GENRE_AGREE

    signals["status"] = _compared(
        snapshot.get("status"), title.status, snapshot.get("status") == title.status)
    if signals["status"] == "match":
        score += STATUS_AGREE

    return MatchScore(title_id=title.id, score=min(1.0, max(0.0, score)), signals=signals)


def title_snapshot(title: Title) -> dict:
    """A local title in the shape the matcher reads a source card in.

    So that two catalogue rows can be weighed against each other with the same
    rules that weigh a source against a row -- the question is the same one.
    """
    names = [title.title, *(title.localized_titles or {}).values()]
    for alternative in title.alt_titles or []:
        names.extend(alternative.values() if isinstance(alternative, dict) else [alternative])
    return {
        "title": title.title,
        "alt_titles": [name for name in names if isinstance(name, str) and name],
        "authors": [author.name for author in title.authors],
        "description": title.description,
        "genres": [genre.name for genre in title.genres],
        "status": title.status,
    }


def same_work(left: Title, right: Title) -> MatchScore | None:
    """Whether two catalogue rows are one work that was imported twice.

    Sharing a name proves nothing here: a shared name is what put both rows in
    front of an administrator in the first place, and half the queue is genuine
    namesakes. Nor does sharing an author, who wrote a dozen other books that
    are also in the catalogue -- measured against the real queue, a name plus an
    author proposed merging Fairy Tail into Fairy Megane, and a work into the
    anthology that reprinted it.

    What is left is one fact doing the work: the two rows tell the same story in
    the same words. A summary is the field a re-import copies verbatim from the
    page it was imported from, and the field a namesake never shares -- across
    the live queue it is what separates the fan-coloured second copy of a work
    from the other book by its author.

    Deliberately silent about the pair nobody can settle from the two rows
    alone. A row with a name and no other fact is as much a namesake as a
    duplicate, and guessing would propose destroying a work to save a lookup.
    """
    match = score_match(title_snapshot(left), right)
    if match.signals["name"] == "none" or match.signals["description"] != "match":
        return None
    if match.signals["authors"] == "differ":
        return None
    return match


def rank_matches(snapshot: dict, titles) -> list[MatchScore]:
    """Every candidate, best first. Ties break on id so a page does not shuffle."""
    scored = [score_match(snapshot, title) for title in titles]
    return sorted(scored, key=lambda match: (-match.score, match.title_id))


def confident_leader(ranked: list[MatchScore]) -> int | None:
    """The candidate that needs no administrator, or None if the queue must decide."""
    if len(ranked) < 2:
        return ranked[0].title_id if ranked else None
    leader, runner_up = ranked[0], ranked[1]
    if leader.score >= AUTO_ACCEPT_SCORE and leader.score - runner_up.score >= AUTO_ACCEPT_MARGIN:
        return leader.title_id
    return None
