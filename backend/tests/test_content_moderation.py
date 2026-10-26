import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.admin import ModerationDecisionRequest, moderate_title
from app.api.catalog import get_title
from app.models.models import Base, Title
from app.services.content_moderation import (
    PUBLIC,
    QUARANTINED,
    apply_automatic_moderation,
    find_forbidden_content,
    has_forbidden_name,
    is_title_public,
)


def a_title(name: str = "Ordinary story", **fields) -> Title:
    moderation_override = fields.pop("moderation_override", False)
    moderation_status = fields.pop("moderation_status", PUBLIC)
    return Title(
        mangadex_id="moderation-test",
        title=name,
        content_rating="safe",
        moderation_status=moderation_status,
        moderation_override=moderation_override,
        **fields,
    )


def test_explicit_words_are_found_in_every_stored_metadata_shape():
    title = a_title(
        localized_titles={"ru": "Дневник порноактёра"},
        alt_titles=[{"en": "Ordinary alternative"}],
    )
    hits = find_forbidden_content(
        title,
        genre_names=["Drama"],
        source_snapshots=[{"description": {"en": "source metadata"}}],
    )
    assert any(hit["field"] == "localized_title" and hit["term"] == "порно" for hit in hits)


def test_source_snapshot_and_genre_can_quarantine_a_safe_rated_title():
    title = a_title()
    hits = apply_automatic_moderation(
        title,
        genre_names=["Incest"],
        source_snapshots=[{"titles": ["clean"]}],
    )
    assert hits
    assert title.moderation_status == QUARANTINED
    assert title.moderation_reason == "forbidden_metadata"
    assert not is_title_public(title)


def test_source_urls_and_transport_fields_do_not_quarantine_a_title():
    title = a_title()
    hits = apply_automatic_moderation(title, source_snapshots=[{
        "title": "Ordinary story",
        "cover_image": "https://img.hentaicdn.example/cover.jpg",
        "link": "https://hentai2read.example/ordinary-story",
        "source_key": "mwx-hentai2read",
    }])
    assert hits == []
    assert title.moderation_status == PUBLIC


def test_ecchi_and_contextual_sex_words_are_not_automatically_hidden():
    title = a_title(
        description="A serious story about sex education and sexual violence.",
    )
    hits = apply_automatic_moderation(title, genre_names=["Этти", "Sexual Violence"])
    assert hits == []
    assert title.moderation_status == PUBLIC
    assert is_title_public(title)


def test_standalone_sex_title_is_quarantined_but_not_part_of_another_word():
    assert has_forbidden_name("SEX")
    assert not has_forbidden_name("Sussex stories")
    title = a_title("SEX")
    apply_automatic_moderation(title)
    assert title.moderation_status == QUARANTINED


def test_admin_override_survives_an_automatic_refresh():
    title = a_title("HENTAI", moderation_override=True)
    hits = apply_automatic_moderation(title)
    assert hits
    assert title.moderation_status == PUBLIC


@pytest.mark.asyncio
async def test_quarantined_title_returns_a_real_catalogue_404():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            title = a_title("HENTAI")
            apply_automatic_moderation(title)
            db.add(title)
            await db.commit()
            with pytest.raises(HTTPException) as missing:
                await get_title(title.id, db)
            assert missing.value.status_code == 404
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_mcp_moderation_decision_rejects_a_stale_status():
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as db:
            title = a_title("Queued title", moderation_status=QUARANTINED)
            db.add(title)
            await db.commit()
            with pytest.raises(HTTPException) as stale:
                await moderate_title(
                    title.id,
                    ModerationDecisionRequest(
                        action="approve", expected_status=PUBLIC,
                    ),
                    current_user=type("Operator", (), {"id": "mcp-test"})(),
                    db=db,
                )
            assert stale.value.status_code == 409
            await db.refresh(title)
            assert title.moderation_status == QUARANTINED
    finally:
        await engine.dispose()
