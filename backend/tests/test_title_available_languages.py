from app.models.models import Title
from app.schemas.schemas import TitleResponse


def test_title_model_defines_non_nullable_available_chapter_languages():
    column = Title.__table__.c.available_chapter_languages

    assert column.nullable is False
    assert callable(column.default.arg)


def test_title_response_serializes_available_chapter_languages():
    title = Title(
        id=1,
        mangadex_id="manga-1",
        title="Example",
        localized_titles={},
        alt_titles=[],
        available_chapter_languages=["ru", "en"],
        rating=0.0,
        rating_count=0,
        is_adult=False,
        genres=[],
        authors=[],
    )

    response = TitleResponse.model_validate(title)

    assert response.available_chapter_languages == ["ru", "en"]
