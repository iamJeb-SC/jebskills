"""What the modules work out from site config, under the fixture and under other sites.

Pinned to the fixture, every constant has to be what the package carried as a literal
before it read anything from site config, and those literals are written out here a second
time. Another tooling root and no tooling root at all are each tried in a child, because
the constants are worked out when a module is imported.
"""

import json
import re
from pathlib import Path

import action_class
import policy
import preprod_store
import readers
import run_record
from hooks import gate_production as gate
from hooks import notify_finished, usage_state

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


def test_the_paths_are_the_ones_the_package_used_to_spell_out(monkeypatch):
    monkeypatch.delenv("CLAUDE_IMAGE_PATH", raising=False)
    assert action_class.MARKER_STORE == STATE
    assert action_class.TOOLING_ROOTS == (Path(r"C:\Git\PowerBI\_Tooling\work"), INSTALLED)
    assert action_class.SETTINGS_FILE == HOME / ".claude" / "settings.json"
    assert action_class._INSTALLED_COPY == INSTALLED
    assert run_record.DEFAULT_ROOT == STATE
    assert run_record.INSTALLED_ROOT == INSTALLED
    assert preprod_store.STORE_DIR == STATE
    assert readers.DEFAULT_CACHE_DIR == STATE
    assert policy.CACHE_PATH == STATE / "policy-cache.json"
    assert notify_finished.CACHE_DIR == HOME / ".claude" / "cache" / "work_notify"
    assert usage_state.CACHE_DIR == HOME / ".claude" / "cache" / "usage"
    assert run_record._claude_image() == HOME / ".local" / "bin" / "claude.exe"
    assert gate.MARKER_DIR == STATE / "markers"


def test_the_employer_values_are_the_ones_the_package_used_to_spell_out():
    assert action_class.PROD_HOSTS == ("prddb09", "sdproddw", "aqprodintegrations", "prdsql")
    assert action_class.ALWAYS_PRODUCTION == {"sdproddw": ("cust",)}
    assert action_class.PREPROD_HOSTS == ("sdproddw",)
    assert action_class.PREPROD_DATABASES == {"sdproddw": "sdproddw"}
    assert preprod_store.ACCEPTED_HOSTS == ("sdproddw",)
    assert preprod_store.REFUSED_SCHEMAS == ("cust",)
    assert readers.TARGETS == ("prddb09", "sdproddw", "e20", "e21", "e50")
    assert Path(readers.REPO) == Path("C:/Git/PowerBI")
    assert policy.ORG == "https://sevencorners.visualstudio.com/"
    assert policy.TRACKER_KIND == "ado"


def test_the_patterns_built_from_the_tooling_root_are_character_for_character_the_old_ones():
    assert gate._PROTECTED_FRAGMENT.pattern == PROTECTED_FRAGMENT
    assert gate._MAYBE_PROTECTED.pattern == MAYBE_PROTECTED
    assert gate._PROTECTED_FRAGMENT.flags & re.I and gate._MAYBE_PROTECTED.flags & re.I
    assert action_class._USE_OTHER.pattern == r"\buse\s+\[?\"?(?!sdproddw\b)\w"
    assert action_class.TOOLING_SHAPE == ("_tooling", "work")
    assert action_class.DESK_TOOLING_SHAPE == ("_tooling", "desk")
    assert gate._SUITE_SHAPES == (("_tooling", "work", "tests"), ("_tooling", "desk", "tests"))
    assert action_class.WORK_TOOLING_LABEL == "the work tooling directory (_Tooling\\work)"
    assert action_class.DESK_TOOLING_LABEL == "the desk's own code (_Tooling\\desk)"


def test_a_tilde_is_the_pinned_home_and_not_the_home_of_whoever_runs_the_suite():
    assert action_class.expand_home("~") == HOME
    assert action_class.expand_home("~/.claude/settings.json") == HOME / ".claude" / "settings.json"
    assert action_class.expand_home_text("~/x/*.py") == str(HOME) + "/x/*.py"
    assert action_class.expand_home_text("~\\x") == str(HOME) + "\\x"
    assert action_class.expand_home("C:/x/~/y") == Path("C:/x/~/y")
    assert action_class.is_settings_file("~/.claude/settings.json", "D:/anywhere")
    assert action_class.under_marker_store("~/.claude/state/work/markers/a.json", "D:/anywhere")
    assert run_record.within(STATE, "~/.claude/state/work/runs")
    assert HOME / "AppData" / "Local" / "Programs" / "Python" / "Launcher" in (
        action_class.launcher_directories())


PROBE = """
import json
import action_class
from hooks import gate_production as gate
checks = json.loads(sys.argv[1])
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
}))
"""

CLONE_PATHS = ["C:/Git/jebskills/work/action_class.py", "C:/Git/jebskills/desk/approval.py",
               "D:/worktrees/x/jebskills/work/hooks/gate_stop.py", "D:/x/JEBSKILLS/Desk/a.py",
               "C:/Git/PowerBI/_Tooling/work/action_class.py", "C:/Git/jebskills/README.md",
               "C:/Git/jebskills/workbench/a.py"]


def probe(tmp_path, site, paths):
    """(home, what a child pinned to this site said). paths is a list, or a function of the
    child's home folder that gives one."""
    home = tmp_path / "home"
    home.mkdir()
    if callable(paths):
        paths = paths(home)
    pin = pinned.write_pin(tmp_path, site, home)
    return home, pinned.result_of(pinned.run_code(PROBE, pin, home, args=[json.dumps(paths)]))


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
