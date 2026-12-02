"""Stop hook. Shows one Windows toast when a /work run this session owns reaches done.

A run is hands off by design, so Jon is usually looking at something else when it
finishes, and nothing told him it had. This reads the run records, finds any at done that
belong to this session, and hands a title and a message to show_toast.ps1, launched
detached as `powershell -NoProfile -File` so the stop never waits on it.

It sits beside gate_stop.py rather than inside it. The stop gate is the one hook here
allowed to block a stop, and a toast has no business sharing a process whose exit code
can hold a session open; kept apart, a failure in either one cannot reach the other.

Read only against the run store. A run at done usually moves into the finished folder a
moment later, when it releases itself, so both folders are read and a run is keyed on its
item and its start time, which is the same in either place. Which runs have already been
announced lives in CACHE_DIR, outside the state store, because every write into that
store is fenced and gated and this hook has nothing to say to a run.

A record last written more than FRESH_SECONDS ago is ignored, so installing this does not
announce a run the session finished hours earlier. Silent on any failure and always exit
0; nothing is ever printed, since a Stop hook's output is read by the harness.
"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


import siteconfig  # noqa: E402

try:
    import run_record  # noqa: E402
    from hooks import usage_state  # noqa: E402
except siteconfig.SiteConfigError as _site_error:
    # Imported by anything else, the error is the importer's to see. Run as the hook, a
    # damaged site file shows no toast and still exits 0. The reason goes to stderr and
    # nothing goes to stdout, which the harness reads; the stop gate beside this hook is
    # the one that tells Jon.
    if __name__ != "__main__":
        raise
    print("The work hooks cannot run: %s No toast was shown."
          % siteconfig.repair_message(_site_error), file=sys.stderr)
    sys.exit(0)

CACHE_DIR = siteconfig.claude_dir() / "cache" / "work_notify"
TOAST_SCRIPT = HERE / "show_toast.ps1"
FRESH_SECONDS = 2 * 3600
TITLE = "/work finished"


def run_key(rec):
    return "%s|%s" % (rec.get("item"), rec.get("started") or "")


def finished_runs(session, now=None):
    """Every record at done that this session owns and that was written recently."""
    if not session:
        return []
    now = time.time() if now is None else now
    paths = []
    if run_record.RUNS_DIR.exists():
        paths.extend(sorted(run_record.RUNS_DIR.glob("*.json")))
    if run_record.FINISHED_DIR.exists():
        paths.extend(sorted(run_record.FINISHED_DIR.glob("finished-*.json")))
    found = {}
    for path in paths:
        try:
            if now - path.stat().st_mtime > FRESH_SECONDS:
                continue
        except OSError:
            continue
        ok, rec = run_record._read_json(path)
        if not ok or not isinstance(rec, dict):
            continue
        if rec.get("session") != session or rec.get("phase") != "done":
            continue
        found.setdefault(run_key(rec), rec)
    return list(found.values())


def _announced(session):
    data = usage_state.read_json(CACHE_DIR / ("%s.json" % session)) or {}
    seen = data.get("announced")
    return set(seen) if isinstance(seen, list) else set()


def message_for(runs):
    parts = []
    for rec in runs:
        text = "AB#%s is done" % rec.get("item")
        verdict = rec.get("verdict")
        result = verdict.get("result") if isinstance(verdict, dict) else None
        if isinstance(result, str) and result:
            text += ", falsifier verdict %s" % result
        parts.append(text + ".")
    return " ".join(parts)


def launch_toast(title, message):
    """Start show_toast.ps1 and return without waiting for it.

    No console window and no inherited handles: the harness waits for the hook's own
    output to close, so a child holding that pipe would hold the stop open with it.

    False when no toast was started: the script is missing, the platform is not Windows,
    where the toast is not available, or PowerShell could not be started.
    """
    if os.name != "nt":
        # A Windows toast through Windows PowerShell. Not available on this platform.
        return False
    if not TOAST_SCRIPT.exists():
        return False
    exe = shutil.which("powershell") or os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"),
        "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    try:
        subprocess.Popen([exe, "-NoProfile", "-File", str(TOAST_SCRIPT),
                          "-Title", title, "-Message", message],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, creationflags=flags)
    except OSError:
        return False
    return True


def decide(payload, now=None):
    """Announce any newly finished run. Returns the items announced."""
    session = payload.get("session_id") if isinstance(payload, dict) else None
    if not usage_state.safe_session(session):
        return []
    runs = finished_runs(session, now=now)
    if not runs:
        return []
    seen = _announced(session)
    new = [rec for rec in runs if run_key(rec) not in seen]
    if not new:
        return []
    seen.update(run_key(rec) for rec in new)
    # Marked before the launch, and not launched at all when the mark cannot be saved,
    # so "once" holds even when the launch or the save goes wrong.
    if not usage_state.write_json_atomic(CACHE_DIR / ("%s.json" % session),
                                         {"announced": sorted(seen)}):
        return []
    launch_toast(TITLE, message_for(new))
    return [rec.get("item") for rec in new]


def main():
    try:
        decide(json.load(sys.stdin))
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
