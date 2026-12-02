"""The installer run again after something moved: a module after a pull, a settings entry
that strayed, a site that changed its mind. Only what differs is written, and each file
that is replaced leaves its old bytes beside it."""

import json
import re

import pytest

import jebskills_installer as installer
import siteconfig
from install_helpers import (
    BASELINE, COMMIT_ENTRY, ROOT, SITE_RECON, TONE_ENTRY, all_backups, backups_of,
    company_site, entries_of, installed, profile, run, settings_of, site_folder, site_of,
    snapshot)

gate_installer = installer.gate_installer


def changed(before, after):
    """The names whose content differs between two pictures of a home, new ones included."""
    return sorted(name for name in set(before) | set(after)
                  if before.get(name) != after.get(name))


def test_a_module_that_changed_is_replaced_with_a_backup_and_nothing_else_is_touched(
        home, tmp_path, capsys):
    folder = site_folder(tmp_path)
    run(home, "--site", folder)
    module = installed(home) / "policy.py"
    hook = installed(home) / "hooks" / "gate_stop.py"
    module.write_bytes(b"# the copy from before the pull\n")
    hook.write_bytes(b"# the hook from before the pull\n")
    before = snapshot(home)
    capsys.readouterr()

    assert run(home, "--site", folder) == 0
    after = snapshot(home)
    (module_backup,) = backups_of(module)
    (hook_backup,) = backups_of(hook)
    assert changed(before, after) == sorted([
        ".claude/hooks/work/policy.py", ".claude/hooks/work/hooks/gate_stop.py",
        ".claude/hooks/work/" + module_backup.name,
        ".claude/hooks/work/hooks/" + hook_backup.name])
    assert module_backup.read_bytes() == b"# the copy from before the pull\n"
    assert hook_backup.read_bytes() == b"# the hook from before the pull\n"
    assert module.read_bytes() == (ROOT / "work" / "policy.py").read_bytes()
    assert hook.read_bytes() == (ROOT / "work" / "hooks" / "gate_stop.py").read_bytes()
    assert backups_of(profile(home) / "settings.json") == []
    assert backups_of(installed(home) / "site.json") == []
    out = capsys.readouterr().out
    assert "replaced      hooks/work/policy.py (backup %s)" % module_backup.name in out
    assert "current       settings.json\n" in out
    assert "2 replaced" in out and "created" not in out


def test_a_script_an_agent_and_the_command_are_each_replaced_with_a_backup(home, capsys):
    run(home)
    targets = [profile(home) / "scripts" / "ado_note.py", profile(home) / "agents" / "falsifier.md",
               profile(home) / "commands" / "ado-note.md"]
    for path in targets:
        path.write_bytes(b"edited by hand\n")
    before = snapshot(home)
    assert run(home) == 0
    after = snapshot(home)
    assert len(changed(before, after)) == 6
    for path in targets:
        (backup,) = backups_of(path)
        assert backup.read_bytes() == b"edited by hand\n"
        assert path.read_bytes() != b"edited by hand\n"
    assert len(all_backups(home)) == 3


def test_an_old_test_file_beside_the_scripts_is_moved_aside_once(home, capsys):
    run(home)
    stale = profile(home) / "scripts" / "ai_tone_test.py"
    stale.write_bytes(b"# old\n")
    capsys.readouterr()
    assert run(home) == 0
    assert not stale.exists()
    (aside,) = backups_of(stale)
    assert aside.read_bytes() == b"# old\n"
    assert "retired       scripts/ai_tone_test.py" in capsys.readouterr().out
    before = snapshot(home)
    assert run(home) == 0
    assert snapshot(home) == before


def test_a_gate_entry_that_strayed_is_repointed_and_the_settings_backed_up_once(
        home, tmp_path, capsys):
    folder = site_folder(tmp_path)
    run(home, "--site", folder)
    settings = settings_of(home)
    good = settings["hooks"]["Stop"][0]["hooks"][0]["command"]
    settings["hooks"]["Stop"][0]["hooks"][0]["command"] = (
        '"py" -X utf8 "D:/checkout/work/hooks/gate_stop.py"')
    settings["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"] = 5
    path = profile(home) / "settings.json"
    path.write_text(json.dumps(settings), encoding="utf-8")
    strayed = path.read_text(encoding="utf-8")
    before = snapshot(home)
    capsys.readouterr()

    assert run(home, "--site", folder) == 0
    assert settings_of(home)["hooks"]["Stop"][0]["hooks"][0]["command"] == good
    assert sorted(entries_of(home), key=str) == sorted(BASELINE + [TONE_ENTRY, COMMIT_ENTRY],
                                                       key=str)
    (backup,) = backups_of(path)
    assert backup.read_text(encoding="utf-8") == strayed
    assert changed(before, snapshot(home)) == [".claude/settings.json", ".claude/" + backup.name]
    out = capsys.readouterr().out
    assert "replaced      settings.json (backup %s)" % backup.name in out
    assert "replaced      settings.json Stop gate_stop.py (repointed at the installed copy)" in out
    assert "replaced      settings.json PreToolUse gate_production.py (timeout set to 45)" in out
    assert "current       settings.json PostToolUse ai_tone_hook.py (left exactly as it is)" in out


def test_what_the_planner_says_of_the_seven_entries_is_what_the_work_installer_does(
        home, tmp_path):
    """The planner asks the same questions the work installer does as it writes. This keeps
    the two from drifting: after any state the planner calls changed, a run by the work
    installer alone leaves a state the planner calls current."""
    earlier = siteconfig.pin(home=home)
    try:
        assert [state for state, _, _ in installer.gate_entry_states(None)] == ["created"] * 7
        gate_installer.main(["--home", str(home)])
        data = gate_installer.read_settings()
        assert [state for state, _, _ in installer.gate_entry_states(data)] == ["current"] * 7

        data["hooks"]["SessionEnd"][0]["hooks"][0]["command"] = '"py" "D:/x/sweep_session.py"'
        del data["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"]
        data["hooks"]["Stop"] = data["hooks"]["Stop"][:1]
        states = {row[2] + "@" + row[0]: state
                  for state, row, _ in installer.gate_entry_states(data)}
        assert states == {
            "gate_production.py@PreToolUse": "replaced", "gate_prompt.py@UserPromptSubmit": "current",
            "usage_guard.py@UserPromptSubmit": "current", "usage_guard.py@PostToolUse": "current",
            "gate_stop.py@Stop": "current", "notify_finished.py@Stop": "created",
            "sweep_session.py@SessionEnd": "replaced"}
        siteconfig.settings_file().write_text(json.dumps(data), encoding="utf-8")
        gate_installer.main(["--home", str(home)])
        assert [state for state, _, _ in installer.gate_entry_states(
            gate_installer.read_settings())] == ["current"] * 7
    finally:
        siteconfig.pin(**earlier)


def test_an_entry_that_is_already_there_is_left_exactly_as_it_is_whatever_it_points_at(
        home, tmp_path, capsys):
    profile(home).mkdir()
    theirs = {"hooks": {
        "PostToolUse": [{"matcher": "Write", "hooks": [{
            "type": "command", "command": 'python3 "D:/somewhere/else/ai_tone_hook.py"'}]}],
        "PreToolUse": [{"hooks": [{
            "type": "command", "timeout": 3,
            "command": "\"py\" -X utf8 \"D:\\\\old\\\\gate_commit_pr_text.py\""}]}]}}
    (profile(home) / "settings.json").write_text(json.dumps(theirs, indent=2), encoding="utf-8")
    assert run(home, "--site", site_folder(tmp_path)) == 0
    hooks = settings_of(home)["hooks"]
    assert hooks["PostToolUse"][0] == theirs["hooks"]["PostToolUse"][0]
    assert hooks["PreToolUse"][0] == theirs["hooks"]["PreToolUse"][0]
    scripts = [entry[2] for entry in entries_of(home)]
    assert scripts.count("ai_tone_hook.py") == 1 and scripts.count("gate_commit_pr_text.py") == 1
    assert len(scripts) == 9
    assert capsys.readouterr().out.count("(left exactly as it is)") == 2


def test_a_hobby_home_that_gains_a_site_gets_the_two_hooks_and_the_sites_agent(
        home, tmp_path, capsys):
    run(home)
    hobby_site = (installed(home) / "site.json").read_text(encoding="utf-8")
    hobby_settings = (profile(home) / "settings.json").read_text(encoding="utf-8")
    generic = (profile(home) / "agents" / "recon.md").read_bytes()
    capsys.readouterr()

    assert run(home, "--site", site_folder(tmp_path)) == 0
    assert site_of(home)["tracker"]["kind"] == "ado"
    (site_backup,) = backups_of(installed(home) / "site.json")
    assert site_backup.read_text(encoding="utf-8") == hobby_site
    (settings_backup,) = backups_of(profile(home) / "settings.json")
    assert settings_backup.read_text(encoding="utf-8") == hobby_settings
    assert sorted(entries_of(home), key=str) == sorted(BASELINE + [TONE_ENTRY, COMMIT_ENTRY],
                                                       key=str)
    (agent_backup,) = backups_of(profile(home) / "agents" / "recon.md")
    assert agent_backup.read_bytes() == generic
    assert (profile(home) / "agents" / "recon.md").read_text(encoding="utf-8") == SITE_RECON
    out = capsys.readouterr().out
    assert "replaced      hooks/work/site.json (backup %s)" % site_backup.name in out
    assert "replaced      settings.json (backup %s)" % settings_backup.name in out
    assert "current       settings.json PreToolUse gate_production.py" in out
    assert "created       settings.json PreToolUse gate_commit_pr_text.py" in out


def test_a_site_that_stops_asking_for_a_hook_leaves_the_entry_and_says_so(
        home, tmp_path, capsys):
    run(home, "--site", site_folder(tmp_path))
    site = company_site()
    del site["tone"]["hook"]
    before = settings_of(home)
    capsys.readouterr()
    assert run(home, "--site", site_folder(tmp_path, site, name="second-site")) == 0
    assert settings_of(home) == before
    assert backups_of(profile(home) / "settings.json") == []
    assert ("not asked     settings.json PostToolUse ai_tone_hook.py (the site does not set "
            "tone.hook; the entry there is left alone)") in capsys.readouterr().out
    assert "hook" not in site_of(home)["tone"]


def test_a_changed_file_in_the_site_folder_is_copied_again_with_a_backup(home, tmp_path):
    folder = site_folder(tmp_path)
    run(home, "--site", folder)
    (folder / "house.md").write_text("the house rules, revised\n", encoding="utf-8")
    (folder / "agents" / "recon.md").write_text("the recon agent, revised\n", encoding="utf-8")
    (folder / "reference" / "new.md").write_text("a new note\n", encoding="utf-8")
    before = snapshot(home)

    assert run(home, "--site", folder) == 0
    site_dir = installed(home) / "site"
    assert (site_dir / "house.md").read_text(encoding="utf-8") == "the house rules, revised\n"
    (backup,) = backups_of(site_dir / "house.md")
    assert backup.read_text(encoding="utf-8") == "the house rules\n"
    assert (site_dir / "reference" / "new.md").is_file()
    assert (profile(home) / "agents" / "recon.md").read_text(encoding="utf-8") == (
        "the recon agent, revised\n")
    (agent_backup,) = backups_of(profile(home) / "agents" / "recon.md")
    assert agent_backup.read_text(encoding="utf-8") == SITE_RECON
    # The site file itself did not change, so it was not written or backed up.
    assert backups_of(installed(home) / "site.json") == []
    assert len(changed(before, snapshot(home))) == 7


def test_two_backups_of_one_file_in_the_same_second_do_not_land_on_each_other(
        tmp_path, monkeypatch):
    monkeypatch.setattr(gate_installer, "_stamp", lambda: "20260101-000000")
    path = tmp_path / "notes.md"
    path.write_text("first\n", encoding="utf-8")
    one = installer._backup(path)
    path.write_text("second\n", encoding="utf-8")
    two = installer._backup(path)
    assert (one.name, two.name) == ("notes.md.bak-20260101-000000", "notes.md.bak-20260101-000000-2")
    assert (one.read_text(encoding="utf-8"), two.read_text(encoding="utf-8")) == (
        "first\n", "second\n")


def test_the_installer_and_the_guide_hold_no_company_or_machine_name():
    # Kept under tests, which is where these names may stay.
    names = re.compile(
        r"jon\.eberly|sevencorners|prddb09|sdproddw|scprod|aqprodintegrations|prdsql"
        r"|\be20\b|\be21\b|\be50\b|Cornerstone|Axis Code|Business Intelligence"
        r"|Platform Engineering|\bcust\b|C:[\\/]+Git|C:[\\/]+Users", re.IGNORECASE)
    for name in ("install.py", "README.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        found = ["%s:%d %s" % (name, number, match.group(0))
                 for number, line in enumerate(text.splitlines(), 1)
                 for match in names.finditer(line)]
        assert found == []
    # The control: the same pattern over a file that keeps the names.
    kept = (ROOT / "work" / "tests" / "site_fixture.json").read_text(encoding="utf-8")
    assert {"sdproddw", "jon.eberly"} <= {m.group(0).lower() for m in names.finditer(kept)}


def test_the_tooling_root_written_to_the_site_file_is_this_checkout(home):
    run(home)
    assert site_of(home)["install"]["tooling_root"] == str(ROOT)
    assert gate_installer.TOOLING_ROOT == ROOT == installer.ROOT
    for name in ("desk", "work", "agents", "scripts", "commands"):
        assert (ROOT / name).is_dir()


@pytest.mark.parametrize("name", ["recon.md", "falsifier.md"])
def test_with_no_site_folder_named_an_agent_of_the_installed_sites_own_is_still_used(
        home, tmp_path, name):
    """The site folder copy is what decides, so a site whose folder is not at hand on a
    later run keeps its agent. Only a site file that holds an install section alone can be
    installed over with no --site, which is the case built here."""
    run(home)
    own = installed(home) / "site" / "agents" / name
    own.parent.mkdir(parents=True)
    own.write_text("this machine's own %s\n" % name, encoding="utf-8")
    assert run(home) == 0
    assert (profile(home) / "agents" / name).read_text(encoding="utf-8") == (
        "this machine's own %s\n" % name)
