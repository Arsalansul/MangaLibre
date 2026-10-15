import asyncio

from mangalibre_ops_mcp.config import Settings
from mangalibre_ops_mcp.runner import SshRunner


class FakeProcess:
    returncode = 0

    async def communicate(self):
        return b"x" * 1100, b""


def test_runner_uses_argument_list_and_truncates(monkeypatch):
    captured = {}

    async def fake_exec(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return FakeProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    settings = Settings(
        ssh_host="prod",
        health_url="https://mangalibre.com/api/health",
        max_output_chars=1000,
    )
    result = asyncio.run(SshRunner(settings).run("logs", "backend", "100"))
    assert captured["args"][-2:] == (
        "prod",
        "sudo -n -- /usr/local/sbin/mangalibre-ops logs backend 100",
    )
    assert captured["kwargs"].get("shell") is None
    assert captured["kwargs"]["stdin"] == asyncio.subprocess.DEVNULL
    assert result.truncated is True
    assert result.stdout.endswith("...[truncated]")
