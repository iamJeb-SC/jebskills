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

A node is marked closed only by a reply that says closed for it, or by a canvas listing
that no longer shows it. A refusal, a denied dialog or a timeout leaves the node recorded
open, and the sweep at /desk close tries it again against a fresh listing.

The handoff after the close names /journal and /wrapup, which this machine installs as
command files rather than skills, so a check for a skill alone skipped both. installed()
looks in both places, under the home siteconfig names.
"""

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

import desksite
import store
import threads

SHIM = desksite.SHIM
STATIONS_FILE = "stations.json"
HANDOFF = ("journal", "wrapup")
FINISHED_STATES = ("REPORTED SUCCESS", "REPORTED FAILURE")

# Each reply line may sit anywhere in the reply, since a request id line on stderr can come
# first, and a reply nodeterm replays for a repeated request id starts with "replayed:".
_OPENED = re.compile(r"^(?:replayed:\s*)?opened (\d+) claude session\(s\): (\S+)\s*$", re.M)
_SHOWN = re.compile(r"^(?:replayed:\s*)?showing web (\S+)\s*$", re.M)
_CLOSED = re.compile(r"^closed (\S+)\s*$", re.M)
_NODE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_ROW = re.compile(r"^[^A-Za-z0-9]*([A-Za-z0-9][A-Za-z0-9_-]*)\s+\[[^\]]*\]\s*(.*)$")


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
    return _node(match.group(2))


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
    text = threads.read_text_tolerant(path, default="")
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


def _has_archived_run(key):
    return any(store._in_keys(rec, [key]) for rec in store._records(store.FINISHED_DIR))


def thread_close_line(key):
    """The close line for the newest open station on a thread whose run has finished.

    None when the thread has no recorded node, when the machine has no canvas, or when the
    thread's run record is still live, because a station with a live record may still be
    building and closing it would kill the build.
    """
    nodes = open_nodes(key)
    if not nodes or not SHIM or _has_live_run(key):
        return None
    return close_line(nodes[-1])


def sweep(keys, listing, at=None):
    """The close lines /desk close runs for every finished station still recorded open.

    A recorded node the listing no longer shows was closed some other way, and is marked
    gone rather than put on a line nodeterm would refuse. A station is finished when its row
    reads REPORTED SUCCESS or REPORTED FAILURE, its thread has no live run record and its
    run is in the archive. Anything else stays open. Returns a list of {"key", "node",
    "line"}, one id per line, and nothing at all with no canvas.
    """
    if not SHIM:
        return []
    rows = listing_rows(listing)
    out = []
    for key in keys:
        path = _stations_path(key)
        nodes = open_nodes(key)
        gone = [node for node in nodes if node not in rows]
        _mark(path, gone, "gone", at)
        live = [node for node in nodes if node in rows]
        if not live or _has_live_run(key) or not _has_archived_run(key):
            continue
        for node in live:
            if any(state in rows[node] for state in FINISHED_STATES):
                out.append({"key": key, "node": node, "line": close_line(node)})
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
    return Path(path).read_text(encoding="utf-8", errors="replace")


def main(argv=None):
    """record, close-line, closed, sweep, shown, page-close, page-closed and handoff."""
    parser = argparse.ArgumentParser(prog="closeout.py")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("record", "closed"):
        p = sub.add_parser(name)
        p.add_argument("key")
        p.add_argument("reply")
    sub.add_parser("close-line").add_argument("key")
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
        print(thread_close_line(args.key) or "")
    elif args.command == "closed":
        for node in closed(args.key, _read(args.reply)):
            ended = _ended(node)
            print("%s closed%s" % (node, "" if ended else ", no session ended line in the host log yet"))
    elif args.command == "sweep":
        keys = [k.strip() for k in args.keys.split(",") if k.strip()]
        for row in sweep(keys, _read(args.listing)):
            print(row["line"])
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


def _ended(node, log=None):
    """True when the host log carries the session ended line for a node."""
    import strays

    try:
        lines = strays.read_log(log)
    except OSError:
        return False
    needle = "session ended name=nt-%s" % node
    return any(needle in line for line in lines)


if __name__ == "__main__":
    sys.exit(main())
