"""The server's own voice: what it says, to whom, and how often.

An alert is worth having only if it is read, and it is read only if it is rare.
Most of what is pinned here is therefore about staying quiet -- the unchanged
condition that says nothing for an hour, the deploy that configured no alert
chat, the failure to deliver that must not take a background pass down with it.
The one thing that must always speak is a condition whose text has changed,
because a count that moved is news the previous message did not carry.
"""
import asyncio
import json

import httpx
import pytest

from app.core.config import Settings, get_settings
from app.services import telegram
from app.services.telegram import Alert


def _configured(**overrides) -> Settings:
    values = {
        "TELEGRAM_BOT_TOKEN": "424242:test-token",
        "TELEGRAM_BUG_CHAT_ID": "-1001234567890",
        "TELEGRAM_ALERT_CHAT_ID": "-1009876543210",
        **overrides,
    }
    return Settings(**values)


@pytest.fixture(autouse=True)
def _forget_what_was_said():
    """Each test starts with a bot that has never spoken."""
    telegram.forget_alerts()
    yield
    telegram.forget_alerts()
    get_settings.cache_clear()


@pytest.fixture
def telegram_transport(monkeypatch):
    """Point the module client at a recorded transport instead of the network."""

    def install(handler=None) -> list[httpx.Request]:
        seen: list[httpx.Request] = []
        answer = handler or (lambda request: httpx.Response(200, json={"ok": True}))

        def record(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return answer(request)

        monkeypatch.setattr(
            telegram,
            "_client",
            httpx.AsyncClient(
                transport=httpx.MockTransport(record),
                base_url="https://api.telegram.org",
            ),
        )
        return seen

    yield install
    asyncio.run(telegram.close_client())


@pytest.mark.asyncio
async def test_an_alert_goes_to_the_alert_chat_and_not_the_report_one(
    monkeypatch, telegram_transport
):
    """Mixing them is how an alert ends up scrolled past between two reports."""
    monkeypatch.setattr(telegram, "get_settings", _configured)
    seen = telegram_transport()

    assert await telegram.send_alert("canary.example", "no work in two passes") is Alert.SENT

    body = json.loads(seen[0].content)
    assert body["chat_id"] == "-1009876543210"
    assert "no work in two passes" in body["text"]
    # No parse_mode: an alert carries counts, SQL and exception text, and a
    # stray underscore or angle bracket must not be able to make Telegram
    # refuse the one message that says the server is in trouble.
    assert "parse_mode" not in body
    assert body["link_preview_options"] == {"is_disabled": True}


@pytest.mark.asyncio
async def test_the_same_condition_is_reported_once_and_then_left_alone(
    monkeypatch, telegram_transport
):
    """The canaries run every five minutes; a broken one stays broken."""
    monkeypatch.setattr(telegram, "get_settings", _configured)
    seen = telegram_transport()

    assert await telegram.send_alert("canary.example", "12 sources dropped") is Alert.SENT
    for _ in range(11):
        assert await telegram.send_alert(
            "canary.example", "12 sources dropped"
        ) is Alert.REPEATED

    assert len(seen) == 1


@pytest.mark.asyncio
async def test_a_condition_that_changed_speaks_immediately(monkeypatch, telegram_transport):
    """400 is not 12. Holding that back for an hour is holding back the news."""
    monkeypatch.setattr(telegram, "get_settings", _configured)
    seen = telegram_transport()

    assert await telegram.send_alert("canary.example", "12 sources dropped") is Alert.SENT
    assert await telegram.send_alert("canary.example", "400 sources dropped") is Alert.SENT
    # And the new text is what is now held, so it in turn goes quiet.
    assert await telegram.send_alert(
        "canary.example", "400 sources dropped"
    ) is Alert.REPEATED

    assert len(seen) == 2
    assert "400" in json.loads(seen[1].content)["text"]


@pytest.mark.asyncio
async def test_two_conditions_do_not_silence_each_other(monkeypatch, telegram_transport):
    """The cooldown is per condition; one broken pass must not mask a second."""
    monkeypatch.setattr(telegram, "get_settings", _configured)
    seen = telegram_transport()

    assert await telegram.send_alert("canary.a", "same words") is Alert.SENT
    assert await telegram.send_alert("canary.b", "same words") is Alert.SENT

    assert len(seen) == 2


@pytest.mark.asyncio
async def test_the_cooldown_expiring_turns_the_alert_into_a_reminder(
    monkeypatch, telegram_transport
):
    """Said once and never again would let a fault be forgotten rather than fixed."""
    monkeypatch.setattr(
        telegram, "get_settings",
        lambda: _configured(TELEGRAM_ALERT_COOLDOWN_SECONDS=60.0),
    )
    seen = telegram_transport()
    # The module's own name for the clock, not `time.monotonic` itself: httpx
    # reads that one too, and patching it there made this test's readings
    # depend on how many times the HTTP client happened to look at the time.
    ticks = [0.0, 30.0, 61.0]
    monkeypatch.setattr(telegram, "monotonic", lambda: ticks.pop(0))

    assert await telegram.send_alert("canary.example", "still broken") is Alert.SENT
    assert await telegram.send_alert("canary.example", "still broken") is Alert.REPEATED
    assert await telegram.send_alert("canary.example", "still broken") is Alert.SENT

    assert len(seen) == 2


@pytest.mark.asyncio
async def test_a_deploy_with_no_alert_chat_sends_nothing_and_says_so(
    monkeypatch, telegram_transport
):
    """A token alone does not turn alerts on: the bug bot must not become the pager."""
    monkeypatch.setattr(
        telegram, "get_settings", lambda: _configured(TELEGRAM_ALERT_CHAT_ID="")
    )
    seen = telegram_transport()

    assert await telegram.send_alert("canary.example", "nobody to tell") is Alert.DISABLED
    assert seen == []


@pytest.mark.asyncio
async def test_a_failure_to_deliver_is_reported_rather_than_raised(
    monkeypatch, telegram_transport
):
    """The caller is a background pass whose real work is already done.

    An exception here would fail a pass that succeeded, which is the alerting
    system causing the outage it exists to report.
    """
    monkeypatch.setattr(telegram, "get_settings", _configured)

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to host", request=request)

    telegram_transport(unreachable)
    assert await telegram.send_alert("canary.example", "something") is Alert.FAILED


@pytest.mark.asyncio
async def test_an_alert_that_never_arrived_is_tried_again(monkeypatch, telegram_transport):
    """Otherwise one bad minute buys an hour of silence about a live fault."""
    monkeypatch.setattr(telegram, "get_settings", _configured)
    attempts: list[httpx.Request] = []

    def refuses_once(request: httpx.Request) -> httpx.Response:
        if len(attempts) == 1:
            return httpx.Response(502, text="bad gateway")
        return httpx.Response(200, json={"ok": True})

    attempts = telegram_transport(refuses_once)
    assert await telegram.send_alert("canary.example", "down") is Alert.FAILED
    assert await telegram.send_alert("canary.example", "down") is Alert.SENT
    assert len(attempts) == 2


@pytest.mark.asyncio
async def test_a_refusal_never_writes_the_bot_token_to_the_log(
    monkeypatch, telegram_transport, caplog
):
    """The alert path posts to the same token-bearing URL the report path does."""
    monkeypatch.setattr(telegram, "get_settings", _configured)
    telegram_transport(
        lambda request: httpx.Response(401, text=f"unauthorized: {request.url}")
    )

    with caplog.at_level("WARNING"):
        assert await telegram.send_alert("canary.example", "x") is Alert.FAILED

    assert "424242:test-token" not in caplog.text
    assert "<token>" in caplog.text


def test_health_reports_whether_this_deploy_can_speak_at_all():
    """A healthy silent server looks exactly like a healthy mute one from outside."""
    assert _configured().alerts_enabled is True
    assert _configured(TELEGRAM_ALERT_CHAT_ID="").alerts_enabled is False
    # The token is the other half, and it is shared with the report path -- so
    # a deploy that turned bug reports off turns alerts off with them.
    assert _configured(TELEGRAM_BOT_TOKEN="").alerts_enabled is False
    # And the same question about the other channel, which is reported next
    # to it in `/api/health` because the two fail independently: a deploy can
    # be able to page an operator and unable to tell a machine it is alive.
    assert _configured().heartbeat_enabled is False
    assert _configured(HEARTBEAT_PING_URL="https://hc-ping.test/0").heartbeat_enabled is True
    # Whitespace is not a URL. An operator who pasted an empty line into the
    # env file has configured nothing, and a switch that believed otherwise
    # would spend every tick failing to call an address that is one space.
    assert _configured(HEARTBEAT_PING_URL="   ").heartbeat_enabled is False


@pytest.mark.asyncio
async def test_a_notice_carries_no_warning_mark_and_is_never_deduplicated(
    monkeypatch, telegram_transport
):
    """The digest is routine, and the two things `send_alert` does would hurt it.

    The warning mark on a message that is not a warning trains the reader to
    ignore the mark. And the cooldown is keyed on the text, so a digest whose
    numbers happened not to move would be suppressed -- which is precisely
    the digest that proves the channel still works while nothing is going on.
    """
    monkeypatch.setattr(telegram, "get_settings", _configured)
    seen = telegram_transport()

    for _ in range(3):
        assert await telegram.send_notice("nothing has changed") is Alert.SENT

    assert len(seen) == 3
    body = json.loads(seen[0].content)
    assert body["text"] == "nothing has changed"
    assert not body["text"].startswith("⚠")


@pytest.mark.asyncio
async def test_a_refused_message_is_remembered_and_an_accepted_one_forgets_it(
    monkeypatch, telegram_transport
):
    """What the heartbeat reads, and the only record that the channel is down.

    A healthy deployment sends nothing, so the bot's ability to reach anybody
    is learned only by trying. Both senders keep the same book, because a
    refused notice says exactly as much about the channel as a refused alert.
    """
    monkeypatch.setattr(telegram, "get_settings", _configured)
    answers = [
        httpx.Response(403, text="bot was kicked"),
        httpx.Response(200, json={"ok": True}),
        httpx.Response(403, text="bot was kicked"),
        httpx.Response(200, json={"ok": True}),
    ]
    telegram_transport(lambda request: answers.pop(0))

    assert await telegram.send_alert("canary.example", "down") is Alert.FAILED
    assert telegram.delivery_is_failing() is True
    assert await telegram.send_alert("canary.other", "also down") is Alert.SENT
    assert telegram.delivery_is_failing() is False

    assert await telegram.send_notice("the daily digest") is Alert.FAILED
    assert telegram.delivery_is_failing() is True
    assert await telegram.send_notice("the daily digest") is Alert.SENT
    assert telegram.delivery_is_failing() is False


@pytest.mark.asyncio
async def test_a_deploy_with_no_alert_chat_records_no_failure(
    monkeypatch, telegram_transport
):
    """Nothing was attempted, so nothing was learned about the channel.

    Treating DISABLED as a failure would withhold the heartbeat for ever on
    every deployment that chose not to configure Telegram, which is a switch
    that pages about a decision somebody already made on purpose.
    """
    monkeypatch.setattr(
        telegram, "get_settings", lambda: _configured(TELEGRAM_ALERT_CHAT_ID="")
    )
    telegram_transport()

    assert await telegram.send_alert("canary.example", "nobody to tell") is Alert.DISABLED
    assert await telegram.send_notice("nobody to tell") is Alert.DISABLED
    assert telegram.delivery_is_failing() is False


@pytest.mark.asyncio
async def test_a_repeated_alert_records_no_failure(monkeypatch, telegram_transport):
    """Suppressed on purpose is not the same as swallowed by a network.

    This is the other half of why `Alert` has four members rather than being
    a boolean, and it is checked here because a REPEATED that cleared the
    flag would be just as wrong as one that set it -- both would report on a
    request that was never made.
    """
    monkeypatch.setattr(telegram, "get_settings", _configured)
    telegram_transport()

    assert await telegram.send_alert("canary.example", "same words") is Alert.SENT
    assert await telegram.send_alert("canary.example", "same words") is Alert.REPEATED
    assert telegram.delivery_is_failing() is False


@pytest.mark.asyncio
async def test_a_bug_report_telegram_refused_is_not_the_alert_channel_going_down(
    monkeypatch, telegram_transport
):
    """A different chat, and a different consequence.

    The bot can be removed from the bug group while the alert group still
    works, so a failed report says nothing about whether an operator can be
    reached. Counting it would withhold the heartbeat over a visitor's
    misrouted message -- which is why the bookkeeping lives where the `Alert`
    is decided rather than in `_post`, which both paths share.
    """
    monkeypatch.setattr(telegram, "get_settings", _configured)
    telegram_transport(lambda request: httpx.Response(403, text="bot was kicked"))

    assert await telegram.send_bug_report("a reader's report") is False
    assert telegram.delivery_is_failing() is False


@pytest.mark.asyncio
async def test_one_refusal_does_not_stand_as_evidence_for_the_rest_of_the_day(
    monkeypatch, telegram_transport
):
    """The flaw a permanent mark hides: a healthy deployment never speaks.

    Only a fault produces an alert, so the next request after a refused one is
    the daily digest -- and until then `heartbeat.check` would withhold its
    ping. One 500 from Telegram's edge would read, to an external switch, as a
    site that had been down since breakfast.
    """
    monkeypatch.setattr(telegram, "get_settings", _configured)
    telegram_transport(lambda request: httpx.Response(500, text="edge said no"))
    clock = [1000.0]
    monkeypatch.setattr(telegram, "monotonic", lambda: clock[0])

    assert await telegram.send_alert("canary.example", "nobody heard this") is Alert.FAILED
    assert telegram.delivery_is_failing() is True

    # Still inside the window: the outage may well be going on.
    clock[0] += telegram.DELIVERY_FAILURE_TTL_SECONDS - 1
    assert telegram.delivery_is_failing() is True

    clock[0] += 2
    assert telegram.delivery_is_failing() is False


@pytest.mark.asyncio
async def test_a_second_refusal_pushes_the_window_forward(
    monkeypatch, telegram_transport
):
    """An outage that lasts keeps the mark alive on its own.

    The window lapses only when nothing has tried and failed for its whole
    length, so a channel that is genuinely down and being spoken to stays
    flagged for as long as that is true.
    """
    monkeypatch.setattr(telegram, "get_settings", _configured)
    telegram_transport(lambda request: httpx.Response(500, text="still no"))
    clock = [1000.0]
    monkeypatch.setattr(telegram, "monotonic", lambda: clock[0])

    assert await telegram.send_alert("canary.one", "first") is Alert.FAILED

    clock[0] += telegram.DELIVERY_FAILURE_TTL_SECONDS - 60
    assert await telegram.send_alert("canary.two", "second") is Alert.FAILED

    # Past the first mark's expiry, well inside the second's.
    clock[0] += 120
    assert telegram.delivery_is_failing() is True


@pytest.mark.asyncio
async def test_a_message_that_got_through_clears_the_mark_without_waiting(
    monkeypatch, telegram_transport
):
    """Evidence of health beats the expiry, which is only absence of evidence."""
    monkeypatch.setattr(telegram, "get_settings", _configured)
    answers = iter([httpx.Response(500, text="no"), httpx.Response(200, json={"ok": True})])
    telegram_transport(lambda request: next(answers))
    clock = [1000.0]
    monkeypatch.setattr(telegram, "monotonic", lambda: clock[0])

    assert await telegram.send_alert("canary.one", "lost") is Alert.FAILED
    assert telegram.delivery_is_failing() is True

    clock[0] += 5
    assert await telegram.send_notice("the digest") is Alert.SENT
    assert telegram.delivery_is_failing() is False
