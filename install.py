"""Install everything this repository holds into the user's .claude folder, in one run.

    py -X utf8 <repo>/install.py [--site DIR | --no-site] [--home DIR] [--dry-run] [--relink]

It works from any current directory. Where things go is asked of siteconfig, which answers
from the home folder, and where they come from is the folder this file stands in. --home
runs the whole install against another home folder, which is what the tests use and how a
fresh clone is proved without touching a real profile. From a test it refuses to run
without one.

Six things are installed, in this order.

The gate comes first and is the work installer's own job: the site file, the modules and
hooks under hooks/work, the copy of the site folder, and the seven settings entries. This
file calls work/install/install_hooks.py for each of those and writes none of them itself.
What it adds is a look beforehand, so a part that is already as it should be is not
written again and leaves no backup behind.

Then the skill links, desk, desk-board, work and brief under the skills folder, each a junction
to this checkout made the way desk/install.py makes one. A link that already points here
is left alone. Anything else at that path is refused, with one exception: with --relink a
junction or a symbolic link that points somewhere else is replaced, by removing the link
and never what it points at. A real folder at that path is never removed, with or without
the flag.

Then the two agent definitions, recon and falsifier. Where the site folder holds
agents/<name>.md, that file is installed in place of the generic one.

Then the scripts, the tone lint with its hook and the work item note script. They read
siteconfig and the site file, which is why the gate goes in before them. An older
ai_tone_test.py found in the scripts folder is renamed to a backup, because it calls a
function the lint no longer has.

Then the ado-note command.

Last, two settings entries a site may ask for: the tone lint after every file write when
tone.hook is true, and the commit and pull request text check before every shell command
when commit_text.hook is true. A machine with no site gets neither. An entry that is
already there is left exactly as it is, whatever it points at.

Two things stop a run that would leave the gate protecting less than it did. A real
install, one with no --home, is refused from a linked git worktree, because the folder the
installer stands in is recorded as the gate's own source and a worktree there left the
main checkout unprotected. And a run with no --site is refused over an installed gate that
has no site file, which is what a gate from before site files looks like, because it would
swap a gate that knew its production hosts for one that knows none; --no-site says that is
what is wanted. Both checks are the work installer's and are made here before anything is
written, in a dry run too.

Every check runs before the first write: the site, the settings file, the links and every
target path. If one fails the run stops with nothing changed. A file that already holds
the bytes it would be given is left untouched and reported as current. A file that differs
is copied to <name>.bak-<stamp> beside it before it is replaced. The run ends with one
line for each item, and a second run straight after a first changes nothing and says so.
--dry-run does every check, prints the same lines in the future tense and writes nothing
at all.
"""

import argparse
import contextlib
import fnmatch
import importlib.util
import io
import json
import os
import shutil
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WORK = ROOT / "work"
DESK = ROOT / "desk"
BRIEF = ROOT / "brief"

if str(WORK) not in sys.path:
    sys.path.insert(0, str(WORK))

import siteconfig  # noqa: E402


def _load(name, path):
    """Import one file under a name of its own.

    work/install is a folder, desk/install.py is a file and this file is a third thing
    called install, so none of the three can be imported by that name from here.
    """
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[name]
        raise
    return module


# The work installer. Loading it reads nothing from the home folder.
gate_installer = _load("jebskills_install_hooks", WORK / "install" / "install_hooks.py")

# The skill links: the name under the skills folder and the folder here it points at.
LINKS = (("desk", DESK), ("desk-board", DESK / "desk-board"), ("work", WORK),
         ("brief", BRIEF))
AGENTS = ("recon.md", "falsifier.md")
SCRIPTS = ("ai_tone.py", "ai_tone_hook.py", "ado_note.py")
# Left by an earlier install and no longer shipped. It imports the lint and calls a
# function the lint no longer has, so it is moved aside when it is found.
STALE_SCRIPTS = ("ai_tone_test.py",)
COMMANDS = ("ado-note.md",)

# The settings entries a site asks for: the site key, the event, the matcher, the script,
# whether the script runs from the scripts folder or the installed hooks, and the timeout.
OPTIONAL = (
    ("tone.hook", "PostToolUse", "Write|Edit|NotebookEdit", "ai_tone_hook.py", "scripts", None),
    ("commit_text.hook", "PreToolUse", "Bash", "gate_commit_pr_text.py", "hooks", 15),
)

# What a line says about an item once the run is over, and what a dry run says instead.
DONE = {"created": "created", "replaced": "replaced", "linked": "linked",
        "relinked": "relinked", "retired": "retired", "current": "current",
        "refused": "refused", "not asked": "not asked"}
PLANNED = dict(DONE, created="will create", replaced="will replace", linked="will link",
               relinked="will relink", retired="will retire")
UNCHANGED = ("current", "not asked")


class Item:
    """One thing the run looks at: a file, a link or a settings entry, and what becomes of it."""

    def __init__(self, state, what, detail="", **more):
        self.state = state
        self.what = what
        self.detail = detail
        # The name of the copy kept beside a replaced file, once there is one.
        self.backup = None
        # False for an item that is replaced inside a file which is backed up as a whole.
        self.own_backup = True
        self.__dict__.update(more)

    def line(self, dry):
        words = PLANNED if dry else DONE
        notes = [self.detail] if self.detail else []
        if self.state in ("replaced", "retired") and self.own_backup:
            if self.backup:
                notes.append("backup %s" % self.backup)
            elif dry:
                notes.append("a backup will be kept beside it")
        text = "%-13s %s" % (words[self.state], self.what)
        return text + (" (%s)" % "; ".join(notes) if notes else "")


@contextlib.contextmanager
def _site_pinned(site):
    """Answer siteconfig from this site for a moment, under the home it already answers with."""
    earlier = siteconfig.pin(site=site, home=siteconfig.home())
    try:
        yield
    finally:
        siteconfig.pin(**earlier)


def _desk_installer():
    """desk/install.py, for the helpers that read, compare and make a link.

    The desk reads its site as it loads, and the site file under the home may be the very
    thing this run is about to repair, so the caller loads it under the site the run has
    already checked.
    """
    added = str(DESK) not in sys.path
    if added:
        sys.path.insert(0, str(DESK))
    try:
        return _load("jebskills_desk_install", DESK / "install.py")
    finally:
        # The desk folder holds short module names, so it does not stay on the path.
        if added and str(DESK) in sys.path:
            sys.path.remove(str(DESK))


def _backup_path(path):
    """A dated name beside a file that nothing holds yet.

    The stamp is the work installer's and counts whole seconds, so a second backup of the
    same file inside one second takes a numbered name and never lands on the first.
    """
    base = "%s.bak-%s" % (path.name, gate_installer._stamp())
    backup, count = path.with_name(base), 1
    while os.path.lexists(str(backup)):
        count += 1
        backup = path.with_name("%s-%d" % (base, count))
    return backup


def _backup(path):
    """Copy a file beside itself under a dated name, and return the copy."""
    backup = _backup_path(path)
    shutil.copy2(path, backup)
    return backup


def _backups_of(path):
    return {found.name for found in path.parent.glob(path.name + ".bak-*")}


def _put(source, target):
    """Replace target with a copy of source, whole or not at all, and leave no staged file
    behind when the copy fails."""
    gate_installer.put_files([(source, target)])


def _in_the_way(target):
    """What stops a file being written at target, as text, or None when nothing does."""
    if target.is_dir():
        return "a folder is in the way at %s" % (target,)
    for parent in target.parents:
        if os.path.lexists(str(parent)):
            return None if parent.is_dir() else "%s is a file, not a folder" % (parent,)
    return None


def _read_only(target):
    """Why a file that is there cannot be replaced, as text, or None when it can.

    A read-only file is found here, before the first write, because the move that replaces
    it would otherwise fail part way through a run with some files new and some old.
    """
    if target.is_file() and not os.access(str(target), os.W_OK):
        return "%s is read-only, so it cannot be replaced" % (target,)
    return None


def _file_item(source, target, what, detail=""):
    """Where one file stands: missing, already the same bytes, or different."""
    if not source.is_file():
        return Item("refused", what, "the source %s is missing" % (source,))
    blocked = _in_the_way(target)
    if blocked:
        return Item("refused", what, blocked)
    if not target.is_file():
        state = "created"
    elif target.read_bytes() == source.read_bytes():
        state = "current"
    else:
        state = "replaced"
        blocked = _read_only(target)
        if blocked:
            return Item("refused", what, blocked)
    return Item(state, what, detail, source=source, target=target)


# --- the checks, which write nothing ---------------------------------------------------------

def _check_settings_shape(data):
    """Stop unless the hooks section is shaped the way every reader here takes it to be."""
    if data is None:
        return
    hooks = data.get("hooks", {})
    sound = isinstance(hooks, dict) and all(
        isinstance(blocks, list) and all(
            isinstance(block, dict) and isinstance(block.get("hooks", []), list)
            and all(isinstance(hook, dict) and isinstance(hook.get("command", ""), str)
                    for hook in block.get("hooks", []))
            for block in blocks)
        for blocks in hooks.values())
    if not sound:
        raise SystemExit(
            "%s has a hooks section this installer cannot read: every event must hold a "
            "list of entries, and every entry a list of hooks with a command. Nothing was "
            "changed." % (siteconfig.settings_file(),))


def _planned_site(site_folder, no_site=False):
    """The site file this run would write, as a dict, or an exit that says why it cannot.

    The checks are the work installer's own and are made here a first time because that
    installer makes them as it writes, and nothing may be written before the links and the
    other targets have been looked at too.
    """
    target = siteconfig.site_file()
    gate_installer.check_not_an_old_install(site_folder, no_site)
    if site_folder is None:
        if target.exists() and gate_installer._holds_more_than_install(target):
            raise SystemExit(
                "%s holds a site, or cannot be read, and this run names no --site. "
                "Installing without one would replace it with a file that names no "
                "production hosts, which switches the gate's protection of them off. Pass "
                "--site <dir> to install the site again. To go to an install with no site "
                "on purpose, delete that file first and then install with --no-site. "
                "Nothing was changed." % (target,))
        site = gate_installer.compose_site({})
    else:
        site = gate_installer.compose_site(gate_installer.read_site_folder(site_folder))
    gate_installer._checked(site)
    return site


def _asked(key):
    """Whether the pinned site sets a true or false key to true. Anything else stops the run."""
    value = siteconfig.get(key, False)
    if value is None:
        return False
    if not isinstance(value, bool):
        raise SystemExit("the site cannot be installed: %s must be true or false, found %r. "
                         "Nothing was changed." % (key, value))
    return value


def _plan_site(plan):
    target = siteconfig.site_file()
    what = "hooks/work/%s" % gate_installer.SITE_NAME
    blocked = _in_the_way(target)
    if blocked:
        site_item = Item("refused", what, blocked)
    elif not target.is_file():
        site_item = Item("created", what)
    else:
        try:
            held = json.loads(target.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, ValueError):
            held = None
        site_item = Item("current" if held == plan.site else "replaced", what)
        if site_item.state == "replaced" and _read_only(target):
            site_item = Item("refused", what, _read_only(target))
    if plan.site_folder is None:
        site_item.detail = "the install section only, since no --site was given"

    files = []
    if plan.site_folder is not None:
        for source in sorted(plan.site_folder.rglob("*")):
            relative = source.relative_to(plan.site_folder)
            top = relative.parts[0]
            # The work installer leaves out the site file itself and the additions notes.
            if top == gate_installer.SITE_NAME or fnmatch.fnmatch(
                    top, gate_installer.ADDITIONS_PATTERN):
                continue
            if source.is_file():
                files.append(_file_item(source, siteconfig.site_dir() / relative,
                                        "hooks/work/site/%s" % relative.as_posix()))
    return site_item, files


def _plan_modules():
    items = []
    for name in gate_installer.MODULES:
        items.append(_file_item(gate_installer.SOURCE / name, gate_installer.installed() / name,
                                "hooks/work/%s" % name))
    for name in gate_installer.HOOK_PACKAGE_FILES:
        items.append(_file_item(gate_installer.SOURCE_HOOKS / name,
                                gate_installer.installed_hooks() / name,
                                "hooks/work/hooks/%s" % name))
    return items


def gate_entry_states(data):
    """What the work installer would do to each of its seven entries, as (state, row, why).

    The state is created for an entry that is missing, replaced for one whose command
    points somewhere other than the installed copy or whose timeout is not the one asked
    for, and current otherwise. The rules are the work installer's, asked through its own
    helpers, so an entry is known by the script it runs whatever the slashes or the quoting.
    """
    hooks = (data or {}).get("hooks", {})
    states = []
    for row in gate_installer.WANTED:
        event, _matcher, script = row
        found = gate_installer._find_entry(hooks.get(event, []), script)
        wanted = (gate_installer.installed_hooks() / script).resolve()
        timeout = gate_installer.TIMEOUTS.get(script)
        if found is None:
            states.append(("created", row, ""))
        elif gate_installer._command_target(found["command"]) != wanted:
            states.append(("replaced", row, "repointed at the installed copy"))
        elif timeout is not None and found.get("timeout") != timeout:
            states.append(("replaced", row, "timeout set to %d" % timeout))
        else:
            states.append(("current", row, ""))
    return states


def _entry_item(state, event, script, detail="", **more):
    item = Item(state, "settings.json %s %s" % (event, script), detail, event=event, **more)
    # The settings file is backed up as a whole, on its own line.
    item.own_backup = False
    return item


def _plan_gate_entries(data):
    return [_entry_item(state, row[0], row[2], why)
            for state, row, why in gate_entry_states(data)]


def _plan_optional(data, asked):
    hooks = (data or {}).get("hooks", {})
    items = []
    for key, event, matcher, script, where, timeout in OPTIONAL:
        there = gate_installer._find_entry(hooks.get(event, []), script) is not None
        if not asked[key]:
            items.append(_entry_item(
                "not asked", event, script,
                "the site does not set %s%s" % (key, "; the entry there is left alone"
                                                if there else "")))
        elif there:
            items.append(_entry_item("current", event, script, "left exactly as it is"))
        else:
            block = gate_installer.entry(matcher, script)
            if where == "scripts":
                block["hooks"][0]["command"] = gate_installer.hook_command(
                    script, siteconfig.scripts_dir())
            if timeout is not None:
                block["hooks"][0]["timeout"] = timeout
            items.append(_entry_item("created", event, script, block=block))
    return items


def _plan_links(desk, relink):
    items = []
    for name, source in LINKS:
        link = siteconfig.skills_dir() / name
        what = "skills/%s" % name
        if not source.is_dir():
            items.append(Item("refused", what, "the source %s is not a folder" % (source,)))
            continue
        blocked = None if os.path.lexists(str(link)) else _in_the_way(link)
        pointed = desk.link_target(link)
        if blocked:
            items.append(Item("refused", what, blocked))
        elif pointed is not None and desk._same(pointed, source):
            items.append(Item("current", what, "points at %s" % (source,)))
        elif pointed is not None and relink:
            items.append(Item("relinked", what, "was %s, now %s" % (pointed, source),
                              source=source, link=link))
        elif pointed is not None:
            items.append(Item(
                "refused", what,
                "it is a link to %s; pass --relink to point it here, which removes the link "
                "and never what it points at" % (pointed,)))
        elif os.path.lexists(str(link)):
            kind = "folder" if link.is_dir() else "file"
            items.append(Item(
                "refused", what,
                "%s is a real %s, not a link, and is never removed; move it out of the way "
                "by hand" % (link, kind)))
        else:
            items.append(Item("linked", what, "points at %s" % (source,),
                              source=source, link=link))
    return items


def _agent_source(name, site_folder):
    """The agent definition to install: the site's own when it has one, else the generic one."""
    if site_folder is not None and (site_folder / "agents" / name).is_file():
        return site_folder / "agents" / name, "the site's own"
    installed = siteconfig.site_dir() / "agents" / name
    if installed.is_file():
        return installed, "the installed site's own"
    return ROOT / "agents" / name, ""


def _plan_agents(site_folder):
    items = []
    for name in AGENTS:
        source, whose = _agent_source(name, site_folder)
        items.append(_file_item(source, siteconfig.agents_dir() / name, "agents/%s" % name,
                                whose))
    return items


def _plan_scripts():
    items = [_file_item(ROOT / "scripts" / name, siteconfig.scripts_dir() / name,
                        "scripts/%s" % name) for name in SCRIPTS]
    for name in STALE_SCRIPTS:
        stale = siteconfig.scripts_dir() / name
        if stale.is_file():
            items.append(Item("retired", "scripts/%s" % name,
                              "no longer shipped, and it calls what the lint no longer has",
                              target=stale))
    return items


def _plan_commands():
    return [_file_item(ROOT / "commands" / name, siteconfig.claude_dir() / "commands" / name,
                       "commands/%s" % name) for name in COMMANDS]


def make_plan(site_folder, relink, no_site=False):
    """Everything the run would do, worked out without writing. Exits on a failed check."""
    plan = types.SimpleNamespace()
    plan.site_folder = None if site_folder is None else Path(site_folder).resolve()
    plan.settings = gate_installer.read_settings()
    _check_settings_shape(plan.settings)
    plan.site = _planned_site(plan.site_folder, no_site)
    plan.warnings = gate_installer.site_warnings(plan.site, plan.site_folder is not None)
    with _site_pinned(plan.site):
        try:
            asked = {row[0]: _asked(row[0]) for row in OPTIONAL}
        except siteconfig.SiteConfigError as err:
            raise SystemExit("the site cannot be installed: %s" % (err,))
        desk = _desk_installer()
    plan.desk = desk
    plan.site_item, plan.site_files = _plan_site(plan)
    plan.modules = _plan_modules()
    plan.gate_entries = _plan_gate_entries(plan.settings)
    plan.links = _plan_links(desk, relink)
    plan.agents = _plan_agents(plan.site_folder)
    plan.scripts = _plan_scripts()
    plan.commands = _plan_commands()
    plan.optional = _plan_optional(plan.settings, asked)

    entries = plan.gate_entries + plan.optional
    if plan.settings is None:
        state = "created"
    elif any(item.state not in UNCHANGED for item in entries):
        state = "replaced"
    else:
        state = "current"
    plan.settings_item = Item(state, "settings.json")
    if state == "replaced" and _read_only(siteconfig.settings_file()):
        plan.settings_item = Item("refused", "settings.json",
                                  _read_only(siteconfig.settings_file()))
    plan.settings_written = False
    plan.said = ""
    return plan


def items_of(plan):
    """Every item in the order the run takes them."""
    return ([plan.site_item] + plan.site_files + plan.modules + [plan.settings_item]
            + plan.gate_entries + plan.links + plan.agents + plan.scripts + plan.commands
            + plan.optional)


# --- the writes ------------------------------------------------------------------------------

def _back_up_replaced(items):
    for item in items:
        if item.state == "replaced":
            item.backup = _backup(item.target).name


def _changed(items):
    return any(item.state not in UNCHANGED for item in items)


def _apply_gate(plan):
    """The site file, the site folder copy, the modules and the seven entries.

    Each is the work installer's to write. A part that is already current is not handed to
    it, because it backs up and rewrites whatever it is given.
    """
    site_file = siteconfig.site_file()
    _back_up_replaced(plan.site_files)
    if plan.site_item.state != "current":
        before = _backups_of(site_file)
        gate_installer.write_site(None if plan.site_folder is None else str(plan.site_folder))
        made = sorted(_backups_of(site_file) - before)
        plan.site_item.backup = made[-1] if made else None
    elif _changed(plan.site_files):
        gate_installer.copy_site_folder(plan.site_folder, siteconfig.site_dir())

    settings = siteconfig.settings_file()
    _back_up_replaced(plan.modules)
    if _changed(plan.gate_entries):
        before = _backups_of(settings)
        gate_installer.install(plan.settings)
        made = sorted(_backups_of(settings) - before)
        plan.settings_item.backup = made[-1] if made else None
        plan.settings = gate_installer.read_settings()
        plan.settings_written = True
    elif _changed(plan.modules):
        gate_installer.copy_modules()
    siteconfig.reload()


def remove_link(desk, link):
    """Remove a junction or a symbolic link itself, and never what it points at.

    os.rmdir takes a junction away and leaves its target, and os.unlink does the same for
    a symbolic link. Neither is ever handed a path that is not a link: the path is read
    again here, straight before the call, and a real folder stops the run.
    """
    if desk.link_target(link) is None:
        raise SystemExit("refusing to remove %s: it is not a link" % (link,))
    if os.path.islink(str(link)):
        try:
            os.unlink(str(link))
        except OSError:
            # A symbolic link to a folder on Windows, on a Python that unlinks files only.
            os.rmdir(str(link))
    else:
        os.rmdir(str(link))


def _apply_links(plan):
    desk = plan.desk
    for item in plan.links:
        if item.state not in ("linked", "relinked"):
            continue
        if item.state == "relinked":
            remove_link(desk, item.link)
        item.link.parent.mkdir(parents=True, exist_ok=True)
        desk.make_link(item.source, item.link)
        made = desk.link_target(item.link)
        if made is None or not desk._same(made, item.source):
            raise SystemExit("the link at %s was made and does not point at %s"
                             % (item.link, item.source))


def _apply_files(items):
    """Retire, back up and copy one group of files. The copies of a group are staged
    together and then moved into place, so a script is never left beside an older copy of
    the module it imports because a later copy failed."""
    pairs = []
    for item in items:
        if item.state == "retired":
            aside = _backup_path(item.target)
            os.replace(item.target, aside)
            item.backup = aside.name
        elif item.state == "replaced":
            item.backup = _backup(item.target).name
            pairs.append((item.source, item.target))
        elif item.state == "created":
            pairs.append((item.source, item.target))
    gate_installer.put_files(pairs)


def _apply_optional(plan):
    wanted = [item for item in plan.optional if item.state == "created"]
    if not wanted:
        return
    settings = siteconfig.settings_file()
    data = plan.settings if plan.settings is not None else {}
    if settings.is_file() and not plan.settings_written:
        plan.settings_item.backup = _backup(settings).name
    hooks = data.setdefault("hooks", {})
    for item in wanted:
        hooks.setdefault(item.event, []).append(item.block)
    gate_installer.write_text_whole(
        settings, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    plan.settings = data
    plan.settings_written = True


def apply_plan(plan):
    """Do the writes, in the order the top of this file gives."""
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said):
            _apply_gate(plan)
    finally:
        plan.said = said.getvalue()
    _apply_links(plan)
    _apply_files(plan.agents)
    _apply_files(plan.scripts)
    _apply_files(plan.commands)
    _apply_optional(plan)


# --- the report ------------------------------------------------------------------------------

def _tally(items, dry):
    words = PLANNED if dry else DONE
    counts = {}
    for item in items:
        counts[item.state] = counts.get(item.state, 0) + 1
    return ", ".join("%d %s" % (counts[state], words[state]) for state in DONE if state in counts)


def run(args, worktree_note=None):
    plan = make_plan(args.site, args.relink, args.no_site)
    items = items_of(plan)
    print("Installing %s into %s" % (ROOT, siteconfig.claude_dir()))
    for line in ([worktree_note] if worktree_note else []) + plan.warnings:
        print(line)
    refused = [item for item in items if item.state == "refused"]
    if refused:
        for item in refused:
            print(item.line(args.dry_run))
        raise SystemExit("%d item(s) refused, so nothing was changed." % len(refused))

    if args.dry_run:
        for item in items:
            print(item.line(True))
        print("%s." % _tally(items, True))
        print("Dry run: nothing was written.")
        return 0

    try:
        apply_plan(plan)
    except OSError as err:
        # A file another program holds open cannot be seen by the checks. Every copy is
        # whole or absent and every replaced file has its backup, so the way out is the
        # same run again, which writes what is left and leaves the rest alone.
        raise SystemExit(
            "The run stopped part way: %s. Some files were written and some were not. Deal "
            "with what stopped it and run the installer again with the same arguments; it "
            "writes what is left and leaves what is already current alone." % (err,))
    finally:
        if plan.said.strip():
            print("The work installer said:")
            for line in plan.said.rstrip().splitlines():
                print(("    %s" % line).rstrip())
            print()
    for item in items:
        print(item.line(False))
    print("%s." % _tally(items, False))
    if not _changed(items):
        print("Nothing changed: every item was already current.")
    site = siteconfig.load()
    print("site: tracker %s, %d production host(s), tooling root %s"
          % (site["tracker"]["kind"], len(site["production"]["hosts"]),
             site["install"]["tooling_root"]))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="install.py",
        description="Install the gate, the skill links, the agents, the scripts and the "
                    "command into the user's .claude folder.")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--site", metavar="DIR",
                       help="a folder holding site.json, and optionally house.md, agents "
                            "and reference, installed as this machine's site")
    which.add_argument("--no-site", action="store_true",
                       help="say that a machine with no production hosts is what is wanted, "
                            "which an install over a gate with no site file has to be told")
    parser.add_argument("--home", metavar="DIR",
                        help="install against this home folder instead of the real one")
    parser.add_argument("--dry-run", action="store_true",
                        help="do every check, say what would be done and write nothing")
    parser.add_argument("--relink", action="store_true",
                        help="repoint a skill link that points somewhere else, by removing "
                             "the link and never what it points at")
    args = parser.parse_args(argv)

    if args.site is not None and not Path(args.site).is_dir():
        raise SystemExit("--site %s is not a folder" % (args.site,))
    if not args.home and os.environ.get(siteconfig.TEST_ENV):
        # A test that forgot --home would install into the real profile of whoever ran it.
        raise SystemExit("refusing to install into the real home folder from a test; "
                         "pass --home <dir>")

    # A real install from a linked worktree stops here, before the home is looked at.
    worktree_note = gate_installer.check_not_a_worktree(bool(args.home), ROOT)

    earlier = siteconfig.pin(home=Path(args.home).resolve()) if args.home else None
    try:
        return run(args, worktree_note)
    finally:
        if earlier is not None:
            siteconfig.pin(**earlier)


if __name__ == "__main__":
    sys.exit(main())
