r"""The strays check behind /desk check: session processes that outlived their canvas node.

On 2026-11-17 and 2026-11-18 this machine sat under 1 GB free while the canvas showed two
nodes and Windows held ten session processes under the one long-lived
nodeterm-session-host.exe, plus a grep orphaned six days earlier holding 707 MB. A finished
station does not exit; it waits at its prompt until its node is closed, and closing a
project tab leaves its sessions running by design. This module finds those and prints them.
It ends no session and no tool process. The desk hands Jon the paste line and he decides.

The reads are thin functions run together by gather() against one READ_TIMEOUT deadline:
every process through ctypes (pid, parent, image, creation time, working set, command line,
no PowerShell), the canvas through the shim's list verb, the session host's log, the run
records not at done through store, nodeterm's workspace file for the open project tabs,
and physical memory. decide() takes those results and its arguments and nothing else, so
the tests drive it with fixtures and need no real process, canvas, log or environment.

How a shell is tied to a node. The host's log writes 'attach (cold) name=nt-<node> pid=<shell
pid>' just after it creates the shell. Pids are reused, so a shell matches an attach line
only when the line names its pid, sits after the running host's latest starting line, and
falls within ATTACH_WINDOW of the shell's creation time either side.

The rule for the paste line. A shell goes on it only on positive proof: its pid is the
latest cold attach for its node name, the node is off the canvas with exactly one project
tab open or the log has a session ended line after that attach, the run record read worked,
and the session could be identified well enough to say no unfinished record names it, or
no unfinished record exists. Anything short of that is printed as unproven and stays off the
line. A parentless tool process of ORPHAN_MIN_BYTES or more whose parent is provably gone
goes on it too. The calling session's own tree, found by walking up from this process and
from the session pid in CLAUDE_PID, is never a stray. Nothing is decided by age.

    py -X utf8 strays.py check [--json]

with strays.py named by its full path in the desk folder of the tooling checkout. Exit 0
when the check ran, strays or not, and 2 when the process read failed, because then
neither sessions nor orphans could be checked.

The process and memory reads are Windows calls. On any other platform each one raises
saying it is not available there, which gather() turns into that read's error, so the
check reports that it could not look rather than failing to import.
"""

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import desksite

# The same value dispatch.SHIM holds, and a test keeps the two equal. It is taken from
# desksite, which reads the site config and nothing else, so that a check does not import
# dispatch and everything dispatch imports. None on a machine with no canvas.
SHIM = desksite.SHIM

READ_TIMEOUT = 15
HOST_EXE = "nodeterm-session-host.exe"
SESSION_EXE = "claude.exe"
# Executables that are an agent session by name. A node.exe is one only when its command
# line names an agent CLI (_AGENT_SCRIPT); see _is_session.
SESSION_EXES = frozenset([SESSION_EXE, "codex.exe", "gemini.exe", "opencode.exe", "grok.exe", "copilot.exe",
                          "cursor-agent.exe", "antigravity.exe", "qwen.exe"])
# Git Bash's own programs. Running a pipeline, MSYS leaves the Windows parent pid of a live
# grep pointing at a forked bash that has already exited (measured 2026-11-18), so for these
# the parent is read from ps -W and a gone Windows parent proves nothing on its own.
MSYS_NAMES = frozenset(["grep.exe", "bash.exe", "sh.exe"])
_MSYS_PATH = re.compile(r"(?i)\\(?:git|msys64|msys32|cygwin64|cygwin)\\(?:usr\\)?bin\\")
MSYS_PID_BASE = 0x400000
SHELL_EXES = frozenset(["powershell.exe", "pwsh.exe", "cmd.exe", "bash.exe", "sh.exe"])
CONSOLE_EXES = frozenset(["conhost.exe", "openconsole.exe"])
ATTACH_WINDOW = dt.timedelta(seconds=10)
# Measured 6 to 24 ms after creation on every live shell; two seconds allows for clock steps.
ATTACH_EARLY = dt.timedelta(seconds=2)
# Launchers a session can sit under: walked through when deciding whether anything owns it.
WRAPPER_EXES = frozenset(["py.exe", "python.exe", "pythonw.exe", "winpty.exe", "winpty-agent.exe", "bun.exe",
                          "deno.exe", "node.exe", "timeout.exe", "start.exe"])
RUNTIME_EXES = frozenset(["node.exe", "bun.exe", "deno.exe"])
# Long-lived hosts whose own parent is normally gone (explorer's userinit exits at logon); a
# process under one of them is owned.
LIVING_OWNERS = frozenset(["explorer.exe", "windowsterminal.exe", "code.exe", "sihost.exe", "svchost.exe",
                           "services.exe", "wininit.exe", "winlogon.exe", "mintty.exe"])
CPU_SAMPLE_SECONDS = 1.0
# A starting line is written a few seconds after the host process is created.
HOST_START_SLACK = dt.timedelta(seconds=60)
ORPHAN_NAMES = frozenset(["grep", "rg", "bash", "sh", "node", "python", "pythonw", "py", "powershell", "pwsh",
                          "cmd", "az", "sf", "sqlcmd", "bun", "deno"])
ORPHAN_MIN_BYTES = 100 * 1024 * 1024
LOW_FREE_GB = 1.5
MB = 1024 * 1024
GB = 1024 * 1024 * 1024

# Agent CLIs run by node.exe, matched by their package or script path, never by a bare word:
# a parentless copilot-chat language server is an editor's helper and not a session.
_AGENT_SCRIPT = re.compile(
    r"(?i)@anthropic-ai[\\/]claude-code|claude-code[\\/]cli\.js|@openai[\\/]codex|[\\/]codex\.js\b"
    r"|@google[\\/]gemini-cli|gemini-cli[\\/]|opencode-ai[\\/]|@github[\\/]copilot[\\/]"
    r"|@vibe-kit[\\/]grok-cli|grok-cli[\\/]|cursor-agent|@qwen-code[\\/]")
_WORK_ARG = re.compile(r"^\s*/work\s+([^\s\"',.;:]+)")
_THREAD_FILE = re.compile(r"[A-Za-z]:[\\/][^\s\"']*?\.md\b")
_UUID = re.compile(r"^[\"']?([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})[\"']?$")
# --session-id starts a session under an id; --resume and -r restart one under it. They are
# read only as whole arguments, so a prompt that quotes the switch names no id.
_ID_SWITCHES = ("--session-id", "--resume", "-r")
_LOG_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?Z\s+(.*)$")
_ATTACH = re.compile(r"^attach \(cold\) name=(\S+) pid=(\d+)\b")
_ENDED = re.compile(r"^session ended name=(\S+)")
_STARTING = re.compile(r"^starting pid=(\d+)\b")
# A node row in the shim's real form: term-<base36 stamp>-<8 hex> [kind] title.
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# A node id of any kind (term-, run-, web-, a note): <kind>-<base36 stamp>-<8 hex>.
_NODE_TOKEN = re.compile(r"(?<![A-Za-z0-9-])[a-z]+-[a-z0-9]+-[0-9a-f]{8}(?![A-Za-z0-9-])")
_CANVAS_ROW = re.compile(r"^([a-z]+-[a-z0-9]+-[0-9a-f]{8})\s+\[([A-Za-z][A-Za-z -]*)\]\s*(.*)$")
_LEADING_NODE = re.compile(r"^[^A-Za-z0-9]*(" + _NODE_TOKEN.pattern + ")")

# The sh child read_canvas started, kept so main can stop it if the read ran past the deadline.
_CANVAS_CHILD = {"proc": None}


# ---------------------------------------------------------------------------- reads

def read_processes():
    """Every process as a dict, through Toolhelp and OpenProcess, with no child process.

    Fields a process refuses (access denied on system and service processes) stay None.
    """
    if os.name != "nt":
        raise OSError("the process read is not available on this platform; it needs Windows")
    import ctypes
    from ctypes import wintypes

    class ProcessEntry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    class MemoryCounters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t)]

    class UnicodeString(ctypes.Structure):
        _fields_ = [("Length", ctypes.c_ushort), ("MaximumLength", ctypes.c_ushort),
                    ("Buffer", ctypes.c_void_p)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(MemoryCounters),
                                                 wintypes.DWORD]
    kernel32.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    ntdll.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, wintypes.ULONG, ctypes.c_void_p,
                                                wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
    ntdll.NtQueryInformationProcess.restype = ctypes.c_long

    invalid = ctypes.c_void_p(-1).value
    snap = kernel32.CreateToolhelp32Snapshot(0x2, 0)
    if not snap or snap == invalid:
        raise OSError("CreateToolhelp32Snapshot failed, error %d" % ctypes.get_last_error())
    rows = []
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(ProcessEntry)
        more = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while more:
            rows.append({"pid": int(entry.th32ProcessID), "ppid": int(entry.th32ParentProcessID),
                         "name": entry.szExeFile, "created": None, "working_set": None,
                         "cmdline": None})
            more = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    if not rows:
        raise OSError("the process snapshot listed no process")

    def command_line(handle):
        # Class 60 is ProcessCommandLineInformation: a UNICODE_STRING whose buffer follows it.
        needed = wintypes.ULONG(0)
        status = ntdll.NtQueryInformationProcess(handle, 60, None, 0, ctypes.byref(needed))
        if status != 0 and not needed.value:
            return None
        size = max(needed.value, ctypes.sizeof(UnicodeString))
        for _ in range(3):
            buf = ctypes.create_string_buffer(size)
            status = ntdll.NtQueryInformationProcess(handle, 60, buf, size, ctypes.byref(needed))
            if status == 0:
                text = UnicodeString.from_buffer(buf)
                if not text.Buffer or not text.Length:
                    return ""
                return ctypes.wstring_at(text.Buffer, text.Length // 2)
            if needed.value <= size:
                return None
            size = needed.value
        return None

    kernel32.QueryProcessCycleTime.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_ulonglong)]
    kernel32.QueryProcessCycleTime.restype = wintypes.BOOL

    def cpu_ticks(handle):
        """(creation ticks, work done) where work is the CPU time plus the cycle count. CPU time
        moves in clock ticks and misses short bursts (a 1 ms task every 500 ms read as idle on
        2026-11-18), and the cycle count does not."""
        created, ended, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(ended),
                                        ctypes.byref(kernel), ctypes.byref(user)):
            return None, None
        ctime = (created.dwHighDateTime << 32) | created.dwLowDateTime
        used = ((kernel.dwHighDateTime << 32) | kernel.dwLowDateTime) + ((user.dwHighDateTime << 32) | user.dwLowDateTime)
        cycles = ctypes.c_ulonglong(0)
        if not kernel32.QueryProcessCycleTime(handle, ctypes.byref(cycles)):
            return ctime, None
        return ctime, (used, int(cycles.value))

    epoch = dt.datetime(1601, 1, 1, tzinfo=dt.timezone.utc)
    held = []
    try:
        for row in rows:
            if row["pid"] == 0:
                continue
            handle = kernel32.OpenProcess(0x1000, False, row["pid"])
            if not handle:
                continue
            held.append((row, handle))
            ctime, used = cpu_ticks(handle)
            if ctime:
                row["created"] = epoch + dt.timedelta(microseconds=ctime // 10)
            row["cpu"] = used
            counters = MemoryCounters()
            counters.cb = ctypes.sizeof(MemoryCounters)
            if kernel32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                row["working_set"] = int(counters.WorkingSetSize)
                # Private bytes, because Windows trims an idle process's working set hard.
                row["private"] = int(counters.PagefileUsage)
            try:
                row["cmdline"] = command_line(handle)
            except Exception:
                row["cmdline"] = None
        # A second CPU reading on the same handles: a parentless process that used any CPU in
        # between is working, which a gone parent cannot outweigh (a detached sync, measured
        # 2026-11-18, ran at 139 MB with its parent gone).
        time.sleep(CPU_SAMPLE_SECONDS)
        for row, handle in held:
            _, used = cpu_ticks(handle)
            if used is not None and row.get("cpu") is not None:
                row["busy"] = used[0] > row["cpu"][0] or used[1] > row["cpu"][1]
    finally:
        for _, handle in held:
            kernel32.CloseHandle(handle)
    return rows


def read_memory():
    if os.name != "nt":
        raise OSError("the memory read is not available on this platform; it needs Windows")
    import ctypes
    from ctypes import wintypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(MemoryStatus)]
    kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL
    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(MemoryStatus)
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("GlobalMemoryStatusEx failed, error %d" % ctypes.get_last_error())
    return {"free": int(status.ullAvailPhys), "total": int(status.ullTotalPhys)}


def _nodeterm_dir():
    roaming = os.environ.get("APPDATA")
    base = Path(roaming) if roaming else desksite.siteconfig.home() / "AppData" / "Roaming"
    return base / "node-terminal"


def read_log(path=None):
    path = Path(path) if path else _nodeterm_dir() / "session-host.log"
    return path.read_text(encoding="utf-8-sig", errors="replace").splitlines()


def _job_for(child):
    """Put a suspended child in a kill-on-close job object and resume it, so the child and
    everything it starts can be stopped together. Returns the job handle, or None when the
    job could not be made, in which case only the child itself can be stopped."""
    import ctypes
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BasicLimits), ("IoInfo", ctypes.c_ulonglong * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
    ntdll.NtResumeProcess.restype = ctypes.c_long
    handle = wintypes.HANDLE(int(child._handle))
    job = None
    try:
        job = kernel32.CreateJobObjectW(None, None)
        if job:
            limits = ExtendedLimits()
            limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not (kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
                    and kernel32.AssignProcessToJobObject(job, handle)):
                kernel32.CloseHandle(job)
                job = None
    finally:
        ntdll.NtResumeProcess(handle)
    return job


def read_canvas():
    """The shim's list output, or an exception naming why it could not be read.

    The sh child starts suspended, goes into a kill-on-close job and is resumed, and is kept
    in _CANVAS_CHILD so that main can stop it with everything it started (the shim runs curl)
    when the read is still running at the deadline. It times out one second before the
    shared deadline on its own, and then stops itself and does not wait on the pipes.

    A machine with no canvas shim has no canvas to list, and the read raises saying so
    without starting anything.
    """
    if not SHIM:
        raise OSError(desksite.NO_CANVAS)
    child = subprocess.Popen(["sh", SHIM, "list"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, creationflags=0x4 if os.name == "nt" else 0)
    _CANVAS_CHILD["proc"] = child
    _CANVAS_CHILD["job"] = _job_for(child) if os.name == "nt" else None
    try:
        out, err = child.communicate(timeout=max(1, READ_TIMEOUT - 1))
    except subprocess.TimeoutExpired:
        stop_canvas_child()
        raise TimeoutError("the shim's list ran past %d s" % max(1, READ_TIMEOUT - 1))
    out = out.decode("utf-8", errors="replace")
    if child.returncode != 0:
        lines = (err.decode("utf-8", errors="replace").strip() or out.strip()).splitlines()
        raise OSError("the shim's list exited %d%s" % (child.returncode, (": " + lines[0][:160]) if lines else ""))
    return out


def stop_canvas_child():
    """Stop the sh process read_canvas started, if it is still running.

    This is the only process the tool ever stops: its own sh child, started by this run for
    the canvas read, together with whatever that child started inside its job. It never
    stops a session, a shell under the host or a tool process it did not start.
    """
    child, job = _CANVAS_CHILD.get("proc"), _CANVAS_CHILD.get("job")
    if job:
        import ctypes
        ctypes.WinDLL("kernel32").TerminateJobObject(ctypes.c_void_p(job), 1)
    if child is not None and child.poll() is None:
        try:
            child.kill()
        except OSError:
            pass


def read_records():
    """Every run record not at done, through store's run_record.

    Wider than live_records on purpose: a paused station waiting on Jon, or a record the
    sweep orphaned, still names a session that must not go on the paste line. A record file
    that does not parse makes the whole read fail, because the run it holds could be the one
    a stray belongs to.
    """
    import store
    rr = store.run_record
    bad = rr.corrupt_records()
    if bad:
        raise ValueError("%d run record file(s) do not parse: %s" % (len(bad), ", ".join(p.name for p in bad)))
    if not Path(rr.RUNS_DIR).is_dir() and not Path(rr.RECORD_DIR).is_dir():
        # No runs folder between runs is ordinary; no record store at all means the read is
        # looking in the wrong place, and an empty answer would prove nothing.
        raise OSError("no run record store at %s" % rr.RECORD_DIR)
    return [rec for rec in rr.load_all() if rec.get("phase") != "done"]


def read_workspace(path=None):
    """The names of the open project tabs, from nodeterm's workspace file."""
    path = Path(path) if path else _nodeterm_dir() / "workspace.json"
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ValueError("workspace.json lists no projects")
    # An entry that is not an object cannot be read as closed, so it counts as an open tab.
    tabs = [str(e.get("name") or e.get("id")) if isinstance(e, dict) else str(e)
            for e in entries if not (isinstance(e, dict) and e.get("closed") is True)]
    # nodeterm does not rewrite the file when a node opens (measured 2026-11-18, 69 minutes
    # stale against three newer nodes), so its write time bounds what it can vouch for.
    written = dt.datetime.fromtimestamp(path.stat().st_mtime, dt.timezone.utc)
    return {"open": tabs, "written": written}


def read_msys():
    """Git Bash's view of its own processes from ps -W: {winpid: (msys pid, msys ppid)} for
    every MSYS process, plus the set of live MSYS pids. A Windows process is printed with a
    pid of MSYS_PID_BASE plus its winpid and is left out."""
    ps = desksite.git_tool("ps")
    done = subprocess.run([ps, "-W"], capture_output=True, timeout=max(1, READ_TIMEOUT - 1),
                          stdin=subprocess.DEVNULL)
    if done.returncode != 0:
        raise OSError("ps -W exited %d" % done.returncode)
    return parse_ps_w(done.stdout.decode("utf-8", errors="replace"))


def parse_ps_w(text):
    """{winpid: (msys pid, msys ppid, pgid)} from ps -W text. Cygwin's ps leads a row with a status
    letter when the process is stopped (S) or waiting on its terminal (I, O); that letter is
    taken off, because dropping the row would read a live stopped grep as an orphan."""
    rows = {}
    for line in text.splitlines()[1:]:
        parts = line.split()
        if parts and len(parts[0]) == 1 and not parts[0].isdigit():
            parts = parts[1:]
        if len(parts) < 4 or not all(p.isdigit() for p in parts[:4]):
            continue
        pid, ppid, pgid, winpid = int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3])
        if pid < MSYS_PID_BASE:
            rows[winpid] = (pid, ppid, pgid)
    if not rows:
        raise OSError("ps -W listed no MSYS process")
    return rows


def read_session_files(folder=None):
    """{pid: (sessionId, creation ticks)} from the session files Claude Code keeps per
    running process under ~/.claude/sessions. A missing folder, or a file that still does
    not parse on a second try (it is rewritten often), fails the read."""
    folder = Path(folder) if folder else desksite.siteconfig.claude_dir() / "sessions"
    if not folder.is_dir():
        raise OSError("no session folder at %s" % folder)
    found, bad = {}, []
    for path in folder.glob("*.json"):
        for attempt in (1, 2):
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
                sid = data.get("sessionId")
                # Only a real id identifies a session; an empty or null one is left out.
                if isinstance(sid, str) and _UUID.match(sid):
                    found[int(data["pid"])] = (sid.lower(), int(data["procStart"]))
                break
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                if attempt == 2:
                    bad.append(path.name)
                else:
                    time.sleep(0.05)
    if bad:
        raise ValueError("%d session file(s) do not parse: %s" % (len(bad), ", ".join(sorted(bad))))
    return found


# ---------------------------------------------------------------------------- parsing

def parse_canvas(text):
    rows = []
    for line in (text or "").splitlines():
        m = _CANVAS_ROW.match(line.strip())
        if m and m.group(2).strip().lower() != "error":
            rows.append({"id": m.group(1), "kind": m.group(2), "title": m.group(3)})
    return rows


def parse_time(stamp, fraction=None):
    """A UTC datetime from the log's seconds and fraction. A fraction past six digits is cut,
    because strptime takes at most six and a dropped ended line turns a stray into a live node."""
    try:
        when = dt.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None
    if fraction:
        when += dt.timedelta(microseconds=int((fraction + "000000")[:6]))
    return when


def parse_log_line(line):
    m = _LOG_LINE.match(line.strip().lstrip("\ufeff"))
    if not m:
        return None
    when = parse_time(m.group(1), m.group(2))
    if when is None:
        return None
    body = m.group(3)
    a = _ATTACH.match(body)
    if a:
        return {"kind": "attach", "time": when, "name": a.group(1), "pid": int(a.group(2))}
    e = _ENDED.match(body)
    if e:
        return {"kind": "ended", "time": when, "name": e.group(1)}
    s = _STARTING.match(body)
    if s:
        return {"kind": "starting", "time": when, "pid": int(s.group(1))}
    return None


def node_id(name):
    return name[3:] if name.startswith("nt-") else name


def split_command_line(cmdline):
    """A Windows command line split into arguments the way CommandLineToArgvW splits it:
    quotes group, 2n backslashes before a quote give n and the quote acts, 2n+1 give n and a
    literal quote, other backslashes are literal, and "" inside quotes is a literal quote."""
    args, cur, quoted, have, i, n = [], [], False, False, 0, len(cmdline)
    while i < n:
        ch = cmdline[i]
        if ch == "\\":
            j = i
            while j < n and cmdline[j] == "\\":
                j += 1
            count = j - i
            if j < n and cmdline[j] == '"':
                cur.append("\\" * (count // 2))
                if count % 2:
                    cur.append('"')
                    i = j + 1
                else:
                    i = j
                have = True
                continue
            cur.append("\\" * count)
            i, have = j, True
            continue
        if ch == '"':
            if quoted and i + 1 < n and cmdline[i + 1] == '"':
                cur.append('"')
                i += 2
                continue
            quoted, have = not quoted, True
            i += 1
            continue
        if ch in " \t" and not quoted:
            if have:
                args.append("".join(cur))
                cur, have = [], False
            i += 1
            continue
        cur.append(ch)
        have = True
        i += 1
    if have:
        args.append("".join(cur))
    return args


def describe(cmdline):
    """What a session is, read from whole arguments: the /work item and thread first, the
    session id second. A /work brief is one argument starting /work; an id is the argument
    after --session-id, --resume or -r, or joined to one with an equals sign."""
    if cmdline is None:
        return {"key": None, "session_id": None, "session_ids": [], "what": "command line unreadable"}
    args = split_command_line(cmdline)
    key, thread, ids = None, None, []
    for k, arg in enumerate(args):
        m = _WORK_ARG.match(arg)
        if m and key is None:
            key = m.group(1)
            t = _THREAD_FILE.search(arg)
            thread = t.group(0) if t else None
        name, eq, value = arg.partition("=")
        if name in _ID_SWITCHES:
            candidate = value if eq else (args[k + 1] if k + 1 < len(args) else "")
            u = _UUID.match(candidate)
            if u and u.group(1).lower() not in ids:
                # Every id is kept: --resume A --fork-session --session-id B names two.
                ids.append(u.group(1).lower())
    session_id = ids[0] if ids else None
    if key:
        what = "/work " + key + (" thread " + thread if thread else "")
    elif session_id:
        what = "session " + session_id
    else:
        what = " ".join(cmdline.split())[:80]
    return {"key": key, "session_id": session_id, "session_ids": ids, "what": what}


# ---------------------------------------------------------------------------- decision

def _norm(proc, msys_rows, msys_known, live_msys):
    """One process row, with its MSYS parent resolved when Git Bash knows the process.

    msys_parent is the winpid of the live MSYS parent, msys_pgid its process group, and
    msys_unknown is True when the process looks like Git Bash's but ps -W failed or did not
    list it, so its parent cannot be proven. busy is True when it used CPU across the read.
    """
    row = {"pid": int(proc["pid"]), "ppid": int(proc.get("ppid") or 0), "name": proc.get("name") or "",
           "created": proc.get("created"), "working_set": proc.get("working_set"),
           "cmdline": proc.get("cmdline"), "busy": proc.get("busy"), "private": proc.get("private"),
           "msys_parent": None, "msys_pgid": None,
           "msys_unknown": False, "msys_why": None}
    entry = msys_rows.get(row["pid"]) if msys_known else None
    if entry is not None:
        parent_msys = entry[1]
        row["msys_pgid"] = entry[2] if len(entry) > 2 else None
        if parent_msys != 1 and parent_msys in live_msys and live_msys[parent_msys] != row["pid"]:
            row["msys_parent"] = live_msys[parent_msys]
    elif row["name"].lower() in MSYS_NAMES or _MSYS_PATH.search(row["cmdline"] or ""):
        row["msys_unknown"] = True
        row["msys_why"] = ("ps -W did not list it, so its Git Bash parent is unknown" if msys_known
                           else "ps -W could not be read, so its Git Bash parent is unknown")
    return row


def _born_after(child, parent):
    return bool(child["created"] and parent["created"] and parent["created"] > child["created"])


def _parent(table, proc):
    """The process that is proc's parent, or None when it is provably gone.

    A Windows parent pid that is free or held by a newer process is gone, unless Git Bash
    names a live MSYS parent for the process, which then is its parent.
    """
    parent = table.get(proc["ppid"])
    if parent is not None and parent["pid"] != proc["pid"] and not _born_after(proc, parent):
        return parent
    if proc.get("msys_parent") is not None:
        held = table.get(proc["msys_parent"])
        # ps -W says this parent is alive now, so it is believed even when its winpid is newer
        # than the child: a bash that forks a job and then execs gets a new winpid.
        if held is not None:
            return held
    return None


def _parent_state(table, proc):
    """("present", parent), ("gone", None) or ("unsure", parent_or_None).

    Unsure when the parent pid is held by a process this login cannot read while proc can be
    read (a reused pid looks exactly like that, and 182 of 400 processes were unreadable on
    2026-11-18), or when proc is Git Bash's and its MSYS parent is unknown.
    """
    parent = _parent(table, proc)
    if parent is None:
        # A live MSYS parent missing from the process snapshot (read a moment earlier) is unsure.
        if proc.get("msys_unknown") or proc.get("msys_parent") is not None:
            return "unsure", None
        return "gone", None
    if parent["created"] is None and proc["created"] is not None:
        return "unsure", parent
    return "present", parent


def _ancestors(table, pid):
    chain = {pid} if pid is not None else set()
    proc = table.get(pid)
    while proc is not None:
        chain.add(proc["pid"])
        proc = _parent(table, proc)
        if proc is not None and proc["pid"] in chain:
            break
    return chain


def _children(table, kids, proc):
    """proc's children, by Windows parent pid or, for Git Bash's processes, by MSYS parent."""
    return [c for c in kids.get(proc["pid"], []) if c["pid"] != proc["pid"] and _parent(table, c) is proc]


def _descendants(table, kids, proc):
    out, stack, seen = [], list(_children(table, kids, proc)), {proc["pid"]}
    while stack:
        cur = stack.pop()
        if cur["pid"] in seen:
            continue
        seen.add(cur["pid"])
        out.append(cur)
        stack.extend(_children(table, kids, cur))
    return out


def _stale_tree_member(table, kids_by_ppid, root):
    """The first pid taskkill /T from root would reach by Windows parent pid that is not
    provably root's descendant: older than the process it names as parent, or of unknown age.
    None when the whole tree it would reach is proven."""
    stack, seen = [root], set()
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        parent = table.get(pid)
        for child in kids_by_ppid.get(pid, []):
            if child["pid"] == pid:
                continue
            if parent is None or child["created"] is None or parent["created"] is None or _born_after(child, parent):
                return child["pid"]
            stack.append(child["pid"])
    return None


def _is_session(proc):
    """A session or agent process: one of SESSION_EXES, or a node.exe whose command line
    names an agent CLI. A node.exe that names none is not a session."""
    name = proc["name"].lower()
    if name in SESSION_EXES:
        return True
    return name in RUNTIME_EXES and bool(proc["cmdline"] and _AGENT_SCRIPT.search(proc["cmdline"]))


def _maybe_session(proc):
    """A session, or a node.exe whose command line cannot be read and so might be one."""
    return _is_session(proc) or (proc["name"].lower() in RUNTIME_EXES and proc["cmdline"] is None)


def _is_probe(proc, inner):
    """The host's console probe as measured on 2026-11-18: a powershell with -Command whose
    script sets up $ntUtf8 and $ntIn, with no child other than a console."""
    cmd = proc["cmdline"] or ""
    return (not inner and proc["name"].lower() == "powershell.exe" and "-command" in cmd.lower()
            and "$ntUtf8" in cmd and "$ntIn" in cmd)


def _owner_state(table, proc):
    """("owned", shell), ("ownerless", shell) or ("unsure", shell): whether a living non-shell
    process owns proc, walking up through shells and consoles, where shell is the nearest
    shell above it. A wrapper that is not a session and whose own parent is gone (py.exe,
    winpty) owns nothing provable, so that reads as unsure."""
    cur, shell, through_wrapper = proc, None, False
    for _ in range(32):
        state, parent = _parent_state(table, cur)
        if state == "gone":
            # Through a launcher the gone parent proves less than through shells alone.
            return ("unsure" if through_wrapper else "ownerless"), shell
        if state == "unsure":
            return "unsure", shell
        name = parent["name"].lower()
        if name in WRAPPER_EXES and not _is_session(parent):
            # py.exe then python.exe, winpty, a runtime: walked through like a shell, because
            # two of them above a gone parent hid a session completely (measured 2026-11-18).
            through_wrapper = True
            cur = parent
            continue
        if name not in SHELL_EXES and name not in CONSOLE_EXES:
            if (not _is_session(parent) and name not in LIVING_OWNERS
                    and _parent_state(table, parent)[0] == "gone"):
                return "unsure", shell
            return "owned", shell
        shell = shell or parent
        cur = parent
    return "owned", shell


def _norm_key(value):
    text = str(value).strip().lower() if value is not None else ""
    for prefix in ("ab#", "#"):
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
    return text.rstrip(",.;:")


def _session_ids(session, info, session_files, files_ok):
    """(ids, identified): every session id known for this process, from its command line and
    from its session file when that file's creation stamp matches the process (so a reused
    pid is never read as it). identified only when exactly one distinct id is known and the
    session files could be read, because a failed read could hide the current id."""
    ids = list(info.get("session_ids") or ([info["session_id"]] if info.get("session_id") else []))
    entry = session_files.get(session["pid"])
    if entry and session["created"] is not None:
        ticks = int((session["created"] - dt.datetime(1601, 1, 1, tzinfo=dt.timezone.utc))
                    / dt.timedelta(microseconds=1)) * 10
        if abs(entry[1] - ticks) <= 10000 and entry[0] not in ids:
            ids.append(entry[0])
    return ids, len(ids) == 1 and files_ok


def _record_for(records, session, session_ids, key):
    """The unfinished record that names this session, by pid, any of its session ids or /work item."""
    for rec in records:
        if not isinstance(rec, dict):
            continue
        try:
            if rec.get("pid") is not None and int(rec.get("pid")) == session["pid"]:
                return rec
        except (TypeError, ValueError):
            pass
        if str(rec.get("session") or "").strip().lower() in session_ids:
            return rec
        if key and _norm_key(rec.get("item")) and _norm_key(rec.get("item")) == _norm_key(key):
            return rec
    return None


def _local(when):
    if not when:
        return "start unknown"
    try:
        return when.astimezone().strftime("%Y-%m-%d %H:%M") + " local"
    except (OSError, OverflowError, ValueError):
        return when.strftime("%Y-%m-%d %H:%M") + " UTC"


def _iso(when):
    return when.isoformat() if when else None


def _mb(size):
    return int(round(size / MB)) if size is not None else None


def _record_label(rec):
    item = _norm_key(rec.get("item"))
    return "%s phase %s" % (desksite.item_label(item or "?"), rec.get("phase") or "unknown")


def _host_cutoff(events, host):
    """The time of the latest starting line that names this host's pid, or None."""
    floor = host["created"] - HOST_START_SLACK if host["created"] else None
    times = [ev["time"] for ev in events
             if ev["kind"] == "starting" and ev["pid"] == host["pid"] and (floor is None or ev["time"] >= floor)]
    return max(times) if times else None


def _attach_match(shell, by_pid, cutoff):
    """The latest attach line that names this shell's pid after the cutoff and within the window."""
    match = None
    if cutoff is not None and shell["created"] is not None:
        for ev in by_pid.get(shell["pid"], []):
            # An attach line is written just after its shell is created, never before it; a
            # line dated earlier belongs to a process that held this pid before.
            if ev["time"] < cutoff or ev["time"] < shell["created"] - ATTACH_EARLY \
                    or ev["time"] - shell["created"] > ATTACH_WINDOW:
                continue
            if match is None or ev["time"] >= match["time"]:
                match = ev
    return match


def _canvas_ids(text):
    """(ids, rows): the node ids a canvas listing shows. A parsed row gives only its id column,
    never ids quoted in its title; a line that does not parse as a row (another kind label,
    a tree prefix, an error row) gives the first node id on it, so a row the parse misses
    never turns a live node into a stray."""
    rows = parse_canvas(text)
    parsed = {row["id"] for row in rows}
    ids = set(parsed)
    for line in (text or "").splitlines():
        m = _CANVAS_ROW.match(line.strip())
        if m and m.group(1) in parsed:
            continue
        # Only at the start of a line, after tree glyphs, so wrapped title text naming another
        # node never vouches for it.
        first = _LEADING_NODE.match(line)
        if first:
            ids.add(first.group(1))
    return ids, rows


# Row lists in the result and the label each prints under. Only "strays" rows can reach the line.
ROW_CLASSES = (("strays", "stray"), ("superseded", "stray, not the node's latest shell"),
               ("unproven", "stray, unproven"), ("unknown", "stray, node unknown"),
               ("off_screen", "stray, maybe on another project tab"), ("not_checked", "not checked"))


def decide(processes, canvas, log_lines, records, memory, workspace, own_pid, own_node=None,
           own_session_pid=None, msys=None, session_files=None, now=None):
    """Every fact the check prints, from the results of the reads and the caller's identity. Pure.

    Each read is a (data, error) pair. own_pid is this process. own_node is the caller's
    NODETERM_NODE_ID and own_session_pid its CLAUDE_PID, both None when unset. msys is ps -W
    read through read_msys and session_files the ~/.claude/sessions read; either may be left
    out, which reads as known to be empty. now drops log lines dated more than a day ahead.
    """
    procs, procs_err = processes
    canvas_text, canvas_err = canvas
    lines, log_err = log_lines
    open_records, records_err = records
    mem, mem_err = memory
    open_projects, workspace_err = workspace
    workspace_written = None
    if isinstance(open_projects, dict):
        workspace_written = open_projects.get("written")
        open_projects = open_projects.get("open")
    msys_rows, msys_err = msys if msys is not None else ({}, None)
    files, files_err = session_files if session_files is not None else ({}, None)
    files = files or {}
    msys_rows = msys_rows or {}
    result = {"could_not_check": [], "strays": [], "superseded": [], "unproven": [], "unknown": [],
              "off_screen": [], "not_checked": [], "outside": [], "orphans": [], "orphans_unsure": [], "shells": [],
              "memory": None, "sessions_checked": False, "orphans_checked": False, "paste": None,
              "counts": {"strays": 0, "strays_live": 0, "strays_unidentified": 0, "superseded": 0, "unproven": 0,
                         "unknown": 0, "off_screen": 0, "outside": 0, "outside_unsure": 0, "orphans": 0,
                         "orphans_unsure": 0, "on_canvas": 0, "own": 0, "shells": 0, "not_checked": 0},
              "exit": 0}
    cnc = result["could_not_check"]
    counts = result["counts"]

    if mem_err is not None or not mem:
        cnc.append({"part": "memory", "reason": mem_err or "no reading"})
    else:
        free, total = mem["free"] / GB, mem["total"] / GB
        result["memory"] = {"free_gb": round(free, 1), "total_gb": round(total, 1), "low": free < LOW_FREE_GB}

    if procs_err is not None or not procs:
        cnc.append({"part": "processes", "reason": procs_err or "the snapshot was empty"})
        result["exit"] = 2
        result["summary"] = _summary(result)
        return result
    if msys_err is not None:
        cnc.append({"part": "Git Bash parents", "reason": msys_err})
    if files_err is not None:
        cnc.append({"part": "session files", "reason": files_err})

    msys_known = msys_err is None
    live_msys = {entry[0]: winpid for winpid, entry in msys_rows.items()}
    table = {}
    for raw in procs:
        proc = _norm(raw, msys_rows, msys_known, live_msys)
        table[proc["pid"]] = proc
    kids, kids_by_ppid = {}, {}
    for proc in table.values():
        kids.setdefault(proc["ppid"], []).append(proc)
        kids_by_ppid.setdefault(proc["ppid"], []).append(proc)
        if proc["msys_parent"] is not None and proc["msys_parent"] != proc["ppid"]:
            kids.setdefault(proc["msys_parent"], []).append(proc)

    hosts = [p for p in table.values() if p["name"].lower() == HOST_EXE]
    events = []
    if hosts:
        if log_err is not None:
            cnc.append({"part": "host log", "reason": log_err})
        else:
            events = [ev for ev in (parse_log_line(line) for line in (lines or [])) if ev]
            if now is not None:
                ahead = [ev for ev in events if ev["time"] > now + dt.timedelta(days=1)]
                if ahead:
                    cnc.append({"part": "host log", "reason": "%d line(s) dated more than a day ahead were "
                                "left out" % len(ahead)})
                    events = [ev for ev in events if ev not in ahead]
            if not events:
                cnc.append({"part": "host log", "reason": "no attach, ended or starting line could be read"})
                log_err = "empty"
    by_pid = {}
    for ev in events:
        if ev["kind"] == "attach":
            by_pid.setdefault(ev["pid"], []).append(ev)
    cutoffs = {host["pid"]: _host_cutoff(events, host) for host in hosts}

    host_tree = set()
    for host in hosts:
        host_tree.add(host["pid"])
        host_tree.update(p["pid"] for p in _descendants(table, kids, host))

    shells = []
    for host in hosts:
        tops = []
        for child in _children(table, kids, host):
            if child["name"].lower() in CONSOLE_EXES:
                # A shell parented by the host's console is still a node's shell.
                tops += [c for c in _children(table, kids, child) if c["name"].lower() not in CONSOLE_EXES]
            else:
                tops.append(child)
        for child in tops:
            under = _descendants(table, kids, child)
            if _is_session(child):
                # A node launched with the session directly under the host, no shell between.
                sessions = [child] + [d for d in under if _maybe_session(d)]
                shells.append({"host": host, "shell": child, "session": child, "sessions": sessions,
                               "under": [child] + under})
                continue
            inner = [c for c in _children(table, kids, child) if c["name"].lower() not in CONSOLE_EXES]
            if _is_probe(child, inner) and _attach_match(child, by_pid, cutoffs[host["pid"]]) is None:
                continue
            inner.sort(key=lambda c: (not _is_session(c),
                                      c["created"] or dt.datetime.max.replace(tzinfo=dt.timezone.utc)))
            sessions = [d for d in under if _maybe_session(d)]
            label = inner[0] if inner and _is_session(inner[0]) else None
            if (label is None or not _is_session(label)) and any(_is_session(s) for s in sessions):
                label = [s for s in sessions if _is_session(s)][0]
            shells.append({"host": host, "shell": child, "session": label, "sessions": sessions,
                           "under": under})
    counts["shells"] = len(shells)

    # The caller's own tree: up from this process, and up from CLAUDE_PID when that session can
    # be tied to this session's node or nothing contradicts it. A CLAUDE_PID whose shell is
    # matched to another node is not believed, so it cannot hide that node's stray.
    own = _ancestors(table, own_pid)
    me = table.get(own_pid)
    own_session = table.get(own_session_pid) if own_session_pid is not None else None
    walked = [p for p in own if p in table and _is_session(table[p])]
    if own_session is not None and walked and own_session["pid"] not in walked:
        cnc.append({"part": "own session", "reason": "CLAUDE_PID %d is not the session pid %d this check runs "
                    "under, so it was not taken as this session" % (own_session["pid"], walked[0])})
        own_session = None
    if own_session is not None and _is_session(own_session) and not (
            me is not None and _born_after(me, own_session)) and own_session["pid"] not in own:
        above = _ancestors(table, own_session["pid"])
        holder = next((e for e in shells if e["shell"]["pid"] in above), None)
        match = _attach_match(holder["shell"], by_pid, cutoffs[holder["host"]["pid"]]) if holder else None
        if match is None or (own_node and node_id(match["name"]) == own_node):
            own |= _ancestors(table, own_session["pid"])
        else:
            cnc.append({"part": "own session", "reason": "CLAUDE_PID %d sits under node %s, which is not this "
                        "session's node %s, so it was not taken as this session" % (
                            own_session["pid"], node_id(match["name"]), own_node or "(unset)")})

    # Sessions outside the running host's tree: a session whose parent is gone, or whose only
    # owners up to a gone parent are shells and consoles. The host log records process-tree
    # terminations that failed (51 lines by 2026-11-18) and the host restarted four times in
    # November. Neither the node nor the run behind one can be proven, so it is printed, kept
    # off the paste line and out of the orphan list. Rule for node.exe: it is a session when
    # its command line names an agent CLI by package path (_AGENT_SCRIPT). Any other process
    # sitting directly under ownerless shells, a plain node.exe included, prints as unsure,
    # and one whose own parent is gone is left to the orphan pass like any tool process.
    outside_pids = set()
    for proc in sorted(table.values(), key=lambda p: p["pid"]):
        name = proc["name"].lower()
        if proc["pid"] in host_tree or proc["pid"] in own or name in SHELL_EXES or name in CONSOLE_EXES:
            continue
        session = _is_session(proc)
        state, shell = _owner_state(table, proc)
        if state == "owned":
            continue
        if not session and shell is None:
            continue
        outside_pids.add(proc["pid"])
        info = describe(proc["cmdline"])
        unsure = not session or state == "unsure"
        if not session:
            why = "not recognisably an agent, under shells whose parent is gone"
        elif state == "unsure":
            why = ("its parent is held by a process this login cannot read, or is a wrapper whose own parent "
                   "is gone, or its Git Bash parent is unknown")
        else:
            why = "its shell's parent is gone" if shell else "its parent is gone"
        result["outside"].append({
            "pid": proc["pid"], "name": proc["name"], "shell_pid": shell["pid"] if shell else None,
            "working_set_mb": _mb(proc["working_set"]), "started": _local(proc["created"]),
            "started_utc": _iso(proc["created"]), "what": info["what"], "unsure": unsure,
            "agent": session, "why": why})
    counts["outside"] = len(result["outside"])
    counts["outside_unsure"] = sum(1 for r in result["outside"] if r["unsure"])

    if not hosts:
        cnc.append({"part": "sessions", "reason": "no %s is running" % HOST_EXE})
    canvas_ids = None
    if hosts:
        if canvas_err is not None:
            cnc.append({"part": "canvas", "reason": canvas_err})
        else:
            ids, rows = _canvas_ids(_ANSI.sub("", canvas_text or ""))
            if not rows:
                reason = "the shim's list returned no node rows"
                if not own_node:
                    reason += ", and no node id was given for this session (NODETERM_NODE_ID unset)"
                cnc.append({"part": "canvas", "reason": reason})
            elif own_node and own_node not in {row["id"] for row in rows}:
                cnc.append({"part": "canvas", "reason": "the shim's list does not hold this session's own node "
                            "%s, so it is not this session's canvas or it is not whole" % own_node})
            else:
                canvas_ids = ids
        if records_err is not None:
            cnc.append({"part": "run records", "reason": records_err})
        if workspace_err is not None:
            cnc.append({"part": "open projects", "reason": workspace_err})

    if hosts and canvas_ids is not None and log_err is None:
        _classify_shells(result, shells, events, cutoffs, canvas_ids, own, own_node, open_records, records_err,
                         workspace_written,
                         open_projects, workspace_err, files, files_err is None)

    # Parentless tool processes. A gone parent alone proves nothing, because some processes
    # detach on purpose and keep working (a session's background sync, a nohup job, a
    # disowned pipeline, all measured on 2026-11-18). A row goes on the line only when it is
    # also idle across the CPU sample, holds no live child, and shares no Git Bash process
    # group with another live process; anything else prints as unsure with the reason.
    result["orphans_checked"] = True
    pgids = {}
    for proc in table.values():
        if proc["msys_pgid"] is not None:
            pgids.setdefault(proc["msys_pgid"], []).append(proc["pid"])
    unsized = []
    for proc in sorted(table.values(), key=lambda p: p["pid"]):
        stem = proc["name"].lower()
        stem = stem[:-4] if stem.endswith(".exe") else stem
        if stem not in ORPHAN_NAMES or proc["pid"] in own or proc["pid"] in host_tree or proc["pid"] in outside_pids:
            continue
        state, parent = _parent_state(table, proc)
        if state == "present":
            continue
        # Sized by its whole tree, so a small parentless launcher holding a big child is seen.
        tree = [proc] + _descendants(table, kids, proc)
        sizes = [s for p in tree for s in (p["working_set"], p["private"]) if s is not None]
        if not sizes:
            unsized.append(proc["pid"])
            continue
        if max(sizes) < ORPHAN_MIN_BYTES:
            continue
        size = max(sizes)
        reasons = []
        if state == "unsure":
            reasons.append(proc["msys_why"] or "its parent pid is held by a process this login cannot read")
        if stem in ("node", "bun", "deno") and proc["cmdline"] is None:
            reasons.append("its command line cannot be read, so it may be an agent")
        if proc["busy"] is None:
            reasons.append("its CPU use could not be sampled")
        elif proc["busy"]:
            reasons.append("it used CPU during the check, so it is still working")
        live_kids = _descendants(table, kids, proc)
        if live_kids:
            reasons.append("it has %d live child process(es), first pid %d" % (len(live_kids), live_kids[0]["pid"]))
        group = [p for p in pgids.get(proc["msys_pgid"], []) if p != proc["pid"]] if proc["msys_pgid"] is not None else []
        mine = msys_rows.get(proc["pid"]) if msys_known else None
        if mine is not None:
            group += [w for w, row in msys_rows.items()
                      if w != proc["pid"] and w not in group and len(row) > 2 and row[2] == mine[2]]
            msys_kids = [w for w, row in msys_rows.items() if w != proc["pid"] and row[1] == mine[0]]
            if msys_kids and not live_kids:
                reasons.append("ps -W lists a live child of it, pid %d" % msys_kids[0])
        if not msys_known:
            # A native program started from Git Bash carries the bash's process group, which only
            # ps -W shows.
            reasons.append("ps -W could not be read, so its Git Bash process group is unknown")
        if group:
            reasons.append("it shares its Git Bash process group with live pid %d" % group[0])
        reached = _stale_tree_member(table, kids_by_ppid, proc["pid"])
        if reached is not None:
            reasons.append("taskkill //T would also reach pid %d, which is older than the pid it names as its parent"
                           % reached)
        row = {"pid": proc["pid"], "name": proc["name"], "ppid": proc["ppid"],
               "working_set_mb": _mb(size), "started": _local(proc["created"]),
               "started_utc": _iso(proc["created"]),
               "cmdline": proc["cmdline"][:120] if proc["cmdline"] is not None else None,
               "why": "; ".join(reasons) if reasons else "parent gone, idle, no live child"}
        (result["orphans_unsure"] if reasons else result["orphans"]).append(row)
    if unsized:
        cnc.append({"part": "orphans", "reason": "%d parentless tool process(es) could not be sized, first pid %d"
                    % (len(unsized), unsized[0])})

    # //T walks Windows parent pids and ignores creation times, so it would also reach a live
    # process whose stale parent pid now names the stray. Such a row is not proven.
    keep = []
    for row in result["strays"]:
        reached = _stale_tree_member(table, kids_by_ppid, row["shell_pid"])
        if reached is None:
            keep.append(row)
            continue
        row["why"] = ("%s; taskkill //T would also reach pid %d, which is older than the pid it names "
                      "as its parent" % (row["why"], reached))
        result["unproven"].append(row)
        for shell_row in result["shells"]:
            if shell_row["shell_pid"] == row["shell_pid"]:
                shell_row["class"] = "unproven"
                shell_row["reason"] = row["why"]
    result["strays"] = keep
    for name in ("strays", "unproven", "orphans", "orphans_unsure"):
        counts[name] = len(result[name])
    counts["strays_live"] = sum(1 for r in result["strays"] if r["live"])
    counts["strays_unidentified"] = sum(1 for r in result["strays"] if r["live"] is None)

    pids = [row["shell_pid"] for row in result["strays"] if row["live"] is False]
    pids += [row["pid"] for row in result["orphans"]]
    if pids:
        result["paste"] = "taskkill //F //T " + " ".join("//PID %d" % pid for pid in pids)
        # A pid is reused once its process ends, so the line holds only for the moment it was
        # built; its start times let the reader see that a pid still names the same process.
        result["paste_started"] = ["%d %s" % (pid, _local(table[pid]["created"]) if pid in table else "?")
                                   for pid in pids]
    result["summary"] = _summary(result)
    return result


def _classify_shells(result, shells, events, cutoffs, canvas_ids, own, own_node, open_records, records_err,
                     workspace_written,
                     open_projects, workspace_err, files, files_ok):
    """Put every host shell in exactly one class and record it in result["shells"]."""
    counts = result["counts"]
    cnc = result["could_not_check"]
    ended, attaches, by_pid = {}, {}, {}
    for ev in events:
        if ev["kind"] == "ended":
            ended.setdefault(ev["name"], []).append(ev["time"])
        elif ev["kind"] == "attach":
            attaches.setdefault(ev["name"], []).append(ev)
            by_pid.setdefault(ev["pid"], []).append(ev)
    for evs in attaches.values():
        evs.sort(key=lambda ev: ev["time"])
    for pid, cutoff in cutoffs.items():
        if cutoff is None and any(e["host"]["pid"] == pid for e in shells):
            cnc.append({"part": "host log", "reason": "no starting line names the running host pid %d" % pid})
    if not shells or any(cutoffs[e["host"]["pid"]] for e in shells):
        result["sessions_checked"] = True

    # Exactly one open tab proves the canvas list covers every node. None means unproven.
    if workspace_err is not None or not open_projects:
        others_open = None
        if workspace_err is None:
            cnc.append({"part": "open projects", "reason": "workspace.json lists no open project tab"})
    else:
        others_open = len(open_projects) != 1

    for entry in shells:
        shell, session, host = entry["shell"], entry["session"], entry["host"]
        sessions = entry["sessions"]
        cls, why = None, None
        cutoff = cutoffs[host["pid"]]
        match = _attach_match(shell, by_pid, cutoff)
        if shell["pid"] in own or any(s["pid"] in own for s in sessions + ([session] if session else [])):
            cls, why = "own", "this check runs inside it"
        elif cutoff is None:
            cls, why = "not_checked", "no starting line in the host log names its host"
        elif match is None:
            cls, why = "unknown", "no attach line in the host log matches this shell"
        else:
            name, node = match["name"], node_id(match["name"])
            newer = [ev for ev in attaches.get(name, []) if ev["time"] > match["time"] and ev["pid"] != shell["pid"]]
            # An ended line counts only when it is later than both the attach and the shell.
            gone = [t for t in ended.get(name, []) if t > match["time"]
                    and (shell["created"] is None or t > shell["created"])]
            if newer:
                cls, why = "superseded", "a later attach for node %s names shell %d" % (node, newer[-1]["pid"])
            elif own_node and node == own_node and any(e["shell"]["pid"] in own for e in shells):
                cls, why = "unproven", ("an older shell of this session's own node; this session runs under "
                                        "another shell")
            elif own_node and node == own_node:
                if gone:
                    cls, why = "unproven", ("a shell of this session's own node with a session ended line, "
                                            "which the pid walk did not reach")
                else:
                    cls, why = "own", "its node is this session's node"
            elif gone and node in canvas_ids:
                cls, why = "unproven", ("the host log has session ended at %s, but node %s is on the canvas"
                                        % (_local(min(gone)), node))
            elif node in canvas_ids:
                cls, why = "on_canvas", "node on the canvas"
            elif not node.startswith("term-"):
                # A run node (the shim's run verb) or another kind whose listing form is not
                # measured: being off the canvas is not proof for it.
                cls, why = "unproven", "node %s is not a terminal node, so its absence from the canvas proves nothing" % node
            elif gone:
                cls, why = "strays", "the host log has session ended at %s" % _local(min(gone))
            elif others_open is False and workspace_written is not None and match["time"] > workspace_written:
                cls, why = "off_screen", ("node not on the canvas, but it attached after workspace.json was last "
                                          "written, so the file cannot prove which tabs were open")
            elif others_open is not False:
                cls = "off_screen"
                why = "node not on the canvas, but %s" % (
                    "the open project tabs could not be proven" if others_open is None else
                    "more than one project tab is open (%s), and the canvas lists only the one on screen"
                    % ", ".join(open_projects))
            else:
                cls, why = "strays", "node not on the canvas"

        record = {"class": cls, "shell_pid": shell["pid"], "session_pid": session["pid"] if session else None,
                  "node": node_id(match["name"]) if match else None, "reason": why}
        result["shells"].append(record)
        if cls in ("own", "on_canvas"):
            counts[cls] += 1
            continue

        # Every session under the shell is checked, because //T ends them all. A node.exe whose
        # command line cannot be read might be a session, and it cannot be identified.
        checked = sessions or ([session] if session is not None and _is_session(session) else [])
        info = describe(session["cmdline"] if session else None)
        rec, live_state, live_note = None, None, None
        if records_err is not None:
            live_note = "could not check"
        else:
            unidentified = False
            for one in checked:
                one_info = describe(one["cmdline"])
                ids, identified = _session_ids(one, one_info, files, files_ok)
                rec = rec or _record_for(open_records or [], one, ids, one_info["key"])
                unidentified = unidentified or not identified
            # Any record naming any pid under the shell holds it, because //T ends them all; and a
            # runtime not recognised as an agent, whose parent is not a session (so not a session's
            # helper), might be an agent the patterns do not know.
            for one in entry.get("under", []):
                one_info = describe(one["cmdline"])
                rec = rec or _record_for(open_records or [], one, one_info["session_ids"], one_info["key"])
                parent = next((p for p in entry["under"] + [shell] if p["pid"] == one["ppid"]), None)
                if (one["name"].lower() in RUNTIME_EXES and not _is_session(one)
                        and not (parent is not None and _is_session(parent))):
                    unidentified = True
            if session is not None and session not in checked and open_records:
                unidentified = True
            if rec is not None:
                live_state = True
            elif unidentified and open_records:
                live_note = ("could not check, a session here has no single session id on its command line "
                             "and in a readable session file")
            else:
                live_state = False
        shown = session or shell
        result[cls].append({
            "shell_pid": shell["pid"], "session_pid": session["pid"] if session else None,
            "session_name": session["name"] if session else None,
            "working_set_mb": _mb(shown["working_set"]), "started": _local(shown["created"]),
            "started_utc": _iso(shown["created"]), "node": record["node"], "why": why,
            "what": "no session process" if session is None else info["what"],
            "live": live_state, "live_record": _record_label(rec) if rec else None, "live_note": live_note})
        record["live"] = live_state
    for cls in ("strays", "superseded", "unproven", "unknown", "off_screen", "not_checked"):
        counts[cls] = len(result[cls])
    counts["strays_live"] = sum(1 for r in result["strays"] if r["live"])
    counts["strays_unidentified"] = sum(1 for r in result["strays"] if r["live"] is None)


def _summary(result):
    counts = result["counts"]
    parts = []
    if not result["orphans_checked"]:
        parts.append("nothing checked, the process read failed")
    else:
        if result["sessions_checked"]:
            parts.append("%d strays (%d live, %d could not check)"
                         % (counts["strays"], counts["strays_live"], counts["strays_unidentified"]))
            parts.append("%d not the node's latest shell" % counts["superseded"])
            parts.append("%d unproven" % counts["unproven"])
            parts.append("%d node unknown" % counts["unknown"])
            parts.append("%d maybe on another project tab" % counts["off_screen"])
            parts.append("%d on the canvas" % counts["on_canvas"])
            parts.append("%d own" % counts["own"])
            if counts["not_checked"]:
                parts.append("%d not checked" % counts["not_checked"])
        else:
            parts.append("sessions not checked (%d session shells under the host)" % counts["shells"])
        parts.append("%d outside the host" % counts["outside"]
                     + (" (%d unsure)" % counts["outside_unsure"] if counts["outside_unsure"] else ""))
        parts.append("%d orphans" % counts["orphans"])
        if counts["orphans_unsure"]:
            parts.append("%d orphans unsure" % counts["orphans_unsure"])
    mem = result["memory"]
    if mem:
        parts.append("%.1f GB free%s" % (mem["free_gb"], ", low" if mem["low"] else ""))
    else:
        parts.append("memory not checked")
    return "strays check: " + ", ".join(parts)


def _live_text(row):
    if row["live"] is None:
        return "open run record: %s" % (row.get("live_note") or "could not check")
    return "open run record: %s" % (row["live_record"] or "none")


def render(result):
    out = []
    for item in result["could_not_check"]:
        out.append("could not check %s: %s" % (item["part"], item["reason"]))
    for key, label in ROW_CLASSES:
        for row in result[key]:
            session = ("session %d" % row["session_pid"]) if row["session_pid"] else "no session process"
            size = ("%d MB" % row["working_set_mb"]) if row["working_set_mb"] is not None else "size unknown"
            node = ("node %s" % row["node"]) if row["node"] else "node unknown"
            out.append("%s: shell %d, %s, %s, started %s, %s, %s; %s; %s"
                       % (label, row["shell_pid"], session, size, row["started"], node, row["why"],
                          row["what"], _live_text(row)))
    for row in result["outside"]:
        size = ("%d MB" % row["working_set_mb"]) if row["working_set_mb"] is not None else "size unknown"
        shell = ("shell %d" % row["shell_pid"]) if row["shell_pid"] else "no shell"
        label = "stray, outside the host, unsure" if row["unsure"] else "stray, outside the host"
        kind = "session" if row.get("agent", True) else "process"
        out.append("%s: %s %d %s, %s, %s, started %s, %s; %s"
                   % (label, kind, row["pid"], row["name"], shell, size, row["started"], row["why"], row["what"]))
    for key, label in (("orphans", "orphan"), ("orphans_unsure", "orphan, unproven")):
        for row in result[key]:
            size = ("%d MB" % row["working_set_mb"]) if row["working_set_mb"] is not None else "size unknown"
            cmd = ("cmd " + " ".join(row["cmdline"].split())) if row["cmdline"] is not None else "command line unreadable"
            why = ("; %s" % row["why"]) if key == "orphans_unsure" and row.get("why") else ""
            out.append("%s: pid %d %s, %s, started %s, parent pid %d%s; %s"
                       % (label, row["pid"], row["name"], size, row["started"], row["ppid"], why, cmd))
    mem = result["memory"]
    if mem:
        out.append("memory: %.1f GB free of %.1f GB%s" % (mem["free_gb"], mem["total_gb"], ", low" if mem["low"] else ""))
    out.append(result["summary"])
    if result["paste"]:
        out.append("taskkill line pids and start times, true only as of this check: "
                   + ", ".join(result.get("paste_started") or []))
        out.append(result["paste"])
    return out


def render_json(result):
    keys = ("could_not_check", "shells", "strays", "superseded", "unproven", "unknown", "off_screen", "not_checked",
            "outside",
            "orphans", "orphans_unsure", "memory", "counts", "sessions_checked", "orphans_checked", "summary",
            "paste", "paste_started")
    return json.dumps({key: result.get(key) for key in keys}, indent=2, ensure_ascii=False)


READS = ("processes", "canvas", "log", "records", "memory", "workspace", "msys", "session_files")


def gather(reads=None):
    """All reads at once, joined against one shared READ_TIMEOUT deadline, so a check takes
    at most that long however many reads hang."""
    reads = reads or (read_processes, read_canvas, read_log, read_records, read_memory, read_workspace,
                      read_msys, read_session_files)
    boxes = [{} for _ in reads]

    def work(fn, box):
        try:
            box["data"] = fn()
        except Exception as exc:
            box["error"] = "%s: %s" % (type(exc).__name__, exc)

    workers = [threading.Thread(target=work, args=(fn, box), daemon=True) for fn, box in zip(reads, boxes)]
    for worker in workers:
        worker.start()
    deadline = time.monotonic() + READ_TIMEOUT
    for worker in workers:
        worker.join(max(0.0, deadline - time.monotonic()))
    out = []
    for worker, box in zip(workers, boxes):
        if worker.is_alive():
            out.append((None, "timed out after %d s" % READ_TIMEOUT))
        elif "error" in box:
            out.append((None, box["error"]))
        else:
            out.append((box.get("data"), None))
    return tuple(out)


def _env_pid(name):
    try:
        value = int(os.environ.get(name) or "")
    except ValueError:
        return None
    return value if value > 0 else None


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="strays.py")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("check", help="list session shells off the canvas, orphaned tool processes and free memory")
    run.add_argument("--json", action="store_true", help="print one JSON document instead of lines")
    args = parser.parse_args(argv)
    try:
        # A command line can carry a lone surrogate, which must not cost the summary line.
        sys.stdout.reconfigure(errors="backslashreplace")
    except (AttributeError, ValueError):
        pass
    reads = gather()
    stop_canvas_child()
    result = decide(*reads[:6], own_pid=os.getpid(), own_node=os.environ.get("NODETERM_NODE_ID") or None,
                    own_session_pid=_env_pid("CLAUDE_PID"), msys=reads[6] if len(reads) > 6 else None,
                    session_files=reads[7] if len(reads) > 7 else None, now=dt.datetime.now(dt.timezone.utc))
    if args.json:
        print(render_json(result))
    else:
        for line in render(result):
            print(line)
    return result["exit"], any(err and "timed out" in err for _, err in reads)


if __name__ == "__main__":
    code, hung = main()
    sys.stdout.flush()
    if hung:
        # A read still running in its thread could hold interpreter shutdown, so leave now.
        os._exit(code)
    sys.exit(code)
