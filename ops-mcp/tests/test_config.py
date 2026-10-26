import pytest

from mangalibre_ops_mcp.config import Settings


def test_accepts_ssh_alias_and_https_url():
    settings = Settings(
        ssh_host="mangalibre-prod",
        health_url="https://mangalibre.com/api/health",
    )
    assert settings.allow_deploy is False
    assert settings.allow_ambiguous_mutations is False
    assert settings.allow_moderation_mutations is False
    assert settings.allow_github_mutations is False


def test_github_configuration_requires_owner_repository():
    with pytest.raises(ValueError):
        Settings(ssh_host="prod", github_repository="broken")


@pytest.mark.parametrize("host", ["user@host", "host;id", "host name", ""])
def test_rejects_non_alias_ssh_targets(host):
    with pytest.raises(ValueError):
        Settings(ssh_host=host)


@pytest.mark.parametrize("path", ["/", "opt/app", "/opt/../root", "/opt/app;id"])
def test_rejects_unsafe_remote_paths(path):
    with pytest.raises(ValueError):
        Settings(ssh_host="prod", remote_command=path)


def test_rejects_non_https_health_url():
    with pytest.raises(ValueError):
        Settings(ssh_host="prod", health_url="http://mangalibre.com/api/health")
