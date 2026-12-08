from unittest.mock import AsyncMock, MagicMock, patch
from types import SimpleNamespace

import pytest

from app.api.search import (
    _can_fuzzy_search,
    _normalize_search_text,
    _search_fuzzy,
    _search_local,
    _suggest_fuzzy,
    _suggest_local,
    _search_words,
    search,
    search_suggestions,
)


def _title():
    return SimpleNamespace(
        id=1, mangadex_id="solo-leveling", title="Na Honjaman Level-Up",
        alt_titles=["Solo Leveling"], description=None, cover_image=None,
        status="completed", type="manhwa", rating=0.0, rating_count=0,
        year=2018, is_adult=False, genres=[], authors=[],
    )


@pytest.mark.asyncio
async def test_empty_local_search_stays_local():
    db = AsyncMock()
    imported_title = _title()
    with patch(
        "app.api.search._search_local",
        AsyncMock(return_value=(0, [])),
    ) as local_search:
        with patch("app.api.search._search_fuzzy", AsyncMock(return_value=(0, []))) as fuzzy:
            result = await search(q="Solo Leveling", type=None, year=None, genre=None,
                                  page=1, page_size=24, db=db)

    assert result.total == 0
    assert local_search.await_count == 1
    fuzzy.assert_awaited_once_with(db, "solo leveling", None, None, None, 1, 24)


@pytest.mark.asyncio
async def test_nonempty_local_search_does_not_call_mangadex():
    db = AsyncMock()
    local_title = _title()

    with patch("app.api.search._search_local", AsyncMock(return_value=(1, [local_title]))):
        with patch("app.api.search._search_fuzzy", AsyncMock()) as fuzzy:
            result = await search(
                q="Solo Leveling",
                type=None,
                year=None,
                genre=None,
                page=1,
                page_size=24,
                db=db,
            )

    assert result.total == 1
    fuzzy.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("typo", ["атака титнаов", "магичская битва"])
async def test_title_typos_return_the_fuzzy_match(typo):
    expected = _title()
    with patch("app.api.search._search_local", AsyncMock(return_value=(0, []))):
        with patch("app.api.search._search_fuzzy", AsyncMock(return_value=(1, [expected]))) as fuzzy:
            result = await search(
                q=typo, type=None, year=None, genre=None, page=1, page_size=24, db=AsyncMock(),
            )

    fuzzy.assert_awaited_once()
    assert result.total == 1
    assert [item.id for item in result.items] == [expected.id]


@pytest.mark.asyncio
async def test_punctuation_only_empty_search_does_not_use_fuzzy_fallback():
    with patch("app.api.search._search_local", AsyncMock(return_value=(0, []))):
        with patch("app.api.search._search_fuzzy", AsyncMock()) as fuzzy:
            result = await search(
                q="!!!", type=None, year=None, genre=None, page=1, page_size=24, db=AsyncMock(),
            )

    fuzzy.assert_not_awaited()
    assert result.total == 0


def test_search_text_normalizes_unicode_case_and_whitespace():
    assert _normalize_search_text("  ПОДНЯТИЕ\u00a0 УРОВНЯ  ") == "поднятие уровня"
    assert _normalize_search_text("Ｓｏｌｏ Leveling") == "solo leveling"


def test_fuzzy_search_rejects_short_and_punctuation_only_queries():
    assert not _can_fuzzy_search("аб")
    assert not _can_fuzzy_search("!!!")
    assert _can_fuzzy_search("атака титнаов")
    assert _can_fuzzy_search("магичская битва")


def test_a_query_is_matched_word_by_word_rather_than_as_one_substring():
    # The comma belongs to the name, not to what anyone types. Matching the
    # whole query as a substring made "Рыцарь, живущий одним днём" unfindable
    # by any query shorter than its punctuation-exact self.
    assert _search_words("рыцарь живущий") == ["рыцарь", "живущий"]
    assert _search_words("рыцарь, живущий одним днём") == ["рыцарь", "живущий", "одним", "днём"]
    assert _search_words("level-up") == ["level", "up"]
    # A query that is nothing but punctuation still has to search for something.
    assert _search_words("!!!") == ["!!!"]
    assert _search_words("") == []
    # Bounded, because every word costs the database another index lookup.
    assert len(_search_words(" ".join(str(n) for n in range(20)))) == 8


@pytest.mark.asyncio
async def test_local_search_matches_every_name_through_the_indexed_column():
    """One column, one condition per word, no JSON opened at query time.

    Names live in three places -- `title`, the `alt_titles` array and the
    values of `localized_titles`, which is where a title MangaDex brought in
    keeps its Russian name and nowhere else; a catalogue full of Russian names
    used to answer nothing to a search in Russian because only the first two
    were read. Opening that JSON per row also cost a full scan of 85 000 rows,
    and casting it to text instead could never match Cyrillic at all --
    PostgreSQL leaves non-ASCII as \\uXXXX escapes there. A trigger keeps all
    three flattened into `search_text`, and the trigram index answers from it.
    """
    db = AsyncMock()
    count_result = MagicMock()
    count_result.scalar_one.return_value = 0
    rows_result = MagicMock()
    rows_result.scalars.return_value.all.return_value = []
    db.execute.side_effect = [count_result, rows_result]

    await _search_local(db, "поднятие уровня", None, None, None, 1, 10)

    statement = str(db.execute.await_args_list[0].args[0])
    assert statement.count("titles.search_text LIKE") == 2
    assert statement.count("authors.name") >= 2
    for scanned in ("json_each_text", "json_array_elements_text", "CAST("):
        assert scanned not in statement


@pytest.mark.asyncio
async def test_suggestions_skip_count_and_author_scan():
    db = AsyncMock()
    rows_result = MagicMock()
    rows_result.scalars.return_value.all.return_value = []
    db.execute.return_value = rows_result

    await _suggest_local(db, "поднятие уровня", 6)

    assert db.execute.await_count == 1
    statement = str(db.execute.await_args.args[0])
    assert statement.count("titles.search_text LIKE") == 2
    assert "count(" not in statement.lower()
    assert "authors.name" not in statement
    assert "LIMIT" in statement


@pytest.mark.asyncio
async def test_fuzzy_search_keeps_filters_pagination_visibility_and_indexed_operator():
    db = AsyncMock()
    count_result = MagicMock()
    count_result.scalar_one.return_value = 0
    rows_result = MagicMock()
    rows_result.scalars.return_value.all.return_value = []
    db.execute.side_effect = [count_result, rows_result]

    await _search_fuzzy(db, "атака титнаов", "manga", 2009, "Экшен", 3, 12)

    count_sql = str(db.execute.await_args_list[0].args[0])
    rows_sql = str(db.execute.await_args_list[1].args[0])
    for sql in (count_sql, rows_sql):
        assert "<% titles.search_text" in sql
        assert "titles.type" in sql
        assert "titles.year" in sql
        assert "genres.name" in sql
        assert "titles.content_rating" in sql
        assert "titles.moderation_status" in sql
    assert "word_similarity" in rows_sql
    assert "OFFSET" in rows_sql and "LIMIT" in rows_sql
    assert "ORDER BY word_similarity" in rows_sql


@pytest.mark.asyncio
async def test_fuzzy_suggestions_have_limit_without_count():
    db = AsyncMock()
    rows_result = MagicMock()
    rows_result.scalars.return_value.all.return_value = []
    db.execute.return_value = rows_result

    await _suggest_fuzzy(db, "магичская битва", 6)

    assert db.execute.await_count == 1
    statement = str(db.execute.await_args.args[0])
    assert "<% titles.search_text" in statement
    assert "word_similarity" in statement
    assert "LIMIT" in statement
    assert "count(" not in statement.lower()


@pytest.mark.asyncio
async def test_empty_suggestions_use_fuzzy_fallback():
    title = _title()
    with patch("app.api.search._suggest_local", AsyncMock(return_value=[])) as exact:
        with patch("app.api.search._suggest_fuzzy", AsyncMock(return_value=[title])) as fuzzy:
            result = await search_suggestions(q="магичская битва", limit=6, db=AsyncMock())

    exact.assert_awaited_once()
    fuzzy.assert_awaited_once()
    assert [item.id for item in result.items] == [title.id]


@pytest.mark.asyncio
async def test_short_empty_suggestions_do_not_use_fuzzy_fallback():
    with patch("app.api.search._suggest_local", AsyncMock(return_value=[])):
        with patch("app.api.search._suggest_fuzzy", AsyncMock()) as fuzzy:
            await search_suggestions(q="аб", limit=6, db=AsyncMock())

    fuzzy.assert_not_awaited()
