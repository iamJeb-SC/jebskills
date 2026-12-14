"""The installer run into an empty home: with no site, with a site, twice over, and dry."""

import json
import os
import subprocess
import sys

import pytest

import jebskills_installer as installer
import siteconfig
from install_helpers import (
    BASELINE, COMMIT_ENTRY, HOOK_FILES, LINKS, MODULES, ROOT, SCRIPTS, SITE_RECON,
    STRICT_CLONE, TONE_ENTRY, all_backups, company_site, entries_of, installed, link_target,
    profile, run, run_installed, same_path, settings_of, site_folder, site_of, snapshot)

# The character the tone lint refuses, built by number so this file holds none.
EM_DASH = chr(0x2014)

LOOSE_COMMIT = {"tool_name": "Bash", "cwd": STRICT_CLONE,
                "tool_input": {"command": 'git commit -m "fixed the thing that broke"'}}


def links_point_here(home):
    for name, source in LINKS.items():
        pointed = link_target(profile(home) / "skills" / name)
        assert pointed is not None and same_path(pointed, source), (name, pointed)
        assert (profile(home) / "skills" / name / "SKILL.md").is_file()


def test_a_hobby_install_into_an_empty_home(home, launcher, capsys):
    assert run(home) == 0

    assert site_of(home) == {"install": {"tooling_root": str(ROOT),
                                         "tooling_is_checkout": (ROOT / ".git").exists(),
                                         "python": launcher.as_posix()}}
    assert not (installed(home) / "site").exists()
    for name in MODULES:
        assert (installed(home) / name).read_bytes() == (ROOT / "work" / name).read_bytes()
    for name in HOOK_FILES:
        assert ((installed(home) / "hooks" / name).read_bytes()
                == (ROOT / "work" / "hooks" / name).read_bytes())

    links_point_here(home)
    assert sorted(path.name for path in (profile(home) / "skills").iterdir()) == [
        "brief", "desk", "desk-board", "work"]

    for name in ("recon.md", "falsifier.md"):
        assert ((profile(home) / "agents" / name).read_bytes()
                == (ROOT / "agents" / name).read_bytes())
    assert sorted(path.name for path in (profile(home) / "agents").iterdir()) == [
        "falsifier.md", "recon.md"]

    for name in SCRIPTS:
        assert ((profile(home) / "scripts" / name).read_bytes()
                == (ROOT / "scripts" / name).read_bytes())
    assert sorted(path.name for path in (profile(home) / "scripts").iterdir()) == sorted(SCRIPTS)

    assert ((profile(home) / "commands" / "ado-note.md").read_bytes()
            == (ROOT / "commands" / "ado-note.md").read_bytes())

    # Exactly the seven gate entries, and neither of the hooks a site asks for.
    assert entries_of(home) == BASELINE
    assert set(settings_of(home)) == {"hooks"}
    assert all_backups(home) == []

    out = capsys.readouterr().out
    assert "created       hooks/work/site.json (the install section only" in out
    assert "linked        skills/work (points at %s)" % (ROOT / "work") in out
    assert "created       settings.json PreToolUse gate_production.py" in out
    assert "not asked     settings.json PostToolUse ai_tone_hook.py (the site does not set tone.hook)" in out
    assert ("not asked     settings.json PreToolUse gate_commit_pr_text.py "
            "(the site does not set commit_text.hook)") in out
    assert "site: tracker none, 0 production host(s), tooling root %s" % ROOT in out
    assert "refused" not in out and "will " not in out


def test_a_site_install_into_an_empty_home(home, tmp_path, launcher, capsys):
    folder = site_folder(tmp_path)
    assert run(home, "--site", folder) == 0

    wanted = company_site()
    wanted["install"] = {"tooling_root": str(ROOT),
                         "tooling_is_checkout": (ROOT / ".git").exists(),
                         "python": launcher.as_posix()}
    assert site_of(home) == wanted

    # Nine entries: the seven, the tone lint and the commit text check.
    assert sorted(entries_of(home), key=str) == sorted(BASELINE + [TONE_ENTRY, COMMIT_ENTRY],
                                                       key=str)
    hooks = settings_of(home)["hooks"]
    assert hooks["PostToolUse"][-1] == {
        "matcher": "Write|Edit|NotebookEdit",
        "hooks": [{"type": "command", "command": '"%s" -X utf8 "%s"' % (
            launcher.as_posix(), profile(home) / "scripts" / "ai_tone_hook.py")}]}
    assert hooks["PreToolUse"][-1] == {
        "matcher": "Bash",
        "hooks": [{"type": "command", "timeout": 15, "command": '"%s" -X utf8 "%s"' % (
            launcher.as_posix(), installed(home) / "hooks" / "gate_commit_pr_text.py")}]}

    # The site's own recon agent went in over the generic one, and the falsifier is generic.
    assert (profile(home) / "agents" / "recon.md").read_text(encoding="utf-8") == SITE_RECON
    assert SITE_RECON != (ROOT / "agents" / "recon.md").read_text(encoding="utf-8")
    assert ((profile(home) / "agents" / "falsifier.md").read_bytes()
            == (ROOT / "agents" / "falsifier.md").read_bytes())

    site_dir = installed(home) / "site"
    copied = sorted(str(path.relative_to(site_dir)).replace("\\", "/")
                    for path in site_dir.rglob("*") if path.is_file())
    assert copied == ["agents/recon.md", "house.md", "reference/deploys.md"]
    assert (site_dir / "house.md").read_text(encoding="utf-8") == "the house rules\n"
    assert (site_dir / "reference" / "deploys.md").read_text(encoding="utf-8") == (
        "how a deploy goes\n")

    links_point_here(home)
    assert all_backups(home) == []
    out = capsys.readouterr().out
    assert "created       agents/recon.md (the site's own)" in out
    assert "created       hooks/work/site/house.md" in out
    assert "created       settings.json PostToolUse ai_tone_hook.py" in out
    assert "created       settings.json PreToolUse gate_commit_pr_text.py" in out
    assert "site: tracker ado, 4 production host(s)" in out
    # And siteconfig reads the installed file back as the site it is.
    earlier = siteconfig.pin(home=home)
    try:
        assert siteconfig.get("commit_text.strict_clones") == [STRICT_CLONE]
        assert siteconfig.get("tone.hook") is True
    finally:
        siteconfig.pin(**earlier)


@pytest.mark.parametrize("with_site", [False, True], ids=["hobby", "site"])
def test_a_second_run_changes_nothing_and_says_so(home, tmp_path, capsys, with_site):
    extra = ["--site", site_folder(tmp_path)] if with_site else []
    assert run(home, *extra) == 0
    before = snapshot(home)
    capsys.readouterr()

    assert run(home, *extra) == 0
    assert snapshot(home) == before
    out = capsys.readouterr().out
    assert "Nothing changed: every item was already current." in out
    for word in ("created", "replaced", "linked ", "relinked", "retired", "refused"):
        assert word not in out, word
    assert "The work installer said" not in out

    # A third, with the flag that repoints links, has nothing to repoint either.
    assert run(home, "--relink", *extra) == 0
    assert snapshot(home) == before


def test_a_dry_run_on_an_empty_home_leaves_it_empty(home, tmp_path, capsys):
    assert run(home, "--dry-run") == 0
    assert list(home.iterdir()) == []
    assert run(home, "--dry-run", "--relink", "--site", site_folder(tmp_path)) == 0
    assert list(home.iterdir()) == []

    out = capsys.readouterr().out
    assert "will create   hooks/work/site.json" in out
    assert "will create   hooks/work/hooks/gate_production.py" in out
    assert "will link     skills/desk-board" in out
    assert "will create   settings.json PostToolUse ai_tone_hook.py" in out
    assert "will create   agents/recon.md (the site's own)" in out
    assert out.count("Dry run: nothing was written.") == 2
    assert "\ncreated" not in out and "\nlinked" not in out


def test_a_dry_run_names_what_a_real_run_then_does(home, tmp_path, capsys):
    folder = site_folder(tmp_path)
    run(home, "--dry-run", "--site", folder)
    planned = [line for line in capsys.readouterr().out.splitlines() if line.startswith("will ")]
    run(home, "--site", folder)
    done = [line for line in capsys.readouterr().out.splitlines()
            if line.startswith(("created", "linked"))]
    assert len(planned) == len(done) > 30
    assert [line.split(None, 2)[2] for line in planned] == [
        line.split(None, 1)[1] for line in done]


def test_a_dry_run_over_an_installed_home_reports_it_current_and_writes_nothing(
        home, tmp_path, capsys):
    folder = site_folder(tmp_path)
    run(home, "--site", folder)
    before = snapshot(home)
    capsys.readouterr()
    assert run(home, "--dry-run", "--site", folder) == 0
    assert snapshot(home) == before
    out = capsys.readouterr().out
    assert "will " not in out
    assert "current       hooks/work/site.json" in out
    assert "current       settings.json PostToolUse ai_tone_hook.py (left exactly as it is)" in out


def test_the_links_a_test_leaves_are_removed_without_reaching_the_checkout(home):
    """The cleanup every test here ends with, called by hand so its count can be read."""
    from conftest import remove_links_under
    run(home)
    assert remove_links_under(home) == 4
    assert sorted(path.name for path in (profile(home) / "skills").iterdir()) == []
    for source in LINKS.values():
        assert (source / "SKILL.md").is_file()
    assert remove_links_under(home) == 0


def test_the_scripts_are_installed_without_their_tests(home):
    run(home)
    scripts = profile(home) / "scripts"
    assert not (scripts / "ai_tone_test.py").exists()
    assert not (scripts / "tests").exists()
    assert (ROOT / "scripts" / "ai_tone_test.py").is_file()


def test_the_installed_hook_finds_the_site_and_the_lint_with_no_pin_at_all(home, tmp_path):
    """The order the install is made in is what this proves: siteconfig and the site file
    are beside the hooks, and the scripts the hook reads are where siteconfig says."""
    run(home, "--site", site_folder(tmp_path))
    hook = installed(home) / "hooks" / "gate_commit_pr_text.py"
    done = run_installed(home, hook, LOOSE_COMMIT)
    assert done.returncode == 2, done.stderr
    assert "must start with a capitalised imperative verb" in done.stderr
    dashed = dict(LOOSE_COMMIT,
                  tool_input={"command": 'git commit -m "AB#95173 Add it %s now"' % EM_DASH})
    done = run_installed(home, hook, dashed)
    assert done.returncode == 2
    # The wording is the installed lint's, with the line it found, and not the stand-in list's.
    assert "em dash at line 1" in done.stderr


def test_the_same_commit_passes_the_installed_hook_on_a_hobby_install(home):
    run(home)
    hook = installed(home) / "hooks" / "gate_commit_pr_text.py"
    done = run_installed(home, hook, LOOSE_COMMIT)
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def test_the_installed_tone_hook_runs_from_the_scripts_folder(home, tmp_path):
    run(home, "--site", site_folder(tmp_path))
    note = tmp_path / "notes" / "ado_comment.md"
    payload = {"tool_name": "Write", "tool_input": {
        "file_path": str(note), "content": "The load ran twice %s so I keyed it.\n" % EM_DASH}}
    done = run_installed(home, profile(home) / "scripts" / "ai_tone_hook.py", payload)
    assert done.returncode == 0 and done.stderr == "", (done.stdout, done.stderr)
    said = json.loads(done.stdout)
    assert said["decision"] == "block"
    assert "line 1  em dash" in said["reason"]


def test_the_installer_refuses_the_real_home_from_a_test():
    with pytest.raises(SystemExit) as stopped:
        installer.main([])
    assert "--home" in str(stopped.value)
    with pytest.raises(SystemExit) as stopped:
        installer.main(["--dry-run", "--relink"])
    assert "--home" in str(stopped.value)


def test_it_runs_from_any_folder_as_a_script(home, tmp_path):
    """Started the way a person starts it, from a folder that is not the checkout."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(ROOT / "install.py"), "--home", str(home),
         "--dry-run"], capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(elsewhere), env=dict(os.environ), timeout=120)
    assert done.returncode == 0, done.stderr
    assert "Dry run: nothing was written." in done.stdout
    assert list(home.iterdir()) == []
    assert len([line for line in done.stdout.splitlines() if line.startswith("will link")]) == 4


def test_started_as_a_script_with_no_home_from_a_test_it_refuses(tmp_path):
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(ROOT / "install.py"), "--dry-run"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(tmp_path), env=dict(os.environ), timeout=120)
    assert done.returncode == 1
    assert "refusing to install into the real home folder from a test" in done.stderr
    assert done.stdout == ""
