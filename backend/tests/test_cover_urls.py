"""The cover URL a visitor is given, for each shape stored in the database.

A cover row is written once by a sync job and read on every catalogue page, so
the browser-facing address is decided at read time. These tests pin what each
stored shape turns into, because getting it wrong is invisible in development --
where the site's origin happens to be the developer's own machine -- and shows
up as a grid of broken images for everyone else.
"""
import pytest

from app.core.config import Settings, get_settings
from app.services import cover_urls


@pytest.fixture
def settings(monkeypatch):
    def install(**overrides):
        values = {
            "NYORA_IMAGE_PUBLIC_URL": "https://example.org/api/nyora",
            "MANGADEX_UPLOADS_URL": "https://uploads.mangadex.org",
            "PROXY_MANGADEX_COVERS": True,
            **overrides,
        }
        configured = Settings(**values)
        monkeypatch.setattr(cover_urls, "get_settings", lambda: configured)
        return configured

    yield install
    get_settings.cache_clear()


def test_a_mangadex_cover_is_served_through_this_site(settings):
    settings()
    stored = "https://uploads.mangadex.org/covers/manga-1/cover.jpg.256.jpg"

    assert cover_urls.public_cover_url(stored) == (
        "https://example.org/api/covers/mangadex/manga-1/cover.jpg.256.jpg"
    )


def test_the_proxy_can_be_switched_off_without_touching_the_rows(settings):
    """Whether covers cost this site's egress is a setting, not a migration."""
    settings(PROXY_MANGADEX_COVERS=False)
    stored = "https://uploads.mangadex.org/covers/manga-1/cover.jpg.256.jpg"

    assert cover_urls.public_cover_url(stored) == stored


def test_an_api_path_gets_this_sites_origin(settings):
    """An imported title's cover is a route this API serves, wherever pages live."""
    settings(UPLOAD_STORAGE="s3", S3_PUBLIC_BASE_URL="https://cdn.example.net")

    assert cover_urls.public_cover_url("/api/mwx/covers/85606") == (
        "https://example.org/api/mwx/covers/85606"
    )


def test_nothing_stored_stays_nothing(settings):
    settings()

    assert cover_urls.public_cover_url(None) is None
    assert cover_urls.public_cover_url("") == ""


def test_a_stored_cover_is_written_where_it_will_be_recognised(settings):
    """The URL a sync job writes has to match the prefix read time looks for."""
    settings()
    stored = cover_urls.upstream_cover_url("manga-1", "cover.jpg.256.jpg")

    assert stored == "https://uploads.mangadex.org/covers/manga-1/cover.jpg.256.jpg"
    assert cover_urls.public_cover_url(stored).startswith("https://example.org/api/covers/")
