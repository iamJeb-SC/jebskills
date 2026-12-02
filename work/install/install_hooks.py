"""Add the /work hooks to Jon's user settings, alongside the hooks already there.

Seven entries across five events as of 2026-09-21: the production gate, the prompt word
handler, the usage guard on both prompts and tool calls, the stop gate and the
finished-run toast, and the session end sweep. WANTED below is the list.

Replaces the managed settings install, which was defending against a deliberate bypass
rather than an accidental one and put an unusual file under Program Files for no benefit
the scope reset still wanted. Every other hook in this setup is user level.

Copies the five modules the hooks need, gate_production.py, gate_prompt.py, gate_stop.py,
action_class.py and run_record.py, into a fixed location outside any git working tree,
and points the three settings entries there rather than at the repository checkout. The
repository stays the source of truth that gets copied from; it is just no longer where
the settings entries point. Two commits fixing these hooks were invisible to a running
session because enforcement was wired to whatever branch happened to be checked out in
C:\\Git\\PowerBI at the time, so which rules applied changed with a `git checkout`.
Enforcement must not change when a branch changes, hence the copy.

The copy preserves the repository's own layout, action_class.py and run_record.py at the
top of INSTALLED and the three hook scripts one level down in an INSTALLED_HOOKS folder,
rather than flattening everything into one directory. gate_prompt.py and gate_stop.py
import their neighbour with `from hooks import gate_production as gate`, which only
resolves if a `hooks` package sits where they expect it; flattening the copy would break
that import at the installed location without touching either file's own source, which is
a worse failure than the one this change fixes. Copying `hooks/__init__.py` along with the
three scripts keeps that package real at the new location too.

Backs up first, appends rather than replacing, and preserves the file's other fifteen
top level keys and its non-ASCII content.

Deciding whether an entry already carries a script used to be a filename check, `script
in json.dumps(e)`, which is true whether the entry's command points at the installed
copy or somewhere else entirely, such as the repository checkout. On 2026-09-02 the
settings still pointed at the repository checkout and that check reported every event
"already carries gate_production.py, left alone" and rewrote nothing, while the summary
below printed the installed path as though the write had happened. The copy happened;
the repoint silently did not. The check now resolves the path each entry's command
actually names and compares it against the installed location, so an entry pointing
anywhere else is rewritten in place rather than left alone or duplicated, and the
summary re-reads the file after writing and prints the path each entry names, not the
one it was supposed to.
"""

import json
import shutil
from datetime import datetime
from pathlib import Path

SETTINGS = Path(r"C:\Users\jon.eberly\.claude\settings.json")
PY = '"C:/Users/Jon.Eberly/AppData/Local/Programs/Python/Launcher/py.exe"'
SOURCE = Path(r"C:/Git/PowerBI/_Tooling/work")
SOURCE_HOOKS = SOURCE / "hooks"
INSTALLED = Path(r"C:/Users/jon.eberly/.claude/hooks/work")
INSTALLED_HOOKS = INSTALLED / "hooks"

MODULES = ("action_class.py", "run_record.py", "policy.py", "readers.py",
           "preprod_store.py")
HOOK_PACKAGE_FILES = ("__init__.py", "gate_production.py", "gate_prompt.py",
                      "gate_stop.py", "sweep_session.py", "usage_state.py",
                      "usage_guard.py", "notify_finished.py", "show_toast.ps1")

# The SessionEnd entry is added alongside the journal's own session_end.py rather
# than in place of it. _find_entry matches on the script filename, so an event that
# already carries somebody else's hook keeps it and gains this one.
#
# One row per script and event rather than one per event, since UserPromptSubmit and
# Stop each carry two and usage_guard.py sits on two events. usage_guard.py runs after
# every tool call as well as on every prompt, because a /work run does its whole job
# inside one prompt. usage_guard.py and notify_finished.py get entries of their own instead of
# being folded into gate_prompt.py and gate_stop.py, so a failure in a warning or a
# toast cannot reach the hook that grants approvals or the one that blocks a stop.
WANTED = (
    ("PreToolUse", "Bash|PowerShell|Write|Edit|NotebookEdit|mcp__.*", "gate_production.py"),
    ("UserPromptSubmit", None, "gate_prompt.py"),
    ("UserPromptSubmit", None, "usage_guard.py"),
    ("PostToolUse", None, "usage_guard.py"),
    ("Stop", None, "gate_stop.py"),
    ("Stop", None, "notify_finished.py"),
    ("SessionEnd", None, "sweep_session.py"),
)


# The gate can spend up to twenty seconds on catalog lookups for one call, and then run
# its classification a second time for a spec record, so its entry gets a timeout well above
# the default rather than being killed mid-answer.
TIMEOUTS = {"gate_production.py": 45}


def entry(matcher, script):
    hook = {"type": "command",
            "command": '%s -X utf8 "%s"' % (PY, INSTALLED_HOOKS / script)}
    if script in TIMEOUTS:
        hook["timeout"] = TIMEOUTS[script]
    block = {"hooks": [hook]}
    if matcher:
        return {"matcher": matcher, **block}
    return block


def copy_modules():
    """Copy the classifier, the run record module and the three hooks into place.

    INSTALLED sits outside any git working tree on purpose, so the installed copy
    cannot go stale or change out from under a session just because someone ran
    `git checkout` in the repository it was copied from. The relative layout is kept
    identical to the repository's own, so the hooks' own imports need no change.
    """
    INSTALLED.mkdir(parents=True, exist_ok=True)
    INSTALLED_HOOKS.mkdir(parents=True, exist_ok=True)
    copied = []
    for name in MODULES:
        src = SOURCE / name
        if not src.exists():
            raise SystemExit("missing module: %s" % src)
        shutil.copy2(src, INSTALLED / name)
        copied.append(name)
    for name in HOOK_PACKAGE_FILES:
        src = SOURCE_HOOKS / name
        if not src.exists():
            raise SystemExit("missing hook package file: %s" % src)
        shutil.copy2(src, INSTALLED_HOOKS / name)
        copied.append("hooks/%s" % name)
    return copied


def _command_target(command):
    """The quoted script path a hook command actually names, resolved.

    A command looks like '<py> -X utf8 "<path>"'; the path is the text between
    the last pair of double quotes. Resolving it, rather than just reading off
    its filename, is what tells an entry already pointing at INSTALLED_HOOKS
    apart from one still pointing at the repository checkout or anywhere
    else: both name the same filename, but only one of them is where the
    hooks actually run from.
    """
    if '"' not in command:
        return None
    path_text = command.split('"')[-2]
    try:
        return Path(path_text).resolve()
    except (OSError, ValueError):
        return None


def _find_entry(existing, script):
    """The hook block, if any, whose command names this script by filename,
    wherever it currently points. Filename is the right thing to match on
    here: the whole point is to find the entry that names gate_production.py
    from the wrong place and correct it in place, not to skip it because it
    is not already the installed copy.
    """
    for e in existing:
        for h in e.get("hooks", []):
            command = h.get("command", "")
            target = _command_target(command)
            if target is not None and target.name == script:
                return h
    return None


def main():
    text = SETTINGS.read_text(encoding="utf-8")
    data = json.loads(text)

    backup = SETTINGS.with_name(
        "settings.json.bak-%s" % datetime.now().strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(SETTINGS, backup)
    print("backed up to %s" % backup.name)

    copied = copy_modules()
    print("copied %s to %s" % (", ".join(copied), INSTALLED))

    hooks = data.setdefault("hooks", {})
    for event, matcher, script in WANTED:
        existing = hooks.setdefault(event, [])
        wanted_path = (INSTALLED_HOOKS / script).resolve()
        found = _find_entry(existing, script)
        if found is None:
            existing.append(entry(matcher, script))
            print("added %s to %s" % (script, event))
            continue
        if script in TIMEOUTS and found.get("timeout") != TIMEOUTS[script]:
            found["timeout"] = TIMEOUTS[script]
            print("set the %s timeout to %d" % (script, TIMEOUTS[script]))
        if _command_target(found["command"]) == wanted_path:
            print("%s already points at the installed copy, left alone" % script)
            continue
        found["command"] = '%s -X utf8 "%s"' % (PY, INSTALLED_HOOKS / script)
        print("repointed %s to the installed copy" % script)

    SETTINGS.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")

    back = json.loads(SETTINGS.read_text(encoding="utf-8"))
    print("\ntop level keys preserved: %d before, %d after"
          % (len(data), len(back)))
    print("hook events now point at:")
    for event, entries in back.get("hooks", {}).items():
        # Another tool's hook may carry no double-quoted path at all. Nodeterm's
        # relay entry is a single-quoted shell test, and taking [-2] off a split
        # that produced one element raised IndexError and killed this summary
        # after the copy and the repoint had both already succeeded.
        pointers = []
        for e in entries:
            for h in e.get("hooks", []):
                cmd = h.get("command", "")
                parts = cmd.split('"')
                pointers.append(parts[-2] if len(parts) >= 3 else cmd[:60])
        print("  %-18s %s" % (event, ", ".join(pointers)))


if __name__ == "__main__":
    main()
