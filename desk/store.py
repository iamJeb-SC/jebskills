r"""The /work run store, read from both of its directories.

A /work run owns one JSON file. While the run is under way that file sits in RUNS_DIR,
named for the work item, and finish() moves it into FINISHED_DIR under a timestamped
name. Reading FINISHED_DIR alone is therefore not a picture of what happened, and this
module exists to say so: a run that dies never reaches FINISHED_DIR on its own. The
session end sweep sets its phase to orphaned and leaves the file exactly where it is,
and nothing automatic ever promotes it. One record measured on 2026-09-09 had sat in
RUNS_DIR for four days at phase orphaned with nothing anywhere reporting it. So the desk
lists both directories, and stuck() is what makes a crashed run visible.

Nothing here writes. Every function lists, reads and returns, so there is no atomicity,
no locking and no temp file anywhere in this module. The writer is the work package beside
this one, which owns both directories and every rule about what may move between them.

RUNS_DIR, FINISHED_DIR and STALE_HOURS are rebound here as module level names, the way
threads.REPO and seen.REPO are, and every function below reads the bare name at call
time rather than closing over a value taken at import time. A test rebinds the two
directories to a temp tree and gets the whole module redirected with no second knob, and
nothing here can be made to touch the real store by accident.

They are imported from the repo copy, the work folder beside this package, rather than
from the installed copy under the user's .claude/hooks/work, which install_hooks.py
writes. The
installed copy is a snapshot: it will not carry the hands field until that installer is
re-run, so a desk reading it would be reading a module older than the checkout it is
serving. sys.path is only half of that, because an already imported run_record is served
out of sys.modules whatever sys.path says, so the module that arrives is checked against
the path it was supposed to come from and a mismatch raises rather than being used.

Two things stay quiet, and both are deliberate. A directory that does not exist holds no
records, which is the ordinary state of RUNS_DIR between runs, so it reads as empty
rather than raising. And a file that does not parse is skipped rather than raised on,
because one torn file must not blind the morning open; it is not dropped either, which
would be the silent answer, but comes back as a row carrying an "unreadable" key naming
the file, so a person reads it on the screen and can go and look. A row like that has no
item, no phase and no heartbeat, so it also counts as stuck when it sits in RUNS_DIR: a
record whose heartbeat cannot be read is one that cannot show a heartbeat younger than
STALE_HOURS, which is the same reading run_record.stale takes of a record with no
timestamp it can parse.
"""

import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

# The repo's own work folder, next to this package, inserted ahead of anything else so
# the checkout wins over any copy that happens to be on the path already.
_WORK_DIR = Path(__file__).resolve().parent.parent / "work"
if str(_WORK_DIR) not in sys.path:
    sys.path.insert(0, str(_WORK_DIR))

import desksite
import run_record

# sys.path decides nothing once a module of that name is already imported, and this one
# has an installed twin that a hook process imports first. Reading a stale snapshot is
# the exact failure the import above is written to avoid, and it would show up as a
# hands column that is empty for every run rather than as an error, so it is checked
# rather than assumed.
_RUN_RECORD_FILE = Path(getattr(run_record, "__file__", "")).resolve()
if _RUN_RECORD_FILE.parent != _WORK_DIR:
    raise ImportError(
        "run_record came from %s rather than from the repository copy at %s; the "
        "installed copy is a snapshot taken by install_hooks.py and does not carry the "
        "fields this checkout writes" % (_RUN_RECORD_FILE, _WORK_DIR))

RUNS_DIR = run_record.RUNS_DIR
FINISHED_DIR = run_record.FINISHED_DIR
STALE_HOURS = run_record.STALE_HOURS

# The key an unreadable file comes back on, in place of the record it could not be read
# as. Named here rather than spelled in four places so a caller can test for it against
# the same name this module writes.
UNREADABLE = "unreadable"

# Session states that mean the session has ended, so its ids are not live ones.
_FINISHED_STATES = frozenset(["done", "completed", "failed", "exited"])

# Every field add_hands writes except done, plus the item number, which is added from
# the record rather than read from the entry because the entry does not repeat it. done
# is the filter rather than a column: a row is only here because it is not done.
# precondition is carried even though nothing renders it until task 9, since a field the
# screen cannot see is one that task 9 would have to plumb through here a second time.
# reasked is the date run_record.reask_hands stamped on a row left open too long, and
# hands_check reads it off the row to put the row in DECISIONS and to time its drop.
_HAND_KEYS = ("where", "task", "blocks", "check", "precondition", "since", "reasked")


def _record_files(directory):
    """Every record file in one directory, oldest name first, or nothing at all.

    A missing directory is the ordinary state of the run store between runs rather than
    a fault, so it holds no records. sorted() gives the listing a fixed order, which is
    what keeps a screen from reshuffling itself between two reads of an unchanged store.
    """
    if not directory.exists():
        return []
    return sorted(directory.glob("*.json"))


def _read(path):
    """One record file as a dict, or an unreadable row naming the file.

    Everything that can go wrong reading a record file lands here: a file deleted
    between the listing and the read, a sharing violation while /work renames its temp
    over the name, text that is not JSON, and JSON that is not an object. None of them
    raises, because a single bad file must not stop the open, and none of them returns
    nothing either, because a run that vanishes off the screen is worse than one that
    shows up as a name to go and look at.
    """
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return {UNREADABLE: path.name}
    if not isinstance(parsed, dict):
        return {UNREADABLE: path.name}
    return parsed


def _records(directory):
    return [_read(path) for path in _record_files(directory)]


def _as_datetime(value):
    """A naive local datetime for a timestamp, an ISO string or a POSIX seconds value.

    Offset aware timestamps are converted to local and stripped of their offset rather
    than compared as they are, because every other time in this module comes from a file
    mtime or from datetime.now(), which are naive, and subtracting an aware datetime
    from a naive one raises TypeError. run_record carries the same normalisation for the
    same reason, after one offset-carrying record took down the gate for every record in
    the store.
    """
    if isinstance(value, dt.datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = dt.datetime.fromisoformat(value)
        except ValueError:
            return None
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            parsed = dt.datetime.fromtimestamp(value)
        except (OSError, OverflowError, ValueError):
            return None
    else:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def _is_stale(rec):
    """Whether a record's last sign of life is older than STALE_HOURS.

    Falls back to started when there is no heartbeat, the way run_record.stale does, and
    counts a record carrying no timestamp this can read as stale. That last case is a
    file written by hand, one torn mid-write, or an unreadable row, and calling it fresh
    would hide the one kind of run this module exists to surface. A heartbeat in the
    future is stale for the same reason it is there: nothing writes one, so it came from
    a hand edit or a clock jump, and left alone it reads as fresh forever.

    STALE_HOURS is read off the module rather than off run_record so that rebinding the
    name here moves this test with it, which is the same rule the two directories follow.
    """
    seen = _as_datetime(rec.get("heartbeat")) or _as_datetime(rec.get("started"))
    if seen is None:
        return True
    now = dt.datetime.now()
    if seen > now:
        return True
    return now - seen > dt.timedelta(hours=STALE_HOURS)


def all_records():
    """Every record in the store, live ones first and then the finished archive.

    Both directories, because either one alone is a wrong answer. FINISHED_DIR alone
    misses every run that died, since nothing promotes an orphaned record out of
    RUNS_DIR. RUNS_DIR alone misses everything that completed. Within each directory the
    order is the file name's, so the archive reads in the order it was written.
    """
    return _records(RUNS_DIR) + _records(FINISHED_DIR)


def _in_keys(rec, keys):
    """True when no filter is given, or when the row's item is one of the thread keys.

    Both sides are stripped as well as lowered, the way run_record._key strips an item,
    because the writers find a record whose item is " 95700" under 95700 and a reader
    that could not see it let a pass write a row it never judged, measured on 2026-10-22.
    """
    if keys is None:
        return True
    wanted = {str(key).strip().lower() for key in keys}
    item = rec.get("item")
    return item is not None and str(item).strip().lower() in wanted


# The stamp finish() puts at the end of an archive name, finished-<key>-<stamp>.json, as
# datetime.now() formatted %Y%m%d-%H%M%S-%f. The microseconds are optional here because a
# few archives written before finish() carried them end at the seconds. Anchored on the end
# of the name so a key that itself carries dashes, such as 94271-pmweight, cannot be read
# as part of the stamp.
_ARCHIVE_NAME = re.compile(r"finished-.+-(\d{8}-\d{6})(?:-(\d{6}))?\.json", re.IGNORECASE)


def _archive_stamp(name):
    """The moment finish() archived a record, read off its file name, or None.

    None for a name that does not end in the stamp finish() writes, and for one that has
    the shape but not a real date in it, such as a thirteenth month.
    """
    match = _ARCHIVE_NAME.fullmatch(name)
    if match is None:
        return None
    try:
        when = dt.datetime.strptime(match.group(1), "%Y%m%d-%H%M%S")
    except ValueError:
        return None
    if match.group(2):
        when = when.replace(microsecond=int(match.group(2)))
    return when


def _landed(path, mtime=None):
    """When an archived record came back: the stamp in its name, else the file's mtime.

    The stamp is the moment finish() moved the record into FINISHED_DIR. The mtime is not,
    because finish() moves the file with os.replace, which keeps the modification time of
    the last write, and the last write is the run setting its own phase or verdict, which
    happens before the move and can be hours before it. A desk that saved its cut point in
    that gap never saw the run come back. The mtime is also moved forward by anything that
    rewrites an archive in place, such as a hands release, which made an old run come back
    a second time.

    mtime is the file's st_mtime when the caller already has it, so board.py can date its
    cached pass without a second stat. A name with no readable stamp falls back to the
    mtime, which is what every archive was dated by before, and None means the file went
    between the listing and the stat.
    """
    when = _archive_stamp(path.name)
    if when is not None:
        return when
    if mtime is None:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return None
    try:
        return dt.datetime.fromtimestamp(mtime)
    except (OSError, OverflowError, ValueError):
        # An mtime Windows cannot convert, such as one before 1970, which a hand copy or
        # a restore can leave. One such file must not take down the whole read.
        return None


def returned_since(ts, keys=None):
    """Every run that came back after ts, newest last, judged on its archive time.

    The archive is what came back: finish() is the only thing that writes into
    FINISHED_DIR, and the stamp it puts in the archive name is the moment the run was
    moved there. A record still sitting in RUNS_DIR has not come back by any definition,
    whether it is running or orphaned, and stuck() is what reports that half.

    The comparison is against that archive time, read by _landed, and never against the
    record's own heartbeat or started stamp. A run paused for days and then finished
    carries a heartbeat older than its archive time by exactly that gap, so comparing
    the record's own timestamps would file it under the day it stopped being touched
    rather than the day it landed, and the desk would never list it as returned at all.
    The file's mtime has the same fault on a smaller scale and is used only for a name
    that carries no stamp.

    ts is a datetime, an ISO string of the kind seen.json stores for the last screen, or
    a POSIX seconds value of the kind os.path.getmtime returns. Anything this cannot
    read as a time raises, because the alternative is answering a question about a
    moment nobody named, and the plausible wrong answer there is the whole archive.

    keys, a set of thread keys as strings, keeps only the rows whose item is in it, so a
    concern sees its own returns. Each row gains "landed", the ISO minute the run was
    archived.
    """
    cut = _as_datetime(ts)
    if cut is None:
        raise ValueError(
            "returned_since needs a moment to measure from, as a datetime, an ISO "
            "timestamp or a POSIX seconds value; %r reads as no time at all, and "
            "guessing one would answer with the whole archive or with none of it"
            % (ts,))
    returned = []
    for path in _record_files(FINISHED_DIR):
        landed = _landed(path)
        if landed is None:
            # The file went between the listing and the stat, which is a run being
            # tidied rather than a fault, or its mtime cannot be read as a time. It is
            # not this module's to report.
            continue
        if landed > cut:
            rec = _read(path)
            if UNREADABLE in rec and not path.exists():
                # A stamped name is dated without a stat, so a file that went between
                # the listing and the read is caught here instead of coming back as an
                # unreadable row for a file that is no longer there.
                continue
            if _in_keys(rec, keys):
                rec["landed"] = landed.isoformat(timespec="minutes")
                returned.append((landed, rec))
    returned.sort(key=lambda pair: pair[0])
    return [rec for _, rec in returned]


def stuck(keys=None):
    """Every run in RUNS_DIR that nothing is going to move on its own.

    Three shapes, and one file that cannot be read at all.

    Orphaned is the one this module was written for. The session end sweep sets that
    phase on a run whose session died with work still open and leaves the file in
    RUNS_DIR, and nothing automatic ever promotes it, so it is invisible to anything
    reading the archive. The record measured on 2026-09-09 had been sitting there four
    days.

    A heartbeat older than STALE_HOURS is a session that stopped writing without
    reaching the sweep at all, which is what a hard kill leaves behind.

    A run at phase build with a null verdict is the leak the close screen looks for: a
    run cannot legitimately reach report or done without a falsifier having measured
    something, so one parked at build with nothing measured is work that stopped rather
    than work in progress. It is listed even when its heartbeat is fresh, because a run
    that is genuinely building will show up again on the next screen and one that is not
    would otherwise never show up at all.

    An unreadable file is stuck too, and by the second rule rather than by a fourth one:
    it can show no heartbeat, so it cannot show one younger than STALE_HOURS. Dropping
    it would leave a file in RUNS_DIR that no screen anywhere mentions, which is the one
    outcome this module refuses.

    keys, a set of thread keys as strings, keeps only the rows whose item is in it.
    """
    open_runs = []
    for rec in _records(RUNS_DIR):
        if keys is not None and not _in_keys(rec, keys):
            continue
        if UNREADABLE in rec:
            open_runs.append(rec)
            continue
        if rec.get("phase") == "orphaned":
            open_runs.append(rec)
            continue
        if _is_stale(rec):
            open_runs.append(rec)
            continue
        if rec.get("phase") == "build" and rec.get("verdict") is None:
            open_runs.append(rec)
    return open_runs


def hands(keys=None):
    """Every outstanding hands item across the whole store, one row each.

    A hands item is something only a person at a keyboard can do: open Desktop and read
    a card, click Update app, confirm a gateway. /work records it on the run so the
    knowledge outlives the session that learned it, and this flattens the lot into the
    list the open screen prints.

    Both directories, because a run that finished can perfectly well have left something
    for a person to do, and a run that died is the most likely thing of all to have. A
    record with no hands key is a record written before that field existed, and there
    are already fifteen of those in the archive, so it carries an empty list rather than
    raising.

    An item already marked done is dropped, which is the whole point of the field, so
    done is the filter here rather than a column on the row. A row carries the item
    number off the record, since the entry does not repeat it, and every other field
    add_hands writes, being where, task, blocks, check, precondition and since, plus the
    reasked date reask_hands stamps on a row left open too long. A field
    the entry is missing comes back as None rather than removing the row, so a half
    written item still reads on the screen with a gap in it instead of vanishing.

    A hands value that is not a list, or an entry in it that is not a mapping, cannot be
    read as a hands item at all, and comes back on the same unreadable key a torn file
    does, for the same reason: the file is named on the screen rather than skipped.

    keys, a set of thread keys as strings, keeps only the rows whose item is in it.
    """
    rows = []
    for rec in all_records():
        if keys is not None and not _in_keys(rec, keys):
            continue
        if UNREADABLE in rec:
            rows.append(rec)
            continue
        items = rec.get("hands", [])
        if not isinstance(items, list):
            rows.append({UNREADABLE: _name_for(rec)})
            continue
        for entry in items:
            if not isinstance(entry, dict):
                rows.append({UNREADABLE: _name_for(rec)})
                continue
            # Exactly True, as run_record reads it, so a hand-edited "false" stays on
            # the screen while it holds the item out of UAT.
            if entry.get("done") is True:
                continue
            row = {"item": rec.get("item")}
            row.update({key: entry.get(key) for key in _HAND_KEYS})
            rows.append(row)
    return rows


def _name_for(rec):
    """What to call a record whose hands list cannot be read.

    The file name is not carried on the record, so the item number is the closest thing
    to it that a person can act on, and a record with no item number at all is named as
    such rather than as an empty string.
    """
    item = rec.get("item")
    if not item:
        return "a record carrying no item"
    return "the record for %s" % (desksite.item_label(item),)


def sweep_dead():
    """Clear the runs whose session is gone, using the harness's own list of live ones.

    Asks `claude agents --json --all` which sessions exist, collects every sessionId
    (and the id a background entry carries) and hands that set to
    run_record.sweep_dead. An entry whose state is done, completed, failed or exited is a
    session that has finished, so its ids do not count as live. If the listing cannot be
    had or cannot be read, or names no live session once parsed, nothing is swept and one
    line says so, because an empty live set must never reach the sweep: it would read
    every run as owned by a dead session.

    The caller sets WORK_STATE_REAL in the environment when the sweep is meant to touch
    the real run store; run_record decides what to do with it, and this function does not
    set it.
    """
    try:
        proc = subprocess.run(["claude", "agents", "--json", "--all"], shell=False,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        return ["sweep did not run: could not list sessions (%s)" % exc]
    if proc.returncode != 0:
        return ["sweep did not run: claude agents exited %s" % proc.returncode]
    if proc.stdout is None:
        return ["sweep did not run: claude agents printed nothing"]
    try:
        entries = json.loads(proc.stdout)
    except ValueError as exc:
        return ["sweep did not run: claude agents output was not JSON (%s)" % exc]
    if not isinstance(entries, list):
        return ["sweep did not run: claude agents output was not a list"]
    live = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("state", "")).lower() in _FINISHED_STATES:
            continue
        for key in ("sessionId", "id"):
            value = entry.get(key)
            if isinstance(value, str) and value:
                live.add(value)
    if not live:
        return ["sweep did not run: the listing named no live session"]
    return ["%s: %s" % (desksite.item_label(item), what)
            for item, what in run_record.sweep_dead(live)]
