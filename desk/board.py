r"""The desk board: a read-only live view of every desk concern, served on localhost.

    py -X utf8 board.py serve [--port N] [--detach]
    py -X utf8 board.py probe [--port N]

with board.py named by its full path in the desk folder of the tooling checkout.
launch-board.cmd beside this file is what the /desk-board command and the Desk board custom
agent run: it reuses a board already on the port or starts one with serve --detach.

A desk prints its status block at resume and at close and nothing in between, so this
rebuilds each concern's status model from the files every desk already writes and serves
it as one page with a collapsible row per concern. The design is BOARD-DESIGN.md beside
this file.

The board writes nothing anywhere except its own cache folder under
%LOCALAPPDATA%/deskboard/, which holds the ADO title and state cache. The one write it
cannot rule out is the az CLI's own, since the ADO title read gets its token from az: that
call runs with az's command log and telemetry switched off and at most once in 30 minutes,
so what is left is az rewriting its own session file ~/.azure/az.sess, measured at about
once an hour with the same bytes. The shim's temp file goes in the cache folder. It imports and calls
none of the writers BOARD-DESIGN.md lists, and tests/test_board.py reads this source to hold
that. Every action still happens as a word typed into a desk pane; the page only puts the
exact word on the clipboard.

build(concern) returns the model screen.render_status reads, assembled the way the resume
in SKILL.md assembles it, with three differences that follow from being read-only: swept
carries one line saying the board never sweeps, no row carries a delta marker because that
needs an ADO state diff, and a thread's title comes from the board's own ADO cache rather
than a live read.

The run store is parsed once per refresh and every record is cached by path, mtime and
size, so a quiet pass rereads nothing, and the whole rebuild is skipped while no watched
file or folder has changed and the minute has not turned. The minute is in the signature
because ages, staleness and process liveness move with the clock and not with any file.

Liveness comes from three undocumented sources, each read defensively. The gate's
desk-sessions.json maps a session to a concern and is read, never written. The harness
registry under ~/.claude/sessions/<pid>.json says whether that session's process runs: a
desk is live when its pid is running and the process creation time equals procStart, dead
when the pid is gone or now belongs to a different process, and unknown when a field is
missing or the creation time cannot be read. nodeterm's agent-status.json joins a session
to a node id and its context percent.

The tracker is the one the site config names. The board has a reader for one kind, and
with any other kind, or none, it runs as it does under --no-ado: no title cache is made,
no token is asked for, ado_read is never imported, a thread's title is its key, the page
drops its tracker column and its header says no tracker is configured.
"""

import argparse
import ctypes
import datetime as dt
import errno
import http.client
import http.server
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import desksite  # noqa: E402
import threads  # noqa: E402
import store  # noqa: E402
import screen  # noqa: E402
import seen  # noqa: E402
import dispatch  # noqa: E402
import hands_check  # noqa: E402

run_record = store.run_record

# A fixed port, checked free on 2026-11-03, so the launch line and the page agree.
PORT = 47821
BIND = "127.0.0.1"
POLL_SECONDS = 10
ADO_REFRESH_SECONDS = 300
ADO_TOKEN_SECONDS = 1800
# The az CLI writes a command log and appends a telemetry log on every call unless these
# say no, and both land under ~/.azure, outside the board's own folder.
AZ_QUIET_ENV = {"AZURE_CORE_COLLECT_TELEMETRY": "no", "AZURE_LOGGING_ENABLE_LOG_FILE": "no"}
LANDED_WINDOW_HOURS = 24
SHIM_LIST_SECONDS = 10
SIGNATURE_REUSE_SECONDS = 1.0
REQUEST_TIMEOUT_SECONDS = 15
# Windows takes about two seconds to refuse a loopback connect to a closed port, so the
# probe waits longer than that before it calls a silent holder something else.
PROBE_TIMEOUT_SECONDS = 5
# How long serve --detach waits for the server it started to answer as the board.
DETACH_WAIT_SECONDS = 15
# The board answers this path with this exact body, so a stranger that copies the Server
# header or answers every path 200 is still not taken for the board.
IDENTITY_PATH = "/api/identity"
IDENTITY = b"desk board 1\n"
# probe's exit codes: the board, something else, nothing listening.
PROBE_EXIT = {"board": 0, "other": 1, None: 3}
# WSAEADDRINUSE, and WSAEACCES, which Windows gives for a port held exclusively or reserved.
_HELD_ERRNOS = {errno.EADDRINUSE, errno.EACCES, 10048, 10013}

_HOME = desksite.siteconfig.home()
REGISTRY_DIR = desksite.siteconfig.claude_dir() / "sessions"
AGENT_STATUS = (Path(os.environ.get("APPDATA") or (_HOME / "AppData" / "Roaming"))
                / "node-terminal" / "agent-status.json")
CACHE_DIR = (Path(os.environ.get("LOCALAPPDATA") or (_HOME / "AppData" / "Local"))
             / "deskboard")
ADO_CACHE_NAME = "ado-cache.json"
# The tracker's address and kind, from the site config. The address is None and the kind
# is none on a machine with no tracker, and _tracker_on() then keeps every reader below
# switched off.
ADO_ORG = desksite.TRACKER_ORG
TRACKER_KIND = desksite.TRACKER_KIND
NO_TRACKER_LINE = "no tracker is configured"

SWEPT_LINE = ("not run: the board is read-only and never sweeps; the desk's resume and "
              "/desk check do")

# A FILETIME is in 100 ns units, so this is one millisecond either way.
_PROCSTART_TOLERANCE = 10000

_DATE_STEM = re.compile(r"\d{4}-\d{2}-\d{2}")
_APPROVAL_NAME = re.compile(r"^(?P<label>[A-Za-z0-9._-]+?)-(?P<stamp>\d{8}-\d{6})"
                            r"(?:-(?P<n>\d+))?\.html$")
_SHIM_ROW = re.compile(r"^(?P<id>\S+) \[(?P<kind>[^\]]+)\] (?P<rest>.*)$")


# ---------------------------------------------------------------- small readers

def _read_json(path):
    """A JSON file as parsed, or None for anything that is missing or will not parse."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _ms_to_dt(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return dt.datetime.fromtimestamp(value / 1000.0)
    except (OSError, OverflowError, ValueError):
        return None


def _iso(value):
    return value.isoformat(timespec="seconds") if isinstance(value, dt.datetime) else None


def _age_text(then, now=None):
    """A short age such as 4m, 3h or 2d, or None when there is no time to measure from."""
    if not isinstance(then, dt.datetime):
        return None
    seconds = ((now or dt.datetime.now()) - then).total_seconds()
    if seconds < 0:
        return "future"
    if seconds < 90:
        return "%ds" % seconds
    if seconds < 90 * 60:
        return "%dm" % (seconds // 60)
    if seconds < 36 * 3600:
        return "%dh" % (seconds // 3600)
    return "%dd" % (seconds // 86400)


_TEXT_CACHE = {}


def _cached_text(path):
    """A small text file's contents, reread only when its mtime or size moved."""
    try:
        st = path.stat()
    except OSError:
        _TEXT_CACHE.pop(str(path), None)
        return None
    sig = (st.st_mtime_ns, st.st_size)
    hit = _TEXT_CACHE.get(str(path))
    if hit and hit[0] == sig:
        return hit[1]
    try:
        text = threads.read_text_tolerant(path, default="")
    except (OSError, UnicodeDecodeError):
        return None
    _TEXT_CACHE[str(path)] = (sig, text)
    return text


# ---------------------------------------------------------------- the store pass

_RECORD_CACHE = {}


def _cached_record(path):
    """One record, parsed by store's own reader and kept until its mtime or size moves."""
    try:
        st = path.stat()
    except OSError:
        return None, None
    sig = (st.st_mtime_ns, st.st_size)
    hit = _RECORD_CACHE.get(str(path))
    if hit and hit[0] == sig:
        return hit[1], st
    rec = store._read(path)
    _RECORD_CACHE[str(path)] = (sig, rec)
    return rec, st


def store_pass():
    """Both directories of the run store, listed once and parsed only where they changed.

    Live records first and then the archive, in file name order, the same order
    store.all_records gives, so every filter below sees what store would have seen.
    """
    out = {"live": [], "finished": []}
    keep = set()
    for label, directory in (("live", store.RUNS_DIR), ("finished", store.FINISHED_DIR)):
        for path in store._record_files(directory):
            rec, st = _cached_record(path)
            if rec is None:
                continue
            keep.add(str(path))
            out[label].append({"path": path, "name": path.name, "mtime": st.st_mtime,
                               "rec": rec})
    for stale in set(_RECORD_CACHE) - keep:
        _RECORD_CACHE.pop(stale, None)
    return out


def _returned(sp, ts, keys):
    """store.returned_since over the parsed pass: archived after ts by store._landed, oldest first."""
    cut = store._as_datetime(ts)
    if cut is None:
        raise ValueError("no moment to measure returns from: %r" % (ts,))
    found = []
    for entry in sp["finished"]:
        landed = store._landed(entry["path"], entry["mtime"])
        if landed is not None and landed > cut and store._in_keys(entry["rec"], keys):
            rec = dict(entry["rec"])
            rec["landed"] = landed.isoformat(timespec="minutes")
            found.append((landed, rec))
    found.sort(key=lambda pair: pair[0])
    return [rec for _, rec in found]


def _stuck(sp, keys):
    """store.stuck over the parsed pass, in its own order and by its own rules."""
    rows = []
    for entry in sp["live"]:
        rec = entry["rec"]
        if keys is not None and not store._in_keys(rec, keys):
            continue
        if store.UNREADABLE in rec:
            rows.append(rec)
        elif rec.get("phase") == "orphaned":
            rows.append(rec)
        elif store._is_stale(rec):
            rows.append(rec)
        elif rec.get("phase") == "build" and rec.get("verdict") is None:
            rows.append(rec)
    return rows


def _hands(sp, keys):
    """store.hands over the parsed pass: every open hands item, one row each."""
    rows = []
    for entry in sp["live"] + sp["finished"]:
        rec = entry["rec"]
        if keys is not None and not store._in_keys(rec, keys):
            continue
        if store.UNREADABLE in rec:
            rows.append(rec)
            continue
        items = rec.get("hands", [])
        if not isinstance(items, list):
            rows.append({store.UNREADABLE: store._name_for(rec)})
            continue
        for item in items:
            if not isinstance(item, dict):
                rows.append({store.UNREADABLE: store._name_for(rec)})
                continue
            if item.get("done") is True:
                continue
            row = {"item": rec.get("item")}
            row.update({key: item.get(key) for key in store._HAND_KEYS})
            rows.append(row)
    return rows


def _why(rec):
    """The STUCK why, in store.stuck's own order and words, as SKILL.md asks the desk."""
    if rec.get("phase") == "orphaned":
        return "orphaned, which the session end sweep sets and nothing promotes"
    if store._is_stale(rec):
        return ("heartbeat older than %s hours, or missing, unparseable or in the future, "
                "which is what a hard kill leaves behind" % (store.STALE_HOURS,))
    if rec.get("phase") == "build" and rec.get("verdict") is None:
        return "parked at build with no verdict, work that stopped rather than in progress"
    return ""


# ---------------------------------------------------------------- liveness

_PROCESS_TIMES = None


def _creation_filetime(pid):
    """The process's creation time as a FILETIME integer, or None when it cannot be read."""
    global _PROCESS_TIMES
    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes
        if _PROCESS_TIMES is None:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k32.GetProcessTimes.argtypes = ([wintypes.HANDLE]
                                            + [ctypes.POINTER(wintypes.FILETIME)] * 4)
            k32.CloseHandle.argtypes = [wintypes.HANDLE]
            _PROCESS_TIMES = k32
        k32 = _PROCESS_TIMES
        handle = k32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return None
        try:
            times = [wintypes.FILETIME() for _ in range(4)]
            if not k32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
                return None
            return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        finally:
            k32.CloseHandle(handle)
    except (OSError, AttributeError, ValueError, OverflowError):
        return None


def _registry_entry(data):
    """One harness registry file read into a liveness answer.

    live, dead or unknown. A missing or unreadable field is unknown and never dead, since
    the format is undocumented and a reader that guesses dead hides a running desk.
    """
    pid = data.get("pid")
    proc_start = data.get("procStart")
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        state, why = "unknown", "no pid in the registry entry"
    elif not threads._pid_is_live(pid):
        state, why = "dead", "pid %d is not running" % pid
    else:
        try:
            expected = int(str(proc_start))
        except (TypeError, ValueError):
            expected = None
        created = _creation_filetime(pid)
        if expected is None:
            state, why = "unknown", "pid %d runs but the entry carries no procStart" % pid
        elif created is None:
            state, why = "unknown", "pid %d runs but its creation time cannot be read" % pid
        elif abs(created - expected) <= _PROCSTART_TOLERANCE:
            state, why = "live", "pid %d runs and its creation time matches" % pid
        else:
            state, why = "dead", "pid %d now belongs to a different process" % pid
    status = data.get("status") if data.get("status") in ("idle", "busy") else None
    updated = _ms_to_dt(data.get("statusUpdatedAt")) or _ms_to_dt(data.get("updatedAt"))
    name = data.get("name") if isinstance(data.get("name"), str) else None
    return {"state": state, "why": why, "pid": pid if isinstance(pid, int) else None,
            "status": status, "updated": updated, "name": name}


def read_registry():
    """Session id to liveness, from every harness registry file that parses."""
    found = {}
    try:
        files = sorted(REGISTRY_DIR.glob("*.json"))
    except OSError:
        return found
    for path in files:
        data = _read_json(path)
        if not isinstance(data, dict):
            continue
        sid = data.get("sessionId")
        if isinstance(sid, str) and sid:
            found[sid] = _registry_entry(data)
    return found


def read_desk_sessions():
    """The gate's session to concern map, read through run_record's own reader, never written."""
    try:
        sessions = run_record._read_desk_sessions()
    except Exception:
        return {}
    return {k: v for k, v in sessions.items() if isinstance(k, str) and isinstance(v, str)}


def read_agent_status():
    """Session id to {node, context, updated}, from nodeterm's agent-status.json."""
    data = _read_json(AGENT_STATUS)
    found = {}
    if not isinstance(data, dict):
        return found
    nodes = data.get("nodes") if isinstance(data.get("nodes"), dict) else {}
    inbox = data.get("inbox") if isinstance(data.get("inbox"), dict) else {}
    inbox_nodes = inbox.get("nodes") if isinstance(inbox.get("nodes"), dict) else {}
    for node_id, node in nodes.items():
        if not isinstance(node, dict):
            continue
        sid = node.get("sessionId")
        if not isinstance(sid, str) or not sid:
            continue
        extra = inbox_nodes.get(node_id) if isinstance(inbox_nodes.get(node_id), dict) else {}
        context = extra.get("contextPercent")
        if isinstance(context, bool) or not isinstance(context, (int, float)):
            context = None
        found[sid] = {"node": node_id, "context": context,
                      "updated": _ms_to_dt(node.get("updatedAt"))}
    return found


def _shim_path():
    """The canvas shim as a path, or None on a machine that has none."""
    return Path(dispatch.SHIM) if dispatch.SHIM else None


def read_shim_list():
    """The shim's list rows, or a reason they could not be had.

    Only a node with canvas control can call the shim, and the shim says so on stderr and
    exits 1 otherwise, so the board asks only when its environment carries the grant and
    reports the reason when it does not.
    """
    if not os.environ.get("NODETERM_CANVAS_CONTROL"):
        return {"rows": {}, "error": "this process has no nodeterm canvas control"}
    shim = _shim_path()
    sh = desksite.git_tool("sh")
    if shim is None or not shim.is_file() or not Path(sh).is_file():
        return {"rows": {}, "error": "no shim or no sh to run it with"}
    # The shim makes and removes a temp file with mktemp on every call, so its temp folder
    # is the board's own cache folder rather than the shared one.
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, TMPDIR=str(CACHE_DIR), TMP=str(CACHE_DIR), TEMP=str(CACHE_DIR))
        proc = subprocess.run([sh, str(shim), "list"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=20, shell=False,
                              env=env)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"rows": {}, "error": "shim list did not run: %s" % (exc,)}
    if proc.returncode != 0:
        return {"rows": {}, "error": "shim list exited %s: %s"
                % (proc.returncode, (proc.stderr or "").strip()[:200])}
    rows = {}
    for line in (proc.stdout or "").splitlines():
        match = _SHIM_ROW.match(line.strip())
        if not match:
            continue
        rest = match.group("rest")
        title, _, state = rest.rpartition(" \u2014 ")
        if not title or not state[:1].isupper():
            title, state = rest, ""
        rows[match.group("id")] = {"kind": match.group("kind"), "title": title,
                                   "state": state}
    return {"rows": rows, "error": None}


# ---------------------------------------------------------------- ADO cache

class AdoCache:
    """Title, state and project per numeric thread key, in the board's own folder.

    Read in memory by every build and refreshed only by refresh(), which the server runs
    on a background thread every ADO_REFRESH_SECONDS. ado_read raises SystemExit rather
    than an exception on a refused item or an HTTP error, so every call is wrapped in a
    BaseException catch: a lost read is an error line on the item, never a dead thread.
    """

    def __init__(self, folder=None):
        self.folder = Path(folder) if folder is not None else CACHE_DIR
        self.lock = threading.Lock()
        self.items = {}
        self.last = {"at": None, "error": None, "count": 0}
        self.version = 0
        self._token = None
        self._token_at = 0.0
        data = _read_json(self.folder / ADO_CACHE_NAME)
        if isinstance(data, dict) and isinstance(data.get("items"), dict):
            self.items = {str(k): v for k, v in data["items"].items() if isinstance(v, dict)}
            if isinstance(data.get("last"), dict):
                self.last = data["last"]

    def get(self, key):
        with self.lock:
            entry = self.items.get(str(key))
            return dict(entry) if entry else None

    def snapshot(self):
        with self.lock:
            return {"last": dict(self.last), "count": len(self.items)}

    def _save(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        target = self.folder / ADO_CACHE_NAME
        temp = target.with_name("%s.%d.tmp" % (target.name, os.getpid()))
        with self.lock:
            text = json.dumps({"items": self.items, "last": self.last}, indent=2)
        temp.write_text(text, encoding="utf-8")
        os.replace(str(temp), str(target))

    def _get_token(self, ado_read):
        """One az call per ADO_TOKEN_SECONDS rather than one per refresh, run quiet."""
        if self._token and time.monotonic() - self._token_at < ADO_TOKEN_SECONDS:
            return self._token
        os.environ.update(AZ_QUIET_ENV)
        self._token = ado_read.token()
        self._token_at = time.monotonic()
        return self._token

    def refresh(self, keys):
        """Read title and state for every numeric key, and save the cache.

        With no tracker configured nothing is read and nothing is saved, whoever made the
        cache, so there is no route from here to ado_read on such a machine.
        """
        if not _tracker_on():
            return {}, {}
        keys = sorted({str(k) for k in keys if str(k).isdigit()}, key=int)
        now = dt.datetime.now().isoformat(timespec="seconds")
        got, errors = {}, {}
        try:
            import ado_read
            token = self._get_token(ado_read)
            for offset in range(0, len(keys), 150):
                chunk = keys[offset:offset + 150]
                url = ("%s_apis/wit/workitems?ids=%s&fields=System.Title,System.State,"
                       "System.TeamProject&errorPolicy=omit&api-version=%s"
                       % (ADO_ORG, ",".join(chunk), ado_read.WIT_API))
                try:
                    raw = ado_read.request(url, token)
                except BaseException as exc:
                    self._token = None
                    for key in chunk:
                        errors[key] = "batch read failed: %s" % (str(exc)[:160],)
                    continue
                for value in raw.get("value") or []:
                    if not isinstance(value, dict):
                        continue
                    fields = value.get("fields") or {}
                    got[str(value.get("id"))] = {
                        "title": fields.get("System.Title"),
                        "state": fields.get("System.State"),
                        "project": fields.get("System.TeamProject"),
                        "read": now, "error": None}
                for key in chunk:
                    if key not in got and key not in errors:
                        errors[key] = "not returned (deleted or not visible)"
            pass_error = None
        except BaseException as exc:
            pass_error = "ADO read failed: %s" % (str(exc)[:200],)
            for key in keys:
                errors.setdefault(key, pass_error)
        with self.lock:
            for key, entry in got.items():
                self.items[key] = entry
            for key, why in errors.items():
                old = self.items.get(key) or {}
                self.items[key] = dict(old, error=why, tried=now)
            self.last = {"at": now, "error": pass_error, "count": len(got)}
            self.version += 1
        try:
            self._save()
        except OSError as exc:
            with self.lock:
                self.last["error"] = "cache not saved: %s" % (exc,)
        return got, errors


class NoTracker:
    """What stands in for the title cache when no tracker the board can read is configured.

    It answers the calls the rest of the board makes of AdoCache and reads nothing: no
    cache file, no token and no import of ado_read. Every key comes back unknown, so a
    thread's title is its key, refresh does nothing, and the snapshot carries the line
    saying no tracker is configured.
    """

    version = 0

    def get(self, key):
        return None

    def snapshot(self):
        return {"last": {"at": None, "error": NO_TRACKER_LINE, "count": 0}, "count": 0}

    def refresh(self, keys):
        return {}, {}


def _tracker_on():
    """True when the site config names a tracker this board has a reader for.

    Read off the module level names at call time, so a test that rebinds TRACKER_KIND or
    ADO_ORG moves every reader at once.
    """
    return TRACKER_KIND == desksite.READABLE_TRACKER and bool(ADO_ORG)


def _title_cache():
    """The cache a build reads titles from: AdoCache with a tracker, NoTracker without."""
    return AdoCache() if _tracker_on() else NoTracker()


def open_numeric_keys():
    """Every open numeric thread key across all concerns, which is all the ADO thread reads."""
    keys = set()
    for name in threads.concerns():
        try:
            for row in threads.list_threads(concern=name):
                if row.get("closed") is None and str(row.get("key")).isdigit():
                    keys.add(str(row["key"]))
        except Exception:
            continue
    return keys


# ---------------------------------------------------------------- the model

def _cut_point(folder):
    """The newest screen time in the concern's seen.json, or the start of today."""
    text = _cached_text(folder / "seen.json")
    shaped = None
    if text:
        try:
            shaped = seen._shaped(json.loads(text))
        except ValueError:
            shaped = None
    screens = shaped["screens"] if shaped else {}
    stamped = [(store._as_datetime(v), v) for v in screens.values()]
    stamped = [pair for pair in stamped if pair[0] is not None]
    if stamped:
        return max(stamped, key=lambda pair: pair[0])[1]
    today = dt.datetime.combine(dt.date.today(), dt.time())
    return today.isoformat(timespec="seconds")


def _out(prompt_dir):
    """MM-DD HH:MM off the newest dispatched heading in the thread's prompt folder."""
    if not prompt_dir.is_dir():
        return None
    files = sorted(p for p in prompt_dir.glob("*.md") if _DATE_STEM.fullmatch(p.stem))
    for path in reversed(files):
        text = _cached_text(path) or ""
        heads = [line.strip() for line in text.splitlines()
                 if line.startswith(dispatch.DISPATCHED)]
        if heads:
            return "%s %s" % (path.stem[5:10], heads[-1][len(dispatch.DISPATCHED):].strip())
    return None


def _newest_archive(sp, key):
    """The newest finished record of exactly this key, by the stamp finish writes.

    The microseconds are optional, as they are in store._ARCHIVE_NAME, because a few
    archives end at the seconds, and newest is store._landed rather than the name, since
    an uppercase FINISHED sorts below every lowercase name.
    """
    own = re.compile(r"finished-%s-\d{8}-\d{6}(?:-\d{6})?\.json" % re.escape(key),
                     re.IGNORECASE)
    mine = []
    for entry in sp["finished"]:
        if own.fullmatch(entry["name"]):
            landed = store._landed(entry["path"], entry["mtime"])
            if landed is not None:
                mine.append((landed, entry["name"], entry))
    return max(mine, key=lambda trio: trio[:2])[2] if mine else None


def _live_record(sp, key):
    want = ("%s.json" % key).lower()
    for entry in sp["live"]:
        if entry["name"].lower() == want:
            return entry
    return None


def _hhmm(value):
    when = store._as_datetime(value)
    return when.strftime("%H:%M") if when else (str(value) if value else "--")


def _verdict_text(verdict):
    return screen._verdict_text(verdict)


def _thread_row(name, key, opened, read, sp, hands_rows, ado, today):
    """One THREADS row, field by field as SKILL.md's Building the model sets out."""
    numeric = key.isdigit()
    cached = ado.get(key) if numeric else None
    title = key
    if numeric and cached and cached.get("title"):
        title = cached["title"]
    age = None
    if opened:
        try:
            age = (today - dt.date.fromisoformat(opened)).days
        except ValueError:
            age = None
    prompt_dir = threads.prompt_folder(key, concern=name)
    out = _out(prompt_dir)
    archive = _newest_archive(sp, key)
    back = None
    if archive:
        landed = store._landed(archive["path"], archive["mtime"])
        back = landed.strftime("%H:%M") if landed.date() == today else landed.strftime("%m-%d")
    live = _live_record(sp, key)
    if live and store.UNREADABLE not in live["rec"]:
        rec = live["rec"]
        status = "%s, heartbeat %s" % (rec.get("phase") or "--",
                                       _hhmm(rec.get("heartbeat") or rec.get("started")))
    elif live:
        status = "live record unreadable"
    elif archive and store.UNREADABLE not in archive["rec"]:
        status = _verdict_text(archive["rec"].get("verdict"))
    elif prompt_dir.is_dir():
        status = "dispatched, no record yet"
    else:
        status = "not dispatched"
    blocked = bool(read.get("blocked")) or any(
        isinstance(row, dict) and str(row.get("item") or "").strip().lower() == key.lower()
        and row.get("blocks") is True for row in hands_rows)
    return {"item": key if numeric else key[:6], "key": key, "title": title, "age": age,
            "out": out, "back": back, "status": status, "blocked": blocked}


def _gather(name, sp, ado, now):
    """Everything one concern's row needs: the render_status model and the extras."""
    folder = threads._folder(name)
    today = now.date()
    rows = [r for r in threads.list_threads(concern=name) if r.get("closed") is None]
    keys = [r["key"] for r in rows]
    reads = {key: threads.read_thread(key, concern=name) for key in keys}
    ts = _cut_point(folder)
    returned = _returned(sp, ts, keys)
    stuck = _stuck(sp, keys)
    hands_rows = _hands(sp, keys)

    model_threads = [_thread_row(name, r["key"], r.get("opened"), reads[r["key"]], sp,
                                 hands_rows, ado, today) for r in rows]
    model_returned = [{"item": rec.get("item"), "landed": rec.get("landed"),
                       "phase": rec.get("phase"), "verdict": rec.get("verdict")}
                      for rec in returned]
    model_stuck = []
    for rec in stuck:
        if store.UNREADABLE in rec:
            model_stuck.append({store.UNREADABLE: rec[store.UNREADABLE]})
            continue
        verdict = rec.get("verdict")
        model_stuck.append({"item": rec.get("item"), "phase": rec.get("phase"),
                            "verdict": None if verdict is None else _verdict_text(verdict),
                            "heartbeat": rec.get("heartbeat"), "started": rec.get("started"),
                            "why": _why(rec)})
    decisions = []
    for key in keys:
        for entry in reads[key].get("waiting") or []:
            decisions.append({"text": entry.get("text"), "dated": entry.get("dated"),
                              "thread": key})
    notes = []
    try:
        for decl in threads.preproduction(concern=name):
            if decl.get("expired"):
                continue
            decisions.append({"text": "%s %s pre-production until %s: %s"
                              % (decl.get("host"), decl.get("schema"), decl.get("until"),
                                 decl.get("note")),
                              "dated": decl.get("at")})
    except Exception as exc:
        notes.append("declarations not read: %s" % (exc,))
    decisions.extend(hands_check.decision_rows(hands_rows, today=today))

    model = {
        "concern": threads.concern(concern=name),
        "when": now.strftime("%Y-%m-%d %H:%M"),
        "threads": model_threads,
        "returned": model_returned,
        "stuck": model_stuck,
        "swept": [SWEPT_LINE],
        "hands": hands_rows,
        "decisions": decisions,
    }
    if not _tracker_on():
        # The key is only there when there is no tracker, so a model built with one is
        # exactly the model it always was, and the renderer says what was not read.
        model["tracker"] = desksite.NO_TRACKER

    window = now - dt.timedelta(hours=LANDED_WINDOW_HOURS)
    recent = _returned(sp, window, keys)
    landed_24h = [{"item": rec.get("item"), "landed": rec.get("landed"),
                   "phase": rec.get("phase"), "verdict": _verdict_text(rec.get("verdict"))}
                  for rec in reversed(recent)]
    extras = {"cut_point": ts, "keys": keys, "landed_24h": landed_24h, "notes": notes,
              "folder": str(folder)}
    return model, extras


def build(concern):
    """The model screen.render_status reads, for one named concern, read from disk now.

    A fresh store pass and the ADO cache as it sits on disk. Writes nothing.
    """
    model, _ = _gather(concern, store_pass(), _title_cache(), dt.datetime.now())
    return model


# ---------------------------------------------------------------- the board

def _stations(name, keys, sp, registry, agents, shim):
    """Live records for this concern's threads or bound to it, with the session behind each."""
    try:
        bindings = run_record._read_bindings()
    except Exception:
        bindings = {}
    wanted = {k.lower() for k in keys}
    found = []
    for entry in sp["live"]:
        rec = entry["rec"]
        if store.UNREADABLE in rec:
            continue
        item = str(rec.get("item") or "").strip()
        bound = bindings.get(item) if isinstance(bindings.get(item), dict) else {}
        if item.lower() not in wanted and bound.get("concern") != name:
            continue
        session = rec.get("session") if isinstance(rec.get("session"), str) else None
        reg = registry.get(session) if session else None
        agent = agents.get(session) if session else None
        node = agent["node"] if agent else None
        found.append({
            "item": item, "phase": rec.get("phase"),
            "heartbeat": rec.get("heartbeat"),
            "session": (session or "")[:8],
            "process": reg["state"] if reg else ("gone" if session else "unknown"),
            "node": node,
            "context": agent["context"] if agent else None,
            "shim": (shim["rows"].get(node) or {}).get("state") if node else None,
            "pending": rec.get("pending"),
        })
    return found


def _approvals(name, folder, sp):
    """Approval pages in the concern's folder, newest first, the pending ones marked."""
    approvals = folder / "approvals"
    if not approvals.is_dir():
        return []
    pages = []
    for path in approvals.glob("*.html"):
        match = _APPROVAL_NAME.match(path.name)
        if not match:
            continue
        pages.append({"file": path.name, "item": match.group("label"),
                      "stamp": match.group("stamp"), "n": int(match.group("n") or 1)})
    pages.sort(key=lambda p: (p["stamp"], p["n"]), reverse=True)
    newest = set()
    for page in pages:
        live = _live_record(sp, page["item"])
        pending = None
        if page["item"] not in newest and live and isinstance(live["rec"], dict):
            pending = live["rec"].get("pending") or None
        newest.add(page["item"])
        page["pending"] = bool(pending)
        page["class"] = pending.get("class") if isinstance(pending, dict) else None
        page["url"] = "/approvals/%s/%s" % (name, urllib.parse.quote(page["file"]))
    return pages


def _desk(name, desk_sessions, registry, agents, shim, now):
    """Whether a desk is open on this concern, from the gate's map and the registry."""
    sessions = []
    for sid, concern in desk_sessions.items():
        if concern != name:
            continue
        reg = registry.get(sid)
        agent = agents.get(sid)
        node = agent["node"] if agent else None
        sessions.append({
            "session": sid[:8],
            "state": reg["state"] if reg else "gone",
            "why": reg["why"] if reg else "no harness registry entry for this session",
            "status": reg["status"] if reg else None,
            "updated": reg["updated"] if reg else None,
            "name": reg["name"] if reg else None,
            "node": node,
            "context": agent["context"] if agent else None,
            "shim": (shim["rows"].get(node) or {}).get("state") if node else None,
        })
    rank = {"live": 0, "unknown": 1, "dead": 2, "gone": 3}
    sessions.sort(key=lambda s: (rank.get(s["state"], 4),
                                 -(s["updated"].timestamp() if s["updated"] else 0)))
    best = sessions[0] if sessions else None
    state = best["state"] if best else "none"
    if state == "gone":
        state = "dead"
    out = {"state": state, "status": best["status"] if best else None,
           "last_turn": _age_text(best["updated"], now) if best else None,
           "context": best["context"] if best else None,
           "node": best["node"] if best else None,
           "shim": best["shim"] if best else None,
           "name": best["name"] if best else None,
           "sessions": [dict(s, updated=_iso(s["updated"])) for s in sessions]}
    return out


def _ado_view(key, ado, now):
    if not key.isdigit() or not _tracker_on():
        return {"url": None, "state": None, "read_age": None, "error": None}
    cached = ado.get(key) or {}
    project = cached.get("project")
    if project:
        url = "%s%s/_workitems/edit/%s" % (ADO_ORG, urllib.parse.quote(project), key)
    else:
        url = "%s_workitems/edit/%s" % (ADO_ORG, key)
    read = store._as_datetime(cached.get("read"))
    return {"url": url, "state": cached.get("state"),
            "read_age": _age_text(read, now) if read else None,
            "error": cached.get("error")}


def build_board(ado=None, shim=None, port=PORT):
    """Every concern's model and row, for the JSON endpoint and the page."""
    now = dt.datetime.now()
    ado = ado if ado is not None else _title_cache()
    shim = shim if shim is not None else {"rows": {}, "error": "not asked"}
    sp = store_pass()
    registry = read_registry()
    desk_sessions = read_desk_sessions()
    agents = read_agent_status()
    rows = []
    for name in threads.concerns():
        row = {"concern": name, "error": None}
        try:
            model, extras = _gather(name, sp, ado, now)
            folder = Path(extras["folder"])
            row["model"] = model
            row["text"] = screen.render_status(model, final=False)
            row["extras"] = extras
            row["ado"] = {t["key"]: _ado_view(t["key"], ado, now) for t in model["threads"]}
            row["stations"] = _stations(name, extras["keys"], sp, registry, agents, shim)
            row["approvals"] = _approvals(name, folder, sp)
            real = lambda rows_: [r for r in rows_ if not (isinstance(r, dict)
                                                          and store.UNREADABLE in r)]
            row["counts"] = {
                "threads": len(model["threads"]),
                "returned": len(model["returned"]),
                "stuck": len(model["stuck"]),
                "blocking": sum(1 for h in real(model["hands"]) if h.get("blocks") is True),
                "hands": len(real(model["hands"])),
                "decisions": len(model["decisions"]),
                "pending": sum(1 for a in row["approvals"] if a["pending"]),
            }
        except Exception as exc:
            row["error"] = "%s: %s" % (type(exc).__name__, exc)
            row["counts"] = {}
        row["desk"] = _desk(name, desk_sessions, registry, agents, shim, now)
        rows.append(row)

    def order(row):
        counts = row.get("counts") or {}
        attention = (counts.get("stuck", 0) + counts.get("pending", 0)
                     + counts.get("blocking", 0))
        return (0 if row["desk"]["state"] == "live" else 1, 0 if attention else 1,
                row["concern"])
    rows.sort(key=order)
    return {"generated": now.isoformat(timespec="seconds"), "port": port,
            "poll_seconds": POLL_SECONDS, "concerns": rows,
            "shim": {"error": shim.get("error"), "rows": len(shim.get("rows") or {})},
            "ado": ado.snapshot(), "tracker": _tracker_on()}


def _minute():
    return time.strftime("%Y%m%d%H%M")


def signature(extra=()):
    """What a rebuild depends on: every watched file and folder's mtime, plus the minute."""
    parts = [_minute()]
    parts.extend(extra)

    def stamp(path):
        try:
            st = os.stat(path)
            parts.append((str(path), st.st_mtime_ns, st.st_size))
        except OSError:
            parts.append((str(path), None))

    stamp(threads.DESK_ROOT)
    for name in threads.concerns():
        for root, dirs, files in os.walk(threads.DESK_ROOT / name):
            stamp(root)
            for file in files:
                stamp(os.path.join(root, file))
    for directory in (store.RUNS_DIR, store.FINISHED_DIR):
        stamp(directory)
        for path in store._record_files(directory):
            stamp(path)
    for path in (run_record._desk_sessions_path(), run_record._bindings_path(),
                 AGENT_STATUS, REGISTRY_DIR):
        stamp(path)
    try:
        for path in REGISTRY_DIR.glob("*.json"):
            stamp(path)
    except OSError:
        pass
    try:
        stamp(threads._store().path())
    except Exception:
        pass
    return tuple(parts)


# ---------------------------------------------------------------- the server

class Board:
    """The cached board, rebuilt on request only when the signature moved."""

    def __init__(self, ado=None, shim_reader=read_shim_list, port=PORT):
        self.ado = ado if ado is not None else _title_cache()
        self.port = port
        self.lock = threading.Lock()
        self.build_lock = threading.Lock()
        self.sig = None
        self.sig_at = 0.0
        self.data = None
        self.body = None
        self.shim_reader = shim_reader
        self.shim = {"rows": {}, "error": "not asked yet"}
        self.shim_at = 0.0
        self.builds = 0

    def payload(self):
        """The current board. One request at a time rebuilds it; while one does, every
        other request gets the last finished board rather than queueing behind the build."""
        if not self.build_lock.acquire(blocking=self.data is None):
            with self.lock:
                return self.data
        try:
            if self.shim_reader and time.monotonic() - self.shim_at >= SHIM_LIST_SECONDS:
                try:
                    self.shim = self.shim_reader()
                except Exception as exc:
                    self.shim = {"rows": {}, "error": "shim list failed: %s" % (exc,)}
                self.shim_at = time.monotonic()
            shim_sig = tuple(sorted((k, v.get("state")) for k, v in self.shim["rows"].items()))
            if self.data is not None and time.monotonic() - self.sig_at < SIGNATURE_REUSE_SECONDS:
                return self.data
            sig = signature((self.ado.version, shim_sig, self.shim.get("error")))
            self.sig_at = time.monotonic()
            if sig != self.sig or self.data is None:
                data = build_board(self.ado, self.shim, self.port)
                with self.lock:
                    self.data = data
                    self.body = None
                self.sig = sig
                self.builds += 1
            return self.data
        finally:
            self.build_lock.release()

    def payload_bytes(self):
        """The JSON body, serialized once per build rather than once per request."""
        data = self.payload()
        with self.lock:
            if self.body is None or self.body[0] is not data:
                self.body = (data, json.dumps(data, default=str).encode("utf-8"))
            return self.body[1]


def _allowed_hosts(port):
    return ("localhost:%d" % port, "127.0.0.1:%d" % port)


class Handler(http.server.BaseHTTPRequestHandler):
    """GET only, Host checked on every request, nothing read but what the board serves."""

    server_version = "deskboard"
    sys_version = ""
    # A half-sent request is dropped after this many seconds rather than holding a thread.
    timeout = REQUEST_TIMEOUT_SECONDS

    def __getattr__(self, name):
        # Every method but GET reaches here, since the base class looks up do_<METHOD>
        # and only do_GET exists, so each one is answered 405 rather than 501.
        if name.startswith("do_"):
            return self._not_allowed
        raise AttributeError(name)

    def log_message(self, fmt, *args):
        # The request line is client text, so control bytes are escaped before they reach
        # the terminal running the server, as the standard library's own logger does.
        line = (fmt % args).translate(http.server.BaseHTTPRequestHandler._control_char_table)
        sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), line))

    def _send(self, code, body, ctype, extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _not_allowed(self):
        self._send(405, "the board answers GET only\n", "text/plain; charset=utf-8",
                   {"Allow": "GET"})

    def _host_ok(self):
        return self.headers.get("Host", "") in _allowed_hosts(self.server.server_port)

    def do_GET(self):
        if not self._host_ok():
            self._send(403, "refused: Host must be localhost or 127.0.0.1 on this port\n",
                       "text/plain; charset=utf-8")
            return
        if not self.path.startswith("/"):
            self._send(400, "refused: the request target must be a path\n",
                       "text/plain; charset=utf-8")
            return
        url = urllib.parse.urlsplit(self.path)
        path = url.path
        if path == "/":
            self._send(200, PAGE.replace("@POLL@", str(POLL_SECONDS * 1000)),
                       "text/html; charset=utf-8",
                       {"Content-Security-Policy":
                        "default-src 'none'; script-src 'unsafe-inline'; "
                        "style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:"})
        elif path == IDENTITY_PATH:
            self._send(200, IDENTITY, "text/plain; charset=utf-8")
        elif path == "/api/board":
            self._send(200, self.server.board.payload_bytes(), "application/json; charset=utf-8")
        elif path == "/api/copy-report":
            query = urllib.parse.parse_qs(url.query)
            route = (query.get("route") or ["?"])[0][:40]
            word = (query.get("word") or [""])[0][:80]
            sys.stderr.write("%s copy route=%r word=%r\n" % (time.strftime("%H:%M:%S"),
                                                              route, word))
            self._send(204, b"", "text/plain")
        elif path.startswith("/approvals/"):
            self._approval(path)
        else:
            self._send(404, "not found\n", "text/plain; charset=utf-8")

    def _approval(self, path):
        parts = path.split("/")
        if len(parts) != 4:
            self._send(404, "not found\n", "text/plain; charset=utf-8")
            return
        name = urllib.parse.unquote(parts[2])
        file = urllib.parse.unquote(parts[3])
        if name not in threads.concerns() or not _APPROVAL_NAME.match(file):
            self._send(404, "not found\n", "text/plain; charset=utf-8")
            return
        folder = (threads.DESK_ROOT / name / "approvals").resolve()
        target = (folder / file).resolve()
        if target.parent != folder or not target.is_file():
            self._send(404, "not found\n", "text/plain; charset=utf-8")
            return
        try:
            body = target.read_bytes()
        except OSError:
            self._send(404, "not found\n", "text/plain; charset=utf-8")
            return
        self._send(200, body, "text/html; charset=utf-8",
                   {"Content-Security-Policy":
                    "default-src 'none'; style-src 'unsafe-inline'; img-src data:"})


class BoardServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, address, board):
        super().__init__(address, Handler)
        self.board = board


def _ado_loop(board, stop):
    while not stop.is_set():
        try:
            board.ado.refresh(open_numeric_keys())
        except BaseException as exc:
            sys.stderr.write("ADO refresh failed: %s\n" % (exc,))
        stop.wait(ADO_REFRESH_SECONDS)


def probe(port, timeout=None):
    """What answers GET IDENTITY_PATH on 127.0.0.1 at port: "board" when the reply is a 200
    carrying the board's Server header and exactly the IDENTITY body, None when the connect
    is refused, and "other" for anything else, a timeout and a non-HTTP reply included."""
    conn = http.client.HTTPConnection(BIND, port, timeout=timeout or PROBE_TIMEOUT_SECONDS)
    try:
        conn.putrequest("GET", IDENTITY_PATH, skip_host=True)
        conn.putheader("Host", "localhost:%d" % port)
        conn.endheaders()
        resp = conn.getresponse()
        status, server = resp.status, (resp.getheader("Server") or "").split()
        # One byte past the marker is read, so a longer body is told apart from it.
        body = resp.read(len(IDENTITY) + 1) if status == 200 else b""
    except ConnectionRefusedError:
        return None
    except (OSError, http.client.HTTPException):
        return "other"
    finally:
        conn.close()
    if status == 200 and server[:1] == [Handler.server_version] and body == IDENTITY:
        return "board"
    return "other"


# Windows lets a 127.0.0.1 bind succeed beside a listener on 0.0.0.0, [::] or ::1 at the same
# port, measured 2026-11-03. IPv4 loopback then reaches the board while ::1, which localhost
# resolves to first, reaches the other holder, so the probe would find the board and a
# browser the stranger. A test bind on each of these fails only when something holds it.
_SHARED_ADDRESSES = ((socket.AF_INET, "0.0.0.0", None), (socket.AF_INET6, "::", 1),
                     (socket.AF_INET6, "::", 0), (socket.AF_INET6, "::1", None))


def _shared_holder(port):
    """True when another socket holds port on an address that overlaps the board's."""
    if os.name != "nt":
        return False
    for family, address, v6only in _SHARED_ADDRESSES:
        try:
            sock = socket.socket(family, socket.SOCK_STREAM)
        except OSError:
            continue
        try:
            if v6only is not None:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, v6only)
            sock.bind((address, port))
        except OSError as exc:
            if _held(exc):
                return True
        finally:
            sock.close()
    return False


def _port_taken(port):
    """True when anything holds port on 127.0.0.1 or an address that overlaps it."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((BIND, port))
    except OSError as exc:
        if _held(exc):
            return True
    finally:
        sock.close()
    return _shared_holder(port)


def _held(exc):
    return exc.errno in _HELD_ERRNOS or getattr(exc, "winerror", None) in _HELD_ERRNOS


def serve(port=PORT, ado_thread=True, title=None):
    """Serve until Ctrl+C and return 0. A port already taken is probed rather than raised:
    the board already on it returns 0 with one line, anything else returns 1 with one line.
    A holder on an overlapping address, which Windows lets the bind succeed beside, counts
    as taken."""
    url = "http://localhost:%d/" % port
    board = Board(port=port)
    try:
        server = BoardServer((BIND, port), board)
    except OSError as exc:
        if not _held(exc):
            raise
        if probe(port) == "board":
            sys.stdout.write("desk board already running at %s\n" % url)
            return 0
        sys.stderr.write(_TAKEN_LINE % port)
        return 1
    if _shared_holder(port):
        server.server_close()
        sys.stderr.write(_TAKEN_LINE % port)
        return 1
    if title and os.name == "nt":
        ctypes.WinDLL("kernel32").SetConsoleTitleW(title)
    stop = threading.Event()
    if ado_thread and _tracker_on():
        threading.Thread(target=_ado_loop, args=(board, stop), daemon=True,
                         name="deskboard-ado").start()
    sys.stderr.write("desk board on http://localhost:%d/ (Ctrl+C stops it)\n" % port)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
    return 0


_TAKEN_LINE = ("port %d is in use by something that is not the desk board, so no board was "
               "started\n")
SERVER_TITLE = "Desk board server"
# STARTUPINFO's wShowWindow for a window shown minimized without taking the focus.
_SW_SHOWMINNOACTIVE = 7


def detach(port=PORT, ado_thread=True, wait=DETACH_WAIT_SECONDS):
    """Start serve in a new minimized console titled SERVER_TITLE and wait up to wait seconds
    for the board to answer: 0 with one line when it does, 1 with one line when it does not.

    The child inherits no handle at all, so a caller reading this process's output through a
    pipe, as a Bash tool does, sees it close when this returns rather than when the server
    stops. cmd's start inherits every handle and held such a pipe for the server's life.
    The child runs the same checks as serve and its console closes when it refuses, so its
    exit code and a probe of the port are what say why. A failure is called only when a probe
    made after the child exited finds no board, so a child that lost a cold-start race to
    another launcher's board still returns 0.

    A console of its own is a Windows thing, and so are the two subprocess names this
    uses, so anywhere else it says so in one line and returns 1 having started nothing."""
    if os.name != "nt":
        sys.stderr.write("serve --detach is not available on this platform; run board.py "
                         "serve in a terminal of its own instead\n")
        return 1
    args = [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "serve",
            "--port", str(port), "--title", SERVER_TITLE]
    if not ado_thread:
        args.append("--no-ado")
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = _SW_SHOWMINNOACTIVE
    child = subprocess.Popen(args, creationflags=subprocess.CREATE_NEW_CONSOLE,
                             startupinfo=info, close_fds=True, cwd=str(HERE))
    url = "http://localhost:%d/" % port
    deadline = time.monotonic() + wait
    while True:
        code = child.poll()
        left = deadline - time.monotonic()
        # A refused loopback connect takes about 2.2 s here, so even the last probe gets that.
        if probe(port, timeout=max(2.5, min(PROBE_TIMEOUT_SECONDS, left))) == "board":
            if code is None:
                sys.stdout.write("desk board answering at %s in its own console\n" % url)
            else:
                sys.stdout.write("desk board already running at %s\n" % url)
            return 0
        if code is not None:
            if _port_taken(port):
                sys.stderr.write(_TAKEN_LINE % port)
            else:
                sys.stderr.write("the board server exited with code %s before answering; run "
                                 "board.py serve --port %d in a terminal to see why\n"
                                 % (code, port))
            return 1
        if time.monotonic() >= deadline:
            sys.stderr.write("the board server did not answer on port %d within %d seconds; its "
                             "console is titled %s\n" % (port, wait, SERVER_TITLE))
            return 1
        time.sleep(0.25)


def main(argv=None):
    parser = argparse.ArgumentParser(description="The read-only desk board.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("serve", help="serve the board on localhost")
    run.add_argument("--port", type=int, default=PORT)
    run.add_argument("--no-ado", action="store_true", help="do not read ADO titles")
    run.add_argument("--detach", action="store_true",
                     help="start the server in its own minimized console and return at once")
    run.add_argument("--title", help=argparse.SUPPRESS)
    ask = sub.add_parser("probe", help="exit 0 when the board answers on the port, 1 when "
                         "something else does, 3 when nothing does; prints nothing")
    ask.add_argument("--port", type=int, default=PORT)
    show = sub.add_parser("status", help="print one concern's status block and exit")
    show.add_argument("concern")
    args = parser.parse_args(argv)
    if args.cmd == "serve":
        if args.detach:
            return detach(args.port, ado_thread=not args.no_ado)
        return serve(args.port, ado_thread=not args.no_ado, title=args.title)
    if args.cmd == "probe":
        return PROBE_EXIT[probe(args.port)]
    else:
        sys.stdout.write(screen.render_status(build(args.concern), final=False))
    return 0


# ---------------------------------------------------------------- the page

PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Desk Board</title>
<style>
:root {
  --bg: #f6f6f4; --panel: #ffffff; --ink: #1d1d1f; --muted: #6b6b70; --line: #dcdcd8;
  --live: #1f8a4c; --dead: #8a8a8f; --warn: #b4560f; --bad: #b3261e; --accent: #2457c5;
  --chip: #eeeeea;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #161618; --panel: #1f1f22; --ink: #ececee; --muted: #9a9aa2; --line: #333338;
    --live: #4cc27f; --dead: #77777d; --warn: #e39a4f; --bad: #f07b72; --accent: #7aa2ff;
    --chip: #2a2a2e;
  }
}
:root[data-theme="dark"] {
  --bg: #161618; --panel: #1f1f22; --ink: #ececee; --muted: #9a9aa2; --line: #333338;
  --live: #4cc27f; --dead: #77777d; --warn: #e39a4f; --bad: #f07b72; --accent: #7aa2ff;
  --chip: #2a2a2e;
}
* { box-sizing: border-box; }
body { margin: 0; padding: 12px 16px 40px; background: var(--bg); color: var(--ink);
  font: 13px/1.4 system-ui, -apple-system, "Segoe UI", sans-serif; }
header { display: flex; flex-wrap: wrap; gap: 8px 16px; align-items: baseline; margin-bottom: 10px; }
header h1 { font-size: 16px; margin: 0; }
header .meta { color: var(--muted); font-size: 12px; }
.row { background: var(--panel); border: 1px solid var(--line); border-radius: 6px; margin: 0 0 8px; }
.row.dead { opacity: .72; }
.head { display: flex; flex-wrap: wrap; gap: 6px 12px; align-items: center; padding: 8px 10px; cursor: pointer; }
.head .name { font-weight: 600; font-size: 14px; min-width: 90px; }
.dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; margin-right: 4px; background: var(--dead); }
.dot.live { background: var(--live); } .dot.unknown { background: var(--warn); }
.chip { background: var(--chip); border-radius: 10px; padding: 1px 8px; font-size: 12px; white-space: nowrap; }
.chip.hot { color: #fff; background: var(--warn); } .chip.bad { color: #fff; background: var(--bad); }
.spacer { flex: 1; }
.body { border-top: 1px solid var(--line); padding: 8px 10px 10px; overflow-x: auto; }
h3 { font-size: 12px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); margin: 12px 0 4px; }
table { border-collapse: collapse; width: 100%; font-size: 12px; }
th, td { text-align: left; padding: 3px 8px 3px 0; border-bottom: 1px solid var(--line); vertical-align: top; }
th { color: var(--muted); font-weight: 500; }
tr.dim td { color: var(--muted); }
.empty { color: var(--muted); font-style: italic; }
a { color: var(--accent); }
button.copy { font: inherit; font-size: 11px; padding: 1px 6px; border: 1px solid var(--line);
  background: var(--chip); color: var(--ink); border-radius: 4px; cursor: pointer; white-space: nowrap; }
button.copy:hover { border-color: var(--accent); }
button.toggle { font: inherit; font-size: 12px; margin-top: 10px; }
pre.status { background: var(--bg); border: 1px solid var(--line); padding: 8px; overflow-x: auto;
  font: 12px/1.35 Consolas, "Cascadia Mono", monospace; white-space: pre; }
#toast { position: fixed; right: 16px; bottom: 12px; background: var(--ink); color: var(--bg);
  padding: 6px 10px; border-radius: 6px; font-size: 12px; opacity: 0; transition: opacity .2s; }
#toast.on { opacity: .92; }
.err { color: var(--bad); }
textarea.copier { position: fixed; left: -9999px; top: 0; }
</style>
</head>
<body>
<header>
  <h1>Desk board</h1>
  <span class="meta" id="meta">loading</span>
</header>
<main id="rows"></main>
<div id="toast"></div>
<script>
"use strict";
var POLL = @POLL@;
var openRows = new Set(), openText = new Set();
try { JSON.parse(localStorage.getItem("deskboard-open") || "[]").forEach(function (n) { openRows.add(n); }); } catch (e) {}
function saveOpen() { try { localStorage.setItem("deskboard-open", JSON.stringify(Array.from(openRows))); } catch (e) {} }

function el(tag, attrs, kids) {
  var node = document.createElement(tag);
  if (attrs) Object.keys(attrs).forEach(function (k) {
    if (k === "text") node.textContent = attrs[k];
    else if (k === "cls") node.className = attrs[k];
    else if (k === "onclick") node.addEventListener("click", attrs[k]);
    else node.setAttribute(k, attrs[k]);
  });
  (kids || []).forEach(function (kid) { if (kid != null) node.appendChild(typeof kid === "string" ? document.createTextNode(kid) : kid); });
  return node;
}
function txt(v) { return v == null || v === "" ? "--" : String(v); }

function toast(message) {
  var t = document.getElementById("toast");
  t.textContent = message; t.classList.add("on");
  clearTimeout(toast.timer); toast.timer = setTimeout(function () { t.classList.remove("on"); }, 1800);
}
function report(route, word) {
  try { fetch("/api/copy-report?route=" + encodeURIComponent(route) + "&word=" + encodeURIComponent(word)); } catch (e) {}
}
function execCopy(word) {
  var area = el("textarea", {cls: "copier", readonly: "readonly"});
  area.value = word; document.body.appendChild(area);
  area.focus(); area.select(); area.setSelectionRange(0, word.length);
  var ok = false;
  try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
  document.body.removeChild(area);
  return ok;
}
function copyWord(word) {
  // execCommand runs first and synchronously, while the click's user activation is live.
  // In nodeterm's webview the clipboard API promise never settles on a real click, so it
  // is only the second try, and a timer reports it as failed if it hangs.
  if (execCopy(word)) { toast("copied " + word + " (execCommand)"); report("execCommand", word); return; }
  function failed(why) { toast("copy failed, select it: " + word); report("failed:" + why, word); }
  if (!(navigator.clipboard && navigator.clipboard.writeText)) { failed("exec-and-no-api"); return; }
  var settled = false;
  var timer = setTimeout(function () { if (!settled) { settled = true; failed("exec-and-api-timeout"); } }, 1500);
  navigator.clipboard.writeText(word).then(function () {
    if (settled) return; settled = true; clearTimeout(timer);
    toast("copied " + word + " (clipboard API)"); report("clipboard-api", word);
  }, function (err) {
    if (settled) return; settled = true; clearTimeout(timer);
    failed("exec-and-api-" + (err && err.name || "error"));
  });
}
function copyBtn(word) {
  return el("button", {cls: "copy", title: "copy " + word, onclick: function (ev) { ev.stopPropagation(); copyWord(word); }}, [word]);
}

function table(cols, rows, render, emptyText, dimFn) {
  if (!rows || !rows.length) return el("div", {cls: "empty", text: emptyText});
  var head = el("tr", null, cols.map(function (c) { return el("th", {text: c}); }));
  var body = rows.map(function (r) {
    var tr = el("tr", dimFn && dimFn(r) ? {cls: "dim"} : null);
    render(r).forEach(function (cell) { tr.appendChild(cell instanceof Node ? el("td", null, [cell]) : el("td", {text: txt(cell)})); });
    return tr;
  });
  return el("table", null, [el("thead", null, [head]), el("tbody", null, body)]);
}
function itemLink(key, ado) {
  if (ado && ado.url) return el("a", {href: ado.url, target: "_blank", rel: "noopener"}, ["AB#" + key]);
  return el("span", {text: key});
}
function unreadable(r) { return r && typeof r === "object" && "unreadable" in r; }

function concernBody(c) {
  var m = c.model || {}, x = c.extras || {}, ado = c.ado || {};
  var box = el("div", {cls: "body"});
  box.appendChild(el("h3", {text: "Threads"}));
  // With no tracker configured the state column is left out rather than drawn empty.
  var threadCols = ["item", "title", "ADO state", "age", "out", "back", "status", "", ""];
  if (!tracked) threadCols.splice(2, 1);
  box.appendChild(table(threadCols, m.threads, function (t) {
    var a = ado[t.key] || {};
    var state = a.state ? a.state + (a.read_age ? " (" + a.read_age + " ago)" : "") : (a.error ? "not read" : (a.url ? "not read yet" : "slug"));
    var cells = [itemLink(t.key, a), t.title, state, t.age == null ? "--" : t.age + "d", t.out, t.back, t.status,
            t.blocked ? el("span", {cls: "chip bad", text: "blocked"}) : "", copyBtn("/desk " + t.key)];
    if (!tracked) cells.splice(2, 1);
    return cells;
  }, "read the concern's thread files, no thread is open"));
  box.appendChild(el("h3", {text: "Returned since this desk last looked (" + txt(x.cut_point) + ")"}));
  box.appendChild(table(["run", "landed", "phase", "verdict"], m.returned, function (r) {
    return [r.item, r.landed, r.phase, typeof r.verdict === "string" ? r.verdict : (r.verdict ? JSON.stringify(r.verdict) : "no measurement")];
  }, "nothing new since the cut point"));
  box.appendChild(el("h3", {text: "Landed in the last 24 hours"}));
  box.appendChild(table(["run", "landed", "phase", "verdict"], x.landed_24h, function (r) {
    return [r.item, r.landed, r.phase, r.verdict];
  }, "nothing landed in the last 24 hours", function () { return true; }));
  box.appendChild(el("h3", {text: "Stuck"}));
  box.appendChild(table(["run", "phase", "verdict", "last seen", "why"], m.stuck, function (r) {
    if (unreadable(r)) return ["could not read " + r.unreadable, "", "", "", ""];
    return [r.item, r.phase, r.verdict, r.heartbeat || r.started, r.why];
  }, "nothing orphaned, stale or parked at build"));
  box.appendChild(el("h3", {text: "Your hands"}));
  box.appendChild(table(["for", "where", "task", "blocks", "since", ""], m.hands, function (r) {
    if (unreadable(r)) return ["could not read " + r.unreadable, "", "", "", "", ""];
    return [r.item, r.where, r.task, r.blocks === true ? "UAT" : txt(r.blocks), r.since, copyBtn("/desk done " + r.item)];
  }, "nothing waiting on a person at a keyboard"));
  box.appendChild(el("h3", {text: "Decisions"}));
  box.appendChild(table(["what", "dated", "note"], m.decisions, function (r) {
    return [r.what || r.text, r.dated, r.note || (r.thread ? "thread " + r.thread : "")];
  }, "no ruling is sitting with you"));
  box.appendChild(el("h3", {text: "Stations"}));
  box.appendChild(table(["item", "phase", "heartbeat", "session", "process", "node", "context", "canvas"], c.stations, function (s) {
    return [s.item, s.phase, s.heartbeat, s.session, s.process, s.node, s.context == null ? "--" : Math.round(s.context) + "%", s.shim];
  }, "no live run record for this concern's threads"));
  box.appendChild(el("h3", {text: "Approvals"}));
  box.appendChild(table(["item", "written", "page", "class", "", ""], c.approvals, function (a) {
    return [a.item, a.stamp, el("a", {href: a.url, target: "_blank", rel: "noopener"}, [a.file]), a.pending ? (a.class || "pending") : "not pending",
            a.pending ? copyBtn("approve " + a.item) : "", a.pending ? copyBtn("decline " + a.item) : ""];
  }, "no approval pages", function (a) { return !a.pending; }));
  var desk = c.desk || {};
  box.appendChild(el("h3", {text: "Desk sessions"}));
  box.appendChild(table(["session", "process", "why", "status", "updated", "node", "context"], desk.sessions, function (s) {
    return [s.session, s.state, s.why, s.status, s.updated, s.node, s.context == null ? "--" : Math.round(s.context) + "%"];
  }, "no desk session recorded for this concern", function (s) { return s.state !== "live"; }));
  (x.notes || []).forEach(function (n) { box.appendChild(el("div", {cls: "err", text: n})); });
  var shown = openText.has(c.concern);
  var pre = el("pre", {cls: "status", text: c.text || ""});
  pre.style.display = shown ? "block" : "none";
  var btn = el("button", {cls: "copy toggle", text: shown ? "hide status text" : "show status text", onclick: function () {
    if (openText.has(c.concern)) openText.delete(c.concern); else openText.add(c.concern);
    var on = openText.has(c.concern); pre.style.display = on ? "block" : "none"; btn.textContent = on ? "hide status text" : "show status text";
  }});
  box.appendChild(btn); box.appendChild(pre);
  return box;
}

function concernRow(c) {
  var desk = c.desk || {}, n = c.counts || {};
  var live = desk.state === "live";
  var row = el("section", {cls: "row" + (live ? "" : " dead")});
  function chip(label, value, hot) {
    return el("span", {cls: "chip" + (hot && value ? " " + hot : ""), text: label + " " + (value == null ? "--" : value)});
  }
  var head = el("div", {cls: "head", onclick: function () {
    if (openRows.has(c.concern)) openRows.delete(c.concern); else openRows.add(c.concern);
    saveOpen(); render(last);
  }}, [
    el("span", {cls: "name"}, [el("span", {cls: "dot " + (desk.state || "")}), c.concern]),
    el("span", {cls: "chip", text: desk.state === "none" ? "no desk recorded" : (desk.state || "--") + (desk.status ? ", " + desk.status : "")}),
    el("span", {cls: "chip", text: "last turn " + txt(desk.last_turn)}),
    el("span", {cls: "chip", text: "context " + (desk.context == null ? "--" : Math.round(desk.context) + "%")}),
    chip("threads", n.threads), chip("new", n.returned, "hot"), chip("stuck", n.stuck, "bad"),
    chip("blocking", n.blocking, "bad"), chip("decisions", n.decisions, "hot"), chip("pending", n.pending, "bad"),
    el("span", {cls: "spacer"}), copyBtn("/desk " + c.concern), copyBtn("/desk check")
  ]);
  row.appendChild(head);
  if (c.error) row.appendChild(el("div", {cls: "body err", text: c.error}));
  else if (openRows.has(c.concern)) row.appendChild(concernBody(c));
  return row;
}

var last = null, tracked = true;
function render(data) {
  if (!data) return;
  // An older server sends no tracker key, which reads as a tracker being there.
  tracked = data.tracker !== false;
  var box = document.getElementById("rows");
  var scrollY = window.scrollY;
  box.replaceChildren.apply(box, data.concerns.map(concernRow));
  window.scrollTo(0, scrollY);
  var ado = data.ado && data.ado.last || {};
  document.getElementById("meta").textContent = data.concerns.length + " concerns, built " + data.generated +
    (tracked ? ", ADO " + (ado.at ? "read " + ado.at : "not read yet") + (ado.error ? " (" + ado.error + ")" : "")
             : ", no tracker is configured") +
    (data.shim && data.shim.error ? ", canvas list: " + data.shim.error : "");
}
function poll() {
  fetch("/api/board", {cache: "no-store"}).then(function (r) { return r.json(); }).then(function (d) {
    last = d; render(d);
  }).catch(function (e) { document.getElementById("meta").textContent = "board server not answering: " + e; });
}
poll(); setInterval(poll, POLL);
if (/[?&]selftest=1/.test(location.search)) {
  var token = "deskboard-selftest-" + Date.now();
  setTimeout(function () { copyWord(token); }, 1500);
}
</script>
</body>
</html>
"""


if __name__ == "__main__":
    sys.exit(main())
