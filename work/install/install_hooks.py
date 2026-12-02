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
how to do either thing on purpose. The install section also records the program a session
runs as, and only when that program is not in the standard place under the home folder
and the shell finds it somewhere else, which is how the gate comes to know it there.

Three refusals keep an install from leaving the gate protecting less than it did. A real
install, one with no --home, is not made from a linked git worktree, since the folder this
file stands in is recorded as the gate's own source and a worktree recorded there left the
main checkout's work and desk folders open to a run. An install with no --site is not made
over an installed gate that has no site file, which is what a gate from before site files
looks like: that gate carried its production hosts in its own code, and the one replacing
it would know none. --no-site says a machine with no production hosts is what is wanted.
And a site folder whose site.json writes a key twice is refused, because json keeps the
last and the first may have been the production hosts. A site that has a tracker and names
no production hosts is installed, with a line that starts warning: to say so.

Backs up first, appends rather than replacing, and preserves the settings file's other
top level keys and its non-ASCII content. A site file already there is backed up the same
way before it is replaced. Every file a hook imports or a session reads is written whole:
it is copied to a staged name beside its target and moved into place in one step, a group
of files is staged entirely before any of them is moved, and a staged file is removed when
the copy fails. That covers the modules and hook scripts, the site file, the copy of the
site folder and the settings file.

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
import time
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


# os.replace on Windows fails with PermissionError while another process holds the target
# open, which a hook does for a moment as it imports a module. A few short waits cover that.
_REPLACE_ATTEMPTS = 6
_REPLACE_WAIT = 0.05
STAGED_SUFFIX = ".tmp"


def _staged(target):
    return target.with_name(target.name + STAGED_SUFFIX)


def _discard(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _replace(staged, target):
    """Move a staged file onto its target, waiting out a reader that has the target open."""
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(staged, target)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(_REPLACE_WAIT * (attempt + 1))


def put_files(pairs):
    """Copy each (source, target) so that every target is wholly old or wholly new.

    A hook imports these files while a session is running, and a copy made straight onto
    the installed file could be read half written, or left half written by a failure. So
    every file is first copied to a staged name beside its target, and only when all of
    them are there is each moved into place, which replaces the target in one step. A
    failure while copying leaves every target as it was. A failure while moving leaves
    each target either as it was or replaced whole. No staged file is left behind either
    way.
    """
    pairs = [(Path(source), Path(target)) for source, target in pairs]
    staged = []
    try:
        for source, target in pairs:
            target.parent.mkdir(parents=True, exist_ok=True)
            staged.append((_staged(target), target))
            shutil.copy2(source, _staged(target))
        for temp, target in staged:
            _replace(temp, target)
    finally:
        for temp, _target in staged:
            _discard(temp)


def write_text_whole(target, text):
    """Write a text file so that a reader sees the old one or the new one, never part of one."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = _staged(target)
    try:
        temp.write_text(text, encoding="utf-8")
        _replace(temp, target)
    finally:
        _discard(temp)


def copy_modules():
    """Copy siteconfig, the classifier, the run record module and the hooks into place.

    The installed folder sits outside any git working tree on purpose, so the installed
    copy cannot go stale or change out from under a session just because someone ran
    `git checkout` in the repository it was copied from. The relative layout is kept
    identical to the repository's own, so the hooks' own imports need no change. The
    copy goes through put_files, so no installed file is ever half written.
    """
    target, target_hooks = installed(), installed_hooks()
    pairs, copied = [], []
    for name in MODULES:
        src = SOURCE / name
        if not src.exists():
            raise SystemExit("missing module: %s" % src)
        pairs.append((src, target / name))
        copied.append(name)
    for name in HOOK_PACKAGE_FILES:
        src = SOURCE_HOOKS / name
        if not src.exists():
            raise SystemExit("missing hook package file: %s" % src)
        pairs.append((src, target_hooks / name))
        copied.append("hooks/%s" % name)
    target.mkdir(parents=True, exist_ok=True)
    target_hooks.mkdir(parents=True, exist_ok=True)
    put_files(pairs)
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
        # Read the way siteconfig reads the installed file, so a key written twice is
        # refused here. json alone would keep the last of the two and install that.
        site = json.loads(source.read_text(encoding="utf-8-sig"),
                          object_pairs_hook=siteconfig._no_repeated_key)
    except FileNotFoundError:
        raise SystemExit("there is no %s in %s" % (SITE_NAME, folder))
    except siteconfig._RepeatedKey as err:
        raise SystemExit(
            "%s names the key %r twice in one object, and only the last of the two would "
            "be read, so which was meant cannot be told. Nothing was changed."
            % (source, err.args[0]))
    except (OSError, UnicodeError, ValueError) as err:
        raise SystemExit("%s could not be read as JSON: %s" % (source, err))
    if not isinstance(site, dict):
        raise SystemExit("%s must hold a JSON object" % (source,))
    return site


def _claude_on_path():
    """Where the shell finds a program called claude, or None. The seam the tests stub."""
    return shutil.which("claude")


def claude_image_elsewhere():
    """The Claude program's path when it is not where the gate looks by default, or None.

    The gate tells a session from a run by the program the session runs as, which it takes
    to be .local/bin/claude.exe under the home folder. That is right for the standard
    install. Only when that file is not there, and the shell finds a claude that is an
    .exe file somewhere else, is that path given back to be recorded as
    install.claude_image. In every other case nothing is recorded: the standard file is
    there, nothing called claude is found, or what is found is a script and not a program
    a process could be running as.
    """
    standard = siteconfig.home() / ".local" / "bin" / "claude.exe"
    if standard.exists():
        return None
    found = _claude_on_path()
    if not found:
        return None
    path = Path(found)
    if path.suffix.lower() != ".exe" or not path.is_file():
        return None
    return str(path)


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
    # A site folder may name the program itself, for one the shell does not find, and what
    # it says is kept. Otherwise the key is written only when the program was found
    # somewhere other than the standard place. Nothing is carried over from the site file
    # of an earlier install, so a value never outlives the program it named.
    if "claude_image" not in install:
        elsewhere = claude_image_elsewhere()
        if elsewhere:
            install["claude_image"] = elsewhere
    composed["install"] = install
    return composed


def worktree_main_checkout(folder):
    """What a folder's .git file says about it: None for a folder that is not a linked
    worktree, else the main checkout as a Path, or the gitdir text when that cannot be
    worked out.

    A clone has a .git folder. A linked worktree has a .git file holding one line,
    gitdir: <main checkout>/.git/worktrees/<name>, and that line is all that is read here.
    No git command is run.
    """
    marker = Path(folder) / ".git"
    if not marker.is_file():
        return None
    try:
        text = marker.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "a .git file that could not be read"
    pointed = ""
    for line in text.splitlines():
        if line.strip().lower().startswith("gitdir:"):
            pointed = line.split(":", 1)[1].strip()
            break
    if not pointed:
        return "a .git file with no gitdir line"
    gitdir = Path(pointed)
    if not gitdir.is_absolute():
        gitdir = Path(folder) / gitdir
    if gitdir.parent.name.lower() == "worktrees" and gitdir.parent.parent.name.lower() == ".git":
        return gitdir.parent.parent.parent
    return pointed


def check_not_a_worktree(home_given, folder=None):
    """Stop a real install that is run from a linked worktree. Returns a line to print, or None.

    The installer records the folder it stands in as the gate's own source. Run from a
    worktree, it recorded the worktree, and the installed gate then protected the
    worktree's work and desk folders and left the main checkout's open to a run. With
    --home the run is a test or a rehearsal against a home nobody's sessions read, so it
    goes ahead and says what it recorded.
    """
    folder = TOOLING_ROOT if folder is None else Path(folder)
    main = worktree_main_checkout(folder)
    if main is None:
        return None
    if isinstance(main, Path):
        where = "a git worktree of %s" % (main,)
        # The command comes last and has no full stop after it, so it can be copied whole.
        instead = ("Run the installer from the main checkout instead: "
                   "py -X utf8 %s" % (main / "install.py",))
    else:
        where = "not a main checkout: its .git is a file (%s)" % (main,)
        instead = "Run the installer from the main checkout instead."
    if home_given:
        return ("note: the tooling root recorded here, %s, is %s. Without --home this run "
                "stops, because a real install has to come from the main checkout."
                % (folder, where))
    raise SystemExit(
        "%s is %s. An install from here would record this folder as the gate's own source, "
        "and the gate would then protect its work and desk folders and leave the main "
        "checkout's unprotected. Nothing was changed. %s" % (folder, where, instead))


def check_not_an_old_install(site_folder, no_site):
    """Stop an install with no --site over a gate that has no site file. Returns nothing.

    A gate from before site files carried its production hosts in its own code. The
    installed folder then holds action_class.py and no site.json, and an install with no
    --site would replace that gate with one that reads its hosts from a site file holding
    none, with exit 0 and nobody told. A home with nothing installed is a fresh machine
    and is not stopped, and neither is one whose site file is already there.
    """
    if site_folder is not None or no_site:
        return
    if (installed() / "action_class.py").exists() and not siteconfig.site_file().exists():
        raise SystemExit(
            "%s holds an installed gate and no site file beside it, which is what a gate "
            "from before site files looks like. That gate carried its production hosts in "
            "its own code, and this run names no --site, so the gate it installs would "
            "protect no production host at all. Pass --site <folder> to give this machine "
            "its site. If a machine with no production hosts really is what is wanted, "
            "pass --no-site. Nothing was changed." % (installed(),))


def site_warnings(site, site_given):
    """Lines to print about a site that was given and looks unfinished. Never a refusal."""
    if not site_given:
        return []
    merged = siteconfig._merge(siteconfig.DEFAULTS, site)
    kind = str(merged["tracker"]["kind"] or "none").strip().lower()
    if kind != "none" and not merged["production"]["hosts"]:
        return ["warning: this site has a tracker (%s) and names no production hosts, so "
                "the gate will protect no host. If the machine has production hosts, add "
                "them to production.hosts in the site folder's site.json and install again."
                % (kind,)]
    return []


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
                "first and then install with --no-site. Nothing was changed." % (target,))
        site = compose_site({})
    else:
        site = compose_site(read_site_folder(site_folder))
    _checked(site)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        lines.append("backed up the site file to %s" % _backup(target).name)
    write_text_whole(target, json.dumps(site, indent=2, ensure_ascii=False) + "\n")
    lines.append("wrote %s%s" % (target, "" if site_folder is not None
                                 else ", holding the install section only"))
    if site_folder is not None:
        copied = copy_site_folder(Path(site_folder), siteconfig.site_dir())
        lines.append("copied %s to %s" % (", ".join(copied) or "nothing else",
                                          siteconfig.site_dir()))
    return lines


def copy_site_folder(folder, target):
    """Copy everything in a site folder but site.json and the additions notes.

    The house rules, the reference notes and the agent definitions are read by a session
    while it runs, so each file goes through put_files and is never seen half written.
    """
    copied, pairs = [], []
    for item in sorted(folder.iterdir()):
        if item.name == SITE_NAME or fnmatch.fnmatch(item.name, ADDITIONS_PATTERN):
            continue
        if item.is_dir():
            for source in sorted(item.rglob("*")):
                if source.is_dir():
                    (target / source.relative_to(folder)).mkdir(parents=True, exist_ok=True)
                else:
                    pairs.append((source, target / source.relative_to(folder)))
            (target / item.name).mkdir(parents=True, exist_ok=True)
            copied.append(item.name + "/")
        else:
            pairs.append((item, target / item.name))
            copied.append(item.name)
    if copied:
        target.mkdir(parents=True, exist_ok=True)
    put_files(pairs)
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

    # Whole or not at all: the harness reads this file for every session, and a settings
    # file cut short by a failed write would lose every hook on the machine.
    write_text_whole(settings, json.dumps(data, indent=2, ensure_ascii=False) + "\n")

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
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--site", metavar="DIR",
                       help="a folder holding site.json, installed as the site file; "
                            "everything else in it is copied to the installed site folder")
    which.add_argument("--no-site", action="store_true",
                       help="say that a machine with no production hosts is what is wanted, "
                            "which an install over a gate with no site file has to be told")
    parser.add_argument("--home", metavar="DIR",
                        help="install against this home folder instead of the real one")
    args = parser.parse_args(argv)

    if args.site is not None and not Path(args.site).is_dir():
        raise SystemExit("--site %s is not a folder" % (args.site,))
    if not args.home and os.environ.get(siteconfig.TEST_ENV):
        # A test that forgot --home would install into the real profile of whoever ran it.
        raise SystemExit("refusing to install into the real home folder from a test; "
                         "pass --home <dir>")
    # Before the home is looked at or anything is written. A real install from a worktree
    # stops here.
    worktree_note = check_not_a_worktree(bool(args.home))

    earlier = siteconfig.pin(home=Path(args.home).resolve()) if args.home else None
    try:
        # The site file first: a site that cannot be installed stops here, before the
        # settings file or the installed copy has been touched.
        check_not_an_old_install(args.site, args.no_site)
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
        if worktree_note:
            print(worktree_note)
        for line in site_warnings(site, args.site is not None):
            print(line)
    finally:
        if earlier is not None:
            siteconfig.pin(**earlier)
    return 0


if __name__ == "__main__":
    sys.exit(main())
