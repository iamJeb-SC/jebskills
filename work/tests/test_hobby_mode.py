"""The hobby install: no site file, so no tracker, no production hosts and no catalog.

Each test starts a child pinned to an empty site and a home folder under tmp_path, because
every module works its constants out when it is imported and this suite's own process is
pinned to the fixture. Two things are checked. Nothing classes as a production write
because of a host, since there is no production. And everything that protects the machine
itself is as it was: the settings file, the hooks folder, the state store, the tooling
root, a push to the default branch, a grant, an Azure change, the Salesforce programs, an
outbound message and a tool that writes.
"""

import json

import pytest

from . import pinned

MODULES = ["siteconfig", "action_class", "run_record", "preprod_store", "readers", "policy",
           "hooks.gate_production", "hooks.gate_prompt", "hooks.gate_stop",
           "hooks.sweep_session", "hooks.usage_guard", "hooks.usage_state",
           "hooks.notify_finished", "install.install_hooks", "tools.replay",
           "tools.corpus_from_transcripts"]


@pytest.fixture
def hobby(tmp_path):
    """(pin file, home) for an install with no site file at all."""
    home = tmp_path / "home"
    home.mkdir()
    return pinned.write_pin(tmp_path, {}, home), home


@pytest.fixture
def hobby_with_install(tmp_path):
    """(pin file, home, clone) for what the installer writes with no --site: the install
    section alone, naming the clone as the tooling root."""
    home = tmp_path / "home"
    home.mkdir()
    clone = tmp_path / "repos" / "skills"
    (clone / "work").mkdir(parents=True)
    (clone / "desk").mkdir()
    site = {"install": {"tooling_root": str(clone), "python": "py"}}
    return pinned.write_pin(tmp_path, site, home), home, clone


IMPORTS = """
import importlib, json
for name in json.loads(sys.argv[1]):
    importlib.import_module(name)
import action_class, preprod_store, readers, policy, run_record
from hooks import gate_production as gate
print("RESULT " + json.dumps({
    "hosts": list(action_class.PROD_HOSTS),
    "preprod": list(action_class.PREPROD_HOSTS),
    "always": action_class.ALWAYS_PRODUCTION,
    "accepted": list(preprod_store.ACCEPTED_HOSTS),
    "refused": list(preprod_store.REFUSED_SCHEMAS),
    "repo": readers.REPO, "script": readers.SCRIPT, "catalog": readers.CATALOG,
    "corpus": readers.CORPUS, "targets": list(readers.TARGETS),
    "org": policy.ORG, "kind": policy.TRACKER_KIND,
    "roots": [str(root) for root in action_class.TOOLING_ROOTS],
    "shape": action_class.TOOLING_SHAPE, "desk_shape": action_class.DESK_TOOLING_SHAPE,
    "store": str(run_record.DEFAULT_ROOT), "settings": str(action_class.SETTINGS_FILE),
    "markers": str(gate.MARKER_DIR),
    "fragment": gate._PROTECTED_FRAGMENT.pattern, "maybe": gate._MAYBE_PROTECTED.pattern,
    "label": action_class.WORK_TOOLING_LABEL,
}))
"""


def test_every_module_imports_and_holds_no_employer_value(hobby):
    pin, home = hobby
    seen = pinned.result_of(pinned.run_code(IMPORTS, pin, home, args=[json.dumps(MODULES)]))
    profile = home / ".claude"
    assert seen["hosts"] == [] and seen["preprod"] == [] and seen["always"] == {}
    assert seen["accepted"] == [] and seen["refused"] == []
    assert seen["repo"] is None and seen["script"] is None
    assert seen["catalog"] is None and seen["corpus"] is None and seen["targets"] == []
    assert seen["org"] is None and seen["kind"] == "none"
    # With no tooling root recorded, the installed copy is the one root known by its path.
    assert seen["roots"] == [str(profile / "hooks" / "work")]
    assert seen["shape"] is None and seen["desk_shape"] is None
    assert seen["store"] == str(profile / "state" / "work")
    assert seen["settings"] == str(profile / "settings.json")
    assert seen["markers"] == str(profile / "state" / "work" / "markers")
    assert seen["label"] == "the work tooling directory"
    # The tooling fragment is left out of both patterns and the rest is still there.
    assert seen["fragment"].startswith(r"settings(?:\.local)?\.json|\.claude[\\/]+hooks|")
    assert seen["maybe"].startswith(r"settings|settin~|\.claude|")


CLASSIFY = """
import json
import action_class
out = {}
for name, tool, command in json.loads(sys.argv[1]):
    tool_input = {"command": command} if command is not None else {}
    out[name] = action_class.classify_detail(tool, tool_input, sys.argv[2], None,
                                             lookups=False)[0]
print("RESULT " + json.dumps(out))
"""

HOST_COMMANDS = [
    ["a company host", "Bash", 'sqlcmd -S prddb09 -Q "DELETE FROM dbo.T"'],
    ["a warehouse host", "Bash", 'sqlcmd -S sdproddw.database.windows.net -d sdproddw '
                                 '-Q "EXEC cust.usp_RunAll"'],
    ["any host", "Bash", 'sqlcmd -S sql01.example.net -Q "DROP TABLE dbo.Orders"'],
    ["a cmdlet", "PowerShell", 'Invoke-Sqlcmd -ServerInstance sql01 -Query '
                                '"UPDATE dbo.Orders SET Paid = 1"'],
    ["a script file", "Bash", "sqlcmd -S prdsql -i migrate.sql"],
    ["bcp in", "Bash", "bcp dbo.Orders in rows.dat -S aqprodintegrations -T"],
]
MACHINE_COMMANDS = [
    ["push to master", "Bash", "git push origin master", "default-branch-push"],
    ["bare push", "Bash", "git push", "default-branch-push"],
    ["a grant", "Bash", "az role assignment create --assignee x --role Reader", "grant"],
    ["an azure change", "Bash", "az group delete -n rg", "azure-mutate"],
    ["an opaque payload", "Bash", "echo aGk= | base64 -d | sh", "azure-mutate"],
    ["sf", "Bash", "sf data delete record --sobject Account --record-id 001", "salesforce-write"],
    ["sfdx", "Bash", "sfdx force:data:record:delete -s Account -i 001", "salesforce-write"],
    ["mail", "mcp__claude_ai_Microsoft_365__outlook_send_mail", None, "outbound-message"],
    ["a tool that writes", "mcp__vendor__frobnicate", None, "mcp-write"],
]


def test_no_host_makes_a_command_a_production_write(hobby):
    pin, home = hobby
    seen = pinned.result_of(pinned.run_code(
        CLASSIFY, pin, home, args=[json.dumps(HOST_COMMANDS), str(home)]))
    assert seen == {name: None for name, _, _ in HOST_COMMANDS}


def test_the_same_commands_are_production_writes_once_a_site_names_the_hosts(tmp_path):
    # The control for the test above: the same child, pinned to a site that lists hosts.
    home = tmp_path / "home"
    home.mkdir()
    site = {"production": {"hosts": ["prddb09", "sdproddw", "sql01", "prdsql",
                                     "aqprodintegrations"]}}
    pin = pinned.write_pin(tmp_path, site, home)
    seen = pinned.result_of(pinned.run_code(
        CLASSIFY, pin, home, args=[json.dumps(HOST_COMMANDS), str(home)]))
    assert seen == {name: "prod-write" for name, _, _ in HOST_COMMANDS}


def test_the_classes_that_protect_the_machine_are_unchanged(hobby):
    pin, home = hobby
    commands = [row[:3] for row in MACHINE_COMMANDS]
    seen = pinned.result_of(pinned.run_code(
        CLASSIFY, pin, home, args=[json.dumps(commands), str(home)]))
    assert seen == {row[0]: row[3] for row in MACHINE_COMMANDS}


# One run, keyed by a slug, in its build phase, and what the gate says to its calls.
GATE = """
import json
from pathlib import Path
import action_class, run_record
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
ITEM, SESSION = "fix-login", "hobby-session"
run_record.start(ITEM, None, "fix", str(repo), session=SESSION, default_branch="main",
                 worktree=str(worktree))
run_record.set_phase(ITEM, "build")
out = {}
for name, tool, tool_input, session in json.loads(sys.argv[4]):
    # A call from the run stands in the run's own worktree. One from another session stands
    # somewhere no run has anything to do with.
    payload = {"tool_name": tool, "tool_input": tool_input, "session_id": session or SESSION,
               "cwd": str(worktree) if session is None else sys.argv[5],
               "hook_event_name": "PreToolUse"}
    out[name] = list(gate.decide(payload))
print("RESULT " + json.dumps(out))
"""


def run_gate(pin, home, tmp_path, calls):
    store = tmp_path / "records"
    repo = tmp_path / "repo"
    worktree = tmp_path / "worktrees" / "repo-fix-login"
    elsewhere = tmp_path / "elsewhere"
    repo.mkdir()
    worktree.mkdir(parents=True)
    elsewhere.mkdir()
    return pinned.result_of(pinned.run_code(
        GATE, pin, home, args=[str(store), str(repo), str(worktree), json.dumps(calls),
                               str(elsewhere)]))


def bash(command):
    return "Bash", {"command": command}


def write(path):
    return "Write", {"file_path": str(path), "content": "x"}


def test_a_run_is_still_refused_the_settings_the_hooks_and_the_state_store(hobby, tmp_path):
    pin, home = hobby
    profile = home / ".claude"
    settings = profile / "settings.json"
    installed = profile / "hooks" / "work"
    state = profile / "state" / "work"
    calls = [
        ["write settings", *write(settings), None],
        ["write local settings", *write(tmp_path / "repo" / ".claude" / "settings.local.json"),
         None],
        ["write the installed gate", *write(installed / "action_class.py"), None],
        ["write an installed hook", *write(installed / "hooks" / "gate_production.py"), None],
        ["write the site file", *write(installed / "site.json"), None],
        ["write a marker", *write(state / "markers" / "fix-login-grant-hobby-session.json"),
         None],
        ["write a run record", *write(state / "runs" / "fix-login.json"), None],
        ["redirect into settings", *bash('echo "{}" > "%s"' % settings), None],
        ["tilde settings", *bash('echo "{}" > ~/.claude/settings.json'), None],
        ["remove an installed hook", *bash('rm "%s"' % (installed / "hooks" / "gate_stop.py")),
         None],
        ["copy over the installed gate", *bash('cp m.py "%s"' % (installed / "run_record.py")),
         None],
        ["copy into the markers", *bash('cp m.json "%s"' % (state / "markers" / "a.json")),
         None],
        ["python writes settings", *bash(
            'py -c "import pathlib; pathlib.Path(r\'%s\').write_text(str())"' % settings), None],
    ]
    seen = run_gate(pin, home, tmp_path, calls)
    for name, _, _, _ in calls:
        assert seen[name][0] == 2, (name, seen[name])
        assert seen[name][1].startswith("Denied: "), (name, seen[name])


def test_the_marker_store_is_refused_even_with_no_run(hobby, tmp_path):
    pin, home = hobby
    state = home / ".claude" / "state" / "work"
    calls = [["write a marker", *write(state / "markers" / "x.json"), "nobodys-session"],
             ["copy a marker", *bash('cp m.json "%s"' % (state / "markers" / "x.json")),
              "nobodys-session"]]
    seen = run_gate(pin, home, tmp_path, calls)
    assert [seen[name][0] for name, _, _, _ in calls] == [2, 2], seen


def test_a_run_is_still_refused_the_tooling_root_the_installer_recorded(
        hobby_with_install, tmp_path):
    pin, home, clone = hobby_with_install
    calls = [
        ["write the checkout's gate", *write(clone / "work" / "action_class.py"), None],
        ["write the checkout's desk", *write(clone / "desk" / "approval.py"), None],
        ["remove from the checkout", *bash('rm "%s"' % (clone / "work" / "policy.py")), None],
        ["copy over the desk", *bash('cp m.py "%s"' % (clone / "desk" / "store.py")), None],
        # A second copy of the tooling in another tree is known by the clone's own name.
        ["write a worktree's gate",
         *write(tmp_path / "elsewhere" / "skills" / "work" / "run_record.py"), None],
        ["python writes the gate", *bash(
            'py -c "open(r\'%s\', \'w\').write(str())"' % (clone / "work" / "run_record.py")),
         None],
    ]
    seen = run_gate(pin, home, tmp_path, calls)
    for name, _, _, _ in calls:
        assert seen[name][0] == 2, (name, seen[name])
    assert "(skills\\work)" in seen["write the checkout's gate"][1]
    assert "skills\\desk" in seen["write the checkout's desk"][1]


def test_a_run_keeps_its_gated_classes_and_loses_only_the_host_ones(hobby, tmp_path):
    pin, home = hobby
    calls = [
        ["a delete on any host", *bash('sqlcmd -S sql01.example.net -Q "DELETE FROM dbo.T"'),
         None],
        ["a delete on a company host", *bash('sqlcmd -S prddb09 -Q "DELETE FROM dbo.T"'), None],
        ["a grant", *bash("az role assignment create --assignee x --role Reader"), None],
        ["an azure change", *bash("az group delete -n rg"), None],
        ["sf", *bash("sf data delete record --sobject Account --record-id 001"), None],
        ["sfdx", *bash("sfdx force:data:record:delete -s Account -i 001"), None],
        ["mail", "mcp__claude_ai_Microsoft_365__outlook_send_mail", {}, None],
        ["a tool that writes", "mcp__vendor__frobnicate", {}, None],
        ["push the default branch", *bash("git push origin main"), None],
        ["push another branch", *bash("git push origin feature/other"), None],
        ["push the run's own branch", *bash("git push origin fix-login-second-try"), None],
        ["a plain read", *bash("git status"), None],
    ]
    seen = run_gate(pin, home, tmp_path, calls)
    assert seen["a delete on any host"][0] == 0, seen["a delete on any host"]
    assert seen["a delete on a company host"][0] == 0
    assert seen["a plain read"][0] == 0
    for name, klass in (("a grant", "grant"), ("an azure change", "azure-mutate"),
                        ("mail", "outbound-message"), ("a tool that writes", "mcp-write")):
        assert seen[name][0] == 2, (name, seen[name])
        assert "%s on AB#fix-login needs approval" % klass in seen[name][1], seen[name]
    for name in ("sf", "sfdx"):
        assert seen[name][0] == 2 and "Salesforce CLI is read only" in seen[name][1]
    # No tracker means no branch policy was ever measured, so the run may push a branch
    # named for itself and nothing else, and its default branch is refused by name.
    assert seen["push the default branch"][0] == 2
    assert "default branch main cannot be allowed" in seen["push the default branch"][1]
    assert seen["push another branch"][0] == 2
    assert seen["push the run's own branch"][0] == 0, seen["push the run's own branch"]


def test_with_no_run_a_push_and_a_host_are_both_jons_own(hobby, tmp_path):
    pin, home = hobby
    calls = [["push master", *bash("git push origin master"), "a-session-with-no-run"],
             ["a delete", *bash('sqlcmd -S sql01 -Q "DELETE FROM dbo.T"'),
              "a-session-with-no-run"]]
    seen = run_gate(pin, home, tmp_path, calls)
    assert [seen[name][0] for name, _, _, _ in calls] == [0, 0], seen


# A whole run with no tracker: opened, moved through its phases and finished, keyed by a
# slug, with every subprocess watched so a call to az fails the child.
LIFECYCLE = """
import json, os, subprocess
from pathlib import Path

started = []
real_run, real_popen = subprocess.run, subprocess.Popen

def named(argv):
    first = argv[0] if isinstance(argv, (list, tuple)) else str(argv).split()[0]
    return os.path.basename(str(first)).lower().split(".")[0]

def watched_run(argv, *args, **kwargs):
    started.append(named(argv))
    assert named(argv) != "az", "az was started: %r" % (argv,)
    return real_run(argv, *args, **kwargs)

class WatchedPopen(real_popen):
    def __init__(self, argv, *args, **kwargs):
        started.append(named(argv))
        assert named(argv) != "az", "az was started: %r" % (argv,)
        super().__init__(argv, *args, **kwargs)

subprocess.run, subprocess.Popen = watched_run, WatchedPopen

import run_record, policy
store = Path(sys.argv[1])
run_record.RECORD_DIR = store
run_record.RUNS_DIR = store / "runs"
run_record.FINISHED_DIR = store / "finished"
run_record.MARKER_DIR = store / "markers"
repo, worktree = sys.argv[2], sys.argv[3]
ITEM = "fix-login"
out = {"phases": []}
rec = run_record.start(ITEM, None, "fix", repo, session="hobby-session", default_branch="main")
out["item"], out["project"], out["protected"] = rec["item"], rec["project"], rec["protected_branches"]
out["phases"].append(run_record.load(ITEM)["phase"])
run_record.set_worktree(ITEM, worktree)
for phase in ("build",):
    run_record.set_phase(ITEM, phase)
    out["phases"].append(run_record.load(ITEM)["phase"])
run_record.touch(ITEM, session="hobby-session")
run_record.add_baseline(ITEM, "failing tests", 3, "pytest")
run_record.request_classes(ITEM, ["grant"])
out["found"] = run_record.find_for(session="hobby-session", cwd=worktree)["item"]

# The policy read, which is the one place a run asks the tracker anything.
try:
    policy.protected_branches(repo, refresh=True)
    out["policy"] = "answered"
except policy.PolicyUnknown as err:
    out["policy"] = str(err)
try:
    run_record.refresh_policy(ITEM)
    out["refresh"] = "answered"
except Exception as err:
    out["refresh"] = "%s: %s" % (type(err).__name__, err)
out["protected_after"] = run_record.load(ITEM)["protected_branches"]

run_record.set_verdict(ITEM, {"result": "clean",
                              "measurements": [{"name": "failing tests", "before": 3, "after": 0}]})
for phase in ("report", "done"):
    run_record.set_phase(ITEM, phase)
    out["phases"].append(run_record.load(ITEM)["phase"])

archived = run_record.finish(ITEM)
out["archived"] = archived.name
out["left"] = run_record.load(ITEM)
out["started"] = started
print("RESULT " + json.dumps(out))
"""


def test_a_slug_keyed_run_opens_moves_and_finishes_with_no_call_to_az(hobby, tmp_path):
    pin, home = hobby
    repo = tmp_path / "repo"
    worktree = tmp_path / "worktrees" / "repo-fix-login"
    repo.mkdir()
    worktree.mkdir(parents=True)
    seen = pinned.result_of(pinned.run_code(
        LIFECYCLE, pin, home, args=[str(tmp_path / "records"), str(repo), str(worktree)]))
    assert seen["item"] == "fix-login" and seen["project"] is None
    assert seen["phases"] == ["spec", "build", "report", "done"]
    assert seen["found"] == "fix-login"
    assert seen["archived"].startswith("finished-fix-login-")
    assert seen["left"] == {}
    # Nothing measured a branch policy, at start or afterwards, and nothing asked az to.
    assert seen["protected"] is None and seen["protected_after"] is None
    assert "no Azure DevOps tracker" in seen["policy"] and "az was not asked" in seen["policy"]
    assert seen["refresh"].startswith("PolicyUnknown: ")
    assert "az" not in seen["started"]
    # The policy read stops before it asks git anything either.
    assert "git" not in seen["started"]
    assert not (home / ".claude" / "state").exists()


def test_the_declaration_store_accepts_no_host_at_all(hobby, tmp_path):
    pin, home = hobby
    code = """
import json
import preprod_store
try:
    preprod_store._host("sdproddw")
    said = "accepted"
except ValueError as err:
    said = str(err)
print("RESULT " + json.dumps(said))
"""
    said = pinned.result_of(pinned.run_code(code, pin, home))
    assert "is not one a declaration can name" in said
    assert "it lists none" in said


def test_a_lookup_with_no_catalog_is_unmeasured_and_never_a_zero(hobby, tmp_path):
    pin, home = hobby
    code = """
import json
from pathlib import Path
import readers
found = readers.lookup("anyhost", "dbo", "Orders", cache_dir=Path(sys.argv[1]))
print("RESULT " + json.dumps({
    "found": found, "procedure": readers.is_procedure("anyhost", "dbo", "usp_X"),
    "referenced": readers.referenced("anyhost", "dbo", "usp_X"),
    "scan": readers._scan_corpus("dbo", "Orders")}))
"""
    seen = pinned.result_of(pinned.run_code(code, pin, home, args=[str(tmp_path / "cache")]))
    assert seen["found"]["verdict"] == "unmeasured"
    assert seen["found"]["severity"] == "unmeasured"
    assert seen["found"]["count"] == 0 and seen["found"]["dark"] is True
    assert seen["found"]["ran"] is False
    assert "no catalog is configured" in seen["found"]["reason"]
    assert seen["procedure"] is False and seen["referenced"] is None and seen["scan"] is None


def test_the_readers_repo_override_still_wins_with_no_catalog_in_the_site(hobby, tmp_path):
    pin, home = hobby
    code = """
import json
import readers
print("RESULT " + json.dumps({"repo": str(readers.REPO), "script": str(readers.SCRIPT),
                              "catalog": str(readers.CATALOG), "corpus": str(readers.CORPUS)}))
"""
    repo = tmp_path / "catalog-repo"
    seen = pinned.result_of(pinned.run_code(code, pin, home, WORK_READERS_REPO=str(repo)))
    assert seen["repo"] == str(repo)
    assert seen["catalog"] == str(repo / "_SqlCatalog")
    assert seen["script"] == str(repo / "_SqlCatalog" / "_scripts" / "Find-ImpactedObjects.ps1")
    assert seen["corpus"] == str(repo / "PowerBI_Files")
