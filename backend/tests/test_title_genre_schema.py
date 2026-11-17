from types import SimpleNamespace

from app.schemas.schemas import GenreResponse


def test_title_genre_response_exposes_catalog_filter_kind():
    response = GenreResponse.model_validate(SimpleNamespace(id=7, name="Ниндзя", slug="ninja", kind="tag"))
    assert response.model_dump() == {"id": 7, "name": "Ниндзя", "slug": "ninja", "kind": "tag"}


def test_old_genre_objects_default_safely_to_tag():
    response = GenreResponse.model_validate(SimpleNamespace(id=8, name="Тема", slug="theme"))
    assert response.kind == "tag"
