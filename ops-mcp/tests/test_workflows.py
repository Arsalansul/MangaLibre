import asyncio

import pytest

from mangalibre_ops_mcp.config import Settings
from mangalibre_ops_mcp.runner import CommandResult
from mangalibre_ops_mcp import workflows


SHA = "a" * 40


class FakeRunner:
    def __init__(self, result=None):
        self.result = result or CommandResult(0, "ok", "")
        self.calls = []

    async def run(self, *arguments, timeout=None):
        self.calls.append((arguments, timeout))
        return self.result


def settings(**kwargs):
    values = {"ssh_host": "prod", "health_url": "https://mangalibre.ru/api/health"}
    values.update(kwargs)
    return Settings(**values)


def test_logs_are_allowlisted_and_bounded():
    runner = FakeRunner()
    result = asyncio.run(workflows.get_logs(settings(), runner, "backend", 100))
    assert result["ok"] is True
    assert runner.calls[0] == (("logs", "backend", "100"), None)
    with pytest.raises(ValueError):
        asyncio.run(workflows.get_logs(settings(), runner, "backend; id", 100))
    with pytest.raises(ValueError):
        asyncio.run(workflows.get_logs(settings(), runner, "backend", 501))


def test_database_accepts_only_named_reports():
    runner = FakeRunner()
    asyncio.run(workflows.get_db_report(settings(), runner, "canary_status"))
    assert runner.calls[0] == (("db-report", "canary_status"), None)
    asyncio.run(
        workflows.get_db_report(settings(), runner, "retired_chapter_diagnostics")
    )
    assert runner.calls[1] == (
        ("db-report", "retired_chapter_diagnostics"), None
    )
    with pytest.raises(ValueError):
        asyncio.run(workflows.get_db_report(settings(), runner, "select * from users"))


def test_deploy_requires_full_sha_confirmation_and_feature_flag():
    runner = FakeRunner()
    with pytest.raises(ValueError):
        asyncio.run(workflows.deploy(settings(), runner, "abc", "abc"))
    with pytest.raises(ValueError):
        asyncio.run(workflows.deploy(settings(allow_deploy=True), runner, SHA, "b" * 40))
    with pytest.raises(PermissionError):
        asyncio.run(workflows.deploy(settings(), runner, SHA, SHA))
    assert runner.calls == []


def test_deploy_calls_only_allowlisted_wrapper_operation():
    runner = FakeRunner()
    asyncio.run(workflows.deploy(settings(allow_deploy=True), runner, SHA, SHA))
    arguments, timeout = runner.calls[0]
    assert arguments == ("deploy", SHA)
    assert timeout == 900
