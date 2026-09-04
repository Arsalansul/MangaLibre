import pytest

from app.api.nyora import _TOKEN


@pytest.mark.parametrize("token", [
    "eyJhIjoxfQ.q7Kz-3xY_0aBcDeF",
    "a.b",
])
def test_proxy_accepts_the_signed_token_layout_the_bridge_mints(token):
    assert _TOKEN.match(token)


@pytest.mark.parametrize("token", [
    "../../images/secret",
    "no-signature",
    "payload.signature.extra",
    "payload.sig nature",
    "",
])
def test_proxy_rejects_anything_that_is_not_a_bridge_token(token):
    # The token is pasted into the bridge URL, so a value that is not a
    # payload.signature pair must never reach the request builder.
    assert _TOKEN.match(token) is None
