import csv
import re

import pytest

import impact


# The console shape Find-ImpactedObjects.ps1 really prints, measured 2026-09-09 against
# sdproddw and prddb09. Only the lines impact.py reads are reproduced, in their real
# spelling and indentation, because the whole point of these tests is that a change to
# that spelling is caught here rather than discovered as a silently wrong zero.
def _stdout(closure=0, report_facing=0, seed_absent=False, no_catalog=False,
            no_defs=False, missing_defs=0, read_nothing=False, leaving_inside=0,
            wrote=None):
    out = ["", "Seeds: 1 object name(s)", "=== target ===",
           "  catalog: 423 objects, 2109 expression edge(s)  (objects.csv)"]
    if no_catalog:
        out.append("  no catalog for sdproddw. Run Build-SqlCatalog.ps1 -Target sdproddw")
        return "\n".join(out) + "\n"
    if seed_absent:
        out.append("  seeds ABSENT from this database (1): NoSuchThingHere")
    else:
        out.append("  seeds present in this database (1): PurchaseEvent")
    if no_defs:
        out.append("  no definition text stored for sdproddw - text cross-check and "
                   "dynamic-SQL fallback UNAVAILABLE here")
    else:
        out.append("  definition text scan: 16 object(s) name a seed term directly  "
                   "(423 definitions read)")
    if missing_defs:
        out.append("  WARNING: %d of 423 definition file(s) (4%%) could not be found on "
                   "disk." % missing_defs)
    if read_nothing:
        out.append("  the text scan read NO definitions at all, so a zero result here "
                   "means nothing")
    out.append("  closure: %d object(s)" % closure)
    out.append("  REPORT-FACING objects in the closure: %d" % report_facing)
    out.append("  blind spots - where this answer cannot be complete:")
    out.append("     dynamic-SQL objects in this database        : 1")
    out.append("        remaining, no textual match              : 1")
    out.append("     edges the server could not resolve          : 154 unresolved, 1 ambiguous")
    if leaving_inside:
        out.append("     of those, leaving from INSIDE this closure  : %d" % leaving_inside)
    if wrote is not None:
        out.append("written: %s  (%d rows)" % (wrote, closure))
    return "\n".join(out) + "\n"


# The CSV header measured on 2026-09-09. impact.py reads four of these columns and
# refuses a file that does not carry them.
_HEADER = ["Target", "Object", "ObjectType", "Depth", "Via", "Root", "Evidence",
           "IsReportFacing", "ReportFacingGrade", "ReportRefCount", "IsDynamicSql",
           "TextNamesSeed", "LastModified", "DefinitionFile"]


def _row(name, facing="", grade="", refs="", evidence="graph"):
    return {"Target": "sdproddw", "Object": name, "ObjectType": "VIEW", "Depth": "1",
            "Via": "seed", "Root": "seed", "Evidence": evidence,
            "IsReportFacing": facing, "ReportFacingGrade": grade,
            "ReportRefCount": refs, "IsDynamicSql": "0", "TextNamesSeed": "",
            "LastModified": "", "DefinitionFile": ""}


def _write_csv(path, rows, header=_HEADER):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=header)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in header})


def _out_csv(cmd):
    """The path the module told the script to write to, read back off the command."""
    return cmd[cmd.index("-OutCsv") + 1]


def _shell(returncode=0, stdout="", stderr="", rows=None, header=_HEADER,
           empty_file=False, raw=None):
    """A stub for impact._shell that also plays the script's file writing side."""
    def run(cmd):
        if raw is not None:
            with open(_out_csv(cmd), "wb") as fh:
                fh.write(raw)
        elif empty_file:
            open(_out_csv(cmd), "w", encoding="utf-8").close()
        elif rows is not None:
            _write_csv(_out_csv(cmd), rows, header)
        return returncode, stdout, stderr
    return run


# The catalog schema index, stubbed for the whole file so the suite never reads
# _SqlCatalog and stays runnable in a checkout that has none. The real shape, measured
# 2026-09-09: sdproddw carries PremiumFct under both dbo and stg, and PurchaseEvent under
# cust alone. A test that needs a different shape rebinds it again.
_SCHEMAS = {"purchaseevent": {"cust"}, "premiumfct": {"dbo"},
            "member_policy": {"dbo"}, "claimsrandytemp": {"bi"}}


@pytest.fixture(autouse=True)
def _catalog(monkeypatch, tmp_path):
    """Nothing in this suite may read a path outside the temp tree.

    It used to. The subprocess seam was stubbed, so the suite read as isolated, but
    impact.SCRIPT and impact.CATALOG resolve off the module location and the tests
    then reached the real Find-ImpactedObjects.ps1 and the real catalog CSVs on
    disk. Copying the package one directory across made twenty four of them fail,
    which is the only reason it surfaced: a suite that passes for a reason nobody
    stated keeps passing until the reason quietly stops holding.
    """
    monkeypatch.setattr(impact, "_catalog_schemas",
                        lambda target: {k: set(v) for k, v in _SCHEMAS.items()})
    script = tmp_path / "Find-ImpactedObjects.ps1"
    script.write_text("# stub. Never executed: _shell is stubbed in every test that "
                      "gets this far, so only its existence is read.", encoding="utf-8")
    monkeypatch.setattr(impact, "SCRIPT", script)
    catalog = tmp_path / "_SqlCatalog"
    catalog.mkdir()
    monkeypatch.setattr(impact, "CATALOG", catalog)


# -- the three the brief specifies -----------------------------------------------------

def test_zero_readers_with_a_dark_model_is_unmeasured(monkeypatch):
    monkeypatch.setattr(impact, "_run_script", lambda o, t, csv: (0, True))
    assert impact.readers("cust.PurchaseEvent")["severity"] == "unmeasured"


def test_zero_readers_with_no_dark_model_is_none(monkeypatch):
    monkeypatch.setattr(impact, "_run_script", lambda o, t, csv: (0, False))
    got = impact.readers("cust.PurchaseEvent")
    assert got["severity"] == "none" and got["count"] == 0


def test_many_readers_is_major(monkeypatch):
    monkeypatch.setattr(impact, "_run_script", lambda o, t, csv: (6, False))
    assert impact.readers("dbo.PremiumFct")["severity"] == "MAJOR"


# -- the bands -------------------------------------------------------------------------

@pytest.mark.parametrize("count,severity", [
    (1, "LOW"), (2, "LOW"), (3, "MEDIUM"), (5, "MEDIUM"), (6, "MAJOR"), (26, "MAJOR")])
def test_the_bands(monkeypatch, count, severity):
    monkeypatch.setattr(impact, "_run_script", lambda o, t, c: (count, False))
    assert impact.readers("dbo.PremiumFct")["severity"] == severity


def test_a_measured_reader_survives_a_blind_spot(monkeypatch):
    # dbo.Member_Policy on prddb09 measured 24 report-facing objects with 386 edges
    # leaving from inside the closure. A blind spot can only add readers, never remove
    # one that was measured, so the band stands and dark rides along beside it.
    monkeypatch.setattr(impact, "_run_script", lambda o, t, c: (24, True))
    got = impact.readers("dbo.Member_Policy", "prddb09")
    assert got["severity"] == "MAJOR" and got["count"] == 24 and got["dark"] is True


# -- every zero is either a measured none or a named unmeasured -------------------------

def test_an_empty_closure_is_a_genuine_none(monkeypatch):
    # Measured: bi.claimsRandyTemp on sdproddw. The seed resolves, the closure is empty,
    # and the script writes NO CSV at all, which is the ordinary shape of a real zero.
    monkeypatch.setattr(impact, "_shell", _shell(stdout=_stdout(closure=0)))
    got = impact.readers("bi.claimsRandyTemp")
    assert got["severity"] == "none" and got["count"] == 0 and got["dark"] is False
    assert "sdproddw" in got["reason"]


def test_a_closure_with_no_report_facing_object_is_unmeasured(monkeypatch):
    # Measured: cust.PurchaseEvent on sdproddw, 26 objects in the closure and none of
    # them named by any captured report query text. That zero is the query-text corpus
    # speaking, and the corpus does not cover every dataset, so it is not a none.
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=2, report_facing=0, wrote="out.csv"),
        rows=[_row("cust.vw_Customer"), _row("cust.vw_SharedEmail")]))
    got = impact.readers("cust.PurchaseEvent")
    assert got["severity"] == "unmeasured" and got["count"] == 0 and got["dark"] is True
    assert "query text" in got["reason"]


def test_a_non_zero_exit_is_unmeasured_not_none(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(returncode=1, stderr="ParameterArgumentValidationError"))
    got = impact.readers("cust.PurchaseEvent")
    assert got["severity"] == "unmeasured" and got["dark"] is True
    assert "exited 1" in got["reason"]


def test_a_promised_csv_that_never_appeared_is_unmeasured(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=26, report_facing=3, wrote="out.csv")))
    got = impact.readers("cust.PurchaseEvent")
    assert got["severity"] == "unmeasured" and got["dark"] is True
    assert "wrote no file" in got["reason"]


def test_an_empty_csv_file_is_unmeasured(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=1, report_facing=0, wrote="out.csv"), empty_file=True))
    got = impact.readers("cust.PurchaseEvent")
    assert got["severity"] == "unmeasured" and got["dark"] is True
    assert "no header" in got["reason"]


def test_a_csv_with_the_wrong_columns_is_unmeasured(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=1, report_facing=1, wrote="out.csv"),
        header=["Target", "Object", "Depth"],
        rows=[{"Target": "sdproddw", "Object": "dbo.X", "Depth": "1"}]))
    got = impact.readers("cust.PurchaseEvent")
    assert got["severity"] == "unmeasured" and got["dark"] is True
    assert "IsReportFacing" in got["reason"]


def test_an_object_the_catalog_never_heard_of_is_unmeasured(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(stdout=_stdout(seed_absent=True)))
    got = impact.readers("dbo.NoSuchThingHere")
    assert got["severity"] == "unmeasured" and got["count"] == 0
    assert "no object of that name" in got["reason"]


def test_a_target_with_no_catalog_is_unmeasured(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(stdout=_stdout(no_catalog=True)))
    got = impact.readers("cust.PurchaseEvent")
    assert got["severity"] == "unmeasured" and "no catalog" in got["reason"]


def test_an_unknown_target_never_reaches_the_shell(monkeypatch):
    def refuse(cmd):
        raise AssertionError("the shell was called for a target the script rejects")
    monkeypatch.setattr(impact, "_shell", refuse)
    got = impact.readers("cust.PurchaseEvent", "e99")
    assert got["severity"] == "unmeasured" and "e99" in got["reason"]


def test_a_console_count_that_disagrees_with_the_csv_is_unmeasured(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=2, report_facing=2, wrote="out.csv"),
        rows=[_row("dbo.A", facing="1", grade="query-text", refs="1"),
              _row("dbo.B")]))
    got = impact.readers("cust.PurchaseEvent")
    assert got["severity"] == "unmeasured" and "2" in got["reason"]


def test_a_run_that_printed_no_report_is_unmeasured(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(stdout="Seeds: 1 object name(s)\n"))
    got = impact.readers("cust.PurchaseEvent")
    assert got["severity"] == "unmeasured" and "did not print" in got["reason"]


# -- what counts as a reader, and what makes a run dark --------------------------------

def test_only_the_report_facing_flag_counts_a_reader(monkeypatch):
    # A weak grade is a lead the script itself refuses to count, and a plain closure
    # member is a dependent rather than a reader. Neither is a reader here either.
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=3, report_facing=1, wrote="out.csv"),
        rows=[_row("dbo.A", facing="1", grade="query-text", refs="2"),
              _row("dbo.Split", grade="query-text-weak"),
              _row("dbo.C")]))
    got = impact.readers("cust.PurchaseEvent")
    assert got["count"] == 1 and got["severity"] == "LOW"


def test_a_weak_lead_in_the_closure_makes_the_run_dark(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=2, report_facing=1, wrote="out.csv"),
        rows=[_row("dbo.A", facing="1", grade="query-text", refs="1"),
              _row("dbo.Split", grade="query-text-weak")]))
    assert impact.readers("cust.PurchaseEvent")["dark"] is True


def test_edges_leaving_from_inside_the_closure_make_the_run_dark(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=2, report_facing=1, leaving_inside=386, wrote="out.csv"),
        rows=[_row("dbo.A", facing="1", grade="query-text", refs="1"), _row("dbo.B")]))
    assert impact.readers("dbo.Member_Policy", "prddb09")["dark"] is True


@pytest.mark.parametrize("kwargs", [
    {"no_defs": True}, {"missing_defs": 17}, {"read_nothing": True}])
def test_a_degraded_text_scan_makes_the_run_dark(monkeypatch, kwargs):
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=0, report_facing=0, **kwargs)))
    got = impact.readers("bi.claimsRandyTemp")
    assert got["dark"] is True and got["severity"] == "unmeasured"


def test_a_clean_run_with_readers_is_not_dark(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=97, report_facing=1, wrote="out.csv"),
        rows=[_row("dbo.CF_Premium_Bord", facing="1", grade="query-text", refs="2")]))
    got = impact.readers("dbo.PremiumFct")
    assert got["dark"] is False and got["count"] == 1


# -- the seam and the guards -----------------------------------------------------------

def test_the_command_carries_the_flags_the_house_requires(monkeypatch):
    seen = {}

    def record(cmd):
        seen["cmd"] = cmd
        return 0, _stdout(closure=0), ""

    monkeypatch.setattr(impact, "_shell", record)
    impact.readers("cust.PurchaseEvent", "sdproddw")
    cmd = seen["cmd"]
    for flag in ("-NonInteractive", "-NoProfile", "-Target", "-OutCsv", "-Table"):
        assert flag in cmd
    assert cmd[cmd.index("-Target") + 1] == "sdproddw"
    assert cmd[cmd.index("-Table") + 1] == "cust.PurchaseEvent"


def test_the_scratch_csv_does_not_survive_the_call(monkeypatch):
    kept = {}

    def run(cmd):
        kept["path"] = _out_csv(cmd)
        _write_csv(kept["path"], [_row("dbo.A", facing="1", grade="query-text")])
        return 0, _stdout(closure=1, report_facing=1, wrote=kept["path"]), ""

    monkeypatch.setattr(impact, "_shell", run)
    impact.readers("dbo.PremiumFct")
    assert not re.match(r"^$", kept["path"])
    import os
    assert not os.path.exists(kept["path"])


# -- the schema the script throws away -------------------------------------------------

@pytest.mark.parametrize("name,real", [
    ("totallyfake.PremiumFct", "dbo"), ("zzz.PurchaseEvent", "cust")])
def test_a_schema_the_catalog_does_not_hold_never_reaches_the_shell(
        monkeypatch, name, real):
    # Line 74 of the script keeps only the last dot-separated part of a seed, so before
    # this check totallyfake.PremiumFct returned dbo.PremiumFct's closure byte for byte
    # and zzz.PurchaseEvent returned a confident answer over cust.PurchaseEvent's.
    def refuse(cmd):
        raise AssertionError("the shell was called for %r" % (name,))

    monkeypatch.setattr(impact, "_shell", refuse)
    got = impact.readers(name)
    assert got["severity"] == "unmeasured" and got["count"] == 0 and got["dark"] is True
    # The reason names the schema that was asked for and the one the catalog really has.
    assert name in got["reason"] and ("under %s" % real) in got["reason"]


def test_a_bare_name_carried_by_two_schemas_makes_the_run_dark(monkeypatch):
    # PremiumFct is a table in both dbo and stg on sdproddw, and the closure walks on the
    # bare name, so dbo.PremiumFct's 26 readers include stg.PremiumFct's callers.
    monkeypatch.setattr(impact, "_catalog_schemas",
                        lambda target: {"premiumfct": {"dbo", "stg"}})
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=1, report_facing=1, wrote="out.csv"),
        rows=[_row("dbo.CF_Premium_Bord", facing="1", grade="query-text", refs="2")]))
    got = impact.readers("dbo.PremiumFct")
    assert got["count"] == 1 and got["severity"] == "LOW" and got["dark"] is True


def test_a_schema_carried_by_the_catalog_is_run(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=1, report_facing=1, wrote="out.csv"),
        rows=[_row("dbo.CF_Premium_Bord", facing="1", grade="query-text", refs="2")]))
    assert impact.readers("dbo.PremiumFct")["dark"] is False


def test_a_bare_seed_with_no_schema_still_runs(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(stdout=_stdout(closure=0)))
    assert impact.readers("PurchaseEvent")["severity"] == "none"


def test_no_catalog_on_disk_leaves_the_schema_unchecked_and_unmeasured(monkeypatch):
    def absent(target):
        raise impact.Unavailable("there is no catalog on disk for %s" % (target,))

    monkeypatch.setattr(impact, "_catalog_schemas", absent)
    monkeypatch.setattr(impact, "_shell", _shell(stdout=_stdout(closure=0)))
    got = impact.readers("cust.PurchaseEvent")
    assert got["severity"] == "unmeasured" and "no catalog on disk" in got["reason"]


# -- a closure row the script never graded ---------------------------------------------

def test_an_ungraded_closure_row_is_not_a_non_reader(monkeypatch):
    # The script emits an empty IsReportFacing at its own line 351 for a closure member
    # with no record in objects.csv. One of the 623 rows in the dbo.Member_Policy closure
    # is one, and the console cross-check cannot catch it because the script applies the
    # same equality test this module does.
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=2, report_facing=1, wrote="out.csv"),
        rows=[_row("dbo.A", facing="1", grade="query-text", refs="1"),
              _row("dbo.Unknown", facing="")]))
    got = impact.readers("dbo.PremiumFct")
    assert got["count"] == 1 and got["dark"] is True


def test_a_graded_zero_row_is_a_non_reader_and_leaves_the_run_clean(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=2, report_facing=1, wrote="out.csv"),
        rows=[_row("dbo.A", facing="1", grade="query-text", refs="1"),
              _row("dbo.B", facing="0")]))
    got = impact.readers("dbo.PremiumFct")
    assert got["count"] == 1 and got["dark"] is False


# -- a CSV that cannot be decoded or parsed --------------------------------------------

def test_a_csv_that_is_not_utf8_is_unmeasured(monkeypatch):
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=1, report_facing=0, wrote="out.csv"),
        raw=b"Object,IsReportFacing\r\ndbo.\xff\xfe\x00Caf,0\r\n"))
    got = impact.readers("cust.PurchaseEvent")
    assert got["severity"] == "unmeasured" and got["dark"] is True
    assert "could not be read" in got["reason"]


def test_a_csv_field_over_the_parser_limit_is_unmeasured(monkeypatch):
    huge = b'"' + b"a" * 200000 + b'"'
    monkeypatch.setattr(impact, "_shell", _shell(
        stdout=_stdout(closure=1, report_facing=0, wrote="out.csv"),
        raw=b"Object,IsReportFacing\r\n" + huge + b",0\r\n"))
    got = impact.readers("cust.PurchaseEvent")
    assert got["severity"] == "unmeasured" and got["dark"] is True
    assert "could not be read" in got["reason"]


@pytest.mark.parametrize("name", ["", "   ", "a,b", "a b", 'a"b', "a;b", "-Table"])
def test_a_name_that_would_seed_something_else_is_refused(monkeypatch, name):
    def refuse(cmd):
        raise AssertionError("the shell was called with %r" % (name,))

    monkeypatch.setattr(impact, "_shell", refuse)
    with pytest.raises(ValueError):
        impact.readers(name)
