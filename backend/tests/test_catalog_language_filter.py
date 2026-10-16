from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from app.api.catalog import get_catalog


class _Result:
    def __init__(self, *, rows=None, scalar=None):
        self._rows = rows or []
        self._scalar = scalar

    def scalars(self):
        return SimpleNamespace(all=lambda: self._rows)

    def scalar(self):
        return self._scalar


@pytest.mark.asyncio
async def _catalog_query(
    *, chapter_language=None, title_language=None, min_chapters=None
):
    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[_Result(rows=[]), _Result(scalar=0)]
    )

    result = await get_catalog(
        page=1,
        limit=25,
        type=None,
        status=None,
        genre=[],
        tag=[],
        exclude_genre=[],
        exclude_tag=[],
        match="all",
        year=None,
        age=None,
        min_rating=None,
        min_rating_count=None,
        min_chapters=min_chapters,
        chapter_language=chapter_language,
        title_language=title_language,
        sort="rating",
        order=None,
        db=db,
    )

    assert (result["total"], result["items"]) == (0, [])
    # The vocabulary echo is empty here; `test_genres.py` covers it.
    assert result["applied"]["match"] == "all"
    return [
        statement.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"render_postcompile": True},
        )
        for statement in (
            db.execute.await_args_list[0].args[0],
            db.execute.await_args_list[1].args[0],
        )
    ]


@pytest.mark.asyncio
async def test_catalog_language_filter_matches_releases_and_confirmed_provider_mappings():
    """The filter answers with readable or lazily loadable translations.

    `availableTranslatedLanguages` is a claim about MangaDex, so filtering on the
    copy of it offered titles whose chapter list has no tab in that language at
    all. A confirmed mapping to a registered provider can be loaded on demand.
    """
    for compiled in await _catalog_query(chapter_language="ru"):
        # The selected columns still carry the metadata; what matters is that
        # nothing filters on it.
        where_clause = str(compiled.statement.whereclause)
        assert "available_chapter_languages" not in where_clause
        assert "source_releases.language" in where_clause
        assert "source_releases.is_available" in where_clause
        assert "source_releases.source_key IN" in where_clause
        assert "logical_chapters.title_id" in where_clause
        # The pre-`source_releases` fallback the chapter route still has.
        assert "UNION" in where_clause
        assert "chapters.language" in where_clause
        assert "source_title_mappings.confirmed" in where_clause
        assert "source_title_mappings.source_key IN" in where_clause
        assert "localized_titles" not in where_clause
        assert "ru" in compiled.params.values()
        assert "mangadex" in compiled.params.values()


@pytest.mark.asyncio
async def test_catalog_hides_titles_without_locally_readable_chapters_by_default():
    for compiled in await _catalog_query():
        query = str(compiled)
        assert "EXISTS" in query
        assert "logical_chapters.title_id = titles.id" in query
        assert "source_releases.is_available IS true" in query
        assert "source_releases.source_key IN" in query
        # Compatibility with databases that have not backfilled releases yet.
        assert "chapters.title_id = titles.id" in query


@pytest.mark.asyncio
async def test_deprecated_title_language_alias_remains_supported():
    for compiled in await _catalog_query(title_language="en"):
        assert "source_releases.language" in str(compiled.statement.whereclause)
        assert "en" in compiled.params.values()


@pytest.mark.asyncio
async def test_chapter_language_takes_precedence_over_deprecated_alias():
    for compiled in await _catalog_query(
        chapter_language="ru",
        title_language="en",
    ):
        assert "ru" in compiled.params.values()
        assert "en" not in compiled.params.values()


@pytest.mark.asyncio
async def test_min_chapters_uses_exact_count_for_requested_language():
    for compiled in await _catalog_query(
        chapter_language="ru",
        min_chapters=50,
    ):
        query = str(compiled)
        assert "chapter_counts_by_language" in query
        assert "chapter_count_hint" in query
        assert "count(distinct(chapters.chapter_number))" in query.lower()
        assert "chapters.language" in query
        assert "coalesce" in query.lower()
        assert "ru" in compiled.params.values()
        assert 50 in compiled.params.values()


@pytest.mark.asyncio
async def test_min_chapters_without_language_uses_maximum_translation_count():
    for compiled in await _catalog_query(min_chapters=100):
        query = str(compiled).lower()
        assert "jsonb_each_text" in query
        assert "max(" in query
        assert "chapter_count_hint" in query
        assert "count(distinct(chapters.chapter_number))" in query
        # Counting chapter rows would add translations of the same chapter.
        assert "count(chapters.id)" not in query
