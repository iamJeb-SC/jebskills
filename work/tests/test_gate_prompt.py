"""Tests for the typed-word handler.

Two things changed here from the version these tests were written against. The word now
grants every class the run named at its readiness gate rather than only the one action
that happened to be pending, which is what stops a run coming back to the keyboard at
every step. And release is an override for a record nothing else cleaned up rather than
the normal way a run ends, since the run releases itself.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

import run_record
from hooks import gate_production as gate
from hooks import gate_prompt

POWERBI = r"C:\Git\PowerBI"
CORNERSTONE = r"C:\Git\Cornerstone-Platform"


class TestTheLiveStoreFence(unittest.TestCase):
    """The marker writer is the one write into the state store that never passed
    through run_record's fence, and a test whose fixture patched the gate module under
    one of its two import names left two real markers in Jon's store."""

    def test_the_opt_in_is_not_deferred_to_an_inherited_value(self):
        """setdefault left an inherited WORK_STATE_REAL in place, so a parent process
        carrying 0 made the hook refuse its own writes: the word then granted nothing
        and said nothing, because the failure leaves no hook output at all."""
        work = str(Path(__file__).resolve().parent.parent)
        code = ("import os, sys; sys.path.insert(0, %r); "
                "import hooks.gate_prompt as p; "
                "p._writing_the_live_store_is_deliberate(); "
                "print(os.environ.get('WORK_STATE_REAL'))" % work)
        env = dict(os.environ, WORK_STATE_REAL="0")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                             text=True, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "1")

    def test_importing_a_hook_does_not_hand_the_importer_the_live_store(self):
        """The opt-in used to be set at import, so anything that imported a hook could
        write the real store and the fence answered yes. Two probes did exactly that."""
        work = str(Path(__file__).resolve().parent.parent)
        code = ("import os, sys; sys.path.insert(0, %r); "
                "import hooks.gate_prompt, hooks.gate_production, hooks.gate_stop, "
                "hooks.sweep_session; "
                "print(repr(os.environ.get('WORK_STATE_REAL')))" % work)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                             text=True, env={k: v for k, v in os.environ.items()
                                             if k != "WORK_STATE_REAL"})
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), "None")

    def test_a_marker_writer_pointed_somewhere_the_record_store_is_not_refuses(self):
        """The hook sets WORK_STATE_REAL on itself at import, so the fence's opt-in
        answers yes in any process that imported it and only pytest is caught. The
        trap that leaked two real markers is that gate_production is importable under
        two names with two MARKER_DIR globals, so a fixture patched one and the writer
        used the other. Disagreement between the two stores is the tell."""
        tmp = Path(tempfile.mkdtemp())
        real = (gate.MARKER_DIR, run_record.MARKER_DIR)
        gate.MARKER_DIR = tmp / "the-writers-store"
        run_record.MARKER_DIR = tmp / "the-store-the-fixture-patched"
        try:
            with self.assertRaises(RuntimeError):
                gate_prompt._write_marker("94268", "prod-write", "sess-1")
            self.assertFalse((tmp / "the-writers-store").exists())
        finally:
            (gate.MARKER_DIR, run_record.MARKER_DIR) = real
            shutil.rmtree(tmp, ignore_errors=True)

    def test_a_marker_is_never_written_into_the_live_store(self):
        real = (gate.MARKER_DIR, run_record.MARKER_DIR)
        gate.MARKER_DIR = run_record.DEFAULT_ROOT / "markers"
        run_record.MARKER_DIR = run_record.DEFAULT_ROOT / "markers"
        target = gate.marker_path("fence-probe", "prod-write", "fence-session")
        try:
            with self.assertRaises(RuntimeError):
                gate_prompt._write_marker("fence-probe", "prod-write", "fence-session")
            self.assertFalse(target.exists())
        finally:
            if target.exists():
                target.unlink()
            (gate.MARKER_DIR, run_record.MARKER_DIR) = real


class TestApprovalIsAllOrNothing(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.real = (run_record.RECORD_DIR, run_record.RUNS_DIR,
                     run_record.FINISHED_DIR, gate.MARKER_DIR,
                     run_record.MARKER_DIR, gate_prompt._write_marker)
        run_record.RECORD_DIR = self.tmp
        run_record.RUNS_DIR = self.tmp / "runs"
        run_record.FINISHED_DIR = self.tmp / "finished"
        run_record.RUNS_DIR.mkdir(parents=True)
        run_record.MARKER_DIR = self.tmp / "markers"
        gate.MARKER_DIR = self.tmp / "markers"
        gate.MARKER_DIR.mkdir(parents=True)
        run_record.start(94268, "Axis Code", "fix", POWERBI, "sess-1",
                         worktree=r"C:\Git\.worktrees\PowerBI-ab-94268")
        run_record.request_classes(94268, ["prod-write", "azure-mutate"])

    def tearDown(self):
        (run_record.RECORD_DIR, run_record.RUNS_DIR, run_record.FINISHED_DIR,
         gate.MARKER_DIR, run_record.MARKER_DIR,
         gate_prompt._write_marker) = self.real
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_failed_marker_takes_the_ones_already_written_with_it(self):
        """The loop writes markers one at a time and nothing caught a failure partway,
        so the run held a granted class while Jon saw a traceback and read it as
        nothing having been granted."""
        written = []

        def flaky(item, klass, session):
            if klass == "azure-mutate":
                raise RuntimeError("simulated failure on the second class")
            path = gate.marker_path(item, klass, session)
            path.write_text("{}", encoding="utf-8")
            written.append(path)
            return path

        gate_prompt._write_marker = flaky
        with self.assertRaises(RuntimeError):
            gate_prompt.handle({"prompt": "approve", "session_id": "sess-1",
                                "cwd": r"C:\Git\.worktrees\PowerBI-ab-94268"})
        self.assertEqual(sorted(gate.MARKER_DIR.glob("*.json")), [])


class PromptCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.real = (run_record.RECORD_DIR, run_record.RUNS_DIR,
                     run_record.FINISHED_DIR, gate.MARKER_DIR,
                     run_record.MARKER_DIR)
        run_record.RECORD_DIR = self.tmp
        run_record.RUNS_DIR = self.tmp / "runs"
        run_record.FINISHED_DIR = self.tmp / "finished"
        run_record.RUNS_DIR.mkdir(parents=True)
        run_record.MARKER_DIR = self.tmp / "markers"
        gate.MARKER_DIR = self.tmp / "markers"
        gate.MARKER_DIR.mkdir(parents=True)

        run_record.start(94268, "Axis Code", "fix", POWERBI, "sess-1")
        run_record.set_phase(94268, "build")
        run_record.set_pending(94268, "azure-mutate", "az deployment group create")

    def tearDown(self):
        (run_record.RECORD_DIR, run_record.RUNS_DIR, run_record.FINISHED_DIR,
         gate.MARKER_DIR, run_record.MARKER_DIR) = self.real
        shutil.rmtree(self.tmp, ignore_errors=True)

    def p(self, text, session="sess-1", cwd=POWERBI):
        return gate_prompt.handle({"session_id": session, "cwd": cwd, "prompt": text})

    def granted(self, klass, session="sess-1", item=94268):
        return gate.marker_path(item, klass, session).exists()


class TestApprove(PromptCase):
    def test_bare_approve_writes_marker(self):
        self.p("approve")
        self.assertTrue(self.granted("azure-mutate"))

    def test_approved_and_case_and_whitespace_accepted(self):
        for text in ("  Approve  ", "APPROVED", "approved\n"):
            gate.marker_path(94268, "azure-mutate", "sess-1").unlink(missing_ok=True)
            run_record.set_pending(94268, "azure-mutate", "az deployment group create")
            self.p(text)
            self.assertTrue(self.granted("azure-mutate"), text)

    def test_yes_is_not_accepted(self):
        self.p("yes")
        self.assertFalse(self.granted("azure-mutate"))

    def test_approve_inside_a_sentence_is_not_accepted(self):
        self.p("please approve the deployment when you get a chance")
        self.assertFalse(self.granted("azure-mutate"))

    def test_near_miss_words_do_not_grant_approval(self):
        for text in ("y", "ok", "sure", "do it", "approve it"):
            self.p(text)
            self.assertFalse(self.granted("azure-mutate"), text)

    def test_approve_with_nothing_pending_and_nothing_named_does_nothing(self):
        run_record.clear_pending(94268)
        self.p("approve")
        self.assertFalse(self.granted("azure-mutate"))

    def test_approve_clears_the_pending_request(self):
        self.p("approve")
        self.assertIsNone(run_record.load(94268)["pending"])

    def test_one_word_grants_every_class_the_run_named(self):
        run_record.request_classes(94268, ["prod-write", "workspace-publish"])
        note = self.p("approve")
        for klass in ("prod-write", "workspace-publish", "azure-mutate"):
            self.assertTrue(self.granted(klass), klass)
        self.assertIn("prod-write", note)

    def test_a_class_the_run_never_named_is_not_granted(self):
        run_record.request_classes(94268, ["prod-write"])
        self.p("approve")
        self.assertFalse(self.granted("grant"))

    def test_marker_from_one_session_is_not_honoured_for_another(self):
        self.p("approve")
        self.assertFalse(gate.has_marker(94268, "azure-mutate", "sess-2"))

    def test_a_word_typed_in_an_unrelated_session_grants_nothing(self):
        self.p("approve", session="sess-9", cwd=CORNERSTONE)
        self.assertFalse(self.granted("azure-mutate"))
        self.assertFalse(self.granted("azure-mutate", session="sess-9"))

    def test_the_word_reaches_only_the_run_that_session_owns(self):
        run_record.start(94270, "Axis Code", "fix", CORNERSTONE, "sess-2")
        run_record.set_pending(94270, "prod-write", "sqlcmd -Q update")
        self.p("approve", session="sess-2", cwd=CORNERSTONE)
        self.assertTrue(self.granted("prod-write", session="sess-2", item=94270))
        self.assertFalse(self.granted("azure-mutate"))


class TestPause(PromptCase):
    def test_pause_moves_phase_out_of_build(self):
        self.p("pause")
        self.assertEqual(run_record.load(94268)["phase"], "paused")

    def test_pause_in_an_unrelated_session_leaves_the_run_alone(self):
        self.p("pause", session="sess-9", cwd=CORNERSTONE)
        self.assertEqual(run_record.load(94268)["phase"], "build")


class TestRelease(PromptCase):
    def _to_done(self):
        run_record.set_verdict(94268, {"result": "clean",
                                       "measurements": [{"name": "n", "before": 1,
                                                         "after": 0}]})
        run_record.set_phase(94268, "report")
        run_record.set_phase(94268, "done")

    def test_release_at_done_moves_the_record_away(self):
        self._to_done()
        note = self.p("release 94268")
        self.assertIsNotNone(note)
        self.assertFalse(run_record.record_path(94268).exists())

    def test_the_item_is_accepted_in_every_spelling_a_board_uses(self):
        self._to_done()
        self.assertIsNotNone(self.p("release AB#94268"))
        self.assertFalse(run_record.record_path(94268).exists())

    def test_a_bare_word_finishes_nothing_and_says_what_it_would_have_swept(self):
        """The word on its own used to call finish on every record in a loop.

        Every run in this repository carries the main checkout as its repo, so from
        any session sitting there one ambiguous word swept every paused and orphaned
        record at once, including a run paused deliberately to come back to.
        """
        self._to_done()
        note = self.p("release")
        self.assertIn("94268", note)
        self.assertTrue(run_record.record_path(94268).exists())

    def test_an_item_this_session_has_no_claim_on_is_not_released(self):
        self._to_done()
        self.assertIsNone(self.p("release 99999"))
        self.assertTrue(run_record.record_path(94268).exists())

    def test_release_at_build_refuses_and_leaves_the_record_alone(self):
        self.p("release 94268")
        self.assertTrue(run_record.record_path(94268).exists())
        rec = run_record.load(94268)
        self.assertEqual(rec["phase"], "build")
        self.assertIsNotNone(rec["pending"])

    def test_release_with_no_record_does_nothing(self):
        run_record.record_path(94268).unlink()
        self.assertIsNone(self.p("release"))

    def test_release_inside_a_sentence_does_nothing(self):
        self.assertIsNone(self.p("release it"))
        self.assertTrue(run_record.record_path(94268).exists())

    def test_release_from_an_unrelated_session_sweeps_only_stale_records(self):
        # Nothing stale, so a word typed by somebody who owns no run does nothing.
        self.assertIsNone(self.p("release", session="sess-9", cwd=CORNERSTONE))
        self.assertTrue(run_record.record_path(94268).exists())

    def _make_stale(self):
        rec = run_record.load(94268)
        rec["heartbeat"] = "2020-01-01T00:00:00"
        rec["started"] = "2020-01-01T00:00:00"
        run_record.record_path(94268).write_text(__import__("json").dumps(rec),
                                                 encoding="utf-8")

    def test_a_stale_record_is_not_released_from_an_unrelated_session_and_tree(self):
        """The word used to finish every stale record on the machine.

        One typed word taking a machine-wide action is the shape of the outage this
        design was rewritten after, even though a stale record is already dead. The
        word now reaches this session's records and the tree it was typed in.
        """
        self._make_stale()
        self.assertIsNone(self.p("release", session="sess-9", cwd=CORNERSTONE))
        self.assertTrue(run_record.record_path(94268).exists())

    def test_a_stale_record_is_released_from_inside_its_own_tree(self):
        """The way to reach a record whose session is gone: stand in its tree."""
        self._make_stale()
        note = self.p("release 94268", session="sess-9", cwd=POWERBI)
        self.assertIsNotNone(note)
        self.assertFalse(run_record.record_path(94268).exists())


class TestMarkerContainment(PromptCase):
    def test_a_class_that_escapes_the_marker_store_is_refused(self):
        """request_classes refuses these at the source now, so the record is written
        by hand here to prove the second check on the resolved path also holds."""
        import json as _json
        rec = run_record.load(94268)
        rec["requested_classes"] = ["../../../escaped"]
        rec["pending"] = None
        run_record.record_path(94268).write_text(_json.dumps(rec), encoding="utf-8")
        with self.assertRaises(ValueError):
            gate_prompt.handle({"session_id": "sess-1", "cwd": POWERBI,
                                "prompt": "approve"})
        escaped = list(self.tmp.parent.glob("*escaped*"))
        self.assertEqual(escaped, [])


if __name__ == "__main__":
    unittest.main()


class TestApproveByItem(PromptCase):
    """approve <item> grants a named live run from any session, desk sessions included."""

    def test_a_session_with_no_record_grants_the_run_it_names(self):
        note = self.p("approve 94268", session="desk-1", cwd=r"C:\Git\desk")
        self.assertTrue(self.granted("azure-mutate", session="sess-1"))
        self.assertFalse(self.granted("azure-mutate", session="desk-1"))
        self.assertIn("94268", note)
        self.assertIsNone(run_record.load(94268)["pending"])

    def test_the_item_may_carry_ab_or_hash_and_approved_works(self):
        for text in ("approve AB#94268", "approve #94268", "Approved 94268"):
            gate.marker_path(94268, "azure-mutate", "sess-1").unlink(missing_ok=True)
            run_record.set_pending(94268, "azure-mutate", "az deployment group create")
            self.p(text, session="desk-1", cwd=r"C:\Git\desk")
            self.assertTrue(self.granted("azure-mutate"), text)

    def test_one_marker_per_requested_class(self):
        run_record.request_classes(94268, ["prod-write", "workspace-publish"])
        self.p("approve 94268", session="desk-1", cwd=r"C:\Git\desk")
        for klass in ("prod-write", "workspace-publish", "azure-mutate"):
            self.assertTrue(self.granted(klass), klass)

    def test_an_unknown_item_says_so_and_writes_nothing(self):
        note = self.p("approve 99999", session="desk-1", cwd=r"C:\Git\desk")
        self.assertIn("99999", note)
        self.assertIn("nothing was approved", note)
        self.assertEqual(list(gate.MARKER_DIR.iterdir()), [])

    def test_two_live_records_carrying_one_item_refuse(self):
        twin = dict(run_record.load(94268), session="sess-7")
        (run_record.RUNS_DIR / "94268-twin.json").write_text(
            json.dumps(twin), encoding="utf-8")
        note = self.p("approve 94268", session="desk-1", cwd=r"C:\Git\desk")
        self.assertIn("sess-1", note)
        self.assertIn("sess-7", note)
        self.assertEqual(list(gate.MARKER_DIR.iterdir()), [])

    def test_a_sentence_after_the_word_is_not_an_approval(self):
        self.p("approve 94268 please", session="desk-1", cwd=r"C:\Git\desk")
        self.assertEqual(list(gate.MARKER_DIR.iterdir()), [])

    def test_bare_approve_is_unchanged(self):
        self.p("approve")
        self.assertTrue(self.granted("azure-mutate"))
        self.p("approve", session="desk-1", cwd=r"C:\Git\desk")
        self.assertFalse(self.granted("azure-mutate", session="desk-1"))


class TestNamedApprovalRules(PromptCase):
    """Second round: the refusals around approve <item>, and decline <item>."""

    def edit(self, **fields):
        rec = run_record.load(94268)
        rec.update(fields)
        run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")

    def test_a_record_with_no_session_is_refused_and_nothing_is_written(self):
        self.edit(session=None)
        note = self.p("approve 94268", session="desk-1", cwd=r"C:\Git\desk")
        self.assertIn("recorded no session", note)
        self.assertIn("in its own pane", note)
        self.assertEqual(list(gate.MARKER_DIR.iterdir()), [])

    def test_a_record_with_nothing_requested_and_nothing_pending_is_told_so(self):
        run_record.clear_pending(94268)
        note = self.p("approve 94268", session="desk-1", cwd=r"C:\Git\desk")
        self.assertIn("no class requested", note)
        self.assertEqual(list(gate.MARKER_DIR.iterdir()), [])

    def test_the_reply_names_the_runs_session(self):
        note = self.p("approve 94268", session="desk-1", cwd=r"C:\Git\desk")
        self.assertIn("session sess-1", note)
        self.assertNotIn("this session", note)

    def test_the_item_must_be_one_number_with_an_optional_prefix(self):
        for text in ("approve b94268", "approve 94268x", "approve ab#", "approve #ab94268",
                     "approve 9426"):
            self.p(text, session="desk-1", cwd=r"C:\Git\desk")
            self.assertEqual(list(gate.MARKER_DIR.iterdir()), [], text)
        for text in ("approve AB#94268", "approve ab94268", "approve #94268"):
            gate.marker_path(94268, "azure-mutate", "sess-1").unlink(missing_ok=True)
            run_record.set_pending(94268, "azure-mutate", "az deployment group create")
            self.p(text, session="desk-1", cwd=r"C:\Git\desk")
            self.assertTrue(self.granted("azure-mutate"), text)

    def test_decline_clears_pending_and_writes_no_marker(self):
        run_record.request_classes(94268, ["prod-write"])
        note = self.p("decline 94268", session="desk-1", cwd=r"C:\Git\desk")
        self.assertEqual(note, "Declined for AB#94268; the run keeps no grant")
        self.assertIsNone(run_record.load(94268)["pending"])
        self.assertEqual(list(gate.MARKER_DIR.iterdir()), [])

    def test_declined_and_the_prefixes_work_and_an_unknown_item_says_so(self):
        self.assertIn("Declined for AB#94268", self.p("Declined AB#94268", session="d"))
        self.assertIn("nothing was declined", self.p("decline 99999", session="d"))

    def test_decline_in_a_sentence_does_nothing(self):
        self.assertIsNone(self.p("decline 94268 please", session="d"))
        self.assertIsNotNone(run_record.load(94268)["pending"])


class TestPreprodWords(PromptCase):
    """preprod and preprod drop, typed in a session the desk marked active for a concern."""

    def setUp(self):
        super().setUp()
        self.desk = self.tmp / "desk"
        (self.desk / ".active").mkdir(parents=True)
        self.env = os.environ.get("DESK_ROOT")
        os.environ["DESK_ROOT"] = str(self.desk)
        self.flag = os.environ.get("WORK_STATE_REAL")
        os.environ["WORK_STATE_REAL"] = "1"
        import preprod_store
        from datetime import date
        self.today = mock.patch.object(preprod_store, "_today", return_value=date(2026, 9, 1))
        self.today.start()
        for name in ("c1", "c2"):
            (self.desk / name).mkdir()
            (self.desk / name / "concern.json").write_text(
                json.dumps({"concern": name}), encoding="utf-8")
        self.p("/desk c1", session="desk-1")

    def tearDown(self):
        self.today.stop()
        if self.flag is None:
            os.environ.pop("WORK_STATE_REAL", None)
        else:
            os.environ["WORK_STATE_REAL"] = self.flag
        if self.env is None:
            os.environ.pop("DESK_ROOT", None)
        else:
            os.environ["DESK_ROOT"] = self.env
        super().tearDown()

    def live(self):
        import preprod_store
        return preprod_store.live("c1", run_record.RECORD_DIR)

    def test_a_declaration_is_written_for_the_active_concern(self):
        note = self.p("preprod SDPRODDW.database.windows.net [STG] until 2026-12-31 Scratch loads for 94268",
                      session="desk-1", cwd=r"C:\Git\desk")
        found = self.live()
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0]["host"], found[0]["schema"], found[0]["until"]),
                         ("sdproddw", "stg", "2026-12-31"))
        self.assertEqual(found[0]["note"], "Scratch loads for 94268")
        self.assertIn("stg", note)
        self.assertIn("c1", note)
        self.assertIn("2026-12-31", note)

    def test_no_active_concern_says_so_and_writes_nothing(self):
        note = self.p("preprod sdproddw stg until 2026-12-31 why", session="desk-9",
                      cwd=r"C:\Git\desk")
        self.assertIn("no active concern", note)
        self.assertFalse((run_record.RECORD_DIR / "preproduction.json").exists())

    def test_drop_removes_it_and_names_what_went(self):
        self.p("preprod sdproddw stg until 2026-12-31 why", session="desk-1")
        note = self.p("preprod drop sdproddw stg", session="desk-1")
        self.assertEqual(self.live(), [])
        self.assertIn("Dropped", note)
        self.assertIn("stg", note)
        self.assertIn("nothing was dropped", self.p("preprod drop sdproddw stg", session="desk-1"))

    def test_bad_input_is_explained_and_writes_nothing(self):
        for text in ("preprod sdproddw cust until 2026-12-31 why",
                     "preprod prddb09 stg until 2026-12-31 why",
                     "preprod sdproddw stg until tomorrow why",
                     "preprod sdproddw stg until 2026-12-31",
                     "preprod sdproddw stg"):
            note = self.p(text, session="desk-1")
            self.assertTrue(note, text)
            self.assertEqual(self.live(), [], text)

    def test_a_declaration_does_not_touch_the_approval_markers(self):
        self.p("preprod sdproddw stg until 2026-12-31 why", session="desk-1")
        self.assertEqual(list(gate.MARKER_DIR.iterdir()), [])


class TestDeclineAndMalformedItems(PromptCase):
    def test_decline_removes_every_marker_for_the_item_and_leaves_others(self):
        run_record.request_classes(94268, ["prod-write"])
        self.p("approve")
        run_record.start(94270, "Axis Code", "fix", CORNERSTONE, "sess-2")
        gate_prompt._write_marker(94270, "prod-write", "sess-2")
        self.assertTrue(self.granted("prod-write"))
        self.p("decline 94268", session="desk-1", cwd=r"C:\Git\desk")
        self.assertFalse(self.granted("prod-write"))
        self.assertFalse(self.granted("azure-mutate"))
        self.assertTrue(self.granted("prod-write", session="sess-2", item=94270))

    def test_a_malformed_item_is_not_recognised_rather_than_not_found(self):
        for text in ("approve soon", "decline it", "approve 94268x", "decline AB#"):
            note = self.p(text, session="desk-1")
            self.assertIn("not recognised", note, text)
            self.assertNotIn("No live run", note, text)
        self.assertEqual(list(gate.MARKER_DIR.iterdir()), [])
        self.assertIsNotNone(run_record.load(94268)["pending"])


class TestRoundThreeWords(PromptCase):
    def setUp(self):
        super().setUp()
        self.desk = self.tmp / "desk"
        (self.desk / ".active").mkdir(parents=True)
        self.env = os.environ.get("DESK_ROOT")
        os.environ["DESK_ROOT"] = str(self.desk)
        self.flag = os.environ.get("WORK_STATE_REAL")
        os.environ["WORK_STATE_REAL"] = "1"
        import preprod_store
        from datetime import date
        self.today = mock.patch.object(preprod_store, "_today", return_value=date(2026, 9, 1))
        self.today.start()
        (self.desk / "c1").mkdir()
        (self.desk / "c1" / "concern.json").write_text(
            json.dumps({"concern": "c1"}), encoding="utf-8")
        self.p("/desk c1", session="desk-1")

    def tearDown(self):
        self.today.stop()
        if self.flag is None:
            os.environ.pop("WORK_STATE_REAL", None)
        else:
            os.environ["WORK_STATE_REAL"] = self.flag
        if self.env is None:
            os.environ.pop("DESK_ROOT", None)
        else:
            os.environ["DESK_ROOT"] = self.env
        super().tearDown()

    def stored(self):
        import preprod_store
        return preprod_store.live("c1", run_record.RECORD_DIR)

    def test_an_unwritable_store_is_a_reply_not_a_traceback(self):
        os.environ.pop("WORK_STATE_REAL")
        note = self.p("preprod sdproddw stg until 2026-12-31 why", session="desk-1")
        self.assertIn("Nothing was declared", note)
        self.assertEqual(self.stored(), [])
        import preprod_store
        with mock.patch.object(preprod_store, "declare", side_effect=OSError("disk full")):
            os.environ["WORK_STATE_REAL"] = "1"
            note = self.p("preprod sdproddw stg until 2026-12-31 why", session="desk-1")
        self.assertEqual(note, "Nothing was declared: disk full.")

    def test_only_a_typed_desk_word_for_a_real_concern_makes_a_session_active(self):
        self.p("/desk nowhere", session="desk-2")
        self.p("/desk ..", session="desk-3")
        self.p("/desk c1/../c1", session="desk-4")
        self.p("/desk c1 extra words", session="desk-5")
        (self.desk / ".active" / "desk-6.txt").write_text("c1", encoding="utf-8")
        for session in ("desk-2", "desk-3", "desk-4", "desk-5", "desk-6"):
            note = self.p("preprod sdproddw stg until 2026-12-31 why", session=session)
            self.assertIn("no active concern", note, session)
        self.assertEqual(self.stored(), [])

    def test_the_drop_replies_put_the_host_where_the_host_belongs(self):
        self.p("preprod SDPRODDW.database.windows.net [STG] until 2026-12-31 why",
               session="desk-1")
        note = self.p("preprod drop SDPRODDW.database.windows.net [STG]", session="desk-1")
        self.assertEqual(note, "Dropped the pre-production declaration for stg on sdproddw, "
                               "concern c1.")
        note = self.p("preprod drop sdproddw stg", session="desk-1")
        self.assertEqual(note, "No declaration for stg on sdproddw in concern c1, so "
                               "nothing was dropped.")

    def test_a_schema_named_drop_is_refused(self):
        note = self.p("preprod sdproddw drop until 2026-12-31 why", session="desk-1")
        self.assertIn("Nothing was declared", note)
        self.assertEqual(self.stored(), [])

    def test_decline_removes_a_marker_whose_body_does_not_parse(self):
        broken = gate.MARKER_DIR / "94268-prod-write-sess-1.json"
        broken.write_text("{not json", encoding="utf-8")
        other = gate.MARKER_DIR / "942681-prod-write-sess-1.json"
        other.write_text("{}", encoding="utf-8")
        self.p("decline 94268", session="desk-1")
        self.assertFalse(broken.exists())
        self.assertTrue(other.exists())


class TestTheTypingSessionIsStamped(PromptCase):
    def setUp(self):
        super().setUp()
        self.desk = self.tmp / "desk"
        (self.desk / ".active").mkdir(parents=True)
        (self.desk / "c1").mkdir()
        (self.desk / "c1" / "concern.json").write_text(json.dumps({"concern": "c1"}),
                                                        encoding="utf-8")
        self.saved = {k: os.environ.get(k) for k in ("DESK_ROOT", "WORK_STATE_REAL")}
        os.environ["DESK_ROOT"] = str(self.desk)
        os.environ["WORK_STATE_REAL"] = "1"
        import preprod_store
        from datetime import date
        self.today = mock.patch.object(preprod_store, "_today", return_value=date(2026, 9, 1))
        self.today.start()
        self.p("/desk c1", session="desk-1")
        self.p("/desk c1", session="sess-1")

    def tearDown(self):
        self.today.stop()
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        super().tearDown()

    def stamps(self):
        import preprod_store
        data = json.loads(preprod_store.path(run_record.RECORD_DIR).read_text(encoding="utf-8"))
        return [e["by"] for e in data["entries"]]

    def test_the_session_that_typed_the_word_is_the_stamp(self):
        self.p("preprod sdproddw stg until 2026-12-31 why", session="desk-1")
        self.assertEqual(self.stamps(), ["desk-1"])

    def test_a_run_session_is_never_recorded_as_a_desk_so_it_declares_nothing(self):
        """sess-1 owns the unfinished record the fixture starts, so the desk word typed there
        records nothing and the preprod word finds no concern."""
        note = self.p("preprod sdproddw stg until 2026-12-31 why", session="sess-1")
        self.assertIn("no active concern", note)
        self.assertIsNone(run_record.desk_session_concern("sess-1"))


class TestTheTypedPauseWritesItsMarker(PromptCase):
    def test_pause_writes_a_marker_keyed_like_an_approval_and_moves_the_phase(self):
        note = self.p("pause")
        self.assertIn("paused", note)
        self.assertEqual(run_record.load(94268)["phase"], "paused")
        marker = gate.marker_path(94268, "pause", "sess-1")
        self.assertTrue(marker.exists())
        self.assertEqual(json.loads(marker.read_text(encoding="utf-8"))["class"], "pause")

    def test_a_pause_marker_is_not_an_approval(self):
        self.p("pause")
        self.assertFalse(run_record.holds_an_approval(94268))
        self.assertTrue(run_record.pause_marker_exists(94268))
        self.assertFalse(self.granted("azure-mutate"))


class TestTheDeskWord(PromptCase):
    def setUp(self):
        super().setUp()
        self.desk = self.tmp / "desk"
        (self.desk / "c1").mkdir(parents=True)
        (self.desk / "c1" / "concern.json").write_text(json.dumps({"concern": "c1"}),
                                                        encoding="utf-8")
        self.saved = {k: os.environ.get(k) for k in ("DESK_ROOT", "WORK_STATE_REAL")}
        os.environ["DESK_ROOT"] = str(self.desk)
        os.environ["WORK_STATE_REAL"] = "1"

    def tearDown(self):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        super().tearDown()

    def test_r9_a_session_holding_only_an_orphaned_record_may_open_a_desk(self):
        run_record.sweep("sess-1")
        self.assertEqual(run_record.load(94268)["phase"], "orphaned")
        note = self.p("/desk c1", session="sess-1")
        self.assertIn("c1", note)
        self.assertEqual(run_record.desk_session_concern("sess-1"), "c1")

    def test_r9_a_run_session_is_told_why_the_desk_word_did_nothing(self):
        note = self.p("/desk c1", session="sess-1")
        self.assertIn("94268", note)
        self.assertIsNone(run_record.desk_session_concern("sess-1"))

    def test_a_desk_concern_word_records_the_session(self):
        note = self.p("/desk c1", session="desk-1")
        self.assertIn("c1", note)
        self.assertEqual(run_record.desk_session_concern("desk-1"), "c1")

    def test_an_unknown_concern_a_run_session_and_extra_words_record_nothing(self):
        self.p("/desk nowhere", session="desk-1")
        self.p("/desk c1", session="sess-1")  # a run session, told so and recorded nowhere
        self.p("/desk c1 and more", session="desk-2")
        self.p("/desk", session="desk-3")
        self.p("/desk c1", session="none")
        for session in ("desk-1", "sess-1", "desk-2", "desk-3", "none"):
            self.assertIsNone(run_record.desk_session_concern(session), session)

    def test_an_item_typed_after_the_concern_is_bound_and_honoured(self):
        from unittest import mock
        self.p("/desk c1", session="desk-1")
        self.assertIn("AB#94266", self.p("/desk 94266", session="desk-1"))
        with mock.patch.object(run_record, "desk_names_concern",
                               run_record._real_desk_names_concern):
            self.assertEqual(run_record.bound_concern(94266), "c1")
            self.assertIn("AB#94270", self.p("/desk check AB#94270 please", session="desk-1"))
            self.assertEqual(run_record.bound_concern("94270"), "c1")
            self.assertIsNone(self.p("/desk check the numbers", session="desk-1"))

    def test_an_item_typed_where_no_concern_is_recorded_binds_nothing(self):
        self.assertIsNone(self.p("/desk 94266", session="desk-9"))
        self.assertIsNone(run_record.bound_concern(94266))

    def test_a_dispatched_binding_and_a_typed_one_both_bind(self):
        from unittest import mock
        self.p("/desk c1", session="desk-1")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "desk-1"}), \
                mock.patch.object(run_record, "desk_names_concern",
                                  run_record._real_desk_names_concern):
            run_record.bind_concern(94271, "c1")
            self.p("/desk 94272", session="desk-1")
            self.assertEqual([run_record.bound_concern(n) for n in (94271, 94272)],
                             ["c1", "c1"])



class TestSlugKeys(PromptCase):
    """approve, decline and release take the exact key of an existing record, so a desk
    station keyed by a slug can be granted from the desk. Exact only: no prefix, no
    other case, no fuzzy match, and a number still reaches its record as before."""

    SLUG = "hands-rows-clear-themselves"

    def setUp(self):
        super().setUp()
        run_record.start(self.SLUG, "Axis Code", "build", CORNERSTONE, "sess-3")
        run_record.request_classes(self.SLUG, ["prod-write"])

    def test_approve_grants_a_slug_keyed_run_from_the_desk(self):
        note = self.p("approve %s" % self.SLUG, session="desk-1", cwd=r"C:\Git\desk")
        self.assertIn(self.SLUG, note)
        self.assertTrue(self.granted("prod-write", session="sess-3", item=self.SLUG))
        self.assertFalse(self.granted("azure-mutate"))

    def test_decline_clears_a_slug_keyed_runs_grant(self):
        self.p("approve %s" % self.SLUG, session="desk-1", cwd=r"C:\Git\desk")
        note = self.p("decline %s" % self.SLUG, session="desk-1", cwd=r"C:\Git\desk")
        self.assertIn("Declined", note)
        self.assertFalse(self.granted("prod-write", session="sess-3", item=self.SLUG))

    def test_release_finishes_a_slug_keyed_record_by_its_key(self):
        run_record.set_verdict(self.SLUG, {"measurements": [{"name": "n", "value": 1}]})
        run_record.set_phase(self.SLUG, "done")
        note = self.p("release %s" % self.SLUG, session="sess-3", cwd=CORNERSTONE)
        self.assertIn("released", note)
        self.assertFalse(run_record.record_path(self.SLUG).exists())

    def test_a_prefix_another_case_or_an_unknown_slug_matches_nothing(self):
        for text in ("approve hands-rows", "approve Hands-Rows-Clear-Themselves",
                     "approve hands-rows-clear-themselves-2", "decline hands",
                     "approve hands-rows-clear-themselve"):
            note = self.p(text, session="desk-1", cwd=r"C:\Git\desk")
            self.assertIn("not recognised", note, text)
        self.assertEqual(list(gate.MARKER_DIR.iterdir()), [])
        self.assertTrue(run_record.record_path(self.SLUG).exists())

    def test_release_of_a_prefix_finishes_nothing(self):
        run_record.set_verdict(self.SLUG, {"measurements": [{"name": "n", "value": 1}]})
        run_record.set_phase(self.SLUG, "done")
        self.assertIsNone(self.p("release hands-rows", session="sess-3", cwd=CORNERSTONE))
        self.assertTrue(run_record.record_path(self.SLUG).exists())

    def test_an_exact_key_wins_over_reading_it_as_a_number(self):
        """start now refuses a key such as ab94268, so this record is written by hand, the
        shape of one made before that refusal. Typed exactly, it names itself and not
        94268."""
        rec = dict(run_record.load(94268), item="ab94268", session="sess-5",
                   requested_classes=["prod-write"], pending=None)
        run_record.record_path("ab94268").write_text(json.dumps(rec), encoding="utf-8")
        self.p("approve ab94268", session="desk-1", cwd=r"C:\Git\desk")
        self.assertTrue(self.granted("prod-write", session="sess-5", item="ab94268"))
        self.assertFalse(self.granted("azure-mutate"))
        self.assertFalse(self.granted("prod-write", session="sess-1"))
        self.p("decline ab94268", session="desk-1", cwd=r"C:\Git\desk")
        self.assertFalse(self.granted("prod-write", session="sess-5", item="ab94268"))
        self.assertIsNotNone(run_record.load(94268)["pending"])

    def test_numbers_still_name_their_record(self):
        self.p("approve AB#94268", session="desk-1", cwd=r"C:\Git\desk")
        self.assertTrue(self.granted("azure-mutate"))
        self.assertFalse(self.granted("prod-write", session="sess-3", item=self.SLUG))


class TestStaleRecordsStillTakeTheWord(PromptCase):
    """The gate holds a stale record to its own session, so the word has to reach it too:
    an approve typed on a resumed run used to grant nothing."""

    def make_stale(self):
        rec = run_record.load(94268)
        rec["heartbeat"] = "2020-01-01T00:00:00"
        rec["started"] = "2020-01-01T00:00:00"
        run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
        self.assertFalse(run_record.is_live(run_record.load(94268)))

    def test_bare_approve_in_the_runs_own_session_grants(self):
        self.make_stale()
        self.p("approve")
        self.assertTrue(self.granted("azure-mutate"))

    def test_approve_and_decline_by_item_reach_a_stale_run(self):
        self.make_stale()
        self.p("approve 94268", session="desk-1", cwd=r"C:\Git\desk")
        self.assertTrue(self.granted("azure-mutate"))
        self.p("decline 94268", session="desk-1", cwd=r"C:\Git\desk")
        self.assertFalse(self.granted("azure-mutate"))

    def test_an_orphaned_record_takes_the_word_in_its_own_session_and_the_desk(self):
        """A clean session end orphans a build record, and a resumed session carries the
        same id, so the word has to reach it there and from the desk."""
        run_record.sweep("sess-1")
        self.assertEqual(run_record.load(94268)["phase"], "orphaned")
        self.p("approve")
        self.assertTrue(self.granted("azure-mutate"))
        gate.marker_path(94268, "azure-mutate", "sess-1").unlink()
        run_record.set_pending(94268, "azure-mutate", "az deployment group create")
        self.p("approve 94268", session="desk-1", cwd=r"C:\Git\desk")
        self.assertTrue(self.granted("azure-mutate"))

    def test_a_done_record_still_takes_no_approval(self):
        rec = run_record.load(94268)
        rec["phase"] = "done"
        run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
        note = self.p("approve 94268", session="desk-1", cwd=r"C:\Git\desk")
        self.assertIn("nothing was approved", note)
        self.assertEqual(list(gate.MARKER_DIR.iterdir()), [])



class TestRoundThreePrompt(PromptCase):
    def test_r7_bare_approve_reaches_the_live_run_over_an_orphaned_leftover(self):
        rec = run_record.load(94268)
        rec.update(phase="orphaned", pending=None, requested_classes=["prod-write"],
                   heartbeat="2026-09-01T00:00:00", started="2026-09-01T00:00:00")
        run_record.record_path(94268).write_text(json.dumps(rec), encoding="utf-8")
        run_record.start(94270, "Axis Code", "fix", POWERBI, "sess-1",
                         worktree=r"C:\Git\.worktrees\PowerBI-ab-94270")
        run_record.request_classes(94270, ["azure-mutate"])
        run_record.set_phase(94270, "build")
        note = self.p("approve", cwd=POWERBI)
        self.assertIn("94270", note)
        self.assertTrue(self.granted("azure-mutate", item=94270))
        self.assertFalse(self.granted("prod-write"))


class TestARelayedWordGrantsNothing(PromptCase):
    """Only Jon's own keystrokes in a pane may write a marker, a pause or a declaration.

    The desk reaches a station by SendMessage, which arrives there as a user turn framed by
    the harness: "Another Claude session sent a message:", an <agent-message from=...> tag,
    and for a subagent a "[Subagent hand-back]" line. Whether the prompt hook fires on such a
    turn was not measurable from the station transcript, so the hook refuses the frame itself.
    """

    FRAMES = (
        'Another Claude session sent a message:\n<agent-message from="abc123">\n%s\n</agent-message>',
        '<agent-message from="abc123">\n%s\n</agent-message>',
        'Another Claude session sent a message:\n<agent-message from="abc123">\n'
        '[Subagent hand-back] The text below is the final report of a subagent.\n  %s',
        '[Subagent hand-back]\n%s',
        '%s\n<agent-message from="abc123">\nnothing else\n</agent-message>',
        'Another Claude session sent a message:\n%s',
        '<cross-session-message from="abc123">\n%s\n</cross-session-message>',
        '%s\n</cross-session-message>',
        '%s <cross-session-message from="abc123">',
        '<teammate-message teammate_id="abc123">\n%s\n</teammate-message>',
    )

    def setUp(self):
        super().setUp()
        self.desk = self.tmp / "desk"
        (self.desk / ".active").mkdir(parents=True)
        (self.desk / "c1").mkdir()
        (self.desk / "c1" / "concern.json").write_text(
            json.dumps({"concern": "c1"}), encoding="utf-8")
        self.env = os.environ.get("DESK_ROOT")
        os.environ["DESK_ROOT"] = str(self.desk)
        self.flag = os.environ.get("WORK_STATE_REAL")
        os.environ["WORK_STATE_REAL"] = "1"
        self.p("/desk c1", session="desk-1")

    def tearDown(self):
        if self.flag is None:
            os.environ.pop("WORK_STATE_REAL", None)
        else:
            os.environ["WORK_STATE_REAL"] = self.flag
        if self.env is None:
            os.environ.pop("DESK_ROOT", None)
        else:
            os.environ["DESK_ROOT"] = self.env
        super().tearDown()

    def relayed(self, word, session="sess-1", cwd=POWERBI):
        for frame in self.FRAMES:
            note = self.p(frame % word, session=session, cwd=cwd)
            self.assertIn("relayed word grants nothing", note or "", (frame, word))
            self.assertEqual(list(gate.MARKER_DIR.iterdir()), [], (frame, word))
            rec = run_record.load(94268)
            self.assertEqual(rec["phase"], "build", (frame, word))
            self.assertIsNotNone(rec["pending"], (frame, word))

    def test_approve_in_each_frame(self):
        self.relayed("approve")
        self.relayed("Approved")

    def test_approve_an_item_in_each_frame(self):
        self.relayed("approve 94268", session="desk-1", cwd=r"C:\Git\desk")
        self.relayed("approve AB#94268", session="desk-1", cwd=r"C:\Git\desk")

    def test_decline_an_item_in_each_frame(self):
        self.relayed("decline 94268", session="desk-1", cwd=r"C:\Git\desk")

    def test_release_an_item_in_each_frame(self):
        self.relayed("release 94268")

    def test_pause_in_each_frame(self):
        self.relayed("pause")

    def test_the_preprod_words_in_each_frame(self):
        for word in ("preprod sdproddw stg until 2026-12-31 why", "preprod drop sdproddw stg"):
            for frame in self.FRAMES:
                note = self.p(frame % word, session="desk-1", cwd=r"C:\Git\desk")
                self.assertIn("relayed word grants nothing", note or "", (frame, word))
        import preprod_store
        self.assertEqual(preprod_store.live("c1", run_record.RECORD_DIR), [])

    def test_the_desk_word_in_a_frame_records_nothing(self):
        for frame in self.FRAMES:
            note = self.p(frame % "/desk c1", session="desk-2", cwd=r"C:\Git\desk")
            self.assertIn("relayed word grants nothing", note or "", frame)
        self.assertIsNone(run_record.desk_session_concern("desk-2"))

    def test_the_same_words_typed_plainly_still_work(self):
        self.p("approve")
        self.assertTrue(self.granted("azure-mutate"))

    def test_a_report_that_merely_mentions_a_word_is_not_refused(self):
        frame = ('Another Claude session sent a message:\n<agent-message from="abc123">\n'
                 '[Subagent hand-back] The report follows:\n  Checked it, then asked to approve the '
                 'plan.\n  release notes are attached\n</agent-message>')
        self.assertIsNone(self.p(frame))

    def test_a_declaration_with_the_frame_after_it_writes_no_file(self):
        import preprod_store
        for word in ("preprod sdproddw stg until 2026-12-31 why",
                     "preprod drop sdproddw stg"):
            note = self.p(word + '\n<agent-message from="abc123">\nhi\n</agent-message>',
                          session="desk-1", cwd=r"C:\Git\desk")
            self.assertIn("relayed word grants nothing", note)
        self.assertEqual(preprod_store.live("c1", run_record.RECORD_DIR), [])
        self.assertFalse((run_record.RECORD_DIR / "preproduction.json").exists())

    def test_a_desk_binding_with_the_frame_after_it_writes_no_file(self):
        note = self.p("/desk 94268\n[Subagent hand-back] report", session="desk-1",
                      cwd=r"C:\Git\desk")
        self.assertIn("relayed word grants nothing", note)
        self.assertFalse((run_record.RECORD_DIR / "concern-bindings.json").exists())


class TestTheDeskRepliesAreNotWords(PromptCase):
    """granted <key> and declined <key> are what the desk sends a station. Typed or relayed,
    neither may write anything."""

    def test_granted_writes_nothing(self):
        for text in ("granted 94268", "granted AB#94268", "Granted 94268", "granted",
                     'Another Claude session sent a message:\n<agent-message from="d">\n'
                     'granted 94268\n</agent-message>'):
            self.assertIsNone(self.p(text, session="desk-1", cwd=r"C:\Git\desk"), text)
            self.assertEqual(list(gate.MARKER_DIR.iterdir()), [], text)
        self.assertIsNotNone(run_record.load(94268)["pending"])

    def test_declined_with_a_key_after_a_relay_writes_nothing_and_a_bare_declined_is_unknown(self):
        self.assertIsNone(self.p("declined", session="desk-1", cwd=r"C:\Git\desk"))
        self.assertIsNone(self.p("declined 94268 for now", session="desk-1", cwd=r"C:\Git\desk"))
        self.assertIsNotNone(run_record.load(94268)["pending"])
        self.assertEqual(list(gate.MARKER_DIR.iterdir()), [])

    def test_the_hook_vocabulary_has_no_granted(self):
        known = gate_prompt.APPROVE | gate_prompt.PAUSE | gate_prompt.RELEASE | gate_prompt.DECLINE
        self.assertNotIn("granted", known)
