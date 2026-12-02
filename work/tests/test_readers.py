"""Tests for the readers lookup and for the object extraction the production gate rests on.

The script is never run here. readers._shell is the seam, and every case that reaches it
feeds the console text and the CSV the real script prints, in the shape impact.py measured
on 2026-09-09.
"""

import csv
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import action_class
import readers

CSV_HEAD = ["Object", "IsReportFacing", "ReportFacingGrade", "Evidence"]


def console(closure, facing, extra=""):
    return ("closure: %d object(s)\nREPORT-FACING objects in the closure : %d\n%s\n"
            % (closure, facing, extra))


class TestExtraction(unittest.TestCase):
    def test_the_statement_forms(self):
        table = (
            ("INSERT INTO stg.Foo (a) VALUES (1)", [("stg", "foo")]),
            ("update dbo.T set x = 1", [("dbo", "t")]),
            ("UPDATE T SET x = 1", [("dbo", "t")]),
            ("delete from [stg].[Foo] where a = 1", [("stg", "foo")]),
            ("MERGE INTO stg.A USING stg.B ON 1 = 1", [("stg", "a")]),
            ("truncate table stg.A", [("stg", "a")]),
            ("drop table if exists stg.A", [("stg", "a")]),
            ("alter view stg.V as select 1", [("stg", "v")]),
            ("create or alter procedure stg.usp_X as select 1", [("stg", "usp_x")]),
            ("create proc stg.p as select 1", [("stg", "p")]),
            ("create function stg.f() returns int as begin return 1 end", [("stg", "f")]),
            ("create nonclustered index ix_a on stg.A (c)", [("stg", "a")]),
            ("drop index ix_a on stg.A", [("stg", "a")]),
            ("exec stg.usp_Load", [("stg", "usp_load")]),
            ("EXECUTE usp_Load", [("dbo", "usp_load")]),
            ("insert into sdproddw.stg.Foo values (1)", [("stg", "foo")]),
            ("insert into stg.A values (1); delete from stg.B",
             [("stg", "a"), ("stg", "b")]),
        )
        for text, expected in table:
            objects, covered = action_class.mutated_objects(text)
            self.assertEqual(objects, expected, text)
            self.assertTrue(covered, text)

    def test_a_mutation_the_forms_do_not_cover_is_reported_uncovered(self):
        for text in ("exec (@sql)", "exec @r = stg.usp_Load", "bcp stg.A in f.csv",
                     "insert into stg.A values (1); exec sp_executesql @q",
                     "$cmd.CommandType = 'StoredProcedure'"):
            _, covered = action_class.mutated_objects(text)
            self.assertFalse(covered, text)

    def test_text_with_no_mutation_has_no_objects_and_is_covered(self):
        self.assertEqual(action_class.mutated_objects("select * from stg.A"), ([], True))

    def test_forms_that_make_the_text_uncovered(self):
        for text in ("insert into stg.A select 1; select * into stg.B from stg.C",
                     "alter table stg.A disable trigger t1",
                     "alter table stg.A enable trigger t1",
                     "revoke select on stg.A from u",
                     "deny select on stg.A to u",
                     "update top (5) stg.A set a = 1",
                     "update t set a = 1 from stg.A t join stg.B b on 1 = 1",
                     "with c as (select 1 a) delete from c",
                     "with x as (select 1 a), c as (select 2 a) update c set a = 1",
                     "insert into stg.A select 1 from [cust].PurchaseEvent",
                     "insert into stg.A select 1 from CUST . PurchaseEvent"):
            self.assertFalse(action_class.mutated_objects(text)[1], text)

    def test_ordinary_forms_stay_covered(self):
        for text in ("update stg.A set a = 1 where b = 2",
                     "update stg.set_x set a = 1",
                     "insert into stg.A (a) values (1)",
                     "with c as (select 1 a) insert into stg.A select a from c"):
            self.assertTrue(action_class.mutated_objects(text)[1], text)

    def test_update_does_not_take_set_as_its_object(self):
        self.assertEqual(action_class.mutated_objects("update set a = 1")[0], [])

    def test_every_directive_spelling_the_client_accepts_is_uncovered(self):
        for text in ("insert into stg.A values (1)\r:r a.sql",
                     "insert into stg.A values (1)\n\u00a0:exit",
                     "\ufeff:r a.sql\ninsert into stg.A values (1)",
                     "insert into stg.A values (1)\n :on error exit",
                     "insert into stg.A values (1)\n:EXIT",
                     ":out x.txt insert into stg.A values (1)"):
            self.assertFalse(action_class.mutated_objects(text)[1], repr(text))
        self.assertTrue(action_class.mutated_objects(
            "insert into stg.A values (':r not a directive')")[1])

    def test_substitution_and_variable_flags_are_uncovered(self):
        for text in ("insert into stg.A values ($(value))",
                     "-v x=1 insert into stg.A values (1)",
                     "-variables x=1 insert into stg.A values (1)",
                     "-vx=1 insert into stg.A values (1)"):
            self.assertFalse(action_class.mutated_objects(text)[1], text)
        self.assertTrue(action_class.mutated_objects("insert into stg.A values (1)")[1])

    def test_a_nul_without_a_byte_order_mark_is_refused_but_a_bom_file_is_read(self):
        import tempfile
        folder = Path(tempfile.mkdtemp())
        try:
            path = folder / "a.sql"
            path.write_bytes("insert into stg.A values (1)".encode("utf-16-le"))
            self.assertIsNone(action_class.read_text_file(path))
            path.write_bytes("insert into stg.A values (1)".encode("utf-16"))
            self.assertEqual(action_class.read_text_file(path), "insert into stg.A values (1)")
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_sqlcmd_directives_and_extra_database_names_are_uncovered(self):
        for text in ("insert into stg.A values (1)\n:r other.sql",
                     "  :CONNECT otherdb\ninsert into stg.A values (1)",
                     ":setvar a b\ninsert into stg.A values (1)",
                     "insert into stg.A values (1)\n:out x.txt",
                     "insert into stg.A values (1)\n!! dir",
                     "--database-name otherdb insert into stg.A values (1)",
                     "--database-name=otherdb insert into stg.A values (1)",
                     "sqlcmddbname=otherdb insert into stg.A values (1)",
                     "$env:sqlcmddbname = 'otherdb' insert into stg.A values (1)"):
            self.assertFalse(action_class.mutated_objects(text)[1], repr(text))
        self.assertTrue(action_class.mutated_objects(
            "--database-name sdproddw insert into stg.A values (1)")[1])
        self.assertTrue(action_class.mutated_objects(
            "insert into stg.A values (1) -- note :r is only a comment")[1])

    def test_read_text_file_handles_size_encoding_and_nul(self):
        import tempfile
        folder = Path(tempfile.mkdtemp())
        try:
            small = folder / "a.sql"
            small.write_bytes("select 1".encode("utf-16"))
            self.assertEqual(action_class.read_text_file(small), "select 1")
            small.write_bytes(b"\xef\xbb\xbfselect 2")
            self.assertEqual(action_class.read_text_file(small), "select 2")
            small.write_bytes(b"s\x00e\x00l")
            self.assertIsNone(action_class.read_text_file(small))
            small.write_bytes(b"x" * 100)
            with mock.patch.object(action_class, "SCRIPT_READ_BYTES", 99):
                self.assertIsNone(action_class.read_text_file(small))
            self.assertIsNone(action_class.read_text_file(folder / "missing.sql"))
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def test_a_merge_excuses_its_own_when_clauses_and_no_one_elses(self):
        own = ("merge into stg.T using stg.S on 1 = 1 when matched then update set b = 1 "
               "when not matched then insert (a) values (1);")
        self.assertTrue(action_class.mutated_objects(own)[1])
        later = own + " delete from stg.X where a = 1 when matched then insert (a) values (1)"
        self.assertFalse(action_class.mutated_objects(later)[1])
        before = "delete from stg.X where a = 1 when matched then delete; " + own
        self.assertFalse(action_class.mutated_objects(before)[1])

    def test_every_way_of_naming_another_database_is_uncovered(self):
        for text in ("-database otherdb -q insert into stg.A values (1)",
                     "--database otherdb insert into stg.A values (1)",
                     "-dotherdb insert into stg.A values (1)",
                     "-d otherdb insert into stg.A values (1)",
                     "-d=otherdb insert into stg.A values (1)",
                     "-s server=x;initial catalog=otherdb insert into stg.A values (1)",
                     "-s database = otherdb insert into stg.A values (1)",
                     "-s \"database=[otherdb]\" insert into stg.A values (1)"):
            self.assertFalse(action_class.mutated_objects(text)[1], text)
        for text in ("-d sdproddw insert into stg.A values (1)",
                     "-database sdproddw insert into stg.A values (1)",
                     "-dsdproddw insert into stg.A values (1)",
                     "-s server=x;initial catalog=SDPRODDW insert into stg.A values (1)"):
            self.assertTrue(action_class.mutated_objects(text)[1], text)

    def test_a_quote_straight_after_a_name_is_uncovered(self):
        for text in ('delete from dbo"."vw_pbi_x', "delete from dbo'.'x", "delete from dbo`x"):
            self.assertFalse(action_class.mutated_objects(text)[1], text)

    def test_the_second_round_of_uncovered_forms(self):
        for text in ("insert into stg.A, stg.B values (1)",
                     "delete from stg.A, stg.B",
                     "alter table stg.A switch partition 1 to stg.B",
                     "use otherdb; insert into stg.A values (1)",
                     "-d otherdb -q insert into stg.A values (1)",
                     "writetext stg.A.col @p 'x'",
                     "updatetext stg.A.col @p 0 0 'x'",
                     "dbcc checkident ('stg.A', reseed, 1)",
                     "insert into stg./* x */A values (1)",
                     "insert into stg..A values (1)",
                     "insert into stg . A values (1)",
                     "insert into other.stg.A values (1)",
                     "exec sys.sp_executesql @q"):
            self.assertFalse(action_class.mutated_objects(text)[1], text)

    def test_bracketed_names_may_hold_spaces_but_a_dot_makes_the_text_uncovered(self):
        objects, covered = action_class.mutated_objects(
            "insert into [My Schema].[Thing Name] values (1)")
        self.assertEqual(objects, [("my schema", "thing name")])
        self.assertTrue(covered)
        objects, covered = action_class.mutated_objects(
            "insert into [My Schema].[Weird.Name] values (1)")
        self.assertFalse(covered)

    def test_a_merge_is_covered_once_its_when_clauses_are_taken_out(self):
        text = ("merge into stg.T using stg.S on t.a = s.a "
                "when matched then update set b = s.b "
                "when not matched then insert (a, b) values (s.a, s.b) "
                "when not matched by source then delete;")
        objects, covered = action_class.mutated_objects(text)
        self.assertEqual(objects, [("stg", "t")])
        self.assertTrue(covered)

    def test_an_update_with_a_subquery_is_covered_and_both_objects_come_back(self):
        objects, covered = action_class.mutated_objects(
            "update ads.T set x = (select max(y) from ads.U)")
        self.assertTrue(covered)
        self.assertEqual(objects, [("ads", "t"), ("ads", "u")])

    def test_an_outer_from_only_counts_inside_its_own_statement(self):
        objects, covered = action_class.mutated_objects(
            "update stg.A set a = 1; select b from stg.B")
        self.assertTrue(covered)
        self.assertEqual(objects, [("stg", "a")])
        self.assertFalse(action_class.mutated_objects(
            "update t set a = 1 from stg.A t")[1])


class TestLookup(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (readers.SCRIPT, readers.CATALOG, readers.CORPUS)
        readers.SCRIPT = self.tmp / "Find-ImpactedObjects.ps1"
        readers.SCRIPT.write_text("# stand-in", encoding="utf-8")
        readers.CATALOG = self.tmp / "catalog"
        target = readers.CATALOG / "sdproddw"
        target.mkdir(parents=True)
        with open(target / "objects.csv", "w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["SchemaName", "ObjectName"])
            writer.writerow(["stg", "Scratch"])
            writer.writerow(["dbo", "Shared"])
            writer.writerow(["stg", "Shared"])
        with open(target / "tables.csv", "w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["Target", "SchemaName", "ObjectName", "ObjectType"])
            writer.writerow(["sdproddw", "sfmc", "MarketingCampaignDaily", "USER_TABLE"])
        readers.CORPUS = self.tmp / "no-corpus"
        self.cache = self.tmp / "cache"

    def tearDown(self):
        readers.SCRIPT, readers.CATALOG, readers.CORPUS = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_script(self, out, rows=None, code=0):
        def fake(cmd, timeout=None):
            if rows is not None:
                path = cmd[cmd.index("-OutCsv") + 1]
                with open(path, "w", encoding="utf-8", newline="") as fh:
                    writer = csv.writer(fh)
                    writer.writerow(CSV_HEAD)
                    writer.writerows(rows)
            return code, out, ""
        return mock.patch.object(readers, "_shell", side_effect=fake)

    def look(self, name="Scratch", schema="stg"):
        return readers.lookup("sdproddw", schema, name, cache_dir=self.cache, now=1000.0)

    def test_an_empty_closure_is_none(self):
        with self.run_script(console(0, 0)):
            found = self.look()
        self.assertEqual(found["verdict"], "none")
        self.assertEqual(found["count"], 0)

    def test_report_facing_rows_are_readers_and_named(self):
        rows = [["rpt.vw_PBI_A", "1", "name-pattern", ""], ["stg.usp_b", "0", "", ""]]
        with self.run_script(console(2, 1), rows):
            found = self.look()
        self.assertEqual(found["verdict"], "readers")
        self.assertEqual(found["names"], ["rpt.vw_PBI_A"])
        self.assertEqual(found["count"], 1)

    def test_a_closure_with_no_reader_is_unmeasured_not_none(self):
        with self.run_script(console(1, 0), [["stg.usp_b", "0", "", ""]]):
            self.assertEqual(self.look()["verdict"], "unmeasured")

    def test_a_blind_spot_disarms_a_zero(self):
        with self.run_script(console(0, 0, "no definition text stored for 3 objects")):
            self.assertEqual(self.look()["verdict"], "unmeasured")

    def test_failures_are_unmeasured(self):
        with self.run_script("", code=1):
            self.assertEqual(self.look()["verdict"], "unmeasured")
        with mock.patch.object(readers, "_shell", side_effect=OSError("no shell")):
            self.assertEqual(self.look("Shared")["verdict"], "unmeasured")
        with self.run_script("garbage"):
            self.assertEqual(self.look()["verdict"], "unmeasured")

    def test_a_timeout_is_unmeasured(self):
        import subprocess
        with mock.patch.object(readers, "_shell",
                               side_effect=subprocess.TimeoutExpired("x", 10)):
            found = self.look()
        self.assertEqual(found["verdict"], "unmeasured")
        self.assertIn("10", found["reason"])

    def test_a_schema_the_catalog_does_not_hold_is_unmeasured(self):
        with self.run_script(console(0, 0)) as shell:
            found = self.look(name="Scratch", schema="other")
        self.assertEqual(found["verdict"], "unmeasured")
        shell.assert_not_called()

    def test_a_name_in_two_schemas_cannot_prove_none(self):
        with self.run_script(console(0, 0)):
            self.assertEqual(self.look(name="Shared", schema="stg")["verdict"],
                             "unmeasured")

    def test_a_cache_hit_skips_the_script(self):
        with self.run_script(console(0, 0)) as shell:
            first = self.look()
            second = readers.lookup("sdproddw", "stg", "Scratch", cache_dir=self.cache,
                                    now=1000.0 + 6 * 86400)
        self.assertEqual(shell.call_count, 1)
        self.assertEqual(first, second)

    def test_a_measured_answer_expires_after_seven_days(self):
        with self.run_script(console(0, 0)) as shell:
            self.look()
            readers.lookup("sdproddw", "stg", "Scratch", cache_dir=self.cache,
                           now=1000.0 + 8 * 86400)
        self.assertEqual(shell.call_count, 2)

    def test_an_unmeasured_answer_is_remembered_only_briefly(self):
        with self.run_script("", code=1) as shell:
            self.look()
            readers.lookup("sdproddw", "stg", "Scratch", cache_dir=self.cache,
                           now=1000.0 + 60)
            readers.lookup("sdproddw", "stg", "Scratch", cache_dir=self.cache,
                           now=1000.0 + 3600)
        self.assertEqual(shell.call_count, 2)

    def test_the_command_is_a_file_run_never_an_encoded_one(self):
        with self.run_script(console(0, 0)) as shell:
            self.look()
        cmd = shell.call_args[0][0]
        self.assertIn("-File", cmd)
        self.assertEqual(cmd[cmd.index("-Table") + 1], "stg.Scratch")
        self.assertFalse([c for c in cmd if "encoded" in c.lower() or "bypass" in c.lower()])

    # --- Second round. ---

    def corpus_with(self, relative, text):
        readers.CORPUS = self.tmp / "corpus"
        path = readers.CORPUS / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_a_table_with_an_empty_closure_and_no_reader_in_the_corpus_is_unmeasured(self):
        self.corpus_with("WS/Other.SemanticModel/definition/tables/t.tmdl",
                         'Source{[Schema="sfmc",Item="Elsewhere"]}')
        with self.run_script(console(0, 0)):
            found = self.look("MarketingCampaignDaily", "sfmc")
        self.assertEqual(found["verdict"], "unmeasured")
        self.assertEqual(found["reason"], "table with no SQL dependents; the report corpus "
                         "scan found no reader but the corpus is not the whole tenant")
        self.assertTrue(found["ran"])

    def test_a_navigation_step_in_the_corpus_makes_a_table_readers(self):
        self.corpus_with("WS/MC Analytics.SemanticModel/definition/tables/t.tmdl",
                         'let Source = Sql.Database("h","d"), T = Source{[Schema="SFMC",'
                         'Item="marketingcampaigndaily"]}[Data] in T')
        with self.run_script(console(0, 0)):
            found = self.look("MarketingCampaignDaily", "sfmc")
        self.assertEqual(found["verdict"], "readers")
        self.assertEqual(found["names"], ["MC Analytics"])

    def test_a_two_part_name_is_matched_as_a_whole_word(self):
        self.corpus_with("WS/R1.SemanticModel/definition/expressions.tmdl",
                         "SELECT a FROM SFMC.MarketingCampaignDaily WHERE b = 1")
        with self.run_script(console(0, 0)):
            self.assertEqual(self.look("MarketingCampaignDaily", "sfmc")["verdict"],
                             "readers")
        self.corpus_with("WS/R1.SemanticModel/definition/expressions.tmdl",
                         "SELECT a FROM sfmc.MarketingCampaignDailyArchive")
        readers.CACHE_DAYS = 7
        with self.run_script(console(0, 0)):
            found = readers.lookup("sdproddw", "sfmc", "MarketingCampaignDaily",
                                   cache_dir=self.tmp / "cache2", now=1000.0)
        self.assertEqual(found["verdict"], "unmeasured")

    def test_only_a_module_seed_can_be_none(self):
        self.corpus_with("WS/R1.SemanticModel/definition/t.tmdl", "nothing here")
        with self.run_script(console(0, 0)):
            self.assertEqual(self.look("Scratch", "stg")["verdict"], "none")

    def test_the_repository_is_pinned_and_the_installed_copy_finds_the_script(self):
        import importlib.util
        self.assertEqual(Path(readers.REPO).as_posix().lower(), "c:/git/powerbi")
        # A copy standing where the installer puts one, outside any repository. It has to
        # find the script through the site's catalog.repo and not by counting parents from
        # its own folder. The copy is made under a temp folder, so this reads no installed
        # copy on whatever machine runs it.
        installed = self.tmp / "home" / ".claude" / "hooks" / "work" / "readers.py"
        installed.parent.mkdir(parents=True)
        shutil.copy2(readers.__file__, installed)
        spec = importlib.util.spec_from_file_location("installed_readers", installed)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.SCRIPT, Path("C:/Git/PowerBI") / "_SqlCatalog" / "_scripts"
                         / "Find-ImpactedObjects.ps1")
        self.assertNotIn(str(self.tmp).lower(), str(module.SCRIPT).lower())

    def test_a_failed_run_is_not_marked_as_having_run(self):
        with self.run_script("", code=1):
            self.assertFalse(self.look()["ran"])
        readers.SCRIPT = self.tmp / "missing.ps1"
        self.assertFalse(readers.lookup("sdproddw", "stg", "Scratch", cache_dir=self.tmp / "c3",
                                        now=1.0)["ran"])

    def test_a_deadline_that_has_passed_skips_the_script_and_is_cached_ten_minutes(self):
        import time
        with self.run_script(console(0, 0)) as shell:
            found = readers.lookup("sdproddw", "stg", "Scratch", cache_dir=self.cache,
                                   now=1000.0, deadline=time.monotonic() - 1)
        shell.assert_not_called()
        self.assertEqual(found["verdict"], "unmeasured")
        self.assertIn("deadline", found["reason"])
        with self.run_script(console(0, 0)) as shell:
            readers.lookup("sdproddw", "stg", "Scratch", cache_dir=self.cache, now=1300.0)
        shell.assert_not_called()

    def test_each_call_is_capped_and_never_outlives_the_overall_deadline(self):
        import time
        with self.run_script(console(0, 0)) as shell:
            readers.lookup("sdproddw", "stg", "Scratch", cache_dir=self.cache, now=1.0)
        self.assertLessEqual(shell.call_args[0][1], readers.TIMEOUT_SECONDS)
        self.assertEqual(readers.TIMEOUT_SECONDS, 10)
        self.assertEqual(readers.OVERALL_SECONDS, 20)
        with self.run_script(console(0, 0)) as shell:
            readers.lookup("sdproddw", "stg", "Scratch", cache_dir=self.tmp / "c4", now=1.0,
                           deadline=time.monotonic() + 3)
        self.assertLessEqual(shell.call_args[0][1], 3)


    # --- Third round. ---

    def objects_row(self, schema, name, kind, facing="0", lead="0"):
        path = readers.CATALOG / "sdproddw" / "objects.csv"
        with open(path, "r", encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        rows.append({"SchemaName": schema, "ObjectName": name, "ObjectType": kind,
                     "IsReportFacing": facing, "IsReportFacingLead": lead})
        columns = ["SchemaName", "ObjectName", "ObjectType", "IsReportFacing",
                   "IsReportFacingLead"]
        with open(path, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=columns, restval="0")
            writer.writeheader()
            writer.writerows([{k: r.get(k, "0") for k in columns} for r in rows])

    def test_a_seed_that_is_report_facing_itself_is_readers_not_none(self):
        self.objects_row("stg", "vw_PBI_Thing", "VIEW", facing="1")
        with self.run_script(console(0, 0)):
            found = self.look("vw_PBI_Thing", "stg")
        self.assertEqual(found["verdict"], "readers")
        self.assertEqual(found["names"], ["stg.vw_PBI_Thing"])

    def test_a_lead_counts_as_report_facing_too(self):
        self.objects_row("stg", "usp_Lead", "SQL_STORED_PROCEDURE", lead="1")
        with self.run_script(console(0, 0)):
            self.assertEqual(self.look("usp_Lead", "stg")["verdict"], "readers")

    def test_a_view_or_function_with_an_empty_closure_goes_through_the_corpus(self):
        self.objects_row("stg", "vw_Quiet", "VIEW")
        self.objects_row("stg", "fn_Quiet", "SQL_SCALAR_FUNCTION")
        self.objects_row("stg", "usp_Quiet", "SQL_STORED_PROCEDURE")
        self.corpus_with("WS/R1.SemanticModel/definition/t.tmdl", "SELECT 1 FROM stg.vw_Quiet")
        with self.run_script(console(0, 0)):
            self.assertEqual(self.look("vw_Quiet", "stg")["verdict"], "readers")
            self.assertEqual(self.look("fn_Quiet", "stg")["verdict"], "unmeasured")
            self.assertEqual(self.look("usp_Quiet", "stg")["verdict"], "none")

    def test_navigation_keys_match_in_either_order(self):
        self.corpus_with("WS/Swapped.SemanticModel/definition/t.tmdl",
                         'Source{[Item="MarketingCampaignDaily", Schema="sfmc"]}[Data]')
        with self.run_script(console(0, 0)):
            found = self.look("MarketingCampaignDaily", "sfmc")
        self.assertEqual(found["names"], ["Swapped"])

    def test_a_dot_before_the_name_and_a_spaced_dot_both_match(self):
        self.corpus_with("WS/Dotted.SemanticModel/definition/t.tmdl",
                         "from [wh].[sfmc] . [MarketingCampaignDaily]")
        with self.run_script(console(0, 0)):
            self.assertEqual(self.look("MarketingCampaignDaily", "sfmc")["verdict"], "readers")
        self.corpus_with("WS/Dotted.SemanticModel/definition/t.tmdl",
                         "from sdproddw.sfmc.MarketingCampaignDaily")
        with self.run_script(console(0, 0)):
            found = readers.lookup("sdproddw", "sfmc", "MarketingCampaignDaily",
                                   cache_dir=self.tmp / "cache5", now=1.0)
        self.assertEqual(found["verdict"], "readers")

    def deps(self, rows):
        path = readers.CATALOG / "sdproddw" / "dependencies.csv"
        with open(path, "w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["ReferencingSchema", "ReferencingName", "RefServer",
                             "RefDatabase", "RefSchema", "RefEntity"])
            writer.writerows(rows)

    def test_referenced_reads_the_catalog_edges_one_level(self):
        self.deps([["stg", "usp_Load", "", "", "stg", "Scratch"],
                   ["stg", "usp_Load", "", "", "STG", "scratch"],
                   ["stg", "usp_Load", "", "", "stg", "vw_Src"],
                   ["stg", "other", "", "", "stg", "Elsewhere"]])
        self.assertEqual(readers.referenced("sdproddw", "stg", "usp_load"),
                         [("stg", "scratch"), ("stg", "vw_src")])

    def test_referenced_distinguishes_no_edges_from_no_catalog(self):
        self.deps([["stg", "other", "", "", "stg", "Elsewhere"]])
        self.assertEqual(readers.referenced("sdproddw", "stg", "usp_load"), [])
        self.assertIsNone(readers.referenced("e50", "stg", "usp_load"))
        self.deps([])
        self.assertIsNone(readers.referenced("sdproddw", "stg", "usp_load"))

    def test_a_reference_outside_the_database_is_not_measurable(self):
        self.deps([["stg", "usp_Load", "", "otherdb", "dbo", "T"]])
        self.assertIsNone(readers.referenced("sdproddw", "stg", "usp_load"))


    # --- Third round. ---

    def test_brackets_are_stripped_before_the_seed_row_is_read(self):
        self.objects_row("stg", "vw_PBI_Thing", "VIEW", facing="1")
        with self.run_script(console(0, 0)):
            found = readers.lookup("sdproddw", "[stg]", "[vw_PBI_Thing]",
                                   cache_dir=self.cache, now=1.0)
        self.assertEqual(found["verdict"], "readers")

    def test_true_and_yes_count_as_report_facing_in_any_case(self):
        for index, flag in enumerate(("TRUE", "Yes", "true", "1")):
            self.objects_row("stg", "vw_Flag%d" % index, "VIEW", facing=flag)
            with self.run_script(console(0, 0)):
                found = self.look("vw_Flag%d" % index, "stg")
            self.assertEqual(found["verdict"], "readers", flag)
        self.objects_row("stg", "vw_Off", "SQL_STORED_PROCEDURE", facing="no")
        with self.run_script(console(0, 0)):
            self.assertEqual(self.look("vw_Off", "stg")["verdict"], "none")

    def test_a_dynamic_sql_procedure_has_no_usable_edges(self):
        self.objects_row("stg", "usp_Dyn", "SQL_STORED_PROCEDURE")
        path = readers.CATALOG / "sdproddw" / "objects.csv"
        text = path.read_text(encoding="utf-8").replace(
            "ObjectType,IsReportFacing", "ObjectType,IsDynamicSql,IsReportFacing", 1)
        lines = text.splitlines()
        out = [lines[0]] + [line.replace("usp_Dyn,SQL_STORED_PROCEDURE,",
                                         "usp_Dyn,SQL_STORED_PROCEDURE,1,", 1)
                            if "usp_Dyn" in line else line for line in lines[1:]]
        path.write_text("\n".join(out) + "\n", encoding="utf-8")
        self.deps([["stg", "usp_Dyn", "", "", "stg", "T"]])
        self.assertIsNone(readers.referenced("sdproddw", "stg", "usp_Dyn"))

    def test_an_edge_with_no_resolved_schema_is_not_measurable(self):
        self.deps([["stg", "usp_Load", "", "", "", "SomeThing"]])
        self.assertIsNone(readers.referenced("sdproddw", "stg", "usp_Load"))

    def test_is_procedure_reads_the_object_type(self):
        self.objects_row("stg", "usp_Inner", "SQL_STORED_PROCEDURE")
        self.objects_row("stg", "vw_V", "VIEW")
        self.assertTrue(readers.is_procedure("sdproddw", "stg", "usp_inner"))
        self.assertFalse(readers.is_procedure("sdproddw", "stg", "vw_V"))
        self.assertFalse(readers.is_procedure("sdproddw", "stg", "missing"))


    # --- Fourth round. ---

    def deps_full(self, rows):
        path = readers.CATALOG / "sdproddw" / "dependencies.csv"
        with open(path, "w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["ReferencingSchema", "ReferencingName", "RefServer",
                             "RefDatabase", "RefSchema", "RefEntity", "Resolved",
                             "IsCallerDependent"])
            writer.writerows(rows)

    def test_an_unresolved_or_caller_dependent_edge_is_not_measurable(self):
        for resolved, caller in (("0", "0"), ("", "0"), ("1", "1"), ("1", "true")):
            self.deps_full([["stg", "usp_Load", "", "", "stg", "T", resolved, caller]])
            self.assertIsNone(readers.referenced("sdproddw", "stg", "usp_Load"),
                              (resolved, caller))
        self.deps_full([["stg", "usp_Load", "", "", "stg", "T", "1", "0"]])
        self.assertEqual(readers.referenced("sdproddw", "stg", "usp_Load"), [("stg", "t")])

    def test_a_schema_with_a_blank_entity_is_not_measurable(self):
        self.deps_full([["stg", "usp_Load", "", "", "stg", "", "1", "0"]])
        self.assertIsNone(readers.referenced("sdproddw", "stg", "usp_Load"))

    def test_dynamic_sql_is_read_from_every_spelling_of_true(self):
        for flag in ("1", "TRUE", "yes", "Y", "-1"):
            self.objects_row("stg", "usp_D%s" % flag.strip("-").lower(), "SQL_STORED_PROCEDURE")
            path = readers.CATALOG / "sdproddw" / "objects.csv"
            rows = list(csv.DictReader(open(path, encoding="utf-8", newline="")))
            for row in rows:
                if row["ObjectName"].lower() == "usp_d%s" % flag.strip("-").lower():
                    row["IsDynamicSql"] = flag
            columns = ["SchemaName", "ObjectName", "ObjectType", "IsReportFacing",
                       "IsReportFacingLead", "IsDynamicSql"]
            with open(path, "w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=columns, restval="")
                writer.writeheader()
                writer.writerows(rows)
            self.deps([["stg", "usp_D%s" % flag.strip("-").lower(), "", "", "stg", "T"]])
            self.assertIsNone(readers.referenced(
                "sdproddw", "stg", "usp_D%s" % flag.strip("-").lower()), flag)


if __name__ == "__main__":
    unittest.main()
