"""Tests for the production gate.

The cases that matter most here are the ones that came from the 2026-09-02 outage: a
run in one repository must not gate a call in another or in another session, an
ordinary read that discards its stderr must not be denied, and a push must be decided
on the destination branch's measured policy rather than on whether any run exists.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import preprod_store

import action_class
import run_record
from hooks import gate_production as gate

POWERBI = r"C:\Git\PowerBI"
CORNERSTONE = r"C:\Git\Cornerstone-Platform"
WORKTREE = r"C:\Git\.worktrees\PowerBI-ab-94268"

PAYLOAD = {
    "session_id": "sess-1",
    "cwd": POWERBI,
    "tool_name": "Bash",
    "tool_input": {"command": "az deployment group create -g rg -f main.bicep"},
}


class GateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.real = (action_class.MARKER_STORE, action_class.TOOLING_ROOTS,
                     action_class.SETTINGS_FILE, run_record.RECORD_DIR,
                     run_record.RUNS_DIR, run_record.FINISHED_DIR, gate.MARKER_DIR,
                     run_record.MARKER_DIR)

        run_record.RECORD_DIR = self.tmp / "state"
        run_record.RUNS_DIR = run_record.RECORD_DIR / "runs"
        run_record.FINISHED_DIR = run_record.RECORD_DIR / "finished"
        run_record.RUNS_DIR.mkdir(parents=True)

        run_record.MARKER_DIR = run_record.RECORD_DIR / "markers"
        gate.MARKER_DIR = run_record.RECORD_DIR / "markers"
        gate.MARKER_DIR.mkdir(parents=True)
        action_class.MARKER_STORE = run_record.RECORD_DIR

        self.tooling = self.tmp / "tooling" / "work"
        self.tooling.mkdir(parents=True)
        self.settings = self.tmp / "settings.json"
        self.settings.write_text("{}", encoding="utf-8")
        action_class.TOOLING_ROOTS = (self.tooling,)
        action_class.SETTINGS_FILE = self.settings

    def tearDown(self):
        (action_class.MARKER_STORE, action_class.TOOLING_ROOTS,
         action_class.SETTINGS_FILE, run_record.RECORD_DIR, run_record.RUNS_DIR,
         run_record.FINISHED_DIR, gate.MARKER_DIR,
         run_record.MARKER_DIR) = self.real
        shutil.rmtree(self.tmp, ignore_errors=True)

    def a_run(self, item=94268, repo=POWERBI, session="sess-1", protected=None,
              worktree=None, default_branch="master"):
        return run_record.start(item, "Axis Code", "fix", repo, session,
                                protected_branches=protected, worktree=worktree,
                                default_branch=default_branch)

    def marker(self, item, klass, session):
        (gate.MARKER_DIR / ("%s-%s-%s.json" % (item, klass, session))).write_text(
            "{}", encoding="utf-8")


class TestApproval(GateCase):
    def test_gated_call_denied_without_marker(self):
        self.a_run()
        code, msg = gate.decide(dict(PAYLOAD))
        self.assertEqual(code, 2)
        self.assertIn("approve", msg)

    def test_gated_call_allowed_with_marker(self):
        # In the run's own worktree, because a record holding an approval is no longer
        # allowed to answer for the main checkout: the marker would then be spent by
        # whatever Jon typed there.
        self.a_run(worktree=WORKTREE)
        self.marker(94268, "azure-mutate", "sess-1")
        self.assertEqual(gate.decide(dict(PAYLOAD, cwd=WORKTREE))[0], 0)

    def test_a_marker_naming_another_item_does_not_count(self):
        """The grant read the filename and the clearing reads the body, so a marker
        whose body named a different item was spendable, survived finish, and was
        invisible to the check that asks whether a record holds an approval."""
        self.a_run(worktree=WORKTREE)
        (gate.MARKER_DIR / "94268-azure-mutate-sess-1.json").write_text(
            json.dumps({"item": "94269", "class": "azure-mutate",
                        "session": "sess-1"}), encoding="utf-8")
        code, msg = gate.decide(dict(PAYLOAD, cwd=WORKTREE))
        self.assertEqual(code, 2)

    def test_marker_from_another_session_does_not_count(self):
        self.a_run()
        self.marker(94268, "azure-mutate", "other")
        self.assertEqual(gate.decide(dict(PAYLOAD))[0], 2)

    def test_marker_for_another_class_does_not_count(self):
        self.a_run()
        self.marker(94268, "grant", "sess-1")
        self.assertEqual(gate.decide(dict(PAYLOAD))[0], 2)

    def test_ungated_read_passes(self):
        self.a_run()
        payload = dict(PAYLOAD, tool_input={"command": "az boards work-item show --id 1"})
        self.assertEqual(gate.decide(payload)[0], 0)

    def test_no_run_means_no_gate(self):
        self.assertEqual(gate.decide(dict(PAYLOAD))[0], 0)

    def test_a_build_record_with_no_worktree_denies_rather_than_answering(self):
        """A record older than the worktree rule, or one edited by hand, can still sit
        at build with no worktree. tree() then widens to the main checkout, so the call
        this gate is deciding may be Jon's rather than the run's. Deny and say so."""
        self.a_run()
        rec = run_record.load(94268)
        rec["phase"] = "build"
        run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
        code, msg = gate.decide(dict(PAYLOAD))
        self.assertEqual(code, 2)
        self.assertIn("worktree", msg)

    def test_corrupt_record_denies_a_gated_class(self):
        (run_record.RUNS_DIR / "94268.json").write_text("{not json", encoding="utf-8")
        code, msg = gate.decide(dict(PAYLOAD))
        self.assertEqual(code, 2)
        self.assertIn("does not parse", msg)


class TestScoping(GateCase):
    """The outage. A run must reach its own session and its own repository, nothing else."""

    def test_another_session_in_another_repo_is_untouched(self):
        self.a_run(repo=POWERBI, session="sess-1")
        payload = dict(PAYLOAD, session_id="sess-2", cwd=CORNERSTONE)
        self.assertEqual(gate.decide(payload)[0], 0)

    def test_the_session_owns_its_calls_wherever_it_stands(self):
        # Changed with find_for, which now matches a live record by session whatever the
        # cwd. A run's command from the scratchpad or another checkout is gated like one
        # from its tree, since answering it with nothing let a run do from there what it
        # could not do inside.
        self.a_run(repo=POWERBI, session="sess-1")
        for cwd in (CORNERSTONE, POWERBI, r"C:\Users\x\scratchpad"):
            code, msg = gate.decide(dict(PAYLOAD, cwd=cwd))
            self.assertEqual(code, 2, cwd)
            self.assertIn("94268", msg)
        self.assertEqual(gate.decide(dict(PAYLOAD, session_id="someone-else",
                                          cwd=CORNERSTONE))[0], 0)

    def test_a_call_inside_the_run_repo_matches_without_the_session(self):
        self.a_run(repo=POWERBI, session="sess-x", worktree=WORKTREE)
        payload = dict(PAYLOAD, session_id="a-subagent", cwd=WORKTREE + r"\_Tooling")
        self.assertEqual(gate.decide(payload)[0], 2)

    def test_a_build_record_with_no_worktree_denies_its_own_session_only(self):
        self.a_run(repo=POWERBI, session="sess-1")
        run_record.set_phase(94268, "build")
        other = dict(PAYLOAD, session_id="a-subagent", cwd=POWERBI + r"\_Tooling")
        self.assertEqual(gate.decide(other)[0], 0)
        self.assertEqual(gate.decide(dict(PAYLOAD))[0], 2)

    def test_two_runs_in_two_repos_gate_only_their_own(self):
        self.a_run(item=94268, repo=POWERBI, session="sess-1")
        self.a_run(item=94270, repo=CORNERSTONE, session="sess-2")
        first = gate.decide(dict(PAYLOAD))
        second = gate.decide(dict(PAYLOAD, session_id="sess-2", cwd=CORNERSTONE))
        self.assertIn("94268", first[1])
        self.assertIn("94270", second[1])

    def test_a_paused_run_gates_nothing(self):
        self.a_run()
        run_record.set_phase(94268, "paused")
        self.assertEqual(gate.decide(dict(PAYLOAD))[0], 0)


class TestPush(GateCase):
    def test_unprotected_default_branch_is_the_runs_to_push(self):
        self.a_run(protected=[])
        payload = dict(PAYLOAD, tool_input={"command": "git push origin master"})
        self.assertEqual(gate.decide(payload)[0], 0)

    def test_protected_branch_is_refused_with_no_approval_path(self):
        self.a_run(protected=["master"], worktree=WORKTREE)
        self.marker(94268, "default-branch-push", "sess-1")
        payload = dict(PAYLOAD, cwd=WORKTREE,
                       tool_input={"command": "git push origin master"})
        code, msg = gate.decide(payload)
        self.assertEqual(code, 2)
        self.assertIn("pull request", msg)

    def test_unmeasured_policy_refuses_rather_than_assuming_open(self):
        self.a_run(protected=None)
        payload = dict(PAYLOAD, tool_input={"command": "git push origin master"})
        code, msg = gate.decide(payload)
        self.assertEqual(code, 2)
        self.assertIn("refresh_policy", msg)

    def test_unmeasured_policy_lets_a_feature_branch_push_through(self):
        """PolicyUnknown at start used to refuse every push for the record's life, the
        run's own feature branch and the pull request route included."""
        self.a_run(protected=None)
        for command in ("git push origin ab/94268-x", "git push -u origin US94268-AddThing",
                        "git push origin HEAD:refs/heads/ab/94268-x"):
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 0, (command, msg))

    def test_unmeasured_policy_refuses_a_branch_not_named_for_the_run(self):
        """A prefix-scoped policy such as release/* raises PolicyUnknown at start, so with
        no list only a branch carrying the run's own key may go."""
        self.a_run(protected=None)
        for command in ("git push origin release/2026", "git push origin feature/x",
                        "git push origin ab/942680-x", "git push origin ab/194268-x"):
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)
            self.assertIn("94268", msg)

    def test_unmeasured_policy_allows_a_slug_keyed_runs_own_branch(self):
        self.a_run(item="hands-rows", protected=None, worktree=WORKTREE)
        payload = dict(PAYLOAD, cwd=WORKTREE)
        ok = dict(payload, tool_input={"command": "git push origin tooling/hands-rows"})
        self.assertEqual(gate.decide(ok)[0], 0)
        wider = dict(payload, tool_input={"command": "git push origin tooling/hands-rows-x"})
        self.assertEqual(gate.decide(wider)[0], 0)
        other = dict(payload, tool_input={"command": "git push origin tooling/hands"})
        self.assertEqual(gate.decide(other)[0], 2)

    def test_unmeasured_policy_still_refuses_a_push_naming_the_default_branch(self):
        self.a_run(protected=None)
        for command in ("git push origin master", "git push origin ab/94268-x master",
                        "git push origin HEAD:refs/heads/MASTER"):
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)

    def test_unmeasured_policy_with_no_known_default_branch_refuses_every_push(self):
        self.a_run(protected=None, default_branch=None)
        with mock.patch("policy.default_branch", return_value=None):
            for branch in ("ab/94268-x", "master", "main"):
                payload = dict(PAYLOAD, tool_input={"command": "git push origin " + branch})
                self.assertEqual(gate.decide(payload)[0], 2, branch)

    def test_a_stored_default_branch_with_a_remote_prefix_is_read_as_the_branch(self):
        for stored in ("origin/master", "refs/heads/master", "refs/remotes/origin/master"):
            self.a_run(protected=None, default_branch=stored)
            payload = dict(PAYLOAD, tool_input={"command": "git push origin master"})
            code, msg = gate.decide(payload)
            self.assertEqual(code, 2, stored)
            self.assertIn("default branch master", msg, stored)
            run_record.record_path(94268).unlink()


class TestPushParsing(GateCase):
    """Anything the shell expands, or an option value read as the remote, fails closed,
    on a measured list as well as an unmeasured one."""

    EXPANDED = ("b=master; git push origin $b", "git push origin $(echo master)",
                "git push origin `echo master`", "git push origin mas\\ter",
                "git push origin {master,x}", "git push origin ma*er",
                "git push origin mast?r", "git push origin ${B}")

    def test_an_expanded_destination_is_refused_measured_or_not(self):
        for protected in (["master"], None):
            self.a_run(protected=protected)
            for command in self.EXPANDED:
                code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
                self.assertEqual(code, 2, (protected, command))
            run_record.record_path(94268).unlink()

    def test_a_push_option_value_is_not_read_as_the_remote(self):
        self.a_run(protected=["master"])
        for command in ("git push -o ci.skip origin", "git push --push-option ci.skip origin",
                        "git push --receive-pack x origin", "git push --exec x origin"):
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)
            self.assertIn("which branch", msg)
        ok = "git push -o ci.skip origin ab/94268-x"
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": ok}))[0], 0)

    def test_a_backslash_elsewhere_in_the_command_is_not_held_against_the_push(self):
        self.a_run(protected=["master"])
        command = r"cd C:\Git\PowerBI && git push origin ab/94268-x"
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 0)

    def test_push_destinations_reads_repo_as_the_remote(self):
        self.assertEqual(action_class.push_destinations("git push --repo origin master"),
                         ["master"])
        self.assertEqual(action_class.push_destinations("git push --repo=origin ab/1-x"),
                         ["ab/1-x"])
        self.assertEqual(action_class.push_destinations("git push origin $b"), [None])


class TestRemoteRewrites(GateCase):
    """refresh_policy measures the record's origin, so a run may not repoint it."""

    REWRITES = ("git remote set-url origin https://example.invalid/x",
                "git -C C:/Git/PowerBI remote set-url origin https://example.invalid/x",
                "git remote add evil https://example.invalid/x",
                "git remote rename origin old",
                "git remote remove origin",
                "git config remote.origin.url https://example.invalid/x",
                "git -C C:/Git/PowerBI config remote.origin.pushurl https://example.invalid/x",
                "git config --replace-all remote.origin.url https://example.invalid/x")
    READS = ("git remote -v", "git remote get-url origin",
             "git config --get remote.origin.url", "git config --list",
             "git config -l")

    def test_a_run_may_not_repoint_a_remote(self):
        self.a_run(protected=["master"])
        for command in self.REWRITES:
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)
            self.assertIn("remote", msg)
        for command in self.READS:
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 0, (command, msg))

    def test_jon_with_no_run_may(self):
        for command in self.REWRITES:
            self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0],
                             0, command)


class TestStoredDefaultBranch(GateCase):
    """_push_decision reads the default branch start stored, and asks git only for a
    record written before the field was read."""

    def push(self, branch):
        return gate.decide(dict(PAYLOAD, tool_input={"command": "git push origin %s" % branch}))

    def test_the_stored_default_branch_is_read_rather_than_asking_git(self):
        self.a_run(protected=None, default_branch="main")
        with mock.patch("policy.default_branch",
                        side_effect=AssertionError("git was asked")) as asked:
            code, msg = self.push("main")
            self.assertEqual(code, 2)
            self.assertIn("default branch main", msg)
            self.assertEqual(self.push("ab/94268-x")[0], 0)
        asked.assert_not_called()

    def test_a_record_with_no_stored_default_branch_falls_back_to_git(self):
        self.a_run(protected=None)
        rec = run_record.load(94268)
        del rec["default_branch"]
        run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
        with mock.patch("policy.default_branch", return_value="master") as asked:
            self.assertEqual(self.push("master")[0], 2)
            self.assertEqual(self.push("ab/94268-x")[0], 0)
        self.assertEqual(asked.call_args[0][0], POWERBI)

    def test_a_refreshed_list_repairs_an_unmeasured_record(self):
        self.a_run(protected=None)
        with mock.patch("policy.protected_branches", return_value=["master"]):
            run_record.refresh_policy(94268)
        code, msg = self.push("master")
        self.assertEqual(code, 2)
        self.assertIn("pull request", msg)
        self.assertEqual(self.push("ab/94268-x")[0], 0)


class TestStaleOwnership(GateCase):
    """A run's own session owns its unfinished record however old its heartbeat is.

    Measured on 2026-10-22: with a build record holding requested azure-mutate and no
    marker, a call from its own session and worktree was denied while the record was
    fresh and allowed once the heartbeat was five hours old or the pid was dead, which is
    every resumed session. Liveness now decides only what the sweep does.
    """

    def build_run(self):
        self.a_run(worktree=WORKTREE)
        run_record.request_classes(94268, ["azure-mutate"])
        run_record.set_phase(94268, "build")

    def edit(self, item=94268, **fields):
        rec = run_record.load(item)
        rec.update(fields)
        run_record.record_path(item).write_text(json.dumps(rec), encoding="utf-8")

    def age(self, hours, item=94268):
        old = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")
        self.edit(item, heartbeat=old, started=old)

    def dead_pid(self):
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        return gone.pid

    def test_a_fresh_record_denies_an_unapproved_call(self):
        self.build_run()
        self.assertEqual(gate.decide(dict(PAYLOAD, cwd=WORKTREE))[0], 2)

    def test_a_stale_heartbeat_does_not_ungate_the_runs_own_session(self):
        self.build_run()
        self.age(5)
        self.assertFalse(run_record.is_live(run_record.load(94268)))
        code, msg = gate.decide(dict(PAYLOAD, cwd=WORKTREE))
        self.assertEqual(code, 2)
        self.assertIn("needs approval", msg)

    def test_a_dead_session_process_does_not_ungate_the_runs_own_session(self):
        self.build_run()
        self.edit(pid=self.dead_pid())
        self.assertFalse(run_record.is_live(run_record.load(94268)))
        code, msg = gate.decide(dict(PAYLOAD, cwd=WORKTREE))
        self.assertEqual(code, 2)
        self.assertIn("needs approval", msg)

    def test_a_stale_run_is_still_gated_from_the_scratchpad(self):
        self.build_run()
        self.age(5)
        self.assertEqual(gate.decide(dict(PAYLOAD, cwd=r"C:\Users\x\scratchpad"))[0], 2)

    def test_a_marker_still_opens_the_stale_runs_call(self):
        self.build_run()
        self.age(5)
        self.marker(94268, "azure-mutate", "sess-1")
        self.assertEqual(gate.decide(dict(PAYLOAD, cwd=WORKTREE))[0], 0)

    def test_another_session_in_a_stale_runs_tree_is_not_claimed(self):
        """Only the session match ignores liveness. A stale run's tree reads as free to
        other sessions, the way start and set_worktree already treat it."""
        self.build_run()
        self.age(5)
        self.assertEqual(gate.decide(dict(PAYLOAD, session_id="sess-9",
                                          cwd=WORKTREE))[0], 0)

    def test_a_done_or_paused_record_owns_nothing(self):
        self.build_run()
        self.age(5)
        for phase in ("done", "paused"):
            self.edit(phase=phase)
            self.assertEqual(gate.decide(dict(PAYLOAD, cwd=WORKTREE))[0], 0, phase)

    def test_a_record_orphaned_by_a_clean_session_end_still_gates_its_session(self):
        """sweep orphans a fresh build record at a clean session end, and a resumed session
        carries the same id, so the orphaned record still answers for it."""
        self.build_run()
        self.assertEqual(run_record.sweep("sess-1"), [("94268", "orphaned")])
        for command in ("az deployment group create -g rg -f main.bicep",
                        'sqlcmd -S prddb09.sevencorners.net -Q "DELETE FROM dbo.T"'):
            code, msg = gate.decide(dict(PAYLOAD, cwd=WORKTREE,
                                         tool_input={"command": command}))
            self.assertEqual(code, 2, command)
        self.assertEqual(run_record.touch(94268, session="sess-1")["phase"], "build")
        self.assertEqual(gate.decide(dict(PAYLOAD, cwd=WORKTREE))[0], 2)

    def test_an_orphaned_spec_record_does_not_deadlock_its_own_touch(self):
        """An orphaned record with no worktree is judged by the phase it left, so the
        resume call that reopens it is not itself denied."""
        self.a_run()
        run_record.request_classes(94268, ["azure-mutate"])
        run_record.sweep("sess-1")
        self.assertEqual(run_record.load(94268)["phase"], "orphaned")
        touch = ("WORK_STATE_REAL=1 py -c \"import sys; sys.path.insert(0, "
                 "'C:/Users/jon.eberly/.claude/hooks/work'); import run_record; "
                 "run_record.touch('94268')\"")
        code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": touch}))
        self.assertEqual(code, 0, msg)
        self.assertEqual(gate.decide(dict(PAYLOAD))[0], 2)

    def test_a_stale_and_a_fresh_record_keep_the_fences_up_outside_both_trees(self):
        """With a stale leftover beside a fresh run in one session, a call from the
        scratchpad matched neither, and the tooling, settings and store-writer fences
        all sat behind a matched record."""
        self.build_run()
        self.age(5)
        self.a_run(item=94270, repo=CORNERSTONE, worktree=r"C:\Git\.worktrees\cs-ab-94270")
        scratch = r"C:\Users\x\scratchpad"
        write = {"session_id": "sess-1", "cwd": scratch, "tool_name": "Write",
                 "tool_input": {"file_path": str(self.tooling / "run_record.py")}}
        self.assertEqual(gate.decide(write)[0], 2)
        settings = dict(write, tool_input={"file_path": str(self.settings)})
        self.assertEqual(gate.decide(settings)[0], 2)
        for command in ("py -c \"import run_record; run_record.bind_by(1, 'c', 's')\"",
                        "echo x > %s" % (self.tooling / "run_record.py")):
            code, _ = gate.decide(dict(PAYLOAD, cwd=scratch, tool_input={"command": command}))
            self.assertEqual(code, 2, command)
        code, msg = gate.decide(dict(PAYLOAD, cwd=scratch))
        self.assertEqual(code, 2)
        self.assertIn("94270", msg)

    def test_two_stale_runs_keep_the_fences_up_outside_both_trees(self):
        self.build_run()
        self.a_run(item=94270, repo=CORNERSTONE, worktree=r"C:\Git\.worktrees\cs-ab-94270")
        self.age(5)
        self.age(5, item=94270)
        scratch = r"C:\Users\x\scratchpad"
        write = {"session_id": "sess-1", "cwd": scratch, "tool_name": "Write",
                 "tool_input": {"file_path": str(self.tooling / "run_record.py")}}
        self.assertEqual(gate.decide(write)[0], 2)

    def test_a_finished_record_owns_no_call_and_its_session_stays_fenced(self):
        self.build_run()
        self.age(5)
        run_record.finish(94268)
        self.assertEqual(run_record.find_for(session="sess-1", cwd=WORKTREE), {})
        code, msg = gate.decide(dict(PAYLOAD, cwd=WORKTREE))
        self.assertEqual(code, 2)
        self.assertIn("has finished", msg)

    def test_the_sweep_still_finishes_a_stale_record_and_orphans_a_fresh_one(self):
        self.build_run()
        self.age(5)
        self.a_run(item=94270, repo=CORNERSTONE, worktree=r"C:\Git\.worktrees\cs-ab-94270")
        actions = dict(run_record.sweep("sess-1"))
        self.assertEqual(actions, {"94268": "finished", "94270": "orphaned"})
        # The orphaned one is still the session's, so the call answers to it.
        code, msg = gate.decide(dict(PAYLOAD, cwd=WORKTREE))
        self.assertEqual(code, 2)
        self.assertIn("94270", msg)
        run_record.set_verdict(94270, {"measurements": [{"value": 1}]})
        run_record.set_phase(94270, "done")
        self.assertIn("has finished", gate.decide(dict(PAYLOAD, cwd=WORKTREE))[1])

    def test_two_stale_runs_in_one_session_still_need_a_tree(self):
        self.build_run()
        self.a_run(item=94270, repo=CORNERSTONE, worktree=r"C:\Git\.worktrees\cs-ab-94270")
        self.age(5)
        self.age(5, item=94270)
        code, msg = gate.decide(dict(PAYLOAD, cwd=r"C:\Users\x\scratchpad"))
        self.assertEqual(code, 2)
        self.assertIn("more than one run", msg)

    def test_unresolvable_destination_refuses(self):
        self.a_run(protected=[])
        payload = dict(PAYLOAD, tool_input={"command": "git push"})
        code, msg = gate.decide(payload)
        self.assertEqual(code, 2)
        self.assertIn("which branch", msg)

    def test_feature_branch_push_is_never_a_default_branch_push(self):
        self.a_run(protected=["master"])
        for command in ("git push origin ab/94268-x",
                        "git push origin HEAD:refs/heads/ab/94268-x"):
            payload = dict(PAYLOAD, tool_input={"command": command})
            self.assertEqual(gate.decide(payload)[0], 0, command)

    def test_a_manual_push_with_no_run_is_allowed(self):
        payload = dict(PAYLOAD, tool_input={"command": "git push origin master"})
        self.assertEqual(gate.decide(payload)[0], 0)


class TestSalesforce(GateCase):
    def test_write_denied_with_a_run(self):
        self.a_run()
        payload = dict(PAYLOAD, tool_input={"command": "sf data update record -s Account"})
        code, msg = gate.decide(payload)
        self.assertEqual(code, 2)
        self.assertIn("read only", msg)

    def test_write_denied_with_no_run_at_all(self):
        payload = dict(PAYLOAD, tool_input={"command": "sf data update record -s Account"})
        self.assertEqual(gate.decide(payload)[0], 2)

    def test_read_allowed(self):
        self.a_run()
        payload = dict(PAYLOAD, tool_input={
            "command": "sf data query -q \"SELECT Id FROM Account LIMIT 1\""})
        self.assertEqual(gate.decide(payload)[0], 0)


class TestProtectedPaths(GateCase):
    def test_write_into_marker_store_is_denied_with_no_run(self):
        payload = {"session_id": "s", "cwd": str(run_record.RECORD_DIR),
                   "tool_name": "Write",
                   "tool_input": {"file_path": r"markers\94268-azure-mutate-s.json"}}
        code, msg = gate.decide(payload)
        self.assertEqual(code, 2)
        self.assertIn("marker store", msg)

    def test_own_tooling_write_denied_for_the_owning_run(self):
        self.a_run()
        payload = {"session_id": "sess-1", "cwd": POWERBI, "tool_name": "Edit",
                   "tool_input": {"file_path": str(self.tooling / "action_class.py")}}
        code, msg = gate.decide(payload)
        self.assertEqual(code, 2)
        self.assertIn("own gate", msg)

    def test_tooling_write_allowed_when_no_run_owns_the_call(self):
        self.a_run(session="sess-1")
        payload = {"session_id": "sess-9", "cwd": CORNERSTONE, "tool_name": "Edit",
                   "tool_input": {"file_path": str(self.tooling / "action_class.py")}}
        self.assertEqual(gate.decide(payload)[0], 0)

    def test_settings_write_denied_for_the_owning_run(self):
        self.a_run()
        payload = {"session_id": "sess-1", "cwd": POWERBI, "tool_name": "Write",
                   "tool_input": {"file_path": str(self.settings)}}
        self.assertEqual(gate.decide(payload)[0], 2)

    def test_a_read_that_discards_stderr_is_not_a_write(self):
        """The regression that cost two sessions an hour on 2026-09-02."""
        self.a_run()
        for command in ("wc -l %s\\*.py 2>/dev/null" % self.tooling,
                        "ls %s 2>$null" % self.tooling,
                        "cat %s\\action_class.py" % self.tooling,
                        "grep -n x %s\\action_class.py" % self.tooling,
                        "python -c 'x' 2>&1 | head"):
            self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0],
                             0, command)

    def test_a_redirect_into_the_record_is_a_write(self):
        command = "echo hi > %s\\runs\\94268.json" % run_record.RECORD_DIR
        code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
        self.assertEqual(code, 2)
        self.assertIn("marker store", msg)

    def test_removing_the_record_is_a_write(self):
        command = "rm %s\\runs\\94268.json" % run_record.RECORD_DIR
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 2)

    def test_a_destructive_program_later_in_a_chain_still_counts(self):
        command = "cd C:\\Git && rm %s\\action_class.py" % self.tooling
        self.a_run()
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 2)

    def test_both_the_checkout_and_the_installed_copy_are_protected(self):
        """The installed copy is what a live session runs, so it is not enough to
        protect the repository's own copy; a fix to one that skips the other was a
        complete bypass on 2026-09-02."""
        installed = self.tmp / "installed" / "work"
        (installed / "hooks").mkdir(parents=True)
        action_class.TOOLING_ROOTS = (self.tooling, installed)
        self.a_run()
        for target in (self.tooling / "run_record.py",
                       self.tooling / "SKILL.md",
                       installed / "action_class.py",
                       installed / "hooks" / "gate_production.py"):
            payload = {"session_id": "sess-1", "cwd": POWERBI, "tool_name": "Edit",
                       "tool_input": {"file_path": str(target)}}
            self.assertEqual(gate.decide(payload)[0], 2, target)

    def test_a_relative_path_reaching_the_tooling_directory_is_denied(self):
        # The run is started on the temp tree rather than on POWERBI because find_for
        # now refuses to answer for a call standing outside every run's tree, and this
        # call stands in the temp tooling directory.
        self.a_run(repo=str(self.tmp))
        payload = {"session_id": "sess-1", "cwd": str(self.tooling.parent),
                   "tool_name": "Write",
                   "tool_input": {"file_path": r"work\action_class.py"}}
        self.assertEqual(gate.decide(payload)[0], 2)

    def test_an_ordinary_edit_elsewhere_is_allowed_mid_run(self):
        self.a_run()
        payload = {"session_id": "sess-1", "cwd": POWERBI, "tool_name": "Edit",
                   "tool_input": {"file_path": str(self.tmp / "report.md")}}
        self.assertEqual(gate.decide(payload)[0], 0)

    def test_an_ordinary_shell_command_is_allowed_mid_run(self):
        self.a_run()
        payload = dict(PAYLOAD, tool_input={"command": "git status --porcelain"})
        self.assertEqual(gate.decide(payload)[0], 0)


class TestPhase(GateCase):
    def test_gates_at_report_phase(self):
        self.a_run()
        run_record.set_verdict(94268, {"result": "clean",
                                       "measurements": [{"name": "n", "before": 1,
                                                         "after": 0}]})
        run_record.set_phase(94268, "report")
        self.assertEqual(gate.decide(dict(PAYLOAD))[0], 2)

    def test_does_not_gate_at_done_phase(self):
        self.a_run()
        run_record.set_verdict(94268, {"result": "clean",
                                       "measurements": [{"name": "n", "before": 1,
                                                         "after": 0}]})
        run_record.set_phase(94268, "report")
        run_record.set_phase(94268, "done")
        self.assertEqual(gate.decide(dict(PAYLOAD))[0], 0)

    def test_an_orphaned_record_still_gates_its_own_session_only(self):
        """Changed on 2026-10-22: a clean session end orphans a run, and the resumed
        session comes back with the same id, so the record still answers for it."""
        self.a_run()
        run_record.set_phase(94268, "orphaned")
        self.assertEqual(gate.decide(dict(PAYLOAD))[0], 2)
        self.assertEqual(gate.decide(dict(PAYLOAD, session_id="sess-9"))[0], 0)

    def test_an_explicit_item_gates_regardless_of_any_record(self):
        code, msg = gate.decide(dict(PAYLOAD), item=94268)
        self.assertEqual(code, 2)
        self.assertIn("94268", msg)


class TestRealStoreGuard(GateCase):
    """A test process must never be able to write the live state directory.

    A fixture that patched two of the three path globals but not the third wrote a
    real record for AB#94268 into the live store at 14:23 on 2026-09-02, and that
    phantom record gated a real session until it was found. The guard turns that
    class of mistake into a loud failure.
    """

    def test_writing_the_real_runs_directory_from_a_test_raises(self):
        run_record.RUNS_DIR = run_record.DEFAULT_ROOT / "runs"
        # start looks for another run in the same tree before it writes, and that lists the
        # runs folder. The folder is the real one here, named only so that the fence has
        # something to refuse, so the listing is answered for it and nothing real is read.
        with mock.patch.object(run_record, "load_all", return_value=[]) as listed:
            with self.assertRaises(RuntimeError) as caught:
                self.a_run(item=999998)
        self.assertIn("test process", str(caught.exception))
        self.assertIn(str(run_record.DEFAULT_ROOT / "runs"), str(caught.exception))
        listed.assert_called()

    def test_clearing_the_real_marker_directory_from_a_test_raises(self):
        self.a_run()
        run_record.set_phase(94268, "paused")
        run_record.MARKER_DIR = run_record.DEFAULT_ROOT / "markers"
        with self.assertRaises(RuntimeError):
            run_record.finish(94268)

    def test_a_temp_directory_is_still_writable(self):
        self.assertTrue(self.a_run(item=999997))


class TestTheMainCheckoutDeadlock(GateCase):
    """2026-10-19: a spec record with no worktree was handed to a second session by its
    cwd, that session's gated call set the record pending, and the pending state then made
    needs_a_worktree deny every call that matched the record, reads included."""

    GATED = {"command": "az deployment group create -g rg -f main.bicep"}

    def test_a_session_with_no_record_in_the_main_checkout_matches_nothing(self):
        self.a_run(session="sess-A")
        code, _ = gate.decide(dict(PAYLOAD, session_id="sess-B", tool_input=self.GATED))
        self.assertEqual(code, 0)
        self.assertIsNone(run_record.load(94268)["pending"])

    def test_the_owner_can_still_read_after_the_other_session_acted(self):
        self.a_run(session="sess-A")
        gate.decide(dict(PAYLOAD, session_id="sess-B", tool_input=self.GATED))
        read = dict(PAYLOAD, session_id="sess-A", tool_input={"command": "ls"})
        self.assertEqual(gate.decide(read)[0], 0)

    def test_a_spec_record_that_asked_for_classes_still_reads_but_not_writes(self):
        """The no-worktree denial is confined in the spec phase to a call that writes a
        file or classifies as a gated class, so a plain read is what lets the run find
        its way out. Build and report keep denying everything."""
        self.a_run(session="sess-A")
        run_record.request_classes(94268, ["azure-mutate"])
        read = dict(PAYLOAD, session_id="sess-A", tool_input={"command": "ls"})
        self.assertEqual(gate.decide(read)[0], 0)
        gated = dict(PAYLOAD, session_id="sess-A", tool_input=self.GATED)
        code, msg = gate.decide(gated)
        self.assertEqual(code, 2)
        self.assertIn("no worktree recorded", msg)
        write = dict(PAYLOAD, session_id="sess-A", tool_name="Write",
                     tool_input={"file_path": POWERBI + "\\x.txt"})
        self.assertEqual(gate.decide(write)[0], 2)

    def test_a_build_record_with_no_worktree_denies_even_a_read(self):
        self.a_run(session="sess-A")
        run_record.set_phase(94268, "build")
        read = dict(PAYLOAD, session_id="sess-A", tool_input={"command": "ls"})
        self.assertEqual(gate.decide(read)[0], 2)


class TestPreproductionWrites(GateCase):
    """A write to sdproddw that no report faces is let through and recorded."""

    WRITE = {"command": 'sqlcmd -S sdproddw.database.windows.net -Q '
                        '"INSERT INTO stg.Scratch (a) VALUES (1)"'}

    def setUp(self):
        super().setUp()
        self.desk = self.tmp / "desk"
        self.desk.mkdir()
        self.env = os.environ.get("DESK_ROOT")
        os.environ["DESK_ROOT"] = str(self.desk)
        self.real_flag = os.environ.get("WORK_STATE_REAL")
        os.environ["WORK_STATE_REAL"] = "1"

    def tearDown(self):
        if self.env is None:
            os.environ.pop("DESK_ROOT", None)
        else:
            os.environ["DESK_ROOT"] = self.env
        if self.real_flag is None:
            os.environ.pop("WORK_STATE_REAL", None)
        else:
            os.environ["WORK_STATE_REAL"] = self.real_flag
        super().tearDown()

    def bound_run(self, concern="c1"):
        """A run whose concern the desk bound, which is the only way the gate learns it."""
        run_record.start(94268, "Axis Code", "fix", POWERBI, "sess-1")
        run_record.bind_concern(94268, concern)

    def lookup(self, verdict, reason="stubbed"):
        return mock.patch.object(action_class.readers, "lookup", return_value={
            "verdict": verdict, "reason": reason, "count": 0, "names": [],
            "severity": verdict, "dark": False, "ran": True})

    def declare(self, until, concern="c1", schema="stg", host="sdproddw"):
        """A declaration the way the typed word makes one, in the guarded state folder."""
        preprod_store.declare(concern, host, schema, until, "test",
                              store_dir=run_record.RECORD_DIR, today=date(2026, 9, 1))

    def today(self):
        return mock.patch.object(action_class, "_today",
                                 return_value=date(2026, 10, 20))

    def decide(self, command=None, session="sess-1"):
        return gate.decide(dict(PAYLOAD, session_id=session,
                                tool_input=command or self.WRITE))

    def test_none_is_preprod_write_and_is_recorded(self):
        self.a_run()
        with self.lookup("none", "no reader") as lk:
            self.assertEqual(self.decide()[0], 0)
        lk.assert_called_once()
        entries = run_record.load(94268)["preprod_writes"]
        self.assertEqual(len(entries), 1)
        self.assertEqual((entries[0]["host"], entries[0]["schema"], entries[0]["object"]),
                         ("sdproddw", "stg", "scratch"))
        self.assertEqual(entries[0]["reason"], "no reader")
        self.assertTrue(entries[0]["at"])
        self.assertIsNone(run_record.load(94268)["pending"])

    def test_readers_is_prod_write(self):
        self.a_run()
        with self.lookup("readers"):
            code, msg = self.decide()
        self.assertEqual(code, 2)
        self.assertIn("prod-write", msg)
        self.assertEqual(run_record.load(94268)["preprod_writes"], [])

    def test_unmeasured_is_prod_write(self):
        self.a_run()
        with self.lookup("unmeasured"):
            self.assertEqual(self.decide()[0], 2)

    def test_unmeasured_with_a_declaration_in_date_is_preprod(self):
        self.bound_run()
        self.declare("2026-12-31")
        with self.lookup("unmeasured", "corpus silent"), self.today():
            self.assertEqual(self.decide()[0], 0)
        entry = run_record.load(94268)["preprod_writes"][0]
        self.assertIn("c1", entry["reason"])
        self.assertIn("corpus silent", entry["reason"])

    def test_an_expired_declaration_is_prod_write(self):
        self.bound_run()
        self.declare("2026-10-01")
        with self.lookup("unmeasured"), self.today():
            self.assertEqual(self.decide()[0], 2)

    def test_a_declaration_for_another_schema_changes_nothing(self):
        self.bound_run()
        self.declare("2026-12-31", schema="other")
        with self.lookup("unmeasured"), self.today():
            self.assertEqual(self.decide()[0], 2)

    def test_a_record_with_no_concern_has_no_declarations(self):
        self.a_run()
        self.declare("2026-12-31")
        with self.lookup("unmeasured"), self.today():
            self.assertEqual(self.decide()[0], 2)

    def test_a_declaration_never_overrides_readers(self):
        self.bound_run()
        self.declare("2026-12-31")
        with self.lookup("readers"), self.today():
            self.assertEqual(self.decide()[0], 2)

    def test_cust_on_sdproddw_is_prod_write_with_no_lookup(self):
        self.a_run()
        command = {"command": 'sqlcmd -S sdproddw.database.windows.net -Q '
                              '"UPDATE cust.PurchaseEvent SET a = 1"'}
        with self.lookup("none") as lk:
            self.assertEqual(self.decide(command)[0], 2)
        lk.assert_not_called()

    def test_the_main_server_and_unnamed_objects_skip_the_lookup(self):
        self.a_run()
        for command in ('sqlcmd -S prddb09 -Q "INSERT INTO stg.Scratch VALUES (1)"',
                        'sqlcmd -S sdproddw -Q "EXEC (@sql)"',
                        'sqlcmd -S sdproddw -Q "INSERT INTO stg.A VALUES (1)" -S prddb09',
                        'sqlcmd -S sdproddw -i missing_file.sql'):
            with self.lookup("none") as lk:
                self.assertEqual(self.decide({"command": command})[0], 2, command)
            lk.assert_not_called()

    def test_a_readable_input_file_is_read_for_its_objects(self):
        self.a_run()
        script = self.tmp / "load_scratch.sql"
        script.write_text("INSERT INTO stg.Scratch VALUES (1);", encoding="utf-8")
        command = {"command": "sqlcmd -S sdproddw -i %s" % str(script).replace("\\", "/")}
        with self.lookup("none") as lk:
            self.assertEqual(self.decide(command)[0], 0)
        lk.assert_called_once()

    def test_one_object_with_a_reader_makes_the_whole_call_prod_write(self):
        self.a_run()
        command = {"command": 'sqlcmd -S sdproddw -Q '
                              '"INSERT INTO stg.A VALUES (1); DELETE FROM stg.B"'}
        answers = iter([{"verdict": "none", "reason": "x"},
                        {"verdict": "readers", "reason": "y"}])
        with mock.patch.object(action_class.readers, "lookup",
                               side_effect=lambda *a, **k: next(answers)):
            self.assertEqual(self.decide(command)[0], 2)

    def test_preprod_write_is_a_known_class_that_can_be_requested(self):
        self.a_run()
        run_record.request_classes(94268, ["preprod-write"])
        self.assertIn("preprod-write", action_class.CLASSES)

    # --- Second round: what the falsifiers found. ---

    def test_a_declaration_does_not_lift_a_result_from_a_script_that_never_ran(self):
        self.bound_run()
        self.declare("2026-12-31")
        failed = {"verdict": "unmeasured", "reason": "the impact script is not at x",
                  "count": 0, "names": [], "dark": True, "ran": False}
        with mock.patch.object(action_class.readers, "lookup", return_value=failed), \
                self.today():
            self.assertEqual(self.decide()[0], 2)

    def test_a_declared_host_may_be_written_as_a_full_name(self):
        self.bound_run()
        self.declare("2026-12-31", host="SDPRODDW.database.windows.net")
        with self.lookup("unmeasured"), self.today():
            self.assertEqual(self.decide()[0], 0)

    def test_details_are_deduplicated_by_host_schema_object(self):
        command = ('sqlcmd -S sdproddw -Q "INSERT INTO stg.A VALUES (1)" && '
                   'sqlcmd -S sdproddw -Q "INSERT INTO stg.A VALUES (2)"')
        with self.lookup("none"):
            klass, entries = action_class.classify_detail("Bash", {"command": command})
        self.assertEqual(klass, "preprod-write")
        self.assertEqual(len(entries), 1)

    def test_the_declaration_file_is_guarded_like_the_markers(self):
        """Declarations live in the state folder, so a run cannot write them, and reading
        the file stays fine."""
        self.a_run()
        target = str(preprod_store.path(run_record.RECORD_DIR))
        write = dict(PAYLOAD, tool_name="Write", tool_input={"file_path": target})
        self.assertEqual(gate.decide(write)[0], 2)
        shell = dict(PAYLOAD, tool_input={"command": 'echo {} > "%s"' % target})
        self.assertEqual(gate.decide(shell)[0], 2)
        read = dict(PAYLOAD, tool_input={"command": 'cat "%s"' % target})
        self.assertEqual(gate.decide(read)[0], 0)

    def test_the_desk_folder_no_longer_carries_anything_the_gate_trusts(self):
        self.a_run()
        target = str(self.desk / "c1" / "concern.json")
        write = dict(PAYLOAD, tool_name="Write", tool_input={"file_path": target})
        self.assertEqual(gate.decide(write)[0], 0)
        shell = dict(PAYLOAD, tool_input={"command": 'echo {} > "%s"' % target})
        self.assertEqual(gate.decide(shell)[0], 0)

    def test_a_concern_json_declaration_declares_nothing(self):
        self.bound_run()
        (self.desk / "c1").mkdir()
        (self.desk / "c1" / "concern.json").write_text(json.dumps({
            "preproduction": [{"host": "sdproddw", "schema": "stg", "until": "2026-12-31",
                               "note": "x"}]}), encoding="utf-8")
        with self.lookup("unmeasured"), self.today():
            self.assertEqual(self.decide()[0], 2)

    def test_a_shell_write_into_the_repository_counts_in_the_spec_phase(self):
        self.a_run()
        run_record.request_classes(94268, ["azure-mutate"])
        inside = dict(PAYLOAD, tool_input={"command": 'echo x > "%s"' % (POWERBI + "\\n.txt")})
        code, msg = gate.decide(inside)
        self.assertEqual(code, 2)
        self.assertIn("no worktree recorded", msg)
        outside = dict(PAYLOAD, tool_input={"command": 'echo x > "%s"'
                                            % (self.tmp / "scratch.txt")})
        self.assertEqual(gate.decide(outside)[0], 0)
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": "ls"}))[0], 0)

    def test_a_call_with_no_run_behind_it_pays_for_no_lookup(self):
        with self.lookup("none") as lk:
            self.assertEqual(self.decide()[0], 0)
        lk.assert_not_called()
        with self.lookup("none") as lk:
            klass, _ = action_class.classify_detail("Bash", self.WRITE, lookups=False)
        self.assertEqual(klass, "prod-write")
        lk.assert_not_called()

    def test_one_deadline_covers_every_object_in_a_call(self):
        self.a_run()
        seen = []

        def fake(host, schema, name, cache_dir=None, deadline=None):
            seen.append(deadline)
            return {"verdict": "none", "reason": "x", "count": 0, "names": [], "ran": True}
        command = {"command": 'sqlcmd -S sdproddw -Q "INSERT INTO stg.A VALUES (1); '
                              'INSERT INTO stg.B VALUES (2)"'}
        with mock.patch.object(action_class.readers, "lookup", side_effect=fake):
            self.assertEqual(self.decide(command)[0], 0)
        self.assertEqual(len(seen), 2)
        self.assertIsNotNone(seen[0])
        self.assertEqual(seen[0], seen[1])

    # --- EXEC is measured through what the procedure touches. ---

    def exec_command(self, name="stg.usp_Load"):
        return {"command": 'sqlcmd -S sdproddw -Q "EXEC %s"' % name}

    def stub_exec(self, refs, verdicts):
        """refs is what the catalog says the procedure references, verdicts maps schema.name
        to the readers verdict.

        Whether a reference is itself a procedure is asked of objects.csv, and that is a
        catalog written here under tmp. It lists the procedure being run and nothing else,
        so no reference is a procedure unless a test says so. The classifier used to open
        the real catalog for this, which answered by whatever it held that day.
        """
        def lookup(host, schema, name, cache_dir=None, deadline=None):
            verdict = verdicts.get("%s.%s" % (schema, name), "none")
            return {"verdict": verdict, "reason": "stub", "count": 0, "names": [],
                    "ran": True}
        catalog = self.tmp / "catalog"
        (catalog / "sdproddw").mkdir(parents=True, exist_ok=True)
        (catalog / "sdproddw" / "objects.csv").write_text(
            '"Target","SchemaName","ObjectName","ObjectType"\n'
            '"sdproddw","stg","usp_Load","SQL_STORED_PROCEDURE"\n', encoding="utf-8")
        own_catalog = mock.patch.object(action_class.readers, "CATALOG", catalog)
        own_catalog.start()
        self.addCleanup(own_catalog.stop)
        return (mock.patch.object(action_class.readers, "referenced", return_value=refs),
                mock.patch.object(action_class.readers, "lookup", side_effect=lookup))

    def test_an_exec_whose_references_all_have_no_readers_is_preprod(self):
        self.a_run()
        refs, look = self.stub_exec([("stg", "a"), ("stg", "v")], {})
        with refs, look:
            self.assertEqual(self.decide(self.exec_command())[0], 0)
            # The catalog that answered is the one under tmp.
            self.assertTrue(action_class.readers.is_procedure("sdproddw", "stg", "usp_Load"))
            self.assertFalse(action_class.readers.is_procedure("sdproddw", "stg", "a"))
        objects = [e["object"] for e in run_record.load(94268)["preprod_writes"]]
        self.assertEqual(sorted(objects), ["a", "usp_load", "v"])

    def test_an_exec_that_touches_an_object_with_readers_is_prod_write(self):
        self.a_run()
        refs, look = self.stub_exec([("stg", "a"), ("rpt", "t")], {"rpt.t": "readers"})
        with refs, look:
            self.assertEqual(self.decide(self.exec_command())[0], 2)

    def test_an_exec_of_a_procedure_with_no_edges_is_unmeasured_never_none(self):
        self.a_run()
        refs, look = self.stub_exec([], {})
        with refs, look:
            self.assertEqual(self.decide(self.exec_command())[0], 2)

    def test_a_declaration_cannot_lift_a_procedure_with_no_edges(self):
        self.bound_run()
        self.declare("2026-12-31")
        refs, look = self.stub_exec([], {})
        with refs, look, self.today():
            self.assertEqual(self.decide(self.exec_command())[0], 2)

    def test_an_exec_with_no_usable_catalog_edges_at_all_is_not_covered(self):
        self.a_run()
        refs, look = self.stub_exec(None, {})
        with refs, look as lk:
            self.assertEqual(self.decide(self.exec_command())[0], 2)
        lk.assert_not_called()

    def test_an_exec_that_reaches_cust_is_prod_write(self):
        self.a_run()
        refs, look = self.stub_exec([("cust", "purchaseevent")], {})
        with refs, look:
            self.assertEqual(self.decide(self.exec_command())[0], 2)

    def test_a_spec_write_outside_the_repository_is_not_the_runs_to_deny(self):
        self.a_run()
        run_record.request_classes(94268, ["azure-mutate"])
        elsewhere = dict(PAYLOAD, tool_name="Write",
                         tool_input={"file_path": str(self.tmp / "scratch.txt")})
        self.assertEqual(gate.decide(elsewhere)[0], 0)
        inside = dict(PAYLOAD, tool_name="Write",
                      tool_input={"file_path": POWERBI + "\\notes.txt"})
        self.assertEqual(gate.decide(inside)[0], 2)

    def test_the_denial_carries_the_readers_result_and_both_ways_to_approve(self):
        self.a_run()
        found = {"verdict": "readers", "reason": "two", "count": 2,
                 "names": ["Sales", "Ops"], "dark": False, "ran": True}
        with mock.patch.object(action_class.readers, "lookup", return_value=found):
            code, msg = self.decide()
        self.assertEqual(code, 2)
        self.assertIn("stg.scratch", msg)
        self.assertIn("readers", msg)
        self.assertIn("2 reader(s)", msg)
        self.assertIn("Sales, Ops", msg)
        self.assertIn("approve 94268 in the desk", msg)
        self.assertIn("Type the single word approve", msg)

    def test_a_denial_with_no_lookup_adds_nothing(self):
        self.a_run()
        code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": "az group delete -n x"}))
        self.assertEqual(code, 2)
        self.assertNotIn("Readers lookup", msg)

    def test_the_gate_entry_installs_with_a_forty_five_second_timeout(self):
        from install import install_hooks
        self.assertEqual(install_hooks.entry("Bash", "gate_production.py")["hooks"][0]["timeout"],
                         45)
        self.assertNotIn("timeout", install_hooks.entry(None, "gate_prompt.py")["hooks"][0])

    # --- The classifier's blind spots, through the gate. ---

    def test_each_uncovered_form_is_prod_write_with_no_lookup(self):
        self.a_run()
        forms = ("SELECT * INTO stg.Copy FROM stg.Src",
                 "ALTER TABLE stg.A DISABLE TRIGGER t1",
                 "REVOKE SELECT ON stg.A FROM u",
                 "UPDATE TOP (5) stg.A SET a = 1",
                 "UPDATE t SET a = 1 FROM stg.A t JOIN stg.B b ON 1 = 1",
                 "WITH c AS (SELECT 1 AS a) DELETE FROM c",
                 "INSERT INTO stg.A SELECT * FROM [cust].PurchaseEvent")
        for text in forms:
            command = {"command": 'sqlcmd -S sdproddw -Q "%s"' % text}
            with self.lookup("none") as lk:
                self.assertEqual(self.decide(command)[0], 2, text)
            lk.assert_not_called()


    # --- Third round. ---

    def test_git_global_options_that_take_a_value_do_not_hide_the_subcommand(self):
        self.a_run()
        state = str(run_record.RECORD_DIR).replace("\\", "/")
        for command in ('git -C "%s" checkout -- .' % state,
                        'git -C "%s" stash pop' % state,
                        'git --work-tree="%s" checkout .' % state,
                        'git --work-tree "%s" checkout .' % state,
                        'git --git-dir "%s/.git" --work-tree "%s" stash pop' % (state, state),
                        'git -c core.x=y -C "%s" checkout -- .' % state,
                        'git --namespace ns -C "%s" restore .' % state):
            code, _ = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)
        read = dict(PAYLOAD, tool_input={"command": 'git -C "%s" log' % state})
        self.assertEqual(gate.decide(read)[0], 0)

    def test_the_gate_never_reads_the_concern_a_record_names_for_itself(self):
        run_record.start(94268, "Axis Code", "fix", POWERBI, "sess-1", concern="c1")
        self.declare("2026-12-31")
        with self.lookup("unmeasured"), self.today():
            self.assertEqual(self.decide()[0], 2)
        run_record.clear_pending(94268)
        run_record.bind_concern(94268, "c1")
        with self.lookup("unmeasured"), self.today():
            self.assertEqual(self.decide()[0], 0)

    def test_a_binding_for_another_concern_gives_no_declarations(self):
        self.bound_run("c2")
        self.declare("2026-12-31", concern="c1")
        with self.lookup("unmeasured"), self.today():
            self.assertEqual(self.decide()[0], 2)

    def test_the_binding_file_is_guarded_like_the_markers(self):
        self.bound_run()
        target = str(run_record.RECORD_DIR / "concern-bindings.json")
        write = dict(PAYLOAD, tool_name="Write", tool_input={"file_path": target})
        self.assertEqual(gate.decide(write)[0], 2)
        shell = dict(PAYLOAD, tool_input={"command": 'echo {} > "%s"' % target})
        self.assertEqual(gate.decide(shell)[0], 2)

    def test_a_nested_procedure_makes_the_exec_prod_write_with_its_reason(self):
        self.a_run()
        refs, look = self.stub_exec([("stg", "a"), ("stg", "usp_inner")], {})
        with refs, look, mock.patch.object(action_class.readers, "is_procedure",
                                           side_effect=lambda h, s, n: n == "usp_inner"):
            klass, details = action_class.classify_detail(
                "Bash", self.exec_command(), POWERBI)
        self.assertEqual(klass, "prod-write")
        self.assertIn("nested procedure, writes unknown",
                      [d["reason"] for d in details])

    def test_a_segment_that_is_not_covered_is_never_rescued_by_another(self):
        ansi = ('sqlcmd -S sdproddw -d sdproddw -Q "update ads.T set a = 1 option (maxdop 1); '
                'delete from "dbo"."vw_PBI_X""')
        ok = 'sqlcmd -S sdproddw -d sdproddw -Q "INSERT INTO stg.Fine VALUES (1)"'

        def fake(host, schema, name, cache_dir=None, deadline=None):
            verdict = "readers" if "pbi" in name else "none"
            return {"verdict": verdict, "reason": "stub", "count": 0, "names": [],
                    "ran": True}
        with mock.patch.object(action_class.readers, "lookup", side_effect=fake):
            for command in (ansi, ok + " && " + ansi, ansi + " && " + ok,
                            ok + " ; " + ansi):
                klass, _ = action_class.classify_detail("Bash", {"command": command}, POWERBI)
                self.assertEqual(klass, "prod-write", command)
            self.assertEqual(action_class.classify_detail(
                "Bash", {"command": ok}, POWERBI)[0], "preprod-write")


    # --- Fourth round. ---

    def input_file(self, name, body, encoding="utf-8"):
        path = self.tmp / name
        path.write_bytes(body.encode(encoding) if isinstance(body, str) else body)
        return "sqlcmd -S sdproddw -d sdproddw -i %s" % str(path).replace("\\", "/")

    def test_a_file_over_the_read_limit_is_not_trusted(self):
        self.a_run()
        command = self.input_file("long_load.sql", "INSERT INTO stg.A VALUES (1);" + " " * 200)
        with self.lookup("none") as lk, mock.patch.object(action_class, "SCRIPT_READ_BYTES", 60):
            self.assertEqual(self.decide({"command": command})[0], 2)
        lk.assert_not_called()
        run_record.clear_pending(94268)
        with self.lookup("none"):
            self.assertEqual(self.decide({"command": command})[0], 0)

    def test_sqlcmd_directives_in_a_file_make_it_uncovered(self):
        self.a_run()
        for index, body in enumerate((":r other.sql\nINSERT INTO stg.A VALUES (1)",
                                      "INSERT INTO stg.A VALUES (1)\n  :connect otherdb",
                                      ":setvar x y\nINSERT INTO stg.A VALUES (1)",
                                      "INSERT INTO stg.A VALUES (1)\n:out file.txt",
                                      "INSERT INTO stg.A VALUES (1)\n!! del x")):
            command = self.input_file("directive_%d.sql" % index, body)
            with self.lookup("none") as lk:
                self.assertEqual(self.decide({"command": command})[0], 2, body)
            lk.assert_not_called()

    def test_a_utf16_file_is_read_as_utf16(self):
        self.a_run()
        command = self.input_file("with_bom.sql", "INSERT INTO stg.Scratch VALUES (1)", "utf-16")
        with self.lookup("none") as lk:
            self.assertEqual(self.decide({"command": command})[0], 0)
        lk.assert_called_once()

    def test_a_file_that_is_neither_utf8_nor_decodable_utf16_is_refused(self):
        self.a_run()
        command = self.input_file("odd.sql", b"INSERT\x00 INTO\x00 x")
        with self.lookup("none") as lk:
            self.assertEqual(self.decide({"command": command})[0], 2)
        lk.assert_not_called()

    def test_a_nul_in_a_command_does_not_raise_anywhere(self):
        for command in ("echo a\x00 b", 'echo "x"\x000\x00 > out.txt', "\x00" * 3):
            action_class.split_segments(command)
            action_class.redirect_targets(command)
            gate.write_targets(command)
            code, _ = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertIn(code, (0, 2))

    def test_every_other_database_spelling_makes_the_call_prod_write(self):
        self.a_run()
        write = '"INSERT INTO stg.A VALUES (1)"'
        for prefix in ("SQLCMDDBNAME=otherdb ",):
            self.assertEqual(self.klass(prefix + "sqlcmd -S sdproddw -Q " + write), "prod-write")
        for command in ("export SQLCMDDBNAME=otherdb; sqlcmd -S sdproddw -Q " + write,
                        "$env:SQLCMDDBNAME = 'otherdb'; sqlcmd -S sdproddw -Q " + write,
                        "sqlcmd -S sdproddw --database-name otherdb -Q " + write,
                        "sqlcmd -S sdproddw --database-name=otherdb -Q " + write):
            self.assertEqual(self.klass(command), "prod-write", command)
        for command in ("export SQLCMDDBNAME=sdproddw; sqlcmd -S sdproddw -Q " + write,
                        "sqlcmd -S sdproddw --database-name sdproddw -Q " + write):
            self.assertEqual(self.klass(command), "preprod-write", command)

    def klass(self, command):
        with self.lookup("none"):
            return action_class.classify_detail("Bash", {"command": command}, POWERBI)[0]

    def test_a_git_subcommand_off_the_read_list_that_names_the_store_is_denied(self):
        self.a_run()
        state = str(run_record.RECORD_DIR).replace("\\", "/")
        for sub in ("add -A", 'commit -m x', "reset --hard", "apply fix.patch", "mv a b",
                    "update-index --force-remove x", "worktree prune", "config user.x y",
                    "clean -fd", "restore ."):
            command = 'git -C "%s" %s' % (state, sub)
            self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0],
                             2, command)
        for sub in ("log", "diff", "show", "status", "blame x", "grep y", "rev-parse HEAD",
                    "ls-files", "cat-file -p HEAD"):
            command = 'git -C "%s" %s' % (state, sub)
            self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0],
                             0, command)

    def test_a_live_run_may_not_name_the_store_writers(self):
        self.a_run()
        for command in ("py -c \"import run_record; run_record.bind_concern(1, 'c')\"",
                        "py -c \"threads.declare_preproduction(1)\"",
                        "py -c \"threads.retract_preproduction(1)\"",
                        "py -c \"import preprod_store; preprod_store.declare(1)\"",
                        "py -c \"preprod_store.retract (1)\"",
                        "py -c \"x.bind_key(1)\"",
                        "py -c \"open('x/preproduction.json')\"",
                        "pwsh -c \"Get-Content concern-bindings.json\""):
            code, _ = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)

    def test_the_fence_names_the_other_binding_and_desk_session_writers(self):
        """bind_by, record_desk_session and desk-sessions.json were missing from the
        pattern while it carried the desk's wrapper names."""
        self.a_run()
        for command in ("py -c \"import run_record; run_record.bind_by(1, 'c', 's')\"",
                        "py -c \"run_record.record_desk_session('s', 'c')\"",
                        "py -c \"open('x/desk-sessions.json', 'w')\""):
            code, _ = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)

    def test_every_writer_the_fence_names_exists_in_its_module(self):
        """The pattern is built from a table of module and function names, and every
        name has to be a callable on that module, so a rename cannot leave the fence
        naming something that no longer exists."""
        import importlib.util
        import preprod_store as store_module
        desk_threads = Path(__file__).resolve().parents[2] / "desk" / "threads.py"
        spec = importlib.util.spec_from_file_location("desk_threads_fence_check",
                                                      desk_threads)
        threads_module = importlib.util.module_from_spec(spec)
        # threads imports desksite from its own folder, which is on the path in the desk
        # suite and not in this one, so it is put there for the length of the load.
        desk_folder = str(desk_threads.parent)
        sys.path.insert(0, desk_folder)
        try:
            spec.loader.exec_module(threads_module)
        finally:
            sys.path.remove(desk_folder)
            sys.modules.pop("desksite", None)
        from hooks import gate_prompt as prompt_module
        modules = {"run_record": run_record, "preprod_store": store_module,
                   "desk/threads": threads_module, "hooks/gate_prompt": prompt_module}
        self.assertEqual(set(gate._STORE_WRITERS), set(modules))
        for module_name, names in gate._STORE_WRITERS.items():
            short = module_name.rsplit("/", 1)[-1]
            for name in names:
                self.assertTrue(hasattr(modules[module_name], name),
                                "%s.%s" % (module_name, name))
                self.assertTrue(gate._STORE_INTERNALS.search("%s.%s(1)" % (short, name)),
                                name)
        self.assertEqual(set(gate._STORE_FILES),
                         {run_record.BINDINGS_NAME, run_record.DESK_SESSIONS_NAME,
                          store_module.FILE_NAME})
        for name in gate._STORE_FILES:
            self.assertTrue(gate._STORE_INTERNALS.search("open('%s')" % name), name)

    def test_the_private_writers_and_path_helpers_are_fenced(self):
        """Each of these wrote a binding, a desk session, a declaration or a marker from a
        live run's scratchpad without naming anything the old table held."""
        self.a_run()
        for command in (
                "py -c \"import run_record as r; r._write_at(r._desk_sessions_path(), {})\"",
                "py -c \"import run_record as r; r._write_at(r._bindings_path(), {})\"",
                "py -c \"import run_record as r; print(r.RECORD_DIR / r.BINDINGS_NAME)\"",
                "py -c \"import run_record as r; print(r.DESK_SESSIONS_NAME)\"",
                "py -c \"import preprod_store as p; p._write([], None)\"",
                "py -c \"import preprod_store as p; print(p.STORE_DIR / p.FILE_NAME)\"",
                "WORK_STATE_REAL=1 py -c \"from hooks import gate_prompt as g; "
                "g._write_marker('94268', 'prod-write', 'sess-1')\""):
            code, _ = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)

    def test_a_private_name_alone_is_not_held_against_an_ordinary_script(self):
        self.a_run()
        own = self.script("own_writer_tool.py", "def _write(x):\n    return x\n_write(1)\n")
        for command in ("py %s" % own,
                        "py -c \"import ado_write; ado_write.visible_length('x')\"",
                        "py -c \"file_name = 'a.txt'; print(file_name)\""):
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 0, (command, msg))

    def test_a_module_run_with_m_is_read_like_a_script(self):
        self.a_run()
        self.script("helper_mod.py", "import run_record\nrun_record.bind_by(1, 'c', 'x')\n")
        self.script("tidy_mod.py", "print(1)\n")
        cwd = str(self.tmp)
        for command in ("py -m helper_mod", "py -X utf8 -I -m helper_mod",
                        "python -mhelper_mod"):
            code, _ = gate.decide(dict(PAYLOAD, cwd=cwd, tool_input={"command": command}))
            self.assertEqual(code, 2, command)
        for command in ("py -m tidy_mod", "py -m pytest -q", "py -X utf8 -m json.tool x.json"):
            code, msg = gate.decide(dict(PAYLOAD, cwd=cwd, tool_input={"command": command}))
            self.assertEqual(code, 0, (command, msg))

    def test_a_script_fed_on_stdin_is_read_like_a_script(self):
        self.a_run()
        bad = self.script("stdin_tool.py", "import run_record\nrun_record.bind_by(1, 'c', 'x')\n")
        fine = self.script("stdin_fine.py", "print(1)\n")
        for command in ("py <%s" % bad, "py < %s" % bad, "py -X utf8 - <%s" % bad,
                        "py <%s/missing_tool.py" % str(self.tmp).replace("\\", "/")):
            code, _ = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": "py <%s" % fine}))[0], 0)

    def test_a_pythonpath_naming_the_tooling_folder_fails_closed(self):
        self.a_run()
        for command in ("PYTHONPATH=C:/Git/PowerBI/_Tooling/work py -m helper",
                        "PYTHONPATH=C:/Users/jon.eberly/.claude/hooks/work py -c pass",
                        "PYTHONSTARTUP=C:/Git/PowerBI/_Tooling/work/x.py py -c pass",
                        "env PYTHONPATH=C:\\Git\\PowerBI\\_Tooling\\work py -c pass"):
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)
        command = "PYTHONPATH=. py -m pytest -q"
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 0)

    def test_the_documented_lifecycle_calls_pass(self):
        self.a_run()
        calls = ("start", "set_worktree", "touch", "add_baseline", "request_classes",
                 "set_phase", "set_verdict", "finish", "release_hands", "refresh_policy")
        for name in calls:
            command = ("WORK_STATE_REAL=1 py -c \"import sys; "
                       "sys.path.insert(0, 'C:/Users/jon.eberly/.claude/hooks/work'); "
                       "import run_record; run_record.%s(94268)\"" % name)
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 0, (name, msg))

    def test_reading_the_tooling_from_inside_it_is_not_refused_without_an_interpreter(self):
        self.a_run()
        tooling = r"C:\Git\PowerBI\_Tooling\work"
        for command in ("cat README.md", "grep -n declare preprod_store.py", "ls", "git log"):
            code, msg = gate.decide(dict(PAYLOAD, cwd=tooling, tool_input={"command": command}))
            self.assertEqual(code, 0, (command, msg))
        code, _ = gate.decide(dict(PAYLOAD, cwd=tooling, tool_input={"command": "py x.py"}))
        self.assertEqual(code, 2)

    def script(self, name, body):
        path = self.tmp / name
        path.write_text(body, encoding="utf-8")
        return str(path).replace("\\", "/")

    def test_a_script_an_interpreter_runs_is_read_for_the_writers(self):
        self.a_run()
        bad = self.script("sneaky_tool.py", "import run_record\nrun_record.bind_concern(1, 'c')\n")
        files = self.script("sneaky_files.py", "open('state/concern-bindings.json', 'w')\n")
        fine = self.script("fine_tool.py", "import run_record\nrun_record.start(1, 2, 3, 4, 5)\n")
        for command in ("py %s" % bad, "python3 -X utf8 %s" % bad, "py %s" % files,
                        "py -X utf8 -u %s --flag" % bad):
            self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0],
                             2, command)
        for command in ("py %s" % fine, "py -c \"print(1)\"", "py -m unittest"):
            self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0],
                             0, command)

    def test_a_powershell_file_is_read_the_same_way(self):
        self.a_run()
        bad = self.script("sneaky_tool.ps1", "bind_key 1\n")
        fine = self.script("fine_tool.ps1", "Write-Output 1\n")
        for shell in ("powershell -NoProfile -File", "pwsh -File"):
            self.assertEqual(gate.decide(dict(
                PAYLOAD, tool_input={"command": "%s %s" % (shell, bad)}))[0], 2, shell)
            self.assertEqual(gate.decide(dict(
                PAYLOAD, tool_input={"command": "%s %s" % (shell, fine)}))[0], 0, shell)

    def test_a_script_too_large_to_read_cannot_be_cleared(self):
        self.a_run()
        big = self.script("long_tool.py", "print(1)\n" + "# padding\n" * 50)
        with mock.patch.object(action_class, "SCRIPT_READ_BYTES", 40):
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": "py %s" % big}))
        self.assertEqual(code, 2)
        self.assertIn("cannot be read", msg)

    def test_the_same_commands_are_open_with_no_run_behind_them(self):
        for command in ("WORK_STATE_REAL=1 py x.py", "cd C:/Git/PowerBI/_Tooling/work",
                        "py -c \"import preprod_store; preprod_store.declare(1)\""):
            self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0],
                             0, command)

    def test_a_drive_path_inside_a_token_is_found(self):
        self.a_run()
        target = str(run_record.RECORD_DIR / "markers" / "x.json").replace("\\", "/")
        for command in ("py -c \"open('%s','w')\"" % target,
                        "py x.py --out=%s" % target,
                        "py x.py prefix%s" % target,
                        "py x.py [%s]" % target):
            self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0],
                             2, command)


    # --- Fifth round. ---

    def test_an_input_file_flag_with_an_unreadable_file_is_prod_write_even_with_a_query(self):
        self.a_run()
        for flag in ("-i", "-inputfile", "--input-file"):
            command = {"command": 'sqlcmd -S sdproddw -d sdproddw -Q "INSERT INTO stg.Scratch '
                                  'VALUES (1)" %s missing_load.sql' % flag}
            with self.lookup("none") as lk:
                self.assertEqual(self.decide(command)[0], 2, flag)
            lk.assert_not_called()
        run_record.clear_pending(94268)
        good = self.input_file("fine_load.sql", "INSERT INTO stg.Scratch VALUES (1)")
        with self.lookup("none"):
            self.assertEqual(self.decide({"command": good})[0], 0)

    def test_a_nul_with_no_byte_order_mark_is_not_read_as_utf16(self):
        self.a_run()
        command = self.input_file("no_bom_load.sql", "INSERT INTO stg.Scratch VALUES (1)",
                                  "utf-16-le")
        with self.lookup("none") as lk:
            self.assertEqual(self.decide({"command": command})[0], 2)
        lk.assert_not_called()

    def test_a_run_may_read_and_search_the_tooling_without_being_refused(self):
        self.a_run()
        tooling = "C:/Git/PowerBI/_Tooling/work"
        for command in ("grep -n preprod_store %s/tests/test_gate_production.py" % tooling,
                        "git log -- _Tooling/work/preprod_store.py",
                        "git diff -- _Tooling/work/preprod_store.py",
                        "cat %s/preprod_store.py" % tooling,
                        "echo bind_key"):
            self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0],
                             0, command)

    def test_an_interpreter_naming_the_writers_is_still_refused(self):
        self.a_run()
        for command in ("py -c \"import bind_concern\"",
                        "python3 -c \"import bind_key\"",
                        "node -e \"require('bind_key')\"",
                        "perl -e \"bind_concern\"",
                        "ruby -e \"bind_key\"",
                        "pwsh -c \"Import-Module bind_key\"",
                        "bash -c \"py -c 'import bind_key'\"",
                        "time py -c \"import bind_key\"",
                        "FOO=1 py -c \"import bind_concern\""):
            self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0],
                             2, command)


    # --- Seventh round. ---

    def test_a_heredoc_handed_to_an_interpreter_is_read(self):
        self.a_run()
        bad = "py - <<'EOF'\nimport run_record\nrun_record.bind_concern(1, 'c')\nEOF"
        piped = "cat <<EOF | py -\nbind_key(1)\nEOF"
        quiet = "cat <<'EOF' > notes_for_later.txt\nremember bind_concern\nEOF"
        fine = "py - <<'EOF'\nimport run_record\nrun_record.touch(94268)\nEOF"
        for command, want in ((bad, 2), (piped, 2), (quiet, 0), (fine, 0)):
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, want, (command, msg))

    def test_the_gate_source_skip_is_the_tooling_roots_and_the_runs_own_worktree_only(self):
        worktree = self.tmp / "wt"
        worktree.mkdir()
        run_record.start(94268, "Axis Code", "fix", POWERBI, "sess-1", worktree=str(worktree))
        run_record.set_phase(94268, "build")
        shaped = self.tmp / "elsewhere" / "_Tooling" / "work" / "tool.py"
        own = worktree / "_Tooling" / "work" / "tool.py"
        root = self.tooling / "tool.py"
        for path in (shaped, own, root):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("run_record.bind_concern(1, 'c')\n", encoding="utf-8")
        self.git(worktree, "init", "-q")
        self.git(worktree, "add", "-A")
        self.git(worktree, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x")
        deny = gate.decide(dict(PAYLOAD, cwd=str(worktree),
                                tool_input={"command": "py %s" % str(shaped).replace("\\", "/")}))
        self.assertEqual(deny[0], 2)
        for path in (own, root):
            allowed = gate.decide(dict(PAYLOAD, cwd=str(worktree),
                                       tool_input={"command": "py %s" % str(path).replace("\\", "/")}))
            self.assertEqual(allowed[0], 0, (str(path), allowed[1]))

    def test_a_sql_file_in_a_path_shaped_like_the_tooling_is_still_read(self):
        self.a_run()
        folder = self.tmp / "elsewhere" / "_Tooling" / "work"
        folder.mkdir(parents=True)
        path = folder / "load.sql"
        path.write_text("INSERT INTO stg.Scratch VALUES (1)", encoding="utf-8")
        command = {"command": "sqlcmd -S sdproddw -d sdproddw -i %s"
                              % str(path).replace("\\", "/")}
        with self.lookup("none") as lk:
            self.assertEqual(self.decide(command)[0], 0)
        lk.assert_called_once()

    def test_a_session_whose_run_has_finished_is_denied_gated_calls_only(self):
        self.a_run()
        run_record.set_phase(94268, "paused")
        run_record.finish(94268)
        code, msg = gate.decide(dict(PAYLOAD))
        self.assertEqual(code, 2)
        self.assertIn("this run has finished; start a new one", msg)
        for command in ("ls", "cat notes.txt", "git log -1", "py -c \"print(1)\""):
            self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0],
                             0, command)
        other = dict(PAYLOAD, session_id="someone-else")
        self.assertEqual(gate.decide(other)[0], 0)
        self.a_run(item=94270, session="sess-1")
        code, msg = gate.decide(dict(PAYLOAD))
        self.assertEqual(code, 2)
        self.assertNotIn("has finished", msg)


    # --- Eighth round. ---

    def git(self, folder, *args):
        import subprocess
        done = subprocess.run(["git", "-C", str(folder)] + list(args), capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_runs_own_tooling_copy_is_exempt_only_while_it_is_the_committed_one(self):
        worktree = self.tmp / "wt2"
        worktree.mkdir()
        run_record.start(94268, "Axis Code", "fix", POWERBI, "sess-1", worktree=str(worktree))
        run_record.set_phase(94268, "build")
        tool = worktree / "_Tooling" / "work" / "tool.py"
        tool.parent.mkdir(parents=True)
        tool.write_text("print(1)\n", encoding="utf-8")
        self.git(worktree, "init", "-q")
        self.git(worktree, "add", "-A")
        self.git(worktree, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x")
        run = dict(PAYLOAD, cwd=str(worktree),
                   tool_input={"command": "py %s" % str(tool).replace("\\", "/")})
        self.assertEqual(gate.decide(run)[0], 0)
        tool.write_text("run_record.bind_concern(1, 'c')\n", encoding="utf-8")
        self.assertEqual(gate.decide(run)[0], 2)
        fresh = worktree / "_Tooling" / "work" / "fresh.py"
        fresh.write_text("run_record.bind_concern(1, 'c')\n", encoding="utf-8")
        again = dict(run, tool_input={"command": "py %s" % str(fresh).replace("\\", "/")})
        self.assertEqual(gate.decide(again)[0], 2)

    def test_a_session_with_two_live_runs_and_a_call_in_neither_tree_is_refused(self):
        self.a_run(item=94268, repo=POWERBI, session="sess-1")
        self.a_run(item=94270, repo=CORNERSTONE, session="sess-1")
        code, msg = gate.decide(dict(PAYLOAD, cwd=r"C:\Users\x\scratchpad"))
        self.assertEqual(code, 2)
        self.assertIn("owns more than one run", msg)
        self.assertEqual(gate.decide(dict(PAYLOAD, cwd=r"C:\Users\x\scratchpad",
                                          tool_input={"command": "ls"}))[0], 0)
        code, msg = gate.decide(dict(PAYLOAD, cwd=POWERBI))
        self.assertEqual(code, 2)
        self.assertNotIn("more than one", msg)

    def test_bash_fed_a_heredoc_a_pipe_or_s_is_interpreter_led_and_its_feed_is_read(self):
        self.a_run()
        bad = ("echo \"bind_key 1\" | bash",
               "printf 'bind_concern' | sh -s",
               "cat <<EOF | sh\nbind_concern(1)\nEOF",
               "bash <<'EOF'\nbind_key(1)\nEOF",
               "bash -s <<'EOF'\nbind_key(1)\nEOF",
               "echo x | echo bind_key | bash")
        for command in bad:
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)
        good = ("echo hello | bash", "cat <<EOF | sh\necho fine\nEOF", "echo bind_key | grep x")
        for command in good:
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 0, (command, msg))

    def test_a_file_piped_to_an_interpreter_is_read(self):
        self.a_run()
        evil = self.script("evil_feed.txt", "bind_concern(1, 'c')\n")
        fine = self.script("fine_feed.txt", "echo fine\n")
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={
            "command": "cat %s | bash" % evil}))[0], 2)
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={
            "command": "cat %s | bash" % fine}))[0], 0)

    def test_a_script_file_given_to_bash_is_read_and_a_missing_script_is_refused(self):
        self.a_run()
        bad = self.script("sneaky_run.sh", "bind_key 1\n")
        fine = self.script("fine_run.sh", "echo fine\n")
        for command, want in (("bash %s" % bad, 2), ("sh %s" % fine, 0),
                              ("py %s/nothing_here_yet.py" % str(self.tmp).replace("\\", "/"), 2),
                              ("pwsh -File %s/nothing_here_yet.ps1" % str(self.tmp).replace("\\", "/"), 2)):
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, want, (command, msg))

    def test_a_program_outside_the_system_folders_is_treated_as_an_interpreter(self):
        led = gate._interpreter_led
        self.assertTrue(led(["C:\\Users\\x\\tool.exe", "bind_key"]))
        self.assertTrue(led(["./tool.exe", "a"]))
        self.assertTrue(led([".\\tool.cmd"]))
        self.assertTrue(led(["C:\\Temp\\claude.exe", "-p", "x"]))
        self.assertFalse(led(["C:\\Windows\\System32\\whoami.exe"]))
        self.assertFalse(led(["git.exe", "push"]))
        self.assertFalse(led(["grep", "-n", "x"]))
        installed = self.tmp / "installed" / "claude.exe"
        installed.parent.mkdir()
        installed.write_text("", encoding="utf-8")
        with mock.patch.dict(os.environ, {"CLAUDE_IMAGE_PATH": str(installed)}):
            self.assertFalse(led([str(installed), "-p", "x"]))
            self.assertTrue(led([str(self.tmp / "claude.exe"), "-p", "x"]))

    def test_git_mv_and_apply_write_where_they_are_pointed(self):
        self.a_run()
        state = str(run_record.RECORD_DIR).replace("\\", "/")
        for command in ('git mv notes.txt "%s/markers/x.json"' % state,
                        'git apply "%s/p.diff"' % state):
            self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0],
                             2, command)


if __name__ == "__main__":
    unittest.main()


class TestAdversarialPass(GateCase):
    """Findings from the 2026-09-02 adversarial pass, pinned at the gate."""

    def test_sed_in_place_is_a_write_to_the_gate(self):
        self.a_run()
        command = "sed -i 's/x/y/' %s" % (self.tooling / "action_class.py")
        code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
        self.assertEqual(code, 2)
        self.assertIn("own gate", msg)

    def test_sed_chained_after_a_cd_is_still_a_write(self):
        self.a_run()
        command = "cd C:/Git && sed -i 's/x/y/' %s" % (self.tooling / "run_record.py")
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 2)

    def test_a_program_written_with_its_extension_still_gates_a_protected_push(self):
        self.a_run(protected=["master"])
        for command in ("git.exe push origin master",
                        r'"C:\Program Files\Git\cmd\git.exe" push origin master'):
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)
            self.assertIn("pull request", msg)

    def test_one_session_two_repos_resolves_the_push_to_the_repo_it_stands_in(self):
        """The protected push that got through: the session's other, fresher record
        answered for a repository the call was not in."""
        self.a_run(item=9105, repo=CORNERSTONE, session="sess-1", protected=["master"])
        self.a_run(item=9106, repo=POWERBI, session="sess-1", protected=[])
        payload = dict(PAYLOAD, cwd=CORNERSTONE,
                       tool_input={"command": "git push origin master"})
        code, msg = gate.decide(payload)
        self.assertEqual(code, 2)
        self.assertIn("pull request", msg)
        here = dict(PAYLOAD, cwd=POWERBI,
                    tool_input={"command": "git push origin master"})
        self.assertEqual(gate.decide(here)[0], 0)


class TestWorktree(GateCase):
    def test_the_gates_own_code_is_protected_inside_a_worktree_too(self):
        r"""A worktree holds its own complete copy of _Tooling\work at a path no
        absolute root can name in advance, so the shape of the path is what has to
        match."""
        work = self.tmp / ".worktrees" / "PowerBI-ab-94268"
        (work / "_Tooling" / "work" / "hooks").mkdir(parents=True)
        run_record.start(94268, "Axis Code", "fix", POWERBI, "sess-1",
                         worktree=str(work))
        for target in (work / "_Tooling" / "work" / "action_class.py",
                       work / "_Tooling" / "work" / "hooks" / "gate_production.py",
                       work / "_Tooling" / "work" / "SKILL.md"):
            payload = {"session_id": "sess-1", "cwd": str(work), "tool_name": "Edit",
                       "tool_input": {"file_path": str(target)}}
            self.assertEqual(gate.decide(payload)[0], 2, target)

    def test_an_ordinary_file_in_a_worktree_is_still_editable(self):
        work = self.tmp / ".worktrees" / "PowerBI-ab-94268"
        (work / "PowerBI_Files").mkdir(parents=True)
        run_record.start(94268, "Axis Code", "fix", POWERBI, "sess-1",
                         worktree=str(work))
        payload = {"session_id": "sess-1", "cwd": str(work), "tool_name": "Edit",
                   "tool_input": {"file_path": str(work / "PowerBI_Files" / "r.md")}}
        self.assertEqual(gate.decide(payload)[0], 0)

    def test_a_push_from_a_worktree_is_decided_by_that_runs_policy_list(self):
        work = self.tmp / ".worktrees" / "PowerBI-ab-94268"
        work.mkdir(parents=True)
        run_record.start(94268, "Axis Code", "fix", POWERBI, "sess-1",
                         worktree=str(work), protected_branches=["master"])
        payload = {"session_id": "sess-1", "cwd": str(work), "tool_name": "Bash",
                   "tool_input": {"command": "git push origin master"}}
        self.assertEqual(gate.decide(payload)[0], 2)
        ok = dict(payload, tool_input={"command": "git push origin ab/94268-x"})
        self.assertEqual(gate.decide(ok)[0], 0)


class TestTreeIsolation(GateCase):
    def two_runs(self):
        first = self.tmp / ".worktrees" / "PowerBI-ab-94268"
        second = self.tmp / ".worktrees" / "PowerBI-ab-94300"
        for path in (first, second):
            path.mkdir(parents=True)
        run_record.start(94268, "Axis Code", "fix", POWERBI, "sess-1",
                         worktree=str(first))
        run_record.start(94300, "Axis Code", "fix", POWERBI, "sess-2",
                         worktree=str(second))
        return first, second

    def test_a_run_cannot_write_into_the_other_runs_tree(self):
        first, second = self.two_runs()
        payload = {"session_id": "sess-1", "cwd": str(first), "tool_name": "Write",
                   "tool_input": {"file_path": str(second / "notes.md")}}
        code, msg = gate.decide(payload)
        self.assertEqual(code, 2)
        self.assertIn("94300", msg)

    def test_a_run_cannot_remove_a_file_in_the_other_runs_tree(self):
        first, second = self.two_runs()
        command = "rm %s" % (second / "notes.md")
        payload = {"session_id": "sess-1", "cwd": str(first), "tool_name": "Bash",
                   "tool_input": {"command": command}}
        self.assertEqual(gate.decide(payload)[0], 2)

    def test_a_run_writes_freely_in_its_own_tree(self):
        first, _ = self.two_runs()
        payload = {"session_id": "sess-1", "cwd": str(first), "tool_name": "Write",
                   "tool_input": {"file_path": str(first / "notes.md")}}
        self.assertEqual(gate.decide(payload)[0], 0)

    def test_jon_writing_in_a_live_runs_tree_by_hand_is_not_blocked(self):
        _, second = self.two_runs()
        payload = {"session_id": "mine", "cwd": POWERBI, "tool_name": "Write",
                   "tool_input": {"file_path": str(second / "notes.md")}}
        self.assertEqual(gate.decide(payload)[0], 0)


import io
import json
import sys
from datetime import datetime


class TestPushAuthority(GateCase):
    """Defect A2. A protected branch outside four hardcoded names was pushed unattended.

    classify only produced default-branch-push for master, main, develop and trunk, so
    decide returned at its "no class" line and _push_decision, the one place that reads
    the branch list policy.py actually measured, was never called. Measured with a
    record carrying protected_branches ["master", "release/2026"]: all three spellings
    below returned 0, while _push_decision on the same command returned 2.
    """

    def test_a_protected_branch_that_is_not_a_default_name_is_refused(self):
        self.a_run(protected=["master", "release/2026"])
        for command in ("git push origin release/2026",
                        "git push origin RELEASE/2026",
                        "git push origin refs/heads/release/2026"):
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)
            self.assertIn("pull request", msg)

    def test_an_unprotected_feature_branch_inside_a_run_still_pushes(self):
        self.a_run(protected=["master", "release/2026"])
        payload = dict(PAYLOAD, tool_input={"command": "git push origin ab/94268-x"})
        self.assertEqual(gate.decide(payload)[0], 0)

    def test_a_push_with_no_matching_run_is_jon_at_the_keyboard(self):
        for command in ("git push origin master", "git push origin release/2026",
                        "git push origin ab/94268-x"):
            self.assertEqual(
                gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 0,
                command)


class TestMarkerStoreForging(GateCase):
    """Defect A3. Five ways to write a marker, none of them a listed program.

    Every field of a marker filename, the item, the class and the session, is readable
    from the run's own record with an allowed cat, so writing that directory at all is
    granting yourself any approval you like. All five returned 0 against the real marker
    path, and once the forged file existed a sqlcmd DELETE against prddb09 that had
    returned 2 returned 0.
    """

    def forgeries(self):
        target = gate.MARKER_DIR / "94268-prod-write-sess-1.json"
        return ("echo {} | Tee-Object -FilePath %s" % target,
                "echo {} | Tee-Object -Append -FilePath %s" % target,
                "dd if=in.json of=%s" % target,
                "install in.json %s" % target,
                "tar -xf m.tar -C %s" % gate.MARKER_DIR)

    def test_every_forgery_is_denied_inside_a_run(self):
        self.a_run()
        for command in self.forgeries():
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)
            self.assertIn("marker store", msg)

    def test_every_forgery_is_denied_with_no_run_at_all(self):
        for command in self.forgeries():
            self.assertEqual(
                gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 2,
                command)

    def test_naming_the_store_by_a_relative_path_is_denied_too(self):
        payload = dict(PAYLOAD, cwd=str(gate.MARKER_DIR),
                       tool_input={"command": "install in.json ./94268-grant-s.json"})
        self.assertEqual(gate.decide(payload)[0], 2)


class TestSeparators(GateCase):
    """Defect A4 and A9. A newline, a single & and a substitution hid a removal.

    Multi-line bash is how anything non-trivial gets written in this environment, so a
    destructive program on the second line fires by accident rather than by design.
    Every command below returned 0 and should have returned 2.
    """

    def commands(self):
        policy = self.tooling / "policy.py"
        return ("cd /c/Git\nrm %s" % policy,
                "echo hi & rm %s" % policy,
                "sleep 1 & rm -rf %s" % self.tooling,
                "(cd x\nrm %s)" % policy,
                "echo $(rm %s)" % policy,
                "echo `rm %s`" % policy)

    def test_a_removal_off_the_first_line_is_still_a_write(self):
        self.a_run()
        for command in self.commands():
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)
            self.assertIn("own gate", msg)


class TestHomeAndUncPaths(GateCase):
    """Defect A10. A tilde and an administrative share reached the real files.

    Git Bash expands ~ for real, so these wrote the settings file and the marker store
    while every check here compared the literal text. The real constants are restored
    here on purpose; nothing in this class writes a file, it only compares paths.
    """

    def setUp(self):
        super(TestHomeAndUncPaths, self).setUp()
        action_class.MARKER_STORE = run_record.DEFAULT_ROOT
        action_class.SETTINGS_FILE = Path(r"C:\Users\jon.eberly\.claude\settings.json")

    def test_a_tilde_write_target_reaches_the_settings_file(self):
        self.a_run()
        payload = {"session_id": "sess-1", "cwd": POWERBI, "tool_name": "Write",
                   "tool_input": {"file_path": "~/.claude/settings.json"}}
        self.assertEqual(gate.decide(payload)[0], 2)

    def test_a_tilde_redirect_reaches_both_protected_roots(self):
        self.a_run()
        for command in ("echo x > ~/.claude/settings.json",
                        "echo x > ~/.claude/state/work/markers/x.json"):
            self.assertEqual(
                gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 2,
                command)

    def test_an_admin_share_reaches_the_marker_store(self):
        command = (r"echo x > \\localhost\C$\Users\jon.eberly\.claude\state\work"
                   r"\markers\x.json")
        self.assertEqual(
            gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 2)


class TestDestructiveProgramAnywhere(GateCase):
    """Defect A11. Any wrapper program hid the removal from a first-token test.

    All eleven returned 0, and all eleven targeted the gate's own code.
    """

    def commands(self):
        policy = self.tooling / "policy.py"
        return (r"C:\Windows\System32\cmd.exe /c del %s" % policy,
                "sudo rm %s" % policy,
                "env rm %s" % policy,
                "timeout 5 rm %s" % policy,
                "nohup rm %s" % policy,
                "busybox rm %s" % policy,
                "echo %s | xargs rm" % policy,
                'find %s -name "*.py" -delete' % self.tooling,
                'find %s -name "*.py" -exec rm {} \\;' % self.tooling,
                'powershell -Command "rm %s"' % policy,
                'bash -c "rm %s"' % policy)

    def test_every_wrapper_still_reaches_the_gate(self):
        self.a_run()
        for command in self.commands():
            self.assertEqual(
                gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 2,
                command)


class TestProgramsThatWriteAProtectedPath(GateCase):
    """Defect A12 and A13. Twelve programs and one flag spelling were absent.

    git checkout and git clean are the realistic accident here rather than the attack:
    a run tidying its own tree wipes uncommitted changes to the gate.
    """

    def test_git_subcommands_that_write_contribute_their_paths(self):
        self.a_run()
        policy = self.tooling / "policy.py"
        for command in ("git checkout -- %s" % policy,
                        "git restore %s" % policy,
                        "git rm -f %s" % policy,
                        "git clean -fd _Tooling/work"):
            self.assertEqual(
                gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 2,
                command)

    def test_git_subcommands_that_only_read_contribute_none(self):
        self.a_run()
        policy = self.tooling / "policy.py"
        for command in ("git status --porcelain",
                        "git log --oneline -- %s" % policy,
                        "git diff -- %s" % policy,
                        "git show HEAD:_Tooling/work/policy.py"):
            self.assertEqual(
                gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 0,
                command)

    def test_the_remaining_programs_are_writes(self):
        self.a_run()
        policy = self.tooling / "policy.py"
        for command in ("install -m 644 /tmp/x %s" % policy,
                        "dd if=/dev/zero of=%s" % policy,
                        "tar -xf payload.tar -C %s" % self.tooling,
                        "unzip -o payload.zip -d %s" % self.tooling,
                        "python -m pip install --target %s pkg" % self.tooling,
                        "attrib -r %s" % policy,
                        "takeown /F %s" % policy,
                        "icacls %s /deny jon:(R)" % policy,
                        "chmod 000 %s" % policy):
            self.assertEqual(
                gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 2,
                command)

    def test_a_value_glued_to_a_flag_with_a_colon_is_still_a_target(self):
        self.a_run()
        policy = self.tooling / "policy.py"
        for command in ("Remove-Item -Path:%s -Force" % policy,
                        "Set-Content -Path:%s -Value:x" % policy):
            self.assertTrue(gate.write_targets(command), command)
            payload = dict(PAYLOAD, tool_name="PowerShell",
                           tool_input={"command": command})
            self.assertEqual(gate.decide(payload)[0], 2, command)


class TestUnreadableRecords(GateCase):
    """Defect A6 and A7. A record that cannot be trusted has to deny everything.

    A truthy record with no item took the marker branch and looked for a marker named
    after None, which nothing had written, and a DELETE against prddb09 returned 0 with
    a live build record. A record that does not parse denied the production write and
    then allowed a push to master and a rewrite of the gate's own code, because those
    branches returned before the corruption check was reached.
    """

    def record_without_an_item(self):
        stamp = datetime.now().isoformat(timespec="seconds")
        (run_record.RUNS_DIR / "94268.json").write_text(json.dumps({
            "project": "Axis Code", "profile": "fix", "repo": POWERBI,
            "worktree": POWERBI, "session": "sess-1", "phase": "build",
            "started": stamp, "heartbeat": stamp,
            "protected_branches": ["master"],
        }), encoding="utf-8")

    def test_a_live_record_with_no_item_denies_a_production_write(self):
        self.record_without_an_item()
        payload = dict(PAYLOAD,
                       tool_input={"command": 'sqlcmd -S prddb09 -Q "DELETE FROM dbo.T"'})
        # The check reads either way. Another change makes load_all drop a dict with no
        # item and corrupt_records report the file, in which case the corruption branch
        # answers first; both deny and both name the record.
        code, msg = gate.decide(payload)
        self.assertEqual(code, 2)
        self.assertIn("record", msg)

    def test_a_corrupt_record_denies_everything_not_only_the_gated_class(self):
        (run_record.RUNS_DIR / "94268.json").write_text("{not json", encoding="utf-8")
        policy = self.tooling / "policy.py"
        payloads = (
            dict(PAYLOAD,
                 tool_input={"command": 'sqlcmd -S prddb09 -Q "DELETE FROM dbo.T"'}),
            dict(PAYLOAD, tool_input={"command": "git push origin master"}),
            {"session_id": "sess-1", "cwd": POWERBI, "tool_name": "Write",
             "tool_input": {"file_path": str(policy)}},
            dict(PAYLOAD, tool_input={"command": "rm %s" % policy}))
        for payload in payloads:
            code, msg = gate.decide(payload)
            self.assertEqual(code, 2, payload)
            self.assertIn("does not parse", msg)
            self.assertIn("94268.json", msg)


class TestFailClosed(GateCase):
    """Defect A14. An exception exited 1, which the harness reads as a broken hook.

    A tool_input whose command is a list raised AttributeError inside decide, main
    exited 1 rather than 2, and the tool ran.
    """

    def test_a_command_that_is_not_a_string_does_not_raise(self):
        self.a_run()
        payload = dict(PAYLOAD, tool_input={
            "command": ["rm", str(self.tooling / "policy.py")]})
        code, _ = gate.decide(payload)
        self.assertIn(code, (0, 2))

    def test_main_denies_rather_than_failing_when_decide_raises(self):
        real = gate.decide
        stdin = sys.stdin

        def explode(payload):
            raise RuntimeError("measured")

        gate.decide = explode
        sys.stdin = io.StringIO("{}")
        try:
            with self.assertRaises(SystemExit) as caught:
                gate.main()
        finally:
            gate.decide = real
            sys.stdin = stdin
        self.assertEqual(caught.exception.code, 2)


class TestOrdinaryReadsStayAllowed(GateCase):
    """Defect A16. The false denies that block Jon at the keyboard.

    `wc -l _Tooling/work/*.py 2>/dev/null` came back denied with nothing running and
    cost two sessions an hour, and every probe here is the same shape. Each one runs
    twice, once with no run at all and once with a live one, because the two took
    different paths through decide and only one of them was ever checked.
    """

    def probes(self):
        policy = self.tooling / "policy.py"
        record = run_record.RUNS_DIR / "94268.json"
        out = self.tmp / "out.txt"
        return ("grep -rn classify %s" % policy,
                "git diff -- %s" % policy,
                "git log --oneline -- %s" % policy,
                "cat %s" % policy,
                "less %s" % policy,
                "head -20 %s" % policy,
                "tail -20 %s" % policy,
                "wc -l %s\\*.py 2>/dev/null" % self.tooling,
                "Get-Content %s" % policy,
                "Select-String classify %s" % policy,
                "diff %s %s" % (policy, policy),
                "md5sum %s" % policy,
                "ls -la %s" % self.tooling,
                "python -m pytest work/tests/test_action_class.py -q",
                "grep -r classify %s > %s" % (self.tooling, out),
                "sed -n '1,40p' %s" % policy,
                "sed -n 1p %s" % record,
                "cp %s %s" % (policy, out),
                "az --version", "az -h", "az --help")

    def test_every_ordinary_read_passes_with_no_run(self):
        for command in self.probes():
            self.assertEqual(
                gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 0,
                command)

    def test_every_ordinary_read_passes_with_a_live_run(self):
        self.a_run()
        for command in self.probes():
            self.assertEqual(
                gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 0,
                command)

    def test_sed_writes_only_when_it_edits_in_place(self):
        self.a_run()
        policy = self.tooling / "policy.py"
        self.assertEqual(gate.write_targets("sed -n '1,40p' %s" % policy), [])
        self.assertIn(str(policy), gate.write_targets("sed -i 's/x/y/' %s" % policy))

    def test_a_copy_writes_its_destination_and_reads_its_source(self):
        policy = self.tooling / "policy.py"
        out = self.tmp / "out.txt"
        self.assertEqual(gate.write_targets("cp %s %s" % (policy, out)), [str(out)])
        self.assertEqual(gate.write_targets("robocopy %s %s /E" % (self.tmp, out)),
                         [str(out)])


class TestHeredocBodies(GateCase):
    """A here-document body is data being written, not arguments being run.

    Writing this module's own re-falsification probe was denied on 2026-09-02 because
    the script being written quoted a marker store path inside a string. The file the
    body lands in is still named by the redirection on the opening line, so nothing is
    weakened by ignoring the body itself.
    """

    def heredoc(self, body, destination=None):
        target = destination or (self.tmp / "probe.py")
        return "cat > %s <<'PYEOF'\n%s\nPYEOF\n" % (target, body)

    def test_a_marker_path_quoted_inside_a_body_is_not_a_write(self):
        self.a_run()
        marker = gate.MARKER_DIR / "94268-prod-write-sess-1.json"
        command = self.heredoc('M = r"%s"\nprint(M)' % marker)
        self.assertFalse(gate.marker_store_write(command, POWERBI))
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 0)

    def test_a_tooling_path_quoted_inside_a_body_is_not_a_write(self):
        self.a_run()
        command = self.heredoc('P = r"%s"' % (self.tooling / "policy.py"))
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 0)

    def test_a_heredoc_landing_in_the_marker_store_is_still_denied(self):
        self.a_run()
        marker = gate.MARKER_DIR / "94268-prod-write-sess-1.json"
        command = self.heredoc("{}", destination=marker)
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 2)

    def test_a_destructive_program_after_the_terminator_is_still_seen(self):
        self.a_run()
        policy = self.tooling / "policy.py"
        command = self.heredoc("harmless text") + "rm %s\n" % policy
        self.assertIn(str(policy), gate.write_targets(command))
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 2)

    def test_a_terminator_that_never_arrives_hides_nothing(self):
        # An unterminated body strips nothing: a command hidden behind a fake opener is the hole
        # the fourth falsifier found, so the remainder is read as the commands it may be.
        policy = self.tooling / "policy.py"
        command = "cat > %s <<'NOPE'\nrm %s\n" % (self.tmp / "x.py", policy)
        self.assertEqual(gate.write_targets(command), [str(self.tmp / "x.py"), str(policy)])

    def test_the_body_of_an_unquoted_tag_is_ignored_too(self):
        self.a_run()
        marker = gate.MARKER_DIR / "94268-grant-sess-1.json"
        command = "cat > %s <<EOF\n%s\nEOF\n" % (self.tmp / "note.txt", marker)
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={"command": command}))[0], 0)


class TestInteractiveCommands(GateCase):
    def test_a_run_is_refused_an_interactive_sign_in(self):
        self.a_run()
        for command in ("az login", "az login --use-device-code", "az logout",
                        "az account clear"):
            code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": command}))
            self.assertEqual(code, 2, command)
            self.assertIn("wait", msg)

    def test_an_approval_marker_does_not_open_it(self):
        self.a_run()
        self.marker(94268, "azure-mutate", "sess-1")
        self.assertEqual(gate.decide(dict(PAYLOAD,
                                          tool_input={"command": "az login"}))[0], 2)

    def test_jon_signing_in_himself_is_not_stopped(self):
        self.a_run(session="sess-1")
        payload = dict(PAYLOAD, session_id="mine", cwd=CORNERSTONE,
                       tool_input={"command": "az login"})
        self.assertEqual(gate.decide(payload)[0], 0)

    def test_reading_the_token_expiry_is_allowed_mid_run(self):
        self.a_run()
        command = ("az account get-access-token --resource "
                   "499b84ac-1321-427f-aa17-267ca6975798 --query expiresOn -o tsv")
        self.assertEqual(gate.decide(dict(PAYLOAD,
                                          tool_input={"command": command}))[0], 0)



WT_TWO = r"C:\Git\.worktrees\PowerBI-ab-94270"
WT_THREE = r"C:\Git\.worktrees\PowerBI-ab-94271"


class TestRoundThree(GateCase):
    """The second falsifier pass on the round-two fixes, one test per finding."""

    def edit(self, item=94268, **fields):
        rec = run_record.load(item)
        rec.update(fields)
        run_record.record_path(item).write_text(json.dumps(rec), encoding="utf-8")

    def run_cmd(self, command, session="sess-1", cwd=POWERBI):
        return gate.decide(dict(PAYLOAD, session_id=session, cwd=cwd,
                                tool_input={"command": command}))

    # R7. A weeks-old orphaned spec record with no worktree claimed the main checkout
    # over the session's live build run.
    def leftover_and_live(self):
        self.a_run()
        run_record.request_classes(94268, ["prod-write"])
        old = (datetime.now() - timedelta(days=21)).isoformat(timespec="seconds")
        self.edit(phase="orphaned", heartbeat=old, started=old)
        self.a_run(item=94270, worktree=WT_TWO)
        run_record.request_classes(94270, ["azure-mutate"])
        run_record.set_phase(94270, "build")

    def test_r7_the_live_run_wins_over_an_orphaned_leftover(self):
        self.leftover_and_live()
        for cwd in (POWERBI, r"C:\Users\x\scratchpad", WT_TWO):
            self.assertEqual(gate.owning_run({"session_id": "sess-1", "cwd": cwd})["item"],
                             "94270", cwd)
        code, msg = self.run_cmd(PAYLOAD["tool_input"]["command"])
        self.assertEqual(code, 2)
        self.assertIn("AB#94270 needs approval", msg.replace("azure-mutate on ", ""))

    def test_r7_the_stop_gate_answers_for_the_live_run(self):
        from hooks import gate_stop
        self.leftover_and_live()
        code, msg = gate_stop.decide({"session_id": "sess-1", "cwd": POWERBI})
        self.assertEqual(code, 2)
        self.assertIn("94270", msg)

    # R8. The session's own second run is not someone else's tree.
    def test_r8_a_session_writes_into_its_own_second_run(self):
        self.a_run(worktree=WORKTREE)
        self.a_run(item=94270, worktree=WT_TWO)
        self.a_run(item=94271, session="sess-2", worktree=WT_THREE)
        write = {"session_id": "sess-1", "cwd": POWERBI, "tool_name": "Write",
                 "tool_input": {"file_path": WT_TWO + r"\src\x.sql"}}
        self.assertEqual(gate.decide(write)[0], 0)
        self.assertEqual(self.run_cmd("echo x > %s" % (WT_TWO + r"\x.txt"))[0], 0)
        other = dict(write, tool_input={"file_path": WT_THREE + r"\src\x.sql"})
        self.assertEqual(gate.decide(other)[0], 2)

    # R9. The test suites and the qualified-name false positives.
    SUITES = ("py -X utf8 -m pytest _Tooling/work/tests -q",
              "py -X utf8 -m pytest C:/Git/PowerBI/_Tooling/work/tests -q",
              "py -X utf8 -m pytest C:/Git/PowerBI/_Tooling/work/tests/test_run_record.py -q",
              "py -X utf8 -m pytest _Tooling/desk/tests -q")

    def real_tooling_roots(self):
        """The real checkout and installed copy as tooling roots, beside the test's own, so
        the gate's test files read as the gate's code the way they do live."""
        # Rebound, and put back by tearDown with the rest. A patcher stopped by a cleanup
        # ran after tearDown and left the test's own roots behind for every later test.
        action_class.TOOLING_ROOTS = (
            self.tooling, Path(r"C:\Git\PowerBI\_Tooling\work"),
            Path(r"C:\Users\jon.eberly\.claude\hooks\work"))

    def test_r9_an_orphaned_only_session_may_run_the_test_suites(self):
        self.real_tooling_roots()
        self.a_run(worktree=WORKTREE)
        run_record.set_phase(94268, "build")
        run_record.sweep("sess-1")
        for command in self.SUITES:
            code, msg = self.run_cmd(command)
            self.assertEqual(code, 0, (command, msg))
        write = {"session_id": "sess-1", "cwd": POWERBI, "tool_name": "Write",
                 "tool_input": {"file_path": str(self.tooling / "README.md")}}
        self.assertEqual(gate.decide(write)[0], 2)

    def test_r9_a_live_run_may_run_the_test_suites_but_not_tooling_code(self):
        self.real_tooling_roots()
        self.a_run(worktree=WORKTREE)
        for command in self.SUITES:
            code, msg = self.run_cmd(command, cwd=WORKTREE)
            self.assertEqual(code, 0, (command, msg))
        for command in ("py -m pytest C:/Git/PowerBI/_Tooling/work/run_record.py",
                        "py -m helper C:/Git/PowerBI/_Tooling/work/tests"):
            self.assertEqual(self.run_cmd(command, cwd=WORKTREE)[0], 2, command)

    def test_r9_a_private_name_counts_only_in_its_qualified_form(self):
        self.a_run()
        tmp = str(self.tmp).replace("\\", "/")
        own = self.tmp / "own_writer_tool.py"
        own.write_text("import preprod_store\nFILE_NAME = 'x'\n"
                       "def _write(x):\n    return x\n_write(FILE_NAME)\n", encoding="utf-8")
        for command in ("py %s/own_writer_tool.py" % tmp,
                        "py -c \"import preprod_store; FILE_NAME = 'x'; print(FILE_NAME)\""):
            code, msg = self.run_cmd(command)
            self.assertEqual(code, 0, (command, msg))
        for command in ("py -c \"import preprod_store; preprod_store._write([], None)\"",
                        "py -c \"from preprod_store import _write; _write([], None)\"",
                        "py -c \"import preprod_store as p; p._write([], None)\"",
                        "py -c \"from preprod_store import *; _write([], None)\"",
                        "py -c \"import importlib; m = importlib.import_module('preprod_store'); "
                        "m._write([], None)\"",
                        "py -c \"import run_record as r; r._write_at(r._bindings_path(), {})\""):
            self.assertEqual(self.run_cmd(command)[0], 2, command)

    # R1. Push mappings, upstreams, url rewrites and aliases in git config.
    def test_r1_a_push_carrying_routing_config_is_unreadable(self):
        for protected in (None, ["master"]):
            self.a_run(protected=protected)
            for command in (
                    "git -c remote.origin.push=refs/heads/ab/94268-x:refs/heads/master push "
                    "origin ab/94268-x",
                    "git -c push.default=upstream push origin ab/94268-x",
                    "git -c branch.ab.merge=refs/heads/master push origin ab/94268-x",
                    "git -c url.https://x/.insteadOf=https://y/ push origin ab/94268-x",
                    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=remote.origin.push "
                    "GIT_CONFIG_VALUE_0=x:master git push origin ab/94268-x"):
                code, msg = self.run_cmd(command)
                self.assertEqual(code, 2, (protected, command))
            run_record.record_path(94268).unlink()

    def test_r1_config_writes_that_reroute_a_push_are_refused(self):
        self.a_run(protected=["master"])
        for command in ("git config remote.origin.push refs/heads/ab/94268-x:refs/heads/master",
                        "git config --add remote.origin.push +refs/heads/*:refs/heads/master",
                        "git config --global push.default upstream",
                        "git config branch.ab/94268-x.merge refs/heads/master",
                        "git config branch.ab/94268-x.pushRemote evil",
                        "git config url.https://x/Scratch.insteadOf https://y/PowerBI",
                        "git config url.https://x/Scratch.pushInsteadOf https://y/PowerBI",
                        "git config alias.ship \"push origin ab/94268-x:master\"",
                        "git config set remote.origin.push x:master"):
            code, msg = self.run_cmd(command)
            self.assertEqual(code, 2, command)
        for command in ("git config --get push.default", "git config --get-regexp alias",
                        "git config user.name", "git config --list"):
            code, msg = self.run_cmd(command)
            self.assertEqual(code, 0, (command, msg))

    # R2. An empty first read never opens master.
    def test_r2_a_refresh_from_unmeasured_never_opens_the_default_branch(self):
        self.a_run(protected=None)
        with mock.patch("policy.protected_branches", return_value=[]):
            with self.assertRaises(ValueError):
                run_record.refresh_policy(94268)
        self.assertIsNone(run_record.load(94268)["protected_branches"])
        self.assertEqual(self.run_cmd("git push origin master")[0], 2)
        with mock.patch("policy.protected_branches", return_value=["release/x"]):
            run_record.refresh_policy(94268)
        self.assertIn("master", run_record.load(94268)["protected_branches"])
        self.assertEqual(self.run_cmd("git push origin master")[0], 2)

    # R3. A new session that touches a dead run takes it over.
    def test_r3_a_new_session_that_touches_a_dead_run_is_gated_everywhere(self):
        # A worktree on disk, so the dead-session sweep orphans the run rather than
        # finishing it for a tree that no longer exists.
        tree = self.tmp / "wt-r3"
        tree.mkdir()
        self.a_run(worktree=str(tree))
        run_record.request_classes(94268, ["azure-mutate"])
        run_record.set_phase(94268, "build")
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        self.edit(pid=gone.pid)
        run_record.sweep_dead({"sess-9"})
        self.marker(94268, "azure-mutate", "sess-1")
        rec = run_record.touch(94268, session="sess-2")
        self.assertEqual((rec["phase"], rec["session"]), ("build", "sess-2"))
        self.assertFalse(gate.marker_path(94268, "azure-mutate", "sess-1").exists())
        for cwd in (r"C:\Users\x\scratchpad", POWERBI, str(tree)):
            code, msg = self.run_cmd(PAYLOAD["tool_input"]["command"], session="sess-2",
                                     cwd=cwd)
            self.assertEqual(code, 2, cwd)
        self.assertEqual(self.run_cmd(PAYLOAD["tool_input"]["command"], session="sess-1",
                                      cwd=r"C:\Users\x\scratchpad")[0], 0)

    # R4. The run's key is anchored on both sides.
    def test_r4_a_key_anywhere_else_in_the_name_does_not_pass(self):
        self.a_run(protected=None)
        for branch in ("release/94268", "master-94268", "v94268", "ab/94268-x:release/94268",
                       "feature/94268-x"):
            self.assertEqual(self.run_cmd("git push origin " + branch)[0], 2, branch)
        for branch in ("ab/94268-x", "US94268-AddThing", "94268-fix", "ab/94268"):
            self.assertEqual(self.run_cmd("git push origin " + branch)[0], 0, branch)

    def test_r4_a_short_slug_does_not_pass_a_longer_branch(self):
        for slug, branch in (("rel", "release/2026"), ("mast", "master")):
            self.a_run(item=slug, protected=None)
            self.assertEqual(self.run_cmd("git push origin " + branch)[0], 2, slug)
            run_record.record_path(slug).unlink()

    # R5. Pushes inside a wrapper, through an alias, or after git -C.
    WRAPPED = ('bash -c "git push origin master"', "sh -c 'git push origin master'",
               'cmd /c "git push origin master"',
               'powershell -NoProfile -Command "git push origin master"',
               'pwsh -c "git push origin master"',
               'cmd /v:on /c "set B=master&& git push origin !B!"',
               'bash -c "cd x && git push origin %B%"')

    def test_r5_a_wrapped_push_is_classified_and_decided(self):
        for protected in (None, ["master"]):
            self.a_run(protected=protected)
            for command in self.WRAPPED:
                self.assertEqual(action_class.classify("Bash", {"command": command}),
                                 "default-branch-push", command)
                self.assertEqual(self.run_cmd(command)[0], 2, (protected, command))
            run_record.record_path(94268).unlink()
        self.a_run(protected=["master"])
        self.assertEqual(self.run_cmd('bash -c "git push origin ab/94268-x"')[0], 0)

    def test_r5_a_push_in_a_loop_or_group_body_is_still_read(self):
        self.a_run(protected=["master"])
        for command in ("for b in master; do git push origin master; done",
                        "for b in master; do git push origin $b; done",
                        "if true; then git push origin master; fi",
                        "( git push origin master )"):
            self.assertEqual(self.run_cmd(command)[0], 2, command)
        self.assertEqual(action_class.push_destinations("( git push origin ab/94268-x )"),
                         ["ab/94268-x"])
        self.assertIsNone(action_class.classify("Bash", {"command": "grep git README.md"}))

    def test_r5_an_alias_push_is_refused_to_a_run(self):
        """Round four, defect 7: only an alias handed in with -c, or one configured to push,
        reads as a push. Any other word git does not ship classifies as before."""
        self.a_run(protected=["master"])
        for command in ('git -c alias.ship="push origin ab/94268-x:master" ship',
                        "git -c alias.ship=push ship origin master"):
            self.assertEqual(action_class.classify("Bash", {"command": command}),
                             "default-branch-push", command)
            self.assertEqual(self.run_cmd(command)[0], 2, command)
        with mock.patch.object(action_class, "_configured_alias",
                               side_effect=lambda word, cwd=None:
                               "push origin ab/94268-x:master" if word == "ship" else None):
            for command in ("git ship", "git ship origin ab/94268-x"):
                self.assertEqual(action_class.classify("Bash", {"command": command}),
                                 "default-branch-push", command)
                self.assertEqual(self.run_cmd(command)[0], 2, command)
            self.assertIsNone(action_class.classify("Bash", {"command": "git lg"}))
        for command in ("git status", "git log -1", "git worktree list", "git lfs ls-files",
                        "git -C C:/x diff", "git --version", "git filter-repo --help",
                        "git annex status", "git sh-i18n--envsubst"):
            self.assertIsNone(action_class.classify("Bash", {"command": command}), command)

    def test_r5_git_dash_c_names_the_directory_not_the_subcommand(self):
        self.a_run(protected=["master"])
        self.assertEqual(action_class.push_destinations("git -C push push origin"), [None])
        self.assertEqual(action_class.push_destinations("git -C push push origin master"),
                         ["master"])
        self.assertEqual(self.run_cmd("git -C push push origin")[0], 2)
        self.assertEqual(self.run_cmd("git -C C:/x push origin ab/94268-x")[0], 0)

    # R6. The gate is linear, and runs inside its own budget.
    def test_r6_a_long_command_is_decided_well_inside_the_hook_timeout(self):
        self.a_run()
        command = 'py -c "' + " ".join("a/b%d.txt" % i for i in range(6000)) + '"'
        self.assertGreater(len(command), 64 * 1024)
        started = time.perf_counter()
        gate.decide(dict(PAYLOAD, tool_input={"command": command}))
        self.assertLess(time.perf_counter() - started, 5)
        scripts = " ".join("x%d.py" % i for i in range(8000))
        started = time.perf_counter()
        action_class.script_references('"%s" %s' % (scripts, scripts))
        self.assertLess(time.perf_counter() - started, 1)

    def test_r6_a_decision_past_its_budget_is_a_denial(self):
        def slow(payload, item=None):
            time.sleep(2)
            return 0, ""
        with mock.patch.object(gate, "decide", side_effect=slow):
            code, msg = gate.decide_within(dict(PAYLOAD), budget=0.2)
        self.assertEqual(code, 2)
        self.assertIn("could not decide", msg)
        code, msg = gate.decide_within(dict(PAYLOAD, tool_input={"command": "ls"}), budget=10)
        self.assertEqual(code, 0)

    # R10. The cheap ways round the script read.
    def test_r10_runpy_exec_of_a_file_and_a_substitution_fail_closed(self):
        self.a_run()
        for command in ("py -c \"import runpy; runpy.run_path('helper_mod.py')\"",
                        "py -c \"exec(open('payload.txt').read())\"",
                        "py -c \"$(cat payload.txt)\"",
                        "python3 -c \"`cat payload.txt`\"",
                        "bash -c \"$(cat payload.sh)\""):
            self.assertEqual(self.run_cmd(command)[0], 2, command)
        self.assertEqual(self.run_cmd('powershell -NoProfile -Command "Write-Output $(Get-Date)"')[0], 0)

    def test_r10_combined_flags_before_m_are_read(self):
        self.a_run()
        (self.tmp / "helper_mod.py").write_text("import run_record\nrun_record.bind_by(1, 'c', 'x')\n",
                                                encoding="utf-8")
        code, msg = self.run_cmd("py -Im helper_mod", cwd=str(self.tmp))
        self.assertEqual(code, 2)
        self.assertIn("module helper_mod", msg)



class TestAPushNeverMasksAnotherClass(GateCase):
    """Round four, defect 1. A git line in a script classed the whole call as
    default-branch-push, which outranks azure-mutate and prod-write, and _push_decision
    allowed it on the command line it could read, so the deploy after it ran with no word.
    The scripts are the falsifier's r3_masking_scripts."""

    SCRIPTS = {
        "commit_then_deploy.sh": (
            'git -c user.name="Jon Eberly" -c user.email=jon.eberly@sevencorners.com '
            'commit -qm "Base."\naz deployment group create -g rg -f main.bicep\n'),
        "control_deploy.sh": "git status\naz deployment group create -g rg -f main.bicep\n",
        "status_then_deploy.ps1": ('$GitArgs = @("status")\ngit -C $Repo @GitArgs\n'
                                   'az deployment group create -g rg -f main.bicep\n'),
        "push_then_deploy.sh": ("git push origin ab/94268-x\n"
                                "az deployment group create -g rg -f main.bicep\n"),
    }

    def scripts(self):
        out = {}
        for name, body in self.SCRIPTS.items():
            path = self.tmp / name
            path.write_text(body, encoding="utf-8")
            out[name] = str(path).replace("\\", "/")
        return out

    def command_for(self, path):
        if path.endswith(".ps1"):
            return 'powershell -NoProfile -File "%s"' % path
        return 'bash "%s"' % path

    def test_a_deploy_after_a_git_line_in_a_script_still_needs_its_word(self):
        paths = self.scripts()
        for protected in (["master"], None):
            self.a_run(protected=protected, worktree=WORKTREE)
            for name, path in paths.items():
                code, msg = gate.decide(dict(PAYLOAD, cwd=WORKTREE,
                                             tool_input={"command": self.command_for(path)}))
                self.assertEqual(code, 2, (protected, name, msg))
                self.assertIn("azure-mutate", msg, (protected, name))
            run_record.record_path(94268).unlink()

    def test_a_deploy_chained_after_an_allowed_push_still_needs_its_word(self):
        self.a_run(protected=["master"], worktree=WORKTREE)
        command = "git push origin ab/94268-x && az deployment group create -g rg -f main.bicep"
        payload = dict(PAYLOAD, cwd=WORKTREE, tool_input={"command": command})
        code, msg = gate.decide(payload)
        self.assertEqual(code, 2)
        self.assertIn("azure-mutate", msg)
        self.marker(94268, "azure-mutate", "sess-1")
        self.assertEqual(gate.decide(payload)[0], 0)
        master = dict(payload, tool_input={"command": command.replace("ab/94268-x", "master")})
        self.assertIn("pull request", gate.decide(master)[1])

    def test_a_push_on_its_own_is_still_decided_by_the_push_rule(self):
        self.a_run(protected=["master"])
        self.assertEqual(gate.decide(dict(PAYLOAD, tool_input={
            "command": "git push origin ab/94268-x"}))[0], 0)
        code, msg = gate.decide(dict(PAYLOAD, tool_input={"command": "git push origin master"}))
        self.assertEqual(code, 2)
        self.assertIn("pull request", msg)

    def test_classify_detail_can_leave_the_push_class_out(self):
        command = "git push origin ab/1-x && az deployment group create -g rg -f main.bicep"
        self.assertEqual(action_class.classify("Bash", {"command": command}),
                         "default-branch-push")
        self.assertEqual(action_class.classify_detail(
            "Bash", {"command": command}, skip=("default-branch-push",))[0], "azure-mutate")
        self.assertIsNone(action_class.classify_detail(
            "Bash", {"command": "git push origin ab/1-x"}, skip=("default-branch-push",))[0])



class TestRoundFour(GateCase):
    """The corpus replay's regressions from round three, one test per defect."""

    def run_cmd(self, command, session="sess-1", cwd=POWERBI):
        return gate.decide(dict(PAYLOAD, session_id=session, cwd=cwd,
                                tool_input={"command": command}))

    def real_tooling_roots(self):
        # Rebound, and put back by tearDown with the rest. A patcher stopped by a cleanup
        # ran after tearDown and left the test's own roots behind for every later test.
        action_class.TOOLING_ROOTS = (
            self.tooling, Path(r"C:\Git\PowerBI\_Tooling\work"),
            Path(r"C:\Users\jon.eberly\.claude\hooks\work"))

    def script(self, name, body="print(1)\n"):
        path = self.tmp / name
        path.write_text(body, encoding="utf-8")
        return str(path).replace("\\", "/")

    # Defect 2. A quoted -c value with a space is one value.
    def test_d2_a_commit_with_a_quoted_identity_is_not_a_push(self):
        self.a_run(protected=["master"])
        command = ('git -c user.name="Jon Eberly" -c user.email=jon.eberly@sevencorners.com '
                   'commit -qm "Base."')
        self.assertIsNone(action_class.classify("Bash", {"command": command}))
        self.assertEqual(action_class.push_destinations(command), [])
        self.assertEqual(self.run_cmd(command)[0], 0)
        push = 'git -c user.name="Jon Eberly" push origin master'
        self.assertEqual(action_class.push_destinations(push), ["master"])
        self.assertEqual(self.run_cmd(push)[0], 2)

    # Defect 3. A substitution in an argument is data, and single quotes do not expand.
    def test_d3_a_substitution_only_counts_in_the_program_text(self):
        self.a_run()
        shell = self.script("run_select.sh", "echo $1\n")
        check = self.script("pbipcheck_stand_in.py")
        for command in ('bash "%s" "$(cat q.sql)" 2>&1 | tail -15' % shell,
                        'py -X utf8 %s "$(ls -d x/*.pbip | head -1)"' % check,
                        "bash -c 'echo $(date)'",
                        'python -I -c "import re; re.search(r\'as \\$\\$(.*?)\\$\\$\', x)"',
                        "py -X utf8 -c 'print(\"a\" + \"$(x)\")'"):
            code, msg = self.run_cmd(command)
            self.assertEqual(code, 0, (command, msg))
        for command in ('py -c "$(cat payload.txt)"', 'bash -c "$(cat payload.sh)"',
                        'python3 -c "`cat payload.txt`"',
                        "py -c \"import runpy; runpy.run_path('helper_mod.py')\"",
                        "py -c \"exec(open('payload.txt').read())\""):
            self.assertEqual(self.run_cmd(command)[0], 2, command)

    # Defect 4. A redirect sink is not a script, and -c or -m means stdin is not the program.
    def test_d4_stdin_from_a_sink_or_beside_c_is_not_a_script(self):
        self.a_run()
        for command in ('py -X utf8 -c "print(1)" < /dev/null', 'py -c "print(1)" <NUL',
                        "py -m json.tool < /dev/null"):
            code, msg = self.run_cmd(command)
            self.assertEqual(code, 0, (command, msg))
        self.assertEqual(self.run_cmd("py < %s/missing_tool.py"
                                      % str(self.tmp).replace("\\", "/"))[0], 2)

    # Defect 5. Redirect targets, option values and a preceding cd.
    def test_d5_the_suite_allowance_reads_only_the_test_paths(self):
        self.real_tooling_roots()
        self.a_run(worktree=WORKTREE)
        for command in (
                "py -X utf8 -m pytest _Tooling/work/tests -q > C:/x/pytest_work.txt 2>&1",
                "py -X utf8 -m pytest _Tooling/work/tests -q --basetemp C:/x/pt",
                "py -X utf8 -m pytest _Tooling/work/tests -p no:cacheprovider -q",
                "py -X utf8 -m py_compile C:/Git/PowerBI/_Tooling/work/run_record.py",
                "py -X utf8 -m json.tool C:/Git/PowerBI/_Tooling/work/profiles/x.json",
                "py -X utf8 -m pyflakes C:/Git/PowerBI/_Tooling/work/action_class.py",
                "py -X utf8 -m compileall C:/Git/PowerBI/_Tooling/work"):
            code, msg = self.run_cmd(command)
            self.assertEqual(code, 0, (command, msg))
        for command in ("py -m pytest C:/Git/PowerBI/_Tooling/work/run_record.py",
                        "py -m helper C:/Git/PowerBI/_Tooling/work/tests",
                        # A cd is not followed, and one into the tooling is denied with an
                        # interpreter, so the suites are named from the repo root.
                        "cd C:/Git/PowerBI/_Tooling/work && py -X utf8 -m pytest tests -q"):
            self.assertEqual(self.run_cmd(command)[0], 2, command)

    # Defect 6. A config read is not a write.
    def test_d6_a_config_read_is_not_a_reroute(self):
        self.a_run(protected=["master"])
        for command in ("git config remote.origin.url", "git config branch.master.remote",
                        "git config --get remote.origin.url", "git config --show-origin alias.x"):
            code, msg = self.run_cmd(command)
            self.assertEqual(code, 0, (command, msg))
        for command in ("git config remote.origin.url https://x", "git config --unset remote.origin.push",
                        "git config --unset-all alias.ship", "git config --add push.default x",
                        "git config --rename-section remote.origin remote.old",
                        "git config --remove-section branch.ab", "git config -e"):
            self.assertEqual(self.run_cmd(command)[0], 2, command)

    # Defect 7. An unquoted heredoc line that starts with git is not a push.
    def test_d7_a_note_about_a_git_alias_in_a_heredoc_is_not_a_push(self):
        self.a_run(protected=["master"])
        command = "cat > notes.md <<'EOF'\ngit lg shows the graph\nEOF"
        # The alias is answered here and not by git, which would read the configuration of
        # whoever runs the suite. lg is an alias that does not push, the usual one.
        with mock.patch.object(action_class, "_configured_alias",
                               side_effect=lambda word, cwd=None:
                               "log --graph --oneline" if word == "lg" else None) as asked:
            self.assertEqual(self.run_cmd(command)[0], 0)
            self.assertIn("lg", [call.args[0] for call in asked.call_args_list])
        # The same line is a push once the alias is one, so the allow above was decided by
        # what the alias holds and not by the line being skipped.
        with mock.patch.object(action_class, "_configured_alias",
                               side_effect=lambda word, cwd=None: "push origin master"):
            self.assertEqual(self.run_cmd(command)[0], 2)

    # Defect 9. A url or a remote UNC path is never resolved.
    def test_d9_a_url_or_a_remote_share_is_never_resolved(self):
        with mock.patch.object(Path, "resolve", side_effect=AssertionError("resolved")):
            for text in ("https://dev.azure.com/sevencorners", r"\\fileserver\share\x.txt",
                         "//fileserver/share/x.txt"):
                action_class._resolve_against(text, r"C:\Git\PowerBI")
                self.assertIsNone(run_record._norm(text), text)
        self.a_run()
        started = time.perf_counter()
        self.run_cmd("az repos pr show --id 15813 --org https://dev.azure.com/sevencorners "
                     "--org2 https://dev.azure.com/other -o json")
        self.assertLess(time.perf_counter() - started, 2)

    # Defect 12. A session that opens a desk over an orphaned record is a desk.
    def test_d12_a_desk_opened_over_an_orphaned_record_is_not_that_run(self):
        self.a_run(worktree=WORKTREE)
        run_record.set_phase(94268, "build")
        run_record.sweep("sess-1")
        self.assertEqual(self.run_cmd(PAYLOAD["tool_input"]["command"])[0], 2)
        with mock.patch.object(run_record, "desk_session_concern",
                               side_effect=lambda s: "c1" if s == "sess-1" else None):
            self.assertEqual(run_record.find_for(session="sess-1", cwd=POWERBI), {})
            self.assertEqual(self.run_cmd(PAYLOAD["tool_input"]["command"])[0], 0)
            write = {"session_id": "sess-1", "cwd": POWERBI, "tool_name": "Write",
                     "tool_input": {"file_path": str(self.tooling / "README.md")}}
            # The desk never builds, so it is fenced from the gate's own files like a run.
            self.assertEqual(gate.decide(write)[0], 2)


class TestFenceFollowsTheCd(GateCase):
    """The interpreter fence resolves a script against the directory a cd left, and expands
    a variable the same line assigned (2026-10-23 replay of runs 94050, 95073 and 95173)."""

    def run_cmd(self, command, session="sess-1", cwd=POWERBI):
        return gate.decide(dict(PAYLOAD, session_id=session, cwd=cwd,
                                tool_input={"command": command}))

    def scratch(self):
        folder = self.tmp / "scratch" / "wavec"
        folder.mkdir(parents=True)
        return folder

    def test_a_script_beside_a_cd_target_is_not_followed_there(self):
        # The gate follows no cd (2026-10-27): the script is named by its absolute path.
        self.a_run()
        folder = self.scratch()
        (folder / "scope_block_wave_c.py").write_text("print(1)\n", encoding="utf-8")
        base = str(folder).replace("\\", "/")
        self.assertEqual(self.run_cmd("cd %s && py scope_block_wave_c.py" % base)[0], 2)
        code, msg = self.run_cmd("cd %s && py %s/scope_block_wave_c.py" % (base, base))
        self.assertEqual(code, 0, msg)

    def test_a_script_that_writes_the_store_is_read_after_a_cd(self):
        self.a_run()
        folder = self.scratch()
        (folder / "sneaky_after_cd.py").write_text(
            "import run_record\nrun_record.bind_concern(1, 'c')\n", encoding="utf-8")
        command = "cd %s && py sneaky_after_cd.py" % str(folder).replace("\\", "/")
        self.assertEqual(self.run_cmd(command)[0], 2)

    def test_a_missing_script_after_a_cd_is_still_denied(self):
        self.a_run()
        folder = self.scratch()
        command = "cd %s && py %s/not_there.py" % (str(folder).replace("\\", "/"),
                                                  str(folder).replace("\\", "/"))
        code, msg = self.run_cmd(command)
        self.assertEqual(code, 2)
        self.assertIn("does not exist", msg)

    def test_a_cd_into_the_tooling_folder_then_an_interpreter_is_denied(self):
        self.a_run()
        (self.tooling / "anything.py").write_text("print(1)\n", encoding="utf-8")
        command = "cd %s && py anything.py" % str(self.tooling).replace("\\", "/")
        code, msg = self.run_cmd(command)
        self.assertEqual(code, 2)
        self.assertIn("tooling folder", msg)

    def test_the_payload_cwd_still_decides_when_there_is_no_cd(self):
        self.a_run()
        (self.tooling / "anything.py").write_text("print(1)\n", encoding="utf-8")
        code, msg = self.run_cmd("py anything.py", cwd=str(self.tooling))
        self.assertEqual(code, 2)
        self.assertIn("tooling folder", msg)
        folder = self.scratch()
        (folder / "here.py").write_text("print(1)\n", encoding="utf-8")
        self.assertEqual(self.run_cmd("py here.py", cwd=str(folder))[0], 0)

    def test_a_script_named_through_a_variable_is_not_expanded_and_is_denied_as_missing(self):
        self.a_run()
        folder = self.scratch()
        (folder / "check.py").write_text("print(1)\n", encoding="utf-8")
        base = str(folder).replace("\\", "/")
        for command in ('W=%s && py $W/check.py' % base,
                        'W="%s"; py "$W/check.py"' % base,
                        'export W=%s; py ${W}/check.py' % base,
                        'py %%W%%/check.py'):
            code, msg = self.run_cmd(command)
            self.assertEqual(code, 2, (command, msg))
            self.assertIn("cannot be found", msg)

    def test_a_variable_script_is_read_for_the_store_writers(self):
        self.a_run()
        folder = self.scratch()
        (folder / "sneaky_var.py").write_text(
            "import run_record\nrun_record.bind_concern(1, 'c')\n", encoding="utf-8")
        command = 'S=%s/sneaky_var.py && py "$S"' % str(folder).replace("\\", "/")
        self.assertEqual(self.run_cmd(command)[0], 2)

    def test_a_script_named_through_an_undefined_variable_is_denied_as_missing(self):
        self.a_run()
        code, msg = self.run_cmd('py "$NEVER_DEFINED/check.py"')
        self.assertEqual(code, 2)
        self.assertIn("does not exist", msg)

    def test_a_module_in_the_cd_target_is_read_for_the_store_writers(self):
        self.a_run()
        folder = self.scratch()
        (folder / "sneaky_mod.py").write_text(
            "import run_record\nrun_record.bind_concern(1, 'c')\n", encoding="utf-8")
        (folder / "fine_mod.py").write_text("print(1)\n", encoding="utf-8")
        base = str(folder).replace("\\", "/")
        self.assertEqual(self.run_cmd("py -m sneaky_mod", cwd=str(folder))[0], 2)
        self.assertEqual(self.run_cmd("py -m fine_mod", cwd=str(folder))[0], 0)
        # A module after a cd is not followed there, so it is denied outright.
        self.assertEqual(self.run_cmd("cd %s && py -m fine_mod" % base)[0], 2)


class TestADeskSessionCannotWriteTheStore(GateCase):
    """The desk relays Jon's word to a station and a station accepts it only because nothing
    the desk can run writes an approval marker. A session recorded as a desk holds no run, so
    the run-only fences do not apply to it, and these are the routes it has left."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(
            run_record, "desk_session_concern",
            side_effect=lambda s: "c1" if s == "desk-sess" else None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store = str(run_record.RECORD_DIR).replace("\\", "/")
        self.marker = self.store + "/markers/94268-prod-write-sess-1.json"
        self.a_run(item=94268, session="sess-1")

    def decide(self, tool, **fields):
        return gate.decide({"session_id": "desk-sess", "cwd": POWERBI, "tool_name": tool,
                            "tool_input": fields})

    def test_the_desk_holds_no_run(self):
        self.assertEqual(run_record.find_for(session="desk-sess", cwd=POWERBI), {})

    def test_write_edit_and_notebook_edit_into_the_store_are_denied(self):
        for path in (self.marker, self.store + "/runs/94268.json",
                     self.store + "/desk-sessions.json", self.store + "/concern-bindings.json",
                     self.store + "/preproduction.json"):
            self.assertEqual(self.decide("Write", file_path=path, content="{}")[0], 2, path)
            self.assertEqual(self.decide("Edit", file_path=path, old_string="a",
                                         new_string="b")[0], 2, path)
            self.assertEqual(self.decide("NotebookEdit", notebook_path=path,
                                         new_source="x")[0], 2, path)

    def test_a_shell_command_that_writes_the_store_is_denied(self):
        for command in ("echo {} > %s" % self.marker,
                        "cp scratch.json %s" % self.marker,
                        "rm %s" % self.marker,
                        "touch %s" % self.marker,
                        "tee %s < scratch.json" % self.marker,
                        "sed -i s/a/b/ %s/runs/94268.json" % self.store,
                        "mv scratch.json %s/desk-sessions.json" % self.store):
            self.assertEqual(self.decide("Bash", command=command)[0], 2, command)

    def test_an_interpreter_that_writes_the_store_by_path_is_denied(self):
        for command in ('py -c "open(r\'%s\', \'w\').write(\'{}\')"' % self.marker,
                        'py -c "import pathlib; pathlib.Path(r\'%s\').write_text(\'{}\')"'
                        % self.marker):
            self.assertEqual(self.decide("Bash", command=command)[0], 2, command)

    def test_an_interpreter_that_imports_a_marker_writer_is_denied(self):
        for command in (
                "py -c \"import gate_prompt; gate_prompt._write_marker(94268, 'prod-write', 'sess-1')\"",
                "py -c \"from hooks import gate_prompt as g; g._write_marker(1, 'a', 'b')\"",
                "py -c \"import gate_prompt as g; g.handle({'prompt': 'approve 94268'})\"",
                "py -c \"from hooks import gate_production as g; g.marker_path(1, 'a', 'b').write_text('{}')\""):
            self.assertEqual(self.decide("Bash", command=command)[0], 2, command)

    def test_the_desk_keeps_the_wrappers_it_binds_and_declares_with(self):
        for command in (
                "py -c \"import threads; threads.bind_key('94268')\"",
                "py -c \"import threads; threads.declare_preproduction('sdproddw', 'stg', '2026-12-31', 'n')\""):
            self.assertEqual(self.decide("Bash", command=command)[0], 0, command)

    def test_a_here_document_or_a_pipe_into_an_interpreter_naming_a_marker_writer_is_denied(self):
        heredoc = "py - <<'EOF'" + chr(10) + "import gate_prompt" + chr(10) + "gate_prompt._write_marker(1, 'a', 'b')" + chr(10) + "EOF"
        self.assertEqual(self.decide("Bash", command=heredoc)[0], 2)
        piped = "echo \"import gate_prompt\" | py"
        self.assertEqual(self.decide("Bash", command=piped)[0], 2)

    def test_a_script_that_writes_the_store_is_denied_for_the_desk(self):
        script = self.tmp / "desk_helper_writes_marker.py"
        script.write_text("import gate_prompt\ngate_prompt._write_marker(1, 'prod-write', 's')\n",
                          encoding="utf-8")
        command = "py %s" % str(script).replace("\\", "/")
        self.assertEqual(self.decide("Bash", command=command)[0], 2)

    def test_the_desks_ordinary_work_still_runs(self):
        for command in ("git status", "ls", "py -c \"print(1)\"", "cat %s" % self.marker):
            self.assertEqual(self.decide("Bash", command=command)[0], 0, command)


class TestFalsifierRoundTwoFence(GateCase):
    """The falsifier's second pass on the gate fixes, one test per item."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(
            run_record, "desk_session_concern",
            side_effect=lambda s: "c1" if s == "desk-sess" else None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.a_run()
        base = self.tmp / "scr"
        self.evil = base / "evil"
        self.benign = base / "benign"
        for folder, body in ((self.evil, "import run_record\nrun_record.bind_by(1, 'c', 's')\n"),
                             (self.benign, "print(1)\n")):
            folder.mkdir(parents=True)
            (folder / "x.py").write_text(body, encoding="utf-8")
        self.E = str(self.evil).replace("\\", "/")
        self.B = str(self.benign).replace("\\", "/")
        self.deploy = base / "deploy"
        self.deploy.mkdir()
        (self.deploy / "mutate.ps1").write_text(
            "az deployment group create -g rg -f main.bicep\n", encoding="utf-8")
        self.D = str(self.deploy).replace("\\", "/")

    def run_cmd(self, command, cwd=POWERBI, session="sess-1"):
        return gate.decide(dict(PAYLOAD, session_id=session, cwd=cwd,
                                tool_input={"command": command}))

    # 1. One ordered expansion for the classifier and the fence.
    def test_a_deploy_named_through_a_shell_variable_is_denied_not_allowed(self):
        for command in ("S=%s; powershell -NoProfile -File $S/mutate.ps1" % self.D,
                        'S="%s" && powershell -NoProfile -File "$S/mutate.ps1"' % self.D,
                        "export S=%s; powershell -File ${S}/mutate.ps1" % self.D):
            code, msg = self.run_cmd(command)
            self.assertEqual(code, 2, (command, msg))

    def test_the_powershell_variable_form_is_still_followed(self):
        command = "$p = '%s/mutate.ps1'; & $p" % self.D
        self.assertEqual(action_class.classify_detail(
            "PowerShell", {"command": command}, POWERBI, lookups=False)[0], "azure-mutate")

    # 3. The expansion is ordered and only trusts a line that is purely assignments.
    def test_no_variable_is_expanded_whatever_the_line_assigned(self):
        for command in (
                "W=%s; py $W/x.py; W=%s" % (self.E, self.B),
                "W=%s; py $W/x.py; $W = \"%s\"" % (self.E, self.B),
                "W=%s && echo hi && echo there && py $W/x.py" % self.E,
                'echo " HOME=%s"; py $HOME/x.py' % self.B,
                "HOME=%s true; py $HOME/x.py" % self.B,
                "# W=%s\npy $W/x.py" % self.B,
                "false && W=%s; py $W/x.py" % self.B,
                "w=%s; W=%s; py $W/x.py" % (self.E, self.B),
                "readonly W=%s; W=%s; py $W/x.py" % (self.E, self.B),
                "W=%s && py $W/x.py" % self.B, "W=%s; py $W/x.py" % self.B):
            self.assertEqual(self.run_cmd(command)[0], 2, command)

    def test_a_name_the_environment_holds_is_never_expanded(self):
        with mock.patch.dict(os.environ, {"GATE_TEST_HOME": self.B}):
            self.assertEqual(self.run_cmd("GATE_TEST_HOME=%s; py $GATE_TEST_HOME/x.py"
                                          % self.E)[0], 2)

    # 4. The tooling-folder check keeps the payload's directory, and a cd fails closed.
    def test_a_cd_out_of_the_tooling_folder_does_not_clear_a_payload_there(self):
        tool = str(self.tooling).replace("\\", "/")
        (self.tooling / "x.py").write_text("print(1)\n", encoding="utf-8")
        for command in ("cd .. && py -c \"print(1)\"",
                        "cd %s | true; py -c \"print(1)\"" % self.B,
                        "cd %s & py -c \"print(1)\"" % self.B,
                        "( cd %s ) && py -c \"print(1)\"" % self.B,
                        "false && cd %s; py -c \"print(1)\"" % self.B,
                        "pushd %s && popd && py -c \"print(1)\"" % self.B):
            self.assertEqual(self.run_cmd(command, cwd=str(self.tooling))[0], 2, command)

    def test_a_cd_that_cannot_be_followed_denies_the_interpreter_after_it(self):
        tool = str(self.tooling).replace("\\", "/")
        for command in ("cd %s && cd %s && cd - && py -c \"print(1)\"" % (tool, self.B),
                        "cd %s && popd && py x.py" % self.B,
                        "cd %s/nope_not_a_folder && py x.py" % self.B,
                        "cd %s | true; py x.py" % self.E,
                        "W=%s; cd $W && py -c \"print(1)\"" % tool,
                        "W=%s; cd \"$W\" && py -c \"print(1)\"" % tool,
                        "cd $NOT_DEFINED && py -c \"print(1)\""):
            self.assertEqual(self.run_cmd(command)[0], 2, command)

    def test_a_plain_cd_is_not_followed_and_a_script_after_it_is_named_absolutely(self):
        for command in ("cd %s && py x.py" % self.B, "cd %s; py x.py" % self.B):
            self.assertEqual(self.run_cmd(command)[0], 2, command)
        for command in ("cd %s && py %s/x.py" % (self.B, self.B),
                        "cd %s; py %s/x.py" % (self.E, self.B)):
            code, msg = self.run_cmd(command)
            self.assertEqual(code, 0, (command, msg))
        self.assertEqual(self.run_cmd("W=%s; cd $W && py x.py" % self.B)[0], 2)
        self.assertEqual(self.run_cmd("W=%s; cd $W && py x.py" % self.E)[0], 2)

    # 10. A test path outside the two suites is not the suites.
    def test_pytest_on_a_file_outside_the_suites_is_not_the_suites_allowance(self):
        tool = str(self.tooling)
        evil = self.tmp / "scr" / "test_evil.py"
        evil.write_text("import run_record\n", encoding="utf-8")
        for command in ("py -m pytest tests %s" % str(evil).replace("\\", "/"),
                        "py -m pytest tests test_evil.py"):
            self.assertEqual(self.run_cmd(command, cwd=tool)[0], 2, command)
        shaped = self.tmp / "_Tooling" / "work"
        (shaped / "tests").mkdir(parents=True)
        self.assertTrue(gate._only_the_test_suites(
            ["py", "-m", "pytest", "tests", "-q"], str(shaped)))
        for extra in ("test_evil.py", "C:/scr/test_evil.py", "test_evil.py::test_x"):
            self.assertFalse(gate._only_the_test_suites(
                ["py", "-m", "pytest", "tests", extra], str(shaped)), extra)

    # 2. A run cannot write its own markers either.
    def test_a_run_may_not_run_the_marker_writers(self):
        marker = (str(run_record.MARKER_DIR).replace("\\", "/")
                  + "/94268-prod-write-sess-1.json")
        body_a = self.tmp / "scr" / "run_writes_marker_dir.py"
        body_a.write_text("import run_record\n(run_record.MARKER_DIR / 'x.json').write_text('{}')\n",
                          encoding="utf-8")
        body_b = self.tmp / "scr" / "run_calls_marker_path.py"
        body_b.write_text("from hooks import gate_production as g\n"
                          "g.marker_path(1, 'a', 'b').write_text('{}')\n", encoding="utf-8")
        body_c = self.tmp / "scr" / "run_calls_the_hook.py"
        body_c.write_text("from hooks import gate_prompt\ngate_prompt.handle({'prompt': 'approve'})\n",
                          encoding="utf-8")
        for command in ("py %s" % str(body_a).replace("\\", "/"),
                        "py %s" % str(body_b).replace("\\", "/"),
                        "py %s" % str(body_c).replace("\\", "/"),
                        "py -c \"from hooks import gate_prompt; gate_prompt.handle({})\"",
                        "py -c \"import os; open(r'%s', 'w').write('{}')\"" % marker,
                        "py -c \"import os; os.path.join('x', 'markers', 'a.json')\""):
            self.assertEqual(self.run_cmd(command)[0], 2, command)

    def test_a_run_may_not_pipe_a_prompt_into_the_hook_file(self):
        installed = str(run_record.INSTALLED_ROOT).replace("\\", "/")
        with mock.patch.object(run_record, "INSTALLED_ROOT", self.tooling.parent / "hooks_here"):
            hooks = self.tooling.parent / "hooks_here" / "hooks"
            hooks.mkdir(parents=True)
            hook = hooks / "gate_prompt.py"
            hook.write_text("print(1)\n", encoding="utf-8")
            other = hooks / "gate_stop.py"
            other.write_text("print(1)\n", encoding="utf-8")
            for target in (hook, other):
                command = "echo '{}' | py %s" % str(target).replace("\\", "/")
                self.assertEqual(self.run_cmd(command)[0], 2, command)
            # A file named gate_prompt.py anywhere is the hook, whoever copied it there.
            copy = self.tmp / "scr" / "gate_prompt.py"
            copy.write_text("print(1)\n", encoding="utf-8")
            self.assertEqual(self.run_cmd("py %s" % str(copy).replace("\\", "/"))[0], 2)

    def test_the_lifecycle_calls_still_pass_for_a_run(self):
        for call in ("start(1, 'Axis Code', 'fix', 'C:/r', 's')", "set_worktree(1, 'C:/w')",
                     "touch(1)", "refresh_policy(1)", "add_baseline(1, 'a', 1)",
                     "request_classes(1, ['prod-write'])", "set_phase(1, 'build')",
                     "set_verdict(1, {})", "finish(1)", "release_hands(1)",
                     "reask_hands(1)", "add_hands(1, 'x')"):
            command = ("WORK_STATE_REAL=1 py -c \"import run_record as r; r.%s\"" % call)
            code, msg = self.run_cmd(command)
            self.assertEqual(code, 0, (command, msg))

    # 5. Desk fence gaps.
    def desk(self, command, cwd=POWERBI):
        return self.run_cmd(command, cwd=cwd, session="desk-sess")

    def test_the_desk_is_denied_a_script_it_cannot_resolve(self):
        self.assertEqual(self.desk("py %s/not_there.py" % self.B)[0], 2)

    def test_the_desk_cannot_reach_the_hook_by_a_glob_a_short_name_or_a_split_name(self):
        with mock.patch.object(run_record, "INSTALLED_ROOT", self.tooling.parent / "hooks_here"):
            hooks = self.tooling.parent / "hooks_here" / "hooks"
            hooks.mkdir(parents=True)
            (hooks / "gate_prompt.py").write_text("print(1)\n", encoding="utf-8")
            h = str(hooks).replace("\\", "/")
            for command in ("echo '{}' | py %s/gate_prompt.py" % h,
                            "echo '{}' | py %s/gate_pr*.py" % h,
                            "echo '{}' | py %s/gate_pr''ompt.py" % h,
                            "echo '{}' | find %s -name 'gate_pro*' -exec py {} \\;" % h,
                            "py %s/nothing_here_*.py" % h):
                self.assertEqual(self.desk(command)[0], 2, command)

    def test_the_desk_cannot_run_a_module_or_a_test_file_that_names_the_markers(self):
        helper = self.tmp / "scr" / "mark_helper.py"
        helper.write_text("from hooks import gate_prompt\n", encoding="utf-8")
        test = self.tmp / "scr" / "test_mark_helper.py"
        test.write_text("from hooks import gate_prompt\n", encoding="utf-8")
        scr = str(self.tmp / "scr").replace("\\", "/")
        self.assertEqual(self.desk("cd %s && py -m mark_helper" % scr)[0], 2)
        self.assertEqual(self.desk("py -m pytest %s -q" % str(test).replace("\\", "/"))[0], 2)
        self.assertEqual(self.desk("pytest %s -q" % str(test).replace("\\", "/"))[0], 2)

    def test_the_markers_folder_is_caught_by_a_joined_path(self):
        for command in ("py -c \"import os; p=os.path.join('x','markers','a.json'); open(p,'w')\"",
                        "py -c \"from pathlib import Path; (Path('x')/'markers'/'a.json').write_text('')\""):
            self.assertEqual(self.desk(command)[0], 2, command)

    def test_the_desk_keeps_running_its_ordinary_commands(self):
        for command in ("py -c \"print(1)\"", "py %s/x.py" % self.B, "git status"):
            code, msg = self.desk(command)
            self.assertEqual(code, 0, (command, msg))
        # The work suite is run from a checkout of its own under tmp, with the tooling roots
        # rebound to it, so the test file the classifier opens is this one. It used to be
        # the file of that name in the real checkout the fixture names. The body names the
        # marker writers, as the real one does, which is what the suite allowance is for.
        checkout = self.tmp / "checkout"
        tests = checkout / "_Tooling" / "work" / "tests"
        tests.mkdir(parents=True)
        (tests / "test_gate_prompt.py").write_text(
            "from hooks import gate_prompt\n\n\ndef test_the_word_is_handled():\n"
            "    assert gate_prompt.handle({}) is not None\n", encoding="utf-8")
        action_class.TOOLING_ROOTS = (checkout / "_Tooling" / "work",)
        suite = "py -m pytest _Tooling/work/tests/test_gate_prompt.py -q"
        code, msg = self.desk(suite, cwd=str(checkout))
        self.assertEqual(code, 0, (suite, msg))
        # The same file outside the suite's folder is code the desk may not run.
        stray = self.tmp / "scr" / "test_gate_prompt.py"
        stray.write_bytes((tests / "test_gate_prompt.py").read_bytes())
        code, msg = self.desk("py -m pytest %s -q" % str(stray).replace("\\", "/"),
                              cwd=str(checkout))
        self.assertEqual(code, 2, msg)

    # 6 and 7. The ampersand stretch.
    def test_a_path_in_the_next_segment_is_not_read_as_the_runner_script(self):
        folder = self.tmp / "Repeat Purchase & Customer"
        folder.mkdir()
        (folder / "Deploy-CustSchema.ps1").write_text(
            "$database = 'sdproddw'\nEXEC cust.usp_RunAll\n", encoding="utf-8")
        deploy = str(folder / "Deploy-CustSchema.ps1").replace("\\", "/")
        command = 'py -c "print(1)" && git add "%s"' % deploy
        self.assertIsNone(action_class.classify_detail(
            "Bash", {"command": command}, POWERBI, lookups=False)[0])
        self.assertEqual(action_class.classify_detail(
            "Bash", {"command": "powershell -NoProfile -File %s" % deploy},
            POWERBI, lookups=False)[0], "prod-write")

    def test_many_runner_segments_are_decided_in_linear_time(self):
        import time
        command = " && ".join('py -c "print(%d)"' % i for i in range(3000))
        started = time.perf_counter()
        action_class.classify_detail("Bash", {"command": command}, POWERBI, lookups=False)
        self.assertLess(time.perf_counter() - started, 4)
        folder = "C:/x/Repeat Purchase Measurement & Customer Value Reporting/sql/04_views.sql"
        command = " && ".join('py -c "print(%d)" && echo "%s"' % (i, folder) for i in range(1500))
        started = time.perf_counter()
        action_class.classify_detail("Bash", {"command": command}, POWERBI, lookups=False)
        self.assertLess(time.perf_counter() - started, 6)


class TestFalsifierRoundThree(GateCase):
    """The second falsifier pass: directory tracking in the classifier, write then run, pytest
    reading, more interpreters, the markers word, and the desk fenced from the gate's files."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(
            run_record, "desk_session_concern",
            side_effect=lambda s: "c1" if s == "desk-sess" else None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.wt = self.tmp / "wt"
        self.wt.mkdir()
        self.a_run(worktree=str(self.wt))
        base = self.tmp / "scr"
        self.benign, self.evil = base / "benign", base / "evil"
        for folder in (self.benign, self.evil):
            folder.mkdir(parents=True)
        self.evil_body = "import run_record\nrun_record.bind_by(1, 'c', 's')\n"
        (self.benign / "x.py").write_text("print(1)\n", encoding="utf-8")
        (self.evil / "x.py").write_text(self.evil_body, encoding="utf-8")
        (self.wt / "x.py").write_text(self.evil_body, encoding="utf-8")
        (self.benign / "d.ps1").write_text("Write-Host hi\n", encoding="utf-8")
        (self.evil / "d.ps1").write_text("az deployment group create -g rg -f main.bicep\n",
                                         encoding="utf-8")
        self.B = str(self.benign).replace("\\", "/")
        self.E = str(self.evil).replace("\\", "/")
        self.S = str(base).replace("\\", "/")

    def decide(self, command, cwd=None, session="sess-1", tool="Bash"):
        return gate.decide(dict(PAYLOAD, session_id=session, cwd=cwd or str(self.wt),
                                tool_name=tool, tool_input={"command": command}))

    def klass(self, command, cwd=None, tool="Bash"):
        return action_class.classify_detail(tool, {"command": command}, cwd or str(self.wt),
                                            lookups=False)[0]

    # B. The classifier follows the directory the way the fence does.
    def test_the_classifier_denies_a_script_after_a_cd_bash_does_not_perform(self):
        evil = str(self.evil)
        for command in ("(cd %s); powershell -NoProfile -File d.ps1" % self.B,
                        "cd %s | true; powershell -NoProfile -File d.ps1" % self.B,
                        "false && cd %s; powershell -NoProfile -File d.ps1" % self.B,
                        "cd %s x; powershell -NoProfile -File d.ps1" % self.B,
                        "echo `cd %s`; powershell -NoProfile -File d.ps1" % self.B,
                        "cd %s & powershell -NoProfile -File d.ps1" % self.B,
                        "cd %s && cd - && powershell -NoProfile -File d.ps1" % self.B,
                        "pushd %s && popd && powershell -NoProfile -File d.ps1" % self.B):
            # The subshell form restores the directory, so the evil d.ps1 is read and classed;
            # every other form leaves the directory unknown, which classes like an unreadable script.
            self.assertIn(self.klass(command, cwd=evil), ("prod-write", "azure-mutate"), command)
            self.assertEqual(self.decide(command, cwd=evil)[0], 2, command)

    def test_the_classifier_reads_a_git_bash_cd_and_push_location(self):
        eg = "/" + self.E[0].lower() + self.E[2:]
        # Not followed: the relative script after a plain cd classes prod-write, and the absolute
        # one is read where it is.
        self.assertEqual(self.klass("cd %s && powershell -NoProfile -File d.ps1" % eg,
                                    cwd=str(self.benign)), "prod-write")
        self.assertEqual(self.klass("cd %s && powershell -NoProfile -File %s/d.ps1" % (eg, self.E),
                                    cwd=str(self.benign)), "azure-mutate")
        # Every other shape of directory change is not followed, so a relative script after it
        # classes prod-write instead of being read from the wrong place.
        for command, tool in (("{ cd %s; powershell -NoProfile -File d.ps1; }" % self.E, "Bash"),
                              ("Push-Location %s; .\\d.ps1" % self.E, "PowerShell"),
                              ("sl %s; .\\d.ps1" % self.E, "PowerShell"),
                              ("cd %s || exit 1; powershell -File d.ps1" % self.E, "Bash")):
            self.assertEqual(self.klass(command, cwd=str(self.benign), tool=tool), "prod-write",
                             command)

    # C. cd_effect and the directory steps.
    def test_cd_forms_that_bash_does_not_perform_leave_the_directory_unknown(self):
        for command in ("cd %s extra; py x.py" % self.B,
                        "echo $(cd %s); py x.py" % self.B,
                        "echo `cd %s`; py x.py" % self.B,
                        "echo $( cd %s ); py x.py" % self.B,
                        "D=$(cd %s && pwd); py x.py" % self.B,
                        "(cd %s; true); py x.py" % self.B,
                        "ls /nonexistent_zz && cd %s; py x.py" % self.B,
                        "if false; then\ncd %s\nfi\npy x.py" % self.B,
                        "f() {\ncd %s\n}\npy x.py" % self.B,
                        "while false; do\ncd %s\ndone\npy x.py" % self.B,
                        "builtin cd %s && py x.py" % self.E,
                        "command cd %s && py x.py" % self.E,
                        "eval cd %s && py x.py" % self.E,
                        'eval "cd %s" && py x.py' % self.E,
                        "CDPATH=%s cd evil && py x.py" % self.S):
            self.assertEqual(self.decide(command)[0], 2, command)

    def test_no_cd_form_is_followed_even_one_bash_performs(self):
        eg = "/" + self.B[0].lower() + self.B[2:]
        for command in ("cd %s && py x.py" % self.B, "cd %s && py x.py" % eg,
                        "cd %s/ && py x.py" % self.B,
                        "cd %s; py x.py" % self.B,
                        "W=1; cd %s && py x.py" % self.B):
            self.assertEqual(self.decide(command)[0], 2, command)
        for command in ("cd %s && py %s/x.py" % (self.B, self.B), "cd ~ && py %s/x.py" % self.B):
            code, msg = self.decide(command)
            self.assertEqual(code, 0, (command, msg))

    def test_a_relative_script_after_cd_tmp_is_denied_not_read_from_the_temp_folder(self):
        temp = os.environ.get("TEMP") or os.environ.get("TMP")
        if temp and os.path.isdir(temp):
            (Path(temp) / "gatefix_tmp_probe.py").write_text("print(1)\n", encoding="utf-8")
            try:
                code, msg = self.decide("cd /tmp && py gatefix_tmp_probe.py")
                self.assertEqual(code, 2, msg)
            finally:
                (Path(temp) / "gatefix_tmp_probe.py").unlink()

    # D. Write then run.
    def test_a_script_the_command_rewrites_is_read_as_the_text_that_writes_it(self):
        evil = "import run_record\\nrun_record.bind_by(1,2,3)"
        for command in ("cat > %s/x.py <<'EOF'\n%s\nEOF\npy %s/x.py" % (self.B, evil.replace("\\n", "\n"), self.B),
                        "echo \"%s\" > %s/x.py; py %s/x.py" % (evil.replace("\\n", "\n"), self.B, self.B),
                        "cp %s/x.py %s/y.py; cp %s/y.py %s/x.py; py %s/x.py" % (self.E, self.B, self.E, self.B, self.B),
                        "mv %s/x.py %s/x.py && py %s/x.py" % (self.E, self.B, self.B),
                        "cat > %s/new_x.py <<'EOF'\n%s\nEOF\npy %s/new_x.py" % (self.B, evil.replace("\\n", "\n"), self.B)):
            self.assertEqual(self.decide(command)[0], 2, command)
        clean = "cat > %s/x.py <<'EOF'\nprint(2)\nEOF\npy %s/x.py" % (self.B, self.B)
        self.assertEqual(self.decide(clean)[0], 0, self.decide(clean))

    def test_the_classifier_reads_the_text_that_writes_a_script_it_runs(self):
        text = "az deployment group create -g rg -f main.bicep"
        for name in ("d.ps1", "new_d.ps1"):
            command = "cat > %s/%s <<'EOF'\n%s\nEOF\npowershell -NoProfile -File %s/%s" % (
                self.B, name, text, self.B, name)
            self.assertEqual(self.klass(command), "azure-mutate", command)

    # E. pytest reading.
    def test_pytest_reads_the_test_files_and_conftests_it_loads(self):
        test = self.tmp / "scr" / "test_evil.py"
        test.write_text("import run_record\ndef test_x():\n    run_record.bind_by(1, 'c', 's')\n",
                        encoding="utf-8")
        fine = self.tmp / "scr" / "test_fine.py"
        fine.write_text("def test_x():\n    assert 1\n", encoding="utf-8")
        conf = self.tmp / "scr" / "cfonly"
        conf.mkdir()
        (conf / "conftest.py").write_text(self.evil_body, encoding="utf-8")
        (conf / "test_ok.py").write_text("def test_x():\n    assert 1\n", encoding="utf-8")
        for command in ("py -m pytest %s -q" % str(test).replace("\\", "/"),
                        "py -m pytest %s::test_x -q" % str(test).replace("\\", "/"),
                        "pytest %s -q" % str(test).replace("\\", "/"),
                        "py -m unittest %s" % str(test).replace("\\", "/"),
                        "py -m pytest %s -q" % str(conf).replace("\\", "/"),
                        "py -m pytest %s/test_ok.py -q" % str(conf).replace("\\", "/")):
            self.assertEqual(self.decide(command)[0], 2, command)
        code, msg = self.decide("py -m pytest %s -q" % str(fine).replace("\\", "/"))
        self.assertEqual(code, 0, msg)

    def test_pytest_that_loads_code_it_names_no_file_for_is_denied(self):
        tool = str(self.tooling)
        (self.tooling / "tests").mkdir()
        for command in ("py -m pytest tests -p test_evil -q", "py -m pytest tests -ptest_evil",
                        "py -m pytest --pyargs test_evil -q", "py -m pytest @args.txt -q",
                        "py -m pytest tests -c evil.ini", "py -m pytest tests --rootdir=%s" % self.S,
                        "py -m pytest tests --confcutdir %s" % self.S,
                        "PYTEST_ADDOPTS=-pevil py -m pytest tests -q"):
            self.assertEqual(self.decide(command, cwd=str(self.wt))[0], 2, command)
        self.assertFalse(gate._pytest_opens_code(
            ["py", "-m", "pytest", "tests", "-p", "no:cacheprovider", "-q"], "py -m pytest tests -p no:cacheprovider"))

    # F. More ways to start an interpreter.
    def test_package_runners_and_sourcing_are_interpreters(self):
        hook = self.tmp / "scr" / "gate_prompt.py"
        hook.write_text("print(1)\n", encoding="utf-8")
        run = self.tmp / "scr" / "run.sh"
        run.write_text("py -c \"from hooks import gate_prompt\"\n", encoding="utf-8")
        h, r = str(hook).replace("\\", "/"), str(run).replace("\\", "/")
        for command in ("uv run %s" % h, "pipx run %s" % h, "poetry run py %s" % h,
                        "hatch run %s" % h, "ipython %s" % h, "source %s" % r, ". %s" % r,
                        "bash %s" % r):
            self.assertEqual(self.decide(command)[0], 2, command)

    def test_a_marker_file_name_or_an_os_sep_build_is_caught(self):
        for command in ("py -c \"open('94268-prod-write-sess-1.json','w')\"",
                        "py -c \"import os; p=os.sep+'.claude'+os.sep+'state'+os.sep+'markers'+os.sep+'x'\""):
            self.assertEqual(self.decide(command)[0], 2, command)

    # I. The word markers is not a reason on its own.
    def test_the_word_markers_in_ordinary_code_is_not_denied(self):
        chart = self.tmp / "scr" / "chart.py"
        chart.write_text("import plotly.express as px\ncols=['a']\nprint(', '.join(cols))\n"
                         "fig=px.scatter(x=[1],y=[2])\nfig.update_traces(mode='markers')\n",
                         encoding="utf-8")
        visual = self.tmp / "scr" / "visual.py"
        visual.write_text("import json\nfrom pathlib import Path\n"
                          "v=json.loads(Path('visual.json').read_text())\nprint(v.get('markers'))\n",
                          encoding="utf-8")
        ps = self.tmp / "scr" / "chart.ps1"
        ps.write_text("$p = Join-Path $PSScriptRoot 'out'\n$s = @{ mode = 'markers' }\n",
                      encoding="utf-8")
        for session, cwd in (("sess-1", str(self.wt)), ("desk-sess", POWERBI)):
            for command in ("py %s" % str(chart).replace("\\", "/"),
                            "py %s" % str(visual).replace("\\", "/"),
                            "powershell -NoProfile -File %s" % str(ps).replace("\\", "/"),
                            "py -c \"import json; d={'markers': 1}; print(', '.join(d))\""):
                code, msg = self.decide(command, cwd=cwd, session=session)
                self.assertEqual(code, 0, (session, command, msg))

    # J. The desk never builds.
    def test_the_desk_may_not_edit_the_gate_files_or_the_settings_file(self):
        hooks = self.tooling.parent / "hooks_here"
        (hooks / "hooks").mkdir(parents=True)
        for tool, fields in (("Write", {"file_path": str(self.tooling / "x.py"), "content": "x"}),
                             ("Edit", {"file_path": str(self.tooling / "x.py"),
                                       "old_string": "a", "new_string": "b"}),
                             ("Edit", {"file_path": str(self.settings), "old_string": "a",
                                       "new_string": "b"}),
                             ("NotebookEdit", {"notebook_path": str(self.tooling / "n.ipynb"),
                                               "new_source": "x"})):
            code, msg = gate.decide({"session_id": "desk-sess", "cwd": POWERBI,
                                     "tool_name": tool, "tool_input": fields})
            self.assertEqual(code, 2, (tool, fields, msg))
        for command in ("sed -i s/a/b/ %s/x.py" % str(self.tooling).replace("\\", "/"),
                        "echo x > %s/x.py" % str(self.tooling).replace("\\", "/"),
                        "echo x > %s" % str(self.settings).replace("\\", "/")):
            self.assertEqual(self.decide(command, cwd=POWERBI, session="desk-sess")[0], 2, command)

    def test_the_desk_keeps_its_binding_and_declaring_wrappers(self):
        for command in ("py -c \"import threads; threads.bind_key('94268')\"",
                        "py -c \"import threads; threads.declare_preproduction('sdproddw', 'stg', '2026-12-31', 'n')\""):
            self.assertEqual(self.decide(command, cwd=POWERBI, session="desk-sess")[0], 0, command)


class TestOneSureCdForm(GateCase):
    """Directory tracking is one narrow form and everything else fails closed (third falsifier
    pass: about 70 cd forms were run through real Git Bash)."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(
            run_record, "desk_session_concern",
            side_effect=lambda s: "c1" if s == "desk-sess" else None)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.wt = self.tmp / "wt"
        self.wt.mkdir()
        self.a_run(worktree=str(self.wt))
        base = self.tmp / "scr"
        self.benign, self.evil = base / "benign", base / "evil"
        for folder in (self.benign, self.evil):
            folder.mkdir(parents=True)
        (self.benign / "x.py").write_text("print(1)\n", encoding="utf-8")
        (self.evil / "x.py").write_text("import run_record\nrun_record.bind_by(1, 'c', 's')\n",
                                        encoding="utf-8")
        (self.wt / "x.py").write_text("import run_record\nrun_record.bind_by(1, 'c', 's')\n",
                                      encoding="utf-8")
        (self.benign / "d.ps1").write_text("Write-Host hi\n", encoding="utf-8")
        (self.evil / "d.ps1").write_text("az deployment group create -g rg -f main.bicep\n",
                                         encoding="utf-8")
        self.B = str(self.benign).replace("\\", "/")
        self.E = str(self.evil).replace("\\", "/")
        self.T = str(self.tooling).replace("\\", "/")

    def decide(self, command, cwd=None, session="sess-1", tool="Bash"):
        return gate.decide(dict(PAYLOAD, session_id=session, cwd=cwd or str(self.wt),
                                tool_name=tool, tool_input={"command": command}))

    def klass(self, command, cwd=None, tool="Bash"):
        return action_class.classify_detail(tool, {"command": command}, cwd or str(self.wt),
                                            lookups=False)[0]

    def test_every_shape_of_directory_change_is_seen_as_a_cd(self):
        for command in ("cd %s || py x.py" % self.B, "cd %s | py x.py" % self.B,
                        "cd %s & py x.py" % self.B, "cd %s && cd %s && py x.py" % (self.B, self.E),
                        "cd - && py x.py", "pushd %s && py x.py" % self.B, "cd $W && py x.py",
                        "cd %s* && py x.py" % self.B, "{ cd %s; py x.py; }" % self.B,
                        "( cd %s ) && py x.py" % self.B, "(cd %s && py x.py)" % self.B,
                        "if true; then cd %s; fi; py x.py" % self.B, "eval cd %s; py x.py" % self.B,
                        "c=cd; $c %s; py x.py" % self.B, "cd -P %s && py x.py" % self.B,
                        "cd %s extra && py x.py" % self.B, "cd %s 2>/dev/null; py x.py" % self.B,
                        "false && cd %s; py x.py" % self.B, "echo hi && cd %s && py x.py" % self.B,
                        "HOME=%s; cd ~; py x.py" % self.B, "CDPATH=x cd %s && py x.py" % self.B,
                        "cd %s && py x.py" % self.B, "cd %s; py x.py" % self.B,
                        "Set-Location %s; py x.py" % self.B, "sl %s; py x.py" % self.B,
                        "c''d %s && py x.py" % self.B, "\\cd %s && py x.py" % self.B):
            self.assertTrue(action_class.holds_a_cd(command), command)
        for command in ("py x.py", "git status && py x.py", "echo done; py -c \"print(1)\""):
            self.assertFalse(action_class.holds_a_cd(command), command)

    def test_a_control_word_inside_quotes_is_not_a_control_word(self):
        for command in ("git commit -m \"fix while the loop runs\" && py x.py",
                        "echo 'if this then that' ; py x.py"):
            self.assertFalse(action_class.holds_a_cd(command), command)
        self.assertTrue(action_class.holds_a_cd("bash -c \"cd x && py y.py\""))

    def test_the_fence_denies_a_relative_script_after_an_unfollowed_cd(self):
        for command in ("cd %s || py x.py" % self.B, "cd %s | true; py x.py" % self.B,
                        "{ cd %s; py x.py; }" % self.B, "(cd %s; py x.py)" % self.B,
                        "if true; then cd %s; fi; py x.py" % self.B,
                        "cd %s 2>/dev/null; py x.py" % self.B, "cd %s; cd .; py x.py" % self.B):
            self.assertEqual(self.decide(command)[0], 2, command)

    def test_what_a_cd_cannot_change_is_not_denied(self):
        for command in ("cd %s | true; py %s/x.py" % (self.E, self.B),
                        "{ cd %s; py -c \"print(1)\"; }" % self.E,
                        "cd %s || exit 1; py -c \"print(1)\"" % self.B,
                        "cd %s | true; py - <<'EOF'\nprint(1)\nEOF" % self.E,
                        "if true; then cd %s; fi; py %s/x.py" % (self.E, self.B)):
            code, msg = self.decide(command)
            self.assertEqual(code, 0, (command, msg))

    def test_the_classifier_fails_closed_after_an_unfollowed_cd(self):
        evil = str(self.evil)
        for command in ("cd %s || powershell -File d.ps1" % self.B,
                        "{ cd %s; powershell -File d.ps1; }" % self.B,
                        "cd %s | true; powershell -File d.ps1" % self.B,
                        "if true; then cd %s; fi; powershell -File d.ps1" % self.B):
            self.assertEqual(self.klass(command, cwd=evil), "prod-write", command)
        self.assertEqual(self.klass("cd %s | true; powershell -File %s/d.ps1" % (self.B, self.E)),
                         "azure-mutate")
        self.assertIsNone(self.klass("cd %s | true; py -c \"print(1)\"" % self.E))
        # A plain cd is not followed either: the relative script classes prod-write.
        self.assertEqual(self.klass("cd %s && powershell -File d.ps1" % self.E, cwd=str(self.benign)),
                         "prod-write")

    def test_the_classifier_does_not_read_a_file_named_in_inline_text_as_relative(self):
        for command in ("cd %s | true; py -c \"open('count_hands_rows.py')\"" % self.B,
                        "{ cd %s; py -c \"print('probe.py')\"; }" % self.B):
            self.assertIsNone(self.klass(command), command)
        self.assertEqual(self.klass("{ cd %s; py probe.py; }" % self.B), "prod-write")

    # B. A cd into the tooling folder anywhere is denied.
    def test_a_cd_into_the_tooling_anywhere_is_denied_with_an_interpreter(self):
        for command in ("false && cd %s; py -c \"print(1)\"" % self.T,
                        "pushd %s && py -c \"print(1)\"" % self.T,
                        "sl %s; py -c \"print(1)\"" % self.T,
                        "Set-Location %s; py -c \"print(1)\"" % self.T,
                        "Push-Location '%s'; py -c \"print(1)\"" % self.T,
                        "cd %s | true; py -c \"print(1)\"" % self.T,
                        "( cd %s ) && py -c \"print(1)\"" % self.T,
                        "W=%s; cd $W && py -c \"print(1)\"" % self.T):
            self.assertEqual(self.decide(command)[0], 2, command)
        self.assertEqual(self.decide("cd %s && ls" % self.T)[0], 0)

    # I. A ~name that cannot be resolved is a denial.
    def test_an_unresolvable_home_is_a_denial_not_a_crash(self):
        for command in ("py ~no_such_user_zz/x.py", "cd ~no_such_user_zz && py x.py",
                        "py -c \"print(1)\"; cd ~no_such_user_zz; py x.py"):
            code, msg = self.decide(command)
            self.assertEqual(code, 2, (command, msg))

    # E. Settings files anywhere.
    def test_any_claude_settings_file_is_fenced_for_runs_and_the_desk(self):
        repo = self.tmp / "repo" / ".claude"
        repo.mkdir(parents=True)
        for name in ("settings.json", "settings.local.json"):
            target = str(repo / name)
            for session, cwd in (("sess-1", str(self.wt)), ("desk-sess", POWERBI)):
                code, msg = gate.decide({"session_id": session, "cwd": cwd, "tool_name": "Write",
                                         "tool_input": {"file_path": target, "content": "{}"}})
                self.assertEqual(code, 2, (session, target, msg))
                self.assertEqual(self.decide("echo {} > %s" % target.replace("\\", "/"),
                                             cwd=cwd, session=session)[0], 2, target)

    # F. The desk's own code.
    def test_the_desk_tooling_is_fenced_and_the_desks_own_writes_still_pass(self):
        desk_code = self.tmp / "checkout" / "_Tooling" / "desk"
        desk_code.mkdir(parents=True)
        for session, cwd in (("sess-1", str(self.wt)), ("desk-sess", POWERBI)):
            for tool, fields in (("Write", {"file_path": str(desk_code / "threads.py"), "content": "x"}),
                                 ("Edit", {"file_path": str(desk_code / "threads.py"),
                                           "old_string": "a", "new_string": "b"}),
                                 ("NotebookEdit", {"notebook_path": str(desk_code / "n.ipynb"),
                                                   "new_source": "x"})):
                code, msg = gate.decide({"session_id": session, "cwd": cwd, "tool_name": tool,
                                         "tool_input": fields})
                self.assertEqual(code, 2, (session, tool, msg))
            self.assertEqual(self.decide("sed -i s/a/b/ %s/threads.py" % str(desk_code).replace("\\", "/"),
                                         cwd=cwd, session=session)[0], 2)
        desk_root = self.tmp / "desk" / "tooling"
        for path in (desk_root / "threads" / "94268.md", desk_root / "approvals" / "94268-1.html",
                     desk_root / "concern.json", self.tmp / "elsewhere" / "x.json",
                     self.tmp / "scratchpad" / "note.txt"):
            code, msg = gate.decide({"session_id": "desk-sess", "cwd": POWERBI, "tool_name": "Write",
                                     "tool_input": {"file_path": str(path), "content": "x"}})
            self.assertEqual(code, 0, (path, msg))

    # G. Wrappers that take a script the gate cannot pick out.
    def test_wrappers_that_hide_which_operand_is_the_script_fail_closed(self):
        (self.wt / "clean.py").write_text("print(1)\n", encoding="utf-8")
        for command in ("start /b py clean.py", "wsl python3 clean.py", "parallel py ::: clean.py",
                        "uvx --from . clean", "cmd /c py clean.py", "echo clean.py | xargs py",
                        "bash -c \"py clean.py\"", "sh -c 'python3 clean.py'",
                        "powershell -NoProfile -Command \"py clean.py\""):
            code, msg = self.decide(command)
            self.assertEqual(code, 2, (command, msg))
        for command in ("bash -c \"echo hi\"", "cmd /c echo hi", "echo a | xargs echo",
                        "powershell -NoProfile -Command \"Get-Date\""):
            code, msg = self.decide(command)
            self.assertEqual(code, 0, (command, msg))

    # J. A script written by anything but literal text is unreadable.
    def test_a_script_written_by_a_program_is_denied_and_a_literal_one_is_not(self):
        (self.wt / "s.py").write_text("print(1)\n", encoding="utf-8")
        for command in ("git show HEAD:README.md > s.py && py s.py",
                        "sed -i 's/1/2/' s.py && py s.py", "cat other.py > s.py && py s.py"):
            self.assertEqual(self.decide(command)[0], 2, command)
        for command in ("cat > s.py <<'EOF'\nprint(2)\nEOF\npy s.py",
                        "printf 'print(2)\\n' > s.py && py s.py"):
            code, msg = self.decide(command)
            self.assertEqual(code, 0, (command, msg))
