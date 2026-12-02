"""Tests for run_record.sweep_dead, the sweep a desk runs from outside.

Every path is pointed at tmp_path by the autouse fixture, so nothing here can read or
write the real store under the user profile. pid_alive is faked per test.
"""

import json
from datetime import datetime, timedelta

import pytest

import run_record


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    root = tmp_path / "state" / "work"
    monkeypatch.setattr(run_record, "RECORD_DIR", root)
    monkeypatch.setattr(run_record, "RUNS_DIR", root / "runs")
    monkeypatch.setattr(run_record, "FINISHED_DIR", root / "finished")
    monkeypatch.setattr(run_record, "MARKER_DIR", root / "markers")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _write(name, **fields):
    rec = {"item": str(name), "phase": "build", "session": "session-a", "pid": 4242,
           "worktree": None, "baselines": [], "hands": [],
           "heartbeat": datetime.now().isoformat(timespec="seconds"),
           "started": datetime.now().isoformat(timespec="seconds")}
    rec.update(fields)
    run_record.RUNS_DIR.mkdir(parents=True, exist_ok=True)
    (run_record.RUNS_DIR / ("%s.json" % name)).write_text(json.dumps(rec), encoding="utf-8")


def _finished():
    return sorted(run_record.FINISHED_DIR.glob("*.json")) if run_record.FINISHED_DIR.exists() else []


def _pids(monkeypatch, alive):
    monkeypatch.setattr(run_record, "pid_alive", lambda pid: alive)


def test_live_session_is_skipped(monkeypatch):
    _pids(monkeypatch, False)
    _write(94268, session="session-a")
    assert run_record.sweep_dead({"session-a"}) == []
    assert run_record.load(94268)["phase"] == "build"


def test_live_pid_is_skipped_even_when_the_session_is_unlisted(monkeypatch):
    _pids(monkeypatch, True)
    _write(94268)
    assert run_record.sweep_dead({"someone-else"}) == []
    assert run_record.load(94268)["phase"] == "build"


def test_empty_live_set_is_still_conservative_on_a_live_pid(monkeypatch):
    _pids(monkeypatch, True)
    _write(94268)
    assert run_record.sweep_dead(set()) == []
    assert run_record.load(94268)["phase"] == "build"
    assert _finished() == []


def test_dead_pid_and_missing_worktree_is_finished(monkeypatch, tmp_path):
    _pids(monkeypatch, False)
    _write(94268, worktree=str(tmp_path / "gone"))
    assert run_record.sweep_dead(set()) == [("94268", "finished")]
    assert run_record.load(94268) == {}
    assert len(_finished()) == 1


def test_dead_pid_and_existing_worktree_is_orphaned(monkeypatch, tmp_path):
    _pids(monkeypatch, False)
    tree = tmp_path / "tree"
    tree.mkdir()
    _write(94268, worktree=str(tree))
    assert run_record.sweep_dead(set()) == [("94268", "orphaned")]
    assert run_record.load(94268)["phase"] == "orphaned"
    assert _finished() == []


def test_dead_pid_with_no_worktree_recorded_is_orphaned(monkeypatch):
    _pids(monkeypatch, False)
    _write(94268, phase="spec")
    assert run_record.sweep_dead(set()) == [("94268", "orphaned")]


def test_done_record_is_finished(monkeypatch):
    _pids(monkeypatch, False)
    _write(94268, phase="done")
    assert run_record.sweep_dead(set()) == [("94268", "finished")]


def test_stale_record_is_finished(monkeypatch, tmp_path):
    _pids(monkeypatch, False)
    old = (datetime.now() - timedelta(hours=9)).isoformat(timespec="seconds")
    tree = tmp_path / "tree"
    tree.mkdir()
    _write(94268, heartbeat=old, started=old, worktree=str(tree))
    assert run_record.sweep_dead(set()) == [("94268", "finished")]
    assert len(_finished()) == 1


def test_corrupt_record_is_reported_and_kept(monkeypatch):
    _pids(monkeypatch, False)
    run_record.RUNS_DIR.mkdir(parents=True, exist_ok=True)
    bad = run_record.RUNS_DIR / "94999.json"
    bad.write_text("{not json", encoding="utf-8")
    actions = run_record.sweep_dead(set())
    assert len(actions) == 1 and actions[0][0] == "94999"
    assert "unreadable" in actions[0][1]
    assert bad.exists()


def test_one_bad_record_does_not_stop_the_rest(monkeypatch, tmp_path):
    _pids(monkeypatch, False)
    _write(94001, item=None)
    _write(94002)
    actions = dict(run_record.sweep_dead(set()))
    assert actions["94002"] == "orphaned"
    assert any(str(v).startswith("failed") for v in actions.values())


def test_stale_record_with_a_non_integer_pid_is_finished_before_the_pid_guard(monkeypatch):
    # pid_alive would say alive for everything, so only the earlier check can finish it.
    _pids(monkeypatch, True)
    old = (datetime.now() - timedelta(hours=9)).isoformat(timespec="seconds")
    _write(94268, pid="not-a-number", heartbeat=old, started=old)
    assert run_record.sweep_dead(set()) == [("94268", "finished")]
    assert len(_finished()) == 1


def test_fresh_record_with_a_non_integer_pid_is_not_finished(monkeypatch):
    _pids(monkeypatch, False)
    _write(94268, pid=None)
    assert run_record.sweep_dead(set()) == [("94268", "orphaned")]
    assert _finished() == []


def test_orphaned_record_with_a_live_worktree_is_skipped_silently(monkeypatch, tmp_path):
    _pids(monkeypatch, False)
    tree = tmp_path / "tree"
    tree.mkdir()
    _write(94268, phase="orphaned", worktree=str(tree))
    assert run_record.sweep_dead(set()) == []
    assert run_record.load(94268)["phase"] == "orphaned"
    assert _finished() == []


def test_orphaned_record_with_a_gone_worktree_is_still_finished(monkeypatch, tmp_path):
    _pids(monkeypatch, False)
    _write(94268, phase="orphaned", worktree=str(tmp_path / "gone"))
    assert run_record.sweep_dead(set()) == [("94268", "finished")]


def test_relative_worktree_counts_as_no_usable_path_and_is_orphaned(monkeypatch):
    _pids(monkeypatch, False)
    _write(94268, worktree="no/such/relative/tree")
    assert run_record.sweep_dead(set()) == [("94268", "orphaned")]
    assert run_record.load(94268)["phase"] == "orphaned"
    assert _finished() == []
