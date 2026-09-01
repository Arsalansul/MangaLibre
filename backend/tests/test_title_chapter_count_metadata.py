from app.models.models import Title
from app.schemas.schemas import TitleCreate, TitleResponse


def test_title_model_defines_chapter_count_metadata():
    hint = Title.__table__.c.chapter_count_hint
    counts = Title.__table__.c.chapter_counts_by_language

    assert hint.nullable is True
    assert counts.nullable is False
    assert callable(counts.default.arg)


def test_title_create_defaults_chapter_count_metadata():
    payload = TitleCreate(mangadex_id="manga-1", title="Example")

    assert payload.chapter_count_hint is None
    assert payload.chapter_counts_by_language == {}


def test_title_response_serializes_chapter_count_metadata():
    title = Title(
        id=1,
        mangadex_id="manga-1",
        title="Example",
        localized_titles={},
        alt_titles=[],
        available_chapter_languages=["ru", "en"],
        chapter_count_hint=42,
        chapter_counts_by_language={"ru": 12, "en": 42},
        rating=0.0,
        rating_count=0,
        is_adult=False,
        genres=[],
        authors=[],
    )

    response = TitleResponse.model_validate(title)

    assert response.chapter_count_hint == 42
    assert response.chapter_counts_by_language == {"ru": 12, "en": 42}


def test_title_response_normalizes_null_chapter_counts():
    title = Title(
        id=1,
        mangadex_id="manga-1",
        title="Example",
        localized_titles={},
        alt_titles=[],
        available_chapter_languages=[],
        chapter_count_hint=None,
        chapter_counts_by_language=None,
        rating=0.0,
        rating_count=0,
        is_adult=False,
        genres=[],
        authors=[],
    )

    response = TitleResponse.model_validate(title)

    assert response.chapter_counts_by_language == {}
