"""What a failed source request is evidence *about*.

A pass that cannot tell "this page is gone" from "this site is down" punishes
the wrong thing. `source_sweep` gave every failure alike a seven-day cooldown
on the individual mapping, so MangaPDF's origin going down behind Cloudflare --
HTTP 522 to every request -- took a hundred and forty-four innocent mappings a
day out of rotation, and would have emptied the source in nine.

The taxonomy is shared rather than spelled twice because it is exactly the part
that must not drift: `chapter_refresh` parks a mapping and sends a person a bug
report on this reading, and the sweep decides a week of silence on it.

Unrecognised failures return None on purpose, and callers must not fold that
into "not the mapping's fault". The two deserve opposite defaults. Skipping a
cooldown is only safe when the site is provably at fault, because an unstamped
mapping is drawn first again next pass and every pass after -- `due_mappings`
orders by id and has no other tiebreak -- so a single undiagnosed row would
plug its source's queue for good.
"""

from __future__ import annotations

import urllib.error
from enum import Enum

import httpx

from app.vendor.mwx.engine import ParserError


class SourceFailure(Enum):
    """Who the caller may hold to account for a failed request."""

    # The mapping was deleted between being drawn and being used. Nobody
    # failed and there is nothing to record.
    GONE = "gone"
    # The site answered, and said this page is not there. About the row.
    MISSING = "missing"
    # The site answered with a deterministic refusal -- 403, 400. About the
    # row as far as any caller here can tell, and usually a changed contract.
    REFUSED = "refused"
    # The site did not answer, answered that it could not, or refused the
    # account we sign in with. About the site, by construction: none of those
    # can be evidence against the particular mapping that happened to ask.
    UNAVAILABLE = "unavailable"
    # The page arrived and we could not read it. About our adapter.
    MALFORMED = "malformed"


class SourceLoginRefused(Exception):
    """The site read our sign-in form and said no.

    Deliberately not a `ParserError`: `chapter_refresh` treats one of those as
    terminal, so a rotated password would park every mapping it drew and send
    a person a bug report per title. The account being wrong is one fact about
    one source, and it is the same fact every time.

    The message must stay free of the response body. `_stop_source` writes
    `str(exc)` into a database column and into Telegram, and although this
    exception no longer reaches that path, a cookie put here would only have
    to be forwarded once.
    """


class SourceDeadlineExceeded(Exception):
    """A worker thread ran out of the time it was allowed to hold a slot.

    A thread cannot be cancelled, so a walk that keeps starting requests holds
    one of its source's two html slots until its own socket timeouts run out --
    hours, for a chapter with five hundred pages. Stopping it is the only way
    the slot comes back.

    Deliberately neither a `ParserError` nor a `SourceLoginRefused`. The first
    reads as MALFORMED below, and `MwxSession` arms an hour-long cooldown on
    any verdict that is neither None nor UNAVAILABLE, so a source that was
    merely slow would go dark; the second arms that cooldown directly.
    """


class SourceTitleRedirectedToSearch(ParserError):
    """The source returned a search page in place of one mapped title."""


class UnexpectedSourcePageError(RuntimeError):
    """A successful HTTP response that is a temporary service page.

    Some sources return status 200 for maintenance or overload pages. The
    bytes are not evidence that one title mapping or parser recipe is broken,
    so callers must treat this the same way as a source outage.
    """


class BlockedSourceRedirect(ValueError):
    """An allowed source sent a permanent redirect to an unlisted hostname."""

    def __init__(self, from_host: str, to_host: str, status: int):
        self.from_host = from_host
        self.to_host = to_host
        self.status = status
        super().__init__(f"Blocked source redirect HTTP {status}: {from_host} → {to_host}")


def blocked_source_redirect(exc: BaseException) -> BlockedSourceRedirect | None:
    if isinstance(exc, BlockedSourceRedirect):
        return exc
    if isinstance(exc, ParserError) and isinstance(exc.__cause__, BlockedSourceRedirect):
        return exc.__cause__
    return None


# Answered, but not with the page: the row is wrong, not the site.
MISSING_STATUSES = frozenset({404, 410})
# "Not now" rather than "not ever". Retrying is the documented response to all
# three, so none of them may cost a mapping its place in the rotation.
BUSY_STATUSES = frozenset({408, 425, 429})


def _from_status(status: int) -> SourceFailure | None:
    if status in MISSING_STATUSES:
        return SourceFailure.MISSING
    if status >= 500 or status in BUSY_STATUSES:
        return SourceFailure.UNAVAILABLE
    if 400 <= status < 500:
        return SourceFailure.REFUSED
    # A caller that raised on a 2xx or a 3xx raised on something other than the
    # status, and nothing about the source follows from the number alone.
    return None


def classify(exc: BaseException) -> SourceFailure | None:
    """Read one failed request. None means the failure is not recognised.

    Order matters twice over: `HTTPError` is a `URLError`, and `ParserError`
    has to be unwrapped before either, because the MWX engine flattens both
    into its own exception and the cause is the only thing left that says
    whether the site answered at all.
    """
    if isinstance(
        exc,
        (SourceLoginRefused, SourceDeadlineExceeded, UnexpectedSourcePageError, BlockedSourceRedirect),
    ):
        # Nothing about the drawn mapping: the site never got as far as being
        # asked for it, or we stopped asking. Reported as UNAVAILABLE rather
        # than earning a sixth verdict because every caller would treat a
        # sixth one identically, and an unread distinction is one that drifts.
        return SourceFailure.UNAVAILABLE
    if isinstance(exc, LookupError):
        return SourceFailure.GONE
    if isinstance(exc, SourceTitleRedirectedToSearch):
        return SourceFailure.MISSING
    if isinstance(exc, ParserError):
        cause = exc.__cause__
        verdict = classify(cause) if cause is not None else None
        # No cause, or a cause that says nothing about the network: the bytes
        # got here and the adapter is what could not cope.
        return verdict if verdict is not None else SourceFailure.MALFORMED
    if isinstance(exc, urllib.error.HTTPError):
        return _from_status(exc.code)
    if isinstance(exc, urllib.error.URLError):
        # A read that ran out of time says as much about how much work the
        # title is as about the site; see the httpx timeouts below.
        if isinstance(exc.reason, TimeoutError):
            return None
        return SourceFailure.UNAVAILABLE
    if isinstance(exc, httpx.HTTPStatusError):
        return _from_status(exc.response.status_code)
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        # Never reached the site at all, so there is nothing here that could
        # be about one mapping. Read and pool timeouts are deliberately not in
        # this list: those are ambiguous between a slow site and a title with
        # three thousand chapters, and only the site may skip the cooldown.
        return SourceFailure.UNAVAILABLE
    return None


def blames_the_source(verdict: SourceFailure | None) -> bool:
    """True only when the failure cannot have been about the mapping.

    The whole taxonomy exists for this one question, and it is deliberately
    the narrowest possible answer to it: everything else, recognised or not,
    keeps the cooldown it has always had.
    """
    return verdict is SourceFailure.UNAVAILABLE
