from unittest.mock import AsyncMock, MagicMock, patch
from types import SimpleNamespace

import pytest

from app.api.search import (
    _normalize_search_text,
    _search_local,
    _suggest_local,
    _search_words,
    search,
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
        with patch(
            "app.api.search.mangadex_service.search_manga",
            AsyncMock(),
        ) as external_search:
            result = await search(q="Solo Leveling", type=None, year=None, genre=None,
                                  page=1, page_size=24, db=db)

    assert result.total == 0
    assert local_search.await_count == 1
    external_search.assert_not_awaited()


@pytest.mark.asyncio
async def test_nonempty_local_search_does_not_call_mangadex():
    db = AsyncMock()
    local_title = _title()

    with patch("app.api.search._search_local", AsyncMock(return_value=(1, [local_title]))):
        with patch("app.api.search.mangadex_service.search_manga", AsyncMock()) as external_search:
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
    external_search.assert_not_awaited()


def test_search_text_normalizes_unicode_case_and_whitespace():
    assert _normalize_search_text("  ПОДНЯТИЕ\u00a0 УРОВНЯ  ") == "поднятие уровня"
    assert _normalize_search_text("Ｓｏｌｏ Leveling") == "solo leveling"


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
