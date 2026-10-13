from __future__ import annotations

import asyncio
from dataclasses import dataclass
import shlex

from .config import Settings


@dataclass(frozen=True)
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    def as_dict(self) -> dict[str, object]:
        return {"ok": self.ok, "exit_code": self.exit_code, "stdout": self.stdout,
                "stderr": self.stderr, "truncated": self.truncated}


class RemoteCommandError(RuntimeError):
    def __init__(self, operation: str, result: CommandResult):
        super().__init__(f"{operation} failed with exit code {result.exit_code}")
        self.operation = operation
        self.result = result


class SshRunner:
    def __init__(self, settings: Settings):
        self.settings = settings

    async def run(self, *arguments: str, timeout: int | None = None) -> CommandResult:
        command = shlex.join(
            ["sudo", "-n", "--", self.settings.remote_command, *arguments]
        )
        process = await asyncio.create_subprocess_exec(
            "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=yes", self.settings.ssh_host, command,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                process.communicate(),
                timeout=timeout or self.settings.command_timeout_seconds,
            )
        except TimeoutError:
            process.kill()
            await process.wait()
            raise TimeoutError("remote command timed out") from None

        stdout = stdout_bytes.decode("utf-8", errors="replace")
        stderr = stderr_bytes.decode("utf-8", errors="replace")
        limit = self.settings.max_output_chars
        truncated = len(stdout) > limit or len(stderr) > limit
        if len(stdout) > limit:
            stdout = stdout[:limit] + "\n...[truncated]"
        if len(stderr) > limit:
            stderr = stderr[:limit] + "\n...[truncated]"
        return CommandResult(process.returncode, stdout, stderr, truncated)
