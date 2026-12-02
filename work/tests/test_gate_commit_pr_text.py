"""The commit and pull request text hook, with the site it reads pinned by each test.

The hook used to carry one clone, one repository id and the scripts folder of one user as
literals. They come from site config now, so every test here pins a site and a home folder
under tmp_path. The fixture's own home is a real folder on the machine it was written on,
and the hook looks for the tone lint under the home, so no test runs on the suite's pin.
The tone lint the tests see is a stand-in written into the pinned home, which keeps the
real one out of this suite and makes a finding something a test can ask for by a word.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import siteconfig
from hooks import gate_commit_pr_text as hook
from install import install_hooks

from . import pinned

FIXTURE = json.loads((Path(__file__).resolve().parent / "site_fixture.json").read_text(
    encoding="utf-8"))
HOOK_FILE = pinned.HOOKS / "gate_commit_pr_text.py"

# The two values the hook carried as literals before it read them from the site.
CLONE = "C:/Git/Cornerstone"
REPO_ID = "ef7aac80-7756-44ae-8350-f70a669e3409"
COMPANY = dict(FIXTURE["site"], commit_text={"strict_clones": [CLONE],
                                             "strict_repo_ids": [REPO_ID]})

STAND_IN_LINT = '''
BLOCK = "BLOCK"
WARN = "WARN"


def scan(text, mode="prose"):
    found = []
    if "TONEBLOCK" in text:
        found.append((BLOCK, 1, "stand-in finding", "TONEBLOCK"))
    if "TONEWARN" in text:
        found.append((WARN, 1, "stand-in warning", "TONEWARN"))
    return found
'''

LOOSE_SUBJECT = "fixed the thing that broke the nightly load"
STRICT_SUBJECT = "AB#95173 Add the thing"
VERB_REASON = "must start with a capitalised imperative verb"

# Kept under tests, which is where the names the portable build takes out of code may stay.
IDENTIFIERS = re.compile(
    r"jon\.eberly|sevencorners|prddb09|sdproddw|scprod|aqprodintegrations|prdsql"
    r"|\be20\b|\be21\b|\be50\b|Cornerstone|Axis Code|Business Intelligence"
    r"|Platform Engineering|\bcust\b|C:[\\/]+Git|C:[\\/]+Users", re.IGNORECASE)


@pytest.fixture
def home(tmp_path):
    """A home folder holding the stand-in tone lint where the hook looks for it."""
    path = tmp_path / "home"
    scripts = path / ".claude" / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "ai_tone.py").write_text(STAND_IN_LINT, encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def company_site(home):
    """Every test starts on the company values and the temp home, and the suite's pin, the
    import path and whatever tone lint was loaded are put back afterwards."""
    earlier = siteconfig.pin(site=COMPANY, home=home)
    path_before = list(sys.path)
    # Another test's import can leave a folder holding a real tone lint on the path, and
    # the hook would find that one once its own scripts folder is gone.
    sys.path[:] = [entry for entry in sys.path
                   if not (Path(entry or ".") / "ai_tone.py").is_file()]
    lint_before = sys.modules.pop("ai_tone", None)
    hook._SITE_WARNED = False
    yield
    siteconfig.pin(**earlier)
    sys.path[:] = path_before
    sys.modules.pop("ai_tone", None)
    if lint_before is not None:
        sys.modules["ai_tone"] = lint_before
    hook._SITE_WARNED = False


@pytest.fixture
def no_git(monkeypatch):
    """Fail the test if the hook starts git at all."""
    def refuse(*args):
        raise AssertionError("git was started: %r" % (args,))
    monkeypatch.setattr(hook, "git", refuse)


@pytest.fixture
def origin(monkeypatch):
    """Answer the hook's git calls from a dict of origin addresses by folder, and keep
    every call it made. Anything that is not the origin lookup answers as a failed call."""
    calls = []
    urls = {}

    def fake(cwd, *args):
        calls.append((cwd,) + args)
        if args == ("config", "--get", "remote.origin.url"):
            return urls.get(cwd)
        return None
    monkeypatch.setattr(hook, "git", fake)
    fake.calls = calls
    fake.urls = urls
    return fake


def pin(site, home):
    siteconfig.pin(site=site, home=home)
    hook._SITE_WARNED = False


def check(command, cwd):
    return hook.check_text(command, cwd, [], [], 0)


def commit(subject):
    return 'git commit -m "%s"' % subject


def payload(command, cwd):
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}


def damage(home):
    return pinned.write_site_file(home, '{"commit_text": {"strict_clones": ["C:/Git/Cornersto')


# --- the site decides which repositories are strict ---------------------------------------

def test_with_no_site_only_the_general_rules_run_and_git_is_never_asked(home, no_git, capsys):
    pin({}, home)
    assert hook.strict_site() == ((), ())
    assert check(commit(LOOSE_SUBJECT), CLONE) == ([], [])
    assert check(commit(LOOSE_SUBJECT), "D:/elsewhere/project") == ([], [])
    reasons, warns = check("az repos pr create --repository Cornerstone --title \"%s\""
                           % LOOSE_SUBJECT, "D:/elsewhere/project")
    assert (reasons, warns) == ([], [])
    assert capsys.readouterr().err == ""


def test_the_general_rules_still_refuse_an_attribution_line_with_no_site(home, no_git):
    pin({}, home)
    reasons, _ = check('git commit -m "Add the thing" -m "Co-Authored-By: somebody"', CLONE)
    assert len(reasons) == 1 and "co-author" in reasons[0]


def test_the_company_values_come_back_as_the_site_gives_them():
    assert hook.strict_site() == ((CLONE,), (REPO_ID,))
    assert hook.clone_name(CLONE) == "Cornerstone"
    assert hook.clone_name("D:\\repos\\Widgets\\") == "Widgets"


@pytest.mark.parametrize("cwd", [CLONE, CLONE + "/apps/web", "c:\\git\\cornerstone\\docs",
                                 "C:/GIT/CORNERSTONE"])
def test_a_folder_in_a_strict_clone_gets_the_stricter_rules_without_asking_git(cwd, no_git):
    assert hook.strict_clone(cwd) == CLONE
    reasons, _ = check(commit(LOOSE_SUBJECT), cwd)
    assert any(VERB_REASON in reason for reason in reasons), reasons
    assert check(commit(STRICT_SUBJECT), cwd) == ([], [])


def test_a_folder_that_only_shares_the_start_of_the_name_is_not_in_the_clone(origin):
    assert hook.strict_clone("C:/Git/Cornerstone-1") is None
    assert origin.calls == [("C:/Git/Cornerstone-1", "config", "--get", "remote.origin.url")]
    assert check(commit(LOOSE_SUBJECT), "C:/Git/Cornerstone-1") == ([], [])


@pytest.mark.parametrize("url,strict", [
    ("https://example.invalid/Org/Proj/_git/Cornerstone", True),
    ("https://example.invalid/Org/Proj/_git/cornerstone/", True),
    ("https://example.invalid/Org/Proj/_git/Cornerstone-Platform", False),
    ("https://example.invalid/Org/Proj/_git/Other", False),
    ("https://example.invalid/Cornerstone/_git/Reports", False),
])
def test_a_worktree_is_strict_when_its_origin_ends_in_the_clones_folder_name(
        origin, url, strict):
    origin.urls["D:/wt/feature"] = url
    assert (hook.strict_clone("D:/wt/feature") == CLONE) is strict
    reasons, _ = check(commit(LOOSE_SUBJECT), "D:/wt/feature")
    assert any(VERB_REASON in reason for reason in reasons) is strict


def test_git_dash_c_names_the_folder_the_rules_are_decided_for(origin):
    command = 'git -C Cornerstone commit -m "%s"' % LOOSE_SUBJECT
    reasons, _ = check(command, "C:/Git")
    assert any(VERB_REASON in reason for reason in reasons)
    assert origin.calls == []


def test_a_git_that_cannot_be_started_leaves_the_folder_not_strict(monkeypatch):
    def missing(*args):
        raise FileNotFoundError("git")
    monkeypatch.setattr(hook, "git", missing)
    assert hook.strict_clone("D:/wt/feature") is None


@pytest.mark.parametrize("named", [REPO_ID, REPO_ID.upper(), "Cornerstone", "cornerstone/",
                                   "Proj/Cornerstone"])
def test_a_pull_request_that_names_the_repository_is_strict_wherever_it_runs(origin, named):
    command = ('az repos pr create --repository %s --source-branch feature/x --title "%s"'
               % (named, LOOSE_SUBJECT))
    reasons, warns = check(command, "D:/elsewhere")
    assert any(VERB_REASON in reason and "the title" in reason for reason in reasons), reasons
    assert warns == ["could not list the commits of feature/x, so the stacking check was "
                     "skipped"]


@pytest.mark.parametrize("named", ["Cornerstone-Platform", "Reports", "ef7aac80"])
def test_a_pull_request_to_any_other_repository_gets_the_general_rules(origin, named):
    command = ('az repos pr create --repository %s --target-branch develop --title "%s"'
               % (named, LOOSE_SUBJECT))
    assert check(command, "D:/elsewhere") == ([], [])


def test_the_target_branch_message_names_the_clones_folder(origin):
    command = ('az repos pr create --repository Cornerstone --target-branch develop '
               '--source-branch feature/x --title "%s"' % STRICT_SUBJECT)
    reasons, _ = check(command, "D:/elsewhere")
    assert reasons == ["the target branch is develop; every Cornerstone pull request "
                       "targets master"]


def test_the_branch_checks_read_the_clone_when_the_command_runs_somewhere_else(origin):
    command = ('az repos pr create --repository %s --title "%s"' % (REPO_ID, STRICT_SUBJECT))
    reasons, warns = check(command, "D:/elsewhere")
    assert reasons == []
    assert warns == ["could not tell the source branch, so the stacking check was skipped"]
    assert (CLONE, "rev-parse", "--abbrev-ref", "HEAD") in origin.calls


def test_the_branch_checks_read_the_folder_itself_inside_the_clone(origin):
    command = 'az repos pr create --source-branch feature/x --title "%s"' % STRICT_SUBJECT
    check(command, CLONE + "/apps")
    asked = {call[0] for call in origin.calls}
    assert asked == {CLONE + "/apps"}


def test_an_id_goes_with_the_clone_in_the_same_place(home, origin):
    pin({"commit_text": {"strict_clones": ["D:/repos/Alpha", "D:/repos/Beta"],
                         "strict_repo_ids": ["id-alpha", "ID-BETA"]}}, home)
    assert hook.strict_site() == (("D:/repos/Alpha", "D:/repos/Beta"), ("id-alpha", "id-beta"))
    assert hook.named_strict({"--repository": ["id-beta"]}) == (True, "D:/repos/Beta")
    assert hook.named_strict({"-r": ["Alpha"]}) == (True, "D:/repos/Alpha")
    assert hook.named_strict({"--repository": ["Gamma"]}) == (False, None)
    assert hook.named_strict({}) == (False, None)
    command = ('az repos pr create --repository id-beta --target-branch develop '
               '--source-branch feature/x --title "%s"' % STRICT_SUBJECT)
    reasons, _ = check(command, "D:/elsewhere")
    assert reasons == ["the target branch is develop; every Beta pull request targets master"]
    assert ("D:/repos/Beta", "rev-list", "origin/master..feature/x") in origin.calls
    assert hook.strict_clone("D:/repos/Beta/src") == "D:/repos/Beta"
    assert hook.strict_clone("D:/repos/Alpha") == "D:/repos/Alpha"


def test_an_id_with_no_clone_is_still_strict_and_the_message_names_no_repository(home, origin):
    pin({"commit_text": {"strict_repo_ids": ["id-alpha"]}}, home)
    assert hook.named_strict({"--repository": ["ID-ALPHA"]}) == (True, None)
    command = ('az repos pr create --repository id-alpha --target-branch develop '
               '--source-branch feature/x --title "%s"' % LOOSE_SUBJECT)
    reasons, _ = check(command, "D:/elsewhere")
    assert any(VERB_REASON in reason for reason in reasons)
    assert ("the target branch is develop; every pull request to this repository targets "
            "master") in reasons
    assert ("D:/elsewhere", "rev-list", "origin/master..feature/x") in origin.calls


def test_blank_names_in_the_site_make_nothing_strict_and_say_so_once(home, no_git, capsys):
    """A blank entry used to be dropped quietly. Site config now refuses a list that holds
    one, in this section as in production.hosts, so the general rules run and one line says
    the strict ones did not."""
    pin({"commit_text": {"strict_clones": ["", "  "], "strict_repo_ids": [" "]}}, home)
    assert hook.strict_site() == ((), ())
    assert check(commit(LOOSE_SUBJECT), "D:/anywhere") == ([], [])
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1, err
    assert "commit_text.strict_clones must be a list of strings, found a list holding an " \
           "empty string" in err[0]


# --- a site that cannot be trusted ---------------------------------------------------------

def test_a_damaged_site_file_runs_the_general_rules_and_says_so_once(home, no_git, capsys):
    damage(home)
    pin(None, home)
    with pytest.raises(siteconfig.SiteConfigError):
        siteconfig.load()
    assert check(commit(LOOSE_SUBJECT), CLONE) == ([], [])
    reasons, _ = check('git commit -m "Add the thing" -m "Generated with a tool"', CLONE)
    assert len(reasons) == 1 and "generated-with" in reasons[0]
    assert check('az repos pr create --repository %s --title "%s"' % (REPO_ID, LOOSE_SUBJECT),
                 CLONE) == ([], [])
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1, err
    assert err[0].startswith("Note: the site file could not be read, so no repository got "
                             "the stricter rules")
    assert "is not valid JSON" in err[0]


@pytest.mark.parametrize("section", [
    {"strict_clones": CLONE},
    {"strict_clones": [CLONE, 5]},
    {"strict_clones": [CLONE], "strict_repo_ids": {"id": REPO_ID}},
], ids=["a string", "a number in the list", "ids an object"])
def test_a_key_of_the_wrong_type_makes_nothing_strict_and_says_so_once(
        home, no_git, capsys, section):
    pin({"commit_text": section}, home)
    assert hook.strict_site() == ((), ())
    assert check(commit(LOOSE_SUBJECT), CLONE) == ([], [])
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1 and "must be a list of strings" in err[0], err


def test_a_null_key_is_a_key_of_the_wrong_type_and_a_missing_one_is_quiet(home, no_git, capsys):
    """A null list used to read as a list that was left out. Site config now types the
    keys of this section, a null is not a list, and the fallback says so. Leaving the key
    out is still the quiet way to name no strict repository."""
    pin({"commit_text": {"strict_clones": None, "strict_repo_ids": None}}, home)
    assert hook.strict_site() == ((), ())
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1 and "commit_text.strict_clones must be a list of strings, found null" \
        in err[0], err
    for quiet in ({"commit_text": {}}, {}, {"commit_text": {"hook": True}}):
        pin(quiet, home)
        assert hook.strict_site() == ((), ())
        assert capsys.readouterr().err == ""


# --- the tone lint is found through site config --------------------------------------------

def test_the_tone_lint_is_read_from_the_scripts_folder_under_the_pinned_home(home, no_git):
    assert hook.tone_dir() == str(home / ".claude" / "scripts")
    reasons, _ = check(commit("AB#95173 Add the TONEBLOCK thing TONEWARN"), CLONE)
    assert reasons == ["stand-in finding at line 1: TONEBLOCK"]
    assert Path(sys.modules["ai_tone"].__file__).parent == home / ".claude" / "scripts"


def test_with_no_tone_lint_installed_the_short_list_of_patterns_stands_in(home, no_git):
    shutil.rmtree(home / ".claude" / "scripts")
    reasons, _ = check(commit("AB#95173 Add the thing \u2014 at last"), CLONE)
    assert reasons == ["em dash: \u2014"]
    assert "ai_tone" not in sys.modules


def test_the_home_is_asked_of_siteconfig_each_time(tmp_path, home):
    other = tmp_path / "other-home"
    pin(COMPANY, other)
    assert hook.tone_dir() == str(other / ".claude" / "scripts")


# --- run as the hook, in a child process ---------------------------------------------------

def run(tmp_path, home, site, command, cwd=CLONE):
    pin_file = pinned.write_pin(tmp_path, site, home, name="pin-%d.json"
                                % len(list(tmp_path.glob("pin-*.json"))))
    return pinned.run_hook("gate_commit_pr_text.py", pin_file, home, payload(command, cwd))


def test_the_hook_refuses_a_loose_subject_in_the_strict_clone_and_exits_two(tmp_path, home):
    done = run(tmp_path, home, COMPANY, commit(LOOSE_SUBJECT))
    assert done.returncode == 2
    assert done.stdout == ""
    assert done.stderr.startswith("Denied: the subject must start with a capitalised "
                                  "imperative verb such as Add or Fix, not fixed")
    assert run(tmp_path, home, COMPANY, commit(STRICT_SUBJECT)).returncode == 0


def test_the_hook_with_no_site_lets_the_same_commit_through_in_silence(tmp_path, home):
    done = run(tmp_path, home, {}, commit(LOOSE_SUBJECT))
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_the_hook_does_not_refuse_a_commit_for_a_damaged_site_file(tmp_path, home):
    damage(home)
    done = run(tmp_path, home, None, commit(LOOSE_SUBJECT))
    assert done.returncode == 0
    assert done.stdout == ""
    lines = done.stderr.splitlines()
    assert len(lines) == 1 and lines[0].startswith("Note: the site file could not be read")
    assert "Traceback" not in done.stderr


def test_the_hook_still_refuses_an_attribution_line_under_a_damaged_site_file(tmp_path, home):
    damage(home)
    done = run(tmp_path, home, None,
               'git commit -m "Add the thing" -m "Co-Authored-By: somebody"')
    assert done.returncode == 2
    lines = done.stderr.splitlines()
    assert [line.split(":")[0] for line in lines] == ["Note", "Denied"]
    assert "Traceback" not in done.stderr


def test_a_command_that_is_no_commit_never_reads_the_site(tmp_path, home):
    damage(home)
    for command in ("ls -la", "git status", "py -m pytest tests -q"):
        done = run(tmp_path, home, None, command)
        assert (done.returncode, done.stdout, done.stderr) == (0, "", ""), command


def test_the_hook_copied_without_siteconfig_beside_it_still_runs(tmp_path, home):
    alone = tmp_path / "alone" / "hooks"
    alone.mkdir(parents=True)
    shutil.copy2(HOOK_FILE, alone / HOOK_FILE.name)
    pin_file = pinned.write_pin(tmp_path, COMPANY, home)

    def started(command):
        return subprocess.run(
            [sys.executable, "-X", "utf8", "-I", str(alone / HOOK_FILE.name)],
            input=json.dumps(payload(command, CLONE)), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=120,
            env=pinned.child_env(pin_file, home))
    done = started(commit(LOOSE_SUBJECT))
    assert done.returncode == 0, done.stderr
    lines = done.stderr.splitlines()
    assert len(lines) == 1 and "siteconfig.py could not be imported" in lines[0], lines
    done = started('git commit -m "Add the thing \u2014 at last"')
    assert done.returncode == 2
    assert "Denied: em dash" in done.stderr


def test_the_commit_message_file_mode_reads_the_strictness_of_the_working_folder(
        tmp_path, home, origin, monkeypatch):
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text("%s\n\n# Please enter the commit message\n" % LOOSE_SUBJECT,
                       encoding="utf-8")
    work = tmp_path / "worktree"
    work.mkdir()
    monkeypatch.chdir(work)
    assert hook.main(["--commit-msg-file", str(message)]) == 0
    origin.urls[os.getcwd()] = "https://example.invalid/Org/Proj/_git/Cornerstone"
    assert hook.main(["--commit-msg-file", str(message)]) == 1
    pin({}, home)
    assert hook.main(["--commit-msg-file", str(message)]) == 0


# --- what the portable build promised ------------------------------------------------------

def test_no_company_or_machine_identifier_is_left_in_the_hook():
    found = ["%d %s" % (number, match.group(0))
             for number, line in enumerate(
                 HOOK_FILE.read_text(encoding="utf-8").splitlines(), 1)
             for match in IDENTIFIERS.finditer(line)]
    assert found == []
    # The control: the same pattern over this file, which keeps the names.
    here = Path(__file__).read_text(encoding="utf-8")
    assert {"cornerstone", "c:/git"} <= {m.group(0).lower() for m in IDENTIFIERS.finditer(here)}


def test_the_installer_copies_the_hook_and_does_not_wire_it_among_the_seven():
    assert "gate_commit_pr_text.py" in install_hooks.HOOK_PACKAGE_FILES
    assert (install_hooks.SOURCE_HOOKS / "gate_commit_pr_text.py").is_file()
    assert "gate_commit_pr_text.py" not in [script for _, _, script in install_hooks.WANTED]
    assert len(install_hooks.WANTED) == 7


def test_a_hook_command_can_name_another_folder_and_still_defaults_to_the_installed_hooks(
        home):
    python = install_hooks.python_command()
    assert install_hooks.hook_command("gate_stop.py") == '"%s" -X utf8 "%s"' % (
        python, home / ".claude" / "hooks" / "work" / "hooks" / "gate_stop.py")
    assert install_hooks.hook_command("ai_tone_hook.py", siteconfig.scripts_dir()) == (
        '"%s" -X utf8 "%s"' % (python, home / ".claude" / "scripts" / "ai_tone_hook.py"))
