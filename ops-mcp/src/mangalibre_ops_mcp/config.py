from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import PurePosixPath
import re
from urllib.parse import urlparse


_SSH_ALIAS = re.compile(r"^[A-Za-z0-9_.-]+$")
_SAFE_PATH = re.compile(r"^/[A-Za-z0-9_./-]+$")


def _bool_env(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false")


@dataclass(frozen=True)
class Settings:
    ssh_host: str
    remote_dir: str = "/opt/mangalibre"
    health_url: str = "https://example.invalid/api/health"
    backup_dir: str = "/opt/backups/mangalibre"
    deploy_branch: str = "master"
    allow_deploy: bool = False
    command_timeout_seconds: int = 60
    deploy_timeout_seconds: int = 900
    max_output_chars: int = 30_000

    def __post_init__(self) -> None:
        if not _SSH_ALIAS.fullmatch(self.ssh_host):
            raise ValueError("ssh_host must be a simple SSH config alias")
        self._validate_path("remote_dir", self.remote_dir)
        self._validate_path("backup_dir", self.backup_dir)
        if not re.fullmatch(r"[A-Za-z0-9._/-]+", self.deploy_branch):
            raise ValueError("deploy_branch contains unsupported characters")
        parsed = urlparse(self.health_url)
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError("health_url must be an HTTPS URL without credentials")
        if self.command_timeout_seconds < 1 or self.deploy_timeout_seconds < 1:
            raise ValueError("timeouts must be positive")
        if not 1_000 <= self.max_output_chars <= 200_000:
            raise ValueError("max_output_chars must be between 1000 and 200000")

    @staticmethod
    def _validate_path(name: str, value: str) -> None:
        path = PurePosixPath(value)
        if value == "/" or not _SAFE_PATH.fullmatch(value) or ".." in path.parts:
            raise ValueError(f"{name} must be a safe absolute POSIX path")

    @classmethod
    def from_env(cls) -> "Settings":
        host = os.getenv("MANGALIBRE_OPS_SSH_HOST", "").strip()
        if not host:
            raise ValueError("MANGALIBRE_OPS_SSH_HOST is required")
        return cls(
            ssh_host=host,
            remote_dir=os.getenv("MANGALIBRE_OPS_REMOTE_DIR", "/opt/mangalibre"),
            health_url=os.getenv("MANGALIBRE_OPS_HEALTH_URL", "https://example.invalid/api/health"),
            backup_dir=os.getenv("MANGALIBRE_OPS_BACKUP_DIR", "/opt/backups/mangalibre"),
            deploy_branch=os.getenv("MANGALIBRE_OPS_DEPLOY_BRANCH", "master"),
            allow_deploy=_bool_env("MANGALIBRE_OPS_ALLOW_DEPLOY"),
            command_timeout_seconds=int(os.getenv("MANGALIBRE_OPS_COMMAND_TIMEOUT_SECONDS", "60")),
            deploy_timeout_seconds=int(os.getenv("MANGALIBRE_OPS_DEPLOY_TIMEOUT_SECONDS", "900")),
            max_output_chars=int(os.getenv("MANGALIBRE_OPS_MAX_OUTPUT_CHARS", "30000")),
        )
