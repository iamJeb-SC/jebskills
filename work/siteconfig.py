"""The one place machine and employer values come from.

desk and work used to carry a user name, a home folder, a tracker address and a list of
production hosts as literals. They ask this module instead, and it answers from two
sources. The user's home folder decides where the installed hooks, the state store and
the settings file live. The site file, site.json beside the installed hooks, holds what
an employer or a machine adds on top of DEFAULTS: the tracker, the production hosts, the
catalog, the desk root, the canvas shim and what the installer recorded. Only the
standard library is imported and nothing from desk or work, so a hook can load this from
the installed folder, and nothing here is specific to Windows, so it imports anywhere.

A missing site file is not an error. It is the hobby install, which has no tracker, no
production hosts and no catalog, and load() answers with DEFAULTS. A site file that is
there but damaged is an error: load() and get() raise SiteConfigError when the file
cannot be read, is not valid JSON, is not an object, or fails the check below. The two
cases are kept apart because DEFAULTS protects nothing. On a machine that has a site
file, answering a damaged one with DEFAULTS would empty the production host list and
switch the gate's protection off with nobody told, so a caller in the gate treats the
error as a refusal and never as hobby mode. Only a file that was never installed means
there is nothing to protect, and a machine whose installed site folder still holds files
while the site file beside it is gone is not that: it lost its site file, and that
raises too.

The check is strict about the sections this code reads, because each of these was
measured loading without complaint and leaving the gate with no production hosts: a key
spelled production.host, a section spelled Production, a host list holding only blanks,
and a production section written twice. The sections in _SHAPES are known and their keys
are closed. A key such a section does not take raises, each key has a type, a list of
text may hold no blank entry, and the keys of an object valued setting may not be blank.
A top level section whose name is a known one in another case raises. An object that
repeats a key raises, at any depth. Any other top level section is a site's own: it is
kept as it is and never checked, and is read with get("section.key", default).

The merge is deep. An object in the site file is merged into the default object key by
key, and a list or a scalar replaces the default outright. A known key DEFAULTS does not
name has no default: it is absent until a site sets it.

load() reads the file once per process and hands back a fresh copy on every call, so one
caller cannot change what the next one sees. reload() drops what was read.

pin() and unpin() are for tests, which must never read the real home folder. pin()
replaces what load() and home() return in this process. A hook started as a child process
is pinned through the environment variable JEBSKILLS_SITE_PIN, which names a JSON file of
the form {"home": "...", "site": {...}}, and that variable is honoured only while
PYTEST_CURRENT_TEST is also set, so a value left behind in a shell cannot redirect a real
hook. A pin made with pin() wins over the variable. Nothing else in the environment
changes what load() returns. DESK_ROOT still moves the desk root, as it did before this
module existed, and APPDATA is where the canvas shim is looked for.
"""

import copy
import json
import os
from pathlib import Path

# Hobby mode: what load() returns when no site file is installed.
DEFAULTS = {
    "tracker": {"kind": "none", "org": None, "owner": None, "project_team": {},
                "no_unattended_move": []},
    "production": {"hosts": [], "always": {}, "preprod_hosts": [], "refused_schemas": []},
    "catalog": {"repo": None, "targets": [], "default_target": None},
    "desk": {"root": None},
    "canvas": {"shim": None},
    "install": {"tooling_root": None, "python": None},
}

PIN_ENV = "JEBSKILLS_SITE_PIN"
TEST_ENV = "PYTEST_CURRENT_TEST"
DESK_ROOT_ENV = "DESK_ROOT"

# Where nodeterm keeps its canvas shim, below the roaming application data folder.
SHIM_PARTS = ("node-terminal", "canvas-control", "nodeterm.sh")


class SiteConfigError(Exception):
    """The site file, or a pin standing in for it, is there and cannot be trusted."""


def _kind(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true or false"
    if isinstance(value, str):
        return "a string"
    if isinstance(value, (int, float)):
        return "a number"
    if isinstance(value, list):
        return "a list"
    if isinstance(value, dict):
        return "an object"
    return type(value).__name__


# Each check below answers None for a value of the right type and, for any other, says
# what it found, down to the first member that is wrong.
def _text(value):
    return None if isinstance(value, str) else _kind(value)


def _text_or_null(value):
    return None if value is None or isinstance(value, str) else _kind(value)


def _flag(value):
    return None if isinstance(value, bool) else _kind(value)


def _blank(text):
    """What to call a string with nothing in it, or None for one that holds something."""
    if text.strip():
        return None
    return "an empty string" if text == "" else "a string of spaces only"


def _text_list(value):
    if not isinstance(value, list):
        return _kind(value)
    for item in value:
        if not isinstance(item, str):
            return "a list holding %s" % (_kind(item),)
        if _blank(item):
            # A blank host or schema names nothing, so a list of them protects nothing.
            return "a list holding %s" % (_blank(item),)
    return None


def _blank_key(value):
    for key in value:
        if not isinstance(key, str) or _blank(key):
            return "an object with a blank key"
    return None


def _text_map(value):
    if not isinstance(value, dict):
        return _kind(value)
    for key, item in value.items():
        if not isinstance(item, str):
            return "an object whose %r is %s" % (key, _kind(item))
    return _blank_key(value)


def _list_map(value):
    if not isinstance(value, dict):
        return _kind(value)
    for key, item in value.items():
        wrong = _text_list(item)
        if wrong:
            return "an object whose %r is %s" % (key, wrong)
    return _blank_key(value)


_TEXT = ("a string", _text)
_TEXT_OR_NULL = ("a string or null", _text_or_null)
_TEXT_LIST = ("a list of strings", _text_list)
_TEXT_MAP = ("an object of strings", _text_map)
_LIST_MAP = ("an object of string lists", _list_map)
_FLAG = ("true or false", _flag)

# The sections this code reads, the keys each one takes and the type each key has to hold.
# Every key in DEFAULTS is here, which a test checks, and so is every other key the code
# reads with get(): those have no default and are absent until a site sets them. A key a
# section does not list is refused, since a misspelt key would otherwise load as nothing.
_SHAPES = {
    "tracker": {"kind": _TEXT, "org": _TEXT_OR_NULL, "owner": _TEXT_OR_NULL,
                "project_team": _TEXT_MAP, "no_unattended_move": _TEXT_LIST},
    "production": {"hosts": _TEXT_LIST, "always": _LIST_MAP, "preprod_hosts": _TEXT_LIST,
                   "refused_schemas": _TEXT_LIST, "preprod_databases": _TEXT_MAP,
                   "read_helpers": _TEXT_LIST},
    "catalog": {"repo": _TEXT_OR_NULL, "targets": _TEXT_LIST,
                "default_target": _TEXT_OR_NULL},
    "desk": {"root": _TEXT_OR_NULL, "house_required": _FLAG},
    "canvas": {"shim": _TEXT_OR_NULL},
    "install": {"tooling_root": _TEXT_OR_NULL, "tooling_is_checkout": _FLAG,
                "python": _TEXT_OR_NULL, "claude_image": _TEXT_OR_NULL},
    "tone": {"strict_repos": _TEXT_LIST, "hook": _FLAG},
    "commit_text": {"hook": _FLAG, "strict_clones": _TEXT_LIST,
                    "strict_repo_ids": _TEXT_LIST},
}
_KNOWN_SECTIONS = {name.lower(): name for name in _SHAPES}

_MISSING = object()

# What pin() set, or None. site is None when only the home is pinned.
_PIN = None
_PIN_COUNT = 0
# The pin file last read through PIN_ENV, as (the variable's value, the pin).
_ENV_PIN = None
# The merged site last built, as (what it was built from, the dict).
_CACHE = None


def _check(site, source):
    """Raise SiteConfigError unless site is an object whose known sections are sound.

    A known section has to be spelled as _SHAPES spells it, hold only the keys it takes,
    and hold the right type in each. A section _SHAPES does not name is a site's own and
    is not looked at.
    """
    if not isinstance(site, dict):
        raise SiteConfigError("%s must hold a JSON object, found %s" % (source, _kind(site)))
    for section in site:
        if section in _SHAPES or not isinstance(section, str):
            continue
        meant = _KNOWN_SECTIONS.get(section.strip().lower())
        if meant:
            raise SiteConfigError(
                "%s: the section %r must be spelled %r, exactly and in lower case; as it "
                "is written nothing in it would be read" % (source, section, meant))
    for section, keys in _SHAPES.items():
        if section not in site:
            continue
        block = site[section]
        if not isinstance(block, dict):
            raise SiteConfigError("%s: %s must be an object, found %s"
                                  % (source, section, _kind(block)))
        for key in block:
            if key not in keys:
                raise SiteConfigError(
                    "%s: %s has no key %r, so it would be read as nothing; the keys %s "
                    "takes are %s" % (source, section, key, section, ", ".join(keys)))
        for key, (wanted, wrong) in keys.items():
            if key not in block:
                continue
            found = wrong(block[key])
            if found:
                raise SiteConfigError("%s: %s.%s must be %s, found %s"
                                      % (source, section, key, wanted, found))


def _merge(base, over):
    """base with over laid on top: objects merge key by key, anything else replaces."""
    merged = copy.deepcopy(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


class _RepeatedKey(ValueError):
    """An object in the file names one key twice."""


def _no_repeated_key(pairs):
    """The object a JSON parser hands over, refused when it names a key twice.

    json keeps the last of two keys with one name and says nothing, so a second production
    section lower down the file, an empty one included, would quietly replace the first.
    """
    found = {}
    for key, value in pairs:
        if key in found:
            raise _RepeatedKey(key)
        found[key] = value
    return found


def _read_json(path, source, missing_is_fine):
    """The parsed file, or _MISSING for a file that is not there when that is allowed."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        if missing_is_fine:
            return _MISSING
        raise SiteConfigError("%s does not exist" % (source,))
    except (OSError, UnicodeError) as exc:
        raise SiteConfigError("%s could not be read: %s" % (source, exc))
    try:
        return json.loads(text, object_pairs_hook=_no_repeated_key)
    except _RepeatedKey as exc:
        raise SiteConfigError(
            "%s names the key %r twice in one object, and only the last of the two would "
            "be read, so which was meant cannot be told" % (source, exc.args[0]))
    except (ValueError, RecursionError) as exc:
        raise SiteConfigError("%s is not valid JSON: %s" % (source, exc))


def _holds_a_file(folder):
    """Whether a folder is there and has at least one file in it, at any depth.

    A folder that is there and cannot be listed counts as holding one, since nobody can say
    it is empty.
    """
    try:
        entries = list(os.scandir(str(folder)))
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    for entry in entries:
        try:
            if not entry.is_dir(follow_symlinks=False):
                return True
        except OSError:
            return True
    return any(_holds_a_file(entry.path) for entry in entries)


def _env_pin():
    """The pin the environment names, or None. Read only while a test is running."""
    global _ENV_PIN
    name = os.environ.get(PIN_ENV)
    if not name or not os.environ.get(TEST_ENV):
        return None
    if _ENV_PIN is None or _ENV_PIN[0] != name:
        source = "the pin file %s" % (name,)
        data = _read_json(name, source, missing_is_fine=False)
        if not isinstance(data, dict):
            raise SiteConfigError("%s must hold a JSON object, found %s"
                                  % (source, _kind(data)))
        pinned_home = data.get("home")
        if pinned_home is not None and (not isinstance(pinned_home, str) or not pinned_home):
            found = "an empty string" if pinned_home == "" else _kind(pinned_home)
            raise SiteConfigError("%s: home must be a path or null, found %s" % (source, found))
        _ENV_PIN = (name, {"site": data.get("site"),
                           "home": None if pinned_home is None else Path(pinned_home),
                           "key": ("env", name), "source": source})
    return _ENV_PIN[1]


def _active_pin():
    return _PIN if _PIN is not None else _env_pin()


def home():
    """The user's home folder, Path.home() unless a test pinned another."""
    active = _active_pin()
    if active is not None and active["home"] is not None:
        return active["home"]
    return Path.home()


def claude_dir():
    return home() / ".claude"


def installed_root():
    """Where the installer puts the copy of work that the hooks run from."""
    return claude_dir() / "hooks" / "work"


def state_root():
    """The state store: run records, approval markers and declarations."""
    return claude_dir() / "state" / "work"


def settings_file():
    return claude_dir() / "settings.json"


def scripts_dir():
    return claude_dir() / "scripts"


def skills_dir():
    return claude_dir() / "skills"


def agents_dir():
    return claude_dir() / "agents"


def site_file():
    """The site file. It sits beside the installed hooks and is missing in hobby mode."""
    return installed_root() / "site.json"


def site_dir():
    """Where the rest of a site's files are installed: house rules, reference, agents."""
    return installed_root() / "site"


def _merged():
    """DEFAULTS with the site laid on top, built once per source. Callers hand out copies."""
    global _CACHE
    active = _active_pin()
    if active is not None and active["site"] is not None:
        key, source, site = active["key"], active["source"], active["site"]
        if _CACHE is not None and _CACHE[0] == key:
            return _CACHE[1]
    else:
        path = site_file()
        key = ("file", str(path))
        if _CACHE is not None and _CACHE[0] == key:
            return _CACHE[1]
        source = "the site file %s" % (path,)
        site = _read_json(path, source, missing_is_fine=True)
        if site is _MISSING and _holds_a_file(site_dir()):
            # The installer copies a site's other files to this folder and never makes it
            # for an install with no site, so files there with no site file beside them
            # are a site machine that lost its site file.
            raise SiteConfigError(
                "%s is missing, while the site folder %s is there and holds files. That is "
                "a machine whose site file was lost and not a machine with no site, so it "
                "is not read as one with no production hosts" % (source, site_dir()))
    merged = copy.deepcopy(DEFAULTS)
    if site is not _MISSING:
        _check(site, source)
        merged = _merge(merged, site)
    _CACHE = (key, merged)
    return merged


def load():
    """DEFAULTS deep-merged with the site file, as a fresh copy the caller may change.

    A missing file gives DEFAULTS. A damaged one raises SiteConfigError and is read again
    on the next call, so a repaired file is picked up without reload().
    """
    return copy.deepcopy(_merged())


def get(path, default=None):
    """One value out of load() by dotted path, for example get("production.hosts", []).

    default comes back only when the path is absent. A key that is present and null comes
    back as None, the way dict.get answers. A key with a dot in its own name cannot be
    reached this way; read the object that holds it.
    """
    node = _merged()
    for part in str(path).split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return copy.deepcopy(node)


def reload():
    """Drop what this process read, so the next load() reads the site file again."""
    global _CACHE, _ENV_PIN
    _CACHE = None
    _ENV_PIN = None


def _pin_as_given():
    if _PIN is None:
        return {"site": None, "home": None}
    return {"site": copy.deepcopy(_PIN["site"]), "home": _PIN["home"]}


def pin(site=None, home=None):
    """Tests only: replace what load() and home() return in this process.

    site is laid on DEFAULTS the way a site file would be, and checked the same way when
    load() is called, so site={} is hobby mode and a wrongly typed site raises there.
    home is used as given and never resolved, because a test pins a home that does not
    exist on the machine. An argument left as None is not pinned: with home alone, load()
    reads the site file under that home. Each call replaces the whole pin and returns the
    one it replaced as {"site": ..., "home": ...}, so pin(**earlier) puts it back.
    """
    global _PIN, _PIN_COUNT
    earlier = _pin_as_given()
    if site is None and home is None:
        _PIN = None
    else:
        _PIN_COUNT += 1
        _PIN = {"site": copy.deepcopy(site), "home": None if home is None else Path(home),
                "key": ("pin", _PIN_COUNT), "source": "the pinned site"}
    reload()
    return earlier


def unpin():
    """Tests only: drop the pin made with pin(), and return it."""
    return pin()


def repair_message(error):
    """What a hook says about a SiteConfigError: what is wrong, which file, and the way out.

    One wording for every hook, so the production gate's refusal and the note the other
    hooks leave read as the same fault. The site file is named even when the error is about
    a pin, and when the home folder cannot be worked out either the file is named by where
    it sits.
    """
    detail = str(error).strip().rstrip(".") or "the site file cannot be trusted"
    try:
        where = str(site_file())
    except SiteConfigError:
        where = "site.json beside the installed hooks"
    named = "" if where in detail else " The site file is %s." % (where,)
    return ("the site config is damaged: %s.%s The gate reads its production hosts and its "
            "protected paths from that file and will not guess them. Repair the file, or "
            "rerun the installer, install_hooks.py, which writes it again."
            % (detail, named))


def canvas_shim():
    """The nodeterm canvas shim as a Path, or None when this machine has no canvas.

    canvas.shim wins when the site sets it, and is returned whether or not the file is
    there. Otherwise it is nodeterm's own file under APPDATA when that file exists. With
    APPDATA unset the roaming folder is looked for under home().
    """
    configured = get("canvas.shim")
    if configured:
        return Path(configured)
    roaming = os.environ.get("APPDATA")
    base = Path(roaming) if roaming else home() / "AppData" / "Roaming"
    shim = base.joinpath(*SHIM_PARTS)
    return shim if shim.is_file() else None


def desk_root():
    """Where the desk keeps its concerns: DESK_ROOT, else desk.root, else home() / "desk".

    The path is returned as it was given and is not resolved, so a caller that needs an
    absolute path that survives a change of directory resolves it itself.
    """
    named = os.environ.get(DESK_ROOT_ENV)
    if named:
        return Path(named)
    configured = get("desk.root")
    if configured:
        return Path(configured)
    return home() / "desk"
