"""What the modules work out from site config, under the fixture and under other sites.

Pinned to the fixture, every constant has to be what the package carried as a literal
before it read anything from site config, and those literals are written out here a second
time. Another tooling root and no tooling root at all are each tried in a child, because
the constants are worked out when a module is imported.
"""

import json
import re
from pathlib import Path

import pytest

import action_class
from hooks import gate_production as gate

from . import pinned

HOME = Path(r"C:\Users\jon.eberly")
STATE = HOME / ".claude" / "state" / "work"
INSTALLED = HOME / ".claude" / "hooks" / "work"

# The two patterns as they were written when the tooling folder's name was part of them.
PROTECTED_FRAGMENT = (
    r"settings(?:\.local)?\.json|_tooling[\\/]+(?:work|desk)|\.claude[\\/]+hooks|hooks[\\/]+work"
    r"|site-packages|sitecustomize|usercustomize|\.pth\b|state[\\/]+work"
    r"|preproduction\.json|concern-bindings\.json|desk-sessions\.json|software[\\/]+python"
    r"|\$profile\b|\.bashrc|\.bash_profile|\.zshrc|(?<![\w.])\.profile\b|profile\.d[\\/]"
    r"|powershell[\\/]+[^\s'\"]*profile[^\s'\"]*\.ps1")
MAYBE_PROTECTED = (
    r"_tooling|settings|settin~|\.claude|claude~|hooks|skills[\\/]+work|site-packages|sitecustomize"
    r"|usercustomize|\.pth\b|state[\\/]+work|[\\/]work\b")


FRESH = """
import json, os
os.environ.pop("CLAUDE_IMAGE_PATH", None)
import action_class, policy, preprod_store, readers, run_record
from hooks import gate_production as gate
from hooks import notify_finished, usage_state
print("RESULT " + json.dumps({
    "MARKER_STORE": str(action_class.MARKER_STORE),
    "TOOLING_ROOTS": [str(root) for root in action_class.TOOLING_ROOTS],
    "SETTINGS_FILE": str(action_class.SETTINGS_FILE),
    "_INSTALLED_COPY": str(action_class._INSTALLED_COPY),
    "DEFAULT_ROOT": str(run_record.DEFAULT_ROOT),
    "INSTALLED_ROOT": str(run_record.INSTALLED_ROOT),
    "RUNS_DIR": str(run_record.RUNS_DIR),
    "STORE_DIR": str(preprod_store.STORE_DIR),
    "DEFAULT_CACHE_DIR": str(readers.DEFAULT_CACHE_DIR),
    "CACHE_PATH": str(policy.CACHE_PATH),
    "notify": str(notify_finished.CACHE_DIR), "usage": str(usage_state.CACHE_DIR),
    "image": str(run_record._claude_image()), "MARKER_DIR": str(gate.MARKER_DIR),
    "launchers": [str(path) for path in action_class.launcher_directories()],
    "PROD_HOSTS": list(action_class.PROD_HOSTS),
    "ALWAYS_PRODUCTION": action_class.ALWAYS_PRODUCTION,
    "PREPROD_HOSTS": list(action_class.PREPROD_HOSTS),
    "PREPROD_DATABASES": action_class.PREPROD_DATABASES,
    "ACCEPTED_HOSTS": list(preprod_store.ACCEPTED_HOSTS),
    "REFUSED_SCHEMAS": list(preprod_store.REFUSED_SCHEMAS),
    "TARGETS": list(readers.TARGETS), "REPO": readers.REPO.as_posix(),
    "SCRIPT": readers.SCRIPT.as_posix(), "CATALOG": readers.CATALOG.as_posix(),
    "CORPUS": readers.CORPUS.as_posix(),
    "ORG": policy.ORG, "TRACKER_KIND": policy.TRACKER_KIND,
    "fragment": gate._PROTECTED_FRAGMENT.pattern, "maybe": gate._MAYBE_PROTECTED.pattern,
    "ignore_case": bool(gate._PROTECTED_FRAGMENT.flags & gate._MAYBE_PROTECTED.flags & 2),
    "use_other": action_class._USE_OTHER.pattern,
    "shape": action_class.TOOLING_SHAPE, "desk_shape": action_class.DESK_TOOLING_SHAPE,
    "suites": [list(shape) for shape in gate._SUITE_SHAPES],
    "label": action_class.WORK_TOOLING_LABEL, "desk_label": action_class.DESK_TOOLING_LABEL,
    "tilde": str(action_class.expand_home("~")),
    "tilde_settings": str(action_class.expand_home("~/.claude/settings.json")),
    "tilde_text": [action_class.expand_home_text("~/x/*.py"),
                   action_class.expand_home_text("~" + chr(92) + "x")],
    "not_a_tilde": str(action_class.expand_home("C:/x/~/y")),
    "settings_by_tilde": action_class.is_settings_file("~/.claude/settings.json", "D:/anywhere"),
    "store_by_tilde": action_class.under_marker_store(
        "~/.claude/state/work/markers/a.json", "D:/anywhere"),
    "within_by_tilde": run_record.within(run_record.DEFAULT_ROOT, "~/.claude/state/work/runs"),
}))
"""


@pytest.fixture(scope="module")
def fresh(tmp_path_factory):
    """What a fresh interpreter pinned to the fixture works out. Read in a child, because
    tests elsewhere in the suite rebind these names, and one that did not put a name back
    would otherwise decide what this module sees."""
    elsewhere = tmp_path_factory.mktemp("another-home")
    fixture = Path(__file__).resolve().parent / "site_fixture.json"
    return pinned.result_of(pinned.run_code(FRESH, fixture, elsewhere,
                                            LOCALAPPDATA=str(elsewhere / "local")))


def test_the_paths_are_the_ones_the_package_used_to_spell_out(fresh):
    assert fresh["MARKER_STORE"] == str(STATE)
    assert fresh["TOOLING_ROOTS"] == [r"C:\Git\PowerBI\_Tooling\work", str(INSTALLED)]
    assert fresh["SETTINGS_FILE"] == str(HOME / ".claude" / "settings.json")
    assert fresh["_INSTALLED_COPY"] == str(INSTALLED)
    assert fresh["DEFAULT_ROOT"] == str(STATE) and fresh["RUNS_DIR"] == str(STATE / "runs")
    assert fresh["INSTALLED_ROOT"] == str(INSTALLED)
    assert fresh["STORE_DIR"] == str(STATE) and fresh["DEFAULT_CACHE_DIR"] == str(STATE)
    assert fresh["CACHE_PATH"] == str(STATE / "policy-cache.json")
    assert fresh["notify"] == str(HOME / ".claude" / "cache" / "work_notify")
    assert fresh["usage"] == str(HOME / ".claude" / "cache" / "usage")
    assert fresh["image"] == str(HOME / ".local" / "bin" / "claude.exe")
    assert fresh["MARKER_DIR"] == str(STATE / "markers")
    assert str(HOME / "AppData" / "Local" / "Programs" / "Python" / "Launcher") in (
        fresh["launchers"])


def test_the_employer_values_are_the_ones_the_package_used_to_spell_out(fresh):
    assert fresh["PROD_HOSTS"] == ["prddb09", "sdproddw", "aqprodintegrations", "prdsql"]
    assert fresh["ALWAYS_PRODUCTION"] == {"sdproddw": ["cust"]}
    assert fresh["PREPROD_HOSTS"] == ["sdproddw"]
    assert fresh["PREPROD_DATABASES"] == {"sdproddw": "sdproddw"}
    assert fresh["ACCEPTED_HOSTS"] == ["sdproddw"] and fresh["REFUSED_SCHEMAS"] == ["cust"]
    assert fresh["TARGETS"] == ["prddb09", "sdproddw", "e20", "e21", "e50"]
    assert fresh["REPO"] == "C:/Git/PowerBI"
    assert fresh["CATALOG"] == "C:/Git/PowerBI/_SqlCatalog"
    assert fresh["SCRIPT"] == "C:/Git/PowerBI/_SqlCatalog/_scripts/Find-ImpactedObjects.ps1"
    assert fresh["CORPUS"] == "C:/Git/PowerBI/PowerBI_Files"
    assert fresh["ORG"] == "https://sevencorners.visualstudio.com/"
    assert fresh["TRACKER_KIND"] == "ado"


def test_the_patterns_built_from_the_tooling_root_are_character_for_character_the_old_ones(
        fresh):
    assert fresh["fragment"] == PROTECTED_FRAGMENT
    assert fresh["maybe"] == MAYBE_PROTECTED
    assert fresh["ignore_case"] is True
    assert fresh["use_other"] == r"\buse\s+\[?\"?(?!sdproddw\b)\w"
    assert fresh["shape"] == ["_tooling", "work"] and fresh["desk_shape"] == ["_tooling", "desk"]
    assert fresh["suites"] == [["_tooling", "work", "tests"], ["_tooling", "desk", "tests"]]
    assert fresh["label"] == "the work tooling directory (_Tooling\\work)"
    assert fresh["desk_label"] == "the desk's own code (_Tooling\\desk)"
    # The patterns this process compiled when it was imported are the same ones, since a
    # test can rebind a path but nothing rebinds a compiled pattern.
    assert gate._PROTECTED_FRAGMENT.pattern == PROTECTED_FRAGMENT
    assert gate._MAYBE_PROTECTED.pattern == MAYBE_PROTECTED
    assert gate._PROTECTED_FRAGMENT.flags & re.I and gate._MAYBE_PROTECTED.flags & re.I


def test_a_tilde_is_the_pinned_home_and_not_the_home_of_whoever_runs_the_suite(fresh):
    # The child's own home variables point at a folder under the temp directory, so a tilde
    # that came out as that folder would be the home of whoever runs the suite.
    assert fresh["tilde"] == str(HOME)
    assert fresh["tilde_settings"] == str(HOME / ".claude" / "settings.json")
    assert fresh["tilde_text"] == [str(HOME) + "/x/*.py", str(HOME) + "\\x"]
    assert fresh["not_a_tilde"] == str(Path("C:/x/~/y"))
    assert fresh["settings_by_tilde"] and fresh["store_by_tilde"] and fresh["within_by_tilde"]
    assert action_class.expand_home("~") == HOME


PROBE = """
import json
import action_class
from hooks import gate_production as gate
checks = json.loads(sys.stdin.read())
print("RESULT " + json.dumps({
    "roots": [str(root) for root in action_class.TOOLING_ROOTS],
    "shape": action_class.TOOLING_SHAPE, "desk_shape": action_class.DESK_TOOLING_SHAPE,
    "suites": [list(shape) for shape in gate._SUITE_SHAPES],
    "fragment": gate._PROTECTED_FRAGMENT.pattern, "maybe": gate._MAYBE_PROTECTED.pattern,
    "label": action_class.WORK_TOOLING_LABEL, "desk_label": action_class.DESK_TOOLING_LABEL,
    "work": {path: action_class.under_tooling_dir(path, "") for path in checks},
    "desk": {path: action_class.under_desk_tooling(path, "") for path in checks},
    "why": {path: gate.protected_target(path, "") for path in checks},
    "names": {path: bool(gate._PROTECTED_FRAGMENT.search(path)) for path in checks},
    "checkout": action_class.TOOLING_IS_CHECKOUT, "desk_where": action_class.DESK_TOOLING_WHERE,
    "suite": {path: gate._only_the_test_suites(["py", "-m", "pytest", path], "")
              for path in checks},
    "hook": {path: gate._is_gate_hook_file(path) for path in checks},
}))
"""

CLONE_PATHS = ["C:/Git/jebskills/work/action_class.py", "C:/Git/jebskills/desk/approval.py",
               "D:/worktrees/x/jebskills/work/hooks/gate_stop.py", "D:/x/JEBSKILLS/Desk/a.py",
               "C:/Git/PowerBI/_Tooling/work/action_class.py", "C:/Git/jebskills/README.md",
               "C:/Git/jebskills/workbench/a.py"]


def probe(tmp_path, site, paths):
    """(home, what a child pinned to this site said). paths is a list, or a function of the
    child's home folder that gives one.

    The paths go to the child on stdin. Some of them name the old tooling folder, which is
    only text to be classified here, and a command line that named it would be refused by
    the real paths guard as a child aimed at a real folder."""
    home = tmp_path / "home"
    home.mkdir()
    if callable(paths):
        paths = paths(home)
    pin = pinned.write_pin(tmp_path, site, home)
    return home, pinned.result_of(pinned.run_code(PROBE, pin, home, stdin=json.dumps(paths)))


def test_a_clone_under_another_name_protects_its_own_work_and_desk_folders(tmp_path):
    home, seen = probe(tmp_path, {"install": {"tooling_root": "C:\\Git\\jebskills"}},
                       CLONE_PATHS)
    assert seen["roots"] == [str(Path("C:/Git/jebskills/work")),
                             str(home / ".claude" / "hooks" / "work")]
    assert seen["shape"] == ["jebskills", "work"] and seen["desk_shape"] == ["jebskills", "desk"]
    assert seen["suites"] == [["jebskills", "work", "tests"], ["jebskills", "desk", "tests"]]
    assert seen["fragment"] == PROTECTED_FRAGMENT.replace("_tooling", "jebskills")
    assert seen["maybe"] == MAYBE_PROTECTED.replace("_tooling", "jebskills")
    assert seen["label"] == "the work tooling directory (jebskills\\work)"
    assert seen["desk_label"] == "the desk's own code (jebskills\\desk)"
    work, desk, why, names = seen["work"], seen["desk"], seen["why"], seen["names"]
    assert work["C:/Git/jebskills/work/action_class.py"]
    assert work["D:/worktrees/x/jebskills/work/hooks/gate_stop.py"]
    assert desk["C:/Git/jebskills/desk/approval.py"] and desk["D:/x/JEBSKILLS/Desk/a.py"]
    assert why["C:/Git/jebskills/work/action_class.py"] == seen["label"]
    assert why["C:/Git/jebskills/desk/approval.py"] == seen["desk_label"]
    for path in CLONE_PATHS[:4]:
        assert names[path], path
    # The old folder name means nothing to this install, and neither does a sibling file.
    for path in CLONE_PATHS[4:]:
        assert not work[path] and not desk[path] and why[path] == "", path
    assert not names["C:/Git/PowerBI/_Tooling/work/action_class.py"]
    assert not names["C:/Git/jebskills/README.md"]


def test_with_no_tooling_root_the_fragment_is_left_out_and_the_rest_still_protects(tmp_path):
    loose = ["D:/x/_Tooling/work/a.py", "D:/x/jebskills/desk/a.py"]

    def paths(home):
        profile = home / ".claude"
        return loose + [str(profile / "settings.json"),
                        str(profile / "hooks" / "work" / "run_record.py"),
                        "D:/repo/.claude/settings.local.json", "D:/py/Lib/site-packages/x.pth",
                        "D:/anywhere/sitecustomize.py", str(home / ".bashrc")]

    home, seen = probe(tmp_path, {}, paths)
    profile = home / ".claude"
    assert seen["roots"] == [str(profile / "hooks" / "work")]
    assert seen["shape"] is None and seen["desk_shape"] is None and seen["suites"] == []
    assert seen["fragment"] == PROTECTED_FRAGMENT.replace(r"_tooling[\\/]+(?:work|desk)|", "")
    assert "tooling" not in seen["fragment"]
    assert seen["maybe"] == MAYBE_PROTECTED.replace("_tooling|", "", 1)
    assert seen["label"] == "the work tooling directory"
    assert seen["desk_label"] == "the desk's own code"
    # A folder that only looks like tooling is nobody's, since no root was recorded.
    for path in loose:
        assert not seen["work"][path] and not seen["desk"][path], path
        assert seen["why"][path] == "", path
    # Everything that does not hang off the tooling root is protected as before.
    kept = paths(home)[len(loose):]
    for path in kept:
        assert seen["why"][path] != "", path
    assert seen["work"][str(profile / "hooks" / "work" / "run_record.py")]
    assert seen["names"][str(profile / "settings.json")]


# install.tooling_is_checkout: the tooling root is the root of a git checkout, so a worktree
# of it is a folder named for the repository with work and desk directly inside.

WORKTREE_PATHS = [
    "C:/Git/.worktrees/jebskills-ab-123/work/action_class.py",
    "C:/Git/.worktrees/jebskills-ab-123/work/tests/test_policy.py",
    "C:/Git/.worktrees/jebskills-ab-123/work/hooks/sweep_session.py",
    "C:/Git/.worktrees/jebskills-my-slug/desk/approval.py",
    "C:/Git/.worktrees/jebskills-my-slug/desk/tests/test_store.py",
    "C:/Git/jebskills.wt-x/work/run_record.py",
    "D:/elsewhere/JEBSKILLS-AB-9/Work/policy.py",
    "C:/Git/jebskills/work/action_class.py",
    "C:/Git/jebskills/desk/approval.py",
]
NOT_WORKTREE_PATHS = [
    "C:/Git/jebskillsnotes/work/a.py",
    "C:/Git/other/work/a.py",
    "C:/Git/.worktrees/PowerBI-ab-7/work/a.py",
    "C:/Git/.worktrees/jebskills-ab-123/src/work/a.py",
    "C:/Git/.worktrees/jebskills-ab-123/README.md",
    "C:/Git/.worktrees/jebskills-ab-123/workbench/a.py",
    "C:/Git/my-jebskills/x/work/a.py",
]
GLOBS_THAT_REACH = [
    "C:/Git/.worktrees/jebskills-*/work/action_class.py",
    "C:/Git/.worktrees/jebskills-ab-12?/work/action_class.py",
    "C:/Git/.worktrees/jeb*/desk/approval.py",
    "C:/Git/.worktrees/*/work/action_class.py",
    "C:/Git/.worktrees/jebskills-ab-123/wor?/action_class.py",
    "C:/Git/.worktrees/jebskills[-.]ab-1/work/x.py",
    "C:/Git/jebskills.wt-x/de*/approval.py",
]
GLOBS_THAT_DO_NOT = [
    "C:/Git/.worktrees/jebskillsn*/work/a.py",
    "C:/Git/.worktrees/other-*/work/a.py",
    "C:/Git/.worktrees/jebskills-ab-123/src*/a.py",
]
CHECKOUT_SITE = {"install": {"tooling_root": "C:\\Git\\jebskills", "tooling_is_checkout": True}}


def test_the_key_absent_and_the_key_false_give_the_same_shapes_as_before(tmp_path):
    paths = CLONE_PATHS + WORKTREE_PATHS + NOT_WORKTREE_PATHS
    (tmp_path / "absent").mkdir()
    (tmp_path / "false").mkdir()
    home_a, absent = probe(tmp_path / "absent",
                           {"install": {"tooling_root": "C:\\Git\\jebskills"}}, paths)
    home_f, false = probe(tmp_path / "false",
                          {"install": {"tooling_root": "C:\\Git\\jebskills",
                                       "tooling_is_checkout": False}}, paths)
    assert absent["checkout"] is False and false["checkout"] is False
    absent["roots"][1] = false["roots"][1] = "the installed copy"
    assert absent == false
    assert false["fragment"] == PROTECTED_FRAGMENT.replace("_tooling", "jebskills")
    assert false["label"] == "the work tooling directory (jebskills\\work)"
    assert false["desk_where"] == "jebskills\\desk"
    # A worktree named for the repository is not a folder named jebskills, so none of the
    # old rules reach it. That is the gap the key is for.
    for path in WORKTREE_PATHS[:7]:
        assert not false["work"][path] and not false["desk"][path], path
        assert not false["suite"][path] and not false["names"][path], path


def test_the_key_true_protects_a_worktree_named_for_the_repository(tmp_path):
    home, seen = probe(tmp_path, CHECKOUT_SITE, WORKTREE_PATHS + NOT_WORKTREE_PATHS)
    assert seen["checkout"] is True
    work, desk, why, names = seen["work"], seen["desk"], seen["why"], seen["names"]
    for path in WORKTREE_PATHS:
        wanted_desk = "/desk/" in path.lower()
        assert desk[path] is wanted_desk and work[path] is (not wanted_desk), path
        assert why[path] == (seen["desk_label"] if wanted_desk else seen["label"]), path
        assert names[path], path
    for path in NOT_WORKTREE_PATHS:
        assert not work[path] and not desk[path] and why[path] == "", path
        assert not seen["suite"][path] and not seen["hook"][path], path
        # The text screen has never asked for the end of the word after work or desk, so
        # workbench passes it, as _Tooling\workbench always did. The path checks above do not.
        assert not names[path] or "workbench" in path, path
    # The suites and the hooks folder of a worktree copy are known the same way.
    assert seen["suite"]["C:/Git/.worktrees/jebskills-ab-123/work/tests/test_policy.py"]
    assert seen["suite"]["C:/Git/.worktrees/jebskills-my-slug/desk/tests/test_store.py"]
    assert not seen["suite"]["C:/Git/.worktrees/jebskills-ab-123/work/action_class.py"]
    assert seen["hook"]["C:/Git/.worktrees/jebskills-ab-123/work/hooks/sweep_session.py"]
    assert not seen["hook"]["C:/Git/.worktrees/jebskills-my-slug/desk/approval.py"]
    # The labels say where, without spelling a path that may not be the one refused.
    assert seen["label"] == "the work tooling directory (work in jebskills or in a worktree of it)"
    assert seen["desk_label"] == "the desk's own code (desk in jebskills or in a worktree of it)"
    assert seen["desk_where"] == "the desk folder of jebskills or of a worktree of it"
    assert seen["fragment"] == PROTECTED_FRAGMENT.replace(
        "_tooling", r"jebskills(?:[-.][^\\/\s'\"]*)?")
    assert seen["maybe"] == MAYBE_PROTECTED.replace("_tooling", "jebskills")
    assert seen["shape"] == ["jebskills", "work"]


def test_the_key_true_reads_a_glob_that_could_name_a_worktree(tmp_path):
    home, seen = probe(tmp_path, CHECKOUT_SITE, GLOBS_THAT_REACH + GLOBS_THAT_DO_NOT)
    for path in GLOBS_THAT_REACH:
        assert seen["why"][path] != "", path
    for path in GLOBS_THAT_DO_NOT:
        assert seen["why"][path] == "", path


def test_a_glob_reaches_a_name_only_when_some_match_starts_with_it():
    for pattern in ("jebskills-*", "jeb*", "*", "jebskills-ab-?", "j?bskills-x", "[j]ebskills-",
                    "jebskills[-.]wt", "*-ab", "jebskills-", "???????????"):
        assert gate._glob_reaches(pattern, "jebskills-"), pattern
    for pattern in ("jebskillsn*", "jebskills", "other-*", "jebskills.*", "jebskills[!-]x",
                    "?", "jebskill?x*", ""):
        assert not gate._glob_reaches(pattern, "jebskills-"), pattern
    assert gate._glob_reaches("jebskills.*", "jebskills.")


def test_any_other_value_for_the_key_is_refused_and_the_gate_denies(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    for number, value in enumerate(("yes", 1, None, ["true"])):
        site = {"install": {"tooling_root": "C:\\Git\\jebskills", "tooling_is_checkout": value}}
        pin = pinned.write_pin(tmp_path, site, home, name="pin-%d.json" % number)
        done = pinned.run_hook("gate_production.py", pin, home,
                               {"tool_name": "Bash", "tool_input": {"command": "ls"},
                                "session_id": "s", "cwd": "C:/x"})
        assert done.returncode == 2, (value, done.stderr)
        assert "install.tooling_is_checkout must be true or false" in done.stderr


GATE_SOURCE = """
import json
import action_class
worktree, other = sys.argv[1], sys.argv[2]
checks = json.loads(sys.argv[3])
print("RESULT " + json.dumps({
    name: action_class.is_gate_source(path, worktree if where == "own" else other)
    for name, path, where in checks}))
"""


def git(*args, cwd=None):
    import subprocess
    done = subprocess.run(["git", "-c", "user.name=suite", "-c", "user.email=suite@example.invalid",
                           "-c", "commit.gpgsign=false"] + [str(arg) for arg in args],
                          cwd=str(cwd) if cwd else None, capture_output=True, text=True)
    assert done.returncode == 0, "git %s: %s" % (" ".join(str(a) for a in args), done.stderr)
    return done.stdout.strip()


def test_a_worktree_copy_is_gate_source_only_while_it_is_the_committed_one(tmp_path):
    # A repository that is the tooling root, a worktree of it named for it, and one that
    # is not named for it. In each, one file left as committed, one edited, one new.
    repo = tmp_path / "repos" / "skills"
    (repo / "work" / "tests").mkdir(parents=True)
    (repo / "work" / "action_class.py").write_text("# prodhost DELETE\n", encoding="utf-8")
    (repo / "work" / "run_record.py").write_text("# as committed\n", encoding="utf-8")
    (repo / "work" / "tests" / "test_x.py").write_text("# as committed\n", encoding="utf-8")
    (repo / "notes.py").write_text("# not tooling\n", encoding="utf-8")
    git("init", "-q", "-b", "main", repo)
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", "first", cwd=repo)
    own = tmp_path / "worktrees" / "skills-ab-123"
    stranger = tmp_path / "worktrees" / "elsewhere-ab-9"
    own.parent.mkdir()
    git("worktree", "add", "-q", "-b", "ab-123", own, cwd=repo)
    git("worktree", "add", "-q", "-b", "ab-9", stranger, cwd=repo)
    (own / "work" / "run_record.py").write_text("# edited by the run\n", encoding="utf-8")
    (own / "work" / "added.py").write_text("# new, not committed\n", encoding="utf-8")
    checks = [
        ["unchanged", str(own / "work" / "action_class.py"), "own"],
        ["unchanged test", str(own / "work" / "tests" / "test_x.py"), "own"],
        ["edited", str(own / "work" / "run_record.py"), "own"],
        ["new", str(own / "work" / "added.py"), "own"],
        ["outside work", str(own / "notes.py"), "own"],
        ["a worktree of another name", str(stranger / "work" / "action_class.py"), "other"],
        ["the main checkout", str(repo / "work" / "action_class.py"), "own"],
    ]
    home = tmp_path / "home"
    home.mkdir()

    def ask(site, name):
        pin = pinned.write_pin(tmp_path, site, home, name=name)
        return pinned.result_of(pinned.run_code(
            GATE_SOURCE, pin, home, args=[str(own), str(stranger), json.dumps(checks)]))

    seen = ask({"install": {"tooling_root": str(repo), "tooling_is_checkout": True}}, "on.json")
    # The worktree of another name is a linked worktree of this same repository, which its
    # .git file says, so a run working in it is excused its unchanged copy as well.
    # test_linked_worktree.py holds the cases where the name is all there is to go on.
    assert seen == {"unchanged": True, "unchanged test": True, "edited": False, "new": False,
                    "outside work": False, "a worktree of another name": True,
                    "the main checkout": True}
    # Without the key the copy is looked for one folder down, where this layout has none,
    # so nothing in the worktree is exempt. Only the main checkout is, by its exact path.
    off = ask({"install": {"tooling_root": str(repo)}}, "off.json")
    assert off == {"unchanged": False, "unchanged test": False, "edited": False, "new": False,
                   "outside work": False, "a worktree of another name": False,
                   "the main checkout": True}
