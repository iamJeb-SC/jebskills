"""Tests for the Stop hook that shows a toast when a /work run this session owns is done.

The launcher is stubbed in every test except the one that checks the command it builds,
and that one stubs Popen, so no test ever starts PowerShell or shows a toast.
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import run_record
from hooks import notify_finished

SESSION = "4f1d2c3b-0000-4000-8000-00000000000a"
OTHER = "4f1d2c3b-0000-4000-8000-00000000000b"
CLEAN = {"result": "clean", "measurements": [{"name": "n", "before": 1, "after": 0}]}


class NotifyCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.real = (run_record.RECORD_DIR, run_record.RUNS_DIR,
                     run_record.FINISHED_DIR, run_record.MARKER_DIR,
                     notify_finished.CACHE_DIR)
        run_record.RECORD_DIR = self.tmp / "state"
        run_record.RUNS_DIR = run_record.RECORD_DIR / "runs"
        run_record.FINISHED_DIR = run_record.RECORD_DIR / "finished"
        run_record.MARKER_DIR = run_record.RECORD_DIR / "markers"
        run_record.RUNS_DIR.mkdir(parents=True)
        notify_finished.CACHE_DIR = self.tmp / "work_notify"
        self.toasts = []
        patcher = mock.patch.object(notify_finished, "launch_toast",
                                    side_effect=lambda t, m: self.toasts.append((t, m)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        (run_record.RECORD_DIR, run_record.RUNS_DIR, run_record.FINISHED_DIR,
         run_record.MARKER_DIR, notify_finished.CACHE_DIR) = self.real
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_to(self, phase, item="94301", session=SESSION):
        repo = str(self.tmp / ("repo-%s" % item))
        run_record.start(item, "Axis Code", "fix", repo, session)
        if phase == "spec":
            return
        run_record.set_phase(item, "build")
        if phase == "build":
            return
        if phase == "paused":
            run_record.set_phase(item, "paused")
            return
        if phase == "orphaned":
            run_record.set_phase(item, "orphaned")
            return
        run_record.set_verdict(item, CLEAN)
        run_record.set_phase(item, "report")
        if phase == "report":
            return
        run_record.set_phase(item, "done")

    def stop(self, session=SESSION):
        return notify_finished.decide({"session_id": session, "stop_hook_active": False})


class TestToast(NotifyCase):
    def test_done_run_toasts_once(self):
        self.run_to("done")
        self.assertEqual(self.stop(), ["94301"])
        self.assertEqual(self.stop(), [])
        self.assertEqual(len(self.toasts), 1)
        title, message = self.toasts[0]
        self.assertEqual(title, "/work finished")
        self.assertIn("AB#94301", message)
        self.assertIn("clean", message)

    def test_released_run_in_the_finished_folder_toasts(self):
        self.run_to("done")
        run_record.finish("94301")
        self.assertEqual(list(run_record.RUNS_DIR.glob("*.json")), [])
        self.assertEqual(self.stop(), ["94301"])
        self.assertEqual(len(self.toasts), 1)

    def test_release_after_the_toast_does_not_toast_again(self):
        self.run_to("done")
        self.stop()
        run_record.finish("94301")
        self.assertEqual(self.stop(), [])
        self.assertEqual(len(self.toasts), 1)

    def test_unfinished_phases_never_toast(self):
        for n, phase in enumerate(("spec", "build", "report", "paused", "orphaned")):
            self.run_to(phase, item="9430%d" % (n + 2))
        self.assertEqual(self.stop(), [])
        self.assertEqual(self.toasts, [])

    def test_a_released_paused_run_does_not_toast(self):
        self.run_to("paused")
        run_record.finish("94301")
        self.assertEqual(self.stop(), [])
        self.assertEqual(self.toasts, [])

    def test_report_then_done_toasts_only_at_done(self):
        self.run_to("report")
        self.assertEqual(self.stop(), [])
        run_record.set_phase("94301", "done")
        self.assertEqual(self.stop(), ["94301"])
        self.assertEqual(len(self.toasts), 1)

    def test_another_sessions_run_does_not_toast(self):
        self.run_to("done", session=OTHER)
        self.assertEqual(self.stop(), [])
        self.assertEqual(self.toasts, [])

    def test_a_run_restarted_on_the_same_item_toasts_again(self):
        self.run_to("done")
        self.stop()
        run_record.finish("94301")
        # A second run on the same item needs a different start time to be a
        # different run, and the record's timestamps are to the second.
        with mock.patch.object(run_record, "_now", return_value="2099-01-01T00:00:00"):
            self.run_to("done")
        self.assertEqual(self.stop(), ["94301"])
        self.assertEqual(len(self.toasts), 2)

    def test_old_record_is_not_announced(self):
        self.run_to("done")
        path = run_record.record_path("94301")
        old = time.time() - notify_finished.FRESH_SECONDS - 60
        os.utime(path, (old, old))
        self.assertEqual(self.stop(), [])
        self.assertEqual(self.toasts, [])

    def test_two_runs_finishing_together_share_one_toast(self):
        self.run_to("done", item="94301")
        self.run_to("done", item="94302")
        self.assertEqual(sorted(self.stop()), ["94301", "94302"])
        self.assertEqual(len(self.toasts), 1)
        self.assertIn("AB#94302", self.toasts[0][1])

    def test_unsaved_mark_means_no_toast(self):
        self.run_to("done")
        with mock.patch.object(notify_finished.usage_state, "write_json_atomic",
                               return_value=False):
            self.assertEqual(self.stop(), [])
        self.assertEqual(self.toasts, [])

    def test_no_session_or_unsafe_session_does_nothing(self):
        self.run_to("done")
        self.assertEqual(notify_finished.decide({}), [])
        self.assertEqual(notify_finished.decide({"session_id": "..\\x"}), [])
        self.assertEqual(self.toasts, [])

    def test_corrupt_record_is_skipped(self):
        (run_record.RUNS_DIR / "94399.json").write_text("{bad", encoding="utf-8")
        self.run_to("done")
        self.assertEqual(self.stop(), ["94301"])


class TestMain(NotifyCase):
    def run_main(self, stdin_text):
        out = io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(stdin_text)), \
                mock.patch.object(sys, "stdout", out):
            with self.assertRaises(SystemExit) as exit_info:
                notify_finished.main()
        return exit_info.exception.code, out.getvalue()

    def test_prints_nothing_and_exits_zero(self):
        self.run_to("done")
        self.assertEqual(self.run_main(json.dumps({"session_id": SESSION})), (0, ""))
        self.assertEqual(len(self.toasts), 1)

    def test_garbage_stdin_exits_zero(self):
        self.assertEqual(self.run_main("nope"), (0, ""))

    def test_a_failing_launcher_never_reaches_the_stop(self):
        self.run_to("done")
        with mock.patch.object(notify_finished, "launch_toast",
                               side_effect=OSError("no powershell")):
            self.assertEqual(self.run_main(json.dumps({"session_id": SESSION})), (0, ""))
        # Marked before the launch, so a launch that failed is not retried every stop.
        self.assertEqual(self.stop(), [])


class TestLauncher(unittest.TestCase):
    def test_builds_a_detached_no_profile_file_launch(self):
        with mock.patch.object(notify_finished.subprocess, "Popen") as popen:
            self.assertTrue(notify_finished.launch_toast("/work finished", "AB#1 is done."))
        args, kwargs = popen.call_args
        argv = args[0]
        self.assertTrue(Path(argv[0]).stem.lower() == "powershell")
        self.assertEqual(argv[1:4], ["-NoProfile", "-File", str(notify_finished.TOAST_SCRIPT)])
        self.assertEqual(argv[4:], ["-Title", "/work finished", "-Message", "AB#1 is done."])
        joined = " ".join(argv).lower()
        for banned in ("-encodedcommand", "bypass", "-command", "hidden"):
            self.assertNotIn(banned, joined)
        for stream in ("stdin", "stdout", "stderr"):
            self.assertEqual(kwargs[stream], subprocess.DEVNULL)
        self.assertTrue(kwargs["creationflags"] & getattr(subprocess, "CREATE_NO_WINDOW", 0)
                        or not hasattr(subprocess, "CREATE_NO_WINDOW"))

    def test_the_toast_script_is_committed_beside_the_hook(self):
        self.assertTrue(notify_finished.TOAST_SCRIPT.exists())
        raw = notify_finished.TOAST_SCRIPT.read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))

    def test_missing_script_launches_nothing(self):
        with mock.patch.object(notify_finished, "TOAST_SCRIPT", Path("C:/nowhere/none.ps1")), \
                mock.patch.object(notify_finished.subprocess, "Popen") as popen:
            self.assertFalse(notify_finished.launch_toast("t", "m"))
        popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
