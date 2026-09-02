from types import SimpleNamespace

from app.api.library import _chapter_value, _unique_numeric_chapters


def test_reading_awareness_deduplicates_translations_but_keeps_decimal_chapters():
    chapters = [
        SimpleNamespace(chapter_number="20", language="ru"),
        SimpleNamespace(chapter_number="20", language="en"),
        SimpleNamespace(chapter_number="20.5", language="ru"),
        SimpleNamespace(chapter_number="21", language="ru"),
        SimpleNamespace(chapter_number="special", language="ru"),
    ]

    numbered = _unique_numeric_chapters(chapters)

    assert [str(number) for number, _ in numbered] == ["20", "20.5", "21"]
    assert numbered[0][1].language == "ru"


def test_reading_awareness_parses_only_finite_numeric_chapter_numbers():
    assert str(_chapter_value("1.25")) == "1.25"
    assert _chapter_value("extra") is None
    assert _chapter_value("NaN") is None
