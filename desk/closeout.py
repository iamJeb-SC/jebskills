r"""What the desk closes once work comes back, and what it hands off to after the close.

A finished station does not exit. It waits at its prompt until its node is closed, so the
desk closes it, and the only thing that ties a node to a thread is the reply the shim gave
when the station opened. That reply used to sit in the scratchpad as a text file and
nothing read it back, so the close was prose the desk had to remember. This module keeps
the node id under the thread instead, in stations.json in the thread's prompt folder,
which threads.adopt moves with the thread, and builds the close line from it.

Like dispatch, nothing here runs the shim. Every function returns a line or reads a reply
the desk already has, and the desk runs the line with its Bash tool. The replies are
parsed by their measured shapes, read off saved replies and session logs on 2026-12-10:

    opened 1 claude session(s): term-mxf2hm0c-233b9a66
    showing web web-mxf2p6rc-44f222b5
    closed term-mxf3tuuz-d54cc7ca

One id goes on each close line. nodeterm refuses a whole close and closes nothing when one
id on it is no longer on the canvas, so a list of ten with one stale id would leave nine
stations open. One id per call costs Jon one dialog per station and never that.

A node is marked closed only by a reply that says closed for it, or as gone when a canvas
listing no longer shows it and the host log carries its session ended line. A refusal, a
denied dialog or a timeout leaves the node recorded open, and the sweep at /desk close
tries it again against a fresh listing. Nothing is closed until the listing row reports an
outcome and the run is archived after the station opened.

The handoff after the close names /journal and /wrapup, which this machine installs as
command files rather than skills, so a check for a skill alone skipped both. installed()
looks in both places, under the home siteconfig names.
"""

import argparse
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

import desksite
import store
import threads

SHIM = desksite.SHIM
STATIONS_FILE = "stations.json"
HANDOFF = ("journal", "wrapup")
ENDED_WAIT = 3.0

# Each reply line may sit anywhere in the reply, since a request id line on stderr can come
# first, and a reply nodeterm replays for a repeated request id starts with "replayed:". An
# open into a group names the project and puts the id in brackets:
#     opened 1 claude session(s) in "Website" (term-mwatl3j0-cd8a5257)
_OPENED = re.compile(
    r'^(?:replayed:\s*)?opened (\d+) claude session\(s\)'
    r'(?:: (\S+)| in "[^"\r\n]*" \((\S+)\))\s*$', re.M)
_SHOWN = re.compile(r"^(?:replayed:\s*)?showing web (\S+)\s*$", re.M)
_CLOSED = re.compile(r"^closed (\S+)\s*$", re.M)
_NODE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_ROW = re.compile(r"^[^A-Za-z0-9]*([A-Za-z0-9][A-Za-z0-9_-]*)\s+\[[^\]]*\]\s*(.*)$")
# A row's text after the kind is "<title> \u2014 <STATE> \u2014 REPORTED SUCCESS (<note>)",
# measured on 2026-12-10. The report has to be the field after the state field, so a title or
# a note that merely says REPORTED SUCCESS does not count.
_REPORTED = re.compile(
    "^.*? \u2014 [A-Z][A-Z ]*[A-Z] \u2014 REPORTED (?:SUCCESS|FAILURE)(?: \\(.*\\))?\\s*$")


def _node(value):
    """The id when it is a nodeterm node id, else None."""
    return value if isinstance(value, str) and _NODE_ID.fullmatch(value) else None


def parse_opened(reply):
    """The one station node an open-claude reply names, or None.

    The desk opens one station per line, so a reply naming more than one session, or none,
    is not a reply this module can tie to one thread and gives None.
    """
    match = _OPENED.search(reply or "")
    if not match or match.group(1) != "1":
        return None
    return _node(match.group(2) or match.group(3))


def parse_shown(reply):
    """The web node a show-web reply names, or None."""
    match = _SHOWN.search(reply or "")
    return _node(match.group(1)) if match else None


def parse_closed(reply):
    """The set of node ids a close reply says it closed."""
    return {m.group(1) for m in _CLOSED.finditer(reply or "") if _node(m.group(1))}


def listing_rows(listing):
    """{node id: the rest of its row} from the shim's list output.

    The desk is itself a node on the canvas, so a real listing always has a row. An empty
    one is a list call that failed rather than an empty canvas, and reading it as one would
    mark every recorded station gone, so it raises.
    """
    rows = {}
    for line in (listing or "").splitlines():
        match = _ROW.match(line)
        if match:
            rows[match.group(1)] = match.group(2)
    if not rows:
        raise ValueError(
            "the canvas listing has no node rows, and the desk is a node itself, so the "
            "list call failed; run it again rather than reading this as an empty canvas")
    return rows


def reported(row):
    """True when a listing row's status fields say the station reported an outcome."""
    return bool(_REPORTED.match(row or ""))


def close_line(node):
    """sh on the shim closing exactly one node, or None on a machine with no canvas."""
    if not _node(node):
        raise ValueError("%r is not a nodeterm node id" % (node,))
    if not SHIM:
        return None
    return 'sh "%s" close --node %s' % (SHIM, node)


def _now(at):
    return (at or dt.datetime.now()).isoformat(timespec="seconds")


def _load(path):
    text = threads.read_text_tolerant(path, default="").lstrip("\ufeff")
    if not text.strip():
        return []
    try:
        data = json.loads(text)
    except ValueError:
        raise ValueError("%s is not JSON; fix or remove it by hand" % (path,))
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise ValueError("%s is not a list of station rows; fix or remove it by hand" % (path,))
    return data


def _save(path, rows):
    threads.write_text_atomic(path, json.dumps(rows, indent=2) + "\n")


def _stations_path(key):
    return threads.prompt_folder(key) / STATIONS_FILE


def stations(key):
    """Every station recorded on a thread, oldest first, closed ones included."""
    return _load(_stations_path(key))


def open_nodes(key):
    """The node ids recorded on a thread and not yet closed, oldest first."""
    return [row["node"] for row in stations(key) if not row.get("closed") and _node(row.get("node"))]


def record(key, reply, at=None):
    """Keep the node id an open-claude reply names against the thread, and return it.

    Returns None and writes nothing when the reply names no single node, which is the case
    for a reply that never arrived. Recording the same node twice, as a retried line that
    nodeterm answers with its first reply does, keeps one row.
    """
    node = parse_opened(reply)
    if node is None:
        return None
    path = _stations_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    with threads.locked(path):
        rows = _load(path)
        if not any(row.get("node") == node for row in rows):
            rows.append({"node": node, "opened": _now(at), "closed": None})
            _save(path, rows)
    return node


def _mark(path, nodes, how, at):
    """Stamp the named open rows in one stations file closed, and return those ids."""
    if not nodes or not path.is_file():
        return []
    marked = []
    with threads.locked(path):
        rows = _load(path)
        for row in rows:
            if row.get("node") in nodes and not row.get("closed"):
                row["closed"] = _now(at)
                row["how"] = how
                marked.append(row["node"])
        if marked:
            _save(path, rows)
    return marked


def closed(key, reply, at=None):
    """Mark closed each station of the thread that a close reply says closed."""
    return _mark(_stations_path(key), parse_closed(reply), "closed", at)


def _has_live_run(key):
    return any(store._in_keys(rec, [key]) for rec in store._records(store.RUNS_DIR))


def _archived_since(key, opened):
    """True when a run on this key was archived at or after the station opened.

    An archive from an earlier attempt on the same thread says nothing about the station
    opened after it, so the archive has to be newer than the station's own row.
    """
    try:
        since = dt.datetime.fromisoformat(opened)
    except (TypeError, ValueError):
        return False
    for path in store._record_files(store.FINISHED_DIR):
        if not store._in_keys(store._read(path), [key]):
            continue
        landed = store._landed(path)
        if landed is not None and landed >= since:
            return True
    return False


def _finished(key, row, rows):
    """A station is finished when its listing row reports an outcome, its thread has no
    live run record, and a run on its thread was archived after it opened."""
    node = row.get("node")
    return (node in rows and reported(rows[node]) and not _has_live_run(key)
            and _archived_since(key, row.get("opened")))


def _open_rows(key):
    return [row for row in stations(key) if not row.get("closed") and _node(row.get("node"))]


def thread_close_line(key, listing):
    """The close line for the newest open station on a thread, once that station finished.

    None when the thread has no recorded node, when the machine has no canvas, or when the
    station is not finished as _finished reads it, because a node whose return is not yet
    recorded stays open: a station still building dies with its node.
    """
    rows = _open_rows(key)
    if not rows or not SHIM:
        return None
    if not _finished(key, rows[-1], listing_rows(listing)):
        return None
    return close_line(rows[-1]["node"])


def sweep(keys, listing, at=None, log=None):
    """The close lines /desk close runs for every finished station still recorded open.

    A recorded node is marked gone only when the listing no longer shows it and the host log
    carries its session ended line, because a listing can be partial and absence alone
    proves nothing. Anything not finished as _finished reads it stays open. A key whose
    stations file cannot be read is skipped with a warning and the others carry on. Returns
    a list of {"key", "node", "line"} or {"key", "warning"}, one id per line, and nothing at
    all with no canvas.
    """
    if not SHIM:
        return []
    rows = listing_rows(listing)
    log_lines = _log_lines(log)
    out = []
    for key in keys:
        try:
            recorded = _open_rows(key)
        except ValueError as exc:
            out.append({"key": key, "warning": str(exc)})
            continue
        gone = [r["node"] for r in recorded
                if r["node"] not in rows and _ended_in(r["node"], log_lines)]
        _mark(_stations_path(key), gone, "gone", at)
        for row in recorded:
            if _finished(key, row, rows):
                out.append({"key": key, "node": row["node"], "line": close_line(row["node"])})
    return out


def installed(name):
    """"skill" or "command" for how a slash command is installed, or None for neither."""
    site = desksite.siteconfig
    if (site.skills_dir() / name / "SKILL.md").is_file():
        return "skill"
    if (site.claude_dir() / "commands" / ("%s.md" % name)).is_file():
        return "command"
    return None


def handoff_lines():
    """One line per handoff step, in order: run it, or skip it and say why."""
    lines = []
    for name in HANDOFF:
        kind = installed(name)
        if kind:
            lines.append("run /%s (installed as a %s)" % (name, kind))
        else:
            lines.append("skip /%s: installed as neither a skill nor a command" % name)
    return lines


def _read(path):
    try:
        return Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise ValueError("cannot read the reply file %s (%s); save the reply there first"
                         % (path, exc.strerror or exc))


def main(argv=None):
    """record, close-line, closed, sweep, shown, page-close, page-closed and handoff."""
    parser = argparse.ArgumentParser(prog="closeout.py")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("record", "closed"):
        p = sub.add_parser(name)
        p.add_argument("key")
        p.add_argument("reply")
    p = sub.add_parser("close-line")
    p.add_argument("key")
    p.add_argument("--listing", required=True)
    p = sub.add_parser("sweep")
    p.add_argument("--keys", required=True)
    p.add_argument("--listing", required=True)
    p = sub.add_parser("shown")
    p.add_argument("page")
    p.add_argument("reply")
    sub.add_parser("page-close").add_argument("item")
    p = sub.add_parser("page-closed")
    p.add_argument("item")
    p.add_argument("reply")
    sub.add_parser("handoff")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except (ValueError, RuntimeError) as exc:
        print("closeout refused: %s" % (exc,), file=sys.stderr)
        return 2


def _run(args):
    import approval

    if args.command == "record":
        node = record(args.key, _read(args.reply))
        print(node or "no single node id in the reply; nothing recorded")
    elif args.command == "close-line":
        print(thread_close_line(args.key, _read(args.listing)) or "")
    elif args.command == "closed":
        for node in closed(args.key, _read(args.reply)):
            ended = _ended(node)
            print("%s closed%s" % (node, "" if ended else ", no session ended line in the host log yet"))
    elif args.command == "sweep":
        keys = [k.strip() for k in args.keys.split(",") if k.strip()]
        for row in sweep(keys, _read(args.listing)):
            if "warning" in row:
                print("skipped %s: %s" % (row["key"], row["warning"]), file=sys.stderr)
            else:
                print("%s\t%s" % (row["key"], row["line"]))
    elif args.command == "shown":
        node = approval.record_shown(args.page, _read(args.reply))
        print(node or "no web node id in the reply; nothing recorded")
    elif args.command == "page-close":
        for line in approval.close_lines(args.item):
            print(line)
    elif args.command == "page-closed":
        for node in approval.mark_closed(args.item, _read(args.reply)):
            print("%s closed" % node)
    else:
        for line in handoff_lines():
            print(line)
    return 0


def _log_lines(log=None):
    """The host log's lines, or an empty list when it cannot be read."""
    import strays

    try:
        return strays.read_log(log)
    except OSError:
        return []


def _ended_in(node, lines):
    needle = "session ended name=nt-%s" % node
    return any(needle in line for line in lines)


def _ended(node, log=None, wait=ENDED_WAIT):
    """True when the host log carries the session ended line for a node.

    The line lands up to about two seconds after a close, so the log is read again every
    quarter second until it shows up or wait seconds have passed.
    """
    deadline = time.monotonic() + wait
    while True:
        if _ended_in(node, _log_lines(log)):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)


if __name__ == "__main__":
    sys.exit(main())
