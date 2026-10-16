from types import SimpleNamespace

from app.services.mwx_metadata import apply_snapshot, enforce_source_age_rating, metadata_snapshot
from app.services.mwx_catalog import _remember_searched_title


def title(**overrides):
    values = {
        "title": "Old source title", "description": "Old description",
        "cover_image": "old.jpg", "status": "ongoing",
        "localized_titles": {"ru": "Old source title"},
        "alt_titles": ["Existing alias"], "is_adult": False,
        "content_rating": "safe", "content_rating_override": None,
        "moderation_status": "public", "moderation_reason": None,
        "moderation_evidence": [], "moderation_override": False,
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

    assert existing.content_rating == "mature"
    assert existing.is_adult is False


def test_admin_rating_override_survives_source_refresh():
    existing = title(
        content_rating="mature",
        content_rating_override="mature",
        is_adult=False,
    )

    enforce_source_age_rating(existing, {"content_rating": "explicit"})

    assert existing.content_rating == "mature"
    assert existing.is_adult is False

def test_explicit_search_title_is_kept_as_a_localized_alias():
    title = SimpleNamespace(alt_titles=["English name"], localized_titles={"en": "English name"})

    _remember_searched_title(
        title,
        "Переродился третьим сыном герцога | Reincarnated as the Grand Duke's Third Son",
        "ru",
    )

    assert title.localized_titles["ru"] == "Переродился третьим сыном герцога"
    assert "Переродился третьим сыном герцога" in title.alt_titles


def test_a_source_whose_spec_is_not_a_dict_still_yields_a_snapshot():
    """Not every provider keeps its spec as a mapping.

    Nyora's is a frozen dataclass, so `getattr(provider, "spec", {})` succeeds
    and the `.get` on it raises AttributeError -- a hard failure rather than a
    missed field, which would have burned every non-MWX candidate down to
    `failed` over three passes the moment the queue stopped being MWX-only.
    """
    provider = SimpleNamespace(
        language="en",
        capabilities=SimpleNamespace(supported_languages=frozenset({"en"})),
        spec=SimpleNamespace(adult=True),
    )

    current = metadata_snapshot(provider, {"title": "Some title"})

    # Unreadable is not "adult": a source that cannot say must not be trusted
    # to have said yes. It says so through `is_mature` in the payload instead.
    assert current["is_adult"] is False
    assert current["title"] == "Some title"


def test_the_snapshot_carries_the_shared_keys_even_when_mwx_cannot_fill_them():
    """The slots exist for every source, so the queue has one schema.

    They are None rather than absent so that a reader can tell "this source
    reports nothing here" from "this snapshot predates the field"; stored rows
    written before today keep the second meaning, and nothing backfills them.
    """
    provider = SimpleNamespace(
        language="ru",
        capabilities=SimpleNamespace(supported_languages=frozenset({"ru"})),
        spec={"adult": False},
    )

    current = metadata_snapshot(provider, {"title": "Название"})

    assert current["external_title_id"] is None
    assert current["localized_titles"] == {"ru": "Название"}
    assert current["languages"] == ["ru"]
    assert (current["type"], current["year"], current["chapter_count_hint"]) == (None,) * 3
    assert current["credits"] == []
    # The keys the stored rows are read by must not have moved.
    assert current["language"] == "ru" and current["localized_title"] == "Название"
    assert current["authors"] == [] and isinstance(current["alt_titles"], list)


def test_only_a_trailing_parenthetical_qualifier_becomes_an_alias():
    provider = SimpleNamespace(
        language="en",
        capabilities=SimpleNamespace(supported_languages=frozenset({"en"})),
        spec={"adult": True},
    )

    author_qualified = metadata_snapshot(provider, {"title": "Fox's Wedding (Tendoushi)"})
    named_installment = metadata_snapshot(
        provider,
        {"title": "One Piece (Nami Saga) -Chopper's Awakening-"},
    )

    assert "Fox's Wedding" in author_qualified["alt_titles"]
    assert "One Piece" not in named_installment["alt_titles"]
