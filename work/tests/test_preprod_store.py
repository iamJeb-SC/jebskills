"""Tests for the guarded declaration store."""

import os
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path

import preprod_store


class TestPreprodStore(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.flag = os.environ.get("WORK_STATE_REAL")
        os.environ["WORK_STATE_REAL"] = "1"

    def tearDown(self):
        if self.flag is None:
            os.environ.pop("WORK_STATE_REAL", None)
        else:
            os.environ["WORK_STATE_REAL"] = self.flag
        shutil.rmtree(self.tmp, ignore_errors=True)

    def declare(self, **over):
        args = dict(concern="c1", host="sdproddw", schema="stg", until="2026-12-31",
                    note="scratch load", store_dir=self.tmp, today=date(2026, 9, 1))
        args.update(over)
        return preprod_store.declare(**args)

    def test_the_file_is_preproduction_json_in_the_store_folder(self):
        self.declare()
        self.assertEqual(preprod_store.path(self.tmp), self.tmp / "preproduction.json")
        self.assertTrue((self.tmp / "preproduction.json").exists())

    def test_the_host_is_stripped_lowercased_and_cut_at_the_first_dot(self):
        entry = self.declare(host="  SDPRODDW.database.windows.net ")
        self.assertEqual(entry["host"], "sdproddw")

    def test_only_the_warehouse_host_is_accepted(self):
        for host in ("prddb09", "e21", "", "sdproddw2"):
            with self.assertRaises(ValueError, msg=host):
                self.declare(host=host)

    def test_the_schema_loses_brackets_and_case_and_cust_is_refused(self):
        self.assertEqual(self.declare(schema=" [STG] ")["schema"], "stg")
        for schema in ("cust", "[Cust]", "CUST"):
            with self.assertRaises(ValueError, msg=schema):
                self.declare(schema=schema)
        for schema in ("", "a.b", "a b"):
            with self.assertRaises(ValueError, msg=schema):
                self.declare(schema=schema)

    def test_until_has_to_be_an_iso_date_and_is_normalised(self):
        self.assertEqual(self.declare(until=" 2026-12-31 ")["until"], "2026-12-31")
        for until in ("", "31/12/2026", "2026-13-01", "soon", "20261231", "2026-1-5"):
            with self.assertRaises(ValueError, msg=until):
                self.declare(until=until)

    def test_a_past_date_and_one_over_a_year_out_are_refused_with_their_own_message(self):
        with self.assertRaisesRegex(ValueError, "in the past"):
            self.declare(until="2026-08-31")
        self.assertEqual(self.declare(until="2026-09-01")["until"], "2026-09-01")
        with self.assertRaisesRegex(ValueError, "more than one year"):
            self.declare(until="2027-09-04")
        self.assertEqual(self.declare(until="2027-09-01")["until"], "2027-09-01")
        with self.assertRaisesRegex(ValueError, "hyphenated"):
            self.declare(until="20991231")

    def test_the_horizon_is_one_calendar_year_by_date_arithmetic(self):
        self.assertEqual(self.declare(until="2027-09-01")["until"], "2027-09-01")
        with self.assertRaisesRegex(ValueError, "more than one year"):
            self.declare(until="2027-09-02")
        leap = date(2028, 2, 29)
        self.assertEqual(self.declare(until="2029-02-28", today=leap)["until"], "2029-02-28")
        with self.assertRaisesRegex(ValueError, "more than one year"):
            self.declare(until="2029-03-01", today=leap)

    def test_the_private_writer_asks_for_the_same_opt_in(self):
        """_write was reachable directly with store_dir None, which is the live store, and
        carried no check of its own."""
        os.environ.pop("WORK_STATE_REAL", None)
        with self.assertRaises(PermissionError):
            preprod_store._write([], self.tmp)
        self.assertFalse((self.tmp / "preproduction.json").exists())
        os.environ["WORK_STATE_REAL"] = "1"
        preprod_store._write([], self.tmp)
        self.assertTrue((self.tmp / "preproduction.json").exists())

    def test_a_caller_that_belongs_to_a_live_run_is_refused_whatever_the_variable_says(self):
        from unittest import mock
        import run_record
        self.declare()
        with mock.patch.object(run_record, "caller_owns_a_run", return_value=True):
            with self.assertRaisesRegex(PermissionError, "run"):
                self.declare(schema="other")
            with self.assertRaisesRegex(PermissionError, "run"):
                preprod_store.retract("c1", "sdproddw", "stg", store_dir=self.tmp)
        self.assertEqual(len(preprod_store.live("c1", self.tmp, today=date(2026, 9, 1))), 1)

    def test_a_declaration_records_the_session_that_made_it(self):
        entry = self.declare()
        self.assertEqual(entry["by"], "desk-suite-session")
        entry = preprod_store.declare("c1", "sdproddw", "other", "2026-12-31", "why",
                                      store_dir=self.tmp, today=date(2026, 9, 1), by="desk-9")
        self.assertEqual(entry["by"], "desk-9")
        os.environ.pop("CLAUDE_CODE_SESSION_ID")
        with self.assertRaisesRegex(ValueError, "session"):
            self.declare(schema="third")

    def test_live_drops_a_declaration_made_by_a_session_with_an_unfinished_run(self):
        import run_record
        self.declare()
        preprod_store.declare("c1", "sdproddw", "mine", "2026-12-31", "why", store_dir=self.tmp,
                              today=date(2026, 9, 1), by="station-1")
        from unittest import mock
        with mock.patch.object(run_record, "unfinished_sessions", return_value={"station-1"}):
            schemas = [e["schema"] for e in preprod_store.live("c1", self.tmp, today=date(2026, 9, 1))]
        self.assertEqual(schemas, ["stg"])

    def test_live_drops_an_entry_with_no_stamp_and_closes_when_it_cannot_tell(self):
        import json
        from unittest import mock
        import run_record
        (self.tmp / "preproduction.json").write_text(json.dumps({"entries": [
            {"concern": "c1", "host": "sdproddw", "schema": "old", "until": "2026-12-31",
             "note": "x"}]}), encoding="utf-8")
        self.assertEqual(preprod_store.live("c1", self.tmp, today=date(2026, 9, 1)), [])
        self.declare()
        with mock.patch.object(run_record, "unfinished_sessions", side_effect=OSError("x")):
            self.assertEqual(preprod_store.live("c1", self.tmp, today=date(2026, 9, 1)), [])

    def test_live_honours_a_stamp_only_when_the_desk_marked_the_writer(self):
        import run_record
        from unittest import mock
        self.declare()
        with mock.patch.object(run_record, "desk_names_concern",
                               run_record._real_desk_names_concern), \
                mock.patch.object(run_record, "RECORD_DIR", self.tmp / "gate-state"):
            self.assertEqual(preprod_store.live("c1", self.tmp, today=date(2026, 9, 1)), [])
            run_record.record_desk_session("desk-suite-session", "c1")
            self.assertEqual(len(preprod_store.live("c1", self.tmp, today=date(2026, 9, 1))), 1)
            run_record.record_desk_session("desk-suite-session", "c2")
            self.assertEqual(preprod_store.live("c1", self.tmp, today=date(2026, 9, 1)), [])

    def test_retract_needs_a_session_the_way_declare_does(self):
        self.declare()
        os.environ.pop("CLAUDE_CODE_SESSION_ID")
        with self.assertRaisesRegex(ValueError, "session"):
            preprod_store.retract("c1", "sdproddw", "stg", store_dir=self.tmp)
        self.assertTrue(preprod_store.retract("c1", "sdproddw", "stg", store_dir=self.tmp,
                                              by="desk-3"))

    def test_a_schema_named_drop_is_refused(self):
        with self.assertRaisesRegex(ValueError, "drop"):
            self.declare(schema="drop")
        with self.assertRaisesRegex(ValueError, "drop"):
            self.declare(schema="[Drop]")

    def test_both_writers_refuse_without_the_opt_in(self):
        self.declare()
        os.environ.pop("WORK_STATE_REAL")
        with self.assertRaises(PermissionError):
            self.declare(schema="other")
        with self.assertRaises(PermissionError):
            preprod_store.retract("c1", "sdproddw", "stg", store_dir=self.tmp)
        os.environ["WORK_STATE_REAL"] = "0"
        with self.assertRaises(PermissionError):
            self.declare(schema="other")
        self.assertEqual(len(preprod_store.live("c1", self.tmp)), 1)

    def test_a_blank_note_is_refused(self):
        for note in ("", "   ", None):
            with self.assertRaises(ValueError, msg=repr(note)):
                self.declare(note=note)

    def test_the_same_host_and_schema_replaces_and_another_concern_does_not(self):
        self.declare(until="2026-11-01")
        self.declare(until="2026-12-01")
        self.declare(concern="c2", until="2026-12-15")
        mine = preprod_store.live("c1", self.tmp, today=date(2026, 10, 20))
        self.assertEqual([e["until"] for e in mine], ["2026-12-01"])
        self.assertEqual(len(preprod_store.live("c2", self.tmp, today=date(2026, 10, 20))), 1)

    def test_live_flags_an_expired_entry_and_reads_only_the_concern_asked_for(self):
        self.declare(until="2026-10-01")
        found = preprod_store.live("c1", self.tmp, today=date(2026, 10, 20))
        self.assertTrue(found[0]["expired"])
        self.assertFalse(preprod_store.live("c1", self.tmp, today=date(2026, 9, 1))[0]["expired"])
        self.assertEqual(preprod_store.live("other", self.tmp), [])
        self.assertEqual(preprod_store.live("", self.tmp), [])

    def test_retract_removes_one_and_says_whether_there_was_one(self):
        self.declare()
        self.assertTrue(preprod_store.retract("c1", "sdproddw", "stg", store_dir=self.tmp))
        self.assertFalse(preprod_store.retract("c1", "sdproddw", "stg", store_dir=self.tmp))
        self.assertEqual(preprod_store.live("c1", self.tmp), [])

    def test_a_missing_or_torn_file_reads_as_nothing_declared(self):
        self.assertEqual(preprod_store.live("c1", self.tmp), [])
        (self.tmp / "preproduction.json").write_text("{not json", encoding="utf-8")
        self.assertEqual(preprod_store.live("c1", self.tmp), [])

    def test_a_concern_name_cannot_be_a_path(self):
        for concern in ("a/b", "..", "a\\b", ""):
            with self.assertRaises(ValueError, msg=concern):
                self.declare(concern=concern)


if __name__ == "__main__":
    unittest.main()
