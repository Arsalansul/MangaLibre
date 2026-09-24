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
from collections import defaultdict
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
EDITION_CONFLICT = -0.25

# A qualifier the catalogue writes into a title to say which release the row
# holds. "Toriko" and "Toriko (Official Colored)" are one story in two
# editions, and every other signal says so: same name, same author, same
# summary, identical score. The queue is then asked to choose between two rows
# it has been given no way to tell apart, which is the single largest shape of
# tie in it.
#
# A source naming the work plainly means the plain row. That is the whole of
# the rule, and it is worth as much as an author conflict because it says the
# same kind of thing -- this row is not the thing being described. Absence is
# evidence here, so an empty set of qualifiers is a value and not a gap.
_EDITION = re.compile(
    r"\b(fan\s*colou?red|official\s*colou?red|digital\s*colou?red|colou?red"
    r"|colou?r\s*ban|full\s*colou?r|pre-?serialization|doujinshi|remake"
    r"|remastered|reprint|omnibus|kanzenban|bunkoban|shinsouban"
    r"|web\s*comic|webcomic|webtoon\s*version|light\s*novel|novel|anthology)\b",
    re.IGNORECASE,
)

# The bracket a catalogue puts on the end of a title to say which release the
# row is: "(Promo)", "(Book Version)", "(Oneshot)", "(Season 3)", "(Magazine)".
# There is no vocabulary to learn -- every site invents its own words and a new
# one arrives with every import -- so what is recognised is the shape and the
# position, and the meaning is read from the company the row keeps. A bracket
# says nothing at all until the catalogue also holds the same title without it.
_QUALIFIER = re.compile(r"\s*[(\[][^()\[\]]{1,40}[)\]]\s*$")


def plain_name(value: object) -> str:
    """A title with every release bracket taken off the end of it."""
    if not isinstance(value, str):
        return ""
    while True:
        shorter = _QUALIFIER.sub("", value)
        if shorter == value:
            return normalized_name(value)
        value = shorter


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


def names_from(title, localized_titles, alt_titles) -> set[str]:
    """Every key a work can be found by, from the three columns that hold them.

    Takes values rather than a row so the index can be built from columns: an
    ORM instance is the expensive way to read three fields off 166241 rows.
    """
    values = [title, *(localized_titles or {}).values()]
    for alternative in alt_titles or []:
        values.extend(alternative.values() if isinstance(alternative, dict) else [alternative])
    return {normalized_name(value) for value in values if isinstance(value, str) and normalized_name(value)}


def title_names(title: Title) -> set[str]:
    return names_from(title.title, title.localized_titles, title.alt_titles)


def group_key_for(snapshot: dict | None, fallback: str | None) -> str | None:
    """The name under which every source card for one work is filed together.

    Normalised rather than literal: four sites spell the same work four ways,
    and an administrator should answer the question once.
    """
    name = (snapshot or {}).get("title") or fallback or ""
    return normalized_name(name) or None


def snapshot_keys(snapshot: dict) -> set[str]:
    """Every name a source card should be looked up by.

    The counterpart of `names_from` on the other side of the comparison, and
    the reason it is named: a caller holding a database rather than a dictionary
    has to know which keys to ask for before it can ask.
    """
    return {key for name in snapshot["alt_titles"] if (key := normalized_name(name))}


def name_matches(snapshot: dict, name_index: dict) -> set[int]:
    """The local titles this card's names point at.

    Short latin names are shared by unrelated works, so they are kept apart and
    used only when nothing stronger answered at all -- a card whose only
    evidence is "Hero" has found every Hero in the catalogue, which is a
    question rather than an answer.
    """
    strong: set[int] = set()
    weak: set[int] = set()
    for key in snapshot_keys(snapshot):
        found = name_index.get(key, set())
        if is_weak_name(key):
            weak |= found
        else:
            strong |= found
    return strong or weak


def narrow_by_author(snapshot: dict, matches: set[int], authors_by_title: dict) -> set[int]:
    """The ones of those that the author agrees with, when that helps.

    Agreement only ever narrows an existing set, and an empty result falls back
    to the wider one: an author the source did not publish must leave the case
    for an administrator rather than quietly become a second copy of a title
    the catalogue already has.
    """
    if len(matches) < 2:
        return matches
    keys = author_keys(snapshot.get("authors"))
    if not keys:
        return matches
    agreed = {title_id for title_id in matches if authors_by_title.get(title_id, set()) & keys}
    return agreed or matches


def match_local_titles(snapshot: dict, name_index: dict, authors_by_title: dict) -> set[int]:
    """The local titles one source card could be, from two indexes in hand.

    Kept as one call for the scripts that hold the whole catalogue in memory
    already. A caller reading the indexes from the database wants the two steps
    apart, because what it asks for in the second depends on what came back
    from the first.
    """
    return narrow_by_author(
        snapshot, name_matches(snapshot, name_index), authors_by_title)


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


# The qualifiers that mean the same pages in another colour, and nothing else.
# An anthology that reprints a work, the novel a manga was drawn from and a
# remake are separate works that happen to share a name and an author, which is
# precisely the pair a name-and-author rule proposed destroying before.
_REPRINT_EDITIONS = frozenset({
    "colored", "fancolored", "officialcolored", "digitalcolored",
    "colorban", "fullcolor", "remastered",
})


def _edition_twins(left: Title, right: Title) -> bool:
    """Whether these are one work the catalogue holds twice, in two colourings.

    The pair the queue can never settle on evidence. A colouring carries the
    original's name, its author and its summary word for word, so every signal
    the matcher has says the two rows are equally good answers -- and a source
    naming the work plainly is then asked about twice forever.

    Three things have to hold at once, and together they leave nothing to
    guess: the titles are the same name once the qualifier is taken off, the
    qualifier names a colouring rather than a different work, and only one side
    carries one. The author agreeing is checked by the caller.
    """
    plain, reprint = sorted(
        (edition_marks(left.title), edition_marks(right.title)), key=len)
    if plain or not reprint <= _REPRINT_EDITIONS or not reprint:
        return False
    bare = [normalized_name(_EDITION.sub(" ", title.title or "")) for title in (left, right)]
    return bool(bare[0]) and bare[0] == bare[1]


def edition_marks(name: object) -> frozenset[str]:
    """Which release a title says it is, as a set that is usually empty."""
    if not isinstance(name, str):
        return frozenset()
    return frozenset(
        re.sub(r"[\s-]+", "", found.group(0).casefold()).replace("colour", "color")
        for found in _EDITION.finditer(name))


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

    # Reported only when one of the two raised the question, so that an
    # administrator reading a card is not told about editions on every row
    # neither side mentioned.
    source_edition, local_edition = edition_marks(snapshot.get("title")), edition_marks(title.title)
    if source_edition or local_edition:
        signals["edition"] = "match" if source_edition == local_edition else "differ"
        if signals["edition"] == "differ":
            score += EDITION_CONFLICT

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


def name_snapshot(name: str) -> dict:
    """A bare name in the shape the matcher reads a source card in.

    For the callers that genuinely hold nothing else. A source listing is a
    grid of covers: a name, a picture and a link, with the author and the
    description only on the page behind it. Asking those callers to assemble a
    snapshot by hand is how they ended up with a `normalize_title` of their own
    instead -- one that casefolds and collapses whitespace and stops there, so
    the catalogue answered a question about "Re:Zero" differently depending on
    which script asked it.

    `alt_titles` is where `snapshot_keys` looks, and `title` is what everything
    that reports on a match prints, so the one name has to be in both.
    """
    return {"title": name, "alt_titles": [name]}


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
    if match.signals["authors"] == "differ":
        return None
    # A colouring is the exception the summary rule cannot reach from the other
    # direction: it agrees so completely that agreement stops being evidence.
    # What names it instead is the catalogue's own title, which says outright
    # that this row is the coloured copy of a work it also holds plainly. It
    # answers the name for itself -- the two are the same name once the
    # qualifier is taken off, which is more than the name signal asks for and
    # is why it is checked before it: "(Fan Colored)" on the end of one side is
    # enough to make the pair read as two unrelated names.
    if _edition_twins(left, right) and match.signals["authors"] == "match":
        return match
    if match.signals["name"] == "none" or match.signals["description"] != "match":
        return None
    return match


def _release_asked_for(value: object) -> str:
    """The words in the bracket on the end of a title, or "" for none."""
    if not isinstance(value, str):
        return ""
    found = _QUALIFIER.search(value)
    return normalized_name(found.group(0)) if found else ""


def _prefer_the_release_that_was_asked_for(
        snapshot: dict, scored: list[MatchScore], titles: list[Title]) -> None:
    """Separate rows that are one title and a bracket saying which release.

    Measured against the live queue this is a hundred questions the page cannot
    answer, because every other field agrees: "unOrdinary" against "unOrdinary
    (Book Version)", "Ruri Dragon" against "Ruri Dragon (Oneshot)". The words in
    the bracket are not worth learning -- promo, magazine, canvas, season 3, a
    year -- and a bracket on its own means nothing, since a row may simply be
    the only one the catalogue has.

    What means something is the pair. When the catalogue holds the same title
    under two different brackets, the source has said which one it is by which
    bracket it wrote, and the rest are then not the thing being described. A
    source that wrote no bracket has asked for the plain row, which is the
    common case and the strong one; a source that wrote one is only listened to
    when the catalogue answers it in the same words, because a bracket on a
    card is as often an author or a volume as it is a release. Nothing fires
    unless two of the releases are actually present, so a row that is the only
    answer can never be pushed below a wrong one.
    """
    asked = _release_asked_for(snapshot.get("title"))
    by_name = defaultdict(list)
    for match, title in zip(scored, titles):
        by_name[plain_name(title.title)].append(
            (match, _release_asked_for(title.title)))
    for name, group in by_name.items():
        releases = {release for _, release in group}
        if not name or len(releases) < 2 or asked not in releases:
            continue
        for match, release in group:
            # A vocabulary the matcher already recognised has already been
            # counted, and saying the same thing twice would count it twice.
            if release == asked or "edition" in match.signals:
                continue
            match.signals["edition"] = "differ"
            match.score = min(1.0, max(0.0, match.score + EDITION_CONFLICT))


def rank_matches(snapshot: dict, titles) -> list[MatchScore]:
    """Every candidate, best first. Ties break on id so a page does not shuffle."""
    titles = list(titles)
    scored = [score_match(snapshot, title) for title in titles]
    _prefer_the_release_that_was_asked_for(snapshot, scored, titles)
    return sorted(scored, key=lambda match: (-match.score, match.title_id))


def confident_leader(ranked: list[MatchScore]) -> int | None:
    """The candidate that needs no administrator, or None if the queue must decide."""
    if len(ranked) < 2:
        return ranked[0].title_id if ranked else None
    leader, runner_up = ranked[0], ranked[1]
    if leader.score >= AUTO_ACCEPT_SCORE and leader.score - runner_up.score >= AUTO_ACCEPT_MARGIN:
        return leader.title_id
    return None
