"""How several selected genres and tags turn into one catalogue query.

The filter used to take one genre and one tag, and both resolved by comparing
the raw query-string value against two columns. It now takes as many of each as
the reader picked, resolves them through the alias table so a link written
against the old vocabulary still works, and combines them as one set -- picking
two genres and a tag is one question about three labels, not two questions.
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from app.api import catalog as catalog_api
from app.api.catalog import get_catalog

# What the alias table would answer, so the tests do not need one.
VOCABULARY = {
    "drama": (4, "drama"),
    "драма": (4, "drama"),
    "comedy": (3, "comedy"),
    "horror": (6, "horror"),
    "yuri": (66, "girls-love"),
    "long-strip": (28, "long-strip"),
}


async def _fake_resolve(_db, values):
    ids, slugs = [], []
    for value in values or []:
        found = VOCABULARY.get(value)
        if found is None or found[0] in ids:
            continue
        ids.append(found[0])
        slugs.append(found[1])
    return ids, slugs


class _Result:
    def __init__(self, *, rows=None, scalar=None):
        self._rows = rows or []
        self._scalar = scalar

    def scalars(self):
        return SimpleNamespace(all=lambda: self._rows)

    def scalar(self):
        return self._scalar


async def _catalog(monkeypatch, **kwargs):
    monkeypatch.setattr(catalog_api, "resolve_filter_slugs", _fake_resolve)
    db = MagicMock()
    db.execute = AsyncMock(side_effect=[_Result(rows=[]), _Result(scalar=0)])

    params = dict(
        page=1, limit=25, type=None, status=None,
        genre=[], tag=[], exclude_genre=[], exclude_tag=[], match="all",
        year=None, age=None, min_rating=None, min_rating_count=None, min_chapters=None,
        chapter_language=None, title_language=None,
        sort="rating", order=None, db=db,
    )
    params.update(kwargs)
    result = await get_catalog(**params)

    listing = db.execute.await_args_list[0].args[0].compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True, "render_postcompile": True}
    )
    counting = db.execute.await_args_list[1].args[0].compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True, "render_postcompile": True}
    )
    return result, str(listing), str(counting)


@pytest.mark.asyncio
async def test_several_labels_are_all_required_by_default(monkeypatch):
    """AND is the default because it is what every catalogue facet means.

    A reader ticking a second box everywhere else on the web is narrowing the
    list. Widening it instead would make the control mean the opposite of what
    it means on MangaDex, AniList and Shikimori.
    """
    _result, listing, counting = await _catalog(
        monkeypatch, genre=["drama", "comedy"], tag=["long-strip"]
    )
    for sql in (listing, counting):
        # One grouped pass over the join table, not a predicate per label.
        assert "GROUP BY title_genres.title_id" in sql
        assert "HAVING count(*) = 3" in sql


@pytest.mark.asyncio
async def test_one_label_needs_no_grouping(monkeypatch):
    _result, listing, _counting = await _catalog(monkeypatch, genre=["drama"])
    assert "HAVING" not in listing
    assert "title_genres.genre_id IN (4)" in listing


@pytest.mark.asyncio
async def test_any_mode_puts_the_closest_matches_first(monkeypatch):
    """The owner's rule, kept to the mode where it is the answer to something.

    Under "any" a title carrying all three selected labels and one carrying a
    single label are both results, so something has to say which fits better.
    The chosen sort is not dropped -- it orders the titles that fit equally.
    """
    _result, listing, counting = await _catalog(
        monkeypatch, genre=["drama", "comedy", "horror"], match="any"
    )
    assert "HAVING" not in listing
    matches = listing.index("matches DESC")
    assert matches < listing.index("titles.rating DESC") < listing.index("titles.id ASC")
    # Ranking is an ordering, so it must not change how many titles there are.
    assert "matches" not in counting


@pytest.mark.asyncio
async def test_a_lone_label_is_never_ranked(monkeypatch):
    # Every title in the result carries the one selected label, so a match
    # count would be the same number on every row and only cost a group-by.
    _result, listing, _counting = await _catalog(
        monkeypatch, genre=["drama"], match="any"
    )
    assert "matches" not in listing


@pytest.mark.asyncio
async def test_exclusion_stays_absolute_under_either_mode(monkeypatch):
    for match in ("all", "any"):
        _result, listing, counting = await _catalog(
            monkeypatch,
            genre=["drama", "comedy"],
            exclude_tag=["long-strip"],
            match=match,
        )
        for sql in (listing, counting):
            assert "NOT IN" in sql
            assert "title_genres.genre_id IN (28)" in sql


@pytest.mark.asyncio
async def test_the_answer_carries_the_canonical_spelling_of_the_request(monkeypatch):
    """So a link written against the old vocabulary stops being one.

    `?genre=драма` named a row the merge deleted and `?tag=yuri` one it folded
    into Girls' Love. Both still mean a genre we have, so both are answered --
    and the answer says which rows were used, letting the page replace the dead
    spelling in its address bar rather than carry it to the next request.
    """
    result, _listing, _counting = await _catalog(
        monkeypatch, genre=["драма"], tag=["yuri"], match="any"
    )
    assert result["applied"] == {
        "genre": ["drama"],
        "tag": ["girls-love"],
        "exclude_genre": [],
        "exclude_tag": [],
        "match": "any",
    }


@pytest.mark.asyncio
async def test_a_label_the_vocabulary_cannot_place_is_dropped(monkeypatch):
    """And says so, rather than filtering on nothing and answering empty.

    An unplaceable label matches no row, so keeping it would turn a typo into
    an empty catalogue. The echo comes back without it, which is how the page
    knows to drop the chip instead of showing a filter that does nothing.
    """
    result, listing, _counting = await _catalog(
        monkeypatch, genre=["drama", "totally-new-tag"]
    )
    assert result["applied"]["genre"] == ["drama"]
    assert "HAVING" not in listing


@pytest.mark.asyncio
async def test_min_rating_count_filters_listing_and_total(monkeypatch):
    _result, listing, counting = await _catalog(monkeypatch, min_rating_count=25)
    for sql in (listing, counting):
        assert "titles.rating_count >= 25" in sql
