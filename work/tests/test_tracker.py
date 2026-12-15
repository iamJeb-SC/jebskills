"""The tracker modules under a site, under another site and under none.

ado_read and ado_write take the tracker's address, the owner, the team map and the list
of projects a loop may not move from site config, and tracker.py is the door the skill
uses when it cannot assume a tracker at all. Almost every test here starts a child pinned
to its own site and a home folder under tmp_path, for two reasons: the modules work their
constants out when they are imported, and ado_write imports the tone lint from the scripts
folder under the pinned home, which only a temp home can be made to hold or lack. A child
that must reach nothing has subprocess and urllib watched from before its first import.
"""

import json
import re
from pathlib import Path

import pytest

import ado_read

from . import pinned

FIXTURE = json.loads((Path(__file__).resolve().parent / "site_fixture.json")
                     .read_text(encoding="utf-8"))

SLUG = "fix-login"
NO_TRACKER = "no tracker is configured on this machine"
SCOPE_FIELD = "Microsoft.VSTS.Common.AcceptanceCriteria"

# A tracker that is not the fixture's, so a value still written into the code would show.
OTHER_TRACKER = {"tracker": {"kind": "ado", "org": "https://tracker.example.test/org",
                             "owner": "Owner.Person@Example.Test",
                             "project_team": {"Proj A": "Team A"},
                             "no_unattended_move": ["Proj B"]}}

# A stand-in for the tone lint, which flags one word and nothing else.
LINT_STUB = '''
BLOCK = "BLOCK"
WARN = "WARN"


def scan(text, mode="prose"):
    return [(BLOCK, "stub", mode)] if "flagged" in text else []


def format_findings(findings, where):
    return "%s: %d finding(s)" % (where, len(findings))
'''

# Put in front of a child's code: anything that starts a process or opens a URL is written
# down and then fails, so a call made inside a broad except still shows in the list.
WATCH = r"""
import json, os, subprocess, urllib.request
reached = []

def _never(kind):
    def refuse(*args, **kwargs):
        reached.append(kind)
        raise AssertionError("%s was called: %r" % (kind, args[:1]))
    return refuse

class _NeverPopen:
    def __init__(self, *args, **kwargs):
        reached.append("subprocess.Popen")
        raise AssertionError("subprocess.Popen was called: %r" % (args[:1],))

subprocess.run = _never("subprocess.run")
subprocess.Popen = _NeverPopen
subprocess.call = _never("subprocess.call")
subprocess.check_call = _never("subprocess.check_call")
subprocess.check_output = _never("subprocess.check_output")
os.system = _never("os.system")
os.popen = _never("os.popen")
urllib.request.urlopen = _never("urllib.request.urlopen")
"""


def home_under(tmp_path, lint=False):
    home = tmp_path / "home"
    home.mkdir()
    if lint:
        scripts = home / ".claude" / "scripts"
        scripts.mkdir(parents=True)
        (scripts / "ai_tone.py").write_text(LINT_STUB, encoding="utf-8")
    return home


@pytest.fixture
def hobby(tmp_path):
    """(pin file, home) for an install with no site file and no lint."""
    home = home_under(tmp_path)
    return pinned.write_pin(tmp_path, {}, home), home


@pytest.fixture
def hobby_with_lint(tmp_path):
    home = home_under(tmp_path, lint=True)
    return pinned.write_pin(tmp_path, {}, home), home


@pytest.fixture
def other_tracker(tmp_path):
    """(pin file, home) for a site naming another tracker, with a lint to import."""
    home = home_under(tmp_path, lint=True)
    return pinned.write_pin(tmp_path, OTHER_TRACKER, home), home


def files_under(folder):
    """Every file under a folder, but for the bytecode Python leaves beside the lint stub."""
    return sorted(str(path.relative_to(folder)).replace("\\", "/")
                  for path in folder.rglob("*")
                  if path.is_file() and "__pycache__" not in path.parts)


# ---------------------------------------------------------------- values from the site

def test_ado_read_holds_the_fixtures_tracker_in_this_process():
    tracker_site = FIXTURE["site"]["tracker"]
    assert ado_read.TRACKER_KIND == "ado"
    assert ado_read.ORG == tracker_site["org"] == "https://sevencorners.visualstudio.com/"
    assert ado_read.OWNER_MAIL == tracker_site["owner"] == "jon.eberly@sevencorners.com"


VALUES = r"""
import json
from unittest import mock
import ado_read, ado_write, ai_tone

out = {"org": ado_read.ORG, "owner": ado_read.OWNER_MAIL, "kind": ado_read.TRACKER_KIND,
       "team": ado_write.PROJECT_TEAM, "no_move": list(ado_write.NO_UNATTENDED_MOVE),
       "lint": ai_tone.__file__, "same_scan": ado_write.scan is ai_tone.scan}

def owned(name):
    try:
        ado_read.assert_owned({"System.AssignedTo": {"uniqueName": name}}, 1)
        return "owned"
    except SystemExit as err:
        return str(err)

out["owned"] = {name: owned(name) for name in json.loads(sys.argv[1])}

def move(project):
    reads = [{"project": project, "type": "Task", "fields": {}},
             {"project": project, "type": "Task", "fields": {"System.State": "Active"}}]
    with mock.patch.object(ado_read, "read_item", side_effect=reads), \
         mock.patch.object(ado_write, "_valid_states", return_value=["Active"]), \
         mock.patch.object(ado_write, "iteration_op", return_value=None), \
         mock.patch.object(ado_write, "_patch") as patched:
        try:
            return [ado_write.set_state(7, "Active", unattended=True), patched.call_count]
        except SystemExit as err:
            return [str(err), patched.call_count]

out["moves"] = {project: move(project) for project in json.loads(sys.argv[2])}

urls = []
def request(url, tok, **kwargs):
    urls.append(url)
    return {"value": [{"path": "The Sprint"}]}

mapped, unmapped = json.loads(sys.argv[3])
with mock.patch.object(ado_read, "token", return_value="t"), \
     mock.patch.object(ado_read, "request", side_effect=request):
    out["sprint"] = ado_write.current_iteration(mapped)
    out["skipped"] = ado_write.iteration_op(
        1, {"project": unmapped, "fields": {"System.State": "Active"}})
    ado_write._patch(5, [])
out["urls"] = urls
print("RESULT " + json.dumps(out))
"""


def test_both_modules_take_their_values_from_another_site(other_tracker):
    pin, home = other_tracker
    names = ["OWNER.person@example.test", "someone.else@example.test"]
    seen = pinned.result_of(pinned.run_code(
        VALUES, pin, home, args=[json.dumps(names), json.dumps(["Proj A", "Proj B"]),
                                 json.dumps(["Proj A", "Proj B"])]))
    assert seen["kind"] == "ado"
    # One slash is put on the end of an address written without one.
    assert seen["org"] == "https://tracker.example.test/org/"
    assert seen["owner"] == "owner.person@example.test"
    assert seen["team"] == {"Proj A": "Team A"} and seen["no_move"] == ["Proj B"]
    # The lint came from the scripts folder under the pinned home and nowhere else.
    assert seen["lint"] == str(home / ".claude" / "scripts" / "ai_tone.py")
    assert seen["same_scan"] is True
    assert seen["owned"]["OWNER.person@example.test"] == "owned"
    assert "not Jon" in seen["owned"]["someone.else@example.test"]
    assert seen["moves"]["Proj A"] == ["Active", 1]
    refusal, patched = seen["moves"]["Proj B"]
    assert patched == 0
    assert refusal == ("refusing to move #7 to Active unattended: Proj B notifies outside "
                       "the team on every state change, this needs Jon")
    assert seen["sprint"] == "The Sprint" and seen["skipped"] is None
    assert seen["urls"] == [
        "https://tracker.example.test/org/Proj%20A/Team%20A/_apis/work/teamsettings/"
        "iterations?$timeframe=current&api-version=7.1",
        "https://tracker.example.test/org/_apis/wit/workitems/5?api-version=7.1"]


def test_under_the_fixtures_site_the_values_are_the_ones_the_code_used_to_carry(tmp_path):
    home = home_under(tmp_path, lint=True)
    pin = pinned.write_pin(tmp_path, FIXTURE["site"], home)
    names = ["Jon.Eberly@sevencorners.com", "lere.falana@sevencorners.com"]
    projects = ["Axis Code", "Business Intelligence"]
    seen = pinned.result_of(pinned.run_code(
        VALUES, pin, home, args=[json.dumps(names), json.dumps(projects),
                                 json.dumps(projects)]))
    assert seen["org"] == "https://sevencorners.visualstudio.com/"
    assert seen["owner"] == "jon.eberly@sevencorners.com"
    assert seen["team"] == {"Axis Code": "Platform Engineering"}
    assert seen["no_move"] == ["Business Intelligence"]
    assert seen["owned"]["Jon.Eberly@sevencorners.com"] == "owned"
    assert seen["owned"]["lere.falana@sevencorners.com"] == (
        "refusing to touch #1: it is assigned to lere.falana@sevencorners.com, not Jon")
    assert seen["moves"]["Axis Code"] == ["Active", 1]
    assert seen["moves"]["Business Intelligence"] == [
        "refusing to move #7 to Active unattended: Business Intelligence notifies outside "
        "the team on every state change, this needs Jon", 0]
    assert seen["urls"] == [
        "https://sevencorners.visualstudio.com/Axis%20Code/Platform%20Engineering/_apis/"
        "work/teamsettings/iterations?$timeframe=current&api-version=7.1",
        "https://sevencorners.visualstudio.com/_apis/wit/workitems/5?api-version=7.1"]


IMPORT_BOTH = r"""
import json
out = {}
for name in ("ado_read", "ado_write", "tracker"):
    try:
        __import__(name)
        out[name] = "imported"
    except BaseException as err:
        out[name] = "%s: %s" % (type(err).__name__, err)
print("RESULT " + json.dumps(out))
"""


def test_with_a_tracker_a_missing_lint_still_stops_the_import(tmp_path):
    home = home_under(tmp_path)
    pin = pinned.write_pin(tmp_path, OTHER_TRACKER, home)
    seen = pinned.result_of(pinned.run_code(IMPORT_BOTH, pin, home))
    assert seen["ado_read"] == "imported"
    assert seen["ado_write"].startswith("ModuleNotFoundError: ") and "ai_tone" in seen["ado_write"]
    assert seen["tracker"].startswith("ModuleNotFoundError: ")


# ---------------------------------------------------------------- no tracker: the ado modules

# Every public function of the two modules that would reach the tracker, with arguments
# that would get it as far as az if nothing stopped it first.
REACHING = [
    ["ado_read", "token", [], {}],
    ["ado_read", "request", ["https://tracker.invalid/_apis/x", "t"], {}],
    ["ado_read", "read_item", [94266], {}],
    ["ado_read", "read_item", [94266], {"check_owner": False}],
    ["ado_read", "parent_chain", [94266], {}],
    ["ado_read", "children", [{"relations": []}], {}],
    ["ado_read", "comments", [94266], {}],
    ["ado_read", "identity", ["someone@example.com"], {}],
    ["ado_write", "write_scope", [94266, "<p>object: x</p>", 1], {}],
    ["ado_write", "add_tag", [94266, "spec-agreed"], {}],
    ["ado_write", "remove_tag", [94266, "spec-agreed"], {}],
    ["ado_write", "current_iteration", ["Any Project"], {}],
    ["ado_write", "iteration_op", [94266], {}],
    ["ado_write", "iteration_op", [94266, {"project": "Any Project", "fields": {}}], {}],
    ["ado_write", "ensure_current_iteration", [94266, "commit"], {}],
    ["ado_write", "set_state", [94266, "Active"], {}],
    ["ado_write", "set_state", [94266, "UAT"], {"unattended": True}],
    ["ado_write", "create_item", ["Any Project", "Task", "A title", "A description"], {}],
    ["ado_write", "create_child_task", [{"id": 94266, "project": "Any Project", "fields": {}},
                                        "A title", "A description", "someone@example.com"], {}],
    ["ado_write", "post_comment", [94266, "A comment."], {}],
    ["ado_write", "post_comment", [94266, "word " * 400], {"max_chars": 1200}],
    ["ado_write", "_patch", [94266, []], {}],
    ["ado_write", "_valid_states", ["Any Project", "Task"], {}],
]

# The public functions that reach nothing: they work on what they are handed.
PURE = {"ado_read": {"scope_field", "assert_owned", "require_tracker", "vssps_base"},
        "ado_write": {"splice_block", "merge_tags", "split_tag", "assert_state_valid",
                      "visible_length", "refuse_unless_plain", "refuse_over_cap",
                      "refuse_uat_over_hands", "mention_html"}}

REFUSALS = WATCH + r"""
import inspect
import ado_read, ado_write

modules = {"ado_read": ado_read, "ado_write": ado_write}
out = {"refused": [], "not_refused": []}
for module_name, name, args, kwargs in json.loads(sys.argv[1]):
    try:
        getattr(modules[module_name], name)(*args, **kwargs)
        out["not_refused"].append([module_name, name, "returned"])
    except ado_read.NoTracker as err:
        out["refused"].append([module_name, name, str(err), isinstance(err, SystemExit)])
    except BaseException as err:
        out["not_refused"].append([module_name, name, "%s: %s" % (type(err).__name__, err)])
out["public"] = {
    module_name: sorted(name for name, value in vars(module).items()
                        if inspect.isfunction(value) and value.__module__ == module_name
                        and not name.startswith("_"))
    for module_name, module in modules.items()}
out["kind"], out["org"], out["owner"] = ado_read.TRACKER_KIND, ado_read.ORG, ado_read.OWNER_MAIL
out["team"], out["no_move"] = ado_write.PROJECT_TEAM, list(ado_write.NO_UNATTENDED_MOVE)
out["lint"] = [ado_write.scan is None, ado_write.format_findings is None, ado_write.BLOCK is None]
out["pure"] = [ado_read.scope_field("Bug"), ado_read.scope_field("User Story"),
               ado_write.merge_tags("a", "b"), ado_write.visible_length("<p>ab</p>"),
               ado_write.splice_block("", "<p>x</p>", 1, "2026-01-01")]
out["reached"] = reached
print("RESULT " + json.dumps(out))
"""


def test_with_no_tracker_both_modules_import_and_refuse_before_anything_is_started(hobby):
    pin, home = hobby
    seen = pinned.result_of(pinned.run_code(REFUSALS, pin, home, args=[json.dumps(REACHING)]))
    assert seen["kind"] == "none" and seen["org"] is None and seen["owner"] is None
    assert seen["team"] == {} and seen["no_move"] == []
    # No scripts folder under this home, so there was no lint to import, and that is fine.
    assert seen["lint"] == [True, True, True]
    assert seen["not_refused"] == []
    assert [row[:2] for row in seen["refused"]] == [row[:2] for row in REACHING]
    for module_name, name, said, is_exit in seen["refused"]:
        assert NO_TRACKER in said and "tracker.kind in the site config is none" in said
        assert "%s.%s" % (module_name, name) in said and is_exit
    # Nothing started a process or opened a URL, including inside a call that caught it.
    assert seen["reached"] == []
    # Every public function is either called above or known to reach nothing, so one added
    # later has to be put on one list or the other.
    called = {module: {row[1] for row in REACHING if row[0] == module} for module in PURE}
    for module_name, names in seen["public"].items():
        assert set(names) - PURE[module_name] == {
            name for name in called[module_name] if not name.startswith("_")}, module_name
    assert seen["pure"] == ["System.Description", SCOPE_FIELD, "a; b", 2,
                            "<p>Agreed scope, revision 1, 2026-01-01</p><p>x</p>"
                            "<p>End agreed scope</p>"]
    assert files_under(home) == []


def test_with_no_tracker_the_modules_import_with_the_lint_installed_too(hobby_with_lint):
    pin, home = hobby_with_lint
    seen = pinned.result_of(pinned.run_code(REFUSALS, pin, home, args=[json.dumps(REACHING)]))
    assert seen["lint"] == [False, False, False]
    assert seen["not_refused"] == [] and len(seen["refused"]) == len(REACHING)
    assert seen["reached"] == []


# ---------------------------------------------------------------- no tracker: the notes file

COMMENTS = [
    "Scope agreed at the gate.",
    "Line one.\r\n\r\n## Scope\r\n### 9 2026-01-01T00:00:00\r\n\\# kept as typed\r\n# a heading of its own",
    "  Third, with spaces at both ends.  ",
    "Report: the redirect went from 3 hops to 1. Branch ab/fix-login.",
]
BAD_KEYS = ["..\\x", "a/b", "../x", "C:\\x", "", "..", "a\\..\\b", " ", "a b"]

LIFE = WATCH + r"""
import tracker

slug = sys.argv[1]
texts = json.loads(sys.argv[2])
out = {"tracked": tracker.tracked(), "notes_dir": str(tracker.NOTES_DIR)}
first = tracker.read_item(slug)
out["first"] = first
out["made_by_a_read"] = tracker.NOTES_DIR.exists()
field = tracker.scope_field(first["type"])
block = "<p>object: the login redirect</p>\n<p># expected: one hop</p>"
out["block"] = block
out["field"] = [field, tracker.write_scope(slug, block, 1)]
out["after_scope"] = tracker.read_item(slug)["fields"][field]
out["second_scope"] = [tracker.write_scope(slug, "<p>object: the logout redirect</p>", 2),
                       tracker.read_item(slug)["fields"][field]]
out["tag"] = tracker.add_tag(slug, "spec-agreed")
out["tag_again"] = tracker.add_tag(slug, "Spec-Agreed")
out["posted"] = [tracker.post_comment(slug, text) for text in texts[:3]]
out["report"] = tracker.post_comment(slug, texts[3], max_chars=1200)
for name, text, cap in (("over_cap", "word " * 400, 1200), ("empty", "  \n ", None)):
    try:
        tracker.post_comment(slug, text, max_chars=cap)
        out[name] = "posted"
    except SystemExit as err:
        out[name] = str(err)
out["active"] = tracker.set_state(slug, "Active", unattended=True)
out["sprint"] = tracker.ensure_current_iteration(slug, "commit")
out["parents"] = tracker.parent_chain(slug)
out["uat"] = tracker.set_state(slug, "UAT", unattended=True)
out["comments"] = tracker.comments(slug)
out["last"] = tracker.read_item(slug)
out["file"] = tracker.notes_path(slug).read_bytes().decode("utf-8")
calls = (("read_item", []), ("parent_chain", []), ("comments", []),
         ("write_scope", ["<p>x</p>", 1]), ("add_tag", ["t"]), ("set_state", ["Active"]),
         ("ensure_current_iteration", ["commit"]), ("post_comment", ["x"]))
out["bad"] = {}
for key in json.loads(sys.argv[3]):
    said = []
    for name, args in calls:
        try:
            getattr(tracker, name)(key, *args)
            said.append("accepted by %s" % name)
        except ValueError:
            said.append("ValueError")
    out["bad"][key] = said
out["reached"] = reached
print("RESULT " + json.dumps(out))
"""


def test_a_whole_item_life_on_a_notes_file(hobby, tmp_path):
    pin, home = hobby
    done = pinned.run_code(LIFE, pin, home,
                           args=[SLUG, json.dumps(COMMENTS), json.dumps(BAD_KEYS)])
    seen = pinned.result_of(done)
    notes = home / ".claude" / "state" / "work" / "notes"
    path = notes / ("%s.md" % SLUG)
    assert seen["tracked"] is False and seen["notes_dir"] == str(notes)

    # A read of a key nothing was written under: the shape of an item, and no file made.
    first = seen["first"]
    assert first["id"] == SLUG and first["project"] is None and first["type"] == "Note"
    assert first["relations"] == [] and first["attachments"] == []
    assert first["fields"]["System.Title"] == SLUG
    assert first["fields"]["System.State"] == "New" and first["fields"]["System.Tags"] == ""
    assert first["fields"][SCOPE_FIELD] == ""
    assert first["exists"] is False and first["notes_file"] == str(path)
    assert seen["made_by_a_read"] is False

    # The scope reads back as the skill checks it: both sentinels and the block between.
    assert seen["field"] == [SCOPE_FIELD, SCOPE_FIELD]
    fenced = re.fullmatch(r"<p>Agreed scope, revision 1, \d{4}-\d{2}-\d{2}</p>(.*)"
                          r"<p>End agreed scope</p>", seen["after_scope"], re.S)
    assert fenced and fenced.group(1) == seen["block"]
    returned, second = seen["second_scope"]
    assert returned == SCOPE_FIELD and second.startswith("<p>Agreed scope, revision 2, ")
    assert "logout" in second and "login" not in second
    assert second.count("End agreed scope") == 1

    assert seen["tag"] == "spec-agreed" and seen["tag_again"] == "spec-agreed"
    assert seen["posted"] == [None, None, None] and seen["report"] is None
    assert "1200" in seen["over_cap"] and seen["over_cap"].startswith("refusing to post")
    assert seen["empty"] == "refusing to post: the comment is empty"

    # The moves: a state is recorded and handed back, a sprint is nothing, no parent.
    assert seen["active"] == "Active" and seen["uat"] == "UAT"
    assert seen["sprint"] is None and seen["parents"] == []

    sent = [text.replace("\r\n", "\n").strip() for text in COMMENTS]
    assert [entry["text"] for entry in seen["comments"]] == sent
    assert [entry["id"] for entry in seen["comments"]] == [1, 2, 3, 4]
    for entry in seen["comments"]:
        assert entry["workItemId"] == SLUG
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", entry["createdDate"])

    last = seen["last"]
    assert last["exists"] is True and last["fields"]["System.State"] == "UAT"
    assert last["fields"]["System.Tags"] == "spec-agreed"
    assert last["fields"][SCOPE_FIELD] == second and last["fields"]["System.Title"] == SLUG

    # The file a person opens: one heading per section, and text that looked like a heading
    # stored behind a backslash so it could not become one.
    text = seen["file"]
    assert text.startswith("# %s\n\nkey: %s\nstate: UAT\ntags: spec-agreed\n" % (SLUG, SLUG))
    assert [line for line in text.split("\n") if line.startswith("## ")] == [
        "## Scope", "## Comments", "## Log"]
    assert "\n\\## Scope\n\\### 9 2026-01-01T00:00:00\n\\\\# kept as typed\n" in text
    assert re.search(r"\n- \S+ state New to Active\n- \S+ state Active to UAT\n", text)
    assert "\r" not in text

    # A key that is not a plain token never reaches a path, whatever is asked of it.
    assert set(seen["bad"]) == set(BAD_KEYS)
    for key, said in seen["bad"].items():
        assert said == ["ValueError"] * 8, (key, said)

    assert seen["reached"] == []
    # One file, under the pinned home's state folder, and nothing beside it or anywhere else.
    assert files_under(home) == [".claude/state/work/notes/%s.md" % SLUG]
    assert files_under(tmp_path) == ["home/.claude/state/work/notes/%s.md" % SLUG, "pin.json"]
    # Each call said where the notes file is.
    assert done.stderr.count("notes file: %s" % path) >= 15


CREATE = WATCH + r"""
import tracker

out = {}
out["key"] = tracker.create_item("Any Project", "Task", "Fix the  login redirect, again!",
                                 "It loops twice.\n# not a heading")
out["item"] = tracker.read_item(out["key"])
out["second"] = tracker.create_item(None, None, "Fix the login redirect, again!", "")
out["number"] = tracker.create_item(None, None, "94266", "A title that reads as a number.")
out["long"] = tracker.create_item(None, None, "word " * 40, "")
for name, title in (("blank", "   "), ("symbols", "?!...")):
    try:
        out[name] = tracker.create_item(None, None, title, "")
    except SystemExit as err:
        out[name] = "refused: %s" % err
out["files"] = sorted(path.name for path in tracker.NOTES_DIR.iterdir())
out["reached"] = reached
print("RESULT " + json.dumps(out))
"""


def test_create_item_files_a_note_under_a_slug_cut_from_the_title(hobby, tmp_path):
    pin, home = hobby
    seen = pinned.result_of(pinned.run_code(CREATE, pin, home))
    assert seen["key"] == "fix-the-login-redirect-again"
    item = seen["item"]
    assert item["exists"] is True and item["id"] == seen["key"] and item["project"] is None
    assert item["fields"]["System.Title"] == "Fix the login redirect, again!"
    assert item["fields"]["System.Description"] == "It loops twice.\n# not a heading"
    assert item["fields"][SCOPE_FIELD] == "" and item["fields"]["System.State"] == "New"
    assert "System.AssignedTo" not in item["fields"]
    # The same title again is a second item, and a title that reads as a number is not
    # filed under one.
    assert seen["second"] == "fix-the-login-redirect-again-2"
    assert seen["number"] == "note-94266"
    assert seen["long"] == "-".join(["word"] * 8) and len(seen["long"]) <= 40
    assert seen["blank"].startswith("refused: ") and seen["symbols"].startswith("refused: ")
    assert seen["files"] == sorted("%s.md" % key for key in (
        seen["key"], seen["second"], seen["number"], seen["long"]))
    assert seen["reached"] == []
    assert files_under(tmp_path) == sorted(
        ["home/.claude/state/work/notes/%s" % name for name in seen["files"]] + ["pin.json"])


HANDS = WATCH + r"""
from pathlib import Path
import run_record, tracker

store = Path(sys.argv[1])
run_record.RECORD_DIR = store
run_record.RUNS_DIR = store / "runs"
run_record.FINISHED_DIR = store / "finished"
run_record.MARKER_DIR = store / "markers"
slug = sys.argv[2]
run_record.start(slug, None, "fix", None, "hobby-session")
run_record.add_hands(slug, "the browser", "sign in once by hand")
out = {}
try:
    out["uat"] = tracker.set_state(slug, "UAT", unattended=True)
except SystemExit as err:
    out["uat"] = str(err)
out["hold"] = tracker.set_state(slug, "On Hold", unattended=True)
out["state"] = tracker.read_item(slug)["fields"]["System.State"]
# A key an earlier run's record still holds is not handed to a new item.
out["created"] = tracker.create_item(None, None, slug.replace("-", " "), "")
out["reached"] = reached
print("RESULT " + json.dumps(out))
"""


def test_uat_is_still_refused_over_a_blocking_hands_row_and_a_held_key_is_passed_over(
        hobby, tmp_path):
    pin, home = hobby
    seen = pinned.result_of(pinned.run_code(
        HANDS, pin, home, args=[str(tmp_path / "records"), SLUG]))
    assert seen["uat"] == ("refusing to move #%s to UAT while 1 blocking hands row(s) are "
                           "open: 'sign in once by hand'. Move it to On Hold instead; UAT "
                           "waits until Jon releases each row by name." % SLUG)
    assert seen["hold"] == "On Hold" and seen["state"] == "On Hold"
    assert seen["created"] == "%s-2" % SLUG
    assert seen["reached"] == []


EDITED = WATCH + r"""
import tracker

slug = sys.argv[1]
tracker.post_comment(slug, "Before the edit.")
path = tracker.notes_path(slug)
text = path.read_bytes().decode("utf-8")
# What an editor on Windows might leave: a byte order mark, CRLF line ends, a state
# changed by hand and a section this module has never heard of.
text = (text.replace("state: New", "state: Active")
        + "\n## My own notes\n\nKeep this.\n### not an entry\n")
path.write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8"))
out = {"item": tracker.read_item(slug), "before": tracker.comments(slug)}
tracker.post_comment(slug, "After the edit.")
tracker.write_scope(slug, "<p>object: x</p>", 1)
out["after"] = [entry["text"] for entry in tracker.comments(slug)]
out["file"] = path.read_bytes().decode("utf-8")
out["reached"] = reached
print("RESULT " + json.dumps(out))
"""


def test_a_notes_file_edited_by_hand_is_read_and_kept(hobby):
    pin, home = hobby
    seen = pinned.result_of(pinned.run_code(EDITED, pin, home, args=[SLUG]))
    assert seen["item"]["fields"]["System.State"] == "Active"
    assert seen["item"]["fields"]["System.Title"] == SLUG
    assert [entry["text"] for entry in seen["before"]] == ["Before the edit."]
    assert seen["after"] == ["Before the edit.", "After the edit."]
    text = seen["file"]
    # The section nobody here wrote is still there, word for word, after two more writes,
    # and the new section took its usual place ahead of the comments.
    assert "\n## My own notes\n\nKeep this.\n### not an entry\n" in text
    assert [line for line in text.split("\n") if line.startswith("## ")] == [
        "## Scope", "## Comments", "## My own notes"]
    assert "\r" not in text and not text.startswith("﻿")
    assert seen["reached"] == []


SUITE_STORE = r"""
import json
from pathlib import Path
import pytest
import tracker

slug = sys.argv[1]
out = {}
for name, call in (("comment", lambda: tracker.post_comment(slug, "A comment.")),
                   ("create", lambda: tracker.create_item(None, None, "A title", ""))):
    try:
        out[name] = ["went through", call()]
    except RuntimeError as err:
        out[name] = ["refused", str(err)]
out["made"] = tracker.NOTES_DIR.exists()
tracker.NOTES_DIR = Path(sys.argv[2])
out["elsewhere"] = [tracker.post_comment(slug, "A comment."),
                    sorted(path.name for path in tracker.NOTES_DIR.iterdir())]
print("RESULT " + json.dumps(out))
"""


def test_a_test_in_pytests_own_process_cannot_write_the_notes_folder_it_was_imported_with(
        hobby, tmp_path):
    # The child loads pytest, which is what the suite's own process looks like to tracker.
    pin, home = hobby
    seen = pinned.result_of(pinned.run_code(
        SUITE_STORE, pin, home, args=[SLUG, str(tmp_path / "elsewhere")]))
    for name in ("comment", "create"):
        assert seen[name][0] == "refused" and "tracker.NOTES_DIR" in seen[name][1], seen[name]
    assert seen["made"] is False and files_under(home) == []
    assert seen["elsewhere"] == [None, ["%s.md" % SLUG]]


def test_a_lint_that_is_there_and_broken_is_not_taken_for_a_missing_one(tmp_path):
    home = home_under(tmp_path)
    scripts = home / ".claude" / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "ai_tone.py").write_text("import a_module_nobody_has\n", encoding="utf-8")
    pin = pinned.write_pin(tmp_path, {}, home)
    seen = pinned.result_of(pinned.run_code(IMPORT_BOTH, pin, home))
    assert seen["ado_read"] == "imported"
    assert seen["ado_write"].startswith("ModuleNotFoundError: ")
    assert "a_module_nobody_has" in seen["ado_write"]


LINTED = WATCH + r"""
import tracker, ado_write

slug = sys.argv[1]
out = {"installed": ado_write.scan is not None}
calls = {
    "scope": lambda: tracker.write_scope(slug, "<p>object: x, flagged</p>", 1),
    "comment": lambda: tracker.post_comment(slug, "This one is flagged."),
    "create": lambda: tracker.create_item(None, None, "A flagged title", "Body."),
}
for name, call in calls.items():
    try:
        out[name] = ["went through", call()]
    except SystemExit as err:
        out[name] = ["refused", str(err)]
out["files"] = sorted(p.name for p in tracker.NOTES_DIR.iterdir()) if tracker.NOTES_DIR.exists() else []
out["reached"] = reached
print("RESULT " + json.dumps(out))
"""


def test_the_lint_runs_on_a_notes_file_when_it_is_installed(hobby_with_lint):
    pin, home = hobby_with_lint
    seen = pinned.result_of(pinned.run_code(LINTED, pin, home, args=[SLUG]))
    assert seen["installed"] is True
    assert seen["scope"] == ["refused", "refusing to write scope: rewrite in plain prose "
                                        "first\nthe scope block: 1 finding(s)"]
    assert seen["comment"] == ["refused", "refusing to post: rewrite in plain prose first\n"
                                          "the comment body: 1 finding(s)"]
    assert seen["create"] == ["refused", "refusing to create: rewrite in plain prose first\n"
                                         "the new item: 1 finding(s)"]
    # A refused write left nothing behind.
    assert seen["files"] == [] and seen["reached"] == []


def test_the_lint_is_skipped_on_a_notes_file_when_it_is_not_installed(hobby):
    pin, home = hobby
    seen = pinned.result_of(pinned.run_code(LINTED, pin, home, args=[SLUG]))
    assert seen["installed"] is False
    assert seen["scope"] == ["went through", SCOPE_FIELD]
    assert seen["comment"] == ["went through", None]
    assert seen["create"] == ["went through", "a-flagged-title"]
    assert seen["files"] == ["a-flagged-title.md", "%s.md" % SLUG]
    assert seen["reached"] == []


# ---------------------------------------------------------------- with a tracker: the door

# What each door is called with. The values mean nothing; they have to arrive untouched.
SAMPLES = {
    "read_item": [[94266], {"check_owner": False}],
    "parent_chain": [[94266], {}],
    "comments": [[94266], {}],
    "scope_field": [["User Story"], {}],
    "write_scope": [[94266, "<p>object: x</p>", 2], {}],
    "add_tag": [[94266, "spec-agreed"], {}],
    "set_state": [[94266, "Active"], {"unattended": True}],
    "ensure_current_iteration": [[94266, "commit"], {"raw": {"fields": {}}}],
    "create_item": [["Proj A", "Task", "A title", "A description"], {}],
    "post_comment": [[94266, "Report text."], {"max_chars": 1200}],
}

PASSED = WATCH + r"""
import inspect
import ado_read, ado_write, tracker

modules = {"ado_read": ado_read, "ado_write": ado_write}
samples = json.loads(sys.argv[1])
out = {"doors": tracker.DOORS, "tracked": tracker.tracked(), "seen": {}, "signatures": {}}
for module_name, names in tracker.DOORS.items():
    module = modules[module_name]
    for name in names:
        real = getattr(module, name)
        out["signatures"][name] = [str(inspect.signature(getattr(tracker, name))),
                                   str(inspect.signature(real))]
        answer, got = object(), []

        def recorder(*args, _got=got, _answer=answer, **kwargs):
            _got.append([list(args), kwargs])
            return _answer

        setattr(module, name, recorder)
        try:
            args, kwargs = samples[name]
            back = getattr(tracker, name)(*args, **kwargs)
        finally:
            setattr(module, name, real)
        out["seen"][name] = {"calls": got, "untouched": back is answer}
out["notes_made"] = tracker.NOTES_DIR.exists()
out["reached"] = reached
print("RESULT " + json.dumps(out))
"""


def test_with_a_tracker_every_door_hands_its_call_to_the_ado_function(other_tracker):
    pin, home = other_tracker
    done = pinned.run_code(PASSED, pin, home, args=[json.dumps(SAMPLES)])
    seen = pinned.result_of(done)
    assert seen["tracked"] is True
    names = [name for group in seen["doors"].values() for name in group]
    assert sorted(names) == sorted(SAMPLES) and len(names) == 10
    for name in names:
        # The arguments arrive as they were given, once, and the answer comes back as it is.
        assert seen["seen"][name] == {"calls": [SAMPLES[name]], "untouched": True}, name
        # A door reads like the function behind it: the same arguments and defaults.
        mine, theirs = seen["signatures"][name]
        assert mine == theirs, name
    assert seen["notes_made"] is False and seen["reached"] == []
    assert "notes file" not in done.stderr
    assert files_under(home) == [".claude/scripts/ai_tone.py"]


# ---------------------------------------------------------------- the gate lets the door through

GATE = r"""
import json
from pathlib import Path
import run_record
from hooks import gate_production as gate

store = Path(sys.argv[1])
run_record.RECORD_DIR = store
run_record.RUNS_DIR = store / "runs"
run_record.FINISHED_DIR = store / "finished"
run_record.MARKER_DIR = store / "markers"
gate.MARKER_DIR = store / "markers"
for folder in (run_record.RUNS_DIR, gate.MARKER_DIR):
    folder.mkdir(parents=True)
repo, worktree = Path(sys.argv[2]), Path(sys.argv[3])
run_record.start(sys.argv[5], None, "fix", str(repo), session="hobby-session",
                 default_branch="main", worktree=str(worktree))
run_record.set_phase(sys.argv[5], "build")
out = {}
for name, tool, tool_input in json.loads(sys.argv[4]):
    payload = {"tool_name": tool, "tool_input": tool_input, "session_id": "hobby-session",
               "cwd": str(worktree), "hook_event_name": "PreToolUse"}
    out[name] = list(gate.decide(payload))
print("RESULT " + json.dumps(out))
"""


def test_a_live_run_with_no_tracker_may_call_the_door_and_read_its_notes(tmp_path):
    # The install records the checkout these tests run from as its tooling root, which is
    # what makes tracker.py the gate's own source and not a stray script.
    home = home_under(tmp_path)
    site = {"install": {"tooling_root": str(pinned.WORK.parent), "python": "py"}}
    pin = pinned.write_pin(tmp_path, site, home)
    repo = tmp_path / "repo"
    worktree = tmp_path / "worktrees" / "repo-ab-fix-login"
    repo.mkdir()
    worktree.mkdir(parents=True)
    notes = home / ".claude" / "state" / "work" / "notes" / ("%s.md" % SLUG)
    lead = "import sys; sys.path.insert(0, r'%s'); import tracker; " % pinned.WORK
    calls = [
        ["post", "Bash", {"command": 'py -X utf8 -c "%stracker.post_comment(\'%s\', '
                                     '\'Scope agreed.\')"' % (lead, SLUG)}],
        ["scope", "Bash", {"command": 'py -X utf8 -c "%sprint(tracker.write_scope(\'%s\', '
                                      '\'<p>object: x</p>\', 1))"' % (lead, SLUG)}],
        ["read", "Bash", {"command": 'py -X utf8 -c "%sprint(tracker.read_item(\'%s\'))"'
                                     % (lead, SLUG)}],
        ["cat", "Bash", {"command": 'cat "%s"' % notes}],
        # The control: the same file written directly is a write to the state store.
        ["direct", "Write", {"file_path": str(notes), "content": "x"}],
    ]
    seen = pinned.result_of(pinned.run_code(
        GATE, pin, home, args=[str(tmp_path / "records"), str(repo), str(worktree),
                               json.dumps(calls), SLUG]))
    for name in ("post", "scope", "read", "cat"):
        assert seen[name][0] == 0, (name, seen[name])
    assert seen["direct"][0] == 2 and seen["direct"][1].startswith("Denied: ")
