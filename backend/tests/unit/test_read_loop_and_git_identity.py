from app.agent.recovery.policy import FailureTracker, action_signature
from app.tools.terminal import runner


def test_identical_reads_blocked_until_state_changes():
    t = FailureTracker(max_repeat_reads=2)
    sig = action_signature("fs_read", {"path": "a.py"})
    t.record(sig, True, "fs_read")
    assert not t.read_loop(sig)
    t.record(sig, True, "fs_read")
    assert t.read_loop(sig)  # third identical read with nothing changed is pointless
    # A state-changing action makes re-reading useful again.
    t.record(action_signature("fs_write", {"path": "a.py"}), True, "fs_write")
    assert not t.read_loop(sig)


def test_read_loop_state_survives_checkpoint_restore():
    t = FailureTracker()
    sig = action_signature("fs_list", {"path": "."})
    t.record(sig, True, "fs_list")
    t.record(sig, True, "fs_list")
    t2 = FailureTracker()
    t2.restore(t.snapshot())
    assert t2.read_loop(sig)


def test_non_read_tools_never_count_as_read_loops():
    t = FailureTracker()
    sig = action_signature("browser_scroll", {"dy": 600})
    for _ in range(5):
        t.record(sig, True, "browser_scroll")
    assert not t.read_loop(sig)


def test_git_fallback_identity_only_when_user_has_none(monkeypatch, tool_ctx, workspace):
    monkeypatch.setattr(runner, "_user_has_git_identity", lambda: False)
    env = runner.git_env(tool_ctx, workspace)
    assert env["GIT_AUTHOR_NAME"] == "AURA Agent" and env["GIT_COMMITTER_EMAIL"] == "aura-agent@localhost"
    monkeypatch.setattr(runner, "_user_has_git_identity", lambda: True)
    env = runner.git_env(tool_ctx, workspace)
    assert "GIT_AUTHOR_NAME" not in env and "GIT_COMMITTER_EMAIL" not in env
