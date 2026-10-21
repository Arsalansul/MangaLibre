"""Which failures a mapping can be held to account for, and which it cannot.

The verdicts decide two different punishments -- a week out of the sweep's
rotation, and a parked mapping with a bug report attached -- so the line
between them is worth pinning one status code at a time.
"""

import urllib.error

import httpx
import pytest

from app.services.source_failures import (
    SourceFailure, SourceLoginRefused, UnexpectedSourcePageError,
    blames_the_source, classify,
)
from app.vendor.mwx.engine import ParserError


def _status(code: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://example.test/x")
    return httpx.HTTPStatusError(
        str(code), request=request, response=httpx.Response(code, request=request)
    )


def _parser(cause: BaseException | None) -> ParserError:
    failure = ParserError("could not read")
    failure.__cause__ = cause
    return failure


@pytest.mark.parametrize("code", [500, 502, 503, 522])
def test_the_site_failing_is_never_evidence_against_one_mapping(code):
    """MangaPDF answered 522 to every request, and every mapping was stamped.

    A 5xx is produced before anything about the requested page is consulted,
    so it cannot distinguish the title we asked about from any other.
    """
    assert classify(_status(code)) is SourceFailure.UNAVAILABLE
    assert blames_the_source(classify(_status(code)))


@pytest.mark.parametrize("code", [408, 425, 429])
def test_being_asked_to_wait_is_not_the_mapping_being_wrong(code):
    """Retrying is the documented answer to all three, not a cooldown."""
    assert classify(_status(code)) is SourceFailure.UNAVAILABLE


@pytest.mark.parametrize("code", [404, 410])
def test_a_page_the_site_says_is_gone_is_about_the_mapping(code):
    assert classify(_status(code)) is SourceFailure.MISSING
    assert not blames_the_source(classify(_status(code)))


@pytest.mark.parametrize("code", [400, 401, 403])
def test_a_flat_refusal_is_not_treated_as_the_site_being_down(code):
    """This is why the sweep may not reuse `chapter_refresh`'s boolean.

    That one asks "can our parser still read this source", and answers yes to
    everything outside 4xx. A Cloudflare-fronted site that starts answering
    403 site-wide is far more common than a 522, and reading it as an outage
    would let one edge block skip the cooldown for every mapping behind it.
    """
    assert classify(_status(code)) is SourceFailure.REFUSED
    assert not blames_the_source(classify(_status(code)))


def test_a_network_failure_wrapped_by_the_engine_still_reaches_the_verdict():
    """MWX flattens urllib into ParserError; the cause is all that is left."""
    assert classify(_parser(urllib.error.URLError("connection reset"))) is (
        SourceFailure.UNAVAILABLE
    )


def test_a_wrapped_http_error_is_read_by_its_status_not_by_its_wrapper():
    """A 404 the engine wrapped is still the page being gone.

    Without this the sweep would never stamp an MWX mapping whose slug moved,
    and two such rows at the head of a source's id-ordered queue would be
    redrawn every pass forever -- the source would stop sweeping entirely.
    """
    wrapped = urllib.error.HTTPError("u", 404, "Not Found", None, None)
    assert classify(_parser(wrapped)) is SourceFailure.MISSING
    wrapped = urllib.error.HTTPError("u", 503, "Unavailable", None, None)
    assert classify(_parser(wrapped)) is SourceFailure.UNAVAILABLE


def test_a_page_we_could_not_read_is_our_own_fault():
    assert classify(_parser(None)) is SourceFailure.MALFORMED
    assert classify(_parser(ValueError("no chapters"))) is SourceFailure.MALFORMED


def test_a_mapping_that_vanished_mid_pass_is_not_a_failure():
    assert classify(LookupError("mapping 7 is gone")) is SourceFailure.GONE
    assert not blames_the_source(classify(LookupError("gone")))


def test_never_reaching_the_site_blames_the_site():
    request = httpx.Request("GET", "https://example.test/x")
    for exc in (httpx.ConnectError("refused", request=request),
                httpx.ConnectTimeout("timed out", request=request)):
        assert classify(exc) is SourceFailure.UNAVAILABLE


@pytest.mark.parametrize("exc", [
    TimeoutError("took too long"),
    httpx.ReadTimeout("slow", request=httpx.Request("GET", "https://e.test/x")),
    urllib.error.URLError(TimeoutError("slow")),
    RuntimeError("something else entirely"),
    ValueError("Source response exceeds size limit"),
])
def test_an_unrecognised_failure_gets_no_verdict_and_keeps_its_cooldown(exc):
    """None must never be folded into "not the mapping's fault".

    A timeout is ambiguous between a slow site and a title with three
    thousand chapters, and an unstamped mapping is drawn first again next
    pass and every pass after -- `due_mappings` orders by id with no other
    tiebreak. One undiagnosed row would plug its source's queue for good, so
    only a failure we can prove belongs to the site may skip the stamp.
    """
    assert not blames_the_source(classify(exc))


def test_a_refused_sign_in_is_about_the_source_and_nothing_else():
    """The site never got as far as being asked for the drawn mapping.

    It reports UNAVAILABLE rather than earning a sixth verdict because every
    caller would treat a sixth one identically, and an unread distinction is
    one that drifts.
    """
    refusal = SourceLoginRefused("the sign-in form answered refused")
    assert classify(refusal) is SourceFailure.UNAVAILABLE
    assert blames_the_source(classify(refusal))


def test_a_temporary_200_service_page_is_about_the_source():
    failure = UnexpectedSourcePageError("maintenance")
    assert classify(failure) is SourceFailure.UNAVAILABLE
    assert blames_the_source(classify(failure))


def test_a_login_refusal_is_not_a_parser_error():
    """chapter_refresh reads a ParserError with a non-network cause as final.

    Were this one, a rotated password would park every mapping the pass drew
    and send a person a bug report per title, when the one fact to report is
    that the account is wrong.
    """
    assert not isinstance(SourceLoginRefused("no"), ParserError)
