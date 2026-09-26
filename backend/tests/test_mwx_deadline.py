"""What stops a worker thread that has run out of the time it was given.

A thread cannot be cancelled. `run_blocking` already holds the source's html
slot until the thread really ends rather than until the caller gives up, which
is the honest accounting -- but it makes the length of the walk the thing that
decides how long the slot is gone. Five hundred sequential page fetches at the
socket timeouts below them is hours, and a source has two slots.
"""

import asyncio
import inspect
import threading
import time
from http.cookiejar import CookieJar

import pytest

from app.services.chapter_providers import mwx as mwx_module
from app.services.chapter_providers.base import SourceLimits
from app.services.chapter_providers.mwx import (
    MWX_OPERATION_TIMEOUT_SECONDS, MWX_SINGLE_FETCH_BUDGET_SECONDS,
    MWX_WALK_BUDGET_SECONDS, MwxChapterProvider, MwxEngine,
)
from app.services.chapter_providers.mwx_session import MwxSession
from app.services.mwx_transport import fetch_public, fetch_public_async
from app.services.source_failures import (
    SourceDeadlineExceeded, SourceFailure, SourceLoginRefused, classify,
)
from app.vendor.mwx.engine import ParserError

SPEC = {"parser": "unicomics", "name": "UniComics", "language": "ru",
        "html_hosts": ["unicomics.ru"], "image_hosts": ["unicomics.ru"],
        "cover_hosts": ["unicomics.ru"], "enabled": True}
HOSTS = frozenset(SPEC["html_hosts"])
CHAPTER_URL = "https://unicomics.ru/comics/x/1"
# The worst case in the catalogue, and it is our own loop rather than the
# vendored engine's: page one comes out of this body, pages two to five hundred
# are a request each.
PAGES = 500
CHAPTER = (
    '<script>new Paginator("paginator1", %d, 1, 1, "/comics/x/")</script>'
    '<img id="image" src="/img/1.jpg">' % PAGES
)


def _counting_fetch(monkeypatch, fetched: list):
    def fetch(client, url, **kwargs):
        fetched.append(url)
        return CHAPTER.encode(), url, "text/html"

    monkeypatch.setattr(mwx_module, "fetch_public", fetch)


def test_a_long_walk_stops_instead_of_holding_the_slot_for_hours(monkeypatch):
    """The count of requests is the term that runs away, so it is what is cut.

    One second of the fake clock per request, so the budget is spent in
    requests and this test never sleeps through one. The clock has to share
    time.monotonic()'s origin, because the per-hop clamp inside fetch_public
    reads the same stamp against the real one.
    """
    fetched: list = []
    _counting_fetch(monkeypatch, fetched)
    base = time.monotonic()
    engine = MwxEngine("unicomics", hosts=HOSTS, deadline=base + 10,
                       clock=lambda: base + len(fetched))
    try:
        with pytest.raises(SourceDeadlineExceeded) as caught:
            engine.chapter(CHAPTER_URL)
    finally:
        engine.close()

    assert len(fetched) == 10
    # Not a ParserError: chapter_refresh reads one of those as terminal, so a
    # source that was merely slow would have its mapping parked and a person
    # sent a bug report per title.
    assert not isinstance(caught.value, ParserError)
    assert classify(caught.value) is SourceFailure.UNAVAILABLE


def test_an_engine_without_a_deadline_walks_to_the_end(monkeypatch):
    """The default is unbounded, which is what vet_mwx_sources.py builds.

    It has its own subprocess budget and no slot to give back, so a deadline
    it never asked for would only truncate a probe.
    """
    fetched: list = []
    _counting_fetch(monkeypatch, fetched)
    engine = MwxEngine("unicomics", hosts=HOSTS)
    try:
        assert len(engine.chapter(CHAPTER_URL)) == PAGES
    finally:
        engine.close()
    assert len(fetched) == PAGES


def test_the_budget_is_above_every_caller_that_waits_on_it():
    """Set below a caller's own bound, this throws away work that would land.

    60s is this module's own wait_for, 90s is mwx_catalog's. A reader's pages
    are bounded at 12s in api/catalog.py, well under both.
    """
    assert MWX_WALK_BUDGET_SECONDS >= MWX_OPERATION_TIMEOUT_SECONDS
    assert MWX_WALK_BUDGET_SECONDS >= 90
    # Search and rating are one fetch each; nothing legitimate there is a walk.
    assert MWX_SINGLE_FETCH_BUDGET_SECONDS < MWX_WALK_BUDGET_SECONDS


def test_every_thread_entry_point_carries_a_deadline(monkeypatch):
    """The fifth entry point is the one that would forget.

    Structural on purpose: an engine built without a deadline is exactly the
    thread that holds a source's slot until its own sockets time out, and
    nothing else in the suite would notice one.
    """
    stamped: list = []

    class _Recording(mwx_module.MwxEngine):
        def __init__(self, parser, **kwargs):
            stamped.append(kwargs.get("deadline"))
            super().__init__(parser, **kwargs)

        def manga(self, url, **kwargs):
            return {"link": url, "chapters": []}

        def catalog(self, **kwargs):
            return []

        def search(self, query):
            return []

        def fetch(self, url, section=None):
            return "", url

    monkeypatch.setattr(mwx_module, "MwxEngine", _Recording)
    # unicomics has no search recipe; the property is what search_titles asks,
    # and the question here is whether the engine gets a budget, not whether
    # this particular source can be searched.
    monkeypatch.setattr(MwxChapterProvider, "supports_title_search", True)
    provider = MwxChapterProvider(SPEC)

    async def drive():
        await provider.get_metadata("https://unicomics.ru/comics/x")
        await provider.get_rating("https://unicomics.ru/comics/x")
        await provider.get_catalog()
        await provider.search_titles("x")

    asyncio.run(drive())

    assert len(stamped) == 4
    assert all(deadline is not None for deadline in stamped)


@pytest.mark.asyncio
async def test_the_slot_comes_back_within_the_budget(monkeypatch):
    """The point of the whole change, measured where it is felt.

    The caller gives up almost at once and the thread keeps the slot until it
    ends. Without a budget that is five hundred fetches away, and a source has
    two of these slots -- two runaway walks and every reader and every sweep
    pass queues behind them.
    """
    monkeypatch.setattr(mwx_module, "MWX_WALK_BUDGET_SECONDS", 0.3)

    def fetch(client, url, **kwargs):
        time.sleep(0.02)
        return CHAPTER.encode(), url, "text/html"

    monkeypatch.setattr(mwx_module, "fetch_public", fetch)
    provider = MwxChapterProvider(SPEC)
    # One slot, so acquiring it below really does wait for the thread. Built
    # inside the test because a semaphore binds to the loop that first blocks
    # on it, and this is the one test here that makes it block.
    provider.limits = SourceLimits.create(html=1, image=1)

    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(provider.get_pages(CHAPTER_URL), 0.05)

    # Far longer than the budget and far shorter than the ten seconds the
    # unbudgeted walk takes, so a regression fails rather than flakes.
    await asyncio.wait_for(provider.limits.html_slots.acquire(), 5)


def test_a_slow_neighbour_is_not_a_wrong_password():
    """The one mistake that would take a source dark for an hour.

    MwxSession arms REFUSAL_COOLDOWN_SECONDS on any verdict that is neither
    None nor UNAVAILABLE, and directly on a SourceLoginRefused. A thread that
    ran out of time waiting for another thread's login is neither.
    """
    session = MwxSession()
    held = threading.Event()
    release = threading.Event()

    def hold():
        session.sign_in(0, lambda: (held.set(), release.wait(5)), CookieJar())

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert held.wait(5)
    try:
        started = time.monotonic()
        with pytest.raises(SourceDeadlineExceeded) as caught:
            session.sign_in(0, lambda: pytest.fail("signed in anyway"),
                            CookieJar(), deadline=time.monotonic() + 0.05)
        # It gave up on the lock rather than waiting the holder out: a thread
        # blocked here is a thread holding an html slot and doing nothing,
        # which is the whole thing the budget exists to stop.
        assert time.monotonic() - started < 1
    finally:
        release.set()
        holder.join(5)

    assert not isinstance(caught.value, (SourceLoginRefused, ParserError))
    assert classify(caught.value) is SourceFailure.UNAVAILABLE
    # The hour was never armed, which is the assertion that matters: the next
    # caller that needs an identity must still be allowed to go and get one.
    assert session._refused_until == 0.0
    signed: list = []
    session.sign_in(session._generation, lambda: signed.append(1), CookieJar())
    assert signed == [1]


def test_a_deadline_raised_by_the_login_does_not_arm_the_cooldown():
    """sign_in decides on classify(), so this pins the verdict's one consumer.

    A login that ran out of time is the site being slow, and answering that
    with an hour of silence is how a working source disappears.
    """
    session = MwxSession()

    def perform():
        raise SourceDeadlineExceeded("out of time")

    with pytest.raises(SourceDeadlineExceeded):
        session.sign_in(0, perform, CookieJar())
    assert session._refused_until == 0.0


def test_close_does_not_block_on_the_session_lock_past_the_deadline():
    """close() runs in the `finally` of every entry point, still holding a slot.

    remember() wants the same lock a two-request login holds, so waiting for
    it would spend after the budget exactly what the budget just saved. What
    it drops is a refreshed expiry; the stored identity stays valid without it.
    """
    session = MwxSession()
    # A generation above zero, or remember() returns before it reaches the lock
    # and this would prove nothing.
    session.sign_in(0, lambda: None, CookieJar())
    engine = MwxEngine("unicomics", hosts=HOSTS, session=session)
    engine.deadline = time.monotonic() - 1

    closed = threading.Event()
    session._lock.acquire()
    try:
        threading.Thread(
            target=lambda: (engine.close(), closed.set()), daemon=True,
        ).start()
        assert closed.wait(2), "close() waited for a lock it had no budget for"
    finally:
        session._lock.release()


def test_the_image_path_takes_no_deadline():
    """The asymmetry between the twins is deliberate, so it is written down.

    The async twin serves a reader one image: there is no walk to cut short
    and no worker thread renting a slot, so a budget there would only be a
    second timeout with nothing to say.
    """
    assert "deadline" in inspect.signature(fetch_public).parameters
    assert "deadline" not in inspect.signature(fetch_public_async).parameters


def test_a_spent_budget_starts_no_redirect_hop():
    """The second layer: a request already under way is what a walk waits on.

    The engine's check only stops the *next* fetch. Inside one fetch the tail
    is up to five redirect hops with their own connect and read timeouts, so
    each hop reads the clock again. Passing a client that would raise on use
    is the assertion that nothing was sent.
    """
    with pytest.raises(SourceDeadlineExceeded):
        fetch_public(None, "https://unicomics.ru/a", hosts=HOSTS, headers={},
                     deadline=time.monotonic() - 1)
