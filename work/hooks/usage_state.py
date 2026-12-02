"""Per-session usage state, written by the status line and read by the prompt hook.

The status line is the only place the harness hands over the size of the context window
and the rate limits, and it kept none of it, so nothing that runs on a prompt could tell
how large a session had grown. _Tooling/Token-Usage-Analysis.md measured that cost grows
with the square of session length and that ending or compacting near 150K context is the
largest single saving, so the status line now drops one small file per session here and
usage_guard.py reads it back on the next prompt or tool call.

One file per session at CACHE_DIR/<session_id>.json, replaced atomically so a reader never
sees half a document. The guard keeps its own marks in a second file beside it, because
the status line rewrites the first one on every refresh and would wipe anything the guard
added to it.

Standard library only, and nothing here sleeps or retries. The status line imports this on
every refresh, so a slow import or a wait on a locked file would be felt on every redraw;
a write that loses a race is simply skipped and the next refresh writes again.
"""

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

# siteconfig sits one folder up, beside the hooks package. Whoever imports this as
# hooks.usage_state already has that folder on the path; the status line may not.
_WORK = str(Path(__file__).resolve().parent.parent)
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)

import siteconfig  # noqa: E402

CACHE_DIR = siteconfig.claude_dir() / "cache" / "usage"

# A session id becomes a file name, so it has to be a plain token. The harness hands over
# a UUID; anything with a separator or a dot-dot in it is refused rather than cleaned up.
_SAFE_SESSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

_USAGE_PARTS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


def is_number(value):
    """A real int or float. bool is an int to Python and is not a count of anything."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def safe_session(session_id):
    return (isinstance(session_id, str) and bool(_SAFE_SESSION.match(session_id))
            and ".." not in session_id)


def state_path(session_id):
    return CACHE_DIR / ("%s.json" % session_id)


def guard_path(session_id):
    return CACHE_DIR / ("%s.guard.json" % session_id)


def context_tokens(context_window):
    """Tokens in the context window right now, from what the payload actually carries.

    The harness fills current_usage from the last API response and computes
    used_percentage as input plus cache creation plus cache read over the window size,
    so that sum is the number the percentage is made of. total_input_tokens is left
    alone: the build installed on 2026-09-21 fills it with the same sum, but older
    builds documented it as a running total for the whole session, and a running total
    would trip the guard on a small context. When current_usage is still null, before
    the first response, the percentage times the window size is the fallback.
    """
    if not isinstance(context_window, dict):
        return None
    usage = context_window.get("current_usage")
    if isinstance(usage, dict):
        parts = [usage.get(name) for name in _USAGE_PARTS]
        counted = [part for part in parts if is_number(part)]
        if counted:
            return int(sum(counted))
    percent = context_window.get("used_percentage")
    size = context_window.get("context_window_size")
    if is_number(percent) and is_number(size):
        return int(round(percent * size / 100.0))
    return None


def _limit_field(rate_limits, key, field):
    window = rate_limits.get(key) if isinstance(rate_limits, dict) else None
    if isinstance(window, dict) and is_number(window.get(field)):
        return window[field]
    return None


def snapshot(payload, now=None):
    """The state record for one status line payload, or None when it names no session."""
    if not isinstance(payload, dict):
        return None
    session_id = payload.get("session_id")
    if not safe_session(session_id):
        return None
    now = time.time() if now is None else now
    context_window = payload.get("context_window") or {}
    tokens = context_tokens(context_window)
    size = context_window.get("context_window_size") if isinstance(context_window, dict) else None
    size = size if is_number(size) else None
    percent = context_window.get("used_percentage") if isinstance(context_window, dict) else None
    if not is_number(percent):
        percent = round(tokens * 100.0 / size, 1) if tokens is not None and size else None
    rate_limits = payload.get("rate_limits") or {}
    return {
        "session_id": session_id,
        "context_tokens": tokens,
        "context_window_size": size,
        "context_percent": percent,
        "five_hour_percent": _limit_field(rate_limits, "five_hour", "used_percentage"),
        "five_hour_resets_at": _limit_field(rate_limits, "five_hour", "resets_at"),
        "weekly_percent": _limit_field(rate_limits, "seven_day", "used_percentage"),
        "weekly_resets_at": _limit_field(rate_limits, "seven_day", "resets_at"),
        "updated": now,
        "updated_at": datetime.fromtimestamp(now).isoformat(timespec="seconds"),
    }


def write_json_atomic(path, data):
    """Stage beside the target under a name only this process uses, then swap it in.

    Returns True when the swap landed. One attempt only: on Windows the swap fails while
    a reader holds the target open, and waiting for it is exactly what the status line
    cannot afford. The staging file is removed on any failure.
    """
    path = Path(path)
    tmp = path.with_name("%s.%d.tmp" % (path.name, os.getpid()))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False


def read_json(path):
    """The parsed object at path, or None when it is missing, unreadable or not an object."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write(payload, now=None):
    """Record one status line payload. Returns the path written, or None."""
    state = snapshot(payload, now=now)
    if state is None:
        return None
    path = state_path(state["session_id"])
    return path if write_json_atomic(path, state) else None


def read(session_id):
    """This session's last recorded state, or None."""
    if not safe_session(session_id):
        return None
    return read_json(state_path(session_id))


def read_guard(session_id):
    if not safe_session(session_id):
        return None
    return read_json(guard_path(session_id))


def write_guard(session_id, marks):
    if not safe_session(session_id):
        return False
    return write_json_atomic(guard_path(session_id), marks)
