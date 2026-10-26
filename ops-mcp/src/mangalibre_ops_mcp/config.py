from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import PurePosixPath
from pathlib import Path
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
    health_url: str = "https://example.invalid/api/health"
    remote_command: str = "/usr/local/sbin/mangalibre-ops"
    allow_deploy: bool = False
    allow_ambiguous_mutations: bool = False
    allow_moderation_mutations: bool = False
    github_repository: str = ""
    github_app_id: str = ""
    github_app_installation_id: str = ""
    github_app_private_key_file: str = ""
    github_api_base_url: str = "https://api.github.com"
    allow_github_mutations: bool = False
    command_timeout_seconds: int = 60
    deploy_timeout_seconds: int = 900
    max_output_chars: int = 30_000

    def __post_init__(self) -> None:
        if not _SSH_ALIAS.fullmatch(self.ssh_host):
            raise ValueError("ssh_host must be a simple SSH config alias")
        self._validate_path("remote_command", self.remote_command)
        parsed = urlparse(self.health_url)
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError("health_url must be an HTTPS URL without credentials")
        if self.command_timeout_seconds < 1 or self.deploy_timeout_seconds < 1:
            raise ValueError("timeouts must be positive")
        if not 1_000 <= self.max_output_chars <= 200_000:
            raise ValueError("max_output_chars must be between 1000 and 200000")
        if self.github_repository and not re.fullmatch(
            r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", self.github_repository
        ):
            raise ValueError("github_repository must use owner/repository format")
        parsed_github = urlparse(self.github_api_base_url)
        if (parsed_github.scheme != "https" or not parsed_github.netloc
                or parsed_github.username or parsed_github.password):
            raise ValueError("github_api_base_url must be HTTPS without credentials")

    @property
    def github_enabled(self) -> bool:
        return all((
            self.github_repository,
            self.github_app_id,
            self.github_app_installation_id,
            self.github_app_private_key_file,
        ))

    def require_github(self) -> None:
        if not self.github_enabled:
            raise ValueError(
                "GitHub App is not configured; set MANGALIBRE_GITHUB_REPOSITORY, "
                "MANGALIBRE_GITHUB_APP_ID, MANGALIBRE_GITHUB_APP_INSTALLATION_ID "
                "and MANGALIBRE_GITHUB_APP_PRIVATE_KEY_FILE"
            )
        key_path = Path(self.github_app_private_key_file).expanduser()
        if not key_path.is_file():
            raise ValueError("configured GitHub App private key file does not exist")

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
            health_url=os.getenv("MANGALIBRE_OPS_HEALTH_URL", "https://example.invalid/api/health"),
            remote_command=os.getenv(
                "MANGALIBRE_OPS_REMOTE_COMMAND", "/usr/local/sbin/mangalibre-ops"
            ),
            allow_deploy=_bool_env("MANGALIBRE_OPS_ALLOW_DEPLOY"),
            allow_ambiguous_mutations=_bool_env(
                "MANGALIBRE_OPS_ALLOW_AMBIGUOUS_MUTATIONS"
            ),
            allow_moderation_mutations=_bool_env(
                "MANGALIBRE_OPS_ALLOW_MODERATION_MUTATIONS"
            ),
            github_repository=os.getenv("MANGALIBRE_GITHUB_REPOSITORY", "").strip(),
            github_app_id=os.getenv("MANGALIBRE_GITHUB_APP_ID", "").strip(),
            github_app_installation_id=os.getenv(
                "MANGALIBRE_GITHUB_APP_INSTALLATION_ID", ""
            ).strip(),
            github_app_private_key_file=os.getenv(
                "MANGALIBRE_GITHUB_APP_PRIVATE_KEY_FILE", ""
            ).strip(),
            github_api_base_url=os.getenv(
                "MANGALIBRE_GITHUB_API_BASE_URL", "https://api.github.com"
            ).strip(),
            allow_github_mutations=_bool_env(
                "MANGALIBRE_OPS_ALLOW_GITHUB_MUTATIONS"
            ),
            command_timeout_seconds=int(os.getenv("MANGALIBRE_OPS_COMMAND_TIMEOUT_SECONDS", "60")),
            deploy_timeout_seconds=int(os.getenv("MANGALIBRE_OPS_DEPLOY_TIMEOUT_SECONDS", "900")),
            max_output_chars=int(os.getenv("MANGALIBRE_OPS_MAX_OUTPUT_CHARS", "30000")),
        )
