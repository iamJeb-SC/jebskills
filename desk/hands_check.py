r"""Hands rows that clear themselves, and the ones left open long enough to ask about.

A hands row is something only a person at a keyboard can do, and until this module the
only way one ever closed was Jon naming it with /desk done. Most rows are prose, a card
to read or a button to click, and those stay manual: running a prose check meant a
tenant read through an agent, measured on 2026-10-20 at 51,000 tokens and four of the
resume's five minutes for one row. Some rows are not prose at all. A file that should
exist, a line a file should carry, a commit that should have reached a branch: those are
facts a local read can settle in well under a second, and a row that can be settled that
way should not sit on the screen waiting for a person to remember it.

So a row's check may be a structured check, one of the three kinds run_record knows,
and check() runs those on /desk check and clears a row whose check passes. Every other
row ages: open REASK_AFTER_DAYS and it is stamped reasked and shows in DECISIONS, and a
row that does not block, still open DROP_AFTER_DAYS after that, is marked done with a
note saying why. A blocking row is never dropped and waits in DECISIONS until it is
released by name. A dropped row is never deleted. It stays in its record with done_how dropped, so the record still
says what was asked and what became of it.

The probe never runs in this process. A check runs in a child, the same interpreter
started with -I so it sees no sibling module, no PYTHONPATH and no user site, fed the
check as JSON on stdin and killed at CHECK_TIMEOUT_SECONDS. The child is this file with
--probe, and the only thing it can do is the three reads below. Nothing here dispatches
an agent, uses a shell, or reaches a tenant, a production host or the Power BI service,
and the closed set of check kinds is what makes that a property of the data rather than
a promise: a check that would need any of those cannot be written as a structured check
and stays a prose row.

The module top imports the standard library only. store and run_record are imported
inside the functions that use them, because the probe child runs isolated and could not
import them, and does not need to.
"""

import argparse
import datetime as dt
import json
import os
import subprocess
import sys

CHECK_TIMEOUT_SECONDS = 10
REASK_AFTER_DAYS = 14
DROP_AFTER_DAYS = 14
READ_CAP_BYTES = 5_000_000

# What GetDriveTypeW answers for the two kinds of drive a probe may read: a removable
# drive and a fixed one. A drive letter can point at a server share, a RAM disk, an
# optical drive or nothing at all, and check_shape cannot tell any of that from the text,
# so it is asked here and everything but these two is refused.
DRIVE_REMOVABLE = 2
DRIVE_FIXED = 3
DRIVE_REMOTE = 4
LOCAL_DRIVE_TYPES = (DRIVE_REMOVABLE, DRIVE_FIXED)

STATUSES = ("pass", "fail", "error")

# The first bytes of a UTF-16 file, either byte order. A file that starts with one reads
# as noise through UTF-8, so a text search in it can never find anything.
_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")


def _run_record():
    """run_record as store imports it, which is the repository copy and never the installed one.

    store puts the work folder beside this package on the path and refuses a run_record
    that came from
    anywhere else, so going through it is what keeps this module and the screen reading
    the same writer.
    """
    import store
    return store.run_record


def _label(item):
    """An item as a line names it: with the tracker's prefix, or bare when there is none.

    desksite is imported here and not at the top, for the reason store is: the probe
    child runs isolated and could not import it, and never prints a label.
    """
    import desksite
    return desksite.item_label(item)


def _drive_type(path):
    """What GetDriveTypeW answers for the drive a path starts with, or None if it could not ask."""
    root = path[:2] + "\\"
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root))
    except (AttributeError, OSError, ValueError):
        return None


def _drive_is_remote(path):
    """True unless the drive letter a path starts with is a local fixed or removable drive.

    The name is the question the probe cares about, but the test is the other way round:
    only GetDriveTypeW answering 2 or 3 lets a probe run. A network drive answers 4, an
    unmapped letter answers 1, and a drive that cannot be asked about at all answers
    nothing, and a probe on any of them could report a file absent that it never looked
    for, which an expect false check would read as a pass.

    Off Windows there is no drive letter to ask about, and check_shape has already
    refused anything that is not a drive path, so the answer is False.
    """
    if os.name != "nt":
        return False
    return _drive_type(path) not in LOCAL_DRIVE_TYPES


def run_check(check, timeout=CHECK_TIMEOUT_SECONDS):
    """Run one structured check in an isolated child and say pass, fail or error.

    Returns (status, detail). The check is validated again through
    run_record.check_shape rather than trusted off the record, because a record is a
    file anyone with the folder can edit. Prose or nothing at all is an error and is
    never run: there is nothing to run. A dict check_shape refuses is an error with its
    reason. A path or repo on anything but a local fixed or removable drive is an error
    before any child starts.

    The child is this file with --probe, under the same interpreter with -I, -X utf8
    and no shell, and it gets the normalised check as JSON on stdin. A timeout, an exit
    other than zero, or anything on stdout other than one JSON object carrying a known
    status and a text detail is an error. Only pass ever clears a row, so every way this
    can go wrong lands on the side that leaves the row alone.
    """
    try:
        shaped = _run_record().check_shape(check)
    except (ValueError, TypeError) as exc:
        return "error", "check refused: %s" % (exc,)
    if not isinstance(shaped, dict):
        return "error", "a free text check is never run"
    target = shaped.get("path") or shaped.get("repo") or ""
    if _drive_is_remote(target):
        return "error", ("%s is not on a local drive (a network drive, an unmapped letter "
                         "or one that could not be asked about)" % (target,))
    cmd = [sys.executable, "-I", "-X", "utf8", os.path.abspath(__file__), "--probe"]
    try:
        proc = subprocess.run(cmd, input=json.dumps(shaped).encode("utf-8"),
                              capture_output=True, timeout=timeout, shell=False)
    except subprocess.TimeoutExpired:
        return "error", "the check took longer than %s seconds" % (timeout,)
    except (OSError, subprocess.SubprocessError) as exc:
        return "error", "the check could not start (%s)" % (exc,)
    if proc.returncode != 0:
        return "error", "the check exited %s" % (proc.returncode,)
    try:
        answer = json.loads((proc.stdout or b"").decode("utf-8", errors="replace"))
    except ValueError:
        return "error", "the check printed something that is not JSON"
    if (not isinstance(answer, dict) or answer.get("status") not in STATUSES
            or not isinstance(answer.get("detail"), str)):
        return "error", "the check printed an answer of the wrong shape"
    return answer["status"], answer["detail"]


def _git_env(repo):
    """The environment the probe's git runs in, with nothing inherited that steers git.

    Every variable whose name starts with GIT_ is left out, in any case, because the
    parent's GIT_DIR, GIT_WORK_TREE, GIT_OBJECT_DIRECTORY, GIT_CONFIG_* and the rest
    point git at another repository or change what it reads, and a falsifier pass on
    2026-10-21 got a pass from a repo that did not hold the commit by setting GIT_DIR in
    the parent. Then prompts and optional locks are turned off, replace refs are ignored
    so a replaced object cannot answer for the real one, and the repo's parent is set as
    the ceiling, so a folder inside a repository that is not one itself is an error
    rather than a question quietly answered by the repository above it.

    The ceiling is the parent of the real path, long names and all, so a repo named
    through an 8.3 short name such as JON~1.EBE stops the walk the same as its long
    form does; both forms were measured on 2026-10-21.
    """
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_NO_REPLACE_OBJECTS"] = "1"
    env["GIT_CEILING_DIRECTORIES"] = os.path.dirname(
        os.path.realpath(repo).rstrip("\\/")) or repo
    return env


def _long_form(path):
    r"""The path as the probe opens it: on Windows the \\?\ form of its absolute path.

    The prefix lifts the 260 character limit and turns off the Win32 rewriting of the
    name, which is why check_shape refuses trailing dots and spaces and device names: with
    the prefix those reach the file system as written. normpath first, because the
    prefix also turns off the conversion of forward slashes. Off Windows the path is
    returned as it is.
    """
    if os.name != "nt":
        return path
    return "\\\\?\\" + os.path.normpath(os.path.abspath(path))


def _decode_utf8(chunk, truncated):
    """chunk as strict UTF-8, trimming a sequence the read cap cut in half.

    Only a cut at the very end, when the read stopped at the cap, is forgiven. Any other
    byte that is not UTF-8 raises UnicodeDecodeError for the caller to report.
    """
    try:
        return chunk.decode("utf-8")
    except UnicodeDecodeError as exc:
        if (truncated and exc.reason == "unexpected end of data"
                and exc.end == len(chunk)):
            return chunk[:exc.start].decode("utf-8")
        raise


def _probe(check):
    r"""The read itself, run in the child. Returns (status, detail).

    path_exists stats the path. Not found, which is FileNotFoundError or
    NotADirectoryError, is the only way it answers no; any other failure to stat is an
    error, because os.path.exists answers no for a name it could not even look up, and
    an expect false check then passed without the probe having looked.

    Both stat and open go through _long_form on Windows, the path with the \\?\ prefix,
    because with LongPathsEnabled at 0, as it is on this machine, a plain stat of an
    existing file whose path runs past 259 characters raises FileNotFoundError, and an
    expect false check on it passed, measured on 2026-10-22 against a 261 character file
    in a checkout on this machine.

    file_contains reads at most READ_CAP_BYTES of the file as UTF-8 and asks whether the
    text is in it, with CRLF read as LF so a text written with \n finds a Windows file.
    The decode is strict: a file that is not UTF-8, such as cp1252 text holding Zoë, is
    an error, because a lenient decode turned the very text the check asked about into
    replacement characters and an expect false check passed. A UTF-8 sequence cut in
    half by the cap is trimmed before the decode rather than counted against the file.
    It reads one byte past the cap, so it knows when the file runs on: a text not found
    in a file longer than the cap is an error and not a no, since the text could sit past
    the point the read stopped. A file that starts with a UTF-16 byte order mark, or that
    holds a NUL byte within the part read, is an error too, because a UTF-8 read of it
    finds nothing whatever it says. A file that is missing or is a folder is an error
    rather than a fail, because a check written against a file that is not there was
    written wrong.

    git_ancestor asks git whether the commit is an ancestor of the ref, with nothing
    fetched and an environment built for it by _git_env: exit 0 is yes, exit 1 is no,
    and anything else is an error. Each answer is then compared to expect.
    """
    kind = check.get("kind")
    expect = check.get("expect", True)
    if kind == "path_exists":
        try:
            os.stat(_long_form(check["path"]))
            found = True
        except (FileNotFoundError, NotADirectoryError):
            found = False
        except (OSError, ValueError) as exc:
            return "error", "could not look for %s (%s)" % (check["path"], exc)
        detail = "%s %s" % (check["path"], "exists" if found else "does not exist")
    elif kind == "file_contains":
        path = check["path"]
        try:
            if not os.path.isfile(_long_form(path)):
                return "error", "%s is not a file" % (path,)
            with open(_long_form(path), "rb") as handle:
                raw = handle.read(READ_CAP_BYTES + 1)
        except (OSError, ValueError) as exc:
            return "error", "could not read %s (%s)" % (path, exc)
        part = raw[:READ_CAP_BYTES]
        if raw.startswith(_UTF16_BOMS) or b"\x00" in part:
            return "error", ("%s is not UTF-8 text (it starts with a UTF-16 byte order mark "
                             "or holds a NUL byte)" % (path,))
        try:
            content = _decode_utf8(part, len(raw) > READ_CAP_BYTES)
        except UnicodeDecodeError as exc:
            return "error", "%s is not UTF-8 text (%s)" % (path, exc.reason)
        found = check["text"] in content.replace("\r\n", "\n")
        if not found and len(raw) > READ_CAP_BYTES:
            return "error", ("%s runs past the %d byte read cap and the text is not in the "
                             "part read" % (path, READ_CAP_BYTES))
        detail = "%s %s the text" % (path, "carries" if found else "does not carry")
    elif kind == "git_ancestor":
        env = _git_env(check["repo"])
        try:
            proc = subprocess.run(
                ["git", "-C", check["repo"], "merge-base", "--is-ancestor",
                 check["commit"], check["ref"]],
                capture_output=True, env=env, shell=False,
                timeout=CHECK_TIMEOUT_SECONDS)
        except (OSError, subprocess.SubprocessError) as exc:
            return "error", "git could not run (%s)" % (exc,)
        if proc.returncode not in (0, 1):
            said = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
            first = said.splitlines()[0] if said else "no message"
            return "error", "git exited %s: %s" % (proc.returncode, first)
        found = proc.returncode == 0
        detail = "%s %s %s" % (check["commit"], "is in" if found else "is not in",
                               check["ref"])
    else:
        return "error", "unknown check kind %r" % (kind,)
    return ("pass" if found == expect else "fail"), detail


def _probe_main():
    """The --probe branch: one check on stdin, one JSON answer on stdout, exit 0.

    Every failure inside the read becomes an error answer rather than a traceback, so
    the parent can tell a check that ran and said error from a child that broke, which
    it reads off the exit code.
    """
    try:
        check = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if not isinstance(check, dict):
            raise ValueError("the check is not an object")
        status, detail = _probe(check)
    except Exception as exc:  # the parent reads any failure as an error answer
        status, detail = "error", "the probe failed (%s)" % (exc,)
    sys.stdout.write(json.dumps({"status": status, "detail": detail}))
    sys.stdout.flush()
    return 0


# The DECISIONS note on a re-asked row that blocks, which check() never drops.
BLOCKING_NOTE = "holds UAT, will not drop; release by name"


def _blocks(row):
    """Whether a hands row blocks its run, which only a real False says it does not.

    add_hands defaults blocks to True, and a row whose blocks is missing, None, a string
    or anything else that is not a bool is read the same way, because treating a row as
    blocking only keeps it open, while treating it as not blocking could drop it.
    """
    return row.get("blocks") is not False


def _as_date(value):
    """A date out of a date, a datetime or text that starts with an ISO date, else None."""
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str) and len(value) >= 10:
        try:
            return dt.date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _today(today):
    """today as a date, from a date, a YYYY-MM-DD string, or nothing for the clock's date."""
    if today is None:
        return dt.date.today()
    if isinstance(today, dt.datetime):
        return today.date()
    if isinstance(today, dt.date):
        return today
    if isinstance(today, str):
        return dt.date.fromisoformat(today)
    raise ValueError("today must be a date or a YYYY-MM-DD string, not %r" % (today,))


# The entry fields a writer is held to: everything store.hands puts on a row besides the
# item and the task, which the writers already match on.
_GUARD_FIELDS = ("where", "blocks", "check", "precondition", "since", "reasked")


def _read_fields(row):
    """The expect guard for a write: each of _GUARD_FIELDS as the pass read it off the row."""
    return {field: row.get(field) for field in _GUARD_FIELDS}


def _clock_today():
    """The clock's date, the only date a writing pass may age rows against."""
    return dt.date.today()


def _keys(keys):
    """The thread keys as a set of strings, refusing None and a bare string.

    None would read the whole store, every desk's rows and Jon's own runs, and a pass
    that writes must never cover all of that by accident. A bare string would be read
    one character at a time. Each key is stripped and a leading AB# or # is taken off, in
    any case, because that is how a work item is written everywhere else and a record is
    keyed by the bare number, so " AB#94305" from Python and from the command line name
    the same thread as 94305. A key that is left with nothing, such as "#", "AB#" or "",
    is not part of the set; _split_keys hands those back so the pass can say so.
    """
    return _split_keys(keys)[0]


def _split_keys(keys):
    """(the keys as _keys reads them, the original keys that came to nothing), refusing as _keys does."""
    if keys is None:
        raise ValueError("check needs the concern's thread keys; None would check every "
                         "hands row in the store, and nothing was read")
    if isinstance(keys, (str, bytes)) or not isinstance(keys, (set, frozenset, list,
                                                                tuple)):
        raise ValueError("keys must be a set or list of thread keys, not %r" % (keys,))
    out, blank = set(), []
    for key in keys:
        text = str(key).strip()
        for mark in ("ab#", "#"):
            if text.lower().startswith(mark):
                text = text[len(mark):].strip()
                break
        if text:
            out.add(text)
        else:
            blank.append(key if isinstance(key, str) else str(key))
    return out, sorted(blank)


def _clear_group(group, label, on, run_record, attempt, say, prefix):
    """Clear every open copy of one row at once when they are one row and its check passes.

    group is every row of the pass carrying one item and task, open in more than one
    record. They count as one row when each matches the first through
    run_record.same_hands_row, which lets precondition, since and reasked differ and
    nothing else, and the shared check is a structured one. That check runs once, and a
    pass hands every copy to run_record.release_hands_all with how check, the probe's
    detail as the note, and every row the pass read as the expect list, so a copy added
    or changed while the pass ran makes the writer refuse rather than close something
    never judged.

    Returns (handled, cleared). handled is True when the group was dealt with here,
    cleared or given its own could not check or could not write line, and False when it
    is not one row, has no structured check, or its check failed, so the caller prints
    the line it prints for any task open in several records. cleared is the number of
    copies closed, or that a dry run would have closed, since the pass counts rows.
    """
    first = {field: value for field, value in group[0].items() if field != "item"}
    if not isinstance(first.get("check"), dict):
        return False, 0
    for row in group[1:]:
        if not run_record.same_hands_row(
                first, {field: value for field, value in row.items() if field != "item"}):
            return False, 0
    item, task = group[0].get("item"), group[0].get("task")
    status, detail = run_check(first["check"])
    if status == "error":
        say("could not check %s (%s)" % (label, detail), "errors")
        return True, 0
    if status != "pass":
        return False, 0
    done = attempt(label, run_record.release_hands_all, item, task, how="check",
                   note="check passed on %s: %s" % (on.isoformat(), detail),
                   on=on.isoformat(), expect=[_read_fields(row) for row in group])
    if done is None or done.get("already_done"):
        return True, 0
    count = len(done["released"]) if done else len(group)
    say("%scleared %s (in %d records)" % (prefix, label, count))
    return True, count


def check(keys, today=None, write=True):
    """One pass over a concern's open hands rows: clear what passes, re-ask, drop.

    keys is the concern's open thread keys, and it is required: None raises, and an
    empty collection reads nothing and returns zeros. Each open row of
    store.hands(keys) is taken in turn. A row whose check is a structured check runs it,
    and a pass releases the row through run_record.release_hands with how check and a
    note carrying the probe's detail, and that row is done with for this pass. A fail
    says nothing and an error says why it could not check, and neither changes the row.

    Every row that was not cleared then ages, prose and structured alike. A row with no
    reasked stamp that has been open REASK_AFTER_DAYS or more is stamped through
    run_record.reask_hands, which is what puts it in DECISIONS. A row that does not
    block, stamped DROP_AFTER_DAYS or more ago, is released with how dropped and a note
    saying when it was asked about and how long it then sat. A blocking row is re-asked
    the same way and never dropped: it holds its run out of UAT, so dropping it would let
    the run through on nobody's word, and it stays open and in DECISIONS until Jon
    releases it by name, which is what he ruled on 2026-10-22. A since or reasked that
    will not read as a date is skipped and never dropped, since an age that cannot be
    measured is not old.

    Unreadable records are named, one could not read line and one error each. A torn
    file has no item to filter on, so store.hands(keys) leaves it out of a keyed read
    altogether, and the pass therefore reads every record in the store once and names
    each one that carries store.UNREADABLE, whichever concern it belongs to, since there
    is no telling. A record whose hands value is not a list does carry its item, so
    store.hands names that one and it is reported the same way.

    The same item and task open in more than one record is one row asked for again by
    each run of the item, and it is cleared in one go when every copy is the same row
    apart from precondition, since and reasked and its structured check passes, through
    _clear_group and run_record.release_hands_all, with one cleared line naming how many
    records it closed and each copy counted as cleared (jebskills issue 26). Any other
    such group is refused with a line and never aged, because the writers choose which
    file to touch by their own rule and the row in hand may not be the entry they would
    write, so ageing it could drop an entry that was never re-asked; /desk done releases
    those, together through release_hands_all when they are one row and otherwise one at
    a time.

    A key that no record in the store carries gets a no record line and is counted as
    unmatched rather than as an error, so a mistyped key reads as such instead of as a
    concern with nothing open. So does a key that strips to nothing, such as "#" or
    "AB#", named as it was given, since dropping it quietly would hide the mistake.

    Every writer is handed the whole row the pass read as its expect guard, every field
    of _GUARD_FIELDS: where, blocks, check, precondition, since and reasked. The writers
    pick their entry by item and task alone, so a /work session adding the same task
    while the pass runs could otherwise put a clear, a re-ask or a drop decided for one
    entry onto another; with the guard the writer refuses unless the entry it found is
    the one judged, field for field, and the pass prints could not write.

    The writers are given today as the date to stamp, so done_on and reasked carry the
    date the pass ran as rather than the clock's. With write True any today that is not
    the clock's date is refused before anything is read: a later one would re-ask and
    drop rows opened yesterday against a mistyped year, and an earlier one would stamp a
    back-dated reasked that moves the drop date forward. Only a dry run may look at
    another date. A writer that raises becomes a could not write line and the pass
    carries on. With write False no writer is called
    and each line that would have written says so, so a replay against the real store
    changes nothing; probes still run, since they only read. Returns the lines and the
    counts of cleared, reasked, dropped, errors and unmatched.
    """
    wanted, blank = _split_keys(keys)
    on = _today(today)
    clock = _clock_today()
    if write and on != clock:
        raise ValueError("today %s is not the clock's date %s, and a pass that writes "
                         "ages rows only against the clock; use --dry-run to look at "
                         "another date; nothing was read" % (on.isoformat(),
                                                            clock.isoformat()))
    result = {"lines": [], "cleared": 0, "reasked": 0, "dropped": 0, "errors": 0,
              "unmatched": 0}
    for key in blank:
        result["lines"].append("no record for %r" % (key,))
        result["unmatched"] += 1
    if not wanted:
        return result
    import store
    run_record = _run_record()
    records = store.all_records()
    torn = [rec[store.UNREADABLE] for rec in records
            if isinstance(rec, dict) and store.UNREADABLE in rec]
    known = {str(rec.get("item")).strip().lower() for rec in records
             if isinstance(rec, dict) and rec.get("item") is not None}
    unmatched = sorted(key for key in wanted if key.lower() not in known)
    rows = store.hands(wanted)

    seen = {}
    for row in rows:
        if isinstance(row, dict) and store.UNREADABLE not in row:
            pair = (str(row.get("item")).strip(), row.get("task"))
            seen[pair] = seen.get(pair, 0) + 1

    prefix = "" if write else "would have "

    def say(line, kind=None):
        result["lines"].append(line)
        if kind:
            result[kind] += 1

    def attempt(label, writer, *args, **kwargs):
        if not write:
            return {}
        try:
            return writer(*args, **kwargs)
        except (ValueError, RuntimeError, OSError) as exc:
            say("could not write %s (%s)" % (label, exc), "errors")
            return None

    for name in torn:
        say("could not read %s" % (name,), "errors")
    for key in unmatched:
        say("no record for %s" % (key,), "unmatched")

    for row in rows:
        if not isinstance(row, dict) or store.UNREADABLE in row:
            name = row.get(store.UNREADABLE) if isinstance(row, dict) else row
            say("could not read %s" % (name,), "errors")
            continue
        item, task = row.get("item"), row.get("task")
        label = "%s: %s" % (_label(item), task)
        if not item or not isinstance(task, str) or not task:
            say("could not check %s (the row names no item or no task)" % (label,),
                "errors")
            continue
        copies = seen.get((str(item).strip(), task), 0)
        if copies > 1:
            seen[(str(item).strip(), task)] = 0
            group = [other for other in rows
                     if isinstance(other, dict) and store.UNREADABLE not in other
                     and str(other.get("item")).strip() == str(item).strip()
                     and other.get("task") == task]
            handled, cleared = _clear_group(group, label, on, run_record, attempt, say,
                                            prefix)
            result["cleared"] += cleared
            if handled:
                continue
            say("could not check %s (open in %d records, so a write could land on the "
                "wrong one; release it by name)" % (label, copies), "errors")
            continue
        if copies == 0:
            continue

        if isinstance(row.get("check"), dict):
            status, detail = run_check(row["check"])
            if status == "pass":
                done = attempt(label, run_record.release_hands, item, task, how="check",
                               note="check passed on %s: %s" % (on.isoformat(), detail),
                               on=on.isoformat(), expect=_read_fields(row))
                if done is not None:
                    if not done.get("already_done"):
                        say("%scleared %s" % (prefix, label), "cleared")
                    continue
            elif status == "error":
                say("could not check %s (%s)" % (label, detail), "errors")

        since = _as_date(row.get("since"))
        if since is None:
            continue
        reasked_raw = row.get("reasked")
        if reasked_raw in (None, ""):
            days = (on - since).days
            if days >= REASK_AFTER_DAYS:
                done = attempt(label, run_record.reask_hands, item, task, on=on.isoformat(),
                               expect=_read_fields(row))
                if done is not None and not done.get("already_reasked"):
                    say("%sre-asked %s, open %d days" % (prefix, label, days), "reasked")
            continue
        reasked = _as_date(reasked_raw)
        if reasked is None or _blocks(row):
            continue
        waited = (on - reasked).days
        if waited >= DROP_AFTER_DAYS:
            note = ("dropped on %s: open since %s, re-asked on %s and still open %d days "
                    "later" % (on.isoformat(), since.isoformat(), reasked.isoformat(),
                               waited))
            done = attempt(label, run_record.release_hands, item, task, how="dropped",
                           note=note, on=on.isoformat(),
                           expect=_read_fields(row))
            if done is not None and not done.get("already_done"):
                say("%sdropped %s" % (prefix, label), "dropped")
    return result


def decision_rows(rows, today=None):
    """The DECISIONS rows for hands rows that have been re-asked, one each.

    Pure: it reads the rows store.hands returned and writes nothing. A row carrying
    reasked becomes a keep or drop question dated the day it was re-asked, with a note
    naming the day it drops, so the question sits in DECISIONS from the re-ask until the
    row is released by name or dropped. The stamp is written once by reask_hands and
    never again, so the row's age on the screen runs from that one date.

    A blocking row is never dropped, so its note is BLOCKING_NOTE and names no date: it
    holds UAT and stays until it is released by name. A row counts as blocking unless
    its blocks is a real False, the same test check() uses.

    Unreadable rows and rows with no reasked are skipped. A reasked that will not read
    as a date still makes a row, because the question is real, and so does a row whose
    since will not read. Either way the note says the row will not drop on its own,
    because check() skips the ageing of any row it cannot date at both ends, and a note
    promising a drop date it never acts on would be a false promise on the screen. today
    is accepted to match check() and does not change the rows.
    """
    _today(today)
    out = []
    for row in rows or []:
        if not isinstance(row, dict) or "unreadable" in row:
            continue
        reasked_raw = row.get("reasked")
        if reasked_raw in (None, ""):
            continue
        reasked = _as_date(reasked_raw)
        if _blocks(row):
            note = BLOCKING_NOTE
        elif reasked is None:
            note = "re-asked on a date that does not read, so it will not drop on its own"
        elif _as_date(row.get("since")) is None:
            note = ("open since a date that does not read, so it will not drop on its "
                    "own")
        else:
            note = "drops on %s" % (
                (reasked + dt.timedelta(days=DROP_AFTER_DAYS)).isoformat(),)
        out.append({"what": "%s keep or drop: %s" % (_label(row.get("item")), row.get("task")),
                    "dated": reasked_raw, "note": note})
    return out


def main(argv=None):
    """--probe for the child, or check --keys k1,k2 [--dry-run] [--today YYYY-MM-DD].

    check prints each line and then one summary line and exits 0. When check refuses
    outright, such as a --today other than the clock's date without --dry-run or a
    --today that does not read as a date, prints why on stderr and exits 2, having read
    nothing. It writes the real store only when WORK_STATE_REAL=1 is in the environment,
    which run_record enforces; this module never sets it.
    """
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--probe"]:
        return _probe_main()
    parser = argparse.ArgumentParser(prog="hands_check.py")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("check", help="check a concern's open hands rows")
    run.add_argument("--keys", required=True,
                     help="the concern's open thread keys, comma separated")
    run.add_argument("--dry-run", action="store_true",
                     help="write nothing and say what would have been written")
    run.add_argument("--today", default=None, help="the date to age rows against")
    args = parser.parse_args(argv)
    keys = [key.strip() for key in args.keys.split(",") if key.strip()]
    try:
        result = check(keys, today=args.today, write=not args.dry_run)
    except ValueError as exc:
        print("hands check refused: %s" % (exc,), file=sys.stderr)
        return 2
    for line in result["lines"]:
        print(line)
    print("hands check: %d cleared, %d re-asked, %d dropped, %d could not be checked, "
          "%d with no record"
          % (result["cleared"], result["reasked"], result["dropped"], result["errors"],
             result["unmatched"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
