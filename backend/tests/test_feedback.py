"""The bug report form, from the posted field to the outbound message.

This is the one endpoint an anonymous visitor can use to make the server send
something outward, so most of what is pinned here is what happens when the form
is abused rather than when it is used: the honeypot, the per-address limit, the
refusal when the limit cannot be checked, and the escaping that keeps a report
written in angle brackets from breaking the message it travels in.
"""
import asyncio
import json

import httpx
import pytest
from fastapi import BackgroundTasks, HTTPException, Request
from pydantic import ValidationError

from app.api import feedback
from app.core.config import Settings, get_settings
from app.schemas.schemas import BUG_REPORT_MAX_LENGTH, BugReportRequest
from app.services import telegram
from app.services.rate_limit import RateLimitUnavailable, RateLimiter


def _configured(**overrides) -> Settings:
    values = {
        "TELEGRAM_BOT_TOKEN": "424242:test-token",
        "TELEGRAM_BUG_CHAT_ID": "-1001234567890",
        **overrides,
    }
    return Settings(**values)


@pytest.fixture(autouse=True)
def _forget_cached_settings():
    yield
    get_settings.cache_clear()


def _request(user_agent: str = "Firefox/140.0", host: str = "203.0.113.7") -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/feedback/bug",
            "headers": [(b"user-agent", user_agent.encode())],
            "client": (host, 54321),
            "query_string": b"",
        }
    )


class _AlwaysAnswers:
    """Stands in for the rate limiter when the limit is not what is under test."""

    def __init__(self, answer=True):
        self._answer = answer

    async def hit(self, bucket, identity, *, limit, window_seconds):
        if isinstance(self._answer, Exception):
            raise self._answer
        return self._answer


# --- The message that reaches the group ---


def test_a_report_written_in_html_stays_text():
    message = telegram.build_message(
        category="Ошибка сайта",
        description="<b>жирный</b> & <script>alert(1)</script>",
        page_url="https://example.org/title/7?a=1&b=2",
    )
    assert "<script>" not in message
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in message
    assert "a=1&amp;b=2" in message
    # The markup the module writes itself survives; only the values are escaped.
    assert message.startswith("\U0001f41e <b>Ошибка сайта</b>")


def test_a_report_with_no_name_is_still_attributed():
    message = telegram.build_message(category="Другое", description="что-то сломалось")
    assert "<b>User:</b> anonymous" in message
    # Nothing was filled in, so nothing is claimed.
    assert "Contact" not in message
    assert "Page" not in message
    assert "Browser" not in message


def test_where_the_reader_was_rides_on_the_header_line():
    message = telegram.build_message(
        category="Ошибка в главе",
        description="страница 5 пустая",
        context="Ван-Пис · Глава 12 · стр. 5 · <MangaDex>",
    )
    head, second = message.split("\n")[:2]
    assert head == "\U0001f41e <b>Ошибка в главе</b>"
    # Second line, so a group's chat list -- two lines of preview -- already
    # says which chapter a report is about. Still escaped like everything else.
    assert second == "<i>Ван-Пис · Глава 12 · стр. 5 · &lt;MangaDex&gt;</i>"


def test_a_report_from_outside_the_reader_has_no_context_line():
    message = telegram.build_message(category="Другое", description="сломалось")
    assert message.split("\n")[1] == ""


def test_a_browser_string_cannot_grow_without_limit():
    message = telegram.build_message(
        category="Другое", description="x", user_agent="M" * 4000
    )
    assert "M" * telegram.USER_AGENT_LIMIT in message
    assert "M" * (telegram.USER_AGENT_LIMIT + 1) not in message


def test_an_oversized_message_is_cut_rather_than_refused():
    # Escaping is what makes this reachable at all: 3000 ampersands become 15000
    # characters, so a description inside the form's own limit can still exceed
    # Telegram's. The cut is what keeps the report from being rejected outright.
    message = telegram.build_message(
        category="Ошибка сайта",
        description="&" * BUG_REPORT_MAX_LENGTH,
        page_url="https://example.org/title/7",
    )
    assert len(message) == telegram.MESSAGE_LIMIT
    assert message.endswith("…")


# --- Delivery ---


@pytest.fixture
def telegram_transport(monkeypatch):
    """Point the module client at a recorded transport instead of the network."""

    def install(handler) -> list[httpx.Request]:
        seen: list[httpx.Request] = []

        def record(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return handler(request)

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
async def test_a_report_is_posted_without_a_link_preview(monkeypatch, telegram_transport):
    monkeypatch.setattr(telegram, "get_settings", _configured)
    seen = telegram_transport(lambda request: httpx.Response(200, json={"ok": True}))

    assert await telegram.send_bug_report("отчёт") is True

    assert seen[0].url.path == "/bot424242:test-token/sendMessage"
    body = json.loads(seen[0].content)
    assert body["chat_id"] == "-1001234567890"
    assert body["parse_mode"] == "HTML"
    # Otherwise every report carries a preview card of the page it is about.
    assert body["link_preview_options"] == {"is_disabled": True}


@pytest.mark.asyncio
async def test_telegram_refusing_a_report_is_not_an_exception(monkeypatch, telegram_transport):
    monkeypatch.setattr(telegram, "get_settings", _configured)
    telegram_transport(lambda request: httpx.Response(403, text="bot was kicked"))
    # This runs after the response has gone out, where raising would reach the
    # log as an unhandled error with no request attached to it.
    assert await telegram.send_bug_report("отчёт") is False


@pytest.mark.asyncio
async def test_telegram_being_unreachable_is_not_an_exception(monkeypatch, telegram_transport):
    monkeypatch.setattr(telegram, "get_settings", _configured)

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to host", request=request)

    telegram_transport(unreachable)
    assert await telegram.send_bug_report("отчёт") is False


@pytest.mark.asyncio
async def test_a_failure_to_deliver_never_writes_the_bot_token_to_the_log(
    monkeypatch, telegram_transport, caplog
):
    """The token is in the path of every request, so it can ride out on anything.

    httpx today builds transport errors from a message that holds no URL, so
    this is not a live leak -- it is the guard that keeps one from appearing.
    A later httpx putting the request line into the message, or an intermediary
    echoing the URL back, would otherwise reach the log unnoticed.
    """
    monkeypatch.setattr(telegram, "get_settings", _configured)

    def echoes_the_url(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot connect to {request.url}", request=request)

    telegram_transport(echoes_the_url)
    with caplog.at_level("WARNING"):
        assert await telegram.send_bug_report("отчёт") is False

    assert "424242:test-token" not in caplog.text
    assert "<token>" in caplog.text
    # The class is the only thing left saying what went wrong.
    assert "ConnectError" in caplog.text


@pytest.mark.asyncio
async def test_a_timeout_with_no_message_still_names_its_cause(
    monkeypatch, telegram_transport, caplog
):
    # httpx maps a read timeout to an exception whose str() is empty, which
    # used to log a line with a blank where the reason belongs.
    monkeypatch.setattr(telegram, "get_settings", _configured)

    def times_out(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("", request=request)

    telegram_transport(times_out)
    with caplog.at_level("WARNING"):
        assert await telegram.send_bug_report("отчёт") is False
    assert "ReadTimeout" in caplog.text


@pytest.mark.asyncio
async def test_a_refusal_quoting_the_url_back_is_redacted_too(
    monkeypatch, telegram_transport, caplog
):
    # Telegram answers 401 with its own body, and a proxy in front of it may
    # answer with the request line instead. Both go through the same door.
    monkeypatch.setattr(telegram, "get_settings", _configured)
    telegram_transport(lambda request: httpx.Response(
        401, text=f"no such bot: {request.url}"))
    with caplog.at_level("WARNING"):
        assert await telegram.send_bug_report("отчёт") is False
    assert "424242:test-token" not in caplog.text
    assert "<token>" in caplog.text


@pytest.mark.asyncio
async def test_nothing_is_sent_when_telegram_is_not_configured(monkeypatch, telegram_transport):
    monkeypatch.setattr(telegram, "get_settings", Settings)
    seen = telegram_transport(lambda request: httpx.Response(200, json={"ok": True}))
    assert await telegram.send_bug_report("отчёт") is False
    assert seen == []


# --- The limit ---


class _FakePipeline:
    def __init__(self, count, fail=False):
        self._count = count
        self._fail = fail
        self.calls: list[tuple] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    def incr(self, key):
        self.calls.append(("incr", key))

    def expire(self, key, seconds, nx=False):
        self.calls.append(("expire", key, seconds, nx))

    async def execute(self):
        if self._fail:
            raise ConnectionError("Redis is down")
        return [self._count, True]


class _FakeRedis:
    def __init__(self, count=1, fail=False):
        self.pipe = _FakePipeline(count, fail)

    def pipeline(self, transaction=True):
        return self.pipe


async def _resolved(value):
    return value


def _limiter(monkeypatch, redis) -> RateLimiter:
    limiter = RateLimiter()
    monkeypatch.setattr(limiter, "_get_redis", lambda: _resolved(redis))
    return limiter


@pytest.mark.asyncio
async def test_the_window_starts_at_the_first_attempt(monkeypatch):
    redis = _FakeRedis(count=1)
    limiter = _limiter(monkeypatch, redis)

    assert await limiter.hit("bug-report", "203.0.113.7", limit=3, window_seconds=3600) is True

    # NX, so a burst of attempts cannot keep pushing the expiry further out and
    # leave an address blocked for as long as it keeps trying.
    assert redis.pipe.calls == [
        ("incr", "webmanga:ratelimit:bug-report:203.0.113.7"),
        ("expire", "webmanga:ratelimit:bug-report:203.0.113.7", 3600, True),
    ]


@pytest.mark.asyncio
async def test_one_attempt_past_the_limit_is_refused(monkeypatch):
    limiter = _limiter(monkeypatch, _FakeRedis(count=4))
    assert await limiter.hit("bug-report", "203.0.113.7", limit=3, window_seconds=3600) is False


@pytest.mark.asyncio
async def test_the_limit_is_closed_rather_than_open_when_redis_is_gone(monkeypatch):
    limiter = _limiter(monkeypatch, _FakeRedis(fail=True))
    # Deliberately unlike the caches here, which treat an outage as a miss: an
    # unmetered channel into a private group is not undone by Redis returning.
    with pytest.raises(RateLimitUnavailable):
        await limiter.hit("bug-report", "203.0.113.7", limit=3, window_seconds=3600)


# --- The endpoint ---


def _payload(**overrides) -> BugReportRequest:
    return BugReportRequest(**{"description": "глава 12 не открывается", **overrides})


async def _post(monkeypatch, payload, *, limiter=None, settings=None, user=None):
    monkeypatch.setattr(feedback, "settings", settings or _configured())
    monkeypatch.setattr(feedback, "rate_limiter", limiter or _AlwaysAnswers())
    background = BackgroundTasks()
    result = await feedback.report_bug(payload, _request(), background, user)
    return result, background


@pytest.mark.asyncio
async def test_an_accepted_report_is_sent_after_the_answer(monkeypatch):
    result, background = await _post(monkeypatch, _payload(category="chapter"))

    assert result == {"status": "accepted"}
    # Queued rather than awaited: someone who has just written down what went
    # wrong should not be kept waiting on another site's API to acknowledge it.
    assert [task.func for task in background.tasks] == [feedback.send_bug_report]
    message = background.tasks[0].args[0]
    assert "Ошибка в главе" in message
    # Read from the header, so the form cannot dictate what the browser is.
    assert "<b>Browser:</b> Firefox/140.0" in message
    assert "<b>User:</b> anonymous" in message


@pytest.mark.asyncio
async def test_a_report_from_the_reader_carries_what_was_being_read(monkeypatch):
    _, background = await _post(
        monkeypatch, _payload(category="page", context="Ван-Пис · Глава 12 · стр. 5")
    )
    assert "<i>Ван-Пис · Глава 12 · стр. 5</i>" in background.tasks[0].args[0]


@pytest.mark.asyncio
async def test_a_filled_honeypot_is_answered_exactly_like_a_real_report(monkeypatch):
    result, background = await _post(monkeypatch, _payload(website="https://spam.example"))

    assert result == {"status": "accepted"}
    # Nothing sent, and nothing in the answer says so: a bot that can tell the
    # two apart simply stops filling the field.
    assert background.tasks == []


@pytest.mark.asyncio
async def test_too_many_reports_from_one_address_are_refused(monkeypatch):
    with pytest.raises(HTTPException) as refused:
        await _post(monkeypatch, _payload(), limiter=_AlwaysAnswers(False))
    assert refused.value.status_code == 429


@pytest.mark.asyncio
async def test_a_report_is_refused_when_the_limit_cannot_be_checked(monkeypatch):
    with pytest.raises(HTTPException) as refused:
        await _post(
            monkeypatch, _payload(), limiter=_AlwaysAnswers(RateLimitUnavailable("down"))
        )
    assert refused.value.status_code == 503


@pytest.mark.asyncio
async def test_the_form_reports_itself_unavailable_without_a_token(monkeypatch):
    with pytest.raises(HTTPException) as refused:
        await _post(monkeypatch, _payload(), settings=Settings())
    assert refused.value.status_code == 503


@pytest.mark.asyncio
async def test_the_button_is_not_offered_without_a_token(monkeypatch):
    monkeypatch.setattr(feedback, "settings", Settings())
    assert (await feedback.feedback_config())["enabled"] is False
    monkeypatch.setattr(feedback, "settings", _configured())
    assert (await feedback.feedback_config())["enabled"] is True


# --- What the form accepts ---


@pytest.mark.parametrize("description", ["", "   ", "\n\t "])
def test_a_report_that_says_nothing_is_rejected(description):
    with pytest.raises(ValidationError):
        BugReportRequest(description=description)


def test_a_description_past_the_limit_is_rejected():
    with pytest.raises(ValidationError):
        BugReportRequest(description="ы" * (BUG_REPORT_MAX_LENGTH + 1))


def test_an_unknown_category_is_rejected():
    with pytest.raises(ValidationError):
        BugReportRequest(description="сломалось", category="javascript:alert(1)")


@pytest.mark.parametrize(
    "page_url", ["javascript:alert(1)", "data:text/html,<script>", "not a url"]
)
def test_only_a_web_address_is_kept_as_the_page(page_url):
    # The value lands in a message that whoever reads reports will click.
    assert BugReportRequest(description="сломалось", page_url=page_url).page_url is None


def test_a_blank_contact_is_not_a_contact():
    assert BugReportRequest(description="сломалось", contact="   ").contact is None


def test_a_blank_context_is_not_a_context():
    assert BugReportRequest(description="сломалось", context="  ").context is None


def test_a_context_past_the_limit_is_rejected():
    # It is a label the reader's own page fills in, so anything longer than a
    # label is not the reader's page.
    with pytest.raises(ValidationError):
        BugReportRequest(description="сломалось", context="ы" * 301)
