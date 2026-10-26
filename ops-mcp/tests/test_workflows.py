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
    values = {"ssh_host": "prod", "health_url": "https://mangalibre.com/api/health"}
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
    asyncio.run(workflows.get_db_report(settings(), runner, "ambiguous_queue"))
    assert runner.calls[2] == (("db-report", "ambiguous_queue"), None)
    with pytest.raises(ValueError):
        asyncio.run(workflows.get_db_report(settings(), runner, "select * from users"))


def test_ambiguous_queue_arguments_are_bounded():
    runner = FakeRunner()
    asyncio.run(workflows.get_ambiguous_queue(
        settings(), runner, page=2, limit=10, source="mwx-remanga",
    ))
    assert runner.calls[0] == (
        ("ambiguous-list", "mwx-remanga", "2", "10"), 120,
    )
    with pytest.raises(ValueError):
        asyncio.run(workflows.get_ambiguous_queue(
            settings(), runner, page=1, limit=100, source="",
        ))
    with pytest.raises(ValueError):
        asyncio.run(workflows.get_ambiguous_queue(
            settings(), runner, page=1, limit=10, source="x;id",
        ))


def test_moderation_queue_arguments_are_bounded():
    runner = FakeRunner()
    asyncio.run(workflows.get_moderation_queue(
        settings(), runner, page=2, limit=10, status="quarantined", query="Берсерк",
    ))
    assert runner.calls[0] == (
        ("moderation-list", "quarantined", "2", "10", "Берсерк"), 120,
    )
    with pytest.raises(ValueError):
        asyncio.run(workflows.get_moderation_queue(
            settings(), runner, page=1, limit=31, status="quarantined",
        ))
    with pytest.raises(ValueError):
        asyncio.run(workflows.get_moderation_queue(
            settings(), runner, page=1, limit=10, status="pending",
        ))
    with pytest.raises(ValueError):
        asyncio.run(workflows.get_moderation_queue(
            settings(), runner, page=1, limit=10, status="quarantined", query="x\nid",
        ))


def test_moderation_decision_requires_flags_confirmation_and_matching_id():
    runner = FakeRunner()
    with pytest.raises(PermissionError):
        asyncio.run(workflows.decide_moderation(
            settings(), runner, title_id=17, action="approve",
            expected_status="quarantined", confirm_title_id=17, confirm=True,
        ))
    enabled = settings(allow_moderation_mutations=True)
    with pytest.raises(ValueError):
        asyncio.run(workflows.decide_moderation(
            enabled, runner, title_id=17, action="approve",
            expected_status="quarantined", confirm_title_id=18, confirm=True,
        ))
    asyncio.run(workflows.decide_moderation(
        enabled, runner, title_id=17, action="block",
        expected_status="quarantined", confirm_title_id=17, confirm=True,
    ))
    assert runner.calls == [
        (("moderation-decide", "17", "block", "quarantined", "-"), 120),
    ]
    asyncio.run(workflows.decide_moderation(
        enabled, runner, title_id=18, action="set_rating",
        expected_status="quarantined", confirm_title_id=18, confirm=True,
        content_rating="explicit",
    ))
    assert runner.calls[-1] == (
        ("moderation-decide", "18", "set_rating", "quarantined", "explicit"), 120,
    )


def test_ambiguous_mutations_require_both_feature_flag_and_confirmation():
    runner = FakeRunner()
    with pytest.raises(PermissionError):
        asyncio.run(workflows.resolve_ambiguous(
            settings(), runner, candidate_ids=[1], action="skip",
            title_id=None, confirm=True,
        ))
    enabled = settings(allow_ambiguous_mutations=True)
    with pytest.raises(ValueError):
        asyncio.run(workflows.resolve_ambiguous(
            enabled, runner, candidate_ids=[1], action="skip",
            title_id=None, confirm=False,
        ))
    asyncio.run(workflows.resolve_ambiguous(
        enabled, runner, candidate_ids=[1, 2], action="link",
        title_id=9, confirm=True,
    ))
    assert runner.calls == [(("ambiguous-resolve", "1,2", "link", "9"), 300)]


def test_merge_link_requires_distinct_positive_titles():
    runner = FakeRunner()
    enabled = settings(allow_ambiguous_mutations=True)
    with pytest.raises(ValueError):
        asyncio.run(workflows.merge_link_ambiguous(
            enabled, runner, candidate_ids=[1], keep_id=5, drop_id=5, confirm=True,
        ))
    asyncio.run(workflows.merge_link_ambiguous(
        enabled, runner, candidate_ids=[1], keep_id=5, drop_id=6, confirm=True,
    ))
    assert runner.calls == [
        (("ambiguous-merge-link", "1", "5", "6"), 600),
    ]


def test_github_mutations_require_flag_and_confirmation():
    with pytest.raises(PermissionError):
        asyncio.run(workflows.close_parser_issue(
            settings(), issue_number=1, confirm=True,
        ))
    enabled = settings(allow_github_mutations=True)
    with pytest.raises(ValueError):
        asyncio.run(workflows.close_parser_issue(
            enabled, issue_number=1, confirm=False,
        ))
    with pytest.raises(ValueError):
        asyncio.run(workflows.comment_parser_issue(
            enabled, issue_number=1, body="", confirm=True,
        ))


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
