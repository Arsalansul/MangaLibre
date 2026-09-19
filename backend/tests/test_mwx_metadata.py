from types import SimpleNamespace

from app.services.mwx_metadata import apply_snapshot, enforce_source_age_rating, metadata_snapshot
from app.services.mwx_catalog import _remember_searched_title


def title(**overrides):
    values = {
        "title": "Old source title", "description": "Old description",
        "cover_image": "old.jpg", "status": "ongoing",
        "localized_titles": {"ru": "Old source title"},
        "alt_titles": ["Existing alias"], "is_adult": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def snapshot(**overrides):
    values = {
        "title": "New source title", "description": "New description",
        "cover_image": "new.jpg", "status": "completed", "language": "ru",
        "localized_title": "New source title", "alt_titles": ["New alias"],
        "is_adult": False, "genres": [],
    }
    values.update(overrides)
    return values


def test_refresh_updates_fields_still_owned_by_source():
    item = title()
    previous = snapshot(title="Old source title", description="Old description",
                        cover_image="old.jpg", status="ongoing",
                        localized_title="Old source title")
    apply_snapshot(item, previous, snapshot())
    assert item.title == "New source title"
    assert item.description == "New description"
    assert item.localized_titles["ru"] == "New source title"
    assert item.alt_titles == ["Existing alias", "New alias"]


def test_refresh_preserves_manual_edits():
    item = title(title="Editorial title", description="Editorial description",
                 localized_titles={"ru": "Редакторское название"})
    previous = snapshot(title="Old source title", description="Old description",
                        localized_title="Old source title")
    apply_snapshot(item, previous, snapshot())
    assert item.title == "Editorial title"
    assert item.description == "Editorial description"
    assert item.localized_titles["ru"] == "Редакторское название"


def test_first_refresh_only_fills_empty_fields():
    item = title(description=None, cover_image=None)
    apply_snapshot(item, None, snapshot())
    assert item.title == "Old source title"
    assert item.description == "New description"
    assert item.cover_image == "new.jpg"


def test_adult_source_marks_an_existing_title_adult():
    provider = SimpleNamespace(
        language="en",
        capabilities=SimpleNamespace(supported_languages=frozenset({"en"})),
        spec={"adult": True},
    )
    current = metadata_snapshot(provider, {"title": "Existing title"})
    existing = title(is_adult=False)

    enforce_source_age_rating(existing, current)

    assert existing.is_adult is True

def test_explicit_search_title_is_kept_as_a_localized_alias():
    title = SimpleNamespace(alt_titles=["English name"], localized_titles={"en": "English name"})

    _remember_searched_title(
        title,
        "Переродился третьим сыном герцога | Reincarnated as the Grand Duke's Third Son",
        "ru",
    )

    assert title.localized_titles["ru"] == "Переродился третьим сыном герцога"
    assert "Переродился третьим сыном герцога" in title.alt_titles
