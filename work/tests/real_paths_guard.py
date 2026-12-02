r"""Makes the folders the test fixture names unreadable for the length of a test run.

Each suite pins the site to site_fixture.json. The home folder, the tooling root, the
catalog repository and the desk root it names were real folders on the machine the fixture
was written on, so a test that quietly read one of them passed there and could fail on any
other machine. install() makes that machine behave like the others. It adds an audit hook
that raises FileNotFoundError when this process opens, lists or scans a path under one of
those folders, or starts a child process whose working directory, program or command line
names one.

The folders are the fixture home's .claude folder, the fixture home's roaming node-terminal
folder, C:\Git\PowerBI, C:\Git\desk and C:\Git\Cornerstone. Nothing else under the fixture
home is refused, because on the machine the fixture was written on Python itself and the
temp folder live there. A path is compared in lower case with backslashes, with a long path
prefix taken off, with dot-dot segments folded, and under the short 8.3 name of the user
folder as well as the long one. A relative path is read against the working directory,
which is the one thing the hook asks the system for, and only for a relative path. A
device name such as nul is not a file there and is let through. A folder whose name only
starts the same way, such as C:\Git\Cornerstone-Platform, is not refused. The checkout
these tests sit in is never refused, wherever it was cloned.

What the hook cannot see. Existence checks raise no audit event, so os.stat, Path.exists,
is_file and is_dir still answer truthfully about a real folder, and a test that only asks
whether something is there is not stopped. Deleting, renaming and making a folder are not
looked at either. A child process does not inherit the hook. A child started with
CHILD_PATH on its PYTHONPATH loads the same guard through the sitecustomize module in that
folder, which with_guard() arranges, and a child started isolated, with -I, -E or -S, loads
nothing. A child that inherits the working directory is not checked for where that is.

The hook costs one set lookup on an event it does not handle, and one prefix test on a
string on one it does. It makes no filesystem call, and it raises nothing but
FileNotFoundError: anything it cannot read as a path is let through. An audit hook cannot be
removed once added, so the guard lasts as long as the process.

The import path is the one place a folder is listed by Python itself and not by a test.
Code under test puts the scripts folder of the pinned home on sys.path, and a suite started
from inside one of the folders has its working directory there, and Python lists every such
entry the next time anything is imported. install() therefore adds a path hook as well: an
entry under one of the folders imports nothing and is never listed, which is what a folder
that does not exist gives. A module that was only importable from a real folder then fails
to import, here as it would anywhere else.

Every refusal is kept in memory with the test that was running. The conftests fail a test
that caused one, so a read the code under test swallowed is still seen. expecting() is for
a test that sets out to be refused, and allowing() lets one named file through for a test
somebody asked, by an environment variable, to read the real thing. With GUARD_LOG_ENV
naming a file, the refusals of this process and of every guarded child are appended to it
as JSON lines when each process ends.
"""

import atexit
import contextlib
import errno
import ntpath
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE_FILE = os.path.join(HERE, "site_fixture.json")
# The folder a child process is given on PYTHONPATH so that it loads this guard as it starts.
CHILD_PATH = os.path.join(HERE, "guard_site")
# The checkout: the folder that holds desk, work and scripts.
CHECKOUT = os.path.dirname(os.path.dirname(HERE))

GUARD_LOG_ENV = "JEBSKILLS_GUARD_LOG"
# The folders the parent worked out, handed to a child so that it asks Windows nothing.
ROOTS_ENV = "JEBSKILLS_GUARD_ROOTS"
TEST_ENV = "PYTEST_CURRENT_TEST"

# Under the fixture's home folder.
HOME_PARTS = ((".claude",), ("AppData", "Roaming", "node-terminal"))
# The catalog repository, the desk root and the strict repository the suites name.
FIXED_ROOTS = (r"C:\Git\PowerBI", r"C:\Git\desk", r"C:\Git\Cornerstone")

EVENTS = frozenset(("open", "os.listdir", "os.scandir", "subprocess.Popen"))
# What may follow a folder's name in a command line for the name to be that folder's.
_ENDS = frozenset("\\ \t\r\n\"';,)]|&<>:*?=")
# Names Windows gives to devices in every folder. One of these is not a file in the
# working directory, and subprocess opens nul for a child given no input.
_DEVICES = frozenset(("nul", "con", "prn", "aux", "conin$", "conout$"))
_MESSAGE = "the real paths guard refused a path the test fixture names"

# One state for the process, kept on sys so that a second copy of this module, loaded under
# another name by another conftest, finds the hook already in place.
_STATE = getattr(sys, "_jebskills_real_paths_guard", None)
if _STATE is None:
    _STATE = {"installed": False, "roots": (), "prefixes": (), "exact": frozenset(),
              "exempt": (), "allowed": set(), "refused": [], "role": "pytest"}
    sys._jebskills_real_paths_guard = _STATE


def fold(path, cwd=None, _fsdecode=os.fsdecode, _getcwd=os.getcwd, _normpath=ntpath.normpath,
         _join=ntpath.join, _devices=_DEVICES):
    """A path the way the guard compares it, or None for what is not a path at all.

    cwd is what a relative path is read against, the working directory when it is not given.
    The names after it are the functions this uses, held as defaults so that the audit hook
    can still call it while the interpreter is shutting down and the module is being emptied.
    """
    if path is None:
        path = "."
    if type(path) is not str:
        if isinstance(path, int):
            return None
        path = _fsdecode(path)
    text = path.replace("/", "\\").lower()
    if text.startswith("\\\\?\\"):
        text = text[4:]
    if text[1:3] == ":\\" or text.startswith("\\\\"):
        if "\\." in text or "\\\\" in text[2:] or text.endswith("\\"):
            text = _normpath(text)
        return text
    if text in _devices:
        return None
    base = cwd if cwd is not None else _getcwd()
    return _normpath(_join(base.replace("/", "\\").lower(), text))


def short_name(folder):
    """The 8.3 name Windows keeps for a folder, or None when it has none or is not there.

    Asked once, when the guard is installed, and never from inside the hook.
    """
    if os.name != "nt":
        return None
    try:
        import ctypes
        buffer = ctypes.create_unicode_buffer(1024)
        length = ctypes.windll.kernel32.GetShortPathNameW(str(folder), buffer, 1024)
        return buffer.value if 0 < length < 1024 else None
    except Exception:
        return None


def roots_for(home, home_spellings=()):
    """The folded folders the guard refuses, for a fixture home and its other spellings."""
    found = []
    for base in (home,) + tuple(home_spellings):
        for parts in HOME_PARTS:
            found.append(fold(ntpath.join(str(base), *parts), cwd="c:\\"))
    for root in FIXED_ROOTS:
        found.append(fold(root, cwd="c:\\"))
    return tuple(dict.fromkeys(found))


def under(text, roots):
    """Whether a folded path is one of the folders or sits inside one."""
    for root in roots:
        if text == root or text.startswith(root + "\\"):
            return True
    return False


def names(text, roots):
    """Whether a folded command line names one of the folders or something inside one."""
    for root in roots:
        start = text.find(root)
        while start != -1:
            after = text[start + len(root):start + len(root) + 1]
            if after == "" or after in _ENDS:
                return True
            start = text.find(root, start + 1)
    return False


def _make_hook(state, events, ends):
    """The audit hook. Everything it reads is held here and not looked up in the module, so
    it still works while the interpreter is shutting down and the module is being emptied."""
    environ, fsdecode, folded = os.environ, os.fsdecode, fold
    failure, missing = FileNotFoundError, errno.ENOENT
    message, test_env = _MESSAGE, TEST_ENV

    def blocked(text):
        if text is None:
            return False
        if not (text.startswith(state["prefixes"]) or text in state["exact"]):
            return False
        if state["exempt"] and (text + "\\").startswith(state["exempt"]):
            return False
        return text not in state["allowed"]

    def named(text):
        for root in state["roots"]:
            start = text.find(root)
            while start != -1:
                after = text[start + len(root):start + len(root) + 1]
                if after == "" or after in ends:
                    return True
                start = text.find(root, start + 1)
        return False

    def refusal(event, args):
        if event != "subprocess.Popen":
            return args[0] if blocked(folded(args[0])) else None
        program, line, cwd = args[0], args[1], args[2]
        if cwd is not None and blocked(folded(cwd)):
            return cwd
        if program is not None:
            # A bare name such as git is looked up on PATH and is not a file in the
            # working directory, so only a program given with a folder is a path.
            text = fsdecode(program)
            if ("\\" in text or "/" in text) and blocked(folded(text)):
                return program
        parts = (line,) if isinstance(line, (str, bytes)) or not hasattr(line, "__iter__") \
            else tuple(line)
        for part in parts:
            if isinstance(part, int) or part is None:
                continue
            text = fsdecode(part).replace("/", "\\").lower()
            if named(text):
                return part
        return None

    def hook(event, args):
        if event not in events:
            return
        try:
            refused = refusal(event, args)
            if refused is None:
                return
            shown = refused if isinstance(refused, str) else repr(refused)
            state["refused"].append((event, shown, environ.get(test_env, "")))
        except Exception:
            return
        raise failure(missing, message, shown)

    return hook


class NothingToImport:
    """The finder for a path entry under one of the folders. It finds nothing and lists
    nothing, the way the import system treats a folder that is not there."""

    def find_spec(self, name, target=None):
        return None

    def invalidate_caches(self):
        return None


def _guard_the_import_path():
    keeps, finder = refuses, NothingToImport

    def path_hook(entry):
        """Claims a sys.path entry under one of the folders and leaves every other to
        Python, which is what raising ImportError from a path hook means."""
        try:
            kept = keeps(entry)
        except Exception:
            kept = False
        if kept:
            return finder()
        raise ImportError("not a folder the real paths guard keeps")

    sys.path_hooks.insert(0, path_hook)
    # A finder made before the hook was there has already listed its folder once, and would
    # list it again whenever the folder changed.
    for entry in list(sys.path_importer_cache):
        if refuses(entry):
            del sys.path_importer_cache[entry]


def fixture_home():
    import json
    with open(FIXTURE_FILE, "r", encoding="utf-8") as handle:
        return json.load(handle)["home"]


def install(home=None, role="pytest"):
    """Add the hook to this process, once however often it is asked for. Returns the roots.

    home is the fixture's home folder, read from site_fixture.json when it is not given. A
    child is handed the folders its parent worked out through ROOTS_ENV and uses those.
    """
    if _STATE["installed"]:
        return _STATE["roots"]
    handed = os.environ.get(ROOTS_ENV) if home is None else None
    if handed:
        roots = tuple(root for root in handed.split(os.pathsep) if root)
    else:
        home = str(home or fixture_home())
        short = short_name(home)
        spellings = (short,) if short and fold(short) != fold(home) else ()
        roots = roots_for(home, spellings)
    exempt = fold(CHECKOUT)
    _STATE["roots"] = roots
    _STATE["prefixes"] = tuple(root + "\\" for root in roots)
    _STATE["exact"] = frozenset(roots)
    # The checkout is let through even on a machine where it was cloned under one of the
    # folders, because without it nothing could be imported at all.
    _STATE["exempt"] = (exempt + "\\",) if under(exempt, roots) else ()
    _STATE["role"] = role
    sys.addaudithook(_make_hook(_STATE, EVENTS, _ENDS))
    _STATE["installed"] = True
    _guard_the_import_path()
    atexit.register(write_log)
    return roots


def installed():
    return _STATE["installed"]


def roots():
    """The folded folders the installed guard refuses."""
    return _STATE["roots"]


def refuses(path):
    """Whether the installed guard would refuse to open this path. Reads nothing."""
    if not _STATE["installed"]:
        return False
    try:
        text = fold(path)
    except Exception:
        return False
    if text is None or not under(text, _STATE["roots"]):
        return False
    if _STATE["exempt"] and (text + "\\").startswith(_STATE["exempt"]):
        return False
    return text not in _STATE["allowed"]


def mark():
    """How many refusals there have been, to hand to since() later."""
    return len(_STATE["refused"])


def since(marked=0):
    """The refusals after a mark, each as (event, path, the test that was running)."""
    return list(_STATE["refused"][marked:])


def describe(refusals):
    return "; ".join("%s %s" % (event, path) for event, path, _ in refusals)


@contextlib.contextmanager
def expecting():
    """For a test that sets out to be refused. Gives the list its refusals end up in.

    They are taken out of the guard's own record when the block ends, so the test is not
    failed for them and they are not counted as a read somebody made by mistake.
    """
    caught = []
    before = mark()
    try:
        yield caught
    finally:
        caught.extend(_STATE["refused"][before:])
        del _STATE["refused"][before:]


@contextlib.contextmanager
def allowing(path):
    """Let one named file through for the length of the block, and nothing beside it."""
    text = fold(path)
    added = text is not None and text not in _STATE["allowed"]
    if added:
        _STATE["allowed"].add(text)
    try:
        yield
    finally:
        if added:
            _STATE["allowed"].discard(text)


def with_guard(env):
    """A child's environment with the guard's folder put first on its PYTHONPATH.

    Returns the same mapping. A child started isolated ignores the variable.
    """
    earlier = env.get("PYTHONPATH") or ""
    have = [part for part in earlier.split(os.pathsep) if part]
    if CHILD_PATH not in have:
        env["PYTHONPATH"] = os.pathsep.join([CHILD_PATH] + have)
    if _STATE["roots"]:
        env[ROOTS_ENV] = os.pathsep.join(_STATE["roots"])
    return env


def write_log():
    """Append this process's refusals to the file GUARD_LOG_ENV names, if it names one."""
    target = os.environ.get(GUARD_LOG_ENV)
    if not target or not _STATE["refused"]:
        return
    import json
    try:
        with open(target, "a", encoding="utf-8") as handle:
            for event, path, test in _STATE["refused"]:
                handle.write(json.dumps({"pid": os.getpid(), "role": _STATE["role"],
                                         "event": event, "path": path, "test": test}) + "\n")
    except OSError:
        pass
