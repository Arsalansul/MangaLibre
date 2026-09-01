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
        genre=None,
        tag=None,
        year=None,
        age=None,
        min_rating=None,
        min_chapters=min_chapters,
        chapter_language=chapter_language,
        title_language=title_language,
        sort="rating",
        order=None,
        db=db,
    )

    assert result == {"total": 0, "items": []}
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
async def test_catalog_language_filter_uses_mangadex_availability_with_legacy_fallback():
    """Metadata serves cold titles; stored chapters keep legacy rows searchable."""
    for compiled in await _catalog_query(chapter_language="ru"):
        query = str(compiled)
        assert "available_chapter_languages" in query
        assert "@>" in query
        assert "jsonb_array_length" in query
        assert "EXISTS" in query
        assert "chapters.language" in query
        where_clause = str(compiled.statement.whereclause)
        assert "localized_titles" not in where_clause
        assert "ru" in compiled.params.values()


@pytest.mark.asyncio
async def test_deprecated_title_language_alias_remains_supported():
    for compiled in await _catalog_query(title_language="en"):
        assert "available_chapter_languages" in str(compiled)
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
