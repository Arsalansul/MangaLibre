from pathlib import Path


WRAPPER = Path(__file__).parents[1] / "server" / "mangalibre-ops"


def test_wrapper_contains_deploy_safety_invariants():
    script = WRAPPER.read_text(encoding="utf-8")
    assert "flock -n" in script
    assert "pg_dump" in script
    assert 'git merge --ff-only "$target"' in script
    assert "releases.orphaned" in script
    assert script.count("orphaned-release canary is stale") == 2
    assert '"${COMPOSE[@]}" up -d --build' in script
    assert "[JWT_REDACTED]" in script
    assert "observed_at" in script
    assert "updated_at, observed" not in script
    assert "retired_chapter_diagnostics" in script
    assert "ambiguous_queue" in script
    assert "ambiguous-list" in script
    assert "ALLOW_AMBIGUOUS_MUTATIONS" in script
    assert "moderation-list" in script
    assert "moderation-decide" in script
    assert "ALLOW_MODERATION_MUTATIONS" in script
    assert "mangalibre-moderation.lock" in script
    assert "app.scripts.moderation_ops" in script
    assert "mangalibre-ambiguous.lock" in script
    assert "app.scripts.ambiguous_ops" in script
    assert "recent_orphans" in script
    assert "release.updated_at >= now() - interval '48 hours'" in script
    assert "source_rank <= 5" in script
    assert "down -v" not in script
    assert "reset --hard" not in script


def test_wrapper_rejects_unknown_commands():
    script = WRAPPER.read_text(encoding="utf-8")
    assert "moderation-decide, ambiguous-list" in script
