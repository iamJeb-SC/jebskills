r"""Shared state for a /work run, one record per run.

Every run owns a file under RUNS_DIR named for its work item, and every function here
takes that item, so nothing reads or writes another run's state by accident. The loop
writes phase, baselines, the pending approval request and the falsifier verdict. It does
not write approvals: those live in the marker store and only the prompt hook writes them,
because a gate that reads what the loop writes is a gate the loop can open.

The old single file at state/work/current-work.json is gone, and nothing here reads that
name. One record meant one run for the whole machine, so a run opened for a Power BI item
gated pushes in an unrelated repository and blocked two other sessions for an hour, and
nothing ever cleared it either. A record now carries the repository it belongs to and the
session id that owns it, so find_for can say whether a given tool call is even inside the
run, and start refuses a second run in a working tree that already has one, because
branching happens in place and two runs cannot share a tree. No file existed at the old
path when this split was written, so there is no migration path and none is wanted; a
stray copy of that name is simply ignored.

A record also carries a heartbeat and the process id of the session that opened it. Anything whose
heartbeat is older than STALE_HOURS, or whose process is gone, is not live, so it gates
nothing and can be finished, which is what a killed session leaves behind. sweep is the
other half of that: at session end it finishes a session's records that are done, paused
or stale and marks the rest orphaned rather than deleting them, so the gate stops firing
while the baselines and the verdict survive for whoever reads the run back later.

The item string is the record's identity. It is stored exactly as it was given, never
coerced to a number, because a record keyed one way and guarded another way is how a
start for "0094268" wiped a live run for 94268 with every guard reporting no conflict.
"""

import itertools
import json
import os
import sys
import time

# The classifier is the authority on what a gated action class is called, and
# request_classes refuses a name it does not recognise, so the list has to come from
# there rather than being repeated here where the two could drift apart. Nothing in
# action_class imports this module, so there is no cycle.
import action_class
import re
import siteconfig
from datetime import date, datetime, timedelta
from pathlib import Path

DEFAULT_ROOT = siteconfig.state_root()

# Where install_hooks.py puts the copy the hooks actually run from. A module sitting
# there is the installed gate rather than a checkout, which is one of the two ways a
# process is allowed to write the real store. See _real_store_opt_in.
INSTALLED_ROOT = siteconfig.installed_root()

# The environment variable a process sets to say it means to write the live store. The
# three hooks in this repository set it at the top of their own module, before they
# import this one, because the harness runs them with an environment nobody here
# controls.
REAL_STORE_ENV = "WORK_STATE_REAL"

RECORD_DIR = DEFAULT_ROOT
RUNS_DIR = RECORD_DIR / "runs"
FINISHED_DIR = RECORD_DIR / "finished"
MARKER_DIR = RECORD_DIR / "markers"

PHASES = ("spec", "build", "report", "paused", "orphaned", "done")

# The three phases that mean a record no longer gates anything. Done and paused are a
# run that ended or was set aside; orphaned is one whose session died with work still
# open, which is evidence to read rather than a run to obey.
CLOSED_PHASES = ("done", "paused", "orphaned")

# The two phases a run only reaches once a falsifier has measured something. The rule
# is on the destination rather than on where the record happens to sit, because a run
# could otherwise step sideways to spec or paused and walk into done with no verdict at
# all, which was measured twice.
VERDICT_PHASES = ("report", "done")

# The phases a run edits in, which is where a recorded worktree stops being paperwork:
# tree() falls back to the repository without one, and the repository is the main
# checkout, so the run would answer for calls Jon makes there himself.
WORKTREE_PHASES = ("build", "report")

STALE_HOURS = 4

# A record name becomes a file name, so it has to be a plain token. Anything with a
# separator, a drive letter or a dot-dot in it is refused rather than normalised, since
# the only legitimate value is a work item number.
_SAFE_ITEM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

# The spellings the typed words read as an item number: AB#94266, #94266, ab94266, 94266.
_NUMBER_SHAPED = re.compile(r"(?:ab)?#?\d+", re.I)

# os.replace on Windows fails with PermissionError while another process holds the
# target open, and two writers making 120 appends each lost 114 and 115 of them with no
# retry at all. A few short waits cover the overlap; anything longer than this is a
# genuine lock rather than a passing reader.
_REPLACE_ATTEMPTS = 6
_REPLACE_WAIT = 0.02

_stage_counter = itertools.count()


def _key(item):
    """The file-name form of an item, checked rather than trusted.

    This is the record's only identity. Nothing converts it to a number: int("0094268")
    and the string "0094268" name the same run to a person and two different runs to a
    dictionary, and a start that keyed the file one way and the guards the other way
    overwrote a live record's baselines and verdict without a word.
    """
    key = str(item).strip()
    if not _SAFE_ITEM.match(key) or ".." in key:
        raise ValueError("item %r is not a usable record name" % (item,))
    return key


def _now():
    return datetime.now().isoformat(timespec="seconds")


def record_path(item):
    return RUNS_DIR / ("%s.json" % _key(item))


def _under_default_root(path):
    # Through _norm, so the admin share and the two long-path prefixes fold to the
    # drive path first. Path.resolve alone read \\localhost\c$\Users\...\state\work as
    # somewhere else entirely, and this function is what fences every write in the
    # module, so a fixture or a hook naming the live store that way wrote it with the
    # fence reporting nothing to stop.
    resolved = _norm(path)
    if resolved is None:
        return False
    try:
        root = DEFAULT_ROOT.resolve()
    except (OSError, ValueError):
        return False
    return resolved == root or root in resolved.parents


def _looks_like_a_test():
    """The old test detection, kept as the second line rather than the first."""
    return bool("pytest" in sys.modules
                or os.environ.get("PYTEST_CURRENT_TEST")
                or Path(sys.argv[0] or "").stem.lower() in ("unittest", "pytest"))


def _installed_copy():
    """True when this file is the copy the hooks run from, not a checkout of it."""
    try:
        return Path(__file__).resolve().parent == INSTALLED_ROOT.resolve()
    except (OSError, ValueError):
        return False


def _real_store_opt_in():
    """Whether this process has said, explicitly, that it means to write the live store.

    Two ways to say it, because the four installed hooks are launched by the harness
    with an environment nobody here chooses. A process sets REAL_STORE_ENV, which is
    what the three hooks in this repository and the loop itself do; or this module is
    the installed copy under INSTALLED_ROOT, which is the gate's own code rather than a
    checkout of it, and covers the production gate, whose set_pending write on every
    denial is what the typed word later reads.
    """
    return os.environ.get(REAL_STORE_ENV) == "1" or _installed_copy()


def _refuse_real_store(path, env_only=False):
    """Stop anything that did not opt in from writing the real state directory.

    This is not defensive tidiness. At 14:23 on 2026-09-02 a test run whose fixture
    patched two of the three path globals but not the third wrote a real record for
    AB#94268 into the live store, and that phantom record then gated this session's
    own actions until it was found and deleted, which is the same failure the whole
    per-run rewrite exists to prevent. A leaked record is indistinguishable from a
    real run, so the cheapest place to stop it is the one function every write goes
    through.

    The rule used to be a guess at the runner, and the guess had holes that were
    measured: a bare `py probe.py` was allowed, `python -m unittest` sets argv[0] to
    the runner's own __main__.py so the name check never fired, and a child process of
    pytest with PYTEST_CURRENT_TEST stripped was allowed as well. Only the house rule
    about monkeypatching stopped a leak that day, not this function. So the question is
    no longer who launched the process but whether the process asserted that it meant
    to write here, and anything that did not is refused. The old test detection stays,
    ahead of the opt-in, so a test that inherits the variable is still refused.
    """
    if not _under_default_root(path):
        return
    if _looks_like_a_test():
        raise RuntimeError(
            "refusing to write %s from a test process: patch RECORD_DIR, RUNS_DIR, "
            "FINISHED_DIR and MARKER_DIR to a temp directory first. A record left in "
            "the real store gates real sessions." % path)
    opted_in = (os.environ.get(REAL_STORE_ENV) == "1") if env_only else _real_store_opt_in()
    if not opted_in:
        raise RuntimeError(
            "refusing to write %s: this process never said it meant to. Set %s=1 "
            "before importing run_record, or run the installed copy under %s. Every "
            "attempt to tell a real run from a test by looking at the runner had a "
            "hole in it." % (path, REAL_STORE_ENV, INSTALLED_ROOT))


def _write(rec):
    """Replace one record's file, staged under a name no other writer can share.

    The staging file used to be path.with_suffix(".tmp"), one name for every writer, so
    two processes appending baselines to one record wrote over each other's staging
    file and left a single file holding two concatenated JSON documents. That record
    then failed to parse, which took find_for, live_records and needs_stop_block down
    to "no run" for the whole store, and a gate that reports no run allows everything.
    The staging name now carries the process id and a counter.

    A staging file left behind by a crash is invisible to corrupt_records, which globs
    *.json, so it is litter rather than a record that reports itself. That is the trade:
    a leftover .tmp is harmless and silent, while a shared staging name was neither.
    """
    _refuse_real_store(RUNS_DIR)
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    return _write_at(record_path(rec.get("item")), rec)


def _write_at(path, rec):
    """The staging and the replace, against a path the caller chose.

    _write is this with the live runs directory filled in, and everything it says about
    the staging name and the retry applies here unchanged. This is split out because
    release_hands has to write a record back exactly where it found it: an archived
    record written through _write would land in the runs directory instead and read
    back as a live run, gating every push in the repository it names.

    The caller fences the destination and creates its directory. Both belong to whoever
    chose the path, and _write's own order, fencing the runs directory before the item
    name is even checked, is load-bearing.
    """
    tmp = path.with_name("%s.%d-%d.tmp" % (path.name, os.getpid(),
                                           next(_stage_counter)))
    tmp.write_text(json.dumps(rec, indent=2), encoding="utf-8")
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(tmp, path)
            return rec
        except PermissionError:
            # Windows refuses the replace while any other process holds the target
            # open, even for reading, and every read here is a short one.
            if attempt == _REPLACE_ATTEMPTS - 1:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                raise
            time.sleep(_REPLACE_WAIT * (attempt + 1))
    return rec


def _local_host_names():
    """The names that mean this machine in a UNC path."""
    names = {"localhost", "127.0.0.1", "::1", "."}
    for value in (os.environ.get("COMPUTERNAME"), ):
        if value:
            names.add(value.lower())
    try:
        import socket
        names.add(socket.gethostname().lower())
    except Exception:
        pass
    return names


_UNC_ADMIN = re.compile(r"^\\\\([^\\]+)\\([A-Za-z])\$(?=[\\/]|$)")


def _drive_form(text):
    r"""The plain drive path a Windows long-path or admin-share prefix is naming.

    \\localhost\c$\repos\tree and C:\repos\tree are one working tree, but Path
    resolved the first to C:\localhost\c$\repos\tree, which is not merely a different
    spelling, it is wrong: start allowed a second run in a tree that already had one,
    because neither containment check could see they were the same place. Only a name
    that means this machine is folded, since \\otherbox\c$\repos\tree is genuinely
    somewhere else.

    Each prefix branch folds again rather than returning, because the two prefixes
    stack: \\?\UNC\localhost\c$\repos stripped once is \\localhost\c$\repos, which is the
    admin share this function exists to fold and which a single pass walked straight
    past. Measured, a second run was recorded into a tree the first run already held by
    naming it in the long form, and re-recording a tree in that form on the run that
    owned it was refused as a move to somewhere else.
    """
    if text.startswith("\\\\?\\UNC\\"):
        return _drive_form("\\\\" + text[8:])
    if text.startswith("\\\\?\\"):
        return _drive_form(text[4:])
    match = _UNC_ADMIN.match(text)
    if match and match.group(1).lower() in _local_host_names():
        return "%s:%s" % (match.group(2).upper(), text[match.end():] or "\\")
    return text


def _norm(path):
    """A resolved absolute path, or None when the value is empty or unusable.

    A relative path is refused rather than resolved. Path.resolve fills in whatever
    directory the calling process happens to be standing in, so a bare folder name meant
    the checkout of that name to one hook process and something else entirely to another, and
    the same stored record then answered two different ways. A non-string value is
    refused for the same reason: _norm(123) produced a path ending in \\123.
    """
    if not path or not isinstance(path, (str, Path)):
        return None
    if action_class.is_remote_text(str(path)):
        # A url or a share on another machine. Resolving one made Windows go looking for the
        # host, 22 seconds for dev.azure.com, and it is never a local tree anyway.
        return None
    text = _drive_form(str(path).strip())
    if not text:
        return None
    try:
        candidate = action_class.expand_home(text)
    except (OSError, ValueError):
        return None
    if not candidate.is_absolute():
        return None
    try:
        return candidate.resolve()
    except (OSError, ValueError):
        return None


def _parts(path):
    resolved = _norm(path)
    if resolved is None:
        return None
    return [os.path.normcase(part) for part in resolved.parts]


def same_path(left, right):
    """Two paths naming the same directory, compared after resolving both."""
    left_parts = _parts(left)
    right_parts = _parts(right)
    if left_parts is None or right_parts is None:
        return False
    return left_parts == right_parts


def within(parent, child):
    """True when child is parent or sits underneath it, compared after resolving both."""
    parent_parts = _parts(parent)
    child_parts = _parts(child)
    if parent_parts is None or child_parts is None:
        return False
    return child_parts[:len(parent_parts)] == parent_parts


def _parse_time(value):
    """A naive local datetime, or None when the value cannot be read as one.

    The normalisation to naive is the point. fromisoformat happily returns an
    offset-aware datetime for a timestamp such as 2026-09-02T14:31:38+05:00, and
    every comparison in this module is against datetime.now(), which is naive, so
    subtracting the two raises TypeError. A single record carrying one of those took
    down live_records, find_for and needs_stop_block for every record in the store,
    which is a wider blast radius than the machine-wide singleton this design
    replaced. One record must never be able to break the gate for another.
    """
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def stale(rec):
    """Heartbeat, or started when there is no heartbeat, older than STALE_HOURS.

    A record carrying no timestamp I can read counts as stale. That case is a record
    written by hand or truncated mid-write, and treating it as live would leave it
    gating forever, which is the failure this whole split exists to end.
    """
    if not rec:
        return False
    seen = _parse_time(rec.get("heartbeat")) or _parse_time(rec.get("started"))
    if seen is None:
        return True
    now = datetime.now()
    # A heartbeat in the future is never legitimate: _now() only ever writes local
    # time, so a forward-dated one came from a hand edit or a clock jump, and left
    # alone it would read as fresh forever and gate forever.
    if seen > now:
        return True
    try:
        return now - seen > timedelta(hours=STALE_HOURS)
    except TypeError:
        return True


def pid_alive(pid):
    """Whether the process that opened a record still exists.

    A hard-killed session fires no SessionEnd, so nothing sweeps, and a build record
    with a heartbeat a minute old kept gating for the remaining four hours. The
    2026-09-02 outage lasted about one. Asking the operating system closes most of that
    window, and the heartbeat still covers what this cannot see, because a pid is
    reused eventually and a reused one reads as alive. So this narrows the window; it
    does not prove anything on its own.

    Anything unreadable answers alive. A missing or malformed pid is an unknown, and an
    unknown must never be the thing that un-gates a live run.
    """
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return True
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except Exception:
            return True
        return True
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            # 87 is ERROR_INVALID_PARAMETER, which is what Windows answers for a pid
            # that names nothing. Access denied and anything else mean it exists or
            # cannot be told apart from one that does.
            return ctypes.get_last_error() != 87
        try:
            code = ctypes.c_ulong()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                # 259 is STILL_ACTIVE. A process that genuinely exited with 259 reads
                # as alive, which is the safe direction to be wrong in.
                return code.value == 259
            return True
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return True


# The executable whose lifetime is the session's. A run calls start from a one-shot
# `py -c` under the Bash tool, so the process that called it is gone a second later.
SESSION_EXE = "claude.exe"
_ANCESTOR_HOPS = 32


def _process_table():
    """Every process on the machine as {pid: (parent pid, exe name)}, or {} if unreadable."""
    if os.name != "nt":
        return {}
    try:
        import ctypes
        from ctypes import wintypes

        class _Entry(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                        ("th32ProcessID", wintypes.DWORD),
                        ("th32DefaultHeapID", ctypes.c_void_p),
                        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                        ("th32ParentProcessID", wintypes.DWORD),
                        ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                        ("szExeFile", ctypes.c_wchar * 260)]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        snap = kernel32.CreateToolhelp32Snapshot(0x2, 0)
        if not snap or snap == wintypes.HANDLE(-1).value:
            return {}
        table = {}
        try:
            entry = _Entry()
            entry.dwSize = ctypes.sizeof(_Entry)
            more = kernel32.Process32FirstW(snap, ctypes.byref(entry))
            while more:
                table[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
                more = kernel32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snap)
        return table
    except Exception:
        return {}


# The installed Claude binary. A process named claude.exe that runs from anywhere else is not
# a session, and one a run spawns from the installed path is still fenced, because every
# ancestor session process is looked at. CLAUDE_IMAGE_PATH overrides it for tests. After it
# comes install.claude_image from the site file, which the installer records on a machine
# where the program is not in the standard place, and then the standard place itself.
# siteconfig checks the key's type, so a wrong one raises SiteConfigError here as it does
# everywhere the site is read.
def _claude_image():
    return Path(os.environ.get("CLAUDE_IMAGE_PATH")
                or siteconfig.get("install.claude_image")
                or siteconfig.home() / ".local" / "bin" / "claude.exe")


def _image_path(pid):
    """The full image path of a process, or None when it cannot be read."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return None
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            ok = kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
            return buf.value if ok else None
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return None


def _is_session_binary(pid, exe):
    """Whether this process is the installed Claude binary, by its full image path.

    The name alone is not enough, since a run can copy any program to claude.exe. When the
    path cannot be read the name decides, which only matters for a process this user does not
    own.
    """
    if str(exe).lower() != SESSION_EXE:
        return False
    image = _image_path(pid)
    if image is None:
        return True
    return _same_file(image, _claude_image())


def _same_file(a, b):
    try:
        return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(
            os.path.realpath(str(b)))
    except OSError:
        return False


def _claude_ancestors(table=None, pid=None):
    """Every session process above this one, nearest first. This process is skipped."""
    table = _process_table() if table is None else table
    pid = os.getpid() if pid is None else pid
    found, seen = [], set()
    for _ in range(_ANCESTOR_HOPS):
        if pid in seen or pid not in table:
            break
        seen.add(pid)
        pid = table[pid][0]
        if pid in table and _is_session_binary(pid, table[pid][1]):
            found.append(pid)
    return found


def owning_pid(table=None, pid=None):
    """The pid of the session process this one runs under, or None.

    start used to record os.getpid(). Every run calls start from a one-shot `py -c`,
    so that pid was dead within a second, is_live read the record as gone, find_for
    returned nothing, and the typed approve wrote no marker because no run named a
    class. Measured 2026-10-08: the AB#94572 record started at 09:09 carried pid 20844,
    already exited, and is_live answered False a minute after it was written.

    The chain from a run's `py` is python.exe, py.exe, two or three bash.exe, then
    claude.exe, so the nearest claude.exe ancestor is the process that lives as long
    as the session does. None when there is no such ancestor, a test or a script run by
    hand, and pid_alive reads None as alive, so the heartbeat alone decides then.
    """
    found = _claude_ancestors(table, pid)
    return found[0] if found else None


def is_live(rec):
    if not rec:
        return False
    if rec.get("phase") in CLOSED_PHASES:
        return False
    if not pid_alive(rec.get("pid")):
        return False
    return not stale(rec)


def _read_json(path):
    """Parse one record file, retrying a read that lost a race with a writer.

    Returns a pair, whether it parsed and what it parsed to. os.replace is atomic, so a
    reader never sees half a document, but on Windows it does see a sharing violation
    while the swap is in flight, and that arrives as an OSError that looks exactly like
    a missing file. Two processes appending to one record raised it 11 times across 120
    reads, and load answering an empty dict to a passing lock is a gate reporting no
    run at all, which allows everything.
    """
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            return True, json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return False, None
        except ValueError:
            return False, None
        except OSError:
            if attempt == _REPLACE_ATTEMPTS - 1:
                return False, None
            time.sleep(_REPLACE_WAIT * (attempt + 1))
    return False, None


def load(item):
    path = record_path(item)
    if not path.exists():
        return {}
    ok, rec = _read_json(path)
    return rec if ok and isinstance(rec, dict) else {}


def load_all():
    """Every record that parses, oldest item name first. Unreadable files are skipped."""
    records = []
    if not RUNS_DIR.exists():
        return records
    for path in sorted(RUNS_DIR.glob("*.json")):
        ok, rec = _read_json(path)
        if ok and isinstance(rec, dict):
            records.append(rec)
    return records


def corrupt_records():
    """The record files that do not parse.

    load_all cannot report these, because it returns the ones that did parse and an
    empty list looks the same either way. A gate has to tell "no run" from "cannot
    tell": no run means Jon at the keyboard and it allows, while a record it cannot
    read means it does not know and must deny.
    """
    bad = []
    if not RUNS_DIR.exists():
        return bad
    for path in sorted(RUNS_DIR.glob("*.json")):
        ok, rec = _read_json(path)
        if not ok or not isinstance(rec, dict):
            bad.append(path)
    return bad


def live_records():
    """Every live record, with one unreadable record unable to hide the others.

    is_live is guarded per record rather than across the list, because a single
    record that raises used to abort the whole comprehension and leave the gate
    unable to answer for any repository at all.
    """
    live = []
    for rec in load_all():
        try:
            if is_live(rec):
                live.append(rec)
        except Exception:
            continue
    return live


# The two phases that let a session go. Orphaned is not one of them: a clean session end
# orphans a fresh build record, and a resumed session comes back with the same id, so the
# record it left still answers for that session until touch reopens it.
RELEASING_PHASES = ("done", "paused")

# The phases an orphaned record can be reopened to by touch.
REOPENABLE_PHASES = ("spec", "build", "report")


def open_records():
    """Every record a session still owns: anything not at done or paused, live or not.

    A stale heartbeat or a dead pid is what a resumed session looks like, and reading those
    as no run let the resumed run's gated calls through with nothing asked: measured on
    2026-10-22, an unapproved azure-mutate from the run's own session and worktree was
    allowed with a five-hour-old heartbeat and again with a dead pid, and an approve typed
    then granted nothing. An orphaned record is owned for the same reason, since sweep
    orphans a fresh build record whenever a session ends cleanly. Liveness still decides
    what the sweep finishes and whether another run may take the tree; it no longer
    decides who owns a call made by the run's own session.
    """
    return [rec for rec in load_all() if rec.get("phase") not in RELEASING_PHASES]


def session_records(session):
    """The records a session owns: every one not at done or paused whose session it is.

    Orphaned records count, since a resumed session comes back with the same id, unless the
    session has since been recorded as a desk by the typed /desk word. A session holding
    only orphaned records may open a desk, and once it has, it is a desk and not the run it
    left: the orphaned record no longer answers for its calls, and touch from a run session
    picks it up again.
    """
    if not session:
        return []
    mine = [rec for rec in open_records() if rec.get("session") == session]
    if any(rec.get("phase") == "orphaned" for rec in mine) and desk_session_concern(session):
        mine = [rec for rec in mine if rec.get("phase") != "orphaned"]
    return mine


def working_phase(rec):
    """The phase a record is working in: its own, or for an orphaned record the one it left.

    An orphaned record with no phase recorded, which is every one orphaned before the
    field existed, reads as spec, the phase that denies least, so the touch that reopens
    it is never itself refused.
    """
    phase = str((rec or {}).get("phase") or "").strip().lower()
    if phase != "orphaned":
        return phase
    left = str((rec or {}).get("orphaned_from") or "").strip().lower()
    return left if left in REOPENABLE_PHASES else "spec"


def _live_quietly(rec):
    try:
        return is_live(rec)
    except Exception:
        return False


def _freshness(rec):
    seen = _parse_time(rec.get("heartbeat")) or _parse_time(rec.get("started"))
    return seen or datetime.min


def _most_specific(records):
    """The best single answer out of several matches.

    A deeper repository path wins over a shallower one, so a checkout nested inside
    another matches its own run rather than the outer one, and a fresher heartbeat
    breaks the remaining ties.
    """
    def sort_key(rec):
        parts = _parts(tree(rec)) or []
        return (len(parts), _freshness(rec))

    return sorted(records, key=sort_key)[-1]


def _claims_by_cwd(rec, cwd):
    """Whether a record answers to a call by where it stands, with no session to go on.

    A record with a worktree of its own claims what stands inside it, and nothing else
    claims by cwd in any phase. With no worktree the tree would be the main checkout,
    which belongs to nobody, and handing it to whichever session stood there is what
    deadlocked a run on 2026-10-19. The run itself always matches by its session, which
    start now requires, so no record is left answerable only by where it stands.
    """
    worktree = rec.get("worktree")
    if _norm(worktree) and not _is_the_repository(rec.get("repo"), worktree):
        return within(worktree, cwd)
    return False


def find_for(session=None, cwd=None):
    """The single record that owns a tool call, or an empty dict.

    Session first, because the session id is the one thing a hook payload knows for
    certain, and a record matched by session answers for every call that session
    makes, wherever it stands: a command from the scratchpad or the main checkout is the
    run's as much as one from its worktree, and answering it with nothing let a run do
    from there what it could not do from inside its tree. The session match reads
    open_records rather than live_records, so a stale heartbeat or a dead pid, which is
    every resumed session, does not hand the run's own calls back ungated. Then the
    working directory, because a subagent or a shell started elsewhere can arrive under a
    different session while still standing inside the run's checkout. That fallback
    stays live only: with no session to go on, a stale run's tree reads as free, the way
    start and set_worktree already read it.

    A session match needs both sides truthy and equal. A record whose session is
    unknown carries None, and None equalling None would otherwise make an unowned
    record match every call that passes no session, which is every call a hook makes
    when it has no id of its own to offer.

    Where the call stands still decides between two runs. One session can own two runs, in
    two repositories, and picking between them on heartbeat freshness was measured handing
    back the wrong one: a push to one repository's master resolved to the session's fresher
    record for another, whose protected list is empty, and the gate allowed a push to a branch
    carrying four blocking policies. So with two open records for the session the one whose
    tree holds the cwd answers, and a cwd in neither is answered with nothing. With one
    record the session alone decides.
    """
    if session:
        matches = session_records(session)
        if matches:
            # Live records first. A weeks-old orphaned spec record with no worktree stands
            # on the repository fallback, so it held the main checkout against the
            # session's live build run: a gated call there was denied in its name, a bare
            # approve granted its classes, and the stop gate went quiet. A leftover only
            # answers when nothing the session owns is live.
            live = [rec for rec in matches if _live_quietly(rec)]
            if live:
                matches = live
            else:
                # Nothing live, as on a resumed session before its touch: a dead-pid build
                # run beats an orphaned leftover, which otherwise won the main checkout
                # through the repository fallback and took the run's pending class and its
                # approve.
                matches = [rec for rec in matches if rec.get("phase") != "orphaned"] or matches
            if cwd:
                here = [rec for rec in matches if within(tree(rec), cwd)]
                # A record that holds the cwd through its own worktree beats one that
                # only holds it by falling back to the repository.
                own = [rec for rec in here if _claims_by_cwd(rec, cwd)]
                if own or here:
                    return _most_specific(own or here)
            # No cwd, or a cwd in none of the trees. Every hook payload carries a cwd, so
            # no cwd is a direct caller such as the loop itself. One run owned by the
            # session is unambiguous and resolving to it is what lets the loop write its
            # own record; two are not, and guessing between them is the defect above.
            return matches[0] if len(matches) == 1 else {}
    if cwd:
        # The run's own worktree and nothing else. A record with no worktree yet, which
        # is every record in its spec phase, answers to its own session alone, so a
        # session with no record of its own, standing in the main checkout, matches
        # nothing: that checkout is Jon's and nothing gates it. The fallback used to take
        # tree(rec), which is the main checkout for a record with no worktree, and on
        # 2026-10-19 that let a second session's call set the spec record pending and
        # deadlock the run that owned it.
        matches = [rec for rec in live_records() if _claims_by_cwd(rec, cwd)]
        if matches:
            return _most_specific(matches)
    return {}


def _require(item):
    rec = load(item)
    if not rec:
        raise ValueError("no run record for AB#%s" % _key(item))
    return rec


def tree(rec):
    """The working tree a run actually edits in.

    A run gets its own git worktree, so that is the tree it owns; a record with no
    worktree recorded falls back to the repository root it was started from.

    That fallback stays, and it is right for the spec phase, where the run is reading
    in the main checkout because its worktree does not exist yet. It is wrong past
    that point, because the main checkout is Jon's again once a run works in its own
    tree, so a build-phase record with no worktree makes every call he makes there
    match the run and inherit its approvals and its denials. The answer is not to
    widen differently here but to refuse to answer: needs_a_worktree reports the state
    and the production gate denies every call it would otherwise attribute to such a
    record. Refusing the phase change instead was tried and backed out, because it
    fails at set_phase, which is a call the run makes before its next tool call and
    cannot be enforced against a record already sitting on disk in that state.

    A worktree that cannot be resolved falls back to the repository exactly as an
    absent one does, and that matters more than it reads. Handing the junk back put the
    record outside every containment check: within could not resolve it, find_for
    matched nothing, and the gate read no match as Jon at the keyboard, so an
    unapproved production write from a live build record came back allowed. The
    fallback is what keeps the record answerable.
    """
    rec = rec or {}
    worktree = rec.get("worktree")
    if _norm(worktree) is None:
        worktree = None
    return worktree or rec.get("repo")


def needs_a_worktree(rec):
    """Whether this record is in the state tree() cannot answer for honestly.

    A run past the spec phase works in its own worktree, so a record that reached
    build or report with a repository and no worktree is a record whose owning tree is
    a guess. With no repository at all there is nothing to widen to, tree() is already
    None, and the record matches no call, so that case is left alone.

    A worktree that is not a usable path counts as none, and it is the worse half of
    the two: measured with the field holding 123, tree() hands the junk back, within()
    cannot resolve it, and the record matches no call anywhere, including one made in
    the run's own tree, so an unapproved production write from inside the worktree was
    allowed with no marker at all. set_worktree refuses such a value, so this is the
    hand-edited or truncated record rather than one the loop wrote.

    The spec phase is left alone up to one point. A run really is standing in the main
    checkout while it reads and drafts, so the fallback is right there, but the moment
    it has named the classes it will need, the word can be typed and the markers
    written, and a record that can grant something must not claim a tree Jon is also
    working in. Measured: a spec record with a prod-write marker allowed that write
    from the main checkout, and a spec record carrying a protected branch list denied a
    push Jon made there himself. So asking for classes is the line, not the phase.
    """
    if not isinstance(rec, dict):
        return False
    if not rec.get("repo"):
        return False
    if _norm(rec.get("worktree")) and not _is_the_repository(rec.get("repo"),
                                                             rec.get("worktree")):
        return False
    phase = rec.get("phase")
    if not isinstance(phase, str) or phase.strip().lower() not in PHASES:
        # A phase nothing recognises is a truncated or hand-edited record, which is the
        # kind this function exists for, so it is answered for rather than waved past.
        return True
    if working_phase(rec) in WORKTREE_PHASES:
        return True
    # What the record can spend, not what it last asked for. The typed word grants the
    # pending class as well as the named ones, and handle() writes the marker without
    # writing the class back, so a spec record was measured holding a live prod-write
    # approval over the main checkout with requested_classes still null. Clearing the
    # list afterwards does not clear the markers either.
    return bool(rec.get("requested_classes") or rec.get("pending")
                or holds_an_approval(rec.get("item")))


def _files_naming(directory, pattern, item):
    """The files in one store that belong to an item, read from each file's own body.

    A file whose body names no item is answered for by its filename instead, which is
    all there is to go on for one written before the bodies existed. The gate grants
    an approval on the file being there, so treating such a file as nobody's would
    leave a spendable approval that finish cannot clear.
    """
    if item is None or not directory.exists():
        return []
    key = str(item)
    mine = []
    for path in sorted(directory.glob(pattern)):
        ok, body = _read_json(path)
        named = body.get("item") if ok and isinstance(body, dict) else None
        if named is not None:
            if str(named) == key:
                mine.append(path)
            continue
        if path.name.startswith("%s-" % key) or path.name.startswith(
                ".stop-nagged-%s-" % key):
            mine.append(path)
    return mine


def markers_for(item):
    """Every approval marker on disk that belongs to this item, in any session.

    Read from each file's own item field rather than matched against its name. The
    name is the item, the class and the session joined by dashes with nothing escaping
    a dash inside a field, so a glob on the item crosses the boundary whenever one key
    is a prefix of another, and both directions were measured: finishing work-paste
    deleted work-paste-fire's markers, and holds_an_approval answered yes for an item
    holding none. A key carrying a glob metacharacter, such as 94[0-9]68, missed its
    own markers entirely and read as holding nothing at all.
    """
    return _files_naming(MARKER_DIR, "*.json", item)


def nag_sentinels_for(item):
    """Every stop-nag sentinel on disk that belongs to this item, in any session."""
    return _files_naming(RECORD_DIR, ".stop-nagged-*", item)


def _marker_class(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")).get("class")
    except (OSError, ValueError, AttributeError):
        return None


def pause_marker_exists(item):
    """Whether the typed pause word has written its marker for this item.

    Only the prompt hook writes it, and it is what lets a record reach the paused phase or
    be finished from there, so a run cannot pause itself and then release itself.
    """
    return any(_marker_class(path) == "pause" for path in markers_for(item))


def holds_an_approval(item):
    """Whether any approval marker is on disk for this item, in any session.

    A pause marker is not an approval and does not count.
    """
    return any(_marker_class(path) != "pause" for path in markers_for(item))


def _is_the_repository(repo, worktree):
    """Whether the tree named is the repository, holds it, or sits inside it.

    Asked again at decision time rather than only when the field is written, because
    the two writers see the value and the gate sees the filesystem. A path that does
    not exist yet is accepted by set_worktree, since the worktree is cut afterwards,
    and a junction created at that path later pointed it straight back at the main
    checkout with every stored value unchanged. _norm resolves through a junction, so
    asking here catches it.
    """
    if not repo or not worktree:
        return False
    if _norm(repo) is None or _norm(worktree) is None:
        # Cannot tell is not the same as no. Every comparison below resolves both
        # sides, so an unreadable repository answered no to all three and the record
        # was cleared to own the main checkout on the strength of that.
        return True
    return bool(same_path(repo, worktree) or within(worktree, repo)
                or within(repo, worktree))


def _refuse_the_repository_as_a_worktree(key, repo, worktree):
    r"""Raise when the tree named is the repository, holds it, or sits inside it.

    A git worktree is somewhere else on disk, as a .worktrees\<repo>-ab-<n> folder beside
    the repository is.
    Naming the repository itself, or an ancestor of it, hands the run the main
    checkout, which is the whole defect this field exists to end and it would pass
    every other check. Naming a directory inside the checkout is worse rather than
    milder: it is not a worktree at all, so the run branches and commits in Jon's own
    index, and every call he makes under that subtree spends the run's approvals.
    Measured: with the tree recorded as a folder inside the main checkout, an approved
    production write typed there came back allowed.
    """
    if not worktree:
        return
    if not repo:
        raise ValueError("AB#%s records a worktree but no repository, and with nothing "
                         "to measure the tree against, the main checkout can be "
                         "claimed as a worktree and every check reports clean. Start "
                         "the run with the repository it works against." % (key,))
    if _is_the_repository(repo, worktree):
        # The example is the usual place beside this repository, so it reads the same on a
        # machine that keeps its checkouts anywhere.
        example = Path(str(repo)).parent / ".worktrees" / "<repo>-ab-<n>"
        raise ValueError("%s is the repository AB#%s runs against, or sits inside it, "
                         "or holds it, so recording it as the worktree gives the run "
                         "the main checkout and every call made there matches it. A "
                         "worktree sits outside the repository it was cut from, as "
                         "%s does."
                         % (worktree, key, example))


def _refuse_a_shared_tree(key, mine):
    """Raise when a live run other than this one already works in that tree."""
    for rec in live_records():
        if str(rec.get("item")) == key:
            continue
        # Containment in either direction, not an exact match. A working tree is one
        # tree from root to leaf, so a record for a checkout and a start for a folder
        # inside that checkout are the same tree, and an exact comparison let a
        # nested path through and reopened the very failure this check exists for.
        theirs = tree(rec)
        if within(theirs, mine) or within(mine, theirs):
            raise ValueError("AB#%s is already working in %s at phase %r, and one "
                             "checkout has one branch and one index, so two runs "
                             "cannot share a working tree. Give this run its own "
                             "worktree, or finish or pause AB#%s first."
                             % (rec.get("item"), theirs, rec.get("phase"),
                                rec.get("item")))


def set_worktree(item, worktree):
    """Record the git worktree this run works in, once it exists.

    start cannot take it, because the record is opened during intake and the worktree
    is cut later, off the default branch, after the gate. Nothing recorded it in
    between, so records reached build carrying null while the run worked in its
    .worktrees\\<repo>-ab-<n> folder, and tree() then answered with the main
    checkout. Measured in finished-94275-20260908-220327-923209.json.

    Three refusals, the same three start makes. A relative path resolves against
    whichever process is asking. A tree another live run holds would put two runs in
    one index. And a second, different tree on a record that already has one is a move
    rather than a record: the approvals already granted are held against the tree the
    run was working in, so the tree is written once and changing it means finishing the
    run and starting again. Recording the same tree twice is not a move and is allowed,
    which is what makes the call safe to repeat.
    """
    rec = _require(item)
    if rec.get("phase") in CLOSED_PHASES:
        raise ValueError("AB#%s is at phase %r, which gates nothing, so there is no "
                         "tree left for it to own." % (_key(item), rec.get("phase")))
    if _norm(worktree) is None:
        raise ValueError("worktree must be an absolute path, and %r is not one. A "
                         "relative or non-path value resolves against whatever "
                         "directory the process asking happens to be in, so two hooks "
                         "would read the same record two different ways." % (worktree,))
    _refuse_the_repository_as_a_worktree(_key(item), rec.get("repo"), worktree)
    current = rec.get("worktree")
    if current and not same_path(current, worktree):
        raise ValueError("AB#%s is already recorded as working in %s. A run does not "
                         "move trees mid-flight, because its approvals were granted "
                         "against the tree it was in; finish or pause it and start "
                         "again in the new one." % (_key(item), current))
    _refuse_a_shared_tree(_key(item), worktree)
    # The spelling already on the record wins when the two name one tree, so recording
    # the same worktree again in another spelling is genuinely a repeat and not a
    # rewrite of what the gate matches on.
    rec["worktree"] = str(current or worktree)
    rec["heartbeat"] = _now()
    return _write(rec)


def start(item, project, profile, repo, session=None, remote=None, default_branch=None,
          protected_branches=None, worktree=None, concern=None):
    """Open a record for one run, or refuse and say which run is in the way.

    session is required, although the signature still defaults it to None. The run reads
    it from the name of its scratchpad directory, since a session has no documented way
    to read its own id. A record with no session answers to no call but one made inside
    its own worktree, and a spec record has none yet, so it would gate nothing and could
    not be approved by item from the desk; start refuses rather than writing one.

    default_branch is the remote head's short name and remote the origin url, both as
    the run measured them. The gate reads default_branch to tell a push to the default
    branch from a feature push when the protected list was never measured.

    worktree is the git worktree this run edits in, which is how two runs work the
    same repository at once. Almost all of the work here happens in one repository, so
    serialising per repository would have meant serialising nearly everything, and
    that is not a constraint worth accepting: a worktree costs about 379 MB of files
    and 42 seconds to create, measured on this repository on 2026-09-02, and shares
    the 145 MB object store rather than copying it.

    Three refusals. A record file that exists at all is in the way, whatever phase it
    holds, because start used to overwrite one in place and a record left at done,
    paused or orphaned, which is exactly what a sweep produces and what a failed sweep
    leaves behind, lost its baselines and its verdict with no warning. Refusing and
    naming the file is the choice here rather than archiving the old one silently: the
    old record is usually something to read, and finish is one call away. Two runs
    cannot share one working tree either, since one checkout has one branch and one
    index, so the second run's commit would carry the first run's staged files. Two
    runs in the same repository with a worktree each are not sharing a tree and are
    fine. And a repository or worktree path has to be absolute, because a relative one
    resolves against whichever process happens to be asking.
    """
    if not session:
        raise ValueError("start needs the run's session id. A record with no session "
                         "answers to no call but one made inside its own worktree, and a "
                         "spec record has none, so it would gate nothing and could not be "
                         "approved from the desk. Read it from the scratchpad directory "
                         "name, and say so if it cannot be read.")
    key = _key(item)
    if _NUMBER_SHAPED.fullmatch(key) and not key.isdigit():
        raise ValueError("%r reads as the item number %s when typed after approve, decline "
                         "or release, so a record keyed by it could be mistaken for that "
                         "item's. Key the run by the number itself or by a slug that does "
                         "not read as one." % (key, re.sub(r"\D", "", key)))
    existing_path = record_path(item)
    if existing_path.exists():
        existing = load(item)
        raise ValueError("AB#%s already has a record at %s, at phase %r. Finish it, "
                         "pause it, or carry on with it rather than starting a second "
                         "record for the same item; starting over it would throw away "
                         "its baselines and its verdict."
                         % (key, existing_path, existing.get("phase")))
    for name, value in (("repo", repo), ("worktree", worktree)):
        if value is None:
            continue
        if _norm(value) is None:
            raise ValueError("%s must be an absolute path, and %r is not one. A "
                             "relative or non-path value resolves against whatever "
                             "directory the process asking happens to be in, so two "
                             "hooks would read the same record two different ways."
                             % (name, value))
    _refuse_the_repository_as_a_worktree(key, repo, worktree)
    _refuse_a_shared_tree(key, worktree or repo)
    if protected_branches is not None:
        if isinstance(protected_branches, str):
            raise ValueError("protected_branches is a list of branch names, not a "
                             "single string")
        protected_branches = [str(branch) for branch in protected_branches]
    stamp = _now()
    return _write({
        "item": key,
        "project": project,
        "profile": profile,
        "repo": str(repo) if repo is not None else None,
        "worktree": str(worktree) if worktree is not None else None,
        "remote": remote,
        "default_branch": default_branch,
        "protected_branches": protected_branches,
        "session": session,
        "pid": owning_pid(),
        "phase": "spec",
        "started": stamp,
        "heartbeat": stamp,
        "baselines": [],
        "hands": [],
        "requested_classes": None,
        "pending": None,
        "preprod_writes": [],
        "concern": concern,
        "verdict": None,
        "keep_awake": False,
    })


def touch(item, session=None):
    """Mark the run alive. Anything a run does at all is reason to call this.

    An orphaned record that carries the phase it left is reopened at that phase, which is
    the resume step after a session ended cleanly and the sweep orphaned its run; one
    with no phase recorded stays orphaned and is still owned by its session.

    session is the caller's, and CLAUDE_CODE_SESSION_ID when it is not passed. When it is
    not the record's own and the record is dead or orphaned, the caller takes the run
    over: the record moves to the calling session and the old session's markers are
    removed. A different session is refused while the record's session process is alive.

    A stale record is invisible to live_records, so its tree reads as free and another
    run can take it. The heartbeat is what brings the record back, which makes this the
    third door into the tree check, alongside start and set_phase: measured, a stale
    run touched after its tree was taken left two live records owning one index, and a
    call made there resolved to whichever heartbeat was fresher.
    """
    rec = _require(item)
    dead = not pid_alive(rec.get("pid"))
    orphaned = rec.get("phase") == "orphaned"
    who = str(session or os.environ.get("CLAUDE_CODE_SESSION_ID") or "").strip()
    takeover = bool(who and rec.get("session") and who != rec.get("session")
                    and (dead or orphaned))
    if takeover and not dead and rec.get("pid") != owning_pid():
        # The recorded process is alive and is not this one. When it is this one, the
        # session id changed under the same process, which is what /clear does, and the
        # takeover goes ahead.
        raise ValueError("AB#%s belongs to session %s, whose session process is still "
                         "alive, so session %s cannot take it over. Finish it there, or "
                         "type release %s." % (_key(item), rec.get("session"), who,
                                                _key(item)))
    reopen = orphaned and rec.get("orphaned_from") in REOPENABLE_PHASES
    if ((stale(rec) or dead) and rec.get("phase") not in CLOSED_PHASES) or reopen:
        _refuse_a_shared_tree(_key(item), tree(rec))
    _adopt_if_dead(rec)
    if takeover:
        # A restart is a new session. Leaving the old id on the record left the resumed run
        # gated only inside its own worktree and unapprovable anywhere, so the record moves
        # to the session that picked it up, and the old session's approvals go with the
        # old session rather than carrying over.
        rec["session"] = who
        _refuse_real_store(MARKER_DIR)
        for path in markers_for(item):
            ok, marker = _read_json(path)
            if not (ok and isinstance(marker, dict) and marker.get("session") == who):
                try:
                    path.unlink()
                except OSError:
                    pass
    if reopen:
        # A clean session end orphaned it, and this is the resumed session picking it up,
        # so it goes back to where it was rather than staying a record no word reaches.
        rec["phase"] = rec.pop("orphaned_from")
        rec["keep_awake"] = (rec["phase"] == "build")
    rec["heartbeat"] = _now()
    return _write(rec)


def refresh_policy(item):
    """Measure the repository's protected branches again and write them onto the record.

    start stores whatever the policy read gave it, and when that read raised PolicyUnknown
    the run passed nothing, so the record carried no list for its whole life and nothing
    could write one later. This is the repair: it calls policy.protected_branches with
    refresh=True against the record's own repository and writes the answer only when the
    read succeeded, merged with what the record already held so a list only ever grows, and
    always holding the default branch. An empty answer on a record that never measured is
    refused. A read that raises leaves the record exactly as it was and the exception goes
    to the caller. The list is measured here rather than taken as an argument, so a run cannot
    hand the gate a shorter list than the policy holds.
    """
    rec = _require(item)
    if rec.get("phase") in CLOSED_PHASES:
        raise ValueError("AB#%s is at phase %r, which gates nothing, so its branch list "
                         "is not worth measuring." % (_key(item), rec.get("phase")))
    repo = rec.get("repo")
    if _norm(repo) is None:
        raise ValueError("AB#%s records no usable repository, so there is nothing to "
                         "measure the branch policies of." % _key(item))
    import policy
    branches = policy.protected_branches(repo, refresh=True)
    if isinstance(branches, str) or not isinstance(branches, (list, tuple)):
        raise ValueError("the policy read returned %r rather than a list of branch names"
                         % (branches,))
    rec = _require(item)
    stored = rec.get("protected_branches")
    # An empty answer on a record that never measured is not a repair. A clean read can
    # come back empty for a repository whose policies it cannot see, and writing [] over
    # None turned "refuse the default branch" into "push anything".
    if stored is None and not branches:
        raise ValueError("the policy read for AB#%s came back empty, which cannot be told "
                         "apart from a read that saw nothing, so the record stays "
                         "unmeasured." % _key(item))
    default = short_branch(rec.get("default_branch"))
    if not default:
        try:
            default = short_branch(policy.default_branch(repo))
        except Exception:
            default = ""
    # Merged, never replaced, and the default branch always in it. The read follows the
    # repository's origin, which a run could repoint, and an answer of [] after a measured
    # ["master"] opened master to a push. A branch whose policy was really removed stays
    # protected until the run is over, and after a refresh the default branch goes by
    # pull request.
    merged = {str(branch) for branch in list(stored or []) + list(branches)}
    if default:
        merged.add(default)
    rec["protected_branches"] = sorted(merged)
    return _write(rec)


def short_branch(name):
    """A branch name with a refs/heads/, refs/remotes/origin/ or origin/ prefix taken off."""
    text = str(name or "").strip()
    for prefix in ("refs/remotes/origin/", "refs/heads/", "origin/"):
        if text.lower().startswith(prefix):
            return text[len(prefix):]
    return text


def _adopt_if_dead(rec):
    """Move a record whose process is gone onto the session now calling.

    A crashed session fires no SessionEnd, so its record keeps a dead pid, and a resumed
    session touching it only refreshed the heartbeat: measured, is_live stayed False,
    start refused a fresh record, and approve had nothing to grant against. A pid that
    is still alive is left alone, so one session never takes a live run from another.
    """
    if not pid_alive(rec.get("pid")):
        rec["pid"] = owning_pid()


def set_phase(item, phase):
    if phase not in PHASES:
        raise ValueError("unknown phase: %s" % phase)
    rec = _require(item)
    # The rule is about where the run is going, not where it is standing. Gating on
    # the current phase being build let a run reach done with no verdict twice over,
    # by way of paused and by way of spec, and it also silenced needs_stop_block the
    # moment the phase left build.
    if phase in VERDICT_PHASES and rec.get("verdict") is None:
        raise ValueError("cannot reach the %s phase without a falsifier verdict; "
                         "record one with measured numbers or type pause" % phase)
    if phase == "paused" and not pause_marker_exists(item):
        raise ValueError("a run cannot pause itself. Paused is reached by Jon typing pause, "
                         "which writes the marker this checks for.")
    # Done means delivered, and a blocking hands row means Jon still has a step to take
    # before it is. The run stays at report, moves the item to On Hold, and finishes from
    # report, which finish allows once the verdict is set, so the archive says report
    # rather than done and no toast announces it.
    if phase == "done":
        held = blocking_hands(item)
        if held:
            raise ValueError("AB#%s holds %d open blocking hands row(s): %s. It stays at "
                             "report: move the item to On Hold rather than UAT, and finish "
                             "the record from report; Jon releases a row by name."
                             % (_key(item), len(held),
                                "; ".join(repr(entry.get("task")) for entry in held)))
    # Leaving a closed phase is the one move that puts a record back in front of the
    # tree checks, and it never asked them. Measured: pause a run, let a second run
    # take its worktree, then move the first back to build, and two live records own
    # one index with nothing in the way.
    if phase not in CLOSED_PHASES and (rec.get("phase") in CLOSED_PHASES
                                       or not pid_alive(rec.get("pid"))):
        _refuse_a_shared_tree(_key(item), tree(rec))
        _adopt_if_dead(rec)
    if rec.get("phase") == "paused" and phase != "paused":
        # Leaving paused ends the pause, so its marker goes with it. A marker left behind
        # would let the run pause itself and release itself on the strength of an old word.
        _refuse_real_store(MARKER_DIR)
        for path in markers_for(item):
            if _marker_class(path) == "pause":
                try:
                    path.unlink()
                except OSError:
                    pass
    if phase == "orphaned" and rec.get("phase") in REOPENABLE_PHASES:
        rec["orphaned_from"] = rec.get("phase")
    elif phase != "orphaned":
        rec.pop("orphaned_from", None)
    rec["phase"] = phase
    rec["keep_awake"] = (phase == "build")
    # A closed phase keeps the heartbeat it had. Orphaning a record used to stamp a
    # fresh one, so every session-end sweep pushed the four-hour staleness clock out
    # again and the record that staleness was meant to clear never got there.
    if phase not in CLOSED_PHASES:
        rec["heartbeat"] = _now()
    return _write(rec)


def add_baseline(item, name, value, source):
    rec = _require(item)
    rec.setdefault("baselines", []).append({"name": name, "value": value,
                                            "source": source})
    return _write(rec)


# The kinds a structured hands check can be. The set is closed on purpose: each one is a
# bounded, read-only probe of something on this machine with an expected answer, so a
# check that would need a tenant, a production host, the Power BI service or an agent
# cannot be written as one and stays a free text row.
HANDS_CHECK_KINDS = ("path_exists", "file_contains", "git_ancestor")

# The keys each kind may carry. expect is optional everywhere and defaults to True.
_CHECK_KEYS = {
    "path_exists": ("kind", "path", "expect"),
    "file_contains": ("kind", "path", "text", "expect"),
    "git_ancestor": ("kind", "repo", "commit", "ref", "expect"),
}

_CHECK_TEXT_MAX = 500
_CHECK_COMMIT = re.compile(r"[0-9a-fA-F]{40}")
_CHECK_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")
_CHECK_DRIVE = re.compile(r"[A-Za-z]:[\\/]")
_CHECK_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_CHECK_WILDCARD = re.compile(r'[<>"|?*]')
# The longest path the long-path prefix reaches, with room for the prefix itself, and the
# longest single name NTFS takes.
_CHECK_PATH_MAX = 32000
_CHECK_SEGMENT_MAX = 255
# Names Windows hands to a device rather than a file, in any case and with any extension,
# so a file by that name can never exist and an expect false check on one proves nothing.
_CHECK_DEVICE_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL"] + ["COM%d" % n for n in range(1, 10)]
    + ["LPT%d" % n for n in range(1, 10)])


def _check_path(kind, field, value):
    """One path or repo out of a structured check, refused unless it is a plain local drive path.

    It has to start with a drive letter, a colon and a separator, which is what rules out
    a relative path, a UNC share in either slash direction and the long form that opens
    with two backslashes and a question mark, so a check can never be pointed at a
    server share by its text. A colon anywhere past the drive is refused, because a name
    after a second colon is an alternate data stream rather than the file. Control
    characters are refused outright, and so are the characters Windows will not take in
    a name, < > " | ? and *, because a name carrying one can never exist and an
    expect false check on it would pass without the probe ever looking. And a segment
    that ends in a dot or a space is refused, which takes in a dot-dot and every segment
    made only of dots and spaces, because Win32 trims trailing dots and spaces from a
    segment: a dot-dot followed by a space walks up a folder exactly as dot-dot does, and
    a name with a trailing dot answers for the name without it.

    The same reasoning refuses three more shapes, each a name that can never exist on
    disk: a path over 32,000 characters, which even the long-path prefix cannot reach; a
    single segment over 255 characters, which NTFS will not store; and a segment whose
    stem, before the first dot, is a device name such as CON, NUL, COM1 or LPT1 in any
    case, since Windows opens the device rather than a file by that name.

    A path that ends in a separator is refused unless it is a bare drive root such as
    C:\\, because a trailing separator asks for a folder while the probe's long form
    normalises it away and answers for a file of the same name, so the check would not
    ask what its text says; a plain stat of the same text says not a directory instead.
    """
    if not isinstance(value, str):
        raise ValueError("a %s check needs %s as text, not %r" % (kind, field, value))
    if len(value) > _CHECK_PATH_MAX:
        raise ValueError("a %s check needs %s of at most %d characters, not %d"
                         % (kind, field, _CHECK_PATH_MAX, len(value)))
    if value.startswith(("\\\\", "//")):
        raise ValueError("a %s check may not name a share, and %r is one" % (kind, value))
    if not _CHECK_DRIVE.match(value):
        raise ValueError("a %s check needs %s as a local drive path such as C:\\..., "
                         "not %r" % (kind, field, value))
    if len(value) > 3 and value.endswith(("\\", "/")):
        raise ValueError("a %s check may not end %s in a separator unless it is a bare "
                         "drive root, %r" % (kind, field, value))
    if ":" in value[2:]:
        raise ValueError("a %s check may not carry a second colon in %s, %r"
                         % (kind, field, value))
    if _CHECK_CONTROL.search(value):
        raise ValueError("a %s check may not carry a control character in %s"
                         % (kind, field))
    if _CHECK_WILDCARD.search(value):
        raise ValueError("a %s check may not carry any of < > \" | ? * in %s, %r"
                         % (kind, field, value))
    for segment in re.split(r"[\\/]", value[3:]):
        if segment and segment.endswith((".", " ")):
            raise ValueError("a %s check may not carry a segment ending in a dot or a "
                             "space, and %r in %r is one" % (kind, segment, value))
        if len(segment) > _CHECK_SEGMENT_MAX:
            raise ValueError("a %s check may not carry a name over %d characters in %s"
                             % (kind, _CHECK_SEGMENT_MAX, field))
        if segment.split(".")[0].rstrip(" ").upper() in _CHECK_DEVICE_NAMES:
            raise ValueError("a %s check may not name the device %r in %s, %r"
                             % (kind, segment, field, value))
    return value


def check_shape(check):
    """A hands check as add_hands will store it, or a ValueError saying why it cannot be.

    None and free text come back exactly as given, because every check written before
    this existed is a sentence and a sentence is still what most rows need. A dict is a
    structured check: its kind has to be one of HANDS_CHECK_KINDS, it may carry only the
    keys that kind takes, and the answer is a new dict with expect filled in as True when
    it was left out. Anything else, a list, a number, a bool or an empty dict, is refused,
    since none of them says what to check.

    path_exists takes a path. file_contains takes a path and a text of 1 to 500
    characters on one line, with no carriage return or line feed. git_ancestor takes a repo, a commit of exactly 40 hex digits and a ref
    that starts with a letter or digit and carries no dot-dot, which is what keeps either
    one from reading as an option or a range to git. The commit is the full hash because
    a short one is also a valid branch name, and git resolves a branch called abcdef1
    before it looks for an object with that prefix. Both are matched whole, so a trailing
    newline fails. Every path and repo is a local drive path, checked by _check_path.
    expect has to be a real bool, since a string such as "false" is truthy and would
    invert the check while reading as the right answer.

    This is also what the desk's runner calls again before it probes anything, so a
    record edited by hand is held to the same rules as one written through add_hands.
    """
    if check is None or isinstance(check, str):
        return check
    if not isinstance(check, dict) or not check:
        raise ValueError("a hands check is free text or a structured check, not %r"
                         % (check,))
    kind = check.get("kind")
    if not isinstance(kind, str) or kind not in HANDS_CHECK_KINDS:
        raise ValueError("a structured hands check needs a kind out of %s, not %r"
                         % (", ".join(HANDS_CHECK_KINDS), kind))
    allowed = _CHECK_KEYS[kind]
    unknown = [key for key in check if key not in allowed]
    if unknown:
        raise ValueError("a %s check takes only %s, not %s"
                         % (kind, ", ".join(allowed),
                            ", ".join(repr(key) for key in unknown)))
    expect = check.get("expect", True)
    if not isinstance(expect, bool):
        raise ValueError("a %s check needs expect as true or false, not %r"
                         % (kind, expect))
    shaped = {"kind": kind}
    if kind in ("path_exists", "file_contains"):
        shaped["path"] = _check_path(kind, "path", check.get("path"))
    if kind == "file_contains":
        text = check.get("text")
        if not isinstance(text, str) or not text or len(text) > _CHECK_TEXT_MAX:
            raise ValueError("a file_contains check needs a text of 1 to %d characters, "
                             "not %r" % (_CHECK_TEXT_MAX, text))
        if "\r" in text or "\n" in text:
            raise ValueError("a file_contains check needs a text on one line, since the "
                             "probe reads CRLF and LF files alike, not %r" % (text,))
        shaped["text"] = text
    if kind == "git_ancestor":
        shaped["repo"] = _check_path(kind, "repo", check.get("repo"))
        commit = check.get("commit")
        if not isinstance(commit, str) or not _CHECK_COMMIT.fullmatch(commit):
            raise ValueError("a git_ancestor check needs the full commit, 40 hex digits, "
                             "not %r" % (commit,))
        ref = check.get("ref")
        if (not isinstance(ref, str) or not _CHECK_REF.fullmatch(ref)
                or ".." in ref):
            raise ValueError("a git_ancestor check needs a plain ref such as "
                             "origin/master, not %r" % (ref,))
        shaped["commit"] = commit
        shaped["ref"] = ref
    shaped["expect"] = expect
    return shaped


def add_hands(item, where, task, blocks=True, check=None, precondition=None):
    """One thing that needs Jon at a keyboard, written down where the session cannot eat it.

    Opening Desktop to verify a number, republishing, clicking Update app so an app
    audience sees a structural change, granting a workspace role: none of those are
    things a run can do, and a session is the worst place to remember them, because the
    knowledge dies when the session ends. The record outlives the session, so it is
    where they go.

    where is the place the hands have to be, task is what to do there, check is what
    proves it done, and precondition is what has to be true before it can be started at
    all. blocks defaults to True, so a hands item holds its run out of UAT until it is
    released by name: forgetting to say that something blocks is the common mistake, and
    the default is the safe direction to be wrong in.

    check is free text or a structured check, and it goes through check_shape before
    anything is read, so a check the desk could never run is refused here rather than
    stored and found later. Free text is stored exactly as given and a structured check
    is stored in its normalised form, expect filled in.

    An entry is not added when one of this item's records, live or archived, already
    holds an open entry that is the same row apart from its precondition, its since and
    its reasked stamp, which is what same_hands_row compares. Every run of an item used
    to add its hands again, so four runs of checkswap left four open copies of one
    install step, one per archive, and neither the desk's check pass nor a release by
    name could clear them in one go (jebskills issue 26). A copy that differs in where,
    blocks or check is still added, because a blocking copy over a non-blocking one, or
    a new check, is a different thing to ask for. The record comes back unwritten when
    nothing was added.
    """
    check = check_shape(check)
    rec = _require(item)
    entry = {
        "where": where,
        "task": task,
        "blocks": bool(blocks),
        "check": check,
        "precondition": precondition,
        "done": False,
        "since": datetime.now().strftime("%Y-%m-%d"),
    }
    if _open_copy_exists(item, entry):
        return rec
    rec.setdefault("hands", []).append(entry)
    return _write(rec)


# The fields two open hands entries may differ in and still be the same row. Each run
# writes its own precondition and since, and reasked is the desk's stamp on one copy
# rather than anything the row asks for. done is left out because only open entries are
# ever compared.
SAME_ROW_IGNORES = ("precondition", "since", "reasked", "done")


def same_hands_row(left, right):
    """Whether two hands entries ask for the same thing, field for field, by type as well.

    Every field either one carries is compared through _same, a missing field reading as
    None, except the ones SAME_ROW_IGNORES names.
    """
    fields = (set(left) | set(right)) - set(SAME_ROW_IGNORES)
    return all(_same(left.get(field), right.get(field)) for field in fields)


def _open_copy_exists(item, entry):
    """Whether any record of this item already holds an open entry that is the same row.

    The open entry's check is read through check_shape first, so a structured check an
    older run stored before expect was filled in, which is the same check, still counts
    as the same row. A check check_shape refuses is compared as it is stored.
    """
    key = _key(item)
    for path in record_files(item):
        ok, rec = _read_json(path)
        if not ok or not isinstance(rec, dict) or str(rec.get("item")).strip() != key:
            continue
        for found in rec.get("hands") or []:
            if (not isinstance(found, dict) or found.get("done") is True
                    or found.get("task") != entry["task"]):
                continue
            seen = dict(found)
            try:
                seen["check"] = check_shape(found.get("check"))
            except (ValueError, TypeError):
                pass
            if same_hands_row(seen, entry):
                return True
    return False


def hands(item):
    """The hands-on items on one record, empty for a record that carries none.

    Read through here rather than off the record dict directly. Fifteen finished records
    were written before this field existed, measured on 2026-09-09, and a reader that
    assumes the key is present raises on every one of them.
    """
    found = load(item).get("hands")
    return found if isinstance(found, list) else []


def blocking_hands(item):
    """Every open hands row that holds this item out of UAT, live record and archives alike.

    Open means done is anything but exactly True and blocking means blocks is anything but
    exactly False, so a hand-edited "false", 0 or None reads as open and blocking either
    way. Archives count because a row the last run left open is still a step Jon owes on
    the item, and release_hands reaches it there. For a numbered item, records keyed by
    the number and a slug, such as 94271-pmweight, are the same work item and count too;
    a slug item is never widened that way. A file whose body names another item is passed
    over, as _find_hands_entry does. ado_write.set_state refuses UAT
    and set_phase refuses done while this is not empty.
    """
    try:
        key = _key(item)
    except ValueError:
        return []
    paths = list(record_files(item))
    slugged = None
    if key.isdigit():
        slugged = re.compile(r"%s-[A-Za-z0-9._-]+" % re.escape(key))
        if RUNS_DIR.exists():
            paths.extend(RUNS_DIR.glob("%s-*.json" % key))
        if FINISHED_DIR.exists():
            paths.extend(FINISHED_DIR.glob("finished-%s-*.json" % key))
    held, seen = [], set()
    for path in paths:
        if path in seen:
            continue
        seen.add(path)
        ok, rec = _read_json(path)
        if not ok or not isinstance(rec, dict):
            continue
        owner = str(rec.get("item")).strip()
        if owner != key and not (slugged and slugged.fullmatch(owner)):
            continue
        for entry in rec.get("hands") or []:
            if (isinstance(entry, dict) and entry.get("done") is not True
                    and entry.get("blocks") is not False):
                held.append(entry)
    return held


# The stamp finish puts on an archive name, date, time and microseconds, matched whole.
# An older finish wrote the stamp without the microseconds, and store reads those names
# too, so the writers match them as well.
_ARCHIVE_STAMP = r"\d{8}-\d{6}(?:-\d{6})?"


def record_files(item):
    """Every file holding this item's record, the live one first, then archives newest first.

    An item has at most one live record and any number of archived ones, because finish
    stamps each archive name with microseconds and a later run for the same item opens a
    fresh record. The stamp sorts chronologically, so the newest archive is the last one
    a plain sort gives and the first one this returns, since a release is nearly always
    about the run that just ended.

    An archive counts only when its whole name is finished, the key, a dash and the stamp
    finish writes. A key may itself carry dashes, so a glob on finished-<key>-* also
    caught every archive of a longer key that starts the same way: on 2026-10-21 the
    live store answered for 94271 with an archive of 94271-pmweight first, and a release
    or a re-ask by name wrote the other item's row.

    The stamp may also be the older one with no microseconds, which store._ARCHIVE_NAME
    reads, so a row the desk shows is a row the writers can reach: without it an open
    copy in such an archive sat on the screen while release_hands_all reported every
    copy closed. The sort is on the name without .json, so a stamp without microseconds
    sorts before one with them in the same second.
    """
    key = _key(item)
    found = []
    live = RUNS_DIR / ("%s.json" % key)
    if live.exists():
        found.append(live)
    if FINISHED_DIR.exists():
        own = re.compile(r"finished-%s-%s\.json" % (re.escape(key), _ARCHIVE_STAMP))
        archives = [path for path in FINISHED_DIR.glob("finished-%s-*.json" % key)
                    if own.fullmatch(path.name)]
        found.extend(sorted(archives, key=lambda path: path.name[:-len(".json")],
                            reverse=True))
    return found


# How a hands item can be marked done besides being named. check is the desk's runner
# clearing a row whose structured check passed, and dropped is the desk retiring a row
# that was re-asked and still sat open, which marks it done with a note and never deletes
# it.
RELEASE_HOWS = ("check", "dropped")


def _find_hands_entry(item, task, doing, done):
    """The file, record and entry a release or a re-ask by name should touch.

    Returns (key, path, rec, entry). doing and done are the verb as the refusals print
    it, such as "releasing" and "released", so each caller's message says what it did not
    do.

    The candidates are record_files(item) in its own order, the live record first and
    then the archives newest first. A file holding more than one entry with the task
    raises as soon as the walk reaches it, because acting by name there would act on the
    wrong one. Otherwise the first file whose entry is still open wins, and only when no
    file holds an open entry does the first done one come back, so the caller can say it
    was already done. The first file with any match used to win outright, and an archive
    holding a done copy of a task then shadowed a later record where the same task was
    still open, so a release reported already done on a row that stayed on the screen.

    No record at all, or no entry carrying the task in any file, raises and names what
    the record does carry, for the same reason release_hands gives: an action by name
    that found nothing must never return quietly.

    A file whose own item is not this key is passed over as if it were not there. The
    name is what record_files goes by and the body is what the record says it is, and a
    write by name has to agree with both before it touches anything.
    """
    key = _key(item)
    candidates = record_files(item)
    if not candidates:
        raise ValueError("no run record for AB#%s, live or archived" % key)
    known = []
    first_done = None
    for path in candidates:
        ok, rec = _read_json(path)
        if not ok or not isinstance(rec, dict):
            continue
        if str(rec.get("item")).strip() != key:
            continue
        entries = [entry for entry in (rec.get("hands") or [])
                   if isinstance(entry, dict)]
        known.extend(entry.get("task") for entry in entries)
        matches = [entry for entry in entries if entry.get("task") == task]
        if not matches:
            continue
        if len(matches) > 1:
            raise ValueError("AB#%s carries %d hands items with the task %r, so "
                             "%s by name would pick the wrong one. Give them "
                             "distinct tasks; nothing was changed."
                             % (key, len(matches), task, doing))
        entry = matches[0]
        if entry.get("done") is not True:
            return key, path, rec, entry
        if first_done is None:
            first_done = (key, path, rec, entry)
    if first_done is not None:
        return first_done
    raise ValueError("no hands item on AB#%s carries the task %r, so nothing was "
                     "%s. %s" % (key, task, done,
                                 "The record carries no hands items at all."
                                 if not known else
                                 "It carries: %s."
                                 % ", ".join(repr(name) for name in known)))


def _expect_shape(expect, done):
    """expect as a dict, refusing anything else before a record is read."""
    if expect is not None and not isinstance(expect, dict):
        raise ValueError("expect is a mapping of entry fields to the values the caller "
                         "read, not %r; nothing was %s" % (expect, done))
    return expect or {}


def _same(found, wanted):
    """Whether two entry values are the same JSON value, type and all."""
    try:
        return (json.dumps(found, sort_keys=True) == json.dumps(wanted, sort_keys=True))
    except (TypeError, ValueError):
        return found == wanted and type(found) is type(wanted)


def _hold_to(key, task, entry, expect, done):
    """Raise unless the entry found carries every value the caller read.

    A field the entry does not carry reads as None. The writers choose their entry by
    item and task alone, so without this a pass that judged one entry could write
    another: a /work session adding the same task mid-pass, or a record whose item only
    matches once it is stripped, put a blocking row under a drop that was decided for a
    different one, measured on 2026-10-22.

    The comparison is strict about type, through _same: Python counts 0 and 0.0 equal
    to False, so a plain == would let an entry whose blocks is 0 pass for one whose
    blocks is false, and a dict check compares by content whatever its key order.
    """
    for field, wanted in expect.items():
        found = entry.get(field)
        if not _same(found, wanted):
            raise ValueError("the hands item %r on AB#%s is not the one the caller read: "
                             "its %s is %r, not %r; nothing was %s"
                             % (task, key, field, found, wanted, done))


def release_hands(item, task, how=None, note=None, on=None, expect=None):
    """Mark one hands item done, in whichever file holds the record, and say what it was.

    Jon releases a hands item by naming it, so this is the counterpart to add_hands and
    the only public way to flip one. It writes the record back to the path it was found
    at and changes nothing but that one entry: an archived record stays archived at its
    own name, because a finished run written back into the runs directory would read as
    live again and gate every push in its repository, and a live record keeps its phase,
    its heartbeat and its verdict exactly as they were.

    how says who closed it. Left as None, which is Jon naming it, only done flips, as it
    always has. The desk's runner passes check when a structured check passed and dropped
    when a re-asked row sat open past its deadline, and either one also writes done_how,
    done_on and done_note. done_on is on, a date or a YYYY-MM-DD string checked the way
    reask_hands checks its own, and today when left out; the desk passes the date its
    pass ran as, so a replay dated in the past writes that date and not the clock's. A
    dropped row needs a note, because a row closed without anyone doing it has to say
    why; a check row may carry one. A note or an on with no how is refused rather than
    dropped on the floor, and so is any other how, all before anything is read.

    Refusal is the whole point of the matching rules, which _find_hands_entry holds. No
    record at all, no hands on the record, no entry carrying that task, or more than one
    entry carrying it in one file: each one raises and names what it did find. A release
    that released nothing must never return quietly, because Jon would then believe an
    item cleared when it had not.

    expect is the guard a caller that judged a row passes, a mapping of entry fields to
    the values it read, such as blocks and reasked for a drop or check for a clear. The
    entry the matching rules choose has to carry every one of them, a missing field
    reading as None, or this raises and writes nothing. And a drop is refused at the
    writer for any entry whose blocks is not exactly False, whatever the caller passed,
    because a blocking row holds its run out of UAT and only Jon naming it may close it.
    The writer holds two more rules of its own for the same reason: how check needs an
    entry whose check is a structured check, since a sentence cannot have passed a
    probe, and how dropped needs an entry that was re-asked, since a row is dropped only
    after its re-ask has sat.

    An entry already done is the one case that does not raise, and it is never written
    again, so its done_how, done_on and done_note stay as the first close left them.
    Typing a name twice is not a mistake worth stopping a session over, and what the rule
    above forbids is a silent success rather than a repeated one: the returned dict
    carries already_done, so the caller prints that it was already clear rather than that
    it just cleared it.

    Returns a dict the caller can print: the item, the file it wrote, whether that file
    is an archive, whether the entry was already done, and the entry itself.
    """
    stamp = _release_stamp(how, note, on)
    expect = _expect_shape(expect, "released")
    key, path, rec, entry = _find_hands_entry(item, task, "releasing", "released")
    _hold_to(key, task, entry, expect, "released")
    already = entry.get("done") is True
    if not already:
        _release_rules(key, task, entry, how)
        _mark_released(entry, how, stamp, note)
        _refuse_real_store(path)
        _write_at(path, rec)
    return {"item": key, "path": str(path),
            "archived": path.parent == FINISHED_DIR,
            "already_done": already, "entry": entry}


def _release_stamp(how, note, on):
    """Refuse a how, note or on a release cannot record, and give back the done_on stamp.

    Every refusal here comes before a record is read. The stamp is None for a release by
    name, which writes done alone.
    """
    if how is not None and how not in RELEASE_HOWS:
        raise ValueError("how is None, %s, not %r; nothing was released"
                         % (" or ".join(RELEASE_HOWS), how))
    if note is not None and (not isinstance(note, str) or not note.strip()):
        raise ValueError("a release note is a sentence, not %r; nothing was released"
                         % (note,))
    if how is None and note is not None:
        raise ValueError("a release note needs a how to go with it, since Jon naming a "
                         "row writes no note; nothing was released")
    if how is None and on is not None:
        raise ValueError("a release date needs a how to go with it, since Jon naming a "
                         "row writes no date; nothing was released")
    if how == "dropped" and note is None:
        raise ValueError("dropping a row needs a note saying why; nothing was released")
    return _reask_stamp(on, "released") if how is not None else None


def _release_rules(key, task, entry, how):
    """The rules the writer holds an open entry to whatever the caller passed.

    A drop needs an entry whose blocks is exactly False and that was re-asked, and a
    clear as a passed check needs a structured check. release_hands gives the reasons.
    """
    if how == "dropped" and entry.get("blocks") is not False:
        raise ValueError("the hands item %r on AB#%s blocks its run (blocks is %r), and "
                         "a blocking row is never dropped, only released by name; "
                         "nothing was released" % (task, key, entry.get("blocks")))
    if how == "dropped" and entry.get("reasked") in (None, ""):
        raise ValueError("the hands item %r on AB#%s was never re-asked, and a row is "
                         "dropped only after its re-ask has sat; nothing was released"
                         % (task, key))
    if how == "check" and not isinstance(entry.get("check"), dict):
        raise ValueError("the hands item %r on AB#%s has no structured check (its check "
                         "is %r), so it cannot be released as a passed check; nothing "
                         "was released" % (task, key, entry.get("check")))


def _mark_released(entry, how, stamp, note):
    """Flip done on an open entry, and say how, when and why unless Jon named it."""
    entry["done"] = True
    if how is not None:
        entry["done_how"] = how
        entry["done_on"] = stamp
        entry["done_note"] = note


def _open_hands_copies(item, task):
    """Every open entry carrying the task, one (path, rec, entry) per file, in record_files order.

    The files are chosen the way _find_hands_entry chooses them: record_files(item), and
    only a file whose body names this same item. A file holding more than one entry with
    the task, open or done, raises for the reason _find_hands_entry gives, since which of
    them is meant cannot be told from the name.
    """
    key = _key(item)
    found = []
    for path in record_files(item):
        ok, rec = _read_json(path)
        if not ok or not isinstance(rec, dict):
            continue
        if str(rec.get("item")).strip() != key:
            continue
        matches = [entry for entry in (rec.get("hands") or [])
                   if isinstance(entry, dict) and entry.get("task") == task]
        if len(matches) > 1:
            raise ValueError("AB#%s carries %d hands items with the task %r in %s, so "
                             "releasing by name would pick the wrong one. Give them "
                             "distinct tasks; nothing was changed."
                             % (key, len(matches), task, path.name))
        if matches and matches[0].get("done") is not True:
            found.append((path, rec, matches[0]))
    return found


def _as_read(rec):
    """A record as one comparable string, so a file can be checked unchanged since it was read."""
    return json.dumps(rec, sort_keys=True)


def _match_expects(key, task, copies, expect):
    """Pair each expect mapping with a distinct open copy that carries all its values.

    expect is a list or tuple with one mapping per copy the caller read. A count that
    differs, or a mapping that no copy left over carries, raises and writes nothing, so
    a copy added or changed after the caller read the rows is never written blind.
    """
    if not isinstance(expect, (list, tuple)) or not all(
            isinstance(one, dict) for one in expect):
        raise ValueError("expect is a list of mappings, one for each copy the caller "
                         "read, not %r; nothing was released" % (expect,))
    if len(expect) != len(copies):
        raise ValueError("the caller read %d open copies of the hands item %r on AB#%s "
                         "and %d are open now; nothing was released"
                         % (len(expect), task, key, len(copies)))

    def carries(entry, wanted):
        return all(_same(entry.get(field), value) for field, value in wanted.items())

    # A bipartite matching by augmenting paths, which is polynomial. The backtracking
    # search it replaced took 30 seconds for ten copies when one mapping matched none,
    # measured on 2026-12-10, about ten times longer for each copy added.
    fits = [[slot for slot, (_, _, entry) in enumerate(copies) if carries(entry, wanted)]
            for wanted in expect]
    holder = {}

    def place(index, tried):
        for slot in fits[index]:
            if slot in tried:
                continue
            tried.add(slot)
            if slot not in holder or place(holder[slot], tried):
                holder[slot] = index
                return True
        return False

    if not all(place(index, set()) for index in range(len(expect))):
        raise ValueError("the open copies of the hands item %r on AB#%s are not the ones "
                         "the caller read; nothing was released" % (task, key))


def release_hands_all(item, task, how=None, note=None, on=None, expect=None):
    """Mark every open copy of one hands item done, across the item's records, in one call.

    Each run of an item used to write its hands again, so an item run four times carried
    four open copies of one row, one in each archive, and release_hands, which marks one
    entry, left the rest on the screen (jebskills issue 26). This closes them together,
    and only when they are the same row: every open copy has to match the first through
    same_hands_row, which lets precondition, since and reasked differ and nothing else.
    Copies that differ in where, blocks or check raise, naming the first field that
    differs, and are released one at a time by name with release_hands.

    how, note and on are release_hands's, checked the same way before anything is read,
    and every copy is held to the same writer rules: a drop needs each copy non-blocking
    and re-asked, and a clear as a passed check needs a structured check. expect, when
    given, is a list with one mapping per copy the caller read, such as hands_check
    passes; the open copies are paired one to one with those mappings, and a count or
    a value that does not match raises. Every check is made before the first file is
    written, so a refusal changes nothing. The writes are one file at a time, and each
    file is read again just before its write and left alone if it changed since the
    first read, so a row another session appended in between is never written over. A
    write that fails part way that way, or because another program holds the file open,
    leaves the earlier copies done and raises RuntimeError saying how many it closed;
    the copies still open are the same row, and the next call closes them.

    No open copy at all is not a failure when a done one exists: the answer then has
    already_done true and an empty released list, for the reason release_hands gives.
    No copy anywhere raises as release_hands does.

    Returns the item, the task, already_done, and released, one dict per copy written
    with its path, whether that file is an archive, and the entry.
    """
    stamp = _release_stamp(how, note, on)
    key = _key(item)
    copies = _open_hands_copies(item, task)
    if not copies:
        _find_hands_entry(item, task, "releasing", "released")
        if expect is not None:
            _match_expects(key, task, copies, expect)
        return {"item": key, "task": task, "already_done": True, "released": []}
    first = copies[0][2]
    for path, _, entry in copies[1:]:
        if not same_hands_row(first, entry):
            fields = sorted((set(first) | set(entry)) - set(SAME_ROW_IGNORES))
            differs = next(field for field in fields
                           if not _same(first.get(field), entry.get(field)))
            raise ValueError("the open copies of the hands item %r on AB#%s differ in %s "
                             "(%r in %s, %r in %s), so they are not one row; release "
                             "them one at a time by name. Nothing was released."
                             % (task, key, differs, first.get(differs), copies[0][0].name,
                                entry.get(differs), path.name))
    if expect is not None:
        _match_expects(key, task, copies, expect)
    for _, _, entry in copies:
        _release_rules(key, task, entry, how)
    for path, _, _ in copies:
        _refuse_real_store(path)
    read = [_as_read(rec) for _, rec, _ in copies]
    released = []
    for (path, rec, entry), was in zip(copies, read):
        try:
            ok, now = _read_json(path)
            if not ok or _as_read(now) != was:
                raise ValueError("%s changed after it was read" % (path.name,))
            _mark_released(entry, how, stamp, note)
            _write_at(path, rec)
        except (OSError, ValueError) as exc:
            raise RuntimeError("closed %d of the %d open copies of the hands item %r on "
                               "AB#%s, then stopped: %s. The copies still open are the "
                               "same row and the next call closes them."
                               % (len(released), len(copies), task, key, exc)) from exc
        released.append({"path": str(path), "archived": path.parent == FINISHED_DIR,
                         "entry": entry})
    return {"item": key, "task": task, "already_done": False, "released": released}


def _reask_stamp(on, done="re-asked"):
    """A re-ask or release date as YYYY-MM-DD, from a date, a YYYY-MM-DD string or None for today.

    done is the verb the refusal prints, so a bad date on a release says nothing was
    released rather than re-asked.
    """
    if on is None:
        return datetime.now().strftime("%Y-%m-%d")
    if isinstance(on, datetime):
        on = on.date()
    if not isinstance(on, (date, str)):
        raise ValueError("on is a date or a YYYY-MM-DD string, not %r; nothing was %s"
                         % (on, done))
    try:
        return date.fromisoformat(str(on)).isoformat()
    except ValueError:
        raise ValueError("on is a date or a YYYY-MM-DD string, not %r; nothing was %s"
                         % (on, done)) from None


def reask_hands(item, task, on=None, expect=None):
    """Stamp one open hands item as re-asked, once, in whichever file holds it.

    The desk re-asks a row that has sat open long enough, and the stamp is what puts it
    in DECISIONS as keep or drop until it is released or dropped. It is written once: an
    entry already carrying reasked is left exactly as it is and the answer says
    already_reasked, so the date the desk counts the drop from never moves. on is the
    date to stamp, a date or a YYYY-MM-DD string, today when left out, and it is checked
    before anything is read.

    The file is chosen the way release_hands chooses it, through _find_hands_entry, and
    written back to the path it came from, so an archived record stays archived. The
    refusals are the same too, with one more: when the only entries carrying the task are
    already done there is nothing open to re-ask, and that raises rather than stamping a
    closed row. expect is the same guard release_hands takes: the entry chosen has to
    carry every field value the caller read, or this raises and writes nothing.

    Returns the item, the file, whether that file is an archive, whether the entry was
    already re-asked, and the entry itself.
    """
    stamp = _reask_stamp(on)
    expect = _expect_shape(expect, "re-asked")
    key, path, rec, entry = _find_hands_entry(item, task, "re-asking", "re-asked")
    _hold_to(key, task, entry, expect, "re-asked")
    if entry.get("done") is True:
        raise ValueError("the hands item %r on AB#%s is already done, so there is "
                         "nothing open to re-ask; nothing was changed" % (task, key))
    already = entry.get("reasked") not in (None, "")
    if not already:
        entry["reasked"] = stamp
        _refuse_real_store(path)
        _write_at(path, rec)
    return {"item": key, "path": str(path),
            "archived": path.parent == FINISHED_DIR,
            "already_reasked": already, "entry": entry}


def request_classes(item, classes):
    """The gated action classes the run said at its readiness gate that it will need.

    An enumerated list, in the order the run asked for them, with repeats dropped. A
    bare string is refused rather than iterated into single characters, which is the
    one mistake this signature invites.

    Only a name the classifier actually produces is accepted. Every name here becomes
    part of an approval marker's filename, and an adversarial pass got a class string
    carrying four dot-dot segments to write a file outside the state directory
    entirely. There is no legitimate reason for a class this list does not know, so an
    unknown one is refused here rather than sanitised later.
    """
    if isinstance(classes, str):
        raise ValueError("classes is a list of action class names, not a single string")
    rec = _require(item)
    seen = []
    for klass in classes:
        name = str(klass)
        if name not in action_class.CLASSES:
            raise ValueError("%r is not a gated action class; expected one of %s"
                             % (name, ", ".join(action_class.CLASSES)))
        if name not in seen:
            seen.append(name)
    rec["requested_classes"] = seen
    return _write(rec)


def set_pending(item, klass, command):
    """The one gated action a denial is waiting on.

    The class is checked the same way request_classes checks one, because the typed
    word appends this value to the approved list and it becomes part of a marker's
    filename. A dot-dot path, None, a dict and a five thousand character string were
    all stored here happily; the containment check in the prompt hook caught the
    traversal downstream, but the refusal belongs where the value arrives. The
    production gate wraps its call to this in a bare except, so raising here costs a
    pending entry rather than a denial.
    """
    rec = _require(item)
    name = klass if isinstance(klass, str) else None
    if name is None or name not in action_class.CLASSES:
        raise ValueError("%r is not a gated action class; expected one of %s"
                         % (klass, ", ".join(action_class.CLASSES)))
    rec["pending"] = {"item": _key(item), "class": name, "command": command}
    return _write(rec)


def clear_pending(item):
    rec = _require(item)
    rec["pending"] = None
    return _write(rec)


BINDINGS_NAME = "concern-bindings.json"


def _bindings_path():
    return RECORD_DIR / BINDINGS_NAME


def _read_bindings():
    try:
        data = json.loads(_bindings_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


UNFINISHED_PHASES = ("spec", "build", "report", "paused")


def unfinished_records():
    """Every record still in the runs folder that has not reached done, paused included.

    Paused counts, because a paused run is one typed word from running again and its session
    is still a run's session. Orphaned does not: a session holding only an orphaned record
    has to be able to open a desk, and it is a run again once touch reopens the record. live_records leaves it out, which is right for gating a call
    and wrong for deciding who is a run.
    """
    return [rec for rec in load_all()
            if str(rec.get("phase") or "").strip().lower() in UNFINISHED_PHASES]


def unfinished_sessions():
    """The session ids that have an unfinished record."""
    return {rec.get("session") for rec in unfinished_records() if rec.get("session")}


def caller_owns_a_run():
    """Whether this process belongs to a run, by session id or by its session process.

    A station and the subagents it dispatches share the session id of the run's record, and
    the desk that dispatches it has no record, so a caller that matches an unfinished record
    is a run and not the desk. Fails closed: with no session id and no session process there
    is nothing to tell the caller apart by, and it counts as a run. This is the first fence
    on the writers of the binding and the declarations, and it holds whatever opt-in variable
    the process carries, which a run can set for itself. The second is on the reader side.
    """
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    pid = owning_pid()
    # No session process to go on means nothing tells the caller apart from a run. Measured
    # from a shell under a session, owning_pid gives the nearest claude.exe ancestor, so the
    # hook and the desk both have one and only a detached process lacks it.
    if pid is None:
        return True
    # Every session process above this one, not only the nearest, so a claude.exe that a run
    # spawned from the installed path is fenced by the run that started it.
    pids = set(_claude_ancestors()) | {pid}
    for rec in unfinished_records():
        if session and rec.get("session") == session:
            return True
    # The process test reads live records only. A weeks-old record keeps a pid Windows will
    # hand to something else, and a desk that drew the same number was fenced as a run.
    for rec in live_records():
        if rec.get("pid") in pids:
            return True
    return False


DESK_SESSIONS_NAME = "desk-sessions.json"


def _desk_sessions_path():
    return RECORD_DIR / DESK_SESSIONS_NAME


def _read_desk_sessions():
    try:
        data = json.loads(_desk_sessions_path().read_text(encoding="utf-8"))
        sessions = data.get("sessions") if isinstance(data, dict) else None
        return sessions if isinstance(sessions, dict) else {}
    except (OSError, ValueError):
        return {}


def record_desk_session(session, concern):
    """Record that this session opened this concern. Written only by the typed /desk word.

    The file lives in the state folder the gate refuses every write into, and the only writer
    is the prompt hook, which sees what Jon typed. It replaces the marker file the desk used
    to write under its own folder, which a run could write as well as the desk could.
    """
    name = str(concern or "").strip()
    who = str(session or "").strip()
    if not who or not name or any(c in name + who for c in "\\/:") or name in (".", ".."):
        raise ValueError("a desk session needs a plain session id and concern name")
    _refuse_real_store(RECORD_DIR, env_only=True)
    sessions = _read_desk_sessions()
    sessions[who] = name
    RECORD_DIR.mkdir(parents=True, exist_ok=True)
    temp = _desk_sessions_path().with_name(DESK_SESSIONS_NAME + ".tmp")
    temp.write_text(json.dumps({"sessions": sessions}, indent=2), encoding="utf-8")
    os.replace(temp, _desk_sessions_path())
    return name


def desk_session_concern(session):
    """The concern a session was recorded as having opened, or None."""
    value = _read_desk_sessions().get(str(session or ""))
    return value if isinstance(value, str) and value else None


def desk_names_concern(by, concern):
    """Whether the typed /desk word recorded this session as having opened this concern.

    A binding or a declaration is honoured only when the session that wrote it is recorded
    for the concern it names, so a stamp on its own, which anything that can write the state
    folder could forge, is not enough, and neither is a file under the desk's own folder.
    """
    wanted = str(concern or "").strip()
    return bool(wanted) and desk_session_concern(by) == wanted


def bind_concern(item, concern):
    """Say which concern an item's run belongs to. Written by the dispatching desk.

    The run used to name its own concern in its record, which let it pick the concern whose
    pre-production declarations it wanted to inherit. The binding lives in the state folder
    the gate refuses every write into, and the desk that dispatches the run writes it, since
    a desk has no run record and so is not gated. The record's own concern field is kept as
    information only and the gate never reads it.
    """
    name = str(concern or "").strip()
    if not name or any(c in name for c in "\\/:") or name in (".", ".."):
        raise ValueError("concern %r is not a plain name" % (concern,))
    by = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not by:
        raise PermissionError("a binding records the session that wrote it, and this process "
                              "has no CLAUDE_CODE_SESSION_ID to record")
    if caller_owns_a_run():
        raise PermissionError(
            "a run cannot bind a concern; the desk that dispatches it does. A session whose "
            "Claude program is installed somewhere unusual is not recognised as one, and "
            "reads as a run here, until install.claude_image in the site file names that "
            "program.")
    return bind_by(item, concern, by)


def bind_by(item, concern, by):
    """Write a binding stamped with the given session. bind_concern stamps its own; the
    prompt hook stamps the session Jon typed in, for an item typed as /desk <item>."""
    name = str(concern or "").strip()
    if not name or any(c in name for c in "\\/:") or name in (".", ".."):
        raise ValueError("concern %r is not a plain name" % (concern,))
    if not by:
        raise PermissionError("a binding needs the session that wrote it")
    # Only the variable counts here. The installed copy is trusted to write run records and
    # markers, but a binding decides whose declarations apply, so being the installed copy
    # is not enough to write one.
    _refuse_real_store(RECORD_DIR, env_only=True)
    bindings = _read_bindings()
    bindings[_key(item)] = {"concern": name, "by": by}
    RECORD_DIR.mkdir(parents=True, exist_ok=True)
    temp = _bindings_path().with_name(BINDINGS_NAME + ".tmp")
    temp.write_text(json.dumps(bindings, indent=2), encoding="utf-8")
    os.replace(temp, _bindings_path())
    return name


def _drop_binding(item):
    """Forget which concern an item was bound to, when its run is finished."""
    bindings = _read_bindings()
    if _key(item) not in bindings:
        return
    del bindings[_key(item)]
    temp = _bindings_path().with_name(BINDINGS_NAME + ".tmp")
    try:
        temp.write_text(json.dumps(bindings, indent=2), encoding="utf-8")
        os.replace(temp, _bindings_path())
    except OSError:
        pass


def bound_concern(item):
    """The concern an item is bound to, or None. An item with no binding has none.

    A binding is only honoured when the session that wrote it has no unfinished record. The
    writer stamps its own session id on it, and a run that wrote its own binding carries the
    session of its own record, so the reader drops it. That is what makes the check hold on
    the reading side, where a run cannot reach, rather than only in the writer.
    """
    if item is None:
        return None
    try:
        value = _read_bindings().get(_key(item))
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    concern, by = value.get("concern"), value.get("by")
    if not (isinstance(concern, str) and concern and isinstance(by, str) and by):
        return None
    if by in unfinished_sessions():
        return None
    if not desk_names_concern(by, concern):
        return None
    return concern


def add_preprod_write(item, entries):
    """Append what a preprod-write call went through on, so the desk and the report can show it.

    Each entry is host, schema, object and reason, and gets an at stamp here. Nothing
    reads this list to decide anything; it is only a record that the gate let the call
    through without an approval word, and why.
    """
    rec = _require(item)
    kept = list(rec.get("preprod_writes") or [])
    stamp = _now()
    for entry in entries or []:
        kept.append({"host": entry.get("host"), "schema": entry.get("schema"),
                     "object": entry.get("object"), "reason": entry.get("reason"),
                     "at": stamp})
    rec["preprod_writes"] = kept
    return _write(rec)


def _is_measured(entry):
    """One measurement entry carrying a number rather than an adjective.

    A bool is not a number here. True passes isinstance(x, int) in Python and "it was
    true" is not a measurement.

    Three key names are accepted because both shapes are in use: value on its own, and
    the before and after pair that SKILL.md asks a falsifier for and that every caller
    in this repository writes.
    """
    if not isinstance(entry, dict):
        return False
    for field in ("value", "before", "after"):
        found = entry.get(field)
        if isinstance(found, (int, float)) and not isinstance(found, bool):
            return True
    return False


def set_verdict(item, verdict):
    """The falsifier's answer, refused unless something in it was actually measured.

    The rule used to be a non-empty list, which accepted ["clean", "fine"], [None],
    [False] and ["403000"], the last of those being a number written as prose. Each of
    them then satisfied the phase rule and released the run. A verdict now has to carry
    at least one entry that is a dict with a real number in it.

    The item is validated before the verdict is read, because verdict.get on None
    raised AttributeError from a function whose whole job is to refuse bad input.
    """
    rec = _require(item)
    if not isinstance(verdict, dict):
        raise ValueError("a verdict is a dict carrying a measurements list, not %r"
                         % (type(verdict).__name__,))
    measurements = verdict.get("measurements")
    if not isinstance(measurements, list) or not measurements:
        raise ValueError("a verdict with no measured number is not a verdict: "
                         "measurements must be a non-empty list")
    if not any(_is_measured(entry) for entry in measurements):
        raise ValueError("a verdict with no measured number is not a verdict: at "
                         "least one measurement must be a dict carrying a numeric "
                         "value, or before and after")
    rec["verdict"] = verdict
    return _write(rec)


def needs_stop_block(session=None, cwd=None):
    """The live record this stop should block on, or None.

    Returns the record itself rather than a boolean, because the caller needs the item
    number for its message and its own sentinel file, and looking it up a second time
    is how it ends up reading a different run than the one it matched.
    """
    rec = find_for(session=session, cwd=cwd)
    if rec and rec.get("phase") == "build" and rec.get("verdict") is None:
        return rec
    return None


def _clear_side_effects(key):
    """Disarm what a run left behind: its approval markers and its stop-nag sentinels.

    Both are keyed on the item, so a finished run's markers would otherwise keep a
    granted class open for the rest of the session and its nag sentinel would suppress
    the first block of the next run on the same item. Only this item's files are
    touched; another run's markers are none of this run's business.
    """
    _refuse_real_store(MARKER_DIR)
    removed = []
    _drop_binding(key)
    # By the item each marker names, not by a glob on the filename. Measured: finishing
    # work-paste deleted work-paste-fire's markers too, so one run's release revoked a
    # live run's approval and nothing said so.
    for path in markers_for(key):
        try:
            path.unlink()
            removed.append(path)
        except OSError:
            pass
    # The sentinels carry the item in the file the same way, and for the same reason:
    # the name is item and session joined by a dash with nothing escaping a dash
    # inside either, so finishing work-paste deleted work-paste-fire's sentinel and
    # re-blocked a run that had already been let past.
    for path in nag_sentinels_for(key):
        try:
            path.unlink()
            removed.append(path)
        except OSError:
            pass
    return removed


def finish(item):
    """Move a finished run's record aside so nothing keeps gating on it.

    Nothing removed a run record before this existed: /work created one and no phase,
    word or command ever cleared it, which is why a record sitting at done or paused
    kept gating every default-branch push in every repository until it was deleted by
    hand. Allowed at done, paused or orphaned, which are the three phases that gate
    nothing, and also on a stale record, which is what a killed session leaves at build
    with nobody left to move it. Orphaned belongs on that list because sweep is what
    produces it and nothing else could ever clear one. Refused otherwise, naming the
    phase, so a run still under way cannot be released out from under itself. The file
    is moved, never deleted, because it carries the baselines and the verdict.
    """
    # The fence runs first, before anything reads or moves a file. It used to run at
    # the end, inside _clear_side_effects, which is after the archive directory was
    # created and after os.replace had already moved a real record. FINISHED_DIR was
    # also never fenced at all, so a fixture patching three globals of four, which is
    # the exact shape of the leak on 2026-09-02, still wrote the live store.
    _refuse_real_store(FINISHED_DIR)
    _refuse_real_store(RUNS_DIR)
    key = _key(item)
    rec = _require(item)
    phase = rec.get("phase")
    # A run releasing itself is what these two checks stop. A paused record is let go only
    # when the typed pause word marked it, and a record at report only once its verdict is
    # set, which is the documented order. Build and the rest are refused below, and a stale
    # record is what a killed session leaves and goes either way.
    if not stale(rec):
        if phase == "paused" and not pause_marker_exists(item):
            raise ValueError("AB#%s is paused but no typed pause marks it, so a run cannot "
                             "release itself from there." % key)
        if phase == "report" and rec.get("verdict") is None:
            raise ValueError("AB#%s is at phase 'report' with no verdict set, so it is not "
                             "finished." % key)
    if phase not in CLOSED_PHASES and phase != "report" and not stale(rec):
        raise ValueError("AB#%s is at phase %r, not done, paused or orphaned, and its "
                         "heartbeat is younger than %d hours; a run still in progress "
                         "is not released. Move it to done or type pause first."
                         % (key, phase, STALE_HOURS))
    FINISHED_DIR.mkdir(parents=True, exist_ok=True)
    # Microseconds, because two finishes of one item inside the same second collided on
    # the archive name and os.replace destroyed the record archived first. The
    # existence check is the belt to that brace.
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    finished_path = FINISHED_DIR / ("finished-%s-%s.json" % (key, timestamp))
    if finished_path.exists():
        raise ValueError("refusing to archive AB#%s over %s, which already exists"
                         % (key, finished_path))
    os.replace(record_path(item), finished_path)
    _clear_side_effects(key)
    return finished_path


def owns_only_finished(session):
    """Whether this session has an archived finished record and no unfinished one.

    Such a session ran something that is over. It is not Jon at the keyboard in the
    sense the gate allows with no run at all, so a gated call from it is refused.
    """
    if not session or session == "none":
        return False
    if session in unfinished_sessions():
        return False
    if any(rec.get("session") == session for rec in live_records()):
        return False
    if not FINISHED_DIR.exists():
        return False
    for path in FINISHED_DIR.glob("finished-*.json"):
        ok, rec = _read_json(path)
        if ok and isinstance(rec, dict) and rec.get("session") == session:
            return True
    return False


def sweep(session):
    """What a session end does to the runs that session owned.

    Done, paused or stale gets finished, since there is nothing left to do with it.
    Anything else gets marked orphaned and left exactly where it is: an orphaned
    record is not live, so it gates nothing and blocks no later run, while its
    baselines and its half-finished phase stay readable. Returns one pair per record,
    the item and what happened to it.

    Each record is handled inside its own guard, and one that raises is reported as
    failed rather than ending the sweep. A record whose file was held open by a reader
    raised on the first of three and left the other two live and gating for the next
    four hours, and a record file with no item key does the same thing with no locking
    involved at all. The hook that calls this prints to stderr and exits zero, so an
    abort here is silent.

    A falsy session sweeps nothing rather than everything. A record whose own session
    is unknown must not be swept by any session that also could not read its id,
    because there is no way to tell whose it was; staleness clears that case instead,
    four hours later, without guessing.
    """
    actions = []
    if not session:
        return actions
    for rec in load_all():
        if rec.get("session") != session:
            continue
        item = rec.get("item")
        try:
            if item is None:
                raise ValueError("the record file carries no item name")
            if rec.get("phase") in ("done", "paused") or stale(rec):
                finish(item)
                actions.append((item, "finished"))
            else:
                set_phase(item, "orphaned")
                actions.append((item, "orphaned"))
        except Exception as exc:
            actions.append((item, "failed: %s" % exc))
    return actions


def sweep_dead(live_sessions):
    """What a sweep from outside does to runs whose session is no longer alive.

    sweep acts on the session that is ending. This one is for a desk that lists the
    sessions still alive and clears what is left behind by a session that died without
    firing SessionEnd. live_sessions is a set of session id strings known to be alive.

    A record is skipped when its session is in that set, and skipped when its pid still
    answers, because a session the listing missed may still own it; that second guard
    is what keeps an empty set from orphaning a live run. Whatever is left follows the
    outcome rule sweep uses: done, paused or stale goes to finish(), anything else is
    set to orphaned. A record whose recorded worktree no longer exists on disk is
    finished rather than orphaned, since nothing is left to resume. A worktree that is
    not an absolute path counts as no usable path, so the record is orphaned. A record
    whose pid is not an integer and that is stale is finished before the pid is asked
    about. A record already at phase orphaned whose worktree still exists and that is not
    stale is skipped silently rather than reported again.

    Returns one pair per record acted on, the item and what happened, the shape sweep
    returns. A file that does not parse is reported and never deleted. Each record is
    handled inside its own guard, as in sweep.
    """
    live = set(live_sessions or ())
    actions = []
    for path in corrupt_records():
        actions.append((path.stem, "unreadable record, left in place: %s" % path.name))
    for rec in load_all():
        item = rec.get("item")
        try:
            if item is None:
                raise ValueError("the record file carries no item name")
            session = rec.get("session")
            if session and session in live:
                continue
            pid = rec.get("pid")
            if (not isinstance(pid, int) or isinstance(pid, bool)) and stale(rec):
                # No pid to ask about and no sign of life for hours: nothing to wait on.
                finish(item)
                actions.append((item, "finished"))
                continue
            if pid_alive(pid):
                continue
            worktree = rec.get("worktree")
            # A worktree string that is not an absolute path is no usable path, so it
            # can neither prove the tree is gone nor that it is still there.
            usable = (isinstance(worktree, str) and worktree.strip()
                      and Path(worktree).is_absolute())
            gone = bool(usable) and not Path(worktree).exists()
            if rec.get("phase") == "orphaned" and not gone and not stale(rec):
                # Already reported on an earlier sweep and still resumable, with a worktree
                # or without one.
                continue
            if rec.get("phase") in ("done", "paused") or stale(rec):
                finish(item)
                actions.append((item, "finished"))
            elif gone:
                # finish refuses a live phase, so close it first; orphaned is closed.
                set_phase(item, "orphaned")
                finish(item)
                actions.append((item, "finished"))
            else:
                set_phase(item, "orphaned")
                actions.append((item, "orphaned"))
        except Exception as exc:
            actions.append((item, "failed: %s" % exc))
    return actions
