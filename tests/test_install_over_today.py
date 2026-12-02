"""The installer run over a home that looks like the work machine does today.

That home has settings whose hooks section already carries every entry, written at
different times with different slashes and another Python, three junctions pointing at
the folder the skills used to live in, the gate as it was last installed, older scripts
with their old test file beside them, and files that belong to other tools. The settings
below are written out here and are never read from a real profile.
"""

import json
import os
import shutil
import types

import pytest

from install_helpers import (
    HOOK_FILES, LINKS, ROOT, SCRIPTS, SITE_RECON, WINDOWS, all_backups, backups_of,
    installed, junction, link_target, profile, run, same_path, site_folder, snapshot)

pytestmark = pytest.mark.skipif(not WINDOWS, reason="a junction is a Windows link")

OLD = b"# as it was installed before this run\n"
OLD_TESTS = b"# the lint's old tests, which call what the lint no longer has\n"
OLD_RECON = b"the recon agent as it was\n"

# The shapes of the settings file on the machine this was written for: the tone lint
# written with forward slashes, the gate's entries with backslashes and a timeout on two
# of them, another tool's relay entry on every event as a single quoted shell test with no
# double quoted path in it, a journal's own entries on the session events, and top level
# keys that are nobody's business here. @HOME@ is the home with forward slashes and
# @HOME_BACK@ the same with backslashes, doubled as JSON wants them.
SETTINGS = r"""{
  "permissions": {
    "allow": [
      "Bash(az boards work-item show:*)",
      "Edit(@HOME_BACK@\\Backups\\**)"
    ],
    "deny": [
      "PowerShell"
    ],
    "defaultMode": "auto"
  },
  "model": "opus",
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "Write|Edit|NotebookEdit",
        "hooks": [
          {
            "type": "command",
            "command": "\"C:/Users/Some.Body/AppData/Local/Programs/Python/Launcher/py.exe\" -X utf8 \"@HOME@/.claude/scripts/ai_tone_hook.py\""
          }
        ]
      },
      {
        "hooks": [
          {
            "type": "command",
            "command": "\"C:/Users/Some.Body/AppData/Local/Programs/Python/Launcher/py.exe\" -X utf8 \"@HOME_BACK@\\.claude\\hooks\\work\\hooks\\usage_guard.py\""
          }
        ]
      },
      {
        "hooks": [
          {
            "type": "command",
            "command": "if [ -r '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh' ]; then sh '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh'; else cat >/dev/null 2>&1 || :; fi"
          }
        ]
      }
    ],
    "PreToolUse": [
      {
        "matcher": "Bash|PowerShell|Write|Edit|NotebookEdit|mcp__.*",
        "hooks": [
          {
            "type": "command",
            "command": "\"C:/Users/Some.Body/AppData/Local/Programs/Python/Launcher/py.exe\" -X utf8 \"@HOME_BACK@\\.claude\\hooks\\work\\hooks\\gate_production.py\"",
            "timeout": 45
          }
        ]
      },
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "\"C:/Users/Some.Body/AppData/Local/Programs/Python/Launcher/py.exe\" -X utf8 \"@HOME_BACK@\\.claude\\hooks\\work\\hooks\\gate_commit_pr_text.py\"",
            "timeout": 15
          }
        ]
      },
      {
        "hooks": [
          {
            "type": "command",
            "command": "if [ -r '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh' ]; then sh '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh'; else cat >/dev/null 2>&1 || :; fi"
          }
        ]
      }
    ],
    "UserPromptSubmit": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "\"C:/Users/Some.Body/AppData/Local/Programs/Python/Launcher/py.exe\" -X utf8 \"@HOME_BACK@\\.claude\\hooks\\work\\hooks\\gate_prompt.py\""
          }
        ]
      },
      {
        "hooks": [
          {
            "type": "command",
            "command": "\"C:/Users/Some.Body/AppData/Local/Programs/Python/Launcher/py.exe\" -X utf8 \"@HOME_BACK@\\.claude\\hooks\\work\\hooks\\usage_guard.py\""
          }
        ]
      },
      {
        "hooks": [
          {
            "type": "command",
            "command": "if [ -r '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh' ]; then sh '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh'; else cat >/dev/null 2>&1 || :; fi"
          }
        ]
      }
    ],
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "\"C:/Users/Some.Body/AppData/Local/Programs/Python/Launcher/py.exe\" -X utf8 \"@HOME_BACK@\\.claude\\hooks\\work\\hooks\\gate_stop.py\""
          }
        ]
      },
      {
        "hooks": [
          {
            "type": "command",
            "command": "\"C:/Users/Some.Body/AppData/Local/Programs/Python/Launcher/py.exe\" -X utf8 \"@HOME_BACK@\\.claude\\hooks\\work\\hooks\\notify_finished.py\""
          }
        ]
      },
      {
        "hooks": [
          {
            "type": "command",
            "command": "if [ -r '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh' ]; then sh '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh'; else cat >/dev/null 2>&1 || :; fi"
          }
        ]
      }
    ],
    "StopFailure": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "if [ -r '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh' ]; then sh '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh'; else cat >/dev/null 2>&1 || :; fi"
          }
        ]
      }
    ],
    "PermissionRequest": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "if [ -r '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh' ]; then sh '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh'; else cat >/dev/null 2>&1 || :; fi",
            "timeout": 600
          }
        ]
      }
    ],
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "\"C:\\Users\\Some.Body\\AppData\\Local\\Programs\\Python\\Launcher\\py.exe\" -X utf8 \"D:\\Reports\\_Journal\\scripts\\session_start.py\""
          }
        ]
      },
      {
        "hooks": [
          {
            "type": "command",
            "command": "if [ -r '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh' ]; then sh '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh'; else cat >/dev/null 2>&1 || :; fi"
          }
        ]
      }
    ],
    "SessionEnd": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "\"C:\\Users\\Some.Body\\AppData\\Local\\Programs\\Python\\Launcher\\py.exe\" -X utf8 \"D:\\Reports\\_Journal\\scripts\\session_end.py\""
          }
        ]
      },
      {
        "hooks": [
          {
            "type": "command",
            "command": "\"C:/Users/Some.Body/AppData/Local/Programs/Python/Launcher/py.exe\" -X utf8 \"@HOME_BACK@\\.claude\\hooks\\work\\hooks\\sweep_session.py\""
          }
        ]
      },
      {
        "hooks": [
          {
            "type": "command",
            "command": "if [ -r '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh' ]; then sh '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh'; else cat >/dev/null 2>&1 || :; fi"
          }
        ]
      }
    ],
    "SubagentStop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "if [ -r '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh' ]; then sh '@HOME_BACK@\\.relay\\agent-hooks\\relay.sh'; else cat >/dev/null 2>&1 || :; fi"
          }
        ]
      }
    ]
  },
  "statusLine": {
    "type": "command",
    "command": "C:/Users/Some.Body/AppData/Local/Programs/Python/Launcher/py.exe -3 @HOME@/.claude/statusline.py",
    "padding": 0,
    "refreshInterval": 30
  },
  "effortLevel": "xhigh",
  "theme": "dark"
}
"""


def settings_text(home):
    return (SETTINGS.replace("@HOME_BACK@", str(home).replace("\\", "\\\\"))
            .replace("@HOME@", home.as_posix()))


@pytest.fixture
def today(home, tmp_path):
    """The home as it stands today, and the folder its three links point at."""
    old = tmp_path / "reports-checkout" / "_Tooling"
    for name in ("desk", "desk/desk-board", "work"):
        (old / name).mkdir(parents=True, exist_ok=True)
        (old / name / "SKILL.md").write_text("the skill as it was in %s\n" % name,
                                             encoding="utf-8")
    prof = profile(home)
    junction(prof / "skills" / "desk", old / "desk")
    junction(prof / "skills" / "desk-board", old / "desk" / "desk-board")
    junction(prof / "skills" / "work", old / "work")
    (prof / "skills" / "grilling").mkdir()
    (prof / "skills" / "grilling" / "SKILL.md").write_text("another skill\n", encoding="utf-8")

    # The gate as it was last installed: no siteconfig and no site file yet.
    hooks = installed(home) / "hooks"
    hooks.mkdir(parents=True)
    for name in ("action_class.py", "policy.py", "preprod_store.py", "readers.py",
                 "run_record.py"):
        (installed(home) / name).write_bytes(OLD)
    for name in HOOK_FILES:
        (hooks / name).write_bytes(b"" if name == "__init__.py" else OLD)
    (hooks / "another_hook.py").write_bytes(b"# not this installer's\n")

    (prof / "scripts").mkdir()
    for name in SCRIPTS:
        (prof / "scripts" / name).write_bytes(OLD)
    (prof / "scripts" / "ai_tone_test.py").write_bytes(OLD_TESTS)
    (prof / "scripts" / "copy_last.ps1").write_bytes(b"# another script\n")

    (prof / "agents").mkdir()
    (prof / "agents" / "recon.md").write_bytes(OLD_RECON)
    (prof / "agents" / "falsifier.md").write_bytes((ROOT / "agents" / "falsifier.md").read_bytes())

    (prof / "commands").mkdir()
    (prof / "commands" / "ado-note.md").write_bytes(OLD)
    (prof / "commands" / "journal.md").write_bytes(b"another command\n")

    text = settings_text(home)
    (prof / "settings.json").write_text(text, encoding="utf-8")
    return types.SimpleNamespace(home=home, old=old, settings=text,
                                 folder=site_folder(tmp_path))


def old_targets_are_whole(today):
    for name in ("desk", "desk/desk-board", "work"):
        assert (today.old / name / "SKILL.md").read_text(encoding="utf-8") == (
            "the skill as it was in %s\n" % name)


def test_the_settings_written_out_here_have_the_shapes_they_claim(today):
    data = json.loads(today.settings)
    assert len(data["hooks"]) == 9
    relays = [hook["command"] for blocks in data["hooks"].values() for block in blocks
              for hook in block["hooks"] if '"' not in hook["command"]]
    assert len(relays) == 9
    assert str(today.home) in relays[0]


def test_a_site_install_with_relink_leaves_the_hooks_section_exactly_as_it_was(today, capsys):
    home = today.home
    prof = profile(home)
    assert run(home, "--site", today.folder, "--relink") == 0

    # Every entry was already there, so the settings file was not written at all.
    assert json.loads((prof / "settings.json").read_text(encoding="utf-8"))["hooks"] == (
        json.loads(today.settings)["hooks"])
    assert (prof / "settings.json").read_text(encoding="utf-8") == today.settings
    assert backups_of(prof / "settings.json") == []

    # The links point here now, and what they used to point at is still whole.
    for name, source in LINKS.items():
        assert same_path(link_target(prof / "skills" / name), source), name
    old_targets_are_whole(today)
    assert (prof / "skills" / "grilling" / "SKILL.md").read_text(encoding="utf-8") == (
        "another skill\n")

    # Each file that was replaced has its old bytes beside it.
    replaced = ([prof / "scripts" / name for name in SCRIPTS]
                + [prof / "commands" / "ado-note.md"]
                + [installed(home) / name for name in (
                    "action_class.py", "policy.py", "preprod_store.py", "readers.py",
                    "run_record.py")]
                + [installed(home) / "hooks" / name for name in HOOK_FILES
                   if name != "__init__.py"])
    for path in replaced:
        (backup,) = backups_of(path)
        assert backup.read_bytes() == OLD, path
        assert path.read_bytes() != OLD, path
    for name in SCRIPTS:
        assert (prof / "scripts" / name).read_bytes() == (ROOT / "scripts" / name).read_bytes()
    (backup,) = backups_of(prof / "agents" / "recon.md")
    assert backup.read_bytes() == OLD_RECON
    assert (prof / "agents" / "recon.md").read_text(encoding="utf-8") == SITE_RECON

    # The old test file was moved aside whole.
    assert not (prof / "scripts" / "ai_tone_test.py").exists()
    (aside,) = backups_of(prof / "scripts" / "ai_tone_test.py")
    assert aside.read_bytes() == OLD_TESTS

    # And nothing else has a backup: what was current, what was new, what is not ours.
    assert len(all_backups(home)) == len(replaced) + 2
    assert backups_of(prof / "agents" / "falsifier.md") == []
    assert backups_of(installed(home) / "hooks" / "__init__.py") == []
    assert (installed(home) / "siteconfig.py").read_bytes() == (
        ROOT / "work" / "siteconfig.py").read_bytes()
    assert json.loads((installed(home) / "site.json").read_text(encoding="utf-8"))[
        "tracker"]["kind"] == "ado"
    assert (installed(home) / "site" / "house.md").is_file()
    assert (installed(home) / "hooks" / "another_hook.py").read_bytes() == (
        b"# not this installer's\n")
    assert (prof / "scripts" / "copy_last.ps1").read_bytes() == b"# another script\n"
    assert (prof / "commands" / "journal.md").read_bytes() == b"another command\n"

    out = capsys.readouterr().out
    assert "relinked      skills/desk (was %s, now %s)" % (today.old / "desk", ROOT / "desk") in out
    assert "relinked      skills/work (was %s, now %s)" % (today.old / "work", ROOT / "work") in out
    assert "current       settings.json\n" in out
    assert ("current       settings.json PreToolUse gate_commit_pr_text.py "
            "(left exactly as it is)") in out
    assert "current       settings.json PostToolUse ai_tone_hook.py (left exactly as it is)" in out
    assert "replaced      scripts/ai_tone.py (backup ai_tone.py.bak-" in out
    assert "replaced      agents/recon.md (the site's own; backup recon.md.bak-" in out
    assert "current       agents/falsifier.md" in out
    assert "retired       scripts/ai_tone_test.py (" in out and "backup ai_tone_test.py.bak-" in out
    assert "created       hooks/work/siteconfig.py" in out
    assert "refused" not in out


def test_a_second_run_over_that_home_changes_nothing(today, capsys):
    run(today.home, "--site", today.folder, "--relink")
    before = snapshot(today.home)
    capsys.readouterr()
    assert run(today.home, "--site", today.folder, "--relink") == 0
    assert run(today.home, "--site", today.folder) == 0
    assert snapshot(today.home) == before
    assert capsys.readouterr().out.count("Nothing changed: every item was already current.") == 2
    old_targets_are_whole(today)


def test_without_relink_the_same_home_is_refused_at_the_links_and_nothing_is_written(
        today, capsys):
    before = snapshot(today.home)
    with pytest.raises(SystemExit) as stopped:
        run(today.home, "--site", today.folder)
    assert "3 item(s) refused, so nothing was changed" in str(stopped.value)
    assert snapshot(today.home) == before
    old_targets_are_whole(today)
    out = capsys.readouterr().out
    refused = [line for line in out.splitlines() if line.startswith("refused")]
    assert [line.split()[1] for line in refused] == ["skills/desk", "skills/desk-board",
                                                     "skills/work"]
    assert all("pass --relink" in line for line in refused)
    assert str(today.old / "desk" / "desk-board") in refused[1]
    assert "created" not in out and "replaced" not in out


def test_a_dry_run_with_relink_says_what_it_would_do_and_writes_nothing(today, capsys):
    before = snapshot(today.home)
    assert run(today.home, "--site", today.folder, "--relink", "--dry-run") == 0
    assert snapshot(today.home) == before
    for name in ("desk", "desk-board", "work"):
        assert not same_path(link_target(profile(today.home) / "skills" / name), LINKS[name])
    out = capsys.readouterr().out
    assert "will relink   skills/desk (was %s, now %s)" % (today.old / "desk", ROOT / "desk") in out
    assert "will replace  scripts/ai_tone.py (a backup will be kept beside it)" in out
    assert "will retire   scripts/ai_tone_test.py (" in out
    assert "will create   hooks/work/site.json" in out
    assert "current       settings.json\n" in out
    assert "Dry run: nothing was written." in out


def test_a_link_whose_target_is_gone_is_still_a_link_and_is_repointed(today):
    shutil.rmtree(today.old / "work")
    link = profile(today.home) / "skills" / "work"
    assert link_target(link) is not None and not link.exists()
    with pytest.raises(SystemExit):
        run(today.home, "--site", today.folder)
    assert run(today.home, "--site", today.folder, "--relink") == 0
    assert same_path(link_target(link), LINKS["work"])
    assert (link / "SKILL.md").is_file()


def test_a_link_that_already_points_here_is_left_alone_among_ones_that_do_not(
        today, capsys):
    link = profile(today.home) / "skills" / "desk"
    os.rmdir(str(link))
    junction(link, ROOT / "desk")
    assert run(today.home, "--site", today.folder, "--relink") == 0
    out = capsys.readouterr().out
    assert "current       skills/desk (points at %s)" % (ROOT / "desk") in out
    assert "relinked      skills/desk-board" in out
    assert (today.old / "desk" / "SKILL.md").is_file()
