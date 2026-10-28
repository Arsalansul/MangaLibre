"""The cache policy lives in nginx, so the test that guards it reads nginx.

Chapter pages must never be cached. For MWX and Nyora a page URL carries a
per-request token, so a cache would hit exactly never; MangaDex page URLs are
stable but are gigabytes a day, and caching them would evict the cover set they
share a keys zone with. That is easy to undo by accident with one broader
location block, and nothing else in the suite would notice.
"""
import re
from pathlib import Path

import pytest

# /app/nginx in the test container (docker-compose mounts it read-only, because
# the image's build context is ./backend), or the repository checkout on a
# developer's machine.
CANDIDATES = [parent / "nginx" / "includes" / "app.conf"
              for parent in Path(__file__).resolve().parents[1:3]]
TEMPLATE_CANDIDATES = [parent / "nginx" / "templates" / "default.conf.template"
                       for parent in Path(__file__).resolve().parents[1:3]]


def location(matcher: str) -> str:
    """`matcher` is written exactly as the file spells it, regex marker and all."""
    config = next((path for path in CANDIDATES if path.exists()), None)
    if config is None:
        pytest.skip("nginx/includes/app.conf is not mounted")
    text = config.read_text("utf-8")
    start = text.index(f"location {matcher} {{")
    depth = 0
    for index, character in enumerate(text[start:], start):
        depth += (character == "{") - (character == "}")
        if character == "}" and depth == 0:
            return text[start:index + 1]
    raise AssertionError(f"location {prefix} is never closed")


def test_chapter_pages_are_never_cached():
    block = location("~ ^/api/(mangadex|mwx|nyora)/images/")
    assert "proxy_cache off;" in block
    assert "proxy_cache covers" not in block


def test_page_images_are_not_buffered():
    """A buffered relay holds a whole chapter page before forwarding a byte."""
    block = location("~ ^/api/(mangadex|mwx|nyora)/images/")
    assert "proxy_buffering off;" in block
    assert "limit_req zone=chapter_page_images" in block


def test_expensive_reader_routes_are_rate_limited():
    block = location("~ ^/api/catalog/(release/[0-9]+|chapter/[^/]+)/pages$")
    assert "limit_req zone=chapter_page_lists" in block
    template = next(path for path in TEMPLATE_CANDIDATES if path.exists()).read_text("utf-8")
    assert "zone=chapter_page_lists:10m rate=30r/m" in template
    assert "zone=chapter_page_images:10m rate=15r/s" in template


def test_browser_chapter_refresh_is_rate_limited():
    block = location("~ ^/api/refresh/[0-9]+/chapters$")
    assert "limit_req zone=title_chapter_refresh" in block
    template = next(path for path in TEMPLATE_CANDIDATES if path.exists()).read_text("utf-8")
    assert "zone=title_chapter_refresh:10m rate=30r/m" in template


def test_ai_crawlers_are_blocked_before_the_application():
    config = next(path for path in CANDIDATES if path.exists()).read_text("utf-8")
    template = next(path for path in TEMPLATE_CANDIDATES if path.exists()).read_text("utf-8")
    assert "if ($block_ai_crawler)" in config
    for crawler in (
        "GPTBot", "OAI-SearchBot", "ChatGPT-User",
        "ClaudeBot", "Claude-SearchBot", "Claude-User",
        "Amazonbot",
        "meta-externalagent", "meta-externalfetcher",
        "FacebookBot", "facebookexternalhit", "SemrushBot",
    ):
        assert crawler in template
    assert "robots\\.txt" in template


def test_mwx_covers_are_cached_for_a_week():
    block = location("/api/mwx/covers/")
    assert "proxy_cache covers;" in block
    assert "proxy_cache_valid 200 7d;" in block
    # Without this the backend's own `public, max-age=3600` caps nginx at an
    # hour and the week above is silently a lie.
    ignored = re.search(r"proxy_ignore_headers ([^;]+);", block)
    assert ignored and "Cache-Control" in ignored.group(1)
