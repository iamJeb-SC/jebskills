"""Tests for the per-run record store.

Every path is pointed at tmp_path by the autouse fixture below, so nothing here can
read or write the real store under the user profile.
"""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import run_record
import siteconfig

VERDICT ={"result": "clean", "measurements": [{"name": "n", "before": 412, "after": 0}]}


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    root = tmp_path / "state" / "work"
    monkeypatch.setattr(run_record, "RECORD_DIR", root)
    monkeypatch.setattr(run_record, "RUNS_DIR", root / "runs")
    monkeypatch.setattr(run_record, "FINISHED_DIR", root / "finished")
    monkeypatch.setattr(run_record, "MARKER_DIR", root / "markers")
    root.mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "Git" / "PowerBI"
    path.mkdir(parents=True, exist_ok=True)
    return path


def begin(item=94268, repo=None, session="session-a", project="Axis Code",
          profile="fix", **kwargs):
    return run_record.start(item, project, profile, str(repo) if repo else None,
                            session, **kwargs)


def age(item, hours):
    """Backdate a record's timestamps on disk, the way a dead session leaves them."""
    path = run_record.record_path(item)
    rec = json.loads(path.read_text(encoding="utf-8"))
    old = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")
    rec["heartbeat"] = old
    rec["started"] = old
    path.write_text(json.dumps(rec), encoding="utf-8")
    return rec


# --- Reading an empty or unreadable store. ---

def test_load_returns_empty_dict_when_absent():
    assert run_record.load(94268) == {}


def test_load_all_is_empty_when_the_store_has_never_been_written():
    assert run_record.load_all() == []
    assert run_record.corrupt_records() == []


def test_load_all_skips_an_unparseable_record_and_corrupt_records_names_it(repo):
    begin(94268, repo=repo)
    bad = run_record.RUNS_DIR / "99999.json"
    bad.write_text("{ this is not json", encoding="utf-8")
    assert [rec["item"] for rec in run_record.load_all()] == ["94268"]
    assert [path.name for path in run_record.corrupt_records()] == ["99999.json"]


def test_load_returns_empty_dict_for_an_unparseable_record():
    (run_record.RUNS_DIR).mkdir(parents=True, exist_ok=True)
    (run_record.RUNS_DIR / "94268.json").write_text("{ nope", encoding="utf-8")
    assert run_record.load(94268) == {}


def test_an_unusable_item_name_is_refused_rather_than_normalised():
    with pytest.raises(ValueError):
        run_record.load(r"..\..\markers\94268-git-write-x")


# --- start. ---

def test_start_writes_spec_phase(repo):
    rec = begin(94268, repo=repo)
    assert rec["phase"] == "spec"
    assert rec["item"] == "94268"
    assert rec["verdict"] is None
    assert rec["session"] == "session-a"
    assert rec["repo"] == str(repo)
    assert rec["pid"] == run_record.owning_pid()
    assert rec["heartbeat"] == rec["started"]
    assert "approved" not in rec


def test_start_leaves_protected_branches_unmeasured_by_default(repo):
    rec = begin(94268, repo=repo)
    assert rec["protected_branches"] is None
    assert rec["requested_classes"] is None


def test_start_records_the_branch_facts_the_caller_measured(repo):
    rec = begin(94268, repo=repo, remote="origin", default_branch="master",
                protected_branches=["master", "release"])
    assert rec["remote"] == "origin"
    assert rec["default_branch"] == "master"
    assert rec["protected_branches"] == ["master", "release"]


def test_an_empty_protected_branch_list_means_none_rather_than_unmeasured(repo):
    rec = begin(94268, repo=repo, protected_branches=[])
    assert rec["protected_branches"] == []


def test_a_bare_string_of_branches_is_refused(repo):
    with pytest.raises(ValueError):
        begin(94268, repo=repo, protected_branches="master")


def test_start_refuses_a_second_live_run_for_the_same_item(repo):
    begin(94268, repo=repo)
    run_record.add_baseline(94268, "rows", 412, "query")
    with pytest.raises(ValueError) as caught:
        begin(94268, repo=repo)
    assert "94268" in str(caught.value)
    assert run_record.load(94268)["baselines"] == [
        {"name": "rows", "value": 412, "source": "query"}]


def test_start_refuses_a_second_item_in_the_same_repo_and_names_the_run_in_the_way(repo):
    begin(94268, repo=repo)
    with pytest.raises(ValueError) as caught:
        begin(94300, repo=repo, session="session-b")
    assert "94268" in str(caught.value)
    assert run_record.load(94300) == {}


def test_the_same_repo_is_matched_after_resolving_both_paths(repo):
    begin(94268, repo=repo)
    awkward = repo.parent / "PowerBI" / "." / ".." / "PowerBI"
    with pytest.raises(ValueError):
        run_record.start(94300, "Axis Code", "fix", str(awkward), "session-b")


def test_two_live_runs_in_different_repos_coexist(tmp_path):
    first = tmp_path / "Git" / "PowerBI"
    second = tmp_path / "Git" / "Cornerstone-Platform"
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    begin(94268, repo=first, session="session-a")
    begin(94300, repo=second, session="session-b")
    assert sorted(rec["item"] for rec in run_record.live_records()) == ["94268", "94300"]


def test_a_finished_run_in_the_repo_does_not_block_the_next_one(repo):
    begin(94268, repo=repo)
    run_record.set_verdict(94268, VERDICT)
    run_record.set_phase(94268, "done")
    run_record.finish(94268)
    rec = begin(94300, repo=repo, session="session-b")
    assert rec["item"] == "94300"


def test_a_paused_run_in_the_repo_does_not_block_another_item(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "paused")
    assert begin(94300, repo=repo, session="session-b")["item"] == "94300"


def test_an_orphaned_run_in_the_repo_does_not_block_another_item(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    run_record.set_phase(94268, "orphaned")
    assert begin(94300, repo=repo, session="session-b")["item"] == "94300"


def test_a_stale_run_in_the_repo_does_not_block_another_item(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    age(94268, run_record.STALE_HOURS + 1)
    assert begin(94300, repo=repo, session="session-b")["item"] == "94300"


def test_starting_the_same_item_again_is_allowed_once_the_first_run_is_finished(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "paused")
    run_record.finish(94268)
    assert begin(94268, repo=repo)["phase"] == "spec"


# --- is_live and stale. ---

def test_a_fresh_spec_record_is_live(repo):
    assert run_record.is_live(begin(94268, repo=repo))


def test_an_empty_record_is_not_live():
    assert not run_record.is_live({})
    assert not run_record.stale({})


@pytest.mark.parametrize("phase", ["done", "paused", "orphaned"])
def test_a_closed_phase_is_not_live(repo, phase):
    begin(94268, repo=repo)
    run_record.set_verdict(94268, VERDICT)
    run_record.set_phase(94268, phase)
    assert not run_record.is_live(run_record.load(94268))


def test_a_stale_record_is_not_live(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    age(94268, run_record.STALE_HOURS + 1)
    rec = run_record.load(94268)
    assert run_record.stale(rec)
    assert not run_record.is_live(rec)


def test_a_record_with_no_readable_timestamp_counts_as_stale():
    assert run_record.stale({"item": 94268, "phase": "build"})


def test_touch_refreshes_the_heartbeat_and_brings_a_stale_record_back(repo):
    begin(94268, repo=repo)
    age(94268, run_record.STALE_HOURS + 1)
    assert run_record.stale(run_record.load(94268))
    run_record.touch(94268)
    assert not run_record.stale(run_record.load(94268))
    assert run_record.is_live(run_record.load(94268))


def test_touch_refuses_with_no_run_in_progress():
    with pytest.raises(ValueError):
        run_record.touch(94268)


# --- find_for. ---

def test_find_for_matches_by_session(repo):
    begin(94268, repo=repo, session="session-a")
    assert run_record.find_for(session="session-a")["item"] == "94268"


def test_find_for_matches_by_cwd_containment(repo, tmp_path):
    """By cwd a record answers only for what stands inside its own worktree."""
    wt = tmp_path / "Git" / ".worktrees" / "ab-94268"
    deep = wt / "PowerBI_Files" / "Data Analysis BI"
    deep.mkdir(parents=True)
    begin(94268, repo=repo, session="session-a", worktree=str(wt))
    assert run_record.find_for(session="other", cwd=str(deep))["item"] == "94268"
    assert run_record.find_for(cwd=str(wt))["item"] == "94268"
    assert run_record.find_for(cwd=str(repo)) == {}


def test_a_spec_record_with_no_worktree_matches_no_call_by_cwd(repo):
    """The 2026-10-19 deadlock: a session with no record of its own, standing in the main
    checkout, was handed another session's spec record by its cwd and set it pending."""
    begin(94268, repo=repo, session="session-a")
    assert run_record.find_for(session="session-b", cwd=str(repo)) == {}
    assert run_record.find_for(cwd=str(repo)) == {}
    assert run_record.find_for(session="session-a", cwd=str(repo))["item"] == "94268"


def blank_session(item):
    """Rewrite a record the way an older run left it, with no session."""
    rec = run_record.load(item)
    rec["session"] = None
    run_record.record_path(item).write_text(json.dumps(rec), encoding="utf-8")


def test_a_build_record_with_no_worktree_matches_only_its_own_session(repo):
    """No phase claims the main checkout by cwd. The run itself still matches by session,
    which is what lets the gate deny it for having no worktree."""
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    assert run_record.find_for(session="session-b", cwd=str(repo)) == {}
    assert run_record.find_for(cwd=str(repo)) == {}
    assert run_record.find_for(session="session-a", cwd=str(repo))["item"] == "94268"


def test_start_refuses_a_run_with_no_session(repo):
    for missing in (None, ""):
        with pytest.raises(ValueError, match="session"):
            run_record.start(94268, "Axis Code", "fix", str(repo), missing)
    assert not run_record.record_path(94268).exists()


def test_find_for_returns_nothing_for_an_unrelated_session_and_cwd(repo, tmp_path):
    begin(94268, repo=repo, session="session-a")
    elsewhere = tmp_path / "Git" / "Something-Else"
    elsewhere.mkdir(parents=True)
    assert run_record.find_for(session="session-z", cwd=str(elsewhere)) == {}


def test_find_for_returns_nothing_when_asked_about_nothing(repo):
    begin(94268, repo=repo)
    assert run_record.find_for() == {}


def test_a_session_match_outside_its_own_tree_answers_nothing(tmp_path):
    r"""This asserted the opposite until 2026-09-02, and the opposite is the outage.

    The session match used to win outright, so a call standing in one repository was
    answered by that session's record for another. Measured end to end: one session
    owning a live Power BI run with an empty protected list, a call with a cwd of
    C:\Git\Cornerstone-Platform and the command git push origin master, resolved to
    the Power BI record and the gate allowed the push.
    """
    first = tmp_path / "Git" / "PowerBI"
    second = tmp_path / "Git" / "Cornerstone-Platform"
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    begin(94268, repo=first, session="session-a")
    begin(94300, repo=second, session="session-b")
    assert run_record.find_for(session="session-b", cwd=str(first))["item"] == "94300"
    assert run_record.find_for(session="session-b", cwd=str(second))["item"] == "94300"


def test_two_records_for_one_session_are_told_apart_by_where_the_call_stands(tmp_path):
    first = tmp_path / "Git" / "PowerBI"
    second = tmp_path / "Git" / "Cornerstone-Platform"
    elsewhere = tmp_path / "Git" / "Other"
    for folder in (first, second, elsewhere):
        folder.mkdir(parents=True)
    begin(94268, repo=first, session="session-a")
    begin(94300, repo=second, session="session-a")
    assert run_record.find_for(session="session-a", cwd=str(first))["item"] == "94268"
    assert run_record.find_for(session="session-a", cwd=str(second))["item"] == "94300"
    assert run_record.find_for(session="session-a", cwd=str(elsewhere)) == {}


def test_find_for_ignores_a_closed_record(repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_verdict(94268, VERDICT)
    run_record.set_phase(94268, "done")
    assert run_record.find_for(session="session-a") == {}
    assert run_record.find_for(cwd=str(repo)) == {}


def test_find_for_matches_a_stale_record_by_its_own_session(repo):
    """A resumed session is the run's own, so a stale heartbeat no longer hides the
    record from it; liveness decides what the sweep does, not who owns a call."""
    begin(94268, repo=repo, session="session-a")
    age(94268, run_record.STALE_HOURS + 1)
    assert run_record.find_for(session="session-a")["item"] == "94268"
    assert run_record.find_for(session="session-b") == {}


def test_find_for_by_cwd_alone_ignores_a_stale_record(tmp_path, repo):
    wt = worktree_for(tmp_path, 94268)
    begin(94268, repo=repo, session="session-a", worktree=str(wt))
    assert run_record.find_for(cwd=str(wt))["item"] == "94268"
    age(94268, run_record.STALE_HOURS + 1)
    assert run_record.find_for(cwd=str(wt)) == {}
    assert run_record.find_for(session="session-b", cwd=str(wt)) == {}


def test_open_records_hold_every_record_short_of_a_closed_phase(repo):
    begin(94268, repo=repo)
    age(94268, run_record.STALE_HOURS + 1)
    begin(94270, repo=None, session="session-b")
    run_record.set_verdict(94270, VERDICT)
    run_record.set_phase(94270, "done")
    assert [rec["item"] for rec in run_record.open_records()] == ["94268"]


def test_a_record_with_no_session_is_still_found_by_cwd_containment(repo, tmp_path):
    wt = tmp_path / "Git" / ".worktrees" / "ab-94268"
    run_record.start(94268, "Axis Code", "fix", str(repo), "session-x", worktree=str(wt))
    blank_session(94268)
    deep = wt / "PowerBI_Files"
    deep.mkdir(parents=True)
    assert run_record.find_for(cwd=str(deep))["item"] == "94268"
    assert run_record.find_for(session="session-a", cwd=str(deep))["item"] == "94268"


def test_a_record_with_no_session_is_not_matched_by_an_arbitrary_session(repo, tmp_path):
    run_record.start(94268, "Axis Code", "fix", str(repo), "session-x")
    blank_session(94268)
    elsewhere = tmp_path / "Git" / "Unrelated"
    elsewhere.mkdir(parents=True)
    assert run_record.find_for(session="session-a", cwd=str(elsewhere)) == {}
    assert run_record.find_for(session="session-a") == {}
    assert run_record.find_for(session=None) == {}


def test_find_for_prefers_the_nested_checkout_over_the_one_above_it(tmp_path):
    """The records are written directly rather than through start, because start now
    refuses a nested path as the same working tree. The preference still has to be
    right for the case where two such records exist anyway, such as one written by an
    older version or by hand."""
    outer = tmp_path / "Git"
    inner = outer / "PowerBI"
    inner.mkdir(parents=True)
    outer_wt = tmp_path / "wt"
    inner_wt = outer_wt / "inner"
    inner_wt.mkdir(parents=True)
    begin(94268, repo=outer, session="session-a", worktree=str(outer_wt))
    nested = dict(run_record.load(94268), item="94300", repo=str(inner),
                  session="session-b", worktree=str(inner_wt))
    run_record.record_path(94300).write_text(json.dumps(nested), encoding="utf-8")
    assert run_record.find_for(cwd=str(inner_wt / "sub"))["item"] == "94300"


# --- Phases. ---

def test_set_phase_rejects_an_unknown_phase(repo):
    begin(94268, repo=repo)
    with pytest.raises(ValueError):
        run_record.set_phase(94268, "finished")


def test_set_phase_refuses_with_no_run_in_progress():
    with pytest.raises(ValueError):
        run_record.set_phase(94268, "build")


def test_cannot_leave_build_for_done_without_a_verdict(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    with pytest.raises(ValueError):
        run_record.set_phase(94268, "done")


def test_cannot_leave_build_for_report_without_a_verdict(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    with pytest.raises(ValueError):
        run_record.set_phase(94268, "report")


def test_can_always_leave_build_for_paused(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    run_record.set_phase(94268, "paused")
    assert run_record.load(94268)["phase"] == "paused"


def test_report_and_done_open_up_once_a_verdict_is_recorded(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    run_record.set_verdict(94268, VERDICT)
    run_record.set_phase(94268, "report")
    run_record.set_phase(94268, "done")
    assert run_record.load(94268)["phase"] == "done"


def test_build_phase_requests_keep_awake(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    assert run_record.load(94268)["keep_awake"] is True
    run_record.set_phase(94268, "paused")
    assert run_record.load(94268)["keep_awake"] is False


def test_set_phase_touches_the_heartbeat(repo):
    begin(94268, repo=repo)
    age(94268, run_record.STALE_HOURS + 1)
    run_record.set_phase(94268, "build")
    assert not run_record.stale(run_record.load(94268))


def test_set_phase_only_moves_the_item_it_was_given(tmp_path):
    first = tmp_path / "a"
    second = tmp_path / "b"
    first.mkdir()
    second.mkdir()
    begin(94268, repo=first, session="session-a")
    begin(94300, repo=second, session="session-b")
    run_record.set_phase(94300, "build")
    assert run_record.load(94268)["phase"] == "spec"
    assert run_record.load(94300)["phase"] == "build"


# --- Baselines, requested classes, pending, verdict. ---

def test_add_baseline_appends_in_order(repo):
    begin(94268, repo=repo)
    run_record.add_baseline(94268, "rows", 412, "usp_X")
    run_record.add_baseline(94268, "duration", "3s", "query log")
    assert [b["name"] for b in run_record.load(94268)["baselines"]] == ["rows",
                                                                       "duration"]


def test_add_baseline_refuses_with_no_run_in_progress():
    with pytest.raises(ValueError):
        run_record.add_baseline(94268, "n", 1, "source")


def test_request_classes_records_the_enumerated_list(repo):
    begin(94268, repo=repo)
    rec = run_record.request_classes(94268, ["prod-write", "azure-mutate", "prod-write"])
    assert rec["requested_classes"] == ["prod-write", "azure-mutate"]


def test_request_classes_refuses_a_bare_string(repo):
    begin(94268, repo=repo)
    with pytest.raises(ValueError):
        run_record.request_classes(94268, "git-write")


def test_request_classes_refuses_with_no_run_in_progress():
    with pytest.raises(ValueError):
        run_record.request_classes(94268, ["git-write"])


def test_set_and_clear_pending_round_trip(repo):
    begin(94268, repo=repo)
    rec = run_record.set_pending(94268, "azure-mutate", "git push")
    assert rec["pending"] == {"item": "94268", "class": "azure-mutate",
                              "command": "git push"}
    assert run_record.clear_pending(94268)["pending"] is None


def test_set_pending_refuses_with_no_run_in_progress():
    with pytest.raises(ValueError):
        run_record.set_pending(94268, "azure-mutate", "git push")


def test_clear_pending_refuses_with_no_run_in_progress():
    with pytest.raises(ValueError):
        run_record.clear_pending(94268)


def test_verdict_without_measurement_is_rejected(repo):
    begin(94268, repo=repo)
    with pytest.raises(ValueError):
        run_record.set_verdict(94268, {"result": "clean", "measurements": []})
    assert run_record.load(94268)["verdict"] is None


def test_set_verdict_refuses_with_no_run_in_progress():
    with pytest.raises(ValueError):
        run_record.set_verdict(94268, VERDICT)


# --- needs_stop_block. ---

def test_needs_stop_block_returns_the_record_in_build_without_a_verdict(repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    assert run_record.needs_stop_block(session="session-a")["item"] == "94268"
    assert run_record.needs_stop_block(cwd=str(repo)) is None


def test_needs_stop_block_is_none_once_a_verdict_is_set(repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    run_record.set_verdict(94268, VERDICT)
    assert run_record.needs_stop_block(session="session-a") is None


def test_needs_stop_block_is_none_when_paused(repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    run_record.set_phase(94268, "paused")
    assert run_record.needs_stop_block(session="session-a") is None


def test_needs_stop_block_is_none_in_the_spec_phase(repo):
    begin(94268, repo=repo, session="session-a")
    assert run_record.needs_stop_block(session="session-a") is None


def test_needs_stop_block_is_none_for_another_session_in_another_tree(repo, tmp_path):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    elsewhere = tmp_path / "unrelated"
    elsewhere.mkdir()
    assert run_record.needs_stop_block(session="session-z",
                                       cwd=str(elsewhere)) is None


# --- finish. ---

def test_finish_at_done_moves_the_record_into_the_finished_directory(repo):
    begin(94268, repo=repo)
    run_record.set_verdict(94268, VERDICT)
    run_record.set_phase(94268, "done")
    finished_path = run_record.finish(94268)
    assert not run_record.record_path(94268).exists()
    assert finished_path.exists()
    assert finished_path.parent == run_record.FINISHED_DIR
    assert "94268" in finished_path.name
    rec = json.loads(finished_path.read_text(encoding="utf-8"))
    assert rec["item"] == "94268"
    assert rec["phase"] == "done"


def test_finish_at_paused_moves_the_record_aside(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    run_record.set_phase(94268, "paused")
    assert run_record.finish(94268).exists()
    assert run_record.load(94268) == {}


def test_finish_refuses_at_build_and_leaves_the_record_alone(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    with pytest.raises(ValueError) as caught:
        run_record.finish(94268)
    assert "build" in str(caught.value)
    assert run_record.load(94268)["phase"] == "build"


def test_finish_refuses_with_no_run_in_progress():
    with pytest.raises(ValueError):
        run_record.finish(94268)


def test_a_stale_build_record_can_be_finished(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    age(94268, run_record.STALE_HOURS + 1)
    finished_path = run_record.finish(94268)
    assert finished_path.exists()
    assert json.loads(finished_path.read_text(encoding="utf-8"))["phase"] == "build"


def test_finish_leaves_another_live_run_untouched(tmp_path):
    first = tmp_path / "a"
    second = tmp_path / "b"
    first.mkdir()
    second.mkdir()
    begin(94268, repo=first, session="session-a")
    begin(94300, repo=second, session="session-b")
    run_record.set_verdict(94268, VERDICT)
    run_record.set_phase(94268, "done")
    run_record.finish(94268)
    assert run_record.load(94300)["phase"] == "spec"


def test_finish_clears_that_items_markers_and_nag_sentinels_only(repo):
    run_record.MARKER_DIR.mkdir(parents=True, exist_ok=True)
    mine = run_record.MARKER_DIR / "94268-git-write-session-a.json"
    mine_too = run_record.MARKER_DIR / "94268-azure-mutate-session-a.json"
    someone_else = run_record.MARKER_DIR / "94300-git-write-session-b.json"
    for path in (mine, mine_too, someone_else):
        path.write_text("{}", encoding="utf-8")
    my_nag = run_record.RECORD_DIR / ".stop-nagged-94268-session-a"
    other_nag = run_record.RECORD_DIR / ".stop-nagged-94300-session-b"
    for path in (my_nag, other_nag):
        path.write_text("", encoding="utf-8")

    begin(94268, repo=repo)
    run_record.set_verdict(94268, VERDICT)
    run_record.set_phase(94268, "done")
    run_record.finish(94268)

    assert not mine.exists()
    assert not mine_too.exists()
    assert not my_nag.exists()
    assert someone_else.exists()
    assert other_nag.exists()


# --- sweep. ---

def test_sweep_orphans_a_build_run_rather_than_finishing_it(repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    run_record.add_baseline(94268, "rows", 412, "usp_X")
    assert run_record.sweep("session-a") == [("94268", "orphaned")]
    rec = run_record.load(94268)
    assert rec["phase"] == "orphaned"
    assert rec["baselines"] == [{"name": "rows", "value": 412, "source": "usp_X"}]
    assert not run_record.is_live(rec)
    assert list(run_record.FINISHED_DIR.glob("*.json")) == []


def test_sweep_finishes_a_done_run(repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_verdict(94268, VERDICT)
    run_record.set_phase(94268, "done")
    assert run_record.sweep("session-a") == [("94268", "finished")]
    assert run_record.load(94268) == {}
    assert len(list(run_record.FINISHED_DIR.glob("finished-94268-*.json"))) == 1


def test_sweep_finishes_a_stale_build_run(repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    age(94268, run_record.STALE_HOURS + 1)
    assert run_record.sweep("session-a") == [("94268", "finished")]
    assert run_record.load(94268) == {}


def test_sweep_leaves_another_sessions_run_alone(tmp_path):
    first = tmp_path / "a"
    second = tmp_path / "b"
    first.mkdir()
    second.mkdir()
    begin(94268, repo=first, session="session-a")
    begin(94300, repo=second, session="session-b")
    run_record.set_phase(94300, "build")
    assert run_record.sweep("session-a") == [("94268", "orphaned")]
    assert run_record.load(94300)["phase"] == "build"
    assert run_record.is_live(run_record.load(94300))


def test_sweep_reports_every_record_the_session_owned(tmp_path):
    first = tmp_path / "a"
    second = tmp_path / "b"
    first.mkdir()
    second.mkdir()
    begin(94268, repo=first, session="session-a")
    begin(94300, repo=second, session="session-a")
    run_record.set_phase(94268, "build")
    run_record.set_phase(94300, "paused")
    assert sorted(run_record.sweep("session-a")) == [("94268", "orphaned"),
                                                     ("94300", "finished")]


def test_sweep_returns_nothing_for_a_session_with_no_records():
    assert run_record.sweep("session-z") == []


def test_sweep_with_no_session_id_sweeps_nothing(repo):
    run_record.start(94268, "Axis Code", "fix", str(repo), "session-x")
    blank_session(94268)
    run_record.set_phase(94268, "build")
    assert run_record.sweep(None) == []
    assert run_record.load(94268)["phase"] == "build"


def test_an_orphaned_record_is_owned_only_by_its_session_and_stays_readable(repo):
    """Changed on 2026-10-22: the session that left it still owns it, since a resumed
    session carries the same id; nothing else matches it."""
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    run_record.sweep("session-a")
    assert run_record.find_for(session="session-a", cwd=str(repo))["item"] == "94268"
    assert run_record.find_for(session="session-b", cwd=str(repo)) == {}
    assert run_record.needs_stop_block(session="session-a") is None
    assert run_record.load(94268)["phase"] == "orphaned"


# The four defects an adversarial pass found on 2026-09-02, each pinned here so the
# fix cannot quietly come undone.


def test_a_timezone_aware_heartbeat_does_not_crash_staleness(repo):
    begin(94268, repo=repo)
    rec = run_record.load(94268)
    rec["heartbeat"] = "2026-09-02T14:31:38+05:00"
    run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
    # The call must answer rather than raise; whether it answers stale depends on the
    # offset, and either answer is safe.
    assert run_record.stale(run_record.load(94268)) in (True, False)


def test_one_unreadable_record_cannot_hide_the_others(repo, tmp_path):
    other = tmp_path / "Git" / "Cornerstone-Platform"
    other.mkdir(parents=True, exist_ok=True)
    wt = tmp_path / "Git" / ".worktrees" / "ab-94268"
    wt.mkdir(parents=True)
    begin(94268, repo=repo, session="session-a", worktree=str(wt))
    begin(94270, repo=other, session="session-b")
    poisoned = run_record.load(94270)
    poisoned["heartbeat"] = "2026-09-02T14:31:38+05:00"
    run_record.record_path(94270).write_text(json.dumps(poisoned), encoding="utf-8")

    assert run_record.find_for(cwd=str(wt)).get("item") == "94268"
    assert run_record.needs_stop_block(session="session-a") is None
    assert [r["item"] for r in run_record.live_records() if r["item"] == "94268"]


def test_a_future_heartbeat_reads_as_stale(repo):
    begin(94268, repo=repo)
    rec = run_record.load(94268)
    rec["heartbeat"] = (datetime.now() + timedelta(hours=1000)).isoformat(
        timespec="seconds")
    run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
    assert run_record.stale(run_record.load(94268)) is True
    assert run_record.is_live(run_record.load(94268)) is False


def test_a_nested_checkout_is_the_same_working_tree(repo):
    begin(94268, repo=repo, session="session-a")
    nested = repo / "_Tooling" / "work"
    nested.mkdir(parents=True, exist_ok=True)
    with pytest.raises(ValueError) as caught:
        begin(94270, repo=nested, session="session-b")
    assert "94268" in str(caught.value)


def test_a_parent_of_a_running_checkout_is_also_refused(repo):
    nested = repo / "_Tooling"
    nested.mkdir(parents=True, exist_ok=True)
    begin(94268, repo=nested, session="session-a")
    with pytest.raises(ValueError):
        begin(94270, repo=repo, session="session-b")


def test_measurements_must_be_a_list_not_merely_truthy(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    for bad in ("a non-empty string", 7, {"name": "n"}, [], None):
        with pytest.raises(ValueError):
            run_record.set_verdict(94268, {"measurements": bad})
    assert run_record.load(94268)["verdict"] is None
    with pytest.raises(ValueError):
        run_record.set_phase(94268, "done")


# Two more from the adversarial pass on the gates.


def test_two_runs_one_session_resolve_by_where_the_call_stands(tmp_path):
    """Freshness must not outrank location.

    Measured: one session owning a Cornerstone-Platform run with master protected and
    a fresher Power BI run with nothing protected resolved a push made in
    Cornerstone-Platform to the Power BI record, and the gate allowed a push to a
    branch carrying four blocking policies.
    """
    platform = tmp_path / "Git" / "Cornerstone-Platform"
    powerbi = tmp_path / "Git" / "PowerBI"
    platform.mkdir(parents=True)
    powerbi.mkdir(parents=True)
    begin(9105, repo=platform, session="sess-1", protected_branches=["master"])
    begin(9106, repo=powerbi, session="sess-1", protected_branches=[])
    stale_side = run_record.load(9105)
    stale_side["heartbeat"] = (datetime.now() - timedelta(hours=1)).isoformat(
        timespec="seconds")
    run_record.record_path(9105).write_text(json.dumps(stale_side), encoding="utf-8")

    assert run_record.find_for(session="sess-1", cwd=str(platform))["item"] == "9105"
    assert run_record.find_for(session="sess-1", cwd=str(powerbi))["item"] == "9106"
    # With nowhere named and two runs to choose from, there is no right answer, and
    # the freshness guess is the defect above. Nothing is the safe answer: a call the
    # gate cannot place is Jon at the keyboard.
    assert run_record.find_for(session="sess-1") == {}


def test_request_classes_refuses_a_name_the_classifier_never_produces(repo):
    begin(94268, repo=repo)
    for bad in (["../../../escaped"], ["prod-write", r"..\escaped"], [""],
                ["azure-mutate/../x"], ["not-a-class"]):
        with pytest.raises(ValueError):
            run_record.request_classes(94268, bad)
    assert run_record.load(94268)["requested_classes"] is None
    run_record.request_classes(94268, ["prod-write", "workspace-publish"])
    assert run_record.load(94268)["requested_classes"] == ["prod-write",
                                                           "workspace-publish"]


# Worktrees: two runs in one repository, each in its own tree. Serialising per
# repository was the wrong call, because nearly all of the work happens in one
# repository, so it serialised nearly everything.


def worktree_for(tmp_path, item):
    path = tmp_path / ".worktrees" / ("PowerBI-ab-%s" % item)
    path.mkdir(parents=True, exist_ok=True)
    return path


def test_two_runs_in_one_repo_coexist_when_each_has_its_own_worktree(tmp_path, repo):
    begin(94268, repo=repo, session="session-a",
          worktree=str(worktree_for(tmp_path, 94268)))
    begin(94300, repo=repo, session="session-b",
          worktree=str(worktree_for(tmp_path, 94300)))
    assert sorted(rec["item"] for rec in run_record.live_records()) == ["94268", "94300"]


def test_two_runs_in_one_repo_still_refuse_when_neither_has_a_worktree(repo):
    begin(94268, repo=repo, session="session-a")
    with pytest.raises(ValueError) as caught:
        begin(94300, repo=repo, session="session-b")
    assert "94268" in str(caught.value)


def test_a_second_run_is_refused_when_its_worktree_sits_inside_another_runs_tree(
        tmp_path, repo):
    outer = worktree_for(tmp_path, 94268)
    begin(94268, repo=repo, session="session-a", worktree=str(outer))
    with pytest.raises(ValueError):
        begin(94300, repo=repo, session="session-b",
              worktree=str(outer / "PowerBI_Files"))


def test_a_call_in_the_worktree_finds_the_run(tmp_path, repo):
    work = worktree_for(tmp_path, 94268)
    begin(94268, repo=repo, session="session-x", worktree=str(work))
    blank_session(94268)
    found = run_record.find_for(cwd=str(work / "PowerBI_Files" / "Reporting"))
    assert found["item"] == "94268"


def test_a_call_in_the_main_checkout_belongs_to_nobody_once_a_worktree_is_in_use(
        tmp_path, repo):
    """The main checkout is Jon's while runs work in their own trees, and two runs
    both claiming every call made there is how one run answered for another."""
    begin(94268, repo=repo, session="session-a",
          worktree=str(worktree_for(tmp_path, 94268)))
    begin(94300, repo=repo, session="session-b",
          worktree=str(worktree_for(tmp_path, 94300)))
    assert run_record.find_for(cwd=str(repo)) == {}
    assert run_record.needs_stop_block(cwd=str(repo)) is None


def test_the_tree_helper_falls_back_to_the_repo_for_an_in_place_run(repo):
    rec = begin(94268, repo=repo)
    assert run_record.tree(rec) == str(repo)


# Recording the worktree after start, because the worktree does not exist yet when the
# record is opened. A record left at null while the run works in a worktree is the
# defect: tree() falls back to the repository, which is the main checkout, so a call
# Jon makes there matches the run and inherits its approvals and its denials.


def test_the_worktree_is_recorded_on_a_run_that_started_without_one(tmp_path, repo):
    begin(94268, repo=repo, session="session-x")
    work = worktree_for(tmp_path, 94268)
    run_record.set_worktree(94268, str(work))
    assert run_record.load(94268)["worktree"] == str(work)
    assert run_record.tree(run_record.load(94268)) == str(work)
    assert run_record.find_for(cwd=str(work / "PowerBI_Files"))["item"] == "94268"


def test_the_main_checkout_stops_matching_once_the_worktree_is_recorded(tmp_path, repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_worktree(94268, str(worktree_for(tmp_path, 94268)))
    assert run_record.find_for(cwd=str(repo)) == {}


def test_a_relative_worktree_is_refused(repo):
    begin(94268, repo=repo)
    with pytest.raises(ValueError):
        run_record.set_worktree(94268, r"..\.worktrees\PowerBI-ab-94268")
    assert run_record.load(94268)["worktree"] is None


def test_a_worktree_another_live_run_already_holds_is_refused(tmp_path, repo):
    shared = worktree_for(tmp_path, 94268)
    begin(94268, repo=repo, session="session-a", worktree=str(shared))
    elsewhere = tmp_path / "Git" / "Cornerstone-Platform"
    elsewhere.mkdir(parents=True, exist_ok=True)
    begin(94300, repo=elsewhere, session="session-b")
    with pytest.raises(ValueError) as caught:
        run_record.set_worktree(94300, str(shared))
    assert "94268" in str(caught.value)
    assert run_record.load(94300)["worktree"] is None


def test_recording_the_same_worktree_twice_is_not_a_move(tmp_path, repo):
    work = worktree_for(tmp_path, 94268)
    begin(94268, repo=repo, worktree=str(work))
    run_record.set_worktree(94268, str(work))
    assert run_record.load(94268)["worktree"] == str(work)


def test_moving_a_run_to_a_different_worktree_is_refused(tmp_path, repo):
    first = worktree_for(tmp_path, 94268)
    begin(94268, repo=repo, worktree=str(first))
    with pytest.raises(ValueError):
        run_record.set_worktree(94268, str(worktree_for(tmp_path, 94300)))
    assert run_record.load(94268)["worktree"] == str(first)


def unc_form(path):
    r"""The \?\UNC\localhost\c$ spelling of a local drive path, which names one tree."""
    text = str(path)
    return r"\\?\UNC\localhost\%s$%s" % (text[0].lower(), text[2:])


def test_the_repository_itself_is_not_a_worktree(repo):
    """The gate's denial tells the run to record a worktree, and the run has the
    repository path on its own record. Accepting it would satisfy the check with the
    exact value the check exists to stop, and every guard would report clean."""
    begin(94268, repo=repo)
    with pytest.raises(ValueError):
        run_record.set_worktree(94268, str(repo))
    with pytest.raises(ValueError):
        run_record.set_worktree(94268, str(repo.parent))
    assert run_record.load(94268)["worktree"] is None


def test_the_long_unc_spelling_is_still_another_runs_tree(tmp_path, repo):
    work = worktree_for(tmp_path, 94268)
    begin(94268, repo=repo, session="session-a", worktree=str(work))
    elsewhere = tmp_path / "Git" / "Cornerstone-Platform"
    elsewhere.mkdir(parents=True, exist_ok=True)
    begin(94300, repo=elsewhere, session="session-b")
    with pytest.raises(ValueError) as caught:
        run_record.set_worktree(94300, unc_form(work))
    assert "94268" in str(caught.value)
    assert run_record.load(94300)["worktree"] is None


def test_the_long_unc_spelling_of_its_own_tree_is_not_a_move(tmp_path, repo):
    work = worktree_for(tmp_path, 94268)
    begin(94268, repo=repo, worktree=str(work))
    run_record.set_worktree(94268, unc_form(work))
    assert run_record.load(94268)["worktree"] == str(work)


def test_the_recorded_spelling_survives_being_recorded_again(tmp_path, repo):
    work = worktree_for(tmp_path, 94268)
    begin(94268, repo=repo, worktree=str(work))
    run_record.set_worktree(94268, str(work).lower().replace("\\", "/"))
    assert run_record.load(94268)["worktree"] == str(work)


def test_a_worktree_that_is_not_a_usable_path_counts_as_none(repo):
    """Junk in the field is worse than an empty one: tree() hands it back, within()
    cannot resolve it, and the record then matches no call at all, including its own."""
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    rec = run_record.load(94268)
    rec["worktree"] = 123
    run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
    assert run_record.needs_a_worktree(run_record.load(94268)) is True


def test_needs_a_worktree_answers_for_a_record_that_is_not_a_dict():
    assert run_record.needs_a_worktree(["94268"]) is False


def test_the_repository_is_refused_as_a_worktree_at_start_too(tmp_path, repo):
    """set_worktree learned this and start did not, which left the original defect
    open through the other door: a record opened with worktree equal to repo reads as
    clean everywhere and still owns the main checkout."""
    with pytest.raises(ValueError):
        begin(94268, repo=repo, worktree=str(repo))
    with pytest.raises(ValueError):
        begin(94268, repo=repo, worktree=str(repo.parent))
    assert run_record.load(94268) == {}


def test_a_subdirectory_of_the_repository_is_not_a_worktree(repo):
    """Containment has to be refused both ways. A tree inside the checkout is not a
    git worktree at all, so the run would branch and commit in Jon's own index, and
    every call he makes under that subtree spends the run's approvals."""
    begin(94268, repo=repo)
    with pytest.raises(ValueError):
        run_record.set_worktree(94268, str(repo / "_Tooling"))
    assert run_record.load(94268)["worktree"] is None


def test_a_record_holding_a_pending_request_needs_its_worktree(repo):
    """The word can be typed against a pending class the run never named, and the
    record then holds a marker while requested_classes is still null."""
    begin(94268, repo=repo)
    run_record.set_pending(94268, "prod-write", "sqlcmd -S prddb09 -Q \"DELETE\"")
    assert run_record.needs_a_worktree(run_record.load(94268)) is True


def test_a_record_holding_an_approval_marker_needs_its_worktree(repo):
    """Clearing the class list does not clear the markers, so what the record can
    spend is the question, not what it last asked for."""
    begin(94268, repo=repo)
    run_record.request_classes(94268, ["prod-write"])
    run_record.MARKER_DIR.mkdir(parents=True, exist_ok=True)
    (run_record.MARKER_DIR / "94268-prod-write-session-a.json").write_text(
        json.dumps({"item": "94268", "class": "prod-write", "session": "session-a"}),
        encoding="utf-8")
    run_record.request_classes(94268, [])
    assert run_record.needs_a_worktree(run_record.load(94268)) is True


def test_a_phase_that_is_not_a_known_phase_needs_a_worktree(repo):
    """A truncated or hand-edited record reads as safe if an unrecognised phase is
    treated as not-build, and it is exactly the record this check exists for."""
    begin(94268, repo=repo)
    for phase in (["build"], None, 3, " BUILD "):
        rec = run_record.load(94268)
        rec["phase"] = phase
        run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
        assert run_record.needs_a_worktree(run_record.load(94268)) is True, phase


def test_unpausing_a_run_whose_tree_was_taken_is_refused(tmp_path, repo):
    """Pausing hides a record from live_records, so the tree looks free. Moving the
    record back to an open phase has to ask again."""
    work = worktree_for(tmp_path, 94268)
    begin(94268, repo=repo, session="session-a", worktree=str(work))
    run_record.set_phase(94268, "paused")
    elsewhere = tmp_path / "Git" / "Cornerstone-Platform"
    elsewhere.mkdir(parents=True, exist_ok=True)
    begin(94300, repo=elsewhere, session="session-b", worktree=str(work))
    with pytest.raises(ValueError) as caught:
        run_record.set_phase(94268, "build")
    assert "94300" in str(caught.value)


def test_the_live_store_is_fenced_however_its_path_is_spelled():
    r"""The fence resolved with Path.resolve and the admin share resolved to
    C:\localhost\c$\..., which is not under the default root, so a fixture that
    named the store that way wrote it with the fence reporting nothing to stop."""
    text = str(run_record.DEFAULT_ROOT)
    admin_share = r"\\localhost\%s$%s" % (text[0].lower(), text[2:])
    with pytest.raises(RuntimeError):
        run_record._refuse_real_store(admin_share)


def test_a_recorded_worktree_that_is_really_the_repository_counts_as_none(repo):
    """The two writers refuse this on the way in, and that is not enough. A record
    already on disk carrying the repository as its worktree, or one whose recorded
    path became the repository afterwards through a junction, is never asked again, so
    the question has to be settled where the gate asks it."""
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    for claimed in (str(repo), str(repo.parent), str(repo / "_Tooling")):
        rec = run_record.load(94268)
        rec["worktree"] = claimed
        run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
        assert run_record.needs_a_worktree(run_record.load(94268)) is True, claimed


def test_a_worktree_needs_a_repository_to_be_measured_against(tmp_path, repo):
    """With no repository recorded there is nothing to compare a worktree to, so the
    main checkout can be claimed as one and every guard reports clean."""
    work = worktree_for(tmp_path, 94268)
    with pytest.raises(ValueError):
        begin(94268, repo=None, worktree=str(work))
    begin(94268, repo=None)
    with pytest.raises(ValueError):
        run_record.set_worktree(94268, str(work))


def test_reviving_a_stale_run_whose_tree_was_taken_is_refused(tmp_path, repo):
    """A stale record is invisible to live_records, so its tree reads as free. The
    heartbeat is what brings it back, and nothing asked whether the tree was still
    its own."""
    work = worktree_for(tmp_path, 94268)
    begin(94268, repo=repo, session="session-a", worktree=str(work))
    age(94268, run_record.STALE_HOURS + 1)
    elsewhere = tmp_path / "Git" / "Cornerstone-Platform"
    elsewhere.mkdir(parents=True, exist_ok=True)
    begin(94300, repo=elsewhere, session="session-b", worktree=str(work))
    with pytest.raises(ValueError) as caught:
        run_record.touch(94268)
    assert "94300" in str(caught.value)


def test_an_approval_answers_only_for_the_item_that_holds_it(repo):
    """The marker filename is item, class and session joined by dashes, and a glob on
    the item crosses the boundary whenever one key is a prefix of another. Slug keys
    are real here: work-paste and work-paste-fire are both in the store."""
    run_record.MARKER_DIR.mkdir(parents=True, exist_ok=True)
    (run_record.MARKER_DIR / "work-paste-fire-prod-write-session-a.json").write_text(
        json.dumps({"item": "work-paste-fire", "class": "prod-write",
                    "session": "session-a"}), encoding="utf-8")
    assert run_record.holds_an_approval("work-paste-fire") is True
    assert run_record.holds_an_approval("work-paste") is False


def test_finishing_a_run_leaves_another_runs_approval_alone(repo):
    begin("work-paste", repo=repo)
    run_record.MARKER_DIR.mkdir(parents=True, exist_ok=True)
    theirs = run_record.MARKER_DIR / "work-paste-fire-prod-write-session-b.json"
    theirs.write_text(json.dumps({"item": "work-paste-fire", "class": "prod-write",
                                  "session": "session-b"}), encoding="utf-8")
    run_record.set_phase("work-paste", "paused")
    run_record.finish("work-paste")
    assert theirs.exists()


def test_a_worktree_that_cannot_be_resolved_falls_back_to_the_repository(repo):
    """Junk in the field used to be handed straight back by tree(), so within() could
    not resolve it, find_for matched nothing, and the gate read that as no run at all
    and allowed an unapproved production write. Answering with the repository puts the
    record back in front of every check that was written for it."""
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    for junk in (123, "PowerBI", ["x"]):
        rec = run_record.load(94268)
        rec["worktree"] = junk
        run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
        loaded = run_record.load(94268)
        assert run_record.tree(loaded) == str(repo), junk
        assert run_record.find_for(session="session-a", cwd=str(repo))["item"] == "94268", junk


def test_a_repository_that_cannot_be_read_is_not_clearance(repo):
    """Every comparison in _is_the_repository goes through the same resolution, so an
    unreadable repository made all three answer no, and no was read as not the main
    checkout. Cannot tell is not the same as no."""
    assert run_record.needs_a_worktree({"item": "94268", "phase": "build",
                                        "repo": "PowerBI",
                                        "worktree": str(repo)}) is True
    begin(94268, repo=None)
    rec = run_record.load(94268)
    rec["repo"] = "PowerBI"
    run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
    with pytest.raises(ValueError):
        run_record.set_worktree(94268, str(repo))


def test_a_heartbeat_on_a_closed_record_is_never_refused(tmp_path, repo):
    """A closed record is not live, so reviving its heartbeat cannot put two runs in
    one index, and refusing it stops a record being tidied up."""
    work = worktree_for(tmp_path, 94268)
    begin(94268, repo=repo, session="session-a", worktree=str(work))
    run_record.set_phase(94268, "paused")
    age(94268, run_record.STALE_HOURS + 1)
    elsewhere = tmp_path / "Git" / "Cornerstone-Platform"
    elsewhere.mkdir(parents=True, exist_ok=True)
    begin(94300, repo=elsewhere, session="session-b", worktree=str(work))
    run_record.touch(94268)
    assert run_record.load(94268)["phase"] == "paused"


def test_finishing_a_run_leaves_another_runs_stop_sentinel_alone(repo):
    """The same prefix crossing the marker clearing had. A spurious re-block rather
    than a bypass, but it is the other run's file."""
    begin("work-paste", repo=repo)
    run_record.RECORD_DIR.mkdir(parents=True, exist_ok=True)
    theirs = run_record.RECORD_DIR / ".stop-nagged-work-paste-fire-session-b"
    theirs.write_text(json.dumps({"item": "work-paste-fire",
                                  "session": "session-b"}), encoding="utf-8")
    run_record.set_phase("work-paste", "paused")
    run_record.finish("work-paste")
    assert theirs.exists()


def test_a_finished_run_does_not_record_a_worktree(tmp_path, repo):
    """Paused, done and orphaned are the phases that gate nothing. Writing to one
    bumps its heartbeat, and a record that is over has nothing to own."""
    begin(94268, repo=repo)
    run_record.set_phase(94268, "paused")
    with pytest.raises(ValueError):
        run_record.set_worktree(94268, str(worktree_for(tmp_path, 94268)))
    assert run_record.load(94268)["worktree"] is None


def test_a_build_phase_record_with_no_worktree_cannot_be_attributed(repo):
    """The state the defect leaves behind. tree() answers with the main checkout, so
    the record matches calls Jon makes there; needs_a_worktree is what lets the gate
    deny instead of answering with the wrong run."""
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    assert run_record.needs_a_worktree(run_record.load(94268)) is True


def test_recording_the_worktree_makes_a_build_phase_record_attributable(tmp_path, repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    run_record.set_worktree(94268, str(worktree_for(tmp_path, 94268)))
    assert run_record.needs_a_worktree(run_record.load(94268)) is False


def test_a_spec_phase_record_with_no_worktree_is_left_alone(repo):
    """The worktree does not exist yet during intake and recon, so the main checkout
    is genuinely where the run is standing and the fallback is right."""
    begin(94268, repo=repo)
    assert run_record.needs_a_worktree(run_record.load(94268)) is False


def test_a_spec_record_that_has_asked_for_classes_needs_its_worktree(repo):
    """The premise behind leaving spec alone is that nothing has been granted yet, and
    naming the classes is the last step before the word is typed and the markers are
    written. Measured: a spec record with a prod-write marker allowed that write from
    the main checkout, and the same record without one denied a push of Jon's."""
    begin(94268, repo=repo)
    run_record.request_classes(94268, ["prod-write"])
    assert run_record.needs_a_worktree(run_record.load(94268)) is True


def test_a_paused_record_with_no_worktree_is_left_alone(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "paused")
    assert run_record.needs_a_worktree(run_record.load(94268)) is False


def test_a_record_with_no_repository_at_all_is_left_alone():
    """Nothing to widen to: tree() is already None, so the record matches no call."""
    begin(94268)
    run_record.set_phase(94268, "build")
    assert run_record.needs_a_worktree(run_record.load(94268)) is False


# The defects an adversarial pass measured on 2026-09-02, one test each. Every scenario
# below is the one that was actually reproduced, not a smaller stand-in for it.


# --- B1. A record whose tree does not hold the cwd must not answer for the call. ---

def test_the_answer_does_not_flip_on_which_heartbeat_is_fresher(tmp_path):
    """Same call, opposite verdict, decided by a heartbeat. That was the measurement:
    corn fresher gave denied and pbi fresher gave allowed for one push."""
    platform = tmp_path / "Git" / "Cornerstone-Platform"
    powerbi = tmp_path / "Git" / "PowerBI"
    platform.mkdir(parents=True)
    powerbi.mkdir(parents=True)
    begin(9105, repo=platform, session="sess-1", protected_branches=["master"])
    begin(9106, repo=powerbi, session="sess-1", protected_branches=[])

    for older in (9106, 9105):
        rec = run_record.load(older)
        rec["heartbeat"] = (datetime.now() - timedelta(hours=1)).isoformat(
            timespec="seconds")
        run_record.record_path(older).write_text(json.dumps(rec), encoding="utf-8")
        found = run_record.find_for(session="sess-1", cwd=str(platform))
        assert found["item"] == "9105", older
        assert found["protected_branches"] == ["master"]


def test_a_cwd_inside_no_record_tree_still_answers_for_the_owning_session(tmp_path, repo):
    begin(94268, repo=repo, session="session-a")
    elsewhere = tmp_path / "Git" / "Cornerstone-Platform"
    elsewhere.mkdir(parents=True)
    assert run_record.find_for(session="session-a", cwd=str(elsewhere))["item"] == "94268"
    assert run_record.find_for(session="session-z", cwd=str(elsewhere)) == {}
    assert run_record.needs_stop_block(session="session-a",
                                       cwd=str(elsewhere)) is None


def test_the_main_checkout_is_the_runs_for_the_session_that_owns_it_and_nobodys_otherwise(
        tmp_path, repo):
    """A call from the run's own session is the run's wherever it stands, the main checkout
    included. Any other session standing there matches nothing."""
    begin(94268, repo=repo, session="session-a",
          worktree=str(worktree_for(tmp_path, 94268)))
    assert run_record.find_for(session="session-a", cwd=str(repo))["item"] == "94268"
    assert run_record.find_for(session="session-b", cwd=str(repo)) == {}
    assert run_record.find_for(cwd=str(repo)) == {}


def test_one_live_run_and_no_cwd_still_resolves(repo):
    """The documented exception. A call carrying no working directory at all is the
    loop itself rather than a hook, and one live run owned by the session is not
    ambiguous, so it resolves. Two would be, and that case answers nothing."""
    begin(94268, repo=repo, session="session-a")
    assert run_record.find_for(session="session-a")["item"] == "94268"


# --- B2. One item string, one file, and every guard reading the same key. ---

def test_a_zero_padded_item_cannot_overwrite_the_run_it_reads_as(repo, tmp_path):
    """int("0094268") is 94268, so the file was named for the number while the guards
    compared the string, and a start for the padded form wrote over a live run's
    baselines, verdict and protected branch list with the other repository's path.
    The two strings are two different records now, and neither can reach the other."""
    other = tmp_path / "Git" / "Other"
    other.mkdir(parents=True)
    begin(94268, repo=repo, session="S1", protected_branches=["master"])
    run_record.add_baseline(94268, "rows", 412, "usp_X")
    run_record.set_phase(94268, "build")
    run_record.set_verdict(94268, VERDICT)

    run_record.start("0094268", "Axis Code", "fix", str(other), "S2")

    kept = run_record.load(94268)
    assert kept["baselines"] == [{"name": "rows", "value": 412, "source": "usp_X"}]
    assert kept["verdict"] == VERDICT
    assert kept["protected_branches"] == ["master"]
    assert kept["repo"] == str(repo)
    assert run_record.load("0094268")["repo"] == str(other)
    assert sorted(p.name for p in run_record.RUNS_DIR.glob("*.json")) == [
        "0094268.json", "94268.json"]


def test_a_padded_record_is_reachable_by_the_key_it_was_started_with(tmp_path):
    tree = tmp_path / "Git" / "Padded"
    tree.mkdir(parents=True)
    rec = run_record.start("0094268", "Axis Code", "fix", str(tree), "S1")
    assert rec["item"] == "0094268"
    assert run_record.record_path("0094268").name == "0094268.json"
    run_record.touch("0094268")
    run_record.set_phase("0094268", "paused")
    assert run_record.finish("0094268").exists()


def test_a_boolean_item_does_not_land_on_the_record_for_one(tmp_path):
    first = tmp_path / "Git" / "One"
    second = tmp_path / "Git" / "Two"
    first.mkdir(parents=True)
    second.mkdir(parents=True)
    begin(1, repo=first, session="S1")
    run_record.add_baseline(1, "rows", 7, "query")
    run_record.start(True, "Axis Code", "fix", str(second), "S2")
    assert run_record.load(1)["baselines"] == [{"name": "rows", "value": 7,
                                                "source": "query"}]
    assert run_record.load(True)["item"] == "True"


# --- B3. Two writers on one record. ---

def test_the_staging_file_is_named_for_the_writing_process(repo, monkeypatch):
    begin(94268, repo=repo)
    staged = []
    real_replace = os.replace

    def spy(src, dst):
        staged.append(Path(src).name)
        return real_replace(src, dst)

    monkeypatch.setattr(run_record.os, "replace", spy)
    run_record.touch(94268)
    run_record.touch(94268)
    assert len(set(staged)) == 2
    for name in staged:
        assert str(os.getpid()) in name
        # corrupt_records globs *.json, so a leftover staging file is litter it never
        # reports. That is the trade for a name no other writer can share.
        assert not name.endswith(".json")


def test_two_processes_appending_to_one_record_do_not_destroy_it(tmp_path, repo):
    """Measured before the fix: 120 appends each gave 114 and 115 errors and left one
    file holding two concatenated JSON documents, which corrupt_records then reported
    and load_all skipped, so every gate read no run at all and allowed everything."""
    begin(94268, repo=repo)
    driver = tmp_path / "appender.py"
    driver.write_text(
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import pathlib, run_record\n"
        "root = pathlib.Path(sys.argv[2])\n"
        "run_record.RECORD_DIR = root\n"
        "run_record.RUNS_DIR = root / 'runs'\n"
        "run_record.FINISHED_DIR = root / 'finished'\n"
        "run_record.MARKER_DIR = root / 'markers'\n"
        "bad = 0\n"
        "for i in range(60):\n"
        "    try:\n"
        "        run_record.add_baseline(94268, 'n%d' % i, i, sys.argv[3])\n"
        "    except Exception:\n"
        "        bad += 1\n"
        "print(bad)\n", encoding="utf-8")
    work = str(Path(run_record.__file__).parent)
    root = str(run_record.RECORD_DIR)
    procs = [subprocess.Popen([sys.executable, str(driver), work, root, tag],
                              stdout=subprocess.PIPE, text=True)
             for tag in ("a", "b")]
    outs = [proc.communicate()[0].strip() for proc in procs]
    assert outs == ["0", "0"], outs
    assert run_record.corrupt_records() == []
    assert run_record.load(94268)["item"] == "94268"


# --- B4. One bad record must not end the sweep. ---

def test_sweep_reports_the_record_that_failed_and_carries_on(tmp_path):
    """A record file with no item key is enough; the locked-file version needs no
    different handling. Before the fix, records 2 and 3 stayed at build and live for
    the next four hours while the session that owned them was already gone."""
    for name in ("second", "third"):
        (tmp_path / name).mkdir()
    run_record.RUNS_DIR.mkdir(parents=True, exist_ok=True)
    (run_record.RUNS_DIR / "1.json").write_text(json.dumps({
        "session": "session-a", "phase": "build", "heartbeat": run_record._now()}),
        encoding="utf-8")
    begin(2, repo=tmp_path / "second", session="session-a")
    run_record.set_phase(2, "build")
    begin(3, repo=tmp_path / "third", session="session-a")
    run_record.set_phase(3, "build")

    actions = dict(run_record.sweep("session-a"))
    assert actions[None].startswith("failed:")
    assert actions["2"] == "orphaned"
    assert actions["3"] == "orphaned"
    assert run_record.load(2)["phase"] == "orphaned"
    assert run_record.load(3)["phase"] == "orphaned"


# --- B5. The fence, and the archive name. ---

def test_finish_refuses_before_it_writes_when_the_finished_directory_is_the_real_one(
        repo, monkeypatch):
    """The fixture shape that leaked a real record: three globals patched, one not.
    The fence was called after the archive directory had been created and after
    os.replace had already moved the record."""
    begin(94268, repo=repo)
    run_record.set_phase(94268, "paused")
    monkeypatch.setattr(run_record, "FINISHED_DIR",
                        run_record.DEFAULT_ROOT / "finished")
    # The real folder is named here only as a value for the fence to refuse. That nothing
    # reached it is shown by watching the two calls that would have, and not by listing
    # it, which a test may not do.
    reached = []
    monkeypatch.setattr(run_record.os, "replace",
                        lambda *args: reached.append(("replace",) + args))
    monkeypatch.setattr(Path, "mkdir",
                        lambda self, *args, **kwargs: reached.append(("mkdir", self)))
    with pytest.raises(RuntimeError) as refused:
        run_record.finish(94268)
    assert str(run_record.DEFAULT_ROOT / "finished") in str(refused.value)
    assert reached == []
    assert run_record.record_path(94268).exists()


def test_two_finishes_of_one_item_in_the_same_second_both_survive(repo):
    for _ in range(2):
        begin(94268, repo=repo)
        run_record.set_phase(94268, "paused")
        run_record.finish(94268)
    archived = list(run_record.FINISHED_DIR.glob("finished-94268-*.json"))
    assert len(archived) == 2


# --- B6. The real store needs an explicit opt-in. ---

@pytest.fixture
def not_a_test(monkeypatch):
    """Stand the fence up as it sees a process that is not running under pytest."""
    monkeypatch.setattr(run_record, "_looks_like_a_test", lambda: False)
    monkeypatch.delenv(run_record.REAL_STORE_ENV, raising=False)


def test_the_real_store_is_refused_to_a_process_that_never_opted_in(not_a_test):
    with pytest.raises(RuntimeError):
        run_record._refuse_real_store(run_record.DEFAULT_ROOT / "runs")


def test_the_opt_in_variable_lets_a_hook_write_the_real_store(not_a_test, monkeypatch):
    monkeypatch.setenv(run_record.REAL_STORE_ENV, "1")
    run_record._refuse_real_store(run_record.DEFAULT_ROOT / "runs")


def test_the_installed_copy_may_write_the_real_store(not_a_test, monkeypatch):
    """The production gate cannot set the variable for itself in the repository copy,
    so the installed location is the second way a process says what it is."""
    monkeypatch.setattr(run_record, "_installed_copy", lambda: True)
    run_record._refuse_real_store(run_record.DEFAULT_ROOT / "runs")


def test_a_test_process_is_still_refused_with_the_variable_set(monkeypatch):
    monkeypatch.setenv(run_record.REAL_STORE_ENV, "1")
    with pytest.raises(RuntimeError) as caught:
        run_record._refuse_real_store(run_record.DEFAULT_ROOT / "runs")
    assert "test process" in str(caught.value)


def test_a_temp_directory_needs_no_opt_in_at_all(not_a_test, tmp_path):
    run_record._refuse_real_store(tmp_path / "runs")


def _probe(tmp_path, env):
    """Ask a separate process, one that is not pytest, whether it may write."""
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import sys, pathlib\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "import run_record\n"
        "run_record.DEFAULT_ROOT = pathlib.Path(sys.argv[2])\n"
        "try:\n"
        "    run_record._refuse_real_store(run_record.DEFAULT_ROOT / 'runs')\n"
        "    print('ALLOW')\n"
        "except RuntimeError:\n"
        "    print('REFUSE')\n", encoding="utf-8")
    # The child is not pytest, so the suite's pin does not reach it. Its home is moved
    # under tmp_path, so the site config it reads is never the real one.
    env = dict(env, USERPROFILE=str(tmp_path / "home"), HOME=str(tmp_path / "home"))
    out = subprocess.run([sys.executable, str(probe),
                          str(Path(run_record.__file__).parent), str(tmp_path)],
                         capture_output=True, text=True, env=env)
    return out.stdout.strip()


def test_a_bare_probe_process_is_refused(tmp_path):
    """Measured before the fix: a bare py probe.py would have been allowed to write,
    and so would python -m unittest and a pytest child with PYTEST_CURRENT_TEST
    stripped. Only the house rule about monkeypatching stopped a leak that day."""
    env = dict(os.environ)
    env.pop("PYTEST_CURRENT_TEST", None)
    env.pop(run_record.REAL_STORE_ENV, None)
    assert _probe(tmp_path, env) == "REFUSE"


def test_the_same_probe_with_the_variable_set_is_allowed(tmp_path):
    env = dict(os.environ)
    env.pop("PYTEST_CURRENT_TEST", None)
    env[run_record.REAL_STORE_ENV] = "1"
    assert _probe(tmp_path, env) == "ALLOW"


# --- B7. The verdict rule is about the destination. ---

def test_a_verdict_is_required_however_the_run_arrives_at_done(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    run_record.set_phase(94268, "paused")
    with pytest.raises(ValueError):
        run_record.set_phase(94268, "done")


def test_stepping_back_to_spec_does_not_open_report_or_done(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    run_record.set_phase(94268, "spec")
    with pytest.raises(ValueError):
        run_record.set_phase(94268, "report")
    with pytest.raises(ValueError):
        run_record.set_phase(94268, "done")
    assert run_record.load(94268)["phase"] == "spec"


# --- B8. A verdict carries a number. ---

@pytest.mark.parametrize("measurements", [
    ["clean", "fine"], [{}, {}], [None], [[]], [False], ["403000"], ["x"],
])
def test_a_verdict_without_a_measured_number_is_refused(repo, measurements):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    with pytest.raises(ValueError):
        run_record.set_verdict(94268, {"result": "clean",
                                       "measurements": measurements})
    assert run_record.load(94268)["verdict"] is None
    with pytest.raises(ValueError):
        run_record.set_phase(94268, "report")


def test_a_measurement_with_a_number_in_it_is_accepted(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    run_record.set_verdict(94268, {"measurements": [{"name": "rows", "value": 0}]})
    run_record.set_verdict(94268, VERDICT)
    run_record.set_phase(94268, "report")


def test_set_verdict_refuses_a_non_dict_rather_than_raising_attribute_error(repo):
    begin(94268, repo=repo)
    for bad in (None, "clean", 7, ["measurements"]):
        with pytest.raises(ValueError):
            run_record.set_verdict(94268, bad)


# --- B9. An orphaned record can be closed, and orphaning stops the clock. ---

def test_an_orphaned_record_can_be_finished(repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    run_record.sweep("session-a")
    assert run_record.load(94268)["phase"] == "orphaned"
    assert run_record.finish(94268).exists()
    assert run_record.load(94268) == {}


def test_orphaning_does_not_refresh_the_heartbeat(repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    age(94268, run_record.STALE_HOURS - 1)
    before = run_record.load(94268)["heartbeat"]
    run_record.sweep("session-a")
    run_record.sweep("session-a")
    assert run_record.load(94268)["heartbeat"] == before


# --- B10. A record whose process is gone is not live. ---

def test_a_record_whose_process_has_exited_is_not_live(repo):
    """A hard-killed session fires no SessionEnd, so nothing sweeps and the record
    kept gating for the rest of the four hours."""
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    begin(94268, repo=repo, session="session-a")
    rec = run_record.load(94268)
    rec["pid"] = dead.pid
    run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
    assert run_record.pid_alive(dead.pid) is False
    assert not run_record.is_live(run_record.load(94268))
    # Still the run's own session's record, which is what a resumed session is.
    assert run_record.find_for(session="session-a", cwd=str(repo))["item"] == "94268"
    assert run_record.find_for(session="session-b", cwd=str(repo)) == {}


@pytest.mark.parametrize("pid", [None, "not a number", 0, -1, True])
def test_an_unreadable_pid_never_ungates_a_run(repo, pid):
    begin(94268, repo=repo, session="session-a")
    rec = run_record.load(94268)
    rec["pid"] = pid
    run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
    assert run_record.pid_alive(pid) is True
    assert run_record.is_live(run_record.load(94268))


def test_this_processs_own_pid_reads_as_alive(repo):
    assert run_record.pid_alive(os.getpid()) is True
    assert run_record.is_live(begin(94268, repo=repo))


def test_a_record_started_from_a_one_shot_process_stays_live(store, repo):
    """A run calls start from a one-shot `py -c`, so recording that process's own pid
    left every real record dead a second after it was written, and approve then had no
    run to grant against."""
    module_dir = str(Path(run_record.__file__).parent)
    script = (
        "import sys; sys.path.insert(0, sys.argv[1]); import run_record as r; "
        "from pathlib import Path; root = Path(sys.argv[2]); "
        "r.RECORD_DIR = root; r.RUNS_DIR = root / 'runs'; "
        "r.FINISHED_DIR = root / 'finished'; r.MARKER_DIR = root / 'markers'; "
        "r.start(94268, 'Axis Code', 'fix', sys.argv[3], 'session-a')")
    subprocess.run([sys.executable, "-c", script, module_dir, str(store), str(repo)],
                   check=True)
    rec = run_record.load(94268)
    assert rec["pid"] != os.getpid()
    assert run_record.is_live(rec)
    assert run_record.find_for(session="session-a", cwd=str(repo))["item"] == "94268"


@pytest.mark.parametrize("revive", [
    lambda: run_record.touch(94268),
    lambda: run_record.set_phase(94268, "build"),
])
def test_a_resumed_session_takes_over_a_record_whose_process_died(repo, revive):
    """A crash fires no SessionEnd, so the record keeps a dead pid. Touching it only
    refreshed the heartbeat, so it stayed dead and approve granted nothing."""
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    begin(94268, repo=repo, session="session-a")
    rec = run_record.load(94268)
    rec["pid"] = dead.pid
    run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
    revive()
    rec = run_record.load(94268)
    assert rec["pid"] == run_record.owning_pid()
    assert run_record.is_live(rec)


def test_touch_leaves_a_live_pid_alone(repo):
    begin(94268, repo=repo, session="session-a")
    rec = run_record.load(94268)
    rec["pid"] = os.getpid()
    run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
    run_record.touch(94268)
    assert run_record.load(94268)["pid"] == os.getpid()


def test_owning_pid_walks_up_to_the_session_process():
    table = {40: (30, "python.exe"), 30: (20, "py.exe"), 20: (11, "bash.exe"),
             11: (10, "bash.exe"), 10: (1, "Claude.EXE"), 1: (0, "explorer.exe")}
    assert run_record.owning_pid(table, 40) == 10


@pytest.mark.parametrize("table", [
    {40: (30, "python.exe"), 30: (1, "bash.exe"), 1: (0, "explorer.exe")},
    {40: (30, "python.exe"), 30: (40, "bash.exe")},
    {},
])
def test_owning_pid_answers_none_without_a_session_ancestor(table):
    """None reads as alive in pid_alive, so the heartbeat alone decides, which is the
    safe direction. A cycle is a reused parent pid and must not loop."""
    assert run_record.owning_pid(table, 40) is None


# --- B11. start never writes over a record that is still on disk. ---

@pytest.mark.parametrize("phase", ["done", "paused", "orphaned"])
def test_start_refuses_over_a_record_left_in_the_runs_directory(repo, phase):
    begin(94268, repo=repo)
    run_record.add_baseline(94268, "rows", 412, "usp_X")
    run_record.set_verdict(94268, VERDICT)
    run_record.set_phase(94268, phase)
    with pytest.raises(ValueError) as caught:
        begin(94268, repo=repo, session="session-b")
    assert "94268" in str(caught.value)
    kept = run_record.load(94268)
    assert kept["baselines"] == [{"name": "rows", "value": 412, "source": "usp_X"}]
    assert kept["verdict"] == VERDICT


def test_start_refuses_over_a_stale_record_too(repo):
    begin(94268, repo=repo)
    run_record.add_baseline(94268, "rows", 412, "usp_X")
    age(94268, run_record.STALE_HOURS + 1)
    with pytest.raises(ValueError):
        begin(94268, repo=repo, session="session-b")
    assert run_record.load(94268)["baselines"]


# --- B12. set_pending validates the class the way request_classes does. ---

@pytest.mark.parametrize("klass", ["../../evil", "a/b", None, 5, {"a": 1},
                                   "x" * 5000, ""])
def test_set_pending_refuses_a_class_the_classifier_never_produces(repo, klass):
    begin(94268, repo=repo)
    with pytest.raises(ValueError):
        run_record.set_pending(94268, klass, "some command")
    assert run_record.load(94268)["pending"] is None


def test_set_pending_still_takes_a_real_class(repo):
    begin(94268, repo=repo)
    rec = run_record.set_pending(94268, "prod-write", "sqlcmd -Q update")
    assert rec["pending"]["class"] == "prod-write"


# --- B13. A stored path is absolute or it is refused. ---

@pytest.mark.parametrize("bad", ["relative/thing", "PowerBI", 123, ".."])
def test_start_refuses_a_repo_that_is_not_an_absolute_path(bad):
    with pytest.raises(ValueError):
        run_record.start(94268, "Axis Code", "fix", bad, "session-a")


def test_start_refuses_a_worktree_that_is_not_an_absolute_path(repo):
    with pytest.raises(ValueError):
        begin(94268, repo=repo, worktree="worktrees/PowerBI-ab-94268")


def test_norm_gives_nothing_for_a_relative_or_non_string_value(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert run_record._norm("relative/thing") is None
    assert run_record._norm("PowerBI") is None
    assert run_record._norm(123) is None
    assert run_record.within("PowerBI", str(tmp_path / "PowerBI")) is False


# --- B14. An admin-share UNC path names the same tree as its drive form. ---

def test_a_local_admin_share_path_is_the_same_tree_as_the_drive_form():
    drive = r"C:\Git\PowerBI"
    for unc in (r"\\localhost\c$\Git\PowerBI", r"\\127.0.0.1\c$\Git\PowerBI",
                r"\\?\C:\Git\PowerBI"):
        assert run_record.same_path(unc, drive), unc
        assert run_record.within(unc, r"C:\Git\PowerBI\_Tooling"), unc


def test_a_second_run_cannot_open_the_same_tree_by_naming_it_as_a_share(repo):
    begin(94268, repo=repo)
    drive = str(repo)
    unc = "\\\\localhost\\%s$%s" % (drive[0].lower(), drive[2:])
    with pytest.raises(ValueError) as caught:
        begin(94300, repo=unc, session="session-b")
    assert "94268" in str(caught.value)


# --- Hands-on items, the things that need Jon at a keyboard after the run. ---

def test_start_carries_an_empty_hands_list(repo):
    begin(94268, repo=repo)
    assert run_record.load(94268)["hands"] == []


def test_add_hands_appends_and_defaults_to_blocking(repo):
    begin(94391, repo=repo)
    run_record.add_hands(94391, "Desktop",
                         "open RPM and CV, verify internal/test = 1,207",
                         check="card reads 1207")
    rec = run_record.load(94391)
    assert rec["hands"][0]["blocks"] is True
    assert rec["hands"][0]["done"] is False
    assert rec["hands"][0]["where"] == "Desktop"


def test_add_hands_appends_in_order_and_carries_every_field(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish the report")
    run_record.add_hands(94268, "Service", "click Update app", blocks=False,
                         check="app shows the new page",
                         precondition="the republish landed")
    hands = run_record.load(94268)["hands"]
    assert [entry["task"] for entry in hands] == ["republish the report",
                                                  "click Update app"]
    assert hands[1] == {"where": "Service", "task": "click Update app",
                        "blocks": False, "check": "app shows the new page",
                        "precondition": "the republish landed", "done": False,
                        "since": hands[1]["since"]}
    assert hands[0]["check"] is None and hands[0]["precondition"] is None


def test_hands_reads_empty_for_a_record_written_before_the_field_existed(repo):
    begin(94268, repo=repo)
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    del rec["hands"]
    path.write_text(json.dumps(rec), encoding="utf-8")
    assert run_record.hands(94268) == []
    run_record.add_hands(94268, "Desktop", "reopen Desktop after the ALTER VIEW")
    assert [entry["where"] for entry in run_record.hands(94268)] == ["Desktop"]


def test_hands_is_empty_when_there_is_no_record_at_all():
    assert run_record.hands(94268) == []


def test_add_hands_refuses_with_no_run_in_progress():
    with pytest.raises(ValueError):
        run_record.add_hands(94268, "Desktop", "open the report")


# --- Releasing a hands item, live or archived. ---

def archive(item, repo):
    """Take one run all the way to an archived record and give back its path.

    It finishes from report, because its blocking row holds it short of done."""
    begin(item, repo=repo)
    run_record.add_hands(item, "Desktop", "republish RPM and CV")
    run_record.set_verdict(item, VERDICT)
    run_record.set_phase(item, "report")
    return run_record.finish(item)


def test_release_hands_flips_the_entry_on_a_live_record(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV")
    result = run_record.release_hands(94268, "republish RPM and CV")
    assert run_record.hands(94268)[0]["done"] is True
    assert result["already_done"] is False
    assert result["archived"] is False
    assert result["entry"]["where"] == "Desktop"
    assert result["path"] == str(run_record.record_path(94268))


def test_release_hands_changes_nothing_else_on_a_live_record(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV")
    run_record.add_hands(94268, "Service", "click Update app")
    before = run_record.load(94268)
    run_record.release_hands(94268, "click Update app")
    after = run_record.load(94268)
    assert [entry["done"] for entry in after["hands"]] == [False, True]
    for field in ("phase", "heartbeat", "started", "verdict", "pid", "session",
                  "baselines", "repo"):
        assert after[field] == before[field], field


def test_release_hands_writes_an_archived_record_in_place(repo):
    finished_path = archive(94268, repo)
    result = run_record.release_hands(94268, "republish RPM and CV")
    assert result["archived"] is True
    assert result["path"] == str(finished_path)
    rec = json.loads(finished_path.read_text(encoding="utf-8"))
    assert rec["hands"][0]["done"] is True
    assert rec["phase"] == "report"


def test_releasing_an_archived_item_does_not_resurrect_the_run(repo):
    archive(94268, repo)
    run_record.release_hands(94268, "republish RPM and CV")
    assert not run_record.record_path(94268).exists()
    assert run_record.load(94268) == {}
    assert run_record.live_records() == []
    assert len(list(run_record.FINISHED_DIR.glob("finished-94268-*.json"))) == 1


def test_release_hands_prefers_the_live_record_over_an_archive(repo):
    archive(94268, repo)
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Service", "republish RPM and CV")
    result = run_record.release_hands(94268, "republish RPM and CV")
    assert result["archived"] is False
    assert result["entry"]["where"] == "Service"
    archived = list(run_record.FINISHED_DIR.glob("finished-94268-*.json"))
    rec = json.loads(archived[0].read_text(encoding="utf-8"))
    assert rec["hands"][0]["done"] is False


def test_release_hands_is_idempotent_and_says_so(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV")
    run_record.release_hands(94268, "republish RPM and CV")
    again = run_record.release_hands(94268, "republish RPM and CV")
    assert again["already_done"] is True
    assert run_record.hands(94268)[0]["done"] is True


def test_release_hands_refuses_a_task_no_entry_carries(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV")
    with pytest.raises(ValueError) as caught:
        run_record.release_hands(94268, "click Update app")
    assert "republish RPM and CV" in str(caught.value)
    assert run_record.hands(94268)[0]["done"] is False


def test_release_hands_refuses_when_two_entries_carry_the_same_task(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "verify the number")
    run_record.add_hands(94268, "Service", "verify the number")
    with pytest.raises(ValueError):
        run_record.release_hands(94268, "verify the number")
    assert [entry["done"] for entry in run_record.hands(94268)] == [False, False]


def test_release_hands_refuses_a_record_with_no_hands_at_all(repo):
    begin(94268, repo=repo)
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    del rec["hands"]
    path.write_text(json.dumps(rec), encoding="utf-8")
    with pytest.raises(ValueError) as caught:
        run_record.release_hands(94268, "republish RPM and CV")
    assert "no hands items at all" in str(caught.value)


def test_release_hands_refuses_when_there_is_no_record_anywhere():
    with pytest.raises(ValueError) as caught:
        run_record.release_hands(94268, "republish RPM and CV")
    assert "live or archived" in str(caught.value)


def test_record_files_lists_the_live_record_ahead_of_the_newest_archive(repo):
    first = archive(94268, repo)
    second = archive(94268, repo)
    begin(94268, repo=repo)
    assert run_record.record_files(94268) == [run_record.record_path(94268),
                                              second, first]


def test_record_files_leaves_out_the_archives_of_a_longer_key(repo):
    mine = archive("94262", repo)
    archive("94262-b", repo)
    archive("94262-20261001", repo)
    stray = run_record.FINISHED_DIR / "finished-94262-notes.json"
    stray.write_text(json.dumps({"item": "94262", "hands": []}), encoding="utf-8")
    assert run_record.record_files("94262") == [mine]


def test_a_release_by_name_never_writes_another_items_archive(repo):
    other = archive("94262-b", repo)
    before = other.read_bytes()
    with pytest.raises(ValueError) as caught:
        run_record.release_hands("94262", "republish RPM and CV")
    assert "live or archived" in str(caught.value)
    with pytest.raises(ValueError):
        run_record.reask_hands("94262", "republish RPM and CV")
    assert other.read_bytes() == before


def test_a_file_whose_body_names_another_item_is_passed_over(repo):
    older = archive(94268, repo)
    newer = archive(94268, repo)
    rec = json.loads(newer.read_text(encoding="utf-8"))
    rec["item"] = "94268-b"
    newer.write_text(json.dumps(rec), encoding="utf-8")
    newer_before = newer.read_bytes()
    result = run_record.release_hands(94268, "republish RPM and CV")
    assert result["path"] == str(older)
    assert newer.read_bytes() == newer_before
    older.unlink()
    with pytest.raises(ValueError):
        run_record.reask_hands(94268, "republish RPM and CV")
    assert newer.read_bytes() == newer_before


# --- Structured hands checks, and how a row was closed. ---

def test_the_check_kinds_are_the_closed_three():
    assert run_record.HANDS_CHECK_KINDS == ("path_exists", "file_contains", "git_ancestor")


# A full commit as git prints it. A short one is refused, since a branch can carry the
# same name and git reads the branch first.
FULL_COMMIT = "5b8bfc45" + "0" * 32


@pytest.mark.parametrize("check, shaped", [
    (None, None),
    ("card reads 1,207", "card reads 1,207"),
    ("", ""),
    ({"kind": "path_exists", "path": "C:\\Git\\PowerBI\\x.pbip"},
     {"kind": "path_exists", "path": "C:\\Git\\PowerBI\\x.pbip", "expect": True}),
    ({"kind": "path_exists", "path": "c:/Git/PowerBI/old.md", "expect": False},
     {"kind": "path_exists", "path": "c:/Git/PowerBI/old.md", "expect": False}),
    ({"kind": "path_exists", "path": "C:\\"},
     {"kind": "path_exists", "path": "C:\\", "expect": True}),
    ({"kind": "path_exists", "path": "C:\\Git\\a..b\\.hidden\\x"},
     {"kind": "path_exists", "path": "C:\\Git\\a..b\\.hidden\\x", "expect": True}),
    ({"expect": True, "text": "AB#94921", "path": "C:\\Git\\x.md", "kind": "file_contains"},
     {"kind": "file_contains", "path": "C:\\Git\\x.md", "text": "AB#94921",
      "expect": True}),
    ({"kind": "file_contains", "path": "C:\\Git\\x.md", "text": "t" * 500},
     {"kind": "file_contains", "path": "C:\\Git\\x.md", "text": "t" * 500,
      "expect": True}),
    ({"kind": "git_ancestor", "repo": "C:\\Git\\PowerBI", "commit": FULL_COMMIT,
      "ref": "origin/master"},
     {"kind": "git_ancestor", "repo": "C:\\Git\\PowerBI", "commit": FULL_COMMIT,
      "ref": "origin/master", "expect": True}),
    ({"kind": "git_ancestor", "repo": "C:/Git/PowerBI", "commit": "A" * 40,
      "ref": "tooling/hands-rows_1.2", "expect": False},
     {"kind": "git_ancestor", "repo": "C:/Git/PowerBI", "commit": "A" * 40,
      "ref": "tooling/hands-rows_1.2", "expect": False}),
])
def test_check_shape_accepts_free_text_and_the_three_kinds(check, shaped):
    assert run_record.check_shape(check) == shaped


def test_check_shape_hands_back_a_new_dict_and_leaves_the_input_alone():
    given = {"kind": "path_exists", "path": "C:\\x"}
    shaped = run_record.check_shape(given)
    assert shaped is not given
    assert given == {"kind": "path_exists", "path": "C:\\x"}


GOOD_PATH = {"kind": "path_exists", "path": "C:\\Git\\x"}
GOOD_TEXT = {"kind": "file_contains", "path": "C:\\Git\\x.md", "text": "done"}
GOOD_GIT = {"kind": "git_ancestor", "repo": "C:\\Git\\PowerBI", "commit": FULL_COMMIT,
            "ref": "master"}


def _with(base, **changes):
    out = dict(base)
    out.update(changes)
    return out


@pytest.mark.parametrize("check", [
    [], ["path_exists"], 5, 0, True, False, 1.5, {}, b"text",
    {"path": "C:\\Git\\x"},
    {"kind": "nope", "path": "C:\\Git\\x"},
    {"kind": ["path_exists"], "path": "C:\\Git\\x"},
    {"kind": "PATH_EXISTS", "path": "C:\\Git\\x"},
    _with(GOOD_PATH, path="Git\\x"),
    _with(GOOD_PATH, path="\\Git\\x"),
    _with(GOOD_PATH, path="C:Git\\x"),
    _with(GOOD_PATH, path="C:"),
    _with(GOOD_PATH, path="\\\\fileserver\\share\\x"),
    _with(GOOD_PATH, path="//fileserver/share/x"),
    _with(GOOD_PATH, path="\\\\?\\C:\\Git\\x"),
    _with(GOOD_PATH, path="\\\\localhost\\C$\\Git\\x"),
    _with(GOOD_PATH, path="C:\\Git\\..\\Windows"),
    _with(GOOD_PATH, path="C:/Git/../Windows"),
    _with(GOOD_PATH, path="C:\\Git\\.. \\Windows"),
    _with(GOOD_PATH, path="C:\\Git\\. .\\Windows"),
    _with(GOOD_PATH, path="C:\\Git\\.\\x"),
    _with(GOOD_PATH, path="C:\\Git\\..."),
    _with(GOOD_PATH, path="C:\\Git\\x:hidden"),
    _with(GOOD_PATH, path="C:\\Git\\x::$DATA"),
    _with(GOOD_PATH, path="C:\\Git\\x\n"),
    _with(GOOD_PATH, path="C:\\Git\\x\x00.txt"),
    _with(GOOD_PATH, path="C:\\Git\\x\t"),
    _with(GOOD_PATH, path="C:\\Git\\a*b"),
    _with(GOOD_PATH, path="C:\\Git\\a?b"),
    _with(GOOD_PATH, path="C:\\Git\\a|b"),
    _with(GOOD_PATH, path="C:\\Git\\a<b"),
    _with(GOOD_PATH, path="C:\\Git\\a>b"),
    _with(GOOD_PATH, path="C:\\Git\\a\"b"),
    _with(GOOD_PATH, path="C:\\Git\\x."),
    _with(GOOD_PATH, path="C:\\Git\\x.txt "),
    _with(GOOD_PATH, path="C:\\Git.\\x"),
    _with(GOOD_PATH, path="C:/Git /x"),
    _with(GOOD_TEXT, path="C:\\Git\\x.md."),
    _with(GOOD_PATH, path="C:\\Git\\CON"),
    _with(GOOD_PATH, path="C:\\Git\\nul.txt"),
    _with(GOOD_PATH, path="C:\\Git\\Com1"),
    _with(GOOD_PATH, path="C:\\Git\\LPT9.log"),
    _with(GOOD_PATH, path="C:\\aux\\x"),
    _with(GOOD_PATH, path="C:\\Git\\PRN .txt"),
    _with(GOOD_PATH, path="C:\\Git\\" + "x" * 256),
    _with(GOOD_PATH, path="C:\\" + "\\".join(["d" * 200] * 161)),
    _with(GOOD_TEXT, text="line one\nline two"),
    _with(GOOD_TEXT, text="ends with a return\r"),
    _with(GOOD_PATH, path=5),
    _with(GOOD_PATH, path=None),
    {"kind": "path_exists"},
    _with(GOOD_PATH, why="because"),
    _with(GOOD_PATH, text="done"),
    _with(GOOD_PATH, expect="false"),
    _with(GOOD_PATH, expect=1),
    _with(GOOD_PATH, expect=0),
    _with(GOOD_PATH, expect=None),
    _with(GOOD_TEXT, text=""),
    _with(GOOD_TEXT, text="t" * 501),
    _with(GOOD_TEXT, text=5),
    {"kind": "file_contains", "path": "C:\\Git\\x.md"},
    _with(GOOD_TEXT, path="..\\x.md"),
    _with(GOOD_TEXT, expect="yes"),
    _with(GOOD_GIT, commit="abcdef"),
    _with(GOOD_GIT, commit="abcdef1"),
    _with(GOOD_GIT, commit="5b8bfc4"),
    _with(GOOD_GIT, commit="a" * 39),
    _with(GOOD_GIT, repo="C:\\Git\\Power?BI"),
    _with(GOOD_GIT, commit="a" * 41),
    _with(GOOD_GIT, commit="abcdefg"),
    _with(GOOD_GIT, commit="abcdef1\n"),
    _with(GOOD_GIT, commit="-abcdef1"),
    _with(GOOD_GIT, commit=1234567),
    _with(GOOD_GIT, ref="master..evil"),
    _with(GOOD_GIT, ref="origin/../x"),
    _with(GOOD_GIT, ref="-master"),
    _with(GOOD_GIT, ref="--upload-pack=x"),
    _with(GOOD_GIT, ref="master\n"),
    _with(GOOD_GIT, ref="master branch"),
    _with(GOOD_GIT, ref="master@{1}"),
    _with(GOOD_GIT, ref="m" * 201),
    _with(GOOD_GIT, ref=""),
    _with(GOOD_GIT, ref=None),
    _with(GOOD_GIT, repo="\\\\fileserver\\repo"),
    _with(GOOD_GIT, repo="PowerBI"),
    _with(GOOD_GIT, repo="C:\\Git\\..\\PowerBI"),
    _with(GOOD_GIT, path="C:\\Git\\x"),
    _with(GOOD_GIT, expect="true"),
    {"kind": "git_ancestor", "repo": "C:\\Git\\PowerBI", "commit": "abcdef1"},
])
def test_check_shape_refuses_anything_outside_the_closed_set(check):
    with pytest.raises(ValueError):
        run_record.check_shape(check)


def test_a_ref_of_two_hundred_characters_is_still_a_ref():
    shaped = run_record.check_shape(_with(GOOD_GIT, ref="m" * 200))
    assert shaped["ref"] == "m" * 200


def test_add_hands_stores_a_structured_check_normalised(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV", check=GOOD_PATH)
    stored = run_record.hands(94268)[0]["check"]
    assert stored == {"kind": "path_exists", "path": "C:\\Git\\x", "expect": True}


def test_add_hands_still_stores_free_text_exactly(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "verify the card", check="card reads 1,207 ")
    assert run_record.hands(94268)[0]["check"] == "card reads 1,207 "


def test_add_hands_refuses_a_bad_check_and_writes_nothing(repo):
    begin(94268, repo=repo)
    before = run_record.record_path(94268).read_bytes()
    with pytest.raises(ValueError):
        run_record.add_hands(94268, "Desktop", "republish",
                             check=_with(GOOD_PATH, path="\\\\fileserver\\share"))
    assert run_record.record_path(94268).read_bytes() == before


def test_add_hands_checks_the_shape_before_it_reads_the_record():
    with pytest.raises(ValueError) as caught:
        run_record.add_hands(94268, "Desktop", "republish", check={"kind": "nope"})
    assert "kind" in str(caught.value)


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def test_release_by_check_records_how_when_and_the_note(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV", check=GOOD_PATH)
    result = run_record.release_hands(94268, "republish RPM and CV", how="check",
                                      note="check passed on 2026-10-21: it exists")
    entry = run_record.hands(94268)[0]
    assert result["already_done"] is False
    assert entry["done"] is True
    assert entry["done_how"] == "check"
    assert entry["done_on"] == _today()
    assert entry["done_note"] == "check passed on 2026-10-21: it exists"


def test_release_by_check_may_leave_the_note_out(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV", check=GOOD_PATH)
    run_record.release_hands(94268, "republish RPM and CV", how="check")
    entry = run_record.hands(94268)[0]
    assert (entry["done_how"], entry["done_note"]) == ("check", None)


def test_a_dropped_row_is_marked_done_with_its_note_and_kept(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV")
    run_record.add_hands(94268, "Service", "click Update app", blocks=False)
    run_record.reask_hands(94268, "click Update app", on="2026-10-07")
    run_record.release_hands(94268, "click Update app", how="dropped",
                             note="dropped on 2026-10-21: open since 2026-09-23")
    hands = run_record.hands(94268)
    assert [entry["task"] for entry in hands] == ["republish RPM and CV",
                                                  "click Update app"]
    assert hands[1]["done"] is True and hands[1]["done_how"] == "dropped"
    assert hands[1]["done_note"] == "dropped on 2026-10-21: open since 2026-09-23"
    assert hands[0]["done"] is False and "done_how" not in hands[0]


def test_a_release_by_name_writes_no_how_at_all(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV")
    run_record.release_hands(94268, "republish RPM and CV")
    entry = run_record.hands(94268)[0]
    assert not {"done_how", "done_on", "done_note"} & set(entry)


@pytest.mark.parametrize("how, note", [
    ("dropped", None),
    ("dropped", ""),
    ("dropped", "   "),
    ("check", ""),
    ("check", 5),
    (None, "a note with nobody to own it"),
    ("cleared", "a note"),
    ("Check", None),
    ("", None),
    (True, None),
])
def test_release_refuses_a_how_or_note_it_cannot_record(repo, how, note):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV")
    before = run_record.record_path(94268).read_bytes()
    with pytest.raises(ValueError):
        run_record.release_hands(94268, "republish RPM and CV", how=how, note=note)
    assert run_record.record_path(94268).read_bytes() == before


def test_an_unknown_how_is_refused_before_any_record_is_read():
    with pytest.raises(ValueError) as caught:
        run_record.release_hands(94268, "republish RPM and CV", how="cleared")
    assert "live or archived" not in str(caught.value)
    assert "cleared" in str(caught.value)


def test_an_already_done_row_is_never_rewritten(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV", check=GOOD_PATH)
    run_record.release_hands(94268, "republish RPM and CV", how="check", note="first")
    before = run_record.record_path(94268).read_bytes()
    again = run_record.release_hands(94268, "republish RPM and CV", how="dropped",
                                     note="second")
    assert again["already_done"] is True
    assert again["entry"]["done_how"] == "check"
    assert run_record.record_path(94268).read_bytes() == before


@pytest.mark.parametrize("on, stamped", [
    ("2026-12-01", "2026-12-01"),
    (datetime(2026, 12, 1).date(), "2026-12-01"),
    (datetime(2026, 12, 1, 9, 30), "2026-12-01"),
])
def test_release_stamps_done_on_with_the_date_it_is_given(repo, on, stamped):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV", blocks=False)
    run_record.reask_hands(94268, "republish RPM and CV", on="2026-11-01")
    run_record.release_hands(94268, "republish RPM and CV", how="dropped",
                             note="dropped on 2026-12-01", on=on)
    assert run_record.hands(94268)[0]["done_on"] == stamped


@pytest.mark.parametrize("how, on", [
    (None, "2026-12-01"),
    ("check", "soon"),
    ("check", "2026-13-01"),
    ("dropped", 20261201),
    ("check", True),
])
def test_release_refuses_a_date_it_cannot_record_before_reading_anything(how, on):
    note = "a note" if how else None
    with pytest.raises(ValueError) as caught:
        run_record.release_hands(94268, "republish RPM and CV", how=how, note=note, on=on)
    assert "live or archived" not in str(caught.value)


def _set_hands(path, hands):
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["hands"] = hands
    path.write_text(json.dumps(rec), encoding="utf-8")


def _row(task="republish RPM and CV", done=False, **extra):
    row = {"where": "Desktop", "task": task, "blocks": True, "check": None,
           "precondition": None, "done": done, "since": "2026-10-01"}
    row.update(extra)
    return row


def _hands_at(path):
    return json.loads(path.read_text(encoding="utf-8"))["hands"]


def test_release_prefers_an_open_archive_over_a_done_live_row(repo):
    older = archive(94268, repo)
    _set_hands(older, [_row(check=GOOD_PATH)])
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Service", "republish RPM and CV")
    run_record.release_hands(94268, "republish RPM and CV")
    live_before = run_record.record_path(94268).read_bytes()
    result = run_record.release_hands(94268, "republish RPM and CV", how="check")
    assert result["already_done"] is False
    assert result["archived"] is True
    assert result["path"] == str(older)
    assert _hands_at(older)[0]["done"] is True
    assert _hands_at(older)[0]["done_how"] == "check"
    assert run_record.record_path(94268).read_bytes() == live_before


def test_release_skips_a_newer_done_archive_for_an_older_open_one(repo):
    older = archive(94268, repo)
    newer = archive(94268, repo)
    _set_hands(newer, [_row(done=True)])
    newer_before = newer.read_bytes()
    result = run_record.release_hands(94268, "republish RPM and CV")
    assert result["path"] == str(older) and result["already_done"] is False
    assert newer.read_bytes() == newer_before


def test_with_every_copy_done_the_first_one_answers_already_done(repo):
    older = archive(94268, repo)
    newer = archive(94268, repo)
    _set_hands(newer, [_row(done=True)])
    _set_hands(older, [_row(done=True)])
    before = (older.read_bytes(), newer.read_bytes())
    result = run_record.release_hands(94268, "republish RPM and CV", how="check")
    assert result["already_done"] is True and result["path"] == str(newer)
    assert (older.read_bytes(), newer.read_bytes()) == before


def test_a_duplicated_task_still_refuses_when_the_walk_reaches_it(repo):
    older = archive(94268, repo)
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Service", "republish RPM and CV")
    run_record.release_hands(94268, "republish RPM and CV")
    _set_hands(older, [_row(), _row()])
    with pytest.raises(ValueError) as caught:
        run_record.release_hands(94268, "republish RPM and CV")
    assert "2 hands items" in str(caught.value)
    assert [entry["done"] for entry in _hands_at(older)] == [False, False]


def test_reask_stamps_today_by_default_and_changes_nothing_else(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV")
    before = run_record.hands(94268)[0]
    result = run_record.reask_hands(94268, "republish RPM and CV")
    after = run_record.hands(94268)[0]
    assert set(result) == {"item", "path", "archived", "already_reasked", "entry"}
    assert result["already_reasked"] is False and result["archived"] is False
    assert result["path"] == str(run_record.record_path(94268))
    assert after.pop("reasked") == _today()
    assert after == before


@pytest.mark.parametrize("on, stamped", [
    ("2026-10-07", "2026-10-07"),
    (datetime(2026, 10, 7).date(), "2026-10-07"),
    (datetime(2026, 10, 7, 13, 5), "2026-10-07"),
])
def test_reask_takes_a_date_or_an_iso_string(repo, on, stamped):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV")
    run_record.reask_hands(94268, "republish RPM and CV", on=on)
    assert run_record.hands(94268)[0]["reasked"] == stamped


@pytest.mark.parametrize("on", ["soon", "2026-13-01", "", 20261007, True, ["2026-10-07"]])
def test_reask_refuses_a_date_it_cannot_read_before_reading_anything(on):
    with pytest.raises(ValueError) as caught:
        run_record.reask_hands(94268, "republish RPM and CV", on=on)
    assert "live or archived" not in str(caught.value)


def test_reask_is_stamped_once_and_never_moved(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV")
    run_record.reask_hands(94268, "republish RPM and CV", on="2026-10-07")
    before = run_record.record_path(94268).read_bytes()
    again = run_record.reask_hands(94268, "republish RPM and CV", on="2026-10-21")
    assert again["already_reasked"] is True
    assert again["entry"]["reasked"] == "2026-10-07"
    assert run_record.record_path(94268).read_bytes() == before


def test_reask_refuses_a_row_that_is_already_done(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV")
    run_record.release_hands(94268, "republish RPM and CV")
    before = run_record.record_path(94268).read_bytes()
    with pytest.raises(ValueError) as caught:
        run_record.reask_hands(94268, "republish RPM and CV")
    assert "nothing open to re-ask" in str(caught.value)
    assert run_record.record_path(94268).read_bytes() == before


def test_reask_writes_an_archived_record_in_place(repo):
    finished_path = archive(94268, repo)
    result = run_record.reask_hands(94268, "republish RPM and CV", on="2026-10-07")
    assert result["archived"] is True and result["path"] == str(finished_path)
    assert _hands_at(finished_path)[0]["reasked"] == "2026-10-07"
    assert not run_record.record_path(94268).exists()
    assert run_record.live_records() == []
    assert len(list(run_record.FINISHED_DIR.glob("finished-94268-*.json"))) == 1


def test_reask_reaches_past_a_done_live_row_to_the_open_archive(repo):
    older = archive(94268, repo)
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Service", "republish RPM and CV")
    run_record.release_hands(94268, "republish RPM and CV")
    result = run_record.reask_hands(94268, "republish RPM and CV", on="2026-10-07")
    assert result["path"] == str(older)
    assert _hands_at(older)[0]["reasked"] == "2026-10-07"


def test_reask_refuses_what_release_refuses(repo):
    with pytest.raises(ValueError) as caught:
        run_record.reask_hands(94268, "republish RPM and CV")
    assert "live or archived" in str(caught.value)
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV")
    with pytest.raises(ValueError) as caught:
        run_record.reask_hands(94268, "click Update app")
    assert "republish RPM and CV" in str(caught.value)
    assert "re-asked" in str(caught.value)
    run_record.add_hands(94268, "Service", "republish RPM and CV")
    with pytest.raises(ValueError):
        run_record.reask_hands(94268, "republish RPM and CV")
    assert not any("reasked" in entry for entry in run_record.hands(94268))


@pytest.mark.parametrize("name", ["CONSOLE", "auxiliary.md", "COM10", "nullable.txt",
                                  "LPT", "x" * 255])
def test_a_name_that_only_starts_like_a_device_is_still_a_path(name):
    shaped = run_record.check_shape(_with(GOOD_PATH, path="C:\\Git\\" + name))
    assert shaped["path"] == "C:\\Git\\" + name


def test_a_path_of_thirty_two_thousand_characters_is_the_limit():
    segment = "d" * 200
    path = "C:\\" + "\\".join([segment] * 159)
    path += "\\" + "e" * (32000 - len(path) - 1)
    assert len(path) == 32000
    assert run_record.check_shape(_with(GOOD_PATH, path=path))["path"] == path
    with pytest.raises(ValueError):
        run_record.check_shape(_with(GOOD_PATH, path=path + "e"))


def test_a_release_with_expect_writes_only_the_entry_the_caller_read(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV", blocks=False)
    run_record.reask_hands(94268, "republish RPM and CV", on="2026-10-07")
    before = run_record.record_path(94268).read_bytes()
    for expect in ({"blocks": True}, {"reasked": "2026-10-01"}, {"check": GOOD_PATH},
                   {"precondition": "x"}, {"blocks": False, "since": "1999-01-01"},
                   {"blocks": 0}, {"blocks": 0.0}, {"where": "Service"}):
        with pytest.raises(ValueError) as caught:
            run_record.release_hands(94268, "republish RPM and CV", how="dropped",
                                     note="dropped", expect=expect)
        assert "not the one the caller read" in str(caught.value)
        assert run_record.record_path(94268).read_bytes() == before
    result = run_record.release_hands(94268, "republish RPM and CV", how="dropped",
                                      note="dropped", expect={"blocks": False,
                                                              "reasked": "2026-10-07"})
    assert result["entry"]["done_how"] == "dropped"


@pytest.mark.parametrize("check", [None, "", "card reads 1,207",
                                   '{"kind": "path_exists", "path": "C:\\\\x"}'])
def test_a_release_as_a_passed_check_needs_a_structured_check(repo, check):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV", check=check)
    before = run_record.record_path(94268).read_bytes()
    with pytest.raises(ValueError) as caught:
        run_record.release_hands(94268, "republish RPM and CV", how="check",
                                 note="check passed")
    assert "no structured check" in str(caught.value)
    assert run_record.record_path(94268).read_bytes() == before
    run_record.release_hands(94268, "republish RPM and CV")
    assert run_record.hands(94268)[0]["done"] is True


@pytest.mark.parametrize("reasked", ["missing", None, ""])
def test_a_drop_needs_a_row_that_was_reasked(repo, reasked):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV", blocks=False)
    path = run_record.record_path(94268)
    if reasked != "missing":
        rec = json.loads(path.read_text(encoding="utf-8"))
        rec["hands"][0]["reasked"] = reasked
        path.write_text(json.dumps(rec), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError) as caught:
        run_record.release_hands(94268, "republish RPM and CV", how="dropped",
                                 note="dropped")
    assert "never re-asked" in str(caught.value)
    assert path.read_bytes() == before


@pytest.mark.parametrize("path", ["C:\\Git\\x\\", "C:/Git/x/", "C:\\Git\\x.md\\",
                                  "C:\\Git\\\\"])
def test_a_path_ending_in_a_separator_is_refused(path):
    with pytest.raises(ValueError) as caught:
        run_record.check_shape(_with(GOOD_PATH, path=path))
    assert "separator" in str(caught.value)
    with pytest.raises(ValueError):
        run_record.check_shape(_with(GOOD_GIT, repo=path))


@pytest.mark.parametrize("root", ["C:\\", "C:/", "d:\\"])
def test_a_bare_drive_root_may_end_in_a_separator(root):
    assert run_record.check_shape(_with(GOOD_PATH, path=root))["path"] == root


@pytest.mark.parametrize("expect", [5, "blocks", ["blocks"]])
def test_an_expect_that_is_not_a_mapping_is_refused_before_reading(expect):
    with pytest.raises(ValueError) as caught:
        run_record.release_hands(94268, "republish RPM and CV", how="check",
                                 expect=expect)
    assert "live or archived" not in str(caught.value)
    with pytest.raises(ValueError) as caught:
        run_record.reask_hands(94268, "republish RPM and CV", expect=expect)
    assert "live or archived" not in str(caught.value)


@pytest.mark.parametrize("blocks", [True, None, "false", 0, "missing"])
def test_the_writer_never_drops_a_blocking_entry(repo, blocks):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV")
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    if blocks == "missing":
        del rec["hands"][0]["blocks"]
    else:
        rec["hands"][0]["blocks"] = blocks
    path.write_text(json.dumps(rec), encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError) as caught:
        run_record.release_hands(94268, "republish RPM and CV", how="dropped",
                                 note="dropped")
    assert "never dropped" in str(caught.value)
    assert path.read_bytes() == before
    run_record.release_hands(94268, "republish RPM and CV")
    assert run_record.hands(94268)[0]["done"] is True


def test_the_writer_guard_turns_a_drop_away_from_a_newer_blocking_entry(repo):
    older = archive(94268, repo)
    _set_hands(older, [_row(blocks=False, reasked="2026-10-01")])
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Service", "republish RPM and CV")
    live_before = run_record.record_path(94268).read_bytes()
    older_before = older.read_bytes()
    with pytest.raises(ValueError):
        run_record.release_hands(94268, "republish RPM and CV", how="dropped",
                                 note="dropped",
                                 expect={"blocks": False, "reasked": "2026-10-01"})
    assert run_record.record_path(94268).read_bytes() == live_before
    assert older.read_bytes() == older_before


def test_a_reask_with_expect_writes_only_the_entry_the_caller_read(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV")
    since = run_record.hands(94268)[0]["since"]
    before = run_record.record_path(94268).read_bytes()
    with pytest.raises(ValueError):
        run_record.reask_hands(94268, "republish RPM and CV", on="2026-10-07",
                               expect={"reasked": None, "since": "1999-01-01"})
    assert run_record.record_path(94268).read_bytes() == before
    run_record.reask_hands(94268, "republish RPM and CV", on="2026-10-07",
                           expect={"reasked": None, "since": since})
    assert run_record.hands(94268)[0]["reasked"] == "2026-10-07"


def test_start_keeps_the_concern_and_an_empty_preprod_list(repo):
    rec = begin(94268, repo=repo, concern="repeat-purchase")
    assert rec["concern"] == "repeat-purchase"
    assert rec["preprod_writes"] == []
    assert begin(94269, repo=repo.parent / "Other")["concern"] is None


def test_a_concern_binding_is_kept_apart_from_the_record(repo):
    begin(94268, repo=repo, concern="claimed")
    assert run_record.bound_concern(94268) is None
    assert run_record.bound_concern("94268") is None
    run_record.bind_concern(94268, "desk-concern")
    assert run_record.bound_concern("94268") == "desk-concern"
    assert run_record.load(94268)["concern"] == "claimed"
    run_record.bind_concern(94268, "other")
    assert run_record.bound_concern(94268) == "other"
    assert run_record.bound_concern(None) is None
    assert (run_record.RECORD_DIR / "concern-bindings.json").exists()


def test_a_binding_refuses_a_concern_that_is_not_a_plain_name(repo):
    for bad in ("", "a/b", "..", "a\\b"):
        with pytest.raises(ValueError):
            run_record.bind_concern(94268, bad)
    assert run_record.bound_concern(94268) is None


def test_finishing_a_run_drops_its_concern_binding(repo):
    begin(94268, repo=repo)
    begin(94269, repo=repo.parent / "Other")
    run_record.bind_concern(94268, "c1")
    run_record.bind_concern(94269, "c2")
    run_record.set_phase(94268, "paused")
    run_record.finish(94268)
    assert run_record.bound_concern(94268) is None
    assert run_record.bound_concern(94269) == "c2"


def test_a_binding_needs_the_variable_even_from_the_installed_copy(tmp_path, monkeypatch):
    """The installed copy may write records and markers, but a binding decides whose
    declarations apply, so only an explicit opt-in writes one."""
    from unittest import mock
    root = tmp_path / "live"
    root.mkdir()
    monkeypatch.setattr(run_record, "DEFAULT_ROOT", root)
    monkeypatch.setattr(run_record, "RECORD_DIR", root)
    monkeypatch.delenv("WORK_STATE_REAL", raising=False)
    with mock.patch.object(run_record, "_looks_like_a_test", return_value=False), \
            mock.patch.object(run_record, "_installed_copy", return_value=True):
        run_record._refuse_real_store(root)
        with pytest.raises(RuntimeError):
            run_record.bind_concern(94268, "c1")
        monkeypatch.setenv("WORK_STATE_REAL", "1")
        assert run_record.bind_concern(94268, "c1") == "c1"


def test_caller_owns_a_run_matches_by_session_id_or_session_process(repo, monkeypatch):
    real = run_record._real_caller_owns_a_run
    begin(94268, repo=repo, session="station-session")
    monkeypatch.setattr(run_record, "_claude_ancestors", lambda *a, **k: [])
    monkeypatch.setattr(run_record, "owning_pid", lambda *a, **k: 9999)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "someone-else")
    assert real() is False
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "station-session")
    assert real() is True
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    monkeypatch.setattr(run_record, "owning_pid", lambda *a, **k: 4242)
    rec = run_record.load(94268)
    rec["pid"] = 4242
    run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
    monkeypatch.setattr(run_record, "pid_alive", lambda p: True)
    assert real() is True


def test_a_binding_is_refused_to_a_caller_that_is_a_run(repo, monkeypatch):
    monkeypatch.setattr(run_record, "caller_owns_a_run", lambda: True)
    monkeypatch.setenv("WORK_STATE_REAL", "1")
    with pytest.raises(PermissionError):
        run_record.bind_concern(94268, "c1")
    assert run_record.bound_concern(94268) is None


def test_a_binding_records_who_wrote_it_and_needs_a_session_to_be_written(repo, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    with pytest.raises(PermissionError, match="CLAUDE_CODE_SESSION_ID"):
        run_record.bind_concern(94268, "c1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "desk-7")
    run_record.bind_concern(94268, "c1")
    stored = json.loads((run_record.RECORD_DIR / "concern-bindings.json").read_text(encoding="utf-8"))
    assert stored["94268"] == {"concern": "c1", "by": "desk-7"}
    assert run_record.bound_concern(94268) == "c1"


def test_a_binding_written_by_a_session_with_an_unfinished_record_is_ignored(repo, monkeypatch):
    """The reader side of the fence. A run that got a binding written under its own session id
    gets nothing from it, in any unfinished phase, paused included."""
    begin(94268, repo=repo, session="station-1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "station-1")
    for phase in ("spec", "build", "report", "paused"):
        rec = run_record.load(94268)
        rec["phase"] = phase
        run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
        run_record.bind_concern(94268, "c1")
        assert run_record.bound_concern(94268) is None, phase
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "desk-7")
    run_record.bind_concern(94268, "c1")
    assert run_record.bound_concern(94268) == "c1"


def test_an_old_format_or_unstamped_binding_is_ignored(repo):
    path = run_record.RECORD_DIR / "concern-bindings.json"
    path.write_text(json.dumps({"1": "plain", "2": {"concern": "c"}, "3": {"by": "d"}}),
                    encoding="utf-8")
    assert [run_record.bound_concern(n) for n in (1, 2, 3)] == [None, None, None]


def test_caller_owns_a_run_fails_closed_and_counts_a_paused_record(repo, monkeypatch):
    real = run_record._real_caller_owns_a_run
    monkeypatch.setattr(run_record, "_claude_ancestors", lambda *a, **k: [])
    monkeypatch.setattr(run_record, "owning_pid", lambda *a, **k: None)
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    assert real() is True
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "station-1")
    assert real() is True  # no session process to go on, whatever the session id says
    monkeypatch.setattr(run_record, "owning_pid", lambda *a, **k: 9999)
    assert real() is False
    begin(94268, repo=repo, session="station-1")
    run_record.set_phase(94268, "paused")
    assert real() is True
    assert run_record.unfinished_sessions() == {"station-1"}


def test_a_run_cannot_pause_itself_without_the_typed_word_marker(repo, monkeypatch):
    monkeypatch.setattr(run_record, "pause_marker_exists", run_record._real_pause_marker_exists)
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    with pytest.raises(ValueError, match="pause itself"):
        run_record.set_phase(94268, "paused")
    assert run_record.load(94268)["phase"] == "build"
    run_record.MARKER_DIR.mkdir(parents=True, exist_ok=True)
    (run_record.MARKER_DIR / "94268-pause-session-a.json").write_text(
        json.dumps({"item": "94268", "class": "pause", "session": "session-a"}),
        encoding="utf-8")
    run_record.set_phase(94268, "paused")
    assert run_record.load(94268)["phase"] == "paused"


def test_a_paused_record_is_finished_only_with_its_marker(repo, monkeypatch):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "paused")
    monkeypatch.setattr(run_record, "pause_marker_exists", lambda item: False)
    with pytest.raises(ValueError, match="no typed pause"):
        run_record.finish(94268)
    monkeypatch.setattr(run_record, "pause_marker_exists", lambda item: True)
    run_record.finish(94268)
    assert not run_record.record_path(94268).exists()


def test_finish_follows_the_documented_order_at_report_and_refuses_build(repo):
    def put_phase(phase, verdict):
        rec = run_record.load(94268)
        rec["phase"], rec["verdict"] = phase, verdict
        run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
    begin(94268, repo=repo, session="session-a")
    put_phase("build", VERDICT)
    with pytest.raises(ValueError, match="not done"):
        run_record.finish(94268)
    put_phase("report", None)
    with pytest.raises(ValueError, match="no verdict"):
        run_record.finish(94268)
    put_phase("report", VERDICT)
    run_record.finish(94268)
    assert not run_record.record_path(94268).exists()


def test_a_session_that_owns_only_a_finished_record_is_recognised(repo):
    begin(94268, repo=repo, session="session-a")
    assert run_record.owns_only_finished("session-a") is False
    run_record.set_phase(94268, "paused")
    run_record.finish(94268)
    assert run_record.owns_only_finished("session-a") is True
    assert run_record.owns_only_finished("session-b") is False
    assert run_record.owns_only_finished("none") is False
    begin(94269, repo=repo.parent / "Other", session="session-a")
    assert run_record.owns_only_finished("session-a") is False


def test_desk_names_concern_reads_the_recorded_sessions_and_not_the_active_marker(
        tmp_path, monkeypatch):
    real = run_record._real_desk_names_concern
    monkeypatch.setenv("DESK_ROOT", str(tmp_path))
    monkeypatch.setenv("WORK_STATE_REAL", "1")
    (tmp_path / ".active").mkdir()
    (tmp_path / ".active" / "desk-9.txt").write_text("c1\n", encoding="utf-8")
    run_record.record_desk_session("desk-1", "c1")
    assert real("desk-1", "c1") is True
    assert real("desk-1", "c2") is False
    assert real("desk-9", "c1") is False
    for by in ("", "../x", "a/b", None):
        assert real(by, "c1") is False
    assert real("desk-1", "") is False
    for bad in (("", "c1"), ("desk-1", ""), ("a/b", "c1"), ("desk-1", ".."), ("d", "a\\b")):
        with pytest.raises(ValueError):
            run_record.record_desk_session(*bad)


def test_a_binding_is_honoured_only_when_the_typed_word_recorded_its_writer(repo, monkeypatch):
    monkeypatch.setattr(run_record, "desk_names_concern", run_record._real_desk_names_concern)
    monkeypatch.setenv("WORK_STATE_REAL", "1")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "desk-1")
    run_record.bind_concern(94268, "c1")
    assert run_record.bound_concern(94268) is None
    run_record.record_desk_session("desk-1", "c1")
    assert run_record.bound_concern(94268) == "c1"
    run_record.record_desk_session("desk-1", "c2")
    assert run_record.bound_concern(94268) is None


def test_leaving_paused_removes_the_pause_markers_of_that_item_only(repo, monkeypatch):
    monkeypatch.setattr(run_record, "pause_marker_exists", run_record._real_pause_marker_exists)
    begin(94268, repo=repo, session="session-a")
    run_record.MARKER_DIR.mkdir(parents=True, exist_ok=True)
    mine = run_record.MARKER_DIR / "94268-pause-session-a.json"
    other = run_record.MARKER_DIR / "94270-pause-session-b.json"
    approval = run_record.MARKER_DIR / "94268-azure-mutate-session-a.json"
    mine.write_text(json.dumps({"item": "94268", "class": "pause"}), encoding="utf-8")
    other.write_text(json.dumps({"item": "94270", "class": "pause"}), encoding="utf-8")
    approval.write_text(json.dumps({"item": "94268", "class": "azure-mutate"}),
                        encoding="utf-8")
    run_record.set_phase(94268, "paused")
    run_record.set_phase(94268, "build")
    assert not mine.exists()
    assert other.exists() and approval.exists()
    with pytest.raises(ValueError, match="pause itself"):
        run_record.set_phase(94268, "paused")


def test_claude_ancestors_skip_this_process_and_match_the_installed_image(monkeypatch, tmp_path):
    installed = tmp_path / "claude.exe"
    installed.write_text("", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_IMAGE_PATH", str(installed))
    images = {10: str(installed), 30: str(tmp_path / "copy" / "claude.exe"), 50: str(installed)}
    monkeypatch.setattr(run_record, "_image_path", lambda pid: images.get(pid))
    table = {10: (1, "claude.exe"), 20: (10, "bash.exe"), 30: (20, "claude.exe"),
             40: (30, "python.exe"), 50: (40, "claude.exe"), 60: (50, "python.exe")}
    assert run_record._claude_ancestors(table, 60) == [50, 10]
    assert run_record.owning_pid(table, 60) == 50
    assert run_record._claude_ancestors(table, 40) == [10]
    # this process itself is never its own ancestor, even when it is a claude.exe
    assert run_record._claude_ancestors({5: (1, "claude.exe")}, 5) == []
    assert run_record.owning_pid({5: (1, "claude.exe")}, 5) is None


# --- The program a session runs as: the variable, then the site key, then the standard place. ---

@pytest.fixture
def site_with(monkeypatch):
    """Pin the suite's site with an install section changed, and put the pin back after."""
    monkeypatch.delenv("CLAUDE_IMAGE_PATH", raising=False)
    site, home = siteconfig.load(), siteconfig.home()
    earlier = siteconfig.pin(site=site, home=home)

    def pin(**install):
        changed = json.loads(json.dumps(site))
        changed["install"].update(install)
        siteconfig.pin(site=changed, home=home)
        return home

    yield pin
    siteconfig.pin(**earlier)


def test_with_no_key_the_session_program_is_the_one_in_the_standard_place(site_with):
    home = siteconfig.home()
    assert siteconfig.get("install.claude_image") is None
    assert run_record._claude_image() == home / ".local" / "bin" / "claude.exe"
    # A key left null, or empty, is a key that was not set.
    for unset in (None, ""):
        site_with(claude_image=unset)
        assert run_record._claude_image() == home / ".local" / "bin" / "claude.exe"


def test_the_site_key_wins_over_the_standard_place_and_loses_to_the_variable(
        site_with, monkeypatch, tmp_path):
    elsewhere = tmp_path / "tools" / "claude.exe"
    home = site_with(claude_image=str(elsewhere))
    assert run_record._claude_image() == elsewhere
    assert run_record._claude_image() != home / ".local" / "bin" / "claude.exe"
    monkeypatch.setenv("CLAUDE_IMAGE_PATH", str(tmp_path / "from-the-variable" / "claude.exe"))
    assert run_record._claude_image() == tmp_path / "from-the-variable" / "claude.exe"
    monkeypatch.setenv("CLAUDE_IMAGE_PATH", "")
    assert run_record._claude_image() == elsewhere


@pytest.mark.parametrize("wrong", [5, ["D:/tools/claude.exe"], {"path": "x"}, True])
def test_a_site_key_of_the_wrong_type_refuses_and_is_never_the_standard_place(site_with, wrong):
    site_with(claude_image=wrong)
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        run_record._claude_image()
    assert "install.claude_image must be a string or null" in str(caught.value)


def test_a_session_whose_program_is_somewhere_unusual_is_known_once_the_key_names_it(
        site_with, monkeypatch, tmp_path):
    """The reason for the key. With the program anywhere but the standard place no ancestor
    is a session, so the caller has no session process, reads as a run, and the desk cannot
    dispatch. Naming the program puts that right."""
    elsewhere = tmp_path / "tools" / "claude.exe"
    monkeypatch.setattr(run_record, "_image_path", lambda pid: str(elsewhere))
    monkeypatch.setattr(run_record, "_process_table",
                        lambda: {10: (1, "claude.exe"), 20: (10, "python.exe")})
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "desk-7")
    real = run_record._real_caller_owns_a_run
    table = {10: (1, "claude.exe"), 20: (10, "python.exe")}

    assert run_record._claude_ancestors(table, 20) == []
    assert run_record.owning_pid(table, 20) is None
    monkeypatch.setattr(run_record.os, "getpid", lambda: 20)
    assert real() is True

    site_with(claude_image=str(elsewhere))
    assert run_record._claude_ancestors(table, 20) == [10]
    assert run_record.owning_pid(table, 20) == 10
    assert real() is False
    # Another program of the same name is still not a session.
    site_with(claude_image=str(tmp_path / "other" / "claude.exe"))
    assert run_record._claude_ancestors(table, 20) == []


def test_the_refusal_to_bind_says_how_an_unusual_install_is_named(repo, monkeypatch):
    monkeypatch.setattr(run_record, "caller_owns_a_run", lambda: True)
    monkeypatch.setenv("WORK_STATE_REAL", "1")
    with pytest.raises(PermissionError) as refused:
        run_record.bind_concern(94268, "c1")
    assert str(refused.value) == (
        "a run cannot bind a concern; the desk that dispatches it does. A session whose "
        "Claude program is installed somewhere unusual is not recognised as one, and reads "
        "as a run here, until install.claude_image in the site file names that program.")
    assert run_record.bound_concern(94268) is None


def test_a_run_that_spawned_a_session_process_is_fenced_through_any_ancestor(repo, monkeypatch):
    real = run_record._real_caller_owns_a_run
    begin(94268, repo=repo, session="station-1")
    rec = run_record.load(94268)
    # A pid that is alive, since the process test now reads live records only.
    rec["pid"] = os.getpid()
    run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "child-session")
    monkeypatch.setattr(run_record, "owning_pid", lambda *a, **k: 50)
    monkeypatch.setattr(run_record, "_claude_ancestors", lambda *a, **k: [50])
    assert real() is False
    monkeypatch.setattr(run_record, "_claude_ancestors", lambda *a, **k: [50, os.getpid()])
    assert real() is True


# --- A blocking hands row holds the run short of done. ---

def _to_report(item=94268, repo=None):
    begin(item, repo=repo)
    run_record.set_verdict(item, VERDICT)
    run_record.set_phase(item, "report")


def test_blocking_hands_lists_only_open_rows_whose_blocks_is_not_false(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "check the total")
    run_record.add_hands(94268, "Service", "click Update app", blocks=False)
    run_record.add_hands(94268, "Desktop", "republish")
    run_record.release_hands(94268, "republish")
    assert [entry["task"] for entry in run_record.blocking_hands(94268)] == [
        "check the total"]


@pytest.mark.parametrize("blocks", [None, 0, "false", 1])
def test_a_hand_edited_blocks_that_is_not_exactly_false_still_blocks(repo, blocks):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "check the total")
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["hands"][0]["blocks"] = blocks
    path.write_text(json.dumps(rec), encoding="utf-8")
    assert len(run_record.blocking_hands(94268)) == 1


def test_blocking_hands_reads_an_archive_of_the_same_item_too(repo):
    _to_report(repo=repo)
    run_record.add_hands(94268, "Desktop", "check the total")
    run_record.finish(94268)
    begin(94268, repo=repo)
    assert [entry["task"] for entry in run_record.blocking_hands(94268)] == [
        "check the total"]
    assert run_record.blocking_hands("94268-other") == []


def test_blocking_hands_is_empty_with_no_record_at_all():
    assert run_record.blocking_hands(94268) == []


def test_done_is_refused_while_a_blocking_row_is_open(repo):
    """The run stays at report, moves the item to On Hold and finishes from there, so
    nothing reads as delivered while Jon still has a blocking step to take."""
    _to_report(repo=repo)
    run_record.add_hands(94268, "Desktop", "check the total")
    with pytest.raises(ValueError) as caught:
        run_record.set_phase(94268, "done")
    assert "On Hold" in str(caught.value)
    assert "check the total" in str(caught.value)
    assert run_record.load(94268)["phase"] == "report"
    finished = run_record.finish(94268)
    assert json.loads(finished.read_text(encoding="utf-8"))["phase"] == "report"


def test_done_goes_through_once_the_row_is_released_or_never_blocked(repo):
    _to_report(repo=repo)
    run_record.add_hands(94268, "Service", "click Update app", blocks=False)
    run_record.add_hands(94268, "Desktop", "check the total")
    run_record.release_hands(94268, "check the total")
    assert run_record.set_phase(94268, "done")["phase"] == "done"


def test_a_blocking_row_does_not_hold_any_other_phase(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "check the total")
    run_record.set_phase(94268, "build")
    run_record.set_verdict(94268, VERDICT)
    run_record.set_phase(94268, "report")
    run_record.set_phase(94268, "paused")
    assert run_record.load(94268)["phase"] == "paused"


# --- Repairing a record that started without a measured branch list. ---

def test_refresh_policy_repairs_a_record_that_started_unmeasured(repo, monkeypatch):
    import policy
    begin(94268, repo=repo)
    assert run_record.load(94268)["protected_branches"] is None
    seen = []

    def measured(path, refresh=False):
        seen.append((path, refresh))
        return ["master", "release/2026"]

    monkeypatch.setattr(policy, "protected_branches", measured)
    rec = run_record.refresh_policy(94268)
    assert rec["protected_branches"] == ["master", "release/2026"]
    assert run_record.load(94268)["protected_branches"] == ["master", "release/2026"]
    assert seen == [(str(repo), True)]


def test_refresh_policy_leaves_the_record_alone_when_the_read_fails(repo, monkeypatch):
    import policy

    def unknown(path, refresh=False):
        raise policy.PolicyUnknown("az said no")

    monkeypatch.setattr(policy, "protected_branches", unknown)
    begin(94268, repo=repo)
    with pytest.raises(policy.PolicyUnknown):
        run_record.refresh_policy(94268)
    assert run_record.load(94268)["protected_branches"] is None


def test_refresh_policy_refuses_a_record_with_no_repository_or_a_closed_phase(repo):
    begin(94268, repo=None)
    with pytest.raises(ValueError):
        run_record.refresh_policy(94268)
    begin(94270, repo=repo, session="session-b")
    run_record.set_verdict(94270, VERDICT)
    run_record.set_phase(94270, "done")
    with pytest.raises(ValueError):
        run_record.refresh_policy(94270)


# --- Round two: resume after an orphaning sweep (F1). ---

def test_orphaning_records_the_phase_it_left(repo):
    begin(94268, repo=repo)
    run_record.set_phase(94268, "build")
    run_record.set_phase(94268, "orphaned")
    rec = run_record.load(94268)
    assert rec["phase"] == "orphaned"
    assert rec["orphaned_from"] == "build"


def test_a_clean_session_end_sweep_leaves_the_record_owned_by_its_session(repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    assert run_record.sweep("session-a") == [("94268", "orphaned")]
    assert run_record.find_for(session="session-a")["item"] == "94268"
    assert run_record.find_for(session="session-b") == {}


def test_touch_reopens_an_orphaned_record_at_the_phase_it_left(repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    run_record.sweep("session-a")
    rec = run_record.touch(94268, session="session-a")
    assert rec["phase"] == "build"
    assert "orphaned_from" not in rec
    assert rec["keep_awake"] is True
    assert run_record.is_live(run_record.load(94268))


def test_the_dead_session_sweep_records_the_phase_too(tmp_path, repo):
    wt = worktree_for(tmp_path, 94268)
    begin(94268, repo=repo, session="session-a", worktree=str(wt))
    run_record.set_phase(94268, "build")
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["pid"] = dead.pid
    path.write_text(json.dumps(rec), encoding="utf-8")
    assert run_record.sweep_dead({"session-z"}) == [("94268", "orphaned")]
    assert run_record.load(94268)["orphaned_from"] == "build"
    assert run_record.find_for(session="session-a")["item"] == "94268"
    assert run_record.touch(94268)["phase"] == "build"


def test_an_orphaned_record_with_no_recorded_phase_stays_orphaned_on_touch(repo):
    begin(94268, repo=repo, session="session-a")
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["phase"] = "orphaned"
    path.write_text(json.dumps(rec), encoding="utf-8")
    assert run_record.touch(94268, session="session-a")["phase"] == "orphaned"
    assert run_record.find_for(session="session-a")["item"] == "94268"


@pytest.mark.parametrize("phase", ["done", "paused"])
def test_done_and_paused_release_the_session(repo, phase):
    begin(94268, repo=repo, session="session-a")
    run_record.set_verdict(94268, VERDICT)
    run_record.set_phase(94268, phase)
    assert run_record.find_for(session="session-a") == {}
    assert run_record.open_records() == []


# --- Round two: a stale and a fresh record in one session (F2). ---

def test_the_one_live_record_answers_when_the_cwd_is_in_neither_tree(tmp_path, repo):
    begin(94268, repo=repo, session="session-a",
          worktree=str(worktree_for(tmp_path, 94268)))
    age(94268, run_record.STALE_HOURS + 1)
    begin(94270, repo=repo, session="session-a",
          worktree=str(worktree_for(tmp_path, 94270)))
    elsewhere = tmp_path / "scratch"
    elsewhere.mkdir()
    assert run_record.find_for(session="session-a", cwd=str(elsewhere))["item"] == "94270"
    assert run_record.find_for(session="session-a")["item"] == "94270"
    age(94270, run_record.STALE_HOURS + 1)
    assert run_record.find_for(session="session-a", cwd=str(elsewhere)) == {}


# --- Round two: refresh_policy never shortens the list (F5). ---

def test_refresh_policy_never_shortens_the_list(repo, monkeypatch):
    import policy
    begin(94268, repo=repo, protected_branches=["master", "release/2026"])
    monkeypatch.setattr(policy, "protected_branches", lambda path, refresh=False: [])
    assert run_record.refresh_policy(94268)["protected_branches"] == ["master",
                                                                      "release/2026"]
    monkeypatch.setattr(policy, "protected_branches",
                        lambda path, refresh=False: ["main"])
    assert run_record.refresh_policy(94268)["protected_branches"] == [
        "main", "master", "release/2026"]


# --- Round two: slug-keyed records of the item hold UAT too (F6). ---

def test_blocking_hands_reads_slug_keyed_records_of_a_numbered_item(repo):
    begin("94271-pmweight", repo=repo)
    run_record.add_hands("94271-pmweight", "Service", "Click Update app")
    run_record.set_verdict("94271-pmweight", VERDICT)
    run_record.set_phase("94271-pmweight", "report")
    run_record.finish("94271-pmweight")
    begin("94271-other", repo=None, session="session-b")
    run_record.add_hands("94271-other", "Desktop", "check the total")
    assert sorted(entry["task"] for entry in run_record.blocking_hands(94271)) == [
        "Click Update app", "check the total"]
    assert run_record.blocking_hands(9427) == []
    assert run_record.blocking_hands(942710) == []


def test_a_slug_key_is_not_widened_to_its_longer_neighbours(repo):
    begin("work-paste-fire", repo=None)
    run_record.add_hands("work-paste-fire", "Desktop", "check the total")
    assert run_record.blocking_hands("work-paste") == []


# --- Round two: a key that reads as an item number (F8). ---

@pytest.mark.parametrize("key", ["ab94268", "AB94268", "Ab94268"])
def test_start_refuses_a_key_that_reads_as_an_item_number(repo, key):
    with pytest.raises(ValueError):
        begin(key, repo=repo)
    assert run_record.load_all() == []


def test_start_still_takes_a_number_and_an_ordinary_slug(repo):
    begin(94268, repo=None)
    begin("abacus-94268", repo=None, session="session-b")
    assert sorted(rec["item"] for rec in run_record.load_all()) == ["94268", "abacus-94268"]


# --- Round two: done is read strictly (F11). ---

@pytest.mark.parametrize("done", ["false", "no", 1, "true"])
def test_a_hand_edited_done_that_is_not_exactly_true_still_blocks(repo, done):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "check the total")
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["hands"][0]["done"] = done
    path.write_text(json.dumps(rec), encoding="utf-8")
    assert len(run_record.blocking_hands(94268)) == 1
    result = run_record.release_hands(94268, "check the total")
    assert result["already_done"] is False
    assert run_record.hands(94268)[0]["done"] is True
    assert run_record.blocking_hands(94268) == []



# --- Round three. ---

def test_r7_find_for_prefers_the_live_record_before_the_cwd_test(tmp_path, repo):
    begin(94268, repo=repo, session="session-a")
    run_record.request_classes(94268, ["prod-write"])
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    old = (datetime.now() - timedelta(days=21)).isoformat(timespec="seconds")
    rec.update(phase="orphaned", heartbeat=old, started=old)
    path.write_text(json.dumps(rec), encoding="utf-8")
    begin(94270, repo=repo, session="session-a",
          worktree=str(worktree_for(tmp_path, 94270)))
    for cwd in (str(repo), str(tmp_path)):
        assert run_record.find_for(session="session-a", cwd=cwd)["item"] == "94270"
    assert run_record.needs_stop_block(session="session-a", cwd=str(repo)) is None
    run_record.set_phase(94270, "build")
    assert run_record.needs_stop_block(session="session-a", cwd=str(repo))["item"] == "94270"


def test_r2_refresh_refuses_an_empty_first_read_and_keeps_the_default_branch(repo, monkeypatch):
    import policy
    begin(94268, repo=repo, default_branch="main")
    monkeypatch.setattr(policy, "protected_branches", lambda path, refresh=False: [])
    with pytest.raises(ValueError):
        run_record.refresh_policy(94268)
    assert run_record.load(94268)["protected_branches"] is None
    monkeypatch.setattr(policy, "protected_branches",
                        lambda path, refresh=False: ["release/x"])
    assert run_record.refresh_policy(94268)["protected_branches"] == ["main", "release/x"]


def test_r2_a_stored_list_may_take_an_empty_read_without_losing_anything(repo, monkeypatch):
    import policy
    begin(94268, repo=repo, default_branch="refs/heads/master", protected_branches=[])
    monkeypatch.setattr(policy, "protected_branches", lambda path, refresh=False: [])
    assert run_record.refresh_policy(94268)["protected_branches"] == ["master"]


def _dead_pid():
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    return gone.pid


def test_r3_touch_from_a_new_session_takes_over_a_dead_run(repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["pid"] = _dead_pid()
    path.write_text(json.dumps(rec), encoding="utf-8")
    run_record.MARKER_DIR.mkdir(parents=True, exist_ok=True)
    (run_record.MARKER_DIR / "94268-prod-write-session-a.json").write_text(
        json.dumps({"item": "94268", "class": "prod-write", "session": "session-a"}),
        encoding="utf-8")
    rec = run_record.touch(94268, session="session-b")
    assert rec["session"] == "session-b"
    assert run_record.markers_for(94268) == []
    assert run_record.find_for(session="session-b")["item"] == "94268"
    assert run_record.find_for(session="session-a") == {}


def test_r3_touch_takes_the_session_from_the_environment(repo, monkeypatch):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    run_record.sweep("session-a")
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["pid"] = _dead_pid()
    path.write_text(json.dumps(rec), encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "session-c")
    rec = run_record.touch(94268)
    assert (rec["phase"], rec["session"]) == ("build", "session-c")


def test_r3_touch_refuses_to_take_a_run_whose_session_process_is_alive(repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    run_record.sweep("session-a")
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["pid"] = os.getpid()
    path.write_text(json.dumps(rec), encoding="utf-8")
    with pytest.raises(ValueError):
        run_record.touch(94268, session="session-b")
    assert run_record.load(94268)["session"] == "session-a"
    assert run_record.touch(94268, session="session-a")["phase"] == "build"


def test_r3_a_plain_touch_of_a_live_run_leaves_its_session_alone(repo):
    begin(94268, repo=repo, session="session-a")
    assert run_record.touch(94268, session="session-b")["session"] == "session-a"


def test_r9_caller_owns_a_run_reads_the_pid_of_live_records_only(repo, monkeypatch):
    real = run_record._real_caller_owns_a_run
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    run_record.sweep("session-a")
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["pid"] = pid = os.getpid()
    path.write_text(json.dumps(rec), encoding="utf-8")
    monkeypatch.setattr(run_record, "owning_pid", lambda *a, **k: pid)
    monkeypatch.setattr(run_record, "_claude_ancestors", lambda *a, **k: [])
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "desk-x")
    assert real() is False
    assert run_record.unfinished_sessions() == set()


def test_r13_sweep_dead_reports_an_orphaned_record_once(repo):
    begin(94268, repo=repo, session="session-a")
    run_record.set_phase(94268, "build")
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["pid"] = _dead_pid()
    path.write_text(json.dumps(rec), encoding="utf-8")
    assert run_record.sweep_dead({"session-z"}) == [("94268", "orphaned")]
    assert run_record.sweep_dead({"session-z"}) == []
    assert run_record.sweep_dead({"session-z"}) == []



# --- Round four. ---

def test_d8_with_nothing_live_an_orphaned_leftover_loses_to_the_run(tmp_path, repo):
    wt = worktree_for(tmp_path, 94050)
    begin(94050, repo=repo, session="session-a", worktree=str(wt))
    run_record.set_phase(94050, "build")
    begin(94271, repo=repo, session="session-a")
    for item, fields in ((94050, {"pid": _dead_pid()}),
                         (94271, {"phase": "orphaned", "heartbeat": "2026-09-01T00:00:00",
                                  "started": "2026-09-01T00:00:00"})):
        path = run_record.record_path(item)
        rec = json.loads(path.read_text(encoding="utf-8"))
        rec.update(fields)
        path.write_text(json.dumps(rec), encoding="utf-8")
    for cwd in (str(repo), str(tmp_path)):
        assert run_record.find_for(session="session-a", cwd=cwd)["item"] == "94050"


def test_d10_touch_from_the_same_session_process_takes_over_after_a_clear(repo, monkeypatch):
    begin(94268, repo=repo, session="session-old")
    run_record.set_phase(94268, "build")
    run_record.sweep("session-old")
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["pid"] = os.getpid()
    path.write_text(json.dumps(rec), encoding="utf-8")
    monkeypatch.setattr(run_record, "owning_pid", lambda *a, **k: os.getpid())
    rec = run_record.touch(94268, session="session-new")
    assert (rec["phase"], rec["session"]) == ("build", "session-new")


def test_d10_another_live_session_process_still_cannot_take_it(repo, monkeypatch):
    begin(94268, repo=repo, session="session-old")
    run_record.set_phase(94268, "build")
    run_record.sweep("session-old")
    path = run_record.record_path(94268)
    rec = json.loads(path.read_text(encoding="utf-8"))
    rec["pid"] = os.getpid()
    path.write_text(json.dumps(rec), encoding="utf-8")
    monkeypatch.setattr(run_record, "owning_pid", lambda *a, **k: 424242)
    with pytest.raises(ValueError):
        run_record.touch(94268, session="session-new")


# --- Issue 26: one row open in several records of the item. ---

INSTALL = "Install /checkswap: py -X utf8 csinstall.py --dry-run, then without it"


def _copies(item, repo, rows):
    """One archive of the item per row, each holding that row alone, oldest first."""
    paths = []
    for row in rows:
        path = archive(item, repo)
        _set_hands(path, [row])
        paths.append(path)
    return paths


def _install_row(since, precondition, **extra):
    """The checkswap install row as add_hands stores it, its check normalised."""
    fields = {"blocks": False, "check": run_record.check_shape(GOOD_PATH),
              "since": since, "precondition": precondition}
    fields.update(extra)
    return _row(task=INSTALL, **fields)


def test_release_all_clears_every_identical_open_copy_across_archives(repo):
    paths = _copies("checkswap", repo, [
        _install_row("2026-12-02", "main tree pulled to 8a37176d"),
        _install_row("2026-12-02", "main tree pulled to 0935172b"),
        _install_row("2026-12-02", "main tree pulled to 1b2c3d4e"),
        _install_row("2026-12-03", "main tree pulled to 5f6a7b8c")])
    result = run_record.release_hands_all("checkswap", INSTALL, how="check",
                                          note="check passed", on="2026-12-10")
    assert result["already_done"] is False
    assert sorted(one["path"] for one in result["released"]) == sorted(
        str(path) for path in paths)
    for path in paths:
        entry = _hands_at(path)[0]
        assert entry["done"] is True
        assert (entry["done_how"], entry["done_on"], entry["done_note"]) == (
            "check", "2026-12-10", "check passed")
    assert run_record.live_records() == []


def test_release_all_by_name_writes_done_alone(repo):
    paths = _copies(94268, repo, [_row(since="2026-10-01"), _row(since="2026-10-05",
                                                                 reasked="2026-10-20")])
    result = run_record.release_hands_all(94268, "republish RPM and CV")
    assert len(result["released"]) == 2
    for path in paths:
        entry = _hands_at(path)[0]
        assert entry["done"] is True and "done_how" not in entry


@pytest.mark.parametrize("field, value", [("blocks", True), ("where", "Service"),
                                          ("check", GOOD_TEXT), ("check", "card reads")])
def test_release_all_refuses_copies_that_are_not_one_row(repo, field, value):
    paths = _copies(94268, repo, [_install_row("2026-12-02", None),
                                  _install_row("2026-12-03", None, **{field: value})])
    before = [path.read_bytes() for path in paths]
    with pytest.raises(ValueError) as caught:
        run_record.release_hands_all(94268, INSTALL)
    assert "differ in %s" % field in str(caught.value)
    assert [path.read_bytes() for path in paths] == before


def test_release_all_refuses_everything_when_one_copy_breaks_a_writer_rule(repo):
    paths = _copies(94268, repo, [_row(blocks=False, reasked="2026-10-01"),
                                  _row(blocks=False, since="2026-10-02")])
    before = [path.read_bytes() for path in paths]
    with pytest.raises(ValueError) as caught:
        run_record.release_hands_all(94268, "republish RPM and CV", how="dropped",
                                     note="dropped")
    assert "never re-asked" in str(caught.value)
    assert [path.read_bytes() for path in paths] == before


def test_release_all_pairs_expect_with_each_copy_or_writes_nothing(repo):
    rows = [_install_row("2026-12-02", "a"), _install_row("2026-12-03", "b")]
    paths = _copies(94268, repo, rows)
    before = [path.read_bytes() for path in paths]
    read = [{field: row.get(field) for field in ("where", "blocks", "check",
                                                  "precondition", "since", "reasked")}
            for row in rows]
    for expect in ([read[0]], [read[0], read[0]], [read[0], dict(read[1], since="2026-12-04")],
                   read + [read[0]], {"blocks": False}, [None, None]):
        with pytest.raises(ValueError):
            run_record.release_hands_all(94268, INSTALL, how="check", note="n",
                                         expect=expect)
        assert [path.read_bytes() for path in paths] == before
    result = run_record.release_hands_all(94268, INSTALL, how="check", note="n",
                                          expect=list(reversed(read)))
    assert len(result["released"]) == 2


def test_release_all_with_every_copy_done_says_so_and_writes_nothing(repo):
    paths = _copies(94268, repo, [_row(done=True), _row(done=True)])
    before = [path.read_bytes() for path in paths]
    result = run_record.release_hands_all(94268, "republish RPM and CV")
    assert result["already_done"] is True and result["released"] == []
    assert [path.read_bytes() for path in paths] == before


def test_release_all_refuses_a_task_no_record_carries(repo):
    _copies(94268, repo, [_row()])
    with pytest.raises(ValueError) as caught:
        run_record.release_hands_all(94268, "click Update app")
    assert "republish RPM and CV" in str(caught.value)


def test_release_all_still_refuses_two_copies_in_one_file(repo):
    paths = _copies(94268, repo, [_row()])
    _set_hands(paths[0], [_row(), _row(since="2026-10-09")])
    before = paths[0].read_bytes()
    with pytest.raises(ValueError) as caught:
        run_record.release_hands_all(94268, "republish RPM and CV")
    assert "2 hands items" in str(caught.value)
    assert paths[0].read_bytes() == before


def test_release_all_never_reaches_a_longer_keys_archive(repo):
    mine = _copies("94271", repo, [_row(), _row()])
    theirs = _copies("94271-pmweight", repo, [_row()])
    theirs_before = theirs[0].read_bytes()
    result = run_record.release_hands_all("94271", "republish RPM and CV")
    assert len(result["released"]) == 2
    assert all(_hands_at(path)[0]["done"] is True for path in mine)
    assert theirs[0].read_bytes() == theirs_before


def test_add_hands_skips_a_row_already_open_on_an_earlier_record(repo):
    older = _copies("checkswap", repo, [_install_row("2026-12-02", "pulled to 8a37176d")])
    begin("checkswap", repo=repo)
    run_record.add_hands("checkswap", "Desktop", INSTALL, blocks=False, check=GOOD_PATH,
                         precondition="pulled to 0935172b")
    assert run_record.hands("checkswap") == []
    assert _hands_at(older[0])[0]["done"] is False


def test_add_hands_skips_a_repeat_on_the_same_live_record(repo):
    begin(94268, repo=repo)
    run_record.add_hands(94268, "Desktop", "republish RPM and CV", precondition="a")
    run_record.add_hands(94268, "Desktop", "republish RPM and CV", precondition="b")
    assert len(run_record.hands(94268)) == 1


@pytest.mark.parametrize("change", [{"blocks": True}, {"where": "Service"},
                                    {"check": GOOD_TEXT}])
def test_add_hands_still_adds_a_copy_that_asks_for_something_else(repo, change):
    _copies("checkswap", repo, [_install_row("2026-12-02", None)])
    begin("checkswap", repo=repo)
    fields = {"where": "Desktop", "blocks": False, "check": GOOD_PATH}
    fields.update(change)
    run_record.add_hands("checkswap", fields["where"], INSTALL, blocks=fields["blocks"],
                         check=fields["check"])
    assert len(run_record.hands("checkswap")) == 1


def test_add_hands_adds_again_once_the_earlier_copy_is_done(repo):
    _copies("checkswap", repo, [_install_row("2026-12-02", None, done=True)])
    begin("checkswap", repo=repo)
    run_record.add_hands("checkswap", "Desktop", INSTALL, blocks=False, check=GOOD_PATH)
    assert len(run_record.hands("checkswap")) == 1


def test_add_hands_ignores_an_open_copy_on_another_items_archive(repo):
    _copies("94271-pmweight", repo, [_row()])
    begin("94271", repo=repo)
    run_record.add_hands("94271", "Desktop", "republish RPM and CV")
    assert len(run_record.hands("94271")) == 1


def test_release_all_refuses_a_mismatched_expect_quickly_for_many_copies(repo):
    import time
    row = _install_row("2026-12-02", "same")
    paths = _copies(94268, repo, [row] * 12)
    read = {field: row.get(field) for field in ("where", "blocks", "check",
                                                "precondition", "since", "reasked")}
    started = time.monotonic()
    with pytest.raises(ValueError):
        run_record.release_hands_all(94268, INSTALL, how="check", note="n",
                                     expect=[read] * 11 + [dict(read, since="1999-01-01")])
    assert time.monotonic() - started < 2
    assert all(_hands_at(path)[0]["done"] is False for path in paths)


def test_release_all_reaches_an_archive_stamped_without_microseconds(repo):
    newer = _copies(94268, repo, [_row()])[0]
    older = run_record.FINISHED_DIR / "finished-94268-20260901-000000.json"
    older.write_text(json.dumps({"item": "94268", "phase": "done",
                                 "hands": [_row(since="2026-09-01")]}), encoding="utf-8")
    assert run_record.record_files(94268)[-1] == older
    result = run_record.release_hands_all(94268, "republish RPM and CV")
    assert len(result["released"]) == 2
    assert _hands_at(older)[0]["done"] is True and _hands_at(newer)[0]["done"] is True


def test_add_hands_skips_when_the_earlier_copy_stored_its_check_unnormalised(repo):
    _copies("checkswap", repo, [_install_row("2026-12-02", None, check=dict(GOOD_PATH))])
    begin("checkswap", repo=repo)
    run_record.add_hands("checkswap", "Desktop", INSTALL, blocks=False, check=GOOD_PATH)
    assert run_record.hands("checkswap") == []


def test_release_all_with_expect_on_copies_all_done_still_holds_the_caller_to_it(repo):
    _copies(94268, repo, [_row(done=True), _row(done=True)])
    with pytest.raises(ValueError):
        run_record.release_hands_all(94268, "republish RPM and CV",
                                     expect=[{"where": "Service"}])


def test_release_all_says_how_many_it_closed_when_a_write_fails_part_way(repo, monkeypatch):
    paths = _copies(94268, repo, [_row(), _row(), _row()])
    real = run_record._write_at
    calls = []

    def held_open_on_the_second(path, rec):
        calls.append(path)
        if len(calls) == 2:
            raise PermissionError("held open")
        return real(path, rec)
    monkeypatch.setattr(run_record, "_write_at", held_open_on_the_second)
    with pytest.raises(RuntimeError) as caught:
        run_record.release_hands_all(94268, "republish RPM and CV")
    assert "closed 1 of the 3 open copies" in str(caught.value)
    assert sum(_hands_at(path)[0]["done"] is True for path in paths) == 1


def test_release_all_never_writes_over_a_record_that_changed_after_it_was_read(repo,
                                                                               monkeypatch):
    first, second = _copies(94268, repo, [_row(), _row()])
    real = run_record._write_at

    def another_session_appends(path, rec):
        result = real(path, rec)
        data = json.loads(first.read_text(encoding="utf-8"))
        data["hands"].append(_row(task="click Update app"))
        first.write_text(json.dumps(data), encoding="utf-8")
        return result
    monkeypatch.setattr(run_record, "_write_at", another_session_appends)
    with pytest.raises(RuntimeError) as caught:
        run_record.release_hands_all(94268, "republish RPM and CV")
    assert "changed after it was read" in str(caught.value)
    assert [entry["task"] for entry in _hands_at(first)] == ["republish RPM and CV",
                                                             "click Update app"]
    assert _hands_at(first)[0]["done"] is False
    assert _hands_at(second)[0]["done"] is True
