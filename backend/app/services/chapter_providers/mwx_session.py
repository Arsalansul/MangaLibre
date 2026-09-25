"""One signed-in identity per source, shared by the engines it builds.

MangaBuff hides a title's chapter list behind a login, and `MwxChapterProvider`
builds a fresh `MwxEngine` -- and so a fresh cookie jar -- for every single
operation. Every metadata refresh and every reader opening a chapter therefore
performed a full sign-in: `GET /login` for the CSRF token, then `POST /login`.
At the sweep's budget of thirty mappings per twenty-minute pass that is over
two thousand sign-ins a day from one address with one account, and the reader
path adds one per chapter opened on top. That is what gets an account locked,
and it is why the source is currently held out of background sync.

Three pieces, and each of them is load-bearing:

* a **snapshot** of the cookies rather than a shared jar. `http.cookiejar` walks
  its dict without taking its own lock -- `CookieJar.__iter__` is a bare
  `deepvalues(self._cookies)`, and httpx calls it on every request through
  `Client.build_request` -- while another thread's response inserts under it.
  Two of our threads share a source, so a live jar would eventually raise
  "dictionary changed size during iteration" instead of fetching a page.
  (Handing `httpx.Cookies` to `httpx.Client` would not have shared anything at
  all: its constructor copies that case into a private jar.)
* a **generation** counter, because a lock alone only serialises the stampede.
  When the identity goes stale every operation in flight discovers it at once,
  and each would take the lock in turn and sign in again. An engine says which
  generation it is holding, and a newer one means somebody has already done it.
* a **refusal cooldown**, because a rotated password is the case that actually
  bans the account. Without it a wrong credential is retried by the next
  mapping, immediately, for as long as the process runs -- thirty attempts a
  pass, which is indistinguishable from credential stuffing.

Cookies and three scalars are all this may ever hold. Response bodies stay on
the engine and die with it: moving `title_html` here to "save a request" would
make it a cache of somebody else's page, across readers, which is the one thing
this project does not do.
"""

from __future__ import annotations

import copy
import threading
import time
from http.cookiejar import CookieJar
from typing import Callable

from app.services.source_failures import SourceFailure, SourceLoginRefused, classify

# Long enough to outlive the canary. `sources_dropped` has to name the source on
# two consecutive sweep passes before Telegram says anything, which is forty
# minutes; a cooldown shorter than that lets a real attempt slip into the second
# pass, and one that happens to succeed resets the streak and nobody is ever
# told. The recovery path for a bad credential is an .env edit, which restarts
# the process and clears this anyway, so there is nothing to gain past an hour.
REFUSAL_COOLDOWN_SECONDS = 3600
# An identity minted this recently has not expired, whatever the page looks
# like. Without the floor, a title whose chapter list is genuinely empty reads
# as a dead session and buys a sign-in on every refresh, forever.
SESSION_TRUST_SECONDS = 60


class MwxSession:
    """The identity; the engine owns the requests that establish it.

    Every provider has one, whether or not its source has a login, so the four
    places that build an engine stay free of per-parser conditionals.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cookies: tuple = ()
        # 0 means nobody has signed in yet, which is also what an engine that
        # adopts before the first sign-in carries -- so `> seen` is false for
        # it and it goes on to sign in itself.
        self._generation = 0
        self._minted = 0.0
        self._refused_until = 0.0

    def adopt(self) -> tuple[int, CookieJar]:
        """A private jar seeded with whoever signed in last."""
        with self._lock:
            return self._generation, self._fill(CookieJar())

    def sign_in(
        self, seen: int, perform: Callable[[], None], jar: CookieJar
    ) -> int:
        """Sign in unless somebody already has, and report the generation.

        `perform` does the source's own HTTP against the client that owns
        `jar`, so this class never learns what a login looks like. It raises
        `SourceLoginRefused` when the site said no.
        """
        with self._lock:
            if self._generation > seen:
                # Somebody signed in while this caller was waiting for the
                # lock. Taking their cookies is the whole point of the
                # generation: otherwise every waiter signs in again.
                self._fill(jar)
                return self._generation
            now = time.monotonic()
            if now < self._refused_until:
                raise SourceLoginRefused(
                    "sign-in refused recently; not retrying yet"
                )
            try:
                perform()
            except SourceLoginRefused:
                self._refused_until = now + REFUSAL_COOLDOWN_SECONDS
                raise
            except Exception as exc:
                verdict = classify(exc)
                if verdict is None or verdict is SourceFailure.UNAVAILABLE:
                    # The site was down, busy, or never answered. Retrying is
                    # the right response to all of those, and arming the
                    # cooldown on a timeout would take the source dark for an
                    # hour over a slow minute.
                    raise
                self._refused_until = now + REFUSAL_COOLDOWN_SECONDS
                raise SourceLoginRefused(
                    f"the sign-in form answered {verdict.value}"
                ) from exc
            self._generation += 1
            self._minted = now
            self._cookies = self._snapshot(jar)
            return self._generation

    def remember(self, generation: int, jar) -> None:
        """Keep the jar an operation ended with, if it is still the current one.

        Laravel pushes the session's expiry forward on every response, so the
        cookies an engine finishes with outlive the ones it started with. The
        generation check is what stops an engine that was signed out midway
        from writing its useless jar over a good identity.
        """
        if generation <= 0:
            return
        with self._lock:
            if generation != self._generation:
                return
            cookies = self._snapshot(jar)
            if cookies:
                self._cookies = cookies

    def minted_within(self, seconds: float) -> bool:
        with self._lock:
            return self._generation > 0 and time.monotonic() - self._minted < seconds

    @staticmethod
    def _snapshot(jar) -> tuple:
        # Copied on the way in and again on the way out, so no `Cookie` object
        # is ever reachable from two jars. They are a handful per source.
        return tuple(copy.copy(cookie) for cookie in jar)

    def _fill(self, jar: CookieJar) -> CookieJar:
        for cookie in self._cookies:
            jar.set_cookie(copy.copy(cookie))
        return jar
