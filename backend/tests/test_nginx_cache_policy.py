"""The cache policy lives in nginx, so the test that guards it reads nginx.

Chapter pages must never be cached: every page URL carries a JWT whose `exp` is
minted per request, so a cache would hit exactly never while evicting the cover
set it shares a keys zone with. That is easy to undo by accident with one
broader location block, and nothing else in the suite would notice.
"""
import re
from pathlib import Path

import pytest

# /app/nginx in the test container (docker-compose mounts it read-only, because
# the image's build context is ./backend), or the repository checkout on a
# developer's machine.
CANDIDATES = [parent / "nginx" / "includes" / "app.conf"
              for parent in Path(__file__).resolve().parents[1:3]]


def location(prefix: str) -> str:
    config = next((path for path in CANDIDATES if path.exists()), None)
    if config is None:
        pytest.skip("nginx/includes/app.conf is not mounted")
    text = config.read_text("utf-8")
    start = text.index(f"location {prefix} {{")
    depth = 0
    for index, character in enumerate(text[start:], start):
        depth += (character == "{") - (character == "}")
        if character == "}" and depth == 0:
            return text[start:index + 1]
    raise AssertionError(f"location {prefix} is never closed")


def test_chapter_pages_are_never_cached():
    block = location("/api/mwx/images/")
    assert "proxy_cache off;" in block
    assert "proxy_cache covers" not in block


def test_mwx_covers_are_cached_for_a_week():
    block = location("/api/mwx/covers/")
    assert "proxy_cache covers;" in block
    assert "proxy_cache_valid 200 7d;" in block
    # Without this the backend's own `public, max-age=3600` caps nginx at an
    # hour and the week above is silently a lie.
    ignored = re.search(r"proxy_ignore_headers ([^;]+);", block)
    assert ignored and "Cache-Control" in ignored.group(1)
