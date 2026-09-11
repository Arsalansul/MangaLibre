"""Where the browser fetches a title's cover from.

Three kinds of value end up in `titles.cover_image`, and each needs a different
answer:

  * a MangaDex URL, stored absolute the way the upstream API gives it out. The
    visitor would fetch it from uploads.mangadex.org -- a host this site neither
    controls nor can promise is reachable -- so it is rewritten to this site's
    own proxy when PROXY_MANGADEX_COVERS is on.
  * a path under /api/, which is a route this API serves itself (an MWX cover
    proxied per title). It gets this site's origin, never the storage backend's:
    the route exists whether or not pages live in a bucket.
  * a path this site stored, which belongs to the storage backend and goes
    through `absolute_media_url` unchanged.

All of it happens at read time so that moving the site to another domain stays a
settings change instead of an UPDATE over 89 000 rows -- the rule the rest of
the media URLs already follow (services/storage.py).
"""
from __future__ import annotations

from app.core.config import get_settings
from app.services.storage import StorageBackend, absolute_media_url

# Rewritten by prefix rather than by parsing: the cover path carries a manga id
# and a file name, and both go through to the proxy untouched.
MANGADEX_COVERS_PATH = "/covers/"
COVER_PROXY_PATH = "/api/covers/mangadex/"


def site_origin() -> str:
    return get_settings().site_origin


def upstream_cover_url(manga_id: str, file_name: str) -> str:
    """The URL a MangaDex cover is stored under.

    Built from the setting rather than written out, so `public_cover_url` below
    recognises what was written and rewriting the host stays one edit.
    """
    base = get_settings().MANGADEX_UPLOADS_URL.rstrip("/")
    return f"{base}{MANGADEX_COVERS_PATH}{manga_id}/{file_name}"


def api_route_url(path: str) -> str:
    """Absolute URL for a path this API serves. `path` starts with a slash."""
    return f"{site_origin()}{path}"


def public_cover_url(stored: str | None, storage: StorageBackend | None = None) -> str | None:
    if not stored:
        return stored
    settings = get_settings()
    upstream_prefix = f"{settings.MANGADEX_UPLOADS_URL.rstrip('/')}{MANGADEX_COVERS_PATH}"
    if stored.startswith(upstream_prefix):
        if not settings.PROXY_MANGADEX_COVERS:
            return stored
        return api_route_url(f"{COVER_PROXY_PATH}{stored[len(upstream_prefix):]}")
    if stored.startswith("/api/"):
        return api_route_url(stored)
    return absolute_media_url(stored, storage)
