r"""What state each work item is in, from the two feeds that already know.

reconcile() is the authority and board() is only enrichment, and the reason is the WIQL
each one runs. reconcile.py queries with no project filter at all, so it sees every
project the account is assigned in. The board feed is scoped to the area path
"Axis Code\Platform Engineering". Measured 2026-09-09 against both live feeds: reconcile
returned 121 assigned open items, of which 112 were Axis Code, 9 were Business
Intelligence and 1 was the legacy Platform Engineering project, while all 778 open and
1,998 closed rows in the board resolved to Axis Code and Business Intelligence never
appeared once. Twelve of the 121 could not be resolved by the board at all: the nine
Business Intelligence bugs left behind by the 2026-07-25 project move, the one legacy
Platform Engineering item, and two Axis Code items raised after the board's 08:40 build,
which is the second reason for the gap and not one the area path explains. So an item
the board cannot resolve keeps a blank epic and stays on the list. Dropping it would
have hidden ten percent of the open work, and every one of the nine bugs is a Resolved
item waiting on somebody to close it.

Both feeds emit the work item id as an int. seen.py keys its cut point by the item
number as a string and raises on anything else, so board() keys and items() rows carry
the id as a string, and the join between the two feeds is made on that same string.

Nothing here writes. This module shells one command and reads one file, so there is no
temp file, no lock and no atomicity anywhere in it. Running reconcile.py with --emit
json alone is read-only too: it writes its receipt and appends to the activity log only
under --write, which this never passes.

BOARD_JSON and RECONCILE_PY are module level paths, each derived from this file's own
location with no shared parent name between them. That is deliberate. seen.py records
what happens when one rebindable root feeds two derived paths: rebinding the root moved
one and left the other pointing at the live tree. Here a test rebinds exactly the path
it means to redirect and nothing else moves with it.

Four things degrade rather than raise, and each one is a state the desk will really
meet. A board file that is not there at all is the ordinary state of a machine where the
scheduled task has never run, so it enriches nothing. A board row carrying e = null or
sp = null is the ordinary case rather than the corrupt one, being 1,446 and 660 of the
2,776 rows respectively, so it reads as blank. ado.available = False is reconcile
reporting its own degradation, usually az not being logged in; that comes back as a
single row on the UNAVAILABLE key naming the reason, because an empty list would read on
the screen as no work rather than as no answer.

The fourth is a board feed that cannot be read at all, and an earlier version of this
module had it wrong. It said a torn board file is a fault rather than a state, on the
grounds that the build writes the file whole. The build does no such thing:
build_board.py line 592 opens the 841 KB destination with a plain open(OUT_FILE, "w"),
truncating it and then writing, with no temp file and no replace. A desk opening during
the 08:40 or 12:30 refresh therefore reads a half written file, and letting that raise
out of items() lost all 122 work items to a failure in the half that only decorates
them, including the thirteen the board was never going to enrich. So items() carries on
with reconcile's rows and every epic blank, and puts one row on the UNAVAILABLE key
naming what the board did, because enrichment that quietly evaporates looks exactly like
a morning where nothing has an epic. board() itself still raises for a caller asking it
directly, since that is how the fault gets named at all.

Everything else raises with the thing named in the message. Output from reconcile.py
with no JSON object in it means the authority did not answer, and returning nothing
there would empty the desk while looking like a quiet morning. A payload or a board file
that carries none of the lists it is supposed to carry is refused for the same reason: a
renamed, null or missing bucket would otherwise come back as an empty screen, which is
the one answer neither feed is ever entitled to give by accident.
"""

import json
import subprocess
import sys
from pathlib import Path

# The board feed, written by _Tooling/board/build_board.py under the scheduled refresh
# at 08:40 and 12:30 Monday to Friday. Gitignored, so it is absent in a fresh clone.
BOARD_JSON = Path(__file__).resolve().parent.parent / "board" / "out" / "board_data.json"

# The reconcile script, run as a subprocess because it is a command line tool with a
# main() that parses argv, not a library with a function to call.
RECONCILE_PY = (Path(__file__).resolve().parent.parent.parent
                / "_Journal" / "scripts" / "reconcile.py")

# The key a row carries in place of something the desk could not read: the work items
# when reconcile could not fetch them, and the enrichment when the board could not be
# read. A row on this key carries none of the five real reconcile fields, so a consumer
# tests for this key before reading id, title, state, project or sprint off any row.
UNAVAILABLE = "unavailable"

# reconcile.ado_pull's four buckets, in the order it fills them. An item can be in two
# of them at once, and the order decides which copy is kept.
BUCKETS = ("sprint_items", "stragglers", "resolved", "backlog")

# What every board field and every id reads as when there is nothing behind it.
BLANK = ""

# The ceiling on the one subprocess this module runs, matching impact.TIMEOUT_SECONDS so
# the desk has one bound rather than two. reconcile shells out to az, and an az call that
# never answers, which is what a stale DevOps token and a lost network both look like
# from here, held the morning open with nothing to interrupt it.
TIMEOUT_SECONDS = 300


def _run(cmd):
    """One subprocess, its stdout as text, or a RuntimeError naming what it said.

    The seam every test stubs, so nothing in the suite waits on an az round trip. It is
    also the only place a non-zero exit is turned into an error: reconcile.py exits 0
    for every degradation it can describe in its own payload, so a non-zero exit is the
    interpreter failing to run it rather than the feed having nothing to say.

    A run that outlasts TIMEOUT_SECONDS is killed by subprocess.run before the exception
    leaves it, and comes back as the same RuntimeError a non-zero exit does, naming the
    bound. So a hung az joins the failure path that already exists rather than opening a
    new one: it reaches items() as a raised error, the morning open stops there with the
    reason named, and the skill treats it as a reconcile failure, which means the work
    item state is unknown this morning rather than empty. That distinction is the whole
    point of failing loudly here, because an empty item set reports every open item as
    departed today and every one of them as new again tomorrow.
    """
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise RuntimeError(
            "%s did not finish inside %ds and was killed; the work item feed has no "
            "fallback, so this is the authority not answering rather than there being "
            "no work" % (" ".join(str(part) for part in cmd), TIMEOUT_SECONDS))
    if proc.returncode != 0:
        raise RuntimeError(
            "%s exited %d; stderr was %r"
            % (" ".join(str(part) for part in cmd), proc.returncode,
               (proc.stderr or "").strip()[:400]))
    return proc.stdout or ""


def reconcile():
    """The whole reconcile payload, parsed.

    The command is the interpreter running this process rather than the py launcher the
    brief spells, which is the same binary here and stays the same binary inside a
    virtual environment where py would pick a different one.

    Parsing starts at the first brace and uses raw_decode from there, because the script
    can print ahead of its payload and its own main() prints a trailing newline after it.
    Slicing to the first brace alone would still be at the mercy of anything printed
    after, and json.loads on the whole of stdout is at the mercy of both.
    """
    out = _run([sys.executable, "-X", "utf8", str(RECONCILE_PY), "--emit", "json"])
    start = out.find("{")
    if start < 0:
        raise ValueError(
            "%s emitted no JSON object; what came back was %r. The work item feed has "
            "no fallback, so answering with nothing would empty the desk rather than "
            "report that the authority did not answer"
            % (RECONCILE_PY.name, out.strip()[:400]))
    try:
        payload, _ = json.JSONDecoder().raw_decode(out[start:])
    except ValueError as exc:
        raise ValueError("%s emitted text that is not JSON from its first brace on: %s"
                         % (RECONCILE_PY.name, exc))
    if not isinstance(payload, dict):
        raise ValueError("%s emitted a %s rather than the object it documents"
                         % (RECONCILE_PY.name, type(payload).__name__))
    return payload


def _rows(holder, key, source):
    """One named list of item rows out of either feed, checked, or a ValueError.

    Shared by both feeds because both are a JSON object holding lists of item rows, and
    a wrong shape has to be named against the feed it came from rather than against
    whichever one happens to be spelled in the message.

    One absent list reads as empty, because neither feed writes every list every time: a
    board built before anything closed carries no closed rows to speak of, and reconcile
    leaves a bucket out when nothing falls in it. What is not tolerated is every list
    being absent at once, and _some_list is where that is refused. This function used to
    justify the tolerance by what a hand trimmed test file needs, which was a test shape
    deciding what production would accept.
    """
    rows = holder.get(key, [])
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise ValueError("%s carries %s as a %s rather than a list"
                         % (source, key, type(rows).__name__))
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("%s carries a %s in %s where a row should be"
                             % (source, type(row).__name__, key))
    return rows


def _some_list(holder, keys, source, what):
    """Raise unless at least one of keys is present on holder as a list.

    The line between a feed with nothing in it and a feed that answered with something
    else entirely. Empty lists are a real answer: a morning with no assigned work is four
    empty buckets, and that comes back as no rows. A renamed key, a null in place of a
    list, or none of the keys at all is not an answer, and reading it as no rows puts an
    empty screen in front of a person who would take it for a clear desk.
    """
    if any(isinstance(holder.get(key), list) for key in keys):
        return
    raise ValueError(
        "%s carries none of %s as a list, so there are no %s in it to read. An empty "
        "screen and a feed that answered with something else read the same on the way "
        "out, so this is refused rather than returned as nothing"
        % (source, ", ".join(keys), what))


def _text(value):
    """A board field as text, with null and the empty string reading the same.

    e arrives as an int work item id or as null, sp as a name or null, ch and cd as ISO
    timestamps. Every one of them is going onto a screen next to a reconcile field, so
    they are normalised to text here rather than at each place that prints one.
    """
    if value is None:
        return BLANK
    return str(value)


def board():
    """Item number to its epic, sprint and last changed date, all as text.

    Keyed by the id as a string. The closed list is read before the open one so that the
    open row wins for an id in both, which 49 ids were on 2026-09-09. The open row is the
    right one to keep: it carries System.ChangedDate, while the closed row carries only
    the date the item was closed, and for AB#82713 those were 2026-08-18 and 2022-12-13.

    changed falls back to the closed date for a row that is only in the closed list,
    because the board records no ChangedDate for a closed item at all and the alternative
    is a blank changed for all 1,998 of them.

    An absent file returns an empty map: the file is gitignored and written by a
    scheduled task, so a machine that has never run that task is an ordinary machine and
    the desk has to open on it. A file that is there but will not parse raises, naming
    itself, because the build writes it whole and a torn one is a fault to go and look at.
    """
    try:
        raw = BOARD_JSON.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise ValueError("%s could not be read: %s" % (BOARD_JSON, exc))
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise ValueError("%s does not parse as JSON: %s" % (BOARD_JSON.name, exc))
    if not isinstance(parsed, dict):
        raise ValueError("%s holds a %s rather than the object build_board writes"
                         % (BOARD_JSON.name, type(parsed).__name__))
    _some_list(parsed, ("items", "closed"), BOARD_JSON.name, "work item rows")
    found = {}
    for key, changed_key in (("closed", "cd"), ("items", "ch")):
        for row in _rows(parsed, key, BOARD_JSON.name):
            ident = _text(row.get("id")).strip()
            if not ident:
                continue
            found[ident] = {"epic": _text(row.get("e")),
                            "sprint": _text(row.get("sp")),
                            "changed": _text(row.get(changed_key))}
    return found


def items():
    """Every assigned open work item, one row each, enriched where the board can.

    Reconcile decides the list and every field it carries. The board only adds epic and
    changed, and fills sprint when reconcile has none, which on 2026-09-09 was none of
    the 122 rows. Reconcile reads System.IterationPath at query time and the board read
    it at 08:40, so where the two disagree the fresher one is already in hand.

    A board that cannot be read costs the enrichment and nothing else. Reconcile is the
    authority and the board only decorates it, so a torn board file leaves every row here
    with a blank epic and a blank changed date and adds one row on the UNAVAILABLE key
    saying so, rather than taking all 122 items down with it. The board file is rewritten
    in place twice a day with no temp file, so that is a state and not a rarity.

    One row per item. AB#94439 sat in both sprint_items and resolved on 2026-09-09, and
    reconcile's own total of 121 against 122 bucket rows counts it once, so the first
    bucket to carry an id keeps it. A row with no id at all is kept rather than deduped
    away, since it cannot be matched to anything and vanishing is the one outcome worse
    than showing up incomplete.
    """
    payload = reconcile()
    ado = payload.get("ado")
    if not isinstance(ado, dict):
        raise ValueError(
            "the reconcile payload carries no ado section; work item state has no other "
            "source, so there is nothing to fall back to")
    if not ado.get("available"):
        return [{UNAVAILABLE: str(ado.get("reason") or "reconcile gave no reason")}]
    _some_list(ado, BUCKETS, "the reconcile payload", "work item buckets")
    rows = []
    try:
        enrichment = board()
    except (ValueError, OSError) as exc:
        enrichment = {}
        rows.append({UNAVAILABLE: "the board feed could not be read, so every epic and "
                                  "changed date below is blank: %s" % (exc,)})
    listed = set()
    for bucket in BUCKETS:
        for row in _rows(ado, bucket, "the reconcile payload"):
            ident = _text(row.get("id")).strip()
            if ident and ident in listed:
                continue
            if ident:
                listed.add(ident)
            extra = enrichment.get(ident, {})
            merged = dict(row)
            merged["id"] = ident
            merged["epic"] = extra.get("epic", BLANK)
            merged["changed"] = extra.get("changed", BLANK)
            merged["sprint"] = row.get("sprint") or extra.get("sprint", BLANK)
            rows.append(merged)
    return rows
