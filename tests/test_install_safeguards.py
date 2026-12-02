"""The installer does not leave the gate protecting less than it did.

Four things, each measured going wrong before it was closed: an install run from a linked
worktree, an install with no site over a gate from before site files, a copy that failed
partway, and a site file that lost its production hosts to a typo. Every run here names a
home under tmp_path.
"""

import json
import shutil
from pathlib import Path

import pytest

import jebskills_installer as installer
from install_helpers import (
    HOOK_FILES, MODULES, ROOT, SCRIPTS, company_site, installed, profile, run, run_installed,
    site_folder, site_of, snapshot)

gate_installer = installer.gate_installer

DELETE = {"tool_name": "Bash", "session_id": "session-a", "cwd": "C:/somewhere",
          "hook_event_name": "PreToolUse",
          "tool_input": {"command": 'sqlcmd -S prddb09 -Q "DELETE FROM dbo.T"'}}
READ = {"tool_name": "Bash", "session_id": "session-a", "cwd": "C:/somewhere",
        "hook_event_name": "PreToolUse", "tool_input": {"command": "ls"}}


def refused(home, *extra):
    with pytest.raises(SystemExit) as stopped:
        run(home, *extra)
    assert stopped.value.code not in (0, None)
    return str(stopped.value)


def staged_files(home):
    return sorted(name for name in snapshot(home) if name.endswith(".tmp"))


# --- a linked worktree -----------------------------------------------------------------------

def linked_worktree(tmp_path, name="skills.wt-fix"):
    main = tmp_path / "repos" / "skills"
    (main / ".git" / "worktrees" / name).mkdir(parents=True)
    tree = tmp_path / "repos" / name
    tree.mkdir()
    (tree / ".git").write_text(
        "gitdir: %s\n" % (main / ".git" / "worktrees" / name).as_posix(), encoding="utf-8")
    return main, tree


def test_the_check_for_a_worktree_is_made_on_this_checkout_with_whether_a_home_was_named(
        home, monkeypatch):
    asked = []
    real = gate_installer.check_not_a_worktree

    def watching(home_given, folder=None):
        asked.append((home_given, folder))
        return real(home_given, folder)
    monkeypatch.setattr(gate_installer, "check_not_a_worktree", watching)
    assert run(home, "--dry-run") == 0
    assert asked == [(True, ROOT)]


def test_a_real_install_from_a_worktree_stops_and_names_the_main_checkout(tmp_path):
    """A test cannot run the installer with no --home, so the refusal is asked of the check
    itself, with a folder shaped like a linked worktree."""
    main, tree = linked_worktree(tmp_path)
    with pytest.raises(SystemExit) as stopped:
        gate_installer.check_not_a_worktree(False, tree)
    said = str(stopped.value)
    assert said == (
        "%s is a git worktree of %s. An install from here would record this folder as the "
        "gate's own source, and the gate would then protect its work and desk folders and "
        "leave the main checkout's unprotected. Nothing was changed. Run the installer from "
        "the main checkout instead: py -X utf8 %s" % (tree, main, main / "install.py"))
    assert gate_installer.check_not_a_worktree(False, main) is None


@pytest.mark.parametrize("flags", [[], ["--dry-run"]], ids=["an install", "a dry run"])
def test_with_a_home_a_worktree_installs_and_one_line_says_what_was_recorded(
        home, tmp_path, monkeypatch, capsys, flags):
    main, tree = linked_worktree(tmp_path)
    monkeypatch.setattr(gate_installer, "worktree_main_checkout",
                        lambda folder: main if Path(folder) == ROOT else None)
    assert run(home, *flags) == 0
    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("note:")]
    assert lines == [
        "note: the tooling root recorded here, %s, is a git worktree of %s. Without --home "
        "this run stops, because a real install has to come from the main checkout."
        % (ROOT, main)]
    if not flags:
        assert site_of(home)["install"]["tooling_root"] == str(ROOT)


def test_from_a_clone_no_such_line_is_printed(home, monkeypatch, capsys):
    monkeypatch.setattr(gate_installer, "worktree_main_checkout", lambda folder: None)
    assert run(home) == 0
    assert "note:" not in capsys.readouterr().out


# --- a gate from before site files -----------------------------------------------------------

OLD_GATE_REFUSAL = (
    "%s holds an installed gate and no site file beside it, which is what a gate from "
    "before site files looks like. That gate carried its production hosts in its own code, "
    "and this run names no --site, so the gate it installs would protect no production "
    "host at all. Pass --site <folder> to give this machine its site. If a machine with no "
    "production hosts really is what is wanted, pass --no-site. Nothing was changed.")


def old_gate(home):
    """A home as a gate from before site files left it: its modules and no site file."""
    installed(home).mkdir(parents=True)
    (installed(home) / "action_class.py").write_text(
        "PROD_HOSTS = ('prddb09', 'sdproddw')\n", encoding="utf-8")
    (profile(home) / "settings.json").write_text("{}", encoding="utf-8")
    return home


@pytest.mark.parametrize("flags", [[], ["--dry-run"], ["--relink"]],
                         ids=["an install", "a dry run", "relink"])
def test_no_site_over_a_gate_with_no_site_file_is_refused_and_nothing_is_written(home, flags):
    old_gate(home)
    before = snapshot(home)
    assert refused(home, *flags) == OLD_GATE_REFUSAL % (installed(home),)
    assert snapshot(home) == before


def test_the_old_gate_is_replaced_once_a_site_is_given(home, tmp_path):
    old_gate(home)
    assert run(home, "--site", site_folder(tmp_path)) == 0
    assert site_of(home)["production"]["hosts"] == company_site()["production"]["hosts"]
    assert (installed(home) / "action_class.py").read_bytes() == (
        ROOT / "work" / "action_class.py").read_bytes()
    done = run_installed(home, installed(home) / "hooks" / "gate_production.py", READ)
    assert done.returncode == 0, done.stderr


def test_no_site_says_a_machine_with_no_production_hosts_is_what_is_wanted(home, capsys):
    old_gate(home)
    assert run(home, "--no-site") == 0
    assert set(site_of(home)) == {"install"}
    assert "site: tracker none, 0 production host(s)" in capsys.readouterr().out


def test_a_fresh_home_and_every_install_after_it_need_no_flag(home):
    assert run(home) == 0
    assert (installed(home) / "action_class.py").is_file()
    assert run(home) == 0
    assert run(home, "--no-site") == 0


def test_a_site_and_no_site_together_are_an_error(home, tmp_path, capsys):
    with pytest.raises(SystemExit) as stopped:
        run(home, "--site", site_folder(tmp_path), "--no-site")
    assert stopped.value.code == 2
    assert "not allowed with argument" in capsys.readouterr().err
    assert list(home.iterdir()) == []


def test_no_site_does_not_replace_a_site_that_is_installed(home, tmp_path):
    run(home, "--site", site_folder(tmp_path))
    before = snapshot(home)
    said = refused(home, "--no-site")
    assert "delete that file first and then install with --no-site" in said
    assert snapshot(home) == before


@pytest.mark.parametrize("flags", [[], ["--dry-run"]], ids=["an install", "a dry run"])
def test_a_site_with_a_tracker_and_no_production_hosts_is_warned_about_and_not_refused(
        home, tmp_path, capsys, flags):
    site = company_site()
    site["production"]["hosts"] = []
    site["production"]["always"] = {}
    site["production"]["preprod_hosts"] = []
    assert run(home, "--site", site_folder(tmp_path, site), *flags) == 0
    lines = [line for line in capsys.readouterr().out.splitlines()
             if line.startswith("warning:")]
    assert lines == [
        "warning: this site has a tracker (ado) and names no production hosts, so the gate "
        "will protect no host. If the machine has production hosts, add them to "
        "production.hosts in the site folder's site.json and install again."]


def test_a_site_that_names_its_hosts_and_an_install_with_no_site_are_not_warned(
        home, tmp_path, capsys):
    assert run(home) == 0
    assert run(home, "--site", site_folder(tmp_path)) == 0
    assert "warning:" not in capsys.readouterr().out


# --- every file is written whole -------------------------------------------------------------

OLD = b"# the copy that was there\n"


def installed_files(home):
    """Every file the installer copies into a home, with the source it comes from."""
    pairs = [(installed(home) / name, ROOT / "work" / name) for name in MODULES]
    pairs += [(installed(home) / "hooks" / name, ROOT / "work" / "hooks" / name)
              for name in HOOK_FILES]
    pairs += [(profile(home) / "scripts" / name, ROOT / "scripts" / name) for name in SCRIPTS]
    pairs += [(profile(home) / "agents" / name, ROOT / "agents" / name)
              for name in ("recon.md", "falsifier.md")]
    pairs += [(profile(home) / "commands" / "ado-note.md", ROOT / "commands" / "ado-note.md")]
    return pairs


def fail_at_the_staged_copy(monkeypatch, number):
    """Make the copy to the staged name fail the given time it is asked for, leaving half a
    file behind, the way a disk that filled up would."""
    real_copy, staged = shutil.copy2, []

    def failing(source, target, *args, **kwargs):
        if str(target).endswith(".tmp"):
            staged.append(str(target))
            if len(staged) == number:
                Path(target).write_bytes(Path(source).read_bytes()[:40])
                raise OSError("the disk went away")
        return real_copy(source, target, *args, **kwargs)
    monkeypatch.setattr(shutil, "copy2", failing)
    return staged


@pytest.mark.parametrize("number", [3, 9, 17, 19], ids=lambda n: "copy %d" % n)
def test_a_copy_that_fails_partway_leaves_every_installed_file_wholly_old_or_wholly_new(
        home, monkeypatch, number):
    assert run(home) == 0
    pairs = installed_files(home)
    for target, _source in pairs:
        target.write_bytes(OLD)
    staged = fail_at_the_staged_copy(monkeypatch, number)
    with pytest.raises(SystemExit):
        run(home)
    assert len(staged) == number
    seen = {"old": 0, "new": 0}
    for target, source in pairs:
        data = target.read_bytes()
        assert data in (OLD, source.read_bytes()), "%s was left half written" % target
        seen["old" if data == OLD else "new"] += 1
    assert seen["old"] > 0
    assert staged_files(home) == []
    # The group the failure fell in was not started on: its files are all old.
    if number in (3, 9):
        for target, _source in pairs[:len(MODULES) + len(HOOK_FILES)]:
            assert target.read_bytes() == OLD, target


def test_after_the_fault_a_second_run_finishes_the_install(home, monkeypatch):
    assert run(home) == 0
    pairs = installed_files(home)
    for target, _source in pairs:
        target.write_bytes(OLD)
    with monkeypatch.context() as patch:
        fail_at_the_staged_copy(patch, 3)
        with pytest.raises(SystemExit):
            run(home)
    assert run(home) == 0
    for target, source in pairs:
        assert target.read_bytes() == source.read_bytes(), target
    assert staged_files(home) == []


def test_the_site_folder_copy_is_whole_too(home, tmp_path, monkeypatch):
    folder = site_folder(tmp_path)
    assert run(home, "--site", folder) == 0
    site_dir = installed(home) / "site"
    (folder / "house.md").write_text("the house rules, changed\n", encoding="utf-8")
    (folder / "reference" / "deploys.md").write_text("how a deploy goes now\n", encoding="utf-8")
    before = {name: (site_dir / name).read_bytes()
              for name in ("house.md", "reference/deploys.md", "agents/recon.md")}
    staged = fail_at_the_staged_copy(monkeypatch, 2)
    with pytest.raises(SystemExit):
        run(home, "--site", folder)
    assert len(staged) == 2
    for name, data in before.items():
        assert (site_dir / name).read_bytes() == data, name
    assert staged_files(home) == []


def test_an_install_leaves_no_staged_file_anywhere(home, tmp_path):
    assert run(home, "--site", site_folder(tmp_path)) == 0
    assert run(home, "--site", site_folder(tmp_path, name="again")) == 0
    assert staged_files(home) == []
    json.loads((profile(home) / "settings.json").read_text(encoding="utf-8"))


# --- the program a session runs as -----------------------------------------------------------

def test_the_session_program_is_recorded_only_when_it_is_somewhere_unusual(
        home, tmp_path, session_program):
    assert run(home) == 0
    assert "claude_image" not in site_of(home)["install"]

    elsewhere = tmp_path / "tools" / "claude.exe"
    elsewhere.parent.mkdir()
    elsewhere.write_bytes(b"")
    session_program(elsewhere)
    assert run(home) == 0
    assert site_of(home)["install"]["claude_image"] == str(elsewhere)

    # Once the program is in the standard place under the home, nothing is recorded again.
    standard = home / ".local" / "bin" / "claude.exe"
    standard.parent.mkdir(parents=True)
    standard.write_bytes(b"")
    assert run(home) == 0
    assert "claude_image" not in site_of(home)["install"]


# --- the site file does not lose protection to a typo ----------------------------------------

TYPOS = {
    "the key spelled host": (lambda site: site["production"].update(
        host=site["production"].pop("hosts")), "production has no key 'host'"),
    "the section spelled Production": (lambda site: site.update(
        Production=site.pop("production")), "the section 'Production' must be spelled"),
    "hosts holding an empty string": (lambda site: site["production"].update(hosts=[""]),
                                      "found a list holding an empty string"),
    "hosts holding spaces": (lambda site: site["production"].update(hosts=[" "]),
                             "found a list holding a string of spaces only"),
}


def installed_site_text(home):
    return (installed(home) / "site.json").read_text(encoding="utf-8")


def gate(home, payload):
    return run_installed(home, installed(home) / "hooks" / "gate_production.py", payload)


@pytest.fixture
def site_home(home, tmp_path):
    """A home with the company shaped site installed, where the installed gate runs and
    lets a read through. That is the control for the exits the tests below ask for."""
    assert run(home, "--site", site_folder(tmp_path)) == 0
    assert gate(home, READ).returncode == 0
    return home


@pytest.mark.parametrize("name", list(TYPOS))
def test_the_installed_gate_exits_2_on_each_typo_in_its_site_file(site_home, name):
    change, said = TYPOS[name]
    site = site_of(site_home)
    change(site)
    (installed(site_home) / "site.json").write_text(json.dumps(site, indent=2), encoding="utf-8")
    for payload in (DELETE, READ):
        done = gate(site_home, payload)
        assert done.returncode == 2, (done.returncode, done.stderr)
        assert done.stderr.startswith("Denied: the site config is damaged: "), done.stderr
        assert said in done.stderr, done.stderr
        assert str(installed(site_home) / "site.json") in done.stderr


def test_the_installed_gate_exits_2_when_the_production_section_is_written_twice(site_home):
    text = installed_site_text(site_home)
    # A second, empty production section at the end of the file, which json would keep.
    twice = text.rstrip().rstrip("}").rstrip() + ',\n  "production": {}\n}\n'
    assert json.loads(twice)["production"] == {}
    (installed(site_home) / "site.json").write_text(twice, encoding="utf-8")
    done = gate(site_home, DELETE)
    assert done.returncode == 2, (done.returncode, done.stderr)
    assert "names the key 'production' twice in one object" in done.stderr


def test_the_installed_gate_exits_2_when_the_site_file_is_gone_and_the_site_folder_is_not(
        site_home):
    (installed(site_home) / "site.json").unlink()
    assert (installed(site_home) / "site" / "house.md").is_file()
    done = gate(site_home, DELETE)
    assert done.returncode == 2, (done.returncode, done.stderr)
    assert "is missing, while the site folder" in done.stderr
    # The installer puts it right, given the site again, and refuses to guess without it.
    said = refused(site_home)
    assert "holds an installed gate and no site file beside it" in said


@pytest.mark.parametrize("name", list(TYPOS))
def test_a_site_folder_with_the_same_typo_is_refused_before_anything_is_written(
        home, tmp_path, name):
    change, said = TYPOS[name]
    site = company_site()
    change(site)
    assert said in refused(home, "--site", site_folder(tmp_path, site))
    assert list(home.iterdir()) == []
