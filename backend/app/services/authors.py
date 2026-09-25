"""One place to turn a source's free-text author field into author rows.

MWX sources expose authorship as a single string with no agreed shape: one
name, several of them separated by commas or ampersands, a role written in
front, and -- on the sites that simply have no data -- a placeholder such as
``Updating``. The placeholder is the dangerous case. Stored as a person it
would link every title whose source left the field blank to the same author,
which is exactly the kind of false signal the catalogue matcher then trusts.
"""
from __future__ import annotations

import re
import unicodedata

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Author, TitleAuthor


_SPACE = re.compile(r"\s+")
_TAGS = re.compile(r"<[^>]*>")
_SEPARATORS = re.compile(r"\s*(?:[,;/|&+]|\band\b|\bи\b)\s*", re.IGNORECASE)
# A trailing parenthesis or bracket: a native spelling, a disambiguator, or a
# scraped link caption. None of them is part of the name being compared.
_ANNOTATION = re.compile(r"[(\[（【][^)\]）】]*[)\]）】]?")
_ROLE_PREFIX = re.compile(
    r"^(?:story\s*(?:&|and)\s*art|story|art|author|artist|writer|mangaka"
    r"|автор|художник|сценарий|рисунок)\s*[:：]\s*",
    re.IGNORECASE,
)
# Every one of these is a site saying "no data" in its own words.
_PLACEHOLDERS = {
    "", "-", "--", "?", "??", "n/a", "na", "none", "null", "nil", "unknown",
    "updating", "update", "tbd", "tba", "various",
    # A role left on its own after the split ("Story: Oda, Art & Nakamura")
    # names nobody.
    "author", "authors", "artist", "artists", "art", "story", "writer",
    "mangaka", "автор", "художник", "сценарий", "рисунок",
    "неизвестно", "неизвестен", "нет данных", "не указан", "не указано",
}
# A site with no author to report often prints what it does have in that
# field: the publication status, or a whole sentence about the work.
# MANGAFREAK answers "This is ON-GOING series" for every title it describes.
# Matched on whole words rather than substrings -- `Isa`, `Ise`, `Ono` and
# `ONE` are people -- and on pairs of adjacent words too, because the same
# status is written `ON-GOING`, `on going` and `ongoing` by three sites.
_STATUS_WORDS = {
    "ongoing", "completed", "complete", "finished", "publishing", "hiatus",
    "dropped", "cancelled", "canceled", "discontinued", "serialization",
    "выходит", "завершен", "завершён", "заморожен", "приостановлен",
    "продолжается", "выпускается",
}
# Words that only ever appear in a sentence about a work, never as part of
# anyone's name. Applied to multi-word entries alone, so a one-word name is
# never at risk. `the`, `a` and `and` are deliberately absent: scanlation
# groups really are named that way.
_SENTENCE_WORDS = {
    "this", "is", "are", "was", "were", "be", "series", "это", "есть",
}
# A person's name is short. Anything longer is a selector that escaped its
# container and swallowed a paragraph of the page.
MAX_AUTHOR_LENGTH = 80
MAX_AUTHORS = 8


def _states_a_fact_about_the_work(name: str) -> bool:
    """Whether this fragment talks about the work instead of naming a person.

    Two independent tests, either of which is enough. `This is ON-GOING series`
    is caught by each of them alone, so the guard is not a shape cut around the
    one string that prompted it.
    """
    words = _key_words(name)
    if not words:
        return False
    pairs = {first + second for first, second in zip(words, words[1:])}
    if (set(words) | pairs) & _STATUS_WORDS:
        return True
    return len(words) > 1 and bool(set(words) & _SENTENCE_WORDS)


def author_names(value: object) -> list[str]:
    """Split one source's author field into individual people."""
    if not isinstance(value, str):
        return []
    text = _SPACE.sub(" ", _TAGS.sub(" ", value)).strip()
    names = []
    for part in _SEPARATORS.split(text):
        name = _ROLE_PREFIX.sub("", part).strip(" .　")
        if not name or name.casefold() in _PLACEHOLDERS or len(name) > MAX_AUTHOR_LENGTH:
            continue
        if _states_a_fact_about_the_work(name):
            continue
        names.append(name)
    return list(dict.fromkeys(names))[:MAX_AUTHORS]


# Hepburn and Kunrei-shiki spell the same Japanese syllable with different
# letters, and every site picks one without saying which: ``Tsukushi Akihito``
# and ``TUKUSHI Akihito``, ``Matsuena Shun`` and ``MATSUENA Syun``, ``Souryou``
# and ``Souryo`` are each one person written twice. Folding both spellings onto
# one skeleton is what lets them meet -- measured against the live queue it is
# 64 people who currently fail to recognise themselves.
_ROMAJI = (
    ("shi", "si"), ("chi", "ti"), ("tsu", "tu"), ("sha", "sya"), ("shu", "syu"),
    ("sho", "syo"), ("cha", "tya"), ("chu", "tyu"), ("cho", "tyo"),
    ("ja", "zya"), ("ju", "zyu"), ("jo", "zyo"), ("ji", "zi"), ("fu", "hu"),
    # A long vowel is written doubled, with a trailing u, or not at all.
    ("ou", "o"), ("oo", "o"), ("uu", "u"), ("aa", "a"), ("ee", "e"),
    # n before a labial is heard, and often written, as m.
    ("mb", "nb"), ("mp", "np"), ("mm", "nm"),
)


def _skeleton(word: str) -> str:
    for hepburn, kunrei in _ROMAJI:
        word = word.replace(hepburn, kunrei)
    return word


def author_variants(name: str) -> set[str]:
    """Every comparable form of one person's name.

    Two, because sources disagree in two independent ways. They disagree about
    the order of a name's parts, which the sorted form answers. And they
    disagree about where the parts divide -- ``Im-aeju`` against ``Im Ae-Ju``,
    ``NARUHO DO`` against ``Naruhodo`` -- which only the undivided form
    answers. Neither subsumes the other, so a name carries both and two people
    are the same when any form coincides.
    """
    words = _key_words(name)
    if not words:
        return set()
    skeletons = [_skeleton(word) for word in words]
    return {"".join(sorted(skeletons)), "".join(skeletons)}


def _key_words(name: str) -> list[str]:
    for text in (_ANNOTATION.sub(" ", name), name):
        # A name that is nothing but a bracket keeps it: stripping would leave
        # no one at all, and someone is what the source meant.
        words = re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold())
        if words:
            return words
    return []


def author_key(name: str) -> str:
    """A comparable form of one person's name.

    Sources disagree about the order of a name's parts -- ``YOU Ling`` and
    ``Ling You`` are one person -- and about punctuation between them, so
    compare the sorted set of words rather than the string as written.

    What follows a name in brackets is never part of it. The catalogue writes
    the native spelling there (``Jung (정)``), disambiguates people who share
    a name (``TK (II)``), and the scrapers leave page furniture behind
    (``Xavier Mayne [Add]``) -- while a source naming the same person writes
    the name alone. Keeping the bracket means one person never matches
    themselves, which is the more expensive mistake by far.

    Each part is folded onto one romanisation first, so that the site writing
    ``Tsukushi`` and the site writing ``Tukushi`` name the same person.
    """
    return "".join(sorted(_skeleton(word) for word in _key_words(name)))


def author_keys(names: object) -> set[str]:
    keys = {key for name in names or [] if isinstance(name, str)
            for key in author_variants(name)}
    keys.discard("")
    return keys


async def get_or_create_author(db: AsyncSession, name: str, role: str = "author") -> int:
    author = await db.scalar(select(Author).where(Author.name == name, Author.role == role))
    if author is None:
        author = Author(name=name, role=role)
        db.add(author)
        await db.flush()
    return author.id


async def link_authors(db: AsyncSession, title_id: int, names: list[str],
                       credits: list[dict] | None = None) -> None:
    """Attach the source's authors to a title without removing anyone.

    Additive on purpose, the way genres already are: a second source knowing
    only the artist must not drop the writer the first source supplied.

    `names` decides who is attached and `credits` -- `{"name", "role"}` pairs,
    as MangaDex's relationships give them -- decides what they did. The two
    are separate arguments rather than one list of dicts because `names` is
    also the catalogue matcher's author signal (`author_keys` reads strings),
    and because a role is not part of who someone is: the artist of one title
    is the writer of the next. A source that says nothing about roles says
    nothing here either, and everyone it names stays an "author" -- which is
    what every MWX source does, so no stored row changes meaning.
    """
    roles = {credit["name"]: credit["role"] for credit in credits or []
             if isinstance(credit, dict) and credit.get("name") and credit.get("role")}
    for name in names:
        author_id = await get_or_create_author(db, name, roles.get(name, "author"))
        exists = await db.scalar(select(TitleAuthor).where(
            TitleAuthor.title_id == title_id, TitleAuthor.author_id == author_id,
        ))
        if exists is None:
            db.add(TitleAuthor(title_id=title_id, author_id=author_id))
