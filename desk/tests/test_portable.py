"""The desk on two machines from one commit.

The suite's conftest pins the company shaped fixture, so the first half of this file
reads the module constants as that pin left them and holds each one to the value the
package carried as a literal before it read the site config. The second half is the
other machine: no site file, no tracker, no catalog and no canvas. Module constants are
set at import, so that machine is shown two ways. Where a function reads a module level
name at call time, the name is rebound for one test. Where the whole package has to be
seen loading with nothing configured, a second interpreter runs child_hobby_machine.py.
"""

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import siteconfig

import approval
import board
import desksite
import dispatch
import hands_check
import impact
import install
import screen
import store
import strays
import threads

TESTS = Path(__file__).resolve().parent
DESK = TESTS.parent
# The same two files the conftest pins from, read again here so this module leans on
# nothing but the files themselves.
FIXTURE = json.loads((DESK.parent / "work" / "tests" / "site_fixture.json").read_text(
    encoding="utf-8"))
HOUSE_COPY = TESTS / "house_company.md"
SITE = FIXTURE["site"]
AT = dt.datetime(2026, 9, 9, 13, 41)

# The house block exactly as the package carried it before the company part moved to
# house.md, copied from the commit that brought the desk into this repository.
BASELINE_HOUSE = (
    "Never run an unbounded scan or an unbounded aggregate against prddb09 or "
    "sdproddw. Both are production, their tables run to millions of rows, and a large "
    "query can take the server down. A COUNT DISTINCT, a SUM or a COUNT over a whole "
    "table, and a GROUP BY across every row all count, even when they return in a few "
    "seconds, because speed is not the safety argument. Reach for these instead, in "
    "order: sys.dm_db_partition_stats for row counts, the _SqlCatalog schema store in "
    "this repo for indexes, columns and constraints, a statistics histogram for "
    "distribution which you must label an ESTIMATE, and a TOP or WHERE bounded probe "
    "when a real row read is unavoidable. Never scan BOP_Appointment_History. If your "
    "question genuinely cannot be answered without a broad pass, hand the query back "
    "and say so rather than deciding the cost is acceptable.\n"
    "\n"
    "Write nothing to production outside an approved change. That covers DDL, DML, and "
    "anything that reaches the Power BI service.\n"
    "\n"
    "Salesforce is read only. Use SOQL and never Apex, because SOQL cannot mutate and "
    "Apex can. One statement, beginning with SELECT, always carrying a LIMIT unless it "
    "is an aggregate, and prefer counts and GROUP BY to row dumps. Name the alias "
    "scprod on every call, as in sf data query -q \"SELECT ...\" -o scprod --json, "
    "because it is not the default target. Keep names, email addresses, phone numbers, "
    "dates of birth and postal addresses out of the select list unless the task names "
    "them. When a result comes back empty, say whether the thing does not exist or the "
    "signed in identity cannot see it, because privilege filtering has made those two "
    "look identical here before.\n"
    "\n"
    "Write temp files only inside your own subdirectory of the scratchpad directory "
    "named in your system prompt, and never into the repo. Make your own place under "
    "that directory: @item-folder@, and inside that a folder named for yourself, one "
    "short label you pick before you start and keep for the whole run. Two sessions "
    "have already collided over a shared root and one overwrote the other's query "
    "file.\n"
    "\n"
    "Ask every command for the narrowest output that answers your question. A tool "
    "result stays in your context for every turn that follows it, so a full JSON dump "
    "you skim once is paid for many times over. Project with az --query rather than "
    "taking -o json whole, name the columns in a SOQL select rather than dumping rows, "
    "read a file with a line range rather than end to end, and pipe a long output "
    "through a filter before you look at it. This is about the size of what comes "
    "back, never about asking a narrower question: if the answer needs the whole "
    "thing, take the whole thing.\n"
    "\n"
    "A parse only pre-check is not a dry run. A statement that parses can still be the "
    "wrong statement against the wrong rows, so never report something as verified "
    "because it compiled."
)

# The production paragraph as the package carried it, up to the declarations.
BASELINE_PRODUCTION = (
    "The gate classes a write by where it lands. Only sdproddw is relaxed by "
    "readers: the gate checks the catalog closure for report facing readers, and an "
    "object nobody reads there is pre-production and needs no word. The cust schema "
    "on sdproddw, everything on prddb09 and every other production host is "
    "production always, whatever the closure says. A declaration below only lifts a "
    "closure that could not be measured, and readers always win, so an object with a "
    "report facing reader stays production. The desk has already bound the concern "
    "to this item, so your run record passes nothing for it. Declarations this "
    "concern has made:\n\n")

# Every identifier the portable build may not leave in code or skill text. Each is a
# company or machine name, so this file, which lives under tests, is where they are kept.
IDENTIFIERS = re.compile(
    r"jon\.eberly|sevencorners|prddb09|sdproddw|scprod|aqprodintegrations|prdsql"
    r"|\be20\b|\be21\b|\be50\b|Cornerstone|Axis Code|Business Intelligence"
    r"|Platform Engineering|\bcust\b|C:[\\/]+Git|C:[\\/]+Users", re.IGNORECASE)


@pytest.fixture
def concern(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "DESK_ROOT", tmp_path / "desk")
    monkeypatch.setattr(threads, "_ACTIVE", None)
    repo = tmp_path / "checkout"
    repo.mkdir()
    return threads.open_concern("testdesk", repo)


@pytest.fixture
def hobby_site(tmp_path):
    """The site config of a machine with no site file, for one test, then the fixture again."""
    earlier = siteconfig.pin(site={}, home=tmp_path / "hobby-home")
    yield tmp_path / "hobby-home"
    siteconfig.pin(**earlier)


# ---------------------------------------------------------------- the pin itself

def test_the_suite_runs_on_the_fixture_and_not_on_this_machine():
    assert siteconfig.home() == Path(FIXTURE["home"])
    assert siteconfig.get("tracker.org") == SITE["tracker"]["org"]
    assert desksite.HOUSE_FILE == HOUSE_COPY
    assert HOUSE_COPY.parent == TESTS


def test_a_child_process_is_pinned_away_from_the_real_home(pinned_child_processes):
    child_home = pinned_child_processes
    code = ("import sys; sys.path.insert(0, %r); import desksite; "
            "print(desksite.siteconfig.home()); print(desksite.TRACKER_ORG); "
            "print(desksite.HOUSE_FILE)" % str(DESK))
    out = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True,
                         text=True, check=True).stdout.splitlines()
    assert Path(out[0]) == child_home
    assert child_home != Path(FIXTURE["home"]) and child_home != Path.home()
    assert out[1] == SITE["tracker"]["org"]
    assert Path(out[2]).is_relative_to(child_home)


# ---------------------------------------------------------------- machine paths

def test_the_shim_comes_from_the_site_config_in_one_place():
    assert desksite.SHIM == str(Path(SITE["canvas"]["shim"]))
    assert dispatch.SHIM == desksite.SHIM
    assert approval.SHIM == desksite.SHIM
    assert strays.SHIM == desksite.SHIM


def test_the_desk_root_comes_from_the_site_config_when_the_variable_is_unset(
        tmp_path, monkeypatch):
    import importlib.util
    monkeypatch.delenv("DESK_ROOT")
    spec = importlib.util.spec_from_file_location("threads_from_site", threads.__file__)
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    assert fresh.DESK_ROOT == Path(SITE["desk"]["root"]).resolve()


def test_the_desk_root_is_the_desk_folder_under_home_with_no_site(hobby_site, monkeypatch):
    import importlib.util
    monkeypatch.delenv("DESK_ROOT")
    spec = importlib.util.spec_from_file_location("threads_no_site", threads.__file__)
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    assert fresh.DESK_ROOT == (hobby_site / "desk").resolve()


def test_the_installer_links_the_folder_it_stands_in_under_the_skills_folder():
    assert install.SOURCE == DESK
    assert install.BOARD_SOURCE == DESK / "desk-board"
    skills = Path(FIXTURE["home"]) / ".claude" / "skills"
    assert install.LINK == skills / "desk"
    assert install.BOARD_LINK == skills / "desk-board"


def test_off_windows_the_installer_makes_a_symbolic_link(tmp_path, monkeypatch):
    made = []
    monkeypatch.setattr(install.os, "symlink",
                        lambda source, link, target_is_directory=False:
                        made.append((source, link, target_is_directory)))

    def no_junction(source, link):
        raise AssertionError("mklink was run off Windows")
    monkeypatch.setattr(install, "make_junction", no_junction)
    install.make_link(tmp_path / "src", tmp_path / "link", windows=False)
    assert made == [(str(tmp_path / "src"), str(tmp_path / "link"), True)]


def test_a_symbolic_link_that_cannot_be_made_is_a_refusal_not_a_traceback(
        tmp_path, monkeypatch):
    def refuse(source, link, target_is_directory=False):
        raise OSError("a required privilege is not held")
    monkeypatch.setattr(install.os, "symlink", refuse)
    with pytest.raises(SystemExit) as caught:
        install.make_link(tmp_path / "src", tmp_path / "link", windows=False)
    assert "symlink failed" in str(caught.value) and "privilege" in str(caught.value)


def test_on_windows_the_installer_still_makes_a_junction(tmp_path, monkeypatch):
    made = []
    monkeypatch.setattr(install, "make_junction", lambda s, l: made.append((s, l)))
    install.make_link(tmp_path / "src", tmp_path / "link", windows=True)
    assert made == [(tmp_path / "src", tmp_path / "link")]


def test_a_git_tool_is_found_on_the_path_first(monkeypatch):
    monkeypatch.setattr(desksite.shutil, "which", lambda name: "X:/bin/%s.exe" % name)
    assert desksite.git_tool("sh") == "X:/bin/sh.exe"


def test_a_git_tool_off_the_path_is_looked_for_under_program_files(monkeypatch):
    monkeypatch.setattr(desksite.shutil, "which", lambda name: None)
    monkeypatch.setenv("ProgramFiles", r"D:\Programs")
    assert Path(desksite.git_tool("ps")) == Path(r"D:\Programs\Git\usr\bin\ps.exe")
    monkeypatch.delenv("ProgramFiles")
    assert desksite.git_tool("ps") == "ps"


def test_the_session_registry_and_caches_sit_under_the_pinned_home():
    assert board.REGISTRY_DIR == Path(FIXTURE["home"]) / ".claude" / "sessions"
    assert board.CACHE_DIR.name == "deskboard"
    assert board.AGENT_STATUS.name == "agent-status.json"


# ---------------------------------------------------------------- no canvas

def test_with_no_shim_the_canvas_line_reports_what_the_shim_would(concern, monkeypatch):
    path = dispatch.save_prompt("94266", dt.date(2026, 9, 9), "Build both bases.", at=AT)
    monkeypatch.setattr(dispatch, "SHIM", None)
    line = dispatch.canvas_line("94266", dt.date(2026, 9, 9), "latency bases", brief=path,
                                at=AT, desk="desk-20", token="7f3a9c")
    assert line == dispatch._no_canvas_line()
    assert dispatch.CANVAS_UNAVAILABLE in line and "None" not in line
    sh = shutil.which("sh")
    if sh:
        script = concern / "no-canvas.sh"
        script.write_text(line + "\n", encoding="utf-8", newline="\n")
        done = subprocess.run([sh, str(script)], capture_output=True, text=True)
        assert done.returncode == 1 and done.stdout == ""
        assert dispatch.CANVAS_UNAVAILABLE in done.stderr


def test_with_no_shim_the_canvas_line_still_checks_what_it_is_given(concern, monkeypatch):
    path = dispatch.save_prompt("94266", dt.date(2026, 9, 9), "Build both bases.", at=AT)
    monkeypatch.setattr(dispatch, "SHIM", None)
    with pytest.raises(ValueError):
        dispatch.canvas_line("94266", dt.date(2026, 9, 9), 'a "quoted" title', brief=path,
                             at=AT, desk="desk-20")
    with pytest.raises(ValueError):
        dispatch.canvas_line(None, dt.date(2026, 9, 9), "x", brief=path, at=AT,
                             desk="desk-20")


def test_with_no_shim_a_plain_line_reports_the_same(concern, monkeypatch):
    brief = concern / "brief.md"
    brief.write_text("# brief\n", encoding="utf-8")
    monkeypatch.setattr(dispatch, "SHIM", None)
    line = dispatch.plain_line(brief, model="opus", request_id="plain-1", desk="desk-20",
                               cwd=concern)
    assert line == dispatch._no_canvas_line()


def test_with_no_shim_the_launch_line_is_what_it_always_was(concern, monkeypatch):
    path = dispatch.save_prompt("94266", dt.date(2026, 9, 9), "Build both bases.", at=AT)
    with_shim = dispatch.launch_line("94266", dt.date(2026, 9, 9), "x", brief=path, at=AT)
    monkeypatch.setattr(dispatch, "SHIM", None)
    assert dispatch.launch_line("94266", dt.date(2026, 9, 9), "x", brief=path,
                                at=AT) == with_shim


def test_with_no_shim_the_approval_page_has_no_show_line(monkeypatch):
    monkeypatch.setattr(approval, "SHIM", None)
    assert approval.show_line("C:/a b/c.html") is None
    with pytest.raises(ValueError):
        approval.show_line("C:/a/$HOME/c.html")


def test_with_no_shim_the_board_says_so_and_runs_nothing(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a process was started with no shim to run")
    monkeypatch.setenv("NODETERM_CANVAS_CONTROL", "1")
    monkeypatch.setattr(board, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(dispatch, "SHIM", None)
    monkeypatch.setattr(board.subprocess, "run", refuse)
    assert board._shim_path() is None
    assert board.read_shim_list() == {"rows": {}, "error": "no shim or no sh to run it with"}


def test_with_no_shim_the_strays_canvas_read_fails_as_a_read(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a process was started with no shim to run")
    monkeypatch.setattr(strays, "SHIM", None)
    monkeypatch.setattr(strays.subprocess, "Popen", refuse)
    with pytest.raises(OSError, match="no canvas shim is configured"):
        strays.read_canvas()
    # gather turns a read that raises into that read's error, so the check still reports.
    (data, error), = strays.gather(reads=(strays.read_canvas,))
    assert data is None and "no canvas shim is configured" in error


# ---------------------------------------------------------------- the house rules

def test_the_house_block_with_the_company_file_is_the_baseline_byte_for_byte():
    assert dispatch.house_text(HOUSE_COPY) == BASELINE_HOUSE
    assert dispatch.HOUSE == BASELINE_HOUSE
    assert dispatch.HOUSE.encode("utf-8") == BASELINE_HOUSE.encode("utf-8")


def test_the_company_copy_holds_only_company_paragraphs_and_markers():
    text = HOUSE_COPY.read_text(encoding="utf-8")
    for rule in dispatch.GENERIC_RULES.values():
        assert rule not in text
    placed = [line for line in text.splitlines() if line.startswith("@house-")]
    assert placed == ["@house-scratchpad@", "@house-dry-run@"]


def test_with_no_house_file_the_block_is_the_generic_rules_alone(tmp_path):
    generic = "\n\n".join(dispatch.GENERIC_RULES.values())
    assert dispatch.house_text(tmp_path / "site" / "house.md") == generic
    assert dispatch.house_text(None) == generic
    assert "@item-folder@" in generic and "-EncodedCommand" in generic
    assert "scratchpad" in generic and "dry run" in generic
    assert IDENTIFIERS.search(generic) is None
    for word in ("Salesforce", "SOQL", "az --query", "_SqlCatalog", "Power BI"):
        assert word not in generic, word


def test_a_house_file_that_leaves_the_scratchpad_rule_out_gets_it_anyway(tmp_path):
    path = tmp_path / "house.md"
    path.write_text("Never touch the kiln.\n", encoding="utf-8")
    text = dispatch.house_text(path)
    assert text == "Never touch the kiln.\n\n" + dispatch._SCRATCHPAD_RULE
    assert "@item-folder@" in text


def test_a_house_file_places_a_generic_rule_where_its_marker_stands(tmp_path):
    path = tmp_path / "house.md"
    path.write_bytes(b"\xef\xbb\xbfFirst.\r\n\r\n@house-encoded-commands@\r\n\r\n"
                     b"  @house-scratchpad@  \r\n\r\nLast.\r\n\r\n")
    assert dispatch.house_text(path) == "\n\n".join(
        ["First.", dispatch._ENCODED_COMMAND_RULE, dispatch._SCRATCHPAD_RULE, "Last."])


def test_an_empty_house_file_adds_nothing(tmp_path):
    path = tmp_path / "house.md"
    path.write_text("\n\n  \n", encoding="utf-8")
    assert dispatch.house_text(path) == dispatch.house_text(None)


def test_a_site_that_requires_house_rules_refuses_to_run_without_them(tmp_path):
    missing = tmp_path / "site" / "house.md"
    assert dispatch.house_text(missing, required=False) == dispatch.house_text(None)
    with pytest.raises(ValueError, match="desk.house_required"):
        dispatch.house_text(missing, required=True)
    empty = tmp_path / "house.md"
    empty.write_text("\n \n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing or empty"):
        dispatch.house_text(empty, required=True)
    assert dispatch.house_text(HOUSE_COPY, required=True) == BASELINE_HOUSE


def test_whether_house_rules_are_required_is_read_from_the_site_config(tmp_path):
    missing = tmp_path / "house.md"
    assert siteconfig.get("desk.house_required", False) is False
    assert dispatch.house_text(missing) == dispatch.house_text(None)
    earlier = siteconfig.pin(site={"desk": {"house_required": True}}, home=tmp_path)
    try:
        with pytest.raises(ValueError, match="desk.house_required"):
            dispatch.house_text(missing)
        assert dispatch.house_text(HOUSE_COPY) == BASELINE_HOUSE
    finally:
        siteconfig.pin(**earlier)
    assert dispatch.house_text(missing) == dispatch.house_text(None)


def test_a_house_file_naming_an_unknown_rule_is_refused(tmp_path):
    path = tmp_path / "house.md"
    path.write_text("First.\n\n@house-scratchpadd@\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not a generic house rule"):
        dispatch.house_text(path)


def test_a_marker_inside_a_sentence_is_refused_rather_than_shipped(tmp_path):
    path = tmp_path / "house.md"
    path.write_text("See @house-scratchpad@ for where files go.\n", encoding="utf-8")
    with pytest.raises(ValueError, match="whole line"):
        dispatch.house_text(path)


def test_a_house_file_that_cannot_be_read_is_refused_not_skipped(tmp_path):
    folder = tmp_path / "house.md"
    folder.mkdir()
    with pytest.raises(ValueError, match="could not be read"):
        dispatch.house_text(folder)
    bad = tmp_path / "bad.md"
    bad.write_bytes(b"caf\xe9 rules\n")
    with pytest.raises(ValueError, match="could not be read"):
        dispatch.house_text(bad)


def test_the_marker_check_still_stops_a_house_block_without_its_folder(monkeypatch, concern):
    monkeypatch.setattr(dispatch, "HOUSE", "A block that names no folder.")
    with pytest.raises(ValueError, match="item-folder"):
        dispatch.assemble("94266", "x", owned=[], forbidden=[], traps=[])


def test_the_production_paragraph_is_the_baseline_with_the_company_site(concern):
    assert dispatch._production_block() == BASELINE_PRODUCTION + "no declarations"
    threads.declare_preproduction(
        "sdproddw", "stg", (dt.date.today() + dt.timedelta(days=30)).isoformat(), "scratch")
    block = dispatch._production_block()
    assert block.startswith(BASELINE_PRODUCTION + "sdproddw stg is pre-production until ")


def test_the_production_paragraph_with_no_site_names_no_host(concern, hobby_site):
    block = dispatch._production_block()
    assert block.startswith("The gate classes a write by where it lands. No production "
                            "host is configured on this machine")
    assert block.endswith("Declarations this concern has made:\n\nno declarations")
    assert IDENTIFIERS.search(block) is None


@pytest.mark.parametrize("production,wanted", [
    ({"hosts": ["alpha"], "preprod_hosts": [], "always": {}},
     "No host is relaxed by readers. Everything on alpha is production always, whatever "
     "the closure says."),
    ({"hosts": ["alpha", "beta", "gamma"], "preprod_hosts": ["alpha", "beta"],
      "always": {"alpha": ["s1", "s2"]}},
     "Only alpha and beta are relaxed by readers: the gate checks the catalog closure for "
     "report facing readers, and an object nobody reads there is pre-production and needs "
     "no word. The s1 and s2 schema on alpha and everything on gamma is production always, "
     "whatever the closure says. A declaration below only lifts a closure that could not "
     "be measured, and readers always win, so an object with a report facing reader stays "
     "production."),
    ({"hosts": ["alpha"], "preprod_hosts": ["alpha"], "always": {}},
     "Only alpha is relaxed by readers: the gate checks the catalog closure for report "
     "facing readers, and an object nobody reads there is pre-production and needs no "
     "word. A declaration below only lifts a closure that could not be measured, and "
     "readers always win, so an object with a report facing reader stays production."),
])
def test_the_gate_sentences_follow_the_site_config(tmp_path, production, wanted):
    earlier = siteconfig.pin(site={"production": production}, home=tmp_path)
    try:
        said = " ".join(dispatch._gate_sentences())
    finally:
        siteconfig.pin(**earlier)
    assert said == "The gate classes a write by where it lands. " + wanted


# ---------------------------------------------------------------- the catalog

def test_the_catalog_comes_from_the_site_config():
    repo = Path(SITE["catalog"]["repo"])
    assert impact.REPO == repo
    assert impact.SCRIPT == repo / "_SqlCatalog" / "_scripts" / "Find-ImpactedObjects.ps1"
    assert impact.CATALOG == repo / "_SqlCatalog"
    assert impact.TARGETS == tuple(SITE["catalog"]["targets"])
    assert impact.DEFAULT_TARGET == SITE["catalog"]["default_target"]


@pytest.mark.parametrize("target", [None, "sdproddw", "anything"])
def test_with_no_catalog_every_lookup_is_unmeasured_and_says_why(monkeypatch, target):
    def refuse(cmd):
        raise AssertionError("the shell was called with no catalog configured")
    monkeypatch.setattr(impact, "REPO", None)
    monkeypatch.setattr(impact, "SCRIPT", None)
    monkeypatch.setattr(impact, "CATALOG", None)
    monkeypatch.setattr(impact, "TARGETS", ())
    monkeypatch.setattr(impact, "DEFAULT_TARGET", None)
    monkeypatch.setattr(impact, "_shell", refuse)
    got = impact.readers("dbo.Thing") if target is None else impact.readers("dbo.Thing",
                                                                            target)
    assert got == {"count": 0, "severity": "unmeasured", "dark": True,
                   "reason": "no catalog is configured on this machine", "names": [],
                   "verdict": "unmeasured"}


# ---------------------------------------------------------------- the tracker

def _no_tracker(monkeypatch):
    monkeypatch.setattr(board, "TRACKER_KIND", "none")
    monkeypatch.setattr(board, "ADO_ORG", None)
    monkeypatch.setattr(desksite, "TRACKER_KIND", "none")
    monkeypatch.setattr(desksite, "TRACKER_ORG", None)


class _Poisoned:
    """Stands where ado_read would be imported from, and records any use of it."""

    def __init__(self, used):
        self._used = used

    def __getattr__(self, name):
        self._used.append(name)
        raise AssertionError("ado_read.%s was used with no tracker configured" % name)


def _board_world(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "DESK_ROOT", tmp_path / "desk")
    monkeypatch.setattr(threads, "_ACTIVE", None)
    runs, finished = tmp_path / "store" / "runs", tmp_path / "store" / "finished"
    monkeypatch.setattr(store, "RUNS_DIR", runs)
    monkeypatch.setattr(store, "FINISHED_DIR", finished)
    monkeypatch.setattr(store.run_record, "RUNS_DIR", runs)
    monkeypatch.setattr(store.run_record, "FINISHED_DIR", finished)
    monkeypatch.setattr(board, "REGISTRY_DIR", tmp_path / "registry")
    monkeypatch.setattr(board, "AGENT_STATUS", tmp_path / "nodeterm" / "agent-status.json")
    monkeypatch.setattr(board, "CACHE_DIR", tmp_path / "cache")
    board._RECORD_CACHE.clear()
    board._TEXT_CACHE.clear()
    threads.open_concern("alpha", tmp_path)
    threads.open_thread("94001")
    threads.open_thread("a-slug-thread")


def test_the_tracker_address_comes_from_the_site_config():
    assert board.ADO_ORG == SITE["tracker"]["org"]
    assert board.TRACKER_KIND == "ado" and board._tracker_on() is True
    assert isinstance(board._title_cache(), board.AdoCache)
    assert desksite.has_tracker() is True and desksite.TRACKER_KIND == "ado"


def test_with_a_tracker_the_board_says_nothing_new(tmp_path, monkeypatch):
    _board_world(tmp_path, monkeypatch)
    model = board.build("alpha")
    assert "tracker" not in model
    assert screen.NO_TRACKER_LINE not in screen.render_status(model)
    data = board.build_board(ado=board.AdoCache(folder=tmp_path / "cache"))
    assert data["tracker"] is True
    assert data["concerns"][0]["ado"]["94001"]["url"] == (
        SITE["tracker"]["org"] + "_workitems/edit/94001")


def test_with_no_tracker_the_board_reads_none_and_says_so(tmp_path, monkeypatch):
    _board_world(tmp_path, monkeypatch)
    _no_tracker(monkeypatch)
    used = []
    monkeypatch.setitem(sys.modules, "ado_read", _Poisoned(used))
    assert board._tracker_on() is False
    assert isinstance(board._title_cache(), board.NoTracker)

    model = board.build("alpha")
    assert model["tracker"] == "none"
    assert [row["title"] for row in model["threads"]] == ["94001", "a-slug-thread"]
    text = screen.render_status(model)
    assert text.splitlines()[1] == "  " + screen.NO_TRACKER_LINE

    data = board.build_board()
    assert data["tracker"] is False
    assert data["ado"] == {"last": {"at": None, "error": "no tracker is configured",
                                    "count": 0}, "count": 0}
    views = data["concerns"][0]["ado"]
    assert {view["url"] for view in views.values()} == {None}

    live = board.Board(shim_reader=None)
    assert isinstance(live.ado, board.NoTracker)
    assert json.loads(live.payload_bytes())["tracker"] is False

    # A cache somebody made by hand still reads nothing and writes nothing.
    cache = board.AdoCache(folder=tmp_path / "made-by-hand")
    assert cache.refresh(["94001"]) == ({}, {})
    assert not (tmp_path / "made-by-hand").exists()
    assert not (tmp_path / "cache" / board.ADO_CACHE_NAME).exists()
    assert used == []


def test_with_no_tracker_serve_starts_no_title_reader(tmp_path, monkeypatch):
    _board_world(tmp_path, monkeypatch)
    _no_tracker(monkeypatch)
    started = []

    class Stop(Exception):
        pass

    class FakeServer:
        def __init__(self, address, live):
            pass

        def serve_forever(self, poll_interval=0.5):
            raise KeyboardInterrupt

        def server_close(self):
            pass

    real_thread = board.threading.Thread

    def thread(*args, **kwargs):
        started.append(kwargs.get("name"))
        return real_thread(*args, **kwargs)
    monkeypatch.setattr(board, "BoardServer", FakeServer)
    monkeypatch.setattr(board, "_shared_holder", lambda port: False)
    monkeypatch.setattr(board.threading, "Thread", thread)
    assert board.serve(47999, ado_thread=True) == 0
    assert "deskboard-ado" not in started


def test_with_a_tracker_serve_starts_the_title_reader(tmp_path, monkeypatch):
    _board_world(tmp_path, monkeypatch)
    started = []

    class FakeServer:
        def __init__(self, address, live):
            pass

        def serve_forever(self, poll_interval=0.5):
            raise KeyboardInterrupt

        def server_close(self):
            pass

    class FakeThread:
        def __init__(self, *args, **kwargs):
            started.append(kwargs.get("name"))

        def start(self):
            pass
    monkeypatch.setattr(board, "BoardServer", FakeServer)
    monkeypatch.setattr(board, "_shared_holder", lambda port: False)
    monkeypatch.setattr(board.threading, "Thread", FakeThread)
    assert board.serve(47999, ado_thread=True) == 0
    assert started == ["deskboard-ado"]


def test_the_page_drops_the_tracker_column_and_says_why():
    assert "if (!tracked) threadCols.splice(2, 1);" in board.PAGE
    assert "if (!tracked) cells.splice(2, 1);" in board.PAGE
    assert '", no tracker is configured"' in board.PAGE
    assert "tracked = data.tracker !== false;" in board.PAGE


def test_the_status_block_is_unchanged_without_the_tracker_key():
    model = {"concern": "c", "when": "2026-12-01 09:00", "threads": [], "returned": [],
             "stuck": [], "swept": [], "hands": [], "decisions": []}
    plain = screen.render_status(model)
    assert screen.NO_TRACKER_LINE not in plain
    for value in ("ado", "", None, False):
        assert screen.render_status(dict(model, tracker=value)) == plain
    for value in ("none", "NONE "):
        text = screen.render_status(dict(model, tracker=value))
        assert text.splitlines()[1] == "  " + screen.NO_TRACKER_LINE
        assert text.replace("  " + screen.NO_TRACKER_LINE + "\n", "") == plain
    assert screen.NO_TRACKER == desksite.NO_TRACKER


def test_an_item_is_labelled_with_the_tracker_prefix_only_when_there_is_one(monkeypatch):
    row = {"item": "94001", "task": "verify", "blocks": False, "since": "2026-10-01",
           "reasked": "2026-10-15"}
    assert desksite.item_label("94001") == "AB#94001"
    assert store._name_for({"item": "94001"}) == "the record for AB#94001"
    assert strays._record_label({"item": "94001", "phase": "build"}) == "AB#94001 phase build"
    assert hands_check.decision_rows([row])[0]["what"] == "AB#94001 keep or drop: verify"
    monkeypatch.setattr(desksite, "TRACKER_KIND", "none")
    assert desksite.item_label("fix-it") == "fix-it"
    assert store._name_for({"item": "fix-it"}) == "the record for fix-it"
    assert store._name_for({}) == "a record carrying no item"
    assert strays._record_label({"item": "fix-it", "phase": "build"}) == "fix-it phase build"
    assert hands_check.decision_rows([dict(row, item="fix-it")])[0]["what"] == (
        "fix-it keep or drop: verify")


def test_the_hands_probe_child_still_needs_nothing_but_the_standard_library(tmp_path):
    target = tmp_path / "there.txt"
    target.write_text("x", encoding="utf-8")
    assert hands_check.run_check({"kind": "path_exists", "path": str(target)})[0] == "pass"


# ---------------------------------------------------------------- the other machine

def _child_env(tmp_path):
    """The environment of a machine with nothing installed: no desk root named, no pin, no
    canvas, and both application data folders somewhere empty."""
    env = dict(os.environ)
    for name in ("DESK_ROOT", siteconfig.PIN_ENV, "WORK_STATE_REAL", "NODETERM_CANVAS_CONTROL",
                 "NODETERM_NODE_ID", "PYTHONPATH"):
        env.pop(name, None)
    for name in ("APPDATA", "LOCALAPPDATA"):
        folder = tmp_path / name.lower()
        folder.mkdir(exist_ok=True)
        env[name] = str(folder)
    env["USERPROFILE"] = str(tmp_path / "profile")
    return env


def _hobby(tmp_path, *extra):
    home = tmp_path / "hobby-home"
    home.mkdir()
    done = subprocess.run([sys.executable, "-X", "utf8", str(TESTS / "child_hobby_machine.py"),
                           str(home)] + list(extra), env=_child_env(tmp_path),
                          capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert done.returncode == 0, done.stderr
    return home, json.loads(done.stdout)


def test_with_no_site_every_desk_module_imports_and_the_desk_works(tmp_path):
    home, got = _hobby(tmp_path)
    assert got["modules"] == sorted(p.stem for p in DESK.glob("*.py"))
    assert len(got["modules"]) >= 12

    # No tracker read of any kind, by import or by the az command line.
    assert got["refused"] == {"tracker_imports": [], "az_calls": []}
    assert got["tracker_kind"] == "none" and got["has_tracker"] is False

    # A concern opens under the home folder, and a slug thread opens and takes an entry.
    assert Path(got["desk_root"]) == (home / "desk").resolve()
    assert got["threads"] == [{"key": "mend-the-fence", "opened": got["opened"],
                               "closed": None}]
    assert got["traps"] == ["the gate post is rotten"]

    # The brief carries the generic house rules and nothing from any company.
    assert got["house"] == got["generic"]
    assert Path(got["house_file"]).is_relative_to(home)
    brief = got["brief"]
    house = got["generic"].replace("@item-folder@", "a folder named mend-the-fence")
    assert "## House constraints\n\n%s\n\n## Production" % house in brief
    assert "No production host is configured on this machine" in brief
    assert "the gate post is rotten" in brief
    assert IDENTIFIERS.search(brief.replace(str(home), "")) is None
    for word in ("Salesforce", "SOQL", "_SqlCatalog", "Power BI"):
        assert word not in brief, word

    # A screen renders, says there is no tracker, and titles the thread by its key.
    assert got["model_tracker"] == "none" and got["board_tracker"] is False
    lines = got["screen"].splitlines()
    assert lines[0].startswith("DESK STATUS hobby")
    assert lines[1] == "  " + screen.NO_TRACKER_LINE
    assert got["board_titles"] == ["mend-the-fence"] and got["board_urls"] == [None]
    assert got["title_cache"] == "NoTracker"
    assert got["refresh"] == [{}, {}] and got["cache_written"] is False
    assert got["label"] == "mend-the-fence"
    assert got["decision_row"][0]["what"] == "mend-the-fence keep or drop: paint it"

    # No canvas: the canvas line is the shim's own refusal, and the launch line is whole.
    assert got["shim"] is None and got["show_line"] is None
    assert got["canvas_line"] == got["no_canvas_line"]
    assert dispatch.CANVAS_UNAVAILABLE in got["canvas_line"]
    assert got["launch_line"].startswith(
        'claude -n "mend-the-fence_12-1_mend the fence" --model opus --effort high '
        '"/work mend-the-fence brief: ')
    assert got["shim_list"] == {"rows": {}, "error": "no shim or no sh to run it with"}

    # No catalog: unmeasured with the reason, never a zero that reads as none.
    assert got["impact"]["severity"] == "unmeasured"
    assert got["impact"]["reason"] == "no catalog is configured on this machine"


def test_the_hobby_child_would_have_seen_a_tracker_read(tmp_path):
    """The control for the two empty lists: both watchers record a read made on purpose."""
    _, got = _hobby(tmp_path, "--self-check")
    assert got["refused"] == {"tracker_imports": [], "az_calls": []}
    assert got["self_check"]["tracker_imports"] == ["ado_read"]
    assert got["self_check"]["az_calls"] == [["az", "--version"]]


def _posix(tmp_path, *extra):
    home = tmp_path / "posix-home"
    home.mkdir(exist_ok=True)
    return subprocess.run([sys.executable, "-X", "utf8", str(TESTS / "child_posix_import.py"),
                           str(home)] + list(extra), env=_child_env(tmp_path),
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


@pytest.mark.parametrize("site", ["empty", "company"])
def test_every_desk_module_imports_with_the_platform_faked_to_posix(tmp_path, site):
    extra = ["-"]
    if site == "company":
        pinned = tmp_path / "site.json"
        pinned.write_text(json.dumps(SITE), encoding="utf-8")
        extra = [str(pinned)]
    done = _posix(tmp_path, *extra)
    assert done.returncode == 0, done.stderr
    got = json.loads(done.stdout)
    assert got["os_name"] == "posix"
    assert got["modules"] == sorted(p.stem for p in DESK.glob("*.py"))
    for read in ("read_processes", "read_memory"):
        assert "not available on this platform" in got[read], read
    assert got["detach"] == 1
    assert "not available on this platform" in got["detach_said"]
    assert got["detach_said"].count("\n") == 1
    assert got["creation_filetime"] is None and got["shared_holder"] is False
    assert got["drive_is_remote"] is False
    assert got["long_form"] == "C:\\somewhere\\file.txt"


@pytest.mark.parametrize("body,name", [
    ("import ctypes\nK32 = ctypes.WinDLL('kernel32')\n", "WinDLL"),
    ("import subprocess\nINFO = subprocess.STARTUPINFO()\n", "STARTUPINFO"),
    ("import msvcrt\n", "msvcrt"),
])
def test_the_posix_fake_catches_a_module_that_needs_windows_to_load(tmp_path, body, name):
    """The control for the import test: a module that touches Windows as it loads fails."""
    control = tmp_path / "needs_windows.py"
    control.write_text(body, encoding="utf-8")
    done = _posix(tmp_path, "-", str(control))
    assert done.returncode != 0
    assert name in done.stderr


# ---------------------------------------------------------------- nothing left behind

def _portable_files():
    code = [p for p in DESK.iterdir() if p.suffix in (".py", ".ps1", ".cmd")]
    return (sorted(code) + [DESK / "SKILL.md", DESK / "desk-board" / "SKILL.md"]
            + sorted((DESK / "reference").glob("*.md")))


def skill_and_reference_text(desk):
    """SKILL.md followed by every reference file a trigger line in it names, in the order
    named. A block moved out of SKILL.md into the file its trigger reads is still held to
    what it says, and a trigger naming a file that is not there fails the read."""
    said = (desk / "SKILL.md").read_text(encoding="utf-8")
    named = dict.fromkeys(re.findall(r"`reference/([A-Za-z0-9_-]+\.md)`", said))
    return "\n\n".join([said] + [(desk / "reference" / name).read_text(encoding="utf-8")
                                  for name in named])


def test_the_identifier_pattern_finds_what_it_is_looking_for():
    """The control: the same pattern over a file that is allowed to keep the names."""
    text = (TESTS / "test_approval.py").read_text(encoding="utf-8")
    found = {m.group(0).lower() for m in IDENTIFIERS.finditer(text)}
    assert {"sdproddw", "prddb09", "cust", "jon.eberly", "c:\\git"} <= found
    assert IDENTIFIERS.search("the e21 instance") and IDENTIFIERS.search("Axis Code board")
    assert IDENTIFIERS.search("C:/Users/somebody") and IDENTIFIERS.search(r"C:\\Git\\x")


def test_no_company_or_machine_identifier_is_left_in_code_or_skill_text():
    files = _portable_files()
    assert len(files) >= 15 and all(path.is_file() for path in files)
    found = []
    for path in files:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for match in IDENTIFIERS.finditer(line):
                found.append("%s:%d %s" % (path.name, number, match.group(0)))
    assert found == []


# A drive letter path, which is what a machine path looks like on the only platform the
# desk runs on. The letter must stand alone, so the colon in http:// is not one.
DRIVE_PATH = re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/](?!/)")


def test_the_drive_path_pattern_finds_a_machine_path_and_not_a_url():
    assert DRIVE_PATH.search(r'cmd //c "C:\Somewhere\launch-board.cmd"')
    assert DRIVE_PATH.search('export PYTHONPATH="D:/tools/desk"')
    assert DRIVE_PATH.search("http://localhost:47821/") is None
    assert DRIVE_PATH.search('set "BOARD_PY=%~dp0board.py"') is None


def test_the_launcher_spells_no_machine_path():
    text = (DESK / "launch-board.cmd").read_text(encoding="utf-8")
    assert 'set "BOARD_PY=%~dp0board.py"' in text
    assert DRIVE_PATH.search(text) is None


def test_the_skill_text_names_the_tooling_and_desk_root_by_placeholder():
    text = (DESK / "SKILL.md").read_text(encoding="utf-8")
    assert 'export PYTHONPATH="<tooling>/desk"' in text
    assert "install.tooling_root" in text and "site.json" in text
    assert "<desk-root>" in text and "desk.root" in text
    assert DRIVE_PATH.search(text) is None
    assert DRIVE_PATH.search(skill_and_reference_text(DESK)) is None
    assert DRIVE_PATH.search((DESK / "desk-board" / "SKILL.md").read_text(encoding="utf-8")) is None
    board_skill = (DESK / "desk-board" / "SKILL.md").read_text(encoding="utf-8")
    assert 'cmd //c "<tooling>/desk/launch-board.cmd" web' in board_skill
    assert "install.tooling_root" in board_skill


def test_the_skill_text_is_no_larger_than_it_was():
    """It is the largest file a desk loads, so it may not grow. Counted with the line
    endings it is committed with, which is how 35,715 was measured after the rarely run
    branches moved into reference/ on 2026-12-10."""
    data = (DESK / "SKILL.md").read_bytes().replace(b"\r\n", b"\n")
    assert len(data) <= 35715


def test_the_check_step_ends_with_the_same_commit_the_close_makes():
    text = skill_and_reference_text(DESK)
    check = text[text.index("`/desk check` re-reads"):text.index("`/desk close` closes the concern, not")]
    assert "status --porcelain" in check and "commit" in check
    assert 'add -- "<concern>"' in text and "never `add -A`" in text
    assert "lists `origin`" in text
