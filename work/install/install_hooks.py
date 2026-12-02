"""Add the /work hooks to the user settings, alongside the hooks already there, and write
the site file the hooks read.

Seven entries across five events as of 2026-09-21: the production gate, the prompt word
handler, the usage guard on both prompts and tool calls, the stop gate and the
finished-run toast, and the session end sweep. WANTED below is the list.

Replaces the managed settings install, which was defending against a deliberate bypass
rather than an accidental one and put an unusual file under Program Files for no benefit
the scope reset still wanted. Every other hook in this setup is user level.

Copies the modules the hooks need into a fixed location outside any git working tree, and
points the settings entries there rather than at the repository checkout. The repository
stays the source of truth that gets copied from; it is just no longer where the settings
entries point. Two commits fixing these hooks were invisible to a running session because
enforcement was wired to whatever branch happened to be checked out at the time, so which
rules applied changed with a `git checkout`. Enforcement must not change when a branch
changes, hence the copy.

The copy preserves the repository's own layout, the modules at the top of the installed
folder and the hook scripts one level down in a hooks folder, rather than flattening
everything into one directory. gate_prompt.py and gate_stop.py import their neighbour with
`from hooks import gate_production as gate`, which only resolves if a `hooks` package sits
where they expect it; flattening the copy would break that import at the installed
location without touching either file's own source, which is a worse failure than the one
this change fixes. Copying `hooks/__init__.py` along with the scripts keeps that package
real at the new location too.

Nothing here names a user or a checkout. Where things go is worked out from siteconfig,
which answers from the home folder: the settings file, the installed folder, the site file
and the site folder. Where they come from is the folder this file stands in. --home runs
the whole install against another home folder, which is what the tests use and how a fresh
clone is proved without touching a real profile.

The site file is written on every install. With --site <dir> it is that folder's site.json
plus an install section; every other file and folder there is copied to the installed
site folder, except the site.*.additions.json files, which are notes for whoever keeps
site.json and are not installed. With no --site the file holds the install section alone,
which is the hobby install: no tracker, no production hosts, no catalog. The install
section records the folder that holds desk and work, which is what the gate protects as
its own source, whether that folder is itself the root of a git checkout, and the Python
the hook commands are started with. The checkout question decides how a worktree copy of
the tooling is recognised: inside a larger repository it is a folder of the tooling root's
name in any worktree, and when the tooling root is the checkout root it is work and desk
directly inside a worktree named for the repository. An install with no
--site refuses to replace a site file that holds more than an install section, because
that would switch production protection off for a forgotten argument; the message says
how to do either thing on purpose.

Backs up first, appends rather than replacing, and preserves the settings file's other
top level keys and its non-ASCII content. A site file already there is backed up the same
way before it is replaced.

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

import argparse
import fnmatch
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent
SOURCE_HOOKS = SOURCE / "hooks"
# The folder that holds desk and work: two levels above the folder this file stands in.
TOOLING_ROOT = SOURCE.parent

if str(SOURCE) not in sys.path:
    sys.path.insert(0, str(SOURCE))

import siteconfig  # noqa: E402

MODULES = ("siteconfig.py", "action_class.py", "run_record.py", "policy.py", "readers.py",
           "preprod_store.py")
HOOK_PACKAGE_FILES = ("__init__.py", "gate_production.py", "gate_prompt.py",
                      "gate_stop.py", "sweep_session.py", "usage_state.py",
                      "usage_guard.py", "notify_finished.py", "show_toast.ps1",
                      "gate_commit_pr_text.py")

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

SITE_NAME = "site.json"
# Notes beside a site.json about keys a section added. They are for whoever keeps the
# site folder and are never installed.
ADDITIONS_PATTERN = "site.*.additions.json"


def installed():
    """Where the copy the hooks run from goes."""
    return siteconfig.installed_root()


def installed_hooks():
    return installed() / "hooks"


def python_command():
    """The Python the hook commands are started with, written with forward slashes.

    The py launcher under the user's local application data when it is there, since it
    outlives an upgrade of the interpreter behind it. Otherwise the interpreter running
    this installer.
    """
    local = os.environ.get("LOCALAPPDATA")
    if local:
        launcher = Path(local) / "Programs" / "Python" / "Launcher" / "py.exe"
        if launcher.is_file():
            return launcher.as_posix()
    return Path(sys.executable).as_posix()


def hook_command(script, folder=None):
    """The command a settings entry runs a script with, from the installed hooks folder
    unless another folder is named."""
    return '"%s" -X utf8 "%s"' % (python_command(), (folder or installed_hooks()) / script)


def entry(matcher, script):
    hook = {"type": "command", "command": hook_command(script)}
    if script in TIMEOUTS:
        hook["timeout"] = TIMEOUTS[script]
    block = {"hooks": [hook]}
    if matcher:
        return {"matcher": matcher, **block}
    return block


def copy_modules():
    """Copy siteconfig, the classifier, the run record module and the hooks into place.

    The installed folder sits outside any git working tree on purpose, so the installed
    copy cannot go stale or change out from under a session just because someone ran
    `git checkout` in the repository it was copied from. The relative layout is kept
    identical to the repository's own, so the hooks' own imports need no change.
    """
    target, target_hooks = installed(), installed_hooks()
    target.mkdir(parents=True, exist_ok=True)
    target_hooks.mkdir(parents=True, exist_ok=True)
    copied = []
    for name in MODULES:
        src = SOURCE / name
        if not src.exists():
            raise SystemExit("missing module: %s" % src)
        shutil.copy2(src, target / name)
        copied.append(name)
    for name in HOOK_PACKAGE_FILES:
        src = SOURCE_HOOKS / name
        if not src.exists():
            raise SystemExit("missing hook package file: %s" % src)
        shutil.copy2(src, target_hooks / name)
        copied.append("hooks/%s" % name)
    return copied


def _stamp():
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _backup(path):
    """Copy a file beside itself under a dated name, and return the copy."""
    backup = path.with_name("%s.bak-%s" % (path.name, _stamp()))
    shutil.copy2(path, backup)
    return backup


def read_site_folder(folder):
    """The site a folder's site.json holds, as a dict, or an exit that says what is wrong."""
    source = Path(folder) / SITE_NAME
    try:
        site = json.loads(source.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise SystemExit("there is no %s in %s" % (SITE_NAME, folder))
    except (OSError, UnicodeError, ValueError) as err:
        raise SystemExit("%s could not be read as JSON: %s" % (source, err))
    if not isinstance(site, dict):
        raise SystemExit("%s must hold a JSON object" % (source,))
    return site


def compose_site(site):
    """A site with the install section this install worked out laid over it."""
    composed = dict(site)
    install = composed.get("install")
    install = dict(install) if isinstance(install, dict) else {}
    install["tooling_root"] = str(TOOLING_ROOT)
    # A checkout root has a .git entry of its own, a folder in a clone and a file in a
    # worktree. Asked once here, so the hooks never have to ask the filesystem.
    install["tooling_is_checkout"] = (TOOLING_ROOT / ".git").exists()
    install["python"] = python_command()
    composed["install"] = install
    return composed


def _checked(site):
    """Raise SystemExit unless siteconfig would accept this site, before anything is written."""
    earlier = siteconfig.pin(site=site, home=siteconfig.home())
    try:
        siteconfig.load()
    except siteconfig.SiteConfigError as err:
        raise SystemExit("the site cannot be installed: %s" % (err,))
    finally:
        siteconfig.pin(**earlier)


def _holds_more_than_install(path):
    """Whether an installed site file says anything beyond its install section.

    A file that cannot be read counts as holding more, since nobody can say it does not.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        return True
    return not isinstance(data, dict) or any(key != "install" for key in data)


def write_site(site_folder):
    """Write the site file, and copy the rest of a site folder beside it.

    Returns the lines to print. The site is checked before anything is written, and a site
    file already there is backed up before it is replaced.
    """
    lines = []
    target = siteconfig.site_file()
    if site_folder is None:
        if target.exists() and _holds_more_than_install(target):
            raise SystemExit(
                "%s holds a site, or cannot be read, and installing with no --site would "
                "replace it with a file that names no production hosts, which switches "
                "the gate's protection of them off. Pass --site <dir> to install a site "
                "again. To go to an install with no site on purpose, delete that file "
                "first. Nothing was changed." % (target,))
        site = compose_site({})
    else:
        site = compose_site(read_site_folder(site_folder))
    _checked(site)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        lines.append("backed up the site file to %s" % _backup(target).name)
    staged = target.with_name(target.name + ".tmp")
    staged.write_text(json.dumps(site, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(staged, target)
    lines.append("wrote %s%s" % (target, "" if site_folder is not None
                                 else ", holding the install section only"))
    if site_folder is not None:
        copied = copy_site_folder(Path(site_folder), siteconfig.site_dir())
        lines.append("copied %s to %s" % (", ".join(copied) or "nothing else",
                                          siteconfig.site_dir()))
    return lines


def copy_site_folder(folder, target):
    """Copy everything in a site folder but site.json and the additions notes."""
    copied = []
    for item in sorted(folder.iterdir()):
        if item.name == SITE_NAME or fnmatch.fnmatch(item.name, ADDITIONS_PATTERN):
            continue
        target.mkdir(parents=True, exist_ok=True)
        if item.is_dir():
            shutil.copytree(item, target / item.name, dirs_exist_ok=True)
            copied.append(item.name + "/")
        else:
            shutil.copy2(item, target / item.name)
            copied.append(item.name)
    return copied


def _command_target(command):
    """The quoted script path a hook command actually names, resolved.

    A command looks like '<py> -X utf8 "<path>"'; the path is the text between
    the last pair of double quotes. Resolving it, rather than just reading off
    its filename, is what tells an entry already pointing at the installed hooks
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


def read_settings():
    """The settings file as a dict, or None when the profile has never had one.

    Read before anything is written, so a settings file that does not parse stops the
    install with the site file and the installed copy still as they were.
    """
    settings = siteconfig.settings_file()
    if not settings.exists():
        return None
    try:
        data = json.loads(settings.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as err:
        raise SystemExit("%s could not be read as JSON, so nothing was installed: %s"
                         % (settings, err))
    if not isinstance(data, dict):
        raise SystemExit("%s does not hold a JSON object, so nothing was installed"
                         % (settings,))
    return data


def install(data):
    """Copy the modules and wire the entries, against whatever home siteconfig answers with.

    data is what read_settings returned.
    """
    settings = siteconfig.settings_file()
    if data is not None:
        print("backed up to %s" % _backup(settings).name)
    else:
        # A profile that has never had a settings file, which is what a fresh machine is.
        data = {}
        settings.parent.mkdir(parents=True, exist_ok=True)
        print("no settings file at %s yet, so one is written" % settings)

    copied = copy_modules()
    print("copied %s to %s" % (", ".join(copied), installed()))

    hooks = data.setdefault("hooks", {})
    for event, matcher, script in WANTED:
        existing = hooks.setdefault(event, [])
        wanted_path = (installed_hooks() / script).resolve()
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
        found["command"] = hook_command(script)
        print("repointed %s to the installed copy" % script)

    settings.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")

    back = json.loads(settings.read_text(encoding="utf-8"))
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


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="install_hooks.py",
        description="Install the /work hooks into the user settings and write the site "
                    "file they read.")
    parser.add_argument("--site", metavar="DIR",
                        help="a folder holding site.json, installed as the site file; "
                             "everything else in it is copied to the installed site folder")
    parser.add_argument("--home", metavar="DIR",
                        help="install against this home folder instead of the real one")
    args = parser.parse_args(argv)

    if args.site is not None and not Path(args.site).is_dir():
        raise SystemExit("--site %s is not a folder" % (args.site,))
    if not args.home and os.environ.get(siteconfig.TEST_ENV):
        # A test that forgot --home would install into the real profile of whoever ran it.
        raise SystemExit("refusing to install into the real home folder from a test; "
                         "pass --home <dir>")

    earlier = siteconfig.pin(home=Path(args.home).resolve()) if args.home else None
    try:
        # The site file first: a site that cannot be installed stops here, before the
        # settings file or the installed copy has been touched.
        data = read_settings()
        site_lines = write_site(args.site)
        install(data)
        for line in site_lines:
            print(line)
        siteconfig.reload()
        site = siteconfig.load()
        print("site: tracker %s, %d production host(s), tooling root %s"
              % (site["tracker"]["kind"], len(site["production"]["hosts"]),
                 site["install"]["tooling_root"]))
    finally:
        if earlier is not None:
            siteconfig.pin(**earlier)
    return 0


if __name__ == "__main__":
    sys.exit(main())
