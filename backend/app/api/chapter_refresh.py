"""Browser-triggered chapter refreshes, kept off the page-rendering path."""

import re

from fastapi import APIRouter, BackgroundTasks, Request, status

from app.core.config import get_settings
from app.services.chapter_refresh import refresh_title_sources

router = APIRouter()
settings = get_settings()
CRAWLER_USER_AGENT = re.compile(
    r"bot|crawler|spider|slurp|inspectiontool|bingpreview",
    re.IGNORECASE,
)


@router.post("/{title_id}/chapters", status_code=status.HTTP_202_ACCEPTED)
async def request_chapter_refresh(
    title_id: int,
    background_tasks: BackgroundTasks,
    request: Request,
):
    """Queue the same bounded refresh a reader visit used to start implicitly.

    The route deliberately owns no database session. `refresh_title_sources`
    opens short background sessions and its Redis claims keep repeated mounts,
    tabs, and retries within the existing per-source refresh interval.
    """
    # Unlike the SSR read, this request comes from the visitor's browser and
    # therefore carries the original User-Agent. Search engines that execute
    # JavaScript must still be allowed to index the title, but must not turn
    # sitemap traversal into provider traffic.
    if CRAWLER_USER_AGENT.search(request.headers.get("user-agent", "")):
        return {"queued": False}

    background_tasks.add_task(
        refresh_title_sources,
        [title_id],
        skip_keys=settings.BACKGROUND_SYNC_EXCLUDED_KEYS,
    )
    return {"queued": True}
