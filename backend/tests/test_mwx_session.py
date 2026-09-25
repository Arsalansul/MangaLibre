"""What the shared identity does when the sign-in itself fails.

Only one of these answers may take the source dark for an hour, and telling
them apart is the whole of it: a site that is busy gets retried, an account
that is wrong does not.
"""

import http.cookiejar
import threading
import time

import httpx
import pytest

from app.services.chapter_providers.mwx_session import (
    REFUSAL_COOLDOWN_SECONDS, MwxSession,
)
from app.services.source_failures import SourceLoginRefused


def _status(code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "https://example.test/login")
    return httpx.HTTPStatusError(
        str(code), request=request, response=httpx.Response(code, request=request)
    )


def _cookie(name: str = "session") -> http.cookiejar.Cookie:
    return http.cookiejar.Cookie(
        version=0, name=name, value="abc", port=None, port_specified=False,
        domain="example.test", domain_specified=True, domain_initial_dot=False,
        path="/", path_specified=True, secure=False, expires=None, discard=False,
        comment=None, comment_url=None, rest={},
    )


def _signs_in(jar):
    def perform():
        jar.set_cookie(_cookie())

    return perform


def test_the_cookies_handed_out_are_copies():
    """A shared live jar is the implementation that breaks under two threads.

    `CookieJar.__iter__` is a bare `deepvalues(self._cookies)` with no lock,
    and httpx walks it on every request while another thread's response
    inserts into it. Copying on the way in and again on the way out is what
    keeps any single `Cookie` object reachable from exactly one jar.
    """
    session = MwxSession()
    first = http.cookiejar.CookieJar()
    session.sign_in(0, _signs_in(first), first)

    _, adopted = session.adopt()
    mine = list(adopted)
    assert [cookie.name for cookie in mine] == ["session"]
    assert all(cookie is not kept for cookie in mine for kept in session._cookies)


def test_a_busy_login_is_retried_rather_than_cooling_the_source_down():
    """429, 503, a refused connection: none of them is an answer about us.

    Arming the hour on one of these would take a source dark over a slow
    minute, which is the opposite of what the cooldown is for.
    """
    for failure in (_status(429), _status(503),
                    httpx.ConnectError(
                        "refused",
                        request=httpx.Request("POST", "https://example.test/login"),
                    )):
        session = MwxSession()

        def perform():
            raise failure

        with pytest.raises(type(failure)):
            session.sign_in(0, perform, http.cookiejar.CookieJar())
        # Untouched, so the caller still sees the site's own failure -- and
        # the next mapping is free to try again.
        assert session._refused_until == 0.0


def test_a_deterministic_refusal_arms_the_cooldown():
    """403 and 404 come back only after the site has read the form.

    That is the shape of a rotated password, and retrying it thirty times a
    pass is indistinguishable from credential stuffing.
    """
    for failure in (_status(403), _status(404)):
        session = MwxSession()

        def perform():
            raise failure

        with pytest.raises(SourceLoginRefused) as caught:
            session.sign_in(0, perform, http.cookiejar.CookieJar())
        assert session._refused_until > time.monotonic()
        assert caught.value.__cause__ is failure

        # And the next caller is refused without a request being made.
        with pytest.raises(SourceLoginRefused):
            session.sign_in(0, lambda: pytest.fail("asked again"),
                            http.cookiejar.CookieJar())


def test_the_cooldown_outlives_the_canary():
    """canaries.py needs the source named on two consecutive sweep passes.

    At a twenty-minute interval that is forty minutes of silence before
    anybody is told; a shorter cooldown lets an attempt slip into the second
    pass, and one that happens to succeed resets the streak forever.
    """
    assert REFUSAL_COOLDOWN_SECONDS >= 40 * 60


def test_a_waiter_takes_the_winners_cookies_instead_of_signing_in():
    """The generation, not the lock, is what collapses the stampede.

    A lock alone serialises it: every operation in flight discovers the dead
    identity at the same moment and each signs in again in turn.
    """
    session = MwxSession()
    first = http.cookiejar.CookieJar()
    generation = session.sign_in(0, _signs_in(first), first)

    late = http.cookiejar.CookieJar()
    assert session.sign_in(0, lambda: pytest.fail("signed in twice"), late) == generation
    assert [cookie.name for cookie in late] == ["session"]


def test_a_stale_engine_cannot_overwrite_a_newer_identity():
    """An engine signed out midway ends with a jar worth less than nothing.

    Without the generation check it would write that jar over the good one on
    close, and every engine built afterwards would adopt the dead session.
    """
    session = MwxSession()
    jar = http.cookiejar.CookieJar()
    stale = session.sign_in(0, _signs_in(jar), jar)
    renewed = http.cookiejar.CookieJar()
    session.sign_in(stale, _signs_in(renewed), renewed)

    session.remember(stale, http.cookiejar.CookieJar())

    assert [cookie.name for cookie in session._cookies] == ["session"]


def test_one_sign_in_survives_a_thread_race():
    """Two of our threads share a source; both find it anonymous at once."""
    session = MwxSession()
    ready = threading.Barrier(2)
    attempts = []
    lock = threading.Lock()

    def work():
        jar = http.cookiejar.CookieJar()
        seen, _ = session.adopt()
        ready.wait(5)

        def perform():
            with lock:
                attempts.append(1)
            jar.set_cookie(_cookie())

        session.sign_in(seen, perform, jar)

    threads = [threading.Thread(target=work) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
        assert not thread.is_alive()

    assert attempts == [1]
