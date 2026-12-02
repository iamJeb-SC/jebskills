"""The status block the desk prints at resume and appends at close.

This module is pure. It takes one model dict and returns a string. It reads no file,
runs no command, imports no sibling for data and never asks the clock what day it is, so
the whole block is testable without a run store behind it. The skill assembles the model
out of threads, store and impact; this renders it. The one piece of date arithmetic it
does, turning a hands item's since into an age, measures against the model's own date
rather than against today.

The three values it has to recognise are spelled out here as UNREADABLE rather than
imported from store, because importing it would drag a filesystem walk into a renderer.
Nothing in the module enforces that, so tests/test_screen.py pins it against the module
that owns it.

Four things the block refuses to do, each of them a way a screen has broken before.

It never reads a row by index, by a bare subscript or by a bare get. store.stuck and
store.hands return a heterogeneous list, and a file that would not parse comes back as a
row carrying only the unreadable key. A section may perfectly well be handed a bare
string, which is what the swept lines are. Every field goes through _get, which answers
for a mapping and for a string alike, and a row that carries nothing real is printed as
the note it is.

It never prints an empty section as a bare clean result, and it never lets an absent
section masquerade as an empty one. A section whose key is present and empty prints its
header and one line naming what it read and found nothing. A section whose key the model
never carried says exactly that instead, because a skill part way through assembling, or
one that forgot a key, would otherwise read as a clean desk.

It distinguishes no answer from no work inside a section: a section holding nothing but
notes about unreadable records says it has no answer rather than nothing to report.

Thread age comes off the model as the age of the thread, counted from when the thread
opened, because running 7h reads identically whether the thread started this morning or
last Thursday. The renderer prints what it is handed and labels it age.

The sections are THREADS, RETURNED, STUCK, SWEPT, YOUR HANDS and DECISIONS, and on the
final block at close CHANGES as well. The stuck section has a key of its own because a
run that crashed and never reached the archive is invisible everywhere else.

A model built on a machine with no tracker carries tracker set to none, and the block
then says so on one line under the header. Nothing else moves. The line is there because
a title that is only a thread key, and a row with no delta marker, otherwise read as a
tracker that was asked and had nothing to say. A model without the key prints exactly as
it always has.
"""
import datetime as dt

# Every width in the file lives here, so widening a column is one edit rather than a
# dozen inside the renderer.
RULE_WIDTH = 74
BAR_CAP = 10

# The least space that ever sits between the two halves of the header line, so a long
# left half pushes the right half along rather than running into it.
HEADER_GAP = 3

# The delta marker column. One character, first on every row, then a single space of
# gutter before the first real column.
MARKER_WIDTH = 1
MARKER_BLANK = " "
GUTTER = " "

# What a truncated value ends with, so a cut value reads as cut rather than as a short
# one. ASCII on purpose, since these blocks land in a terminal and in a markdown file.
CUT = "..."

# What a missing value reads as in a column that is otherwise a number or a date.
NONE_SHOWN = "--"

# The key a row carries in place of anything real when a record file would not parse,
# spelled out here as store.UNREADABLE is, for the reason in the module docstring.
UNREADABLE = "unreadable"

# What a section says when every row it has is a note about something being unreadable.
NO_ANSWER = "so this section has no answer rather than nothing to report"

# What a section says when the model never carried its key at all, which is a different
# fact from the section being empty and has to read differently.
ABSENT = ("the model carries no %s list, so nothing here was read and this is not "
          "an all clear")

# What the model's tracker key holds when no tracker is configured, spelled out here as
# UNREADABLE is rather than imported, and the line the block prints for it.
NO_TRACKER = "none"
NO_TRACKER_LINE = ("no tracker is configured, so each title is the thread's own key and "
                   "no item state was read")

# Section titles, in the order the block prints them.
THREADS = "THREADS"
RETURNED = "RETURNED"
STUCK = "STUCK"
SWEPT = "SWEPT"
HANDS = "YOUR HANDS"
DECISIONS = "DECISIONS"
CHANGES = "CHANGES"

# Column widths, one group per section. Each width includes the gap that follows it, and
# one column of that gap always survives whatever the value, so two columns never merge.
# A None width is the last column on the row and is neither padded nor cut.
W_THREAD_ITEM = 7
W_THREAD_TITLE = 17
W_THREAD_AGE = 8
W_THREAD_OUT = 16
W_THREAD_BACK = 12

W_RETURNED_RUN = 7
W_RETURNED_LANDED = 12
W_RETURNED_PHASE = 10

W_STUCK_RUN = 7
W_STUCK_PHASE = 12
W_STUCK_VERDICT = 10
W_STUCK_SEEN = 22

W_HAND_WHERE = 10
W_HAND_TASK = 47
W_HAND_FOR = 8
W_HAND_BLOCKS = 7

W_DECISION_WHAT = 30
W_DECISION_BAR = 12
W_DECISION_AGE = 5

W_CHANGE_RUN = 7
W_CHANGE_OBJECT = 27
W_CHANGE_WHERE = 11
W_CHANGE_ACTION = 27

# What each section says when its key is present and its list is empty. Every one of them
# names what was read rather than only reporting the emptiness, because the emptiness on
# its own reads as an all clear and it usually means the check did not cover today.
EMPTY = {
    THREADS: "read the concern's thread files, no thread is open",
    RETURNED: "listed the archive since the last cut point, no run came back",
    STUCK: "listed the live run directory, nothing is orphaned, stale or parked at build",
    SWEPT: "ran the sweep of dead sessions, no record was cleared",
    HANDS: "read every run record, nothing is waiting on a person at a keyboard",
    DECISIONS: "no ruling is sitting with me",
    CHANGES: "read the change table of every run that came back, nothing landed",
}

def rule(title):
    """The section rule, always exactly RULE_WIDTH characters.

    A title long enough to run past the rule is cut rather than allowed to push the line
    wider, because the whole point of a fixed rule is that the screen has one width.
    """
    head = "-- %s " % (_text(title),)
    if len(head) > RULE_WIDTH:
        head = head[:RULE_WIDTH - 1] + " "
    return head.ljust(RULE_WIDTH, "-")


def bar(days, cap=BAR_CAP):
    """A days count as a bar of hashes, padded with hyphens to cap.

    It saturates rather than overflowing, so a ruling that has sat for thirty days draws
    the same full bar as one that has sat for ten and the row stays the width it was.

    A count that will not read as a number, an absent one, and a NaN or an infinity, all
    draw question marks rather than an empty bar. An empty bar is what a ruling raised
    this morning draws, and a row that cannot say how old it is must not be able to
    borrow that answer. _age says NONE_SHOWN on the same row for the same input, so the
    two halves of the row agree with each other.
    """
    try:
        count = int(days)
    except (TypeError, ValueError, OverflowError):
        return "?" * cap
    count = max(0, min(count, cap))
    return ("#" * count) + ("-" * (cap - count))


def render_status(model, final=False):
    """The status block as one string.

    Reads concern, when, threads, returned, stuck, swept, hands and decisions off the
    model, and changes as well when final is true, which is the block written at close.
    A key the model does not carry prints as absent rather than as empty, because a block
    that quietly reports an all clear over a section nobody assembled is worse than one
    that raises.
    """
    lines = [_header("DESK STATUS", model)]
    if _text(model.get("tracker")).strip().lower() == NO_TRACKER:
        lines.append(_note(NO_TRACKER_LINE))
    builds = [_thread_section, _returned_section, _stuck_section, _swept_section,
              _hand_section, _decision_section]
    if final:
        builds.append(_changes_section)
    for build in builds:
        lines.append("")
        lines.extend(build(model))
    return "\n".join(lines) + "\n"


def _header(label, model):
    """The one line above the first rule, carrying the concern and the two counts.

    The counts come off the thread rows rather than off the model, so a model that
    disagrees with itself cannot print a count that contradicts the section below it.

    The two halves never touch. A long left half pushes the right half along rather than
    running into it.
    """
    _, threads = _split(_rows(model, "threads"))
    blocked = sum(1 for row in threads if _get(row, "blocked"))
    right = "%d threads   %d blocked" % (len(threads), blocked)
    left = ("%s %s  %s" % (label, _text(model.get("concern")),
                           _text(model.get("when")))).rstrip()
    gap = max(HEADER_GAP, RULE_WIDTH - len(right) - len(left))
    return left + (" " * gap) + right


def _thread_section(model):
    """Every open thread, one row each, in the model's own order.

    A thread with no dispatch time has nothing to say in the out and back columns, so its
    status runs on from the age column instead of leaving two empty labels behind it.
    """
    def cells(row):
        common = [(_field(row, "item"), W_THREAD_ITEM),
                  (_field(row, "title"), W_THREAD_TITLE),
                  ("age %s" % (_age(_get(row, "age")),), W_THREAD_AGE)]
        if not _field(row, "out"):
            return common[:2] + [(common[2][0], W_THREAD_AGE),
                                 (_field(row, "status"), None)]
        return common + [("out %s" % (_field(row, "out"),), W_THREAD_OUT),
                         ("back %s" % (_field(row, "back") or NONE_SHOWN,),
                          W_THREAD_BACK),
                         (_field(row, "status"), None)]
    return _section(THREADS, model, "threads", None, cells)


def _returned_section(model):
    """Runs that came back since the cut point, straight off store.returned_since.

    One row per run, with the verdict the falsifier gave it or NONE_SHOWN for a run the
    desk has not judged. The renderer prints what it is handed and judges nothing.
    """
    labels = [("run", W_RETURNED_RUN), ("landed", W_RETURNED_LANDED),
              ("phase", W_RETURNED_PHASE), ("verdict", None)]

    def cells(row):
        return [(_field(row, "item"), W_RETURNED_RUN),
                (_field(row, "landed") or NONE_SHOWN, W_RETURNED_LANDED),
                (_field(row, "phase") or NONE_SHOWN, W_RETURNED_PHASE),
                (_verdict_text(_get(row, "verdict")), None)]
    return _section(RETURNED, model, "returned", labels, cells)


def _verdict_text(verdict):
    """A verdict as one short phrase, since a run record carries it as a dict.

    The first measurement prints as name before X after Y, or name value when it has only
    a value, and the count of further measurements follows as +n. A null, empty or
    unreadable verdict prints as no measurement. A verdict already written as text prints
    as it stands.
    """
    if isinstance(verdict, str):
        return verdict or "no measurement"
    if not isinstance(verdict, dict):
        return "no measurement"
    entries = verdict.get("measurements")
    if not isinstance(entries, list) or not entries:
        return "no measurement"
    first = entries[0]
    if not isinstance(first, dict):
        return "no measurement"
    name = ""
    for key in ("name", "what", "label", "metric"):
        if first.get(key) not in (None, ""):
            name = _text(first.get(key))
            break
    if "before" in first or "after" in first:
        body = "before %s after %s" % (_text(first.get("before")), _text(first.get("after")))
    else:
        body = _text(first.get("value"))
    out = ("%s %s" % (name, body)).strip()
    if len(entries) > 1:
        out += " +%d" % (len(entries) - 1)
    return out


def _swept_section(model):
    """The lines store.sweep_dead returned, one per line, as plain sentences."""
    def cells(row):
        return [(_field(row, "text"), None)]
    return _section(SWEPT, model, "swept", None, cells)


def _stuck_section(model):
    """Runs nothing is going to move on its own, straight off store.stuck.

    This is the one section whose rows nothing else in the block can carry. A run
    whose session died is left in the run store at phase orphaned and nothing automatic
    ever promotes it, so it reaches neither the archive nor the returns channel, and the
    record measured on 2026-09-09 sat there four days. Without a section of its own it
    would sit invisible under honest sounding empty lines.

    The rows are run records, so every field is read with _get and a record file that
    would not parse arrives on the unreadable key and prints as a note. A blank verdict is
    the signal on a run parked at build rather than an absence worth hiding, so it prints
    as NONE_SHOWN rather than as a gap.
    """
    labels = [("run", W_STUCK_RUN), ("phase", W_STUCK_PHASE), ("verdict", W_STUCK_VERDICT),
              ("last seen", W_STUCK_SEEN), ("why", None)]

    def cells(row):
        return [(_field(row, "item"), W_STUCK_RUN),
                (_field(row, "phase") or NONE_SHOWN, W_STUCK_PHASE),
                (_field(row, "verdict") or NONE_SHOWN, W_STUCK_VERDICT),
                (_field(row, "heartbeat") or _field(row, "started") or NONE_SHOWN,
                 W_STUCK_SEEN),
                (_field(row, "why"), None)]
    return _section(STUCK, model, "stuck", labels, cells)


def _hand_section(model):
    """Everything waiting on a person at a keyboard, straight off store.hands.

    The rows carry since, which is the date /work recorded the item, and the age column is
    derived from it against the model's own date. The conversion lives here rather than in
    the skill because a conversion nobody wrote down is a conversion someone forgets, and
    a forgotten one prints an age header over a blank column. A row that carries an age
    already and no since keeps its own answer.

    blocks is a flag on the record rather than a word, so True prints as UAT, which is
    what it blocks, and a string prints as itself for the day something blocks something
    else.
    """
    labels = [("where", W_HAND_WHERE), ("task", W_HAND_TASK), ("for", W_HAND_FOR),
              ("blocks", W_HAND_BLOCKS), ("age", None)]
    as_of = _date(model.get("when") or model.get("date"))

    def cells(row):
        return [(_field(row, "where"), W_HAND_WHERE),
                (_field(row, "task"), W_HAND_TASK),
                (_field(row, "item"), W_HAND_FOR),
                (_blocks(_get(row, "blocks")), W_HAND_BLOCKS),
                (_since_age(_get(row, "since"), as_of, _get(row, "age")), None)]
    return _section(HANDS, model, "hands", labels, cells)


def _decision_section(model):
    """Rulings sitting with me, each with the bar for how long it has sat.

    Decisions and outside are two queues on purpose. A ruling is mine to make and its
    clock is my own, while a role assignment is a person I have to chase, so they never
    share a section however similar the rows look.

    A row names its text as what, or as text when it came straight off the thread store,
    and its age as days, or as dated, measured against the model's own date.
    """
    as_of = _date(model.get("when") or model.get("date"))

    def cells(row):
        days = _get(row, "days")
        if days is None and _get(row, "dated") is not None:
            start = _date(_get(row, "dated"))
            if start is not None and as_of is not None and as_of >= start:
                days = (as_of - start).days
        what = _field(row, "what") or _field(row, "text")
        return [(what, W_DECISION_WHAT),
                (bar(days), W_DECISION_BAR),
                (_age(days), W_DECISION_AGE),
                (_field(row, "note"), None)]
    return _section(DECISIONS, model, "decisions", None, cells)


def _changes_section(model):
    """What actually landed today, with the impact column the catalog measured.

    Impact is never free text and never eyeballed, so whatever the model carries here came
    off Find-ImpactedObjects, and a zero from a closure touching a dark model reads
    unmeasured rather than none.
    """
    labels = [("run", W_CHANGE_RUN), ("object", W_CHANGE_OBJECT),
              ("where", W_CHANGE_WHERE), ("action", W_CHANGE_ACTION), ("impact", None)]

    def cells(row):
        return [(_field(row, "run"), W_CHANGE_RUN),
                (_field(row, "object"), W_CHANGE_OBJECT),
                (_field(row, "where"), W_CHANGE_WHERE),
                (_field(row, "action"), W_CHANGE_ACTION),
                (_field(row, "impact"), None)]
    return _section(CHANGES, model, "changes", labels, cells)


def _section(title, model, key, labels, cells):
    """One section: the rule, any notes, then the rows, the empty line or the absent one.

    Three outcomes rather than two. A key the model never carried says so and claims
    nothing, because the empty lines are positive claims about what was read and a section
    nobody assembled has read nothing. A key present and empty gets the claim it has
    earned. And a section holding nothing but notes says NO_ANSWER, because the
    alternative is an empty section that reads as nothing to do when it means nothing
    could be read.

    Notes come before rows, because a note says something about every row under it and a
    reader who meets it afterwards has already believed the rows.
    """
    lines = [rule(title)]
    if key not in model:
        lines.append(_note(ABSENT % (key,)))
        return lines
    notes, real = _split(_rows(model, key))
    lines.extend(_note(note) for note in notes)
    if not real:
        lines.append(_note(NO_ANSWER if notes else EMPTY[title]))
        return lines
    if labels:
        lines.append(_row(MARKER_BLANK, labels))
    for row in real:
        lines.append(_row(_marker(row), cells(row)))
    return lines


def _rows(model, key):
    """The list under a model key, or an empty list for a key that holds nothing.

    A single value that is not a list is wrapped rather than refused, since a model that
    carries one row where a list belongs still has something to say and the section is the
    wrong place to argue about it.
    """
    value = model.get(key)
    if isinstance(value, (list, tuple)):
        return list(value)
    if value is None:
        return []
    return [value]


def _split(rows):
    """Rows sorted into notes about what could not be read, and rows with content.

    This is the one place the heterogeneous lists are handled. store.hands and store.stuck
    return a row carrying only unreadable for a record file that would not parse. That is
    an ordinary state rather than a rare one, so the row is separated out and printed as
    the note it is rather than run through a column layout that would read every field
    off it as blank.
    """
    notes = []
    real = []
    for row in rows:
        if isinstance(row, dict):
            if UNREADABLE in row:
                notes.append("could not read %s" % (_text(row.get(UNREADABLE)),))
                continue
        real.append(row)
    return notes, real


def _row(marker, cells):
    """One row: the marker column, the gutter, then every cell padded or cut to width.

    Trailing space is stripped, so a row whose last columns are empty does not carry
    invisible width into the day file. Nothing else about the line moves, so two rows in a
    section always agree on where each column starts.
    """
    parts = [(_text(marker) or MARKER_BLANK)[:MARKER_WIDTH], GUTTER]
    for value, width in cells:
        parts.append(_cell(value, width))
    return "".join(parts).rstrip()


def _cell(value, width):
    """One column, padded to width, or cut to it with CUT on the end.

    One column of the width is always gap, so a value that exactly fills its column still
    has a space after it and two columns never merge into one word. A value longer than
    that loses its tail rather than pushing every column after it sideways, because a row
    that has stopped agreeing with its own header is worse than one that has lost the end
    of a sentence. A width of None is the last column on the row and is left as it is.
    """
    text = _text(value)
    if width is None:
        return text
    usable = max(1, width - 1)
    if len(text) <= usable:
        return text.ljust(width)
    if usable > len(CUT):
        return (text[:usable - len(CUT)] + CUT).ljust(width)
    return text[:usable].ljust(width)


def _note(text):
    """A line that is prose rather than a row, indented to sit under the marker column."""
    return (" " * (MARKER_WIDTH + len(GUTTER))) + _text(text)


def _marker(row):
    """The delta glyph for a row, or a space for a row that carries none.

    All four glyphs come through untouched, the dash included, because every row
    seen.transitions returns is safe to pass to seen.marker and a departure is one of
    them. The screen does not filter and does not translate.
    """
    glyph = _text(_get(row, "marker"))
    return glyph[:MARKER_WIDTH] if glyph else MARKER_BLANK


def _get(row, key, default=None):
    """One field off a row, whatever shape the row turned out to be.

    Every read of every row in the block goes through here. A row is a mapping nearly
    always and a bare string in the swept section, and a bare string anywhere else would
    take the whole render down on an AttributeError if any section called get on it
    directly. So a string answers for its own text key and for nothing else, and anything
    else answers for nothing at all.
    """
    if isinstance(row, dict):
        return row.get(key, default)
    if key == "text" and isinstance(row, str):
        return row
    return default


def _field(row, key):
    """One field off a row as text, with None and a missing key alike reading as empty."""
    return _text(_get(row, key))


def _age(value):
    """An age as a count of days, printed as the number and a d.

    A number is a count of days and gets the suffix. Anything already written as text is
    printed as it stands, since the model may carry a phrase there. Nothing at all, and
    anything that will not convert, including a NaN or an infinity, reads as NONE_SHOWN
    rather than as zero, because zero days is a real answer and an absent age is not. bar
    guards the same inputs the same way, so the two halves of a decision row agree.
    """
    if value is None or value == "" or isinstance(value, bool):
        return NONE_SHOWN
    if isinstance(value, (int, float)):
        try:
            return "%dd" % (int(value),)
        except (ValueError, OverflowError):
            return NONE_SHOWN
    return _text(value)


def _since_age(since, as_of, fallback=None):
    """A hands item's age in days, from the date it was recorded to the model's date.

    store.hands emits since and the screen prints an age, and this is the whole of that
    conversion. It measures against a date off the model rather than off the clock, so the
    module stays pure and a screen rendered from yesterday's model still reads as
    yesterday's.

    A row carrying an age of its own and no since keeps that answer, so a model built
    before this existed still prints something. A date that will not parse, and a since
    later than the model's own date, read as NONE_SHOWN rather than as a negative age.
    """
    start = _date(since)
    if start is None or as_of is None:
        return _age(fallback) if fallback is not None else NONE_SHOWN
    days = (as_of - start).days
    if days < 0:
        return NONE_SHOWN
    return "%dd" % (days,)


def _date(value):
    """The date out of a date, a datetime, or text that starts with an ISO date.

    The model's when is a stamp like 2026-09-09 08:42 and a hands item's since is a plain
    date, so both are read off the first ten characters. Anything else is None, which the
    caller turns into NONE_SHOWN rather than into a wrong number of days.
    """
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    text = _text(value).strip()
    if len(text) < 10:
        return None
    try:
        return dt.date.fromisoformat(text[:10])
    except ValueError:
        return None


def _blocks(value):
    """What a hands item blocks, as a word rather than as a flag.

    add_hands writes blocks as a boolean defaulting to True, meaning it holds its run out
    of UAT, so True prints UAT. A string prints itself, for the day a hands item blocks
    something other than UAT.
    """
    if value is True:
        return "UAT"
    if not value:
        return NONE_SHOWN
    return _text(value)


def _text(value):
    """Any value as text, with None reading as empty rather than as the word None.

    Every tab, newline and other control character becomes a single space. A line break
    inside a value would split one row into two and leave every row after it misaligned,
    and a tab would pad to width by its length and then expand again at display, which is
    the same damage arriving later. threads.py already refuses a line break in a value it
    stores, and this is that same position at the other end of the pipe.
    """
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value
    else:
        text = str(value)
    if any(ch < " " or ch == "\x7f" for ch in text):
        text = "".join(" " if (ch < " " or ch == "\x7f") else ch for ch in text)
    return text
