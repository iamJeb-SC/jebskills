"""Tests for the stop gate.

The behaviour change from the version these were written against: the block reaches only
the session that owns the run, or a session working inside the run's repository. Another
session ending its own turn is not this run's business, and blocking it was part of what
made a single global record shut the machine down.
"""

import shutil
import tempfile
import unittest
from pathlib import Path

import run_record
from hooks import gate_stop

POWERBI = r"C:\Git\PowerBI"
CORNERSTONE = r"C:\Git\Cornerstone-Platform"

CLEAN = {"result": "clean", "measurements": [{"name": "n", "before": 1, "after": 0}]}


class StopCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.real = (run_record.RECORD_DIR, run_record.RUNS_DIR,
                     run_record.FINISHED_DIR, run_record.MARKER_DIR)
        run_record.RECORD_DIR = self.tmp
        run_record.RUNS_DIR = self.tmp / "runs"
        run_record.FINISHED_DIR = self.tmp / "finished"
        run_record.MARKER_DIR = self.tmp / "markers"
        run_record.RUNS_DIR.mkdir(parents=True)

    def tearDown(self):
        (run_record.RECORD_DIR, run_record.RUNS_DIR,
         run_record.FINISHED_DIR, run_record.MARKER_DIR) = self.real
        shutil.rmtree(self.tmp, ignore_errors=True)

    def building(self, item=94268, repo=POWERBI, session="sess-1", worktree=None):
        run_record.start(item, "Axis Code", "fix", repo, session, worktree=worktree)
        run_record.set_phase(item, "build")

    def stop(self, session="sess-1", cwd=POWERBI, active=False):
        return gate_stop.decide({"stop_hook_active": active, "session_id": session,
                                 "cwd": cwd})


class TestStop(StopCase):
    def test_blocks_in_build_without_verdict(self):
        self.building()
        code, msg = self.stop()
        self.assertEqual(code, 2)
        self.assertIn("pause", msg)
        self.assertIn("94268", msg)

    def test_never_blocks_twice_within_a_turn(self):
        self.building()
        self.assertEqual(self.stop(active=True)[0], 0)

    def test_second_block_same_item_and_session_is_suppressed(self):
        # The sentinel is the real once-per-run cap, not stop_hook_active, which
        # resets every turn and so cannot be relied on alone.
        self.building()
        self.assertEqual(self.stop()[0], 2)
        self.assertEqual(self.stop()[0], 0)

    def test_does_not_block_with_verdict(self):
        self.building()
        run_record.set_verdict(94268, CLEAN)
        self.assertEqual(self.stop()[0], 0)

    def test_does_not_block_with_no_run(self):
        self.assertEqual(self.stop()[0], 0)

    def test_does_not_block_a_session_that_owns_nothing(self):
        self.building(session="sess-1")
        self.assertEqual(self.stop(session="sess-9", cwd=CORNERSTONE)[0], 0)

    def test_blocks_a_session_working_inside_the_runs_repo(self):
        wt = r"C:\Git\.worktrees\PowerBI-ab-94268"
        self.building(worktree=wt)
        code, _ = self.stop(session="sess-9", cwd=wt + r"\_Tooling")
        self.assertEqual(code, 2)

    def test_a_paused_run_does_not_block(self):
        self.building()
        run_record.set_phase(94268, "paused")
        self.assertEqual(self.stop()[0], 0)

    def test_blocks_the_owning_session_wherever_it_stands(self):
        """find_for matches a live record by session whatever the cwd, so the stop gate
        blocks the owning session from another directory too. Another session is not
        blocked."""
        self.building(session="sess-1", repo=POWERBI)
        self.assertEqual(self.stop(session="sess-1", cwd=CORNERSTONE)[0], 2)
        self.assertEqual(self.stop(session="sess-9", cwd=CORNERSTONE)[0], 0)

    def test_a_run_cannot_step_out_of_build_and_reach_done_with_no_verdict(self):
        """This gate stops firing the moment the phase leaves build, so the verdict
        rule has to hold on the destination or a run silences both by typing one
        set_phase. Measured: build to paused to done, and build to spec to report,
        both reached done with verdict None."""
        self.building()
        run_record.set_phase(94268, "paused")
        self.assertEqual(self.stop()[0], 0)
        with self.assertRaises(ValueError):
            run_record.set_phase(94268, "done")
        run_record.set_phase(94268, "spec")
        with self.assertRaises(ValueError):
            run_record.set_phase(94268, "report")

    def test_the_sentinel_lives_where_finish_can_remove_it(self):
        self.building()
        self.stop()
        sentinel = gate_stop.nag_marker_path(94268, "sess-1")
        self.assertTrue(sentinel.exists())
        run_record.set_phase(94268, "paused")
        run_record.finish(94268)
        self.assertFalse(sentinel.exists())


if __name__ == "__main__":
    unittest.main()
