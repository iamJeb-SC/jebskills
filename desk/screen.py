"""The two screens the desk prints, at the morning open and at the close.

This module is pure. It takes one model dict and returns a string. It reads no file,
runs no command, imports no sibling for data and never asks the clock what day it is, so
the whole screen is testable without a run store, a board feed or an Azure DevOps round
trip behind it. The skill assembles the model out of seen, store and feeds; this renders
it. The one piece of date arithmetic it does, turning a hands item's since into an age,
measures against the model's own date rather than against today.

That purity is why the three values it has to recognise are spelled out again here as
UNAVAILABLE, UNREADABLE and NEW rather than imported from feeds, store and seen.
Importing any of them would drag a subprocess call and a filesystem walk into a renderer,
and the cost of the duplication is three string literals that have not moved. Nothing in
the module enforces that, so tests/test_screen.py pins all three against the modules that
own them: a rename on either side would otherwise leave an unreadable run record
rendering as a data row with every column blank and no filename, silently.

Four things the screen refuses to do, each of them a way a screen has broken before.

It never reads a row by index, by a bare subscript or by a bare get. store.all_records,
store.stuck and store.hands all return a heterogeneous list, and a file that would not
parse comes back as a row carrying only the unreadable key with no item on it at all.
feeds.items does the same with the unavailable key, and a section may perfectly well be
handed a bare string. One such row in a list is ordinary rather than rare, so every field
goes through _get, which answers for a mapping and for a string alike, and a row that
carries nothing real is printed as the note it is.

It never prints an empty section as a bare clean result, and it never lets an absent
section masquerade as an empty one. A section whose key is present and empty prints its
header and one line naming what it read and found nothing. A section whose key the model
never carried says exactly that instead, because a skill part way through assembling, or
one that forgot a key, would otherwise read at 08:42 as a clean desk. That is the same
distinction between no answer and no work that the unavailable row draws, applied one
level up.

The alert sweep goes further and states its coverage on every screen, full or empty. It
reads three cust schema objects belonging to one epic, so on a day spent on BOP triage or
YREG it has nothing to read, and a clean result there would report an all clear over work
it never looked at.

And it distinguishes no answer from no work inside a section too. A row on the
unavailable key alone is a reconcile failure, meaning the authority did not answer and
the desk knows nothing about the section; the same row alongside real rows is a board
failure, meaning the rows are all there and only the epic and changed columns are blank.
Printing an empty section for the first case would be a lie, so the first case says so
and the second says only what it lost.

Two contracts the assembling code owns rather than this module, written down here so
they are not lost. Every row seen.transitions returns is safe to pass to seen.marker,
departures included, so the screen never filters before it renders and the marker column
carries all four glyphs, being plus for an arrival, bang for a change, dash for a
departure and a space for one that sat still. And the skill replaces state["items"]
outright rather than merging today's over yesterday's, because a merge reports the same
departed item every morning forever while a replace reports it once.

Thread age comes off the model as the age of the thread, counted from when the thread
opened rather than from today's dispatch, because running 7h reads identically whether
the thread started this morning or last Thursday. The renderer prints what it is handed
and labels it age, and the test that pins it hands a thread dispatched today an age of
five days and asserts the screen says five.

The leaks section has a key of its own rather than riding the alert channel, because a
run that crashed and never reached the archive is invisible everywhere else and a section
the skill has to fill is a section the skill cannot forget. Its empty line says both run
store directories were listed, so a swept and clean store reads differently from one
nothing ever looked at.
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
# one. ASCII on purpose, since these screens land in a terminal and in a markdown file.
CUT = "..."

# What a missing value reads as in a column that is otherwise a number or a date.
NONE_SHOWN = "--"

# The two answers the asked column has for a row with no date on it, which are not the
# same answer. NOT_ASKED is a claim about the outside world and only a caller that knows
# it may make it, so it has to be put in the field by name. UNDATED is what a row with
# nothing in that field gets, because threads.append_blocked dates its own entries now
# and a line reaching here without one is an old hand edit whose date nobody recorded.
NOT_ASKED = "not asked"
UNDATED = "date unknown"

# The two keys a row carries in place of anything real. UNAVAILABLE is what feeds.items
# puts on a row when reconcile or the board could not be read; UNREADABLE is what store
# puts on a row for a record file that would not parse.
UNAVAILABLE = "unavailable"
UNREADABLE = "unreadable"

# seen.NEW, spelled out here for the same reason those two are, and what the ADO row
# prints in its place. seen.NEW is lowercase precisely so it cannot be read as the Azure
# Boards state New, and then the row printed it as "new -> New", which is that confusion
# back again one line later. FIRST_SEEN says what the sentinel means and is short enough
# that the longest real state still prints whole beside it.
NEW = "new"
FIRST_SEEN = "first seen"

# What a section says when every row it has is a note about something being unreadable.
NO_ANSWER = "so this section has no answer rather than nothing to report"

# What a section says when the model never carried its key at all, which is a different
# fact from the section being empty and has to read differently.
ABSENT = ("the model carries no %s list, so nothing here was read and this is not "
          "an all clear")

# Section titles, in the order the screens print them.
OVERNIGHT = "OVERNIGHT"
THREADS = "THREADS"
LEAKS = "LEAKS"
HANDS = "YOUR HANDS"
DECISIONS = "DECISIONS"
OUTSIDE = "OUTSIDE"
TODAY = "TODAY"
CHANGES = "CHANGES"
ADO = "ADO"
UNDOCKETED = "UNDOCKETED"

# Column widths, one group per section. Each width includes the gap that follows it, and
# one column of that gap always survives whatever the value, so two columns never merge.
# A None width is the last column on the row and is neither padded nor cut.
W_ALERT_KIND = 7

W_THREAD_ITEM = 7
W_THREAD_TITLE = 17
W_THREAD_AGE = 8
W_THREAD_OUT = 16
W_THREAD_BACK = 12

W_LEAK_RUN = 7
W_LEAK_PHASE = 12
W_LEAK_VERDICT = 10
W_LEAK_SEEN = 22

W_HAND_WHERE = 10
W_HAND_TASK = 47
W_HAND_FOR = 8
W_HAND_BLOCKS = 7

W_DECISION_WHAT = 30
W_DECISION_BAR = 12
W_DECISION_AGE = 5

W_OUTSIDE_WHO = 14
W_OUTSIDE_WHAT = 28
W_OUTSIDE_ASKED = 13

W_CHANGE_RUN = 7
W_CHANGE_OBJECT = 27
W_CHANGE_WHERE = 11
W_CHANGE_ACTION = 27

W_ADO_ITEM = 7
W_ADO_TITLE = 24
W_ADO_MOVE = 29

W_UNDOCKETED_BY = 10
W_UNDOCKETED_FINDING = 45

# What each section says when its key is present and its list is empty. Every one of them
# names what was read rather than only reporting the emptiness, because the emptiness on
# its own reads as an all clear and it usually means the check did not cover today.
EMPTY = {
    THREADS: "read the run store, no thread is open",
    LEAKS: "listed both run store directories, nothing is orphaned, stale or parked "
           "at build",
    HANDS: "read every run record, nothing is waiting on a person at a keyboard",
    DECISIONS: "no ruling is sitting with me",
    OUTSIDE: "nobody outside the team is holding anything up",
    TODAY: "no first move proposed",
    CHANGES: "read the change table of every run that came back, nothing landed",
    ADO: "compared the seen state against reconcile, no work item moved",
    UNDOCKETED: "read every run that came back, no finding is without a work item",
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


def render_open(model):
    """The morning open screen as one string.

    Reads alerts, alert_scope, threads, stuck, hands, decisions, outside, today, window
    and when off the model. A key the model does not carry prints as absent rather than
    as empty, because a screen that quietly reports an all clear over a section nobody
    assembled is worse than one that raises.
    """
    lines = [_header("DESK OPEN", model)]
    lines.extend(_open_sections(model))
    return "\n".join(lines) + "\n"


def render_close(model):
    """The close screen, being the open's sections with three more on the end.

    The three are what landed, what moved in Azure DevOps, and what was found with no
    work item behind it. The last of those is the category that evaporates overnight,
    which is why it gets a section of its own rather than a line in a summary.
    """
    lines = [_header("DESK CLOSE", model)]
    lines.extend(_open_sections(model))
    for build in (_changes_section, _ado_section, _undocketed_section):
        lines.append("")
        lines.extend(build(model))
    return "\n".join(lines) + "\n"


def _open_sections(model):
    """The seven sections both screens share, blank line separated."""
    lines = []
    for build in (_alert_section, _thread_section, _leak_section, _hand_section,
                  _decision_section, _outside_section, _today_section):
        lines.append("")
        lines.extend(build(model))
    return lines


def _header(label, model):
    """The one line above the first rule, carrying the window and the two counts.

    The counts come off the thread rows rather than off the model, so a model that
    disagrees with itself cannot print a count that contradicts the section below it.

    The two halves never touch. A long left half, which the open screen writes on a day
    the session is not on the large window and has to say so, pushes the right half along
    rather than running into it.
    """
    _, threads = _split(_rows(model, "threads"))
    blocked = sum(1 for row in threads if _get(row, "blocked"))
    right = "window %s   %d threads   %d blocked" % (
        _text(model.get("window")) or NONE_SHOWN, len(threads), blocked)
    left = ("%s  %s" % (label, _text(model.get("when")))).rstrip()
    gap = max(HEADER_GAP, RULE_WIDTH - len(right) - len(left))
    return left + (" " * gap) + right


def _alert_section(model):
    """The overnight sweep, which states its coverage whether or not it found anything.

    The coverage line is not a nicety. All three objects the sweep reads live in the cust
    schema and that schema belongs to one epic, so on a day spent anywhere else the sweep
    has nothing to read, and a section that printed a clean result would be reporting an
    all clear over work it never looked at.

    This section is also the channel for a run that came back, which arrives as a row with
    a kind of BACK. Those rows do not come out of the sweep, and the coverage line says
    so, because the one section whose whole job is stating its provenance is the last
    place to let a foreign row inherit it.
    """
    scope = _text(model.get("alert_scope")) or "no scope recorded"
    lines = [rule(OVERNIGHT)]
    if "alerts" not in model:
        lines.append(_note("swept %s" % (scope,)))
        lines.append(_note(ABSENT % ("alerts",)))
        return lines
    notes, rows = _split(_rows(model, "alerts"))
    if rows:
        lines.append(_note("swept %s; a BACK row comes from the run store rather than "
                           "the sweep" % (scope,)))
    else:
        lines.append(_note("swept %s" % (scope,)))
    lines.extend(_note(note) for note in notes)
    if not rows:
        if notes:
            lines.append(_note(NO_ANSWER))
        else:
            lines.append(_note("nothing came back, so anything outside that sweep is "
                               "unchecked"))
        return lines
    for row in rows:
        lines.append(_row(_marker(row), [(_field(row, "kind"), W_ALERT_KIND),
                                         (_field(row, "text"), None)]))
    return lines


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


def _leak_section(model):
    """Runs nothing is going to move on its own, straight off store.stuck.

    This is the one section whose rows nothing else on either screen can carry. A run
    whose session died is left in the run store at phase orphaned and nothing automatic
    ever promotes it, so it reaches neither the archive nor the returns channel, and the
    record measured on 2026-09-09 sat there four days. Without a section of its own it
    would sit invisible under six honest sounding empty lines.

    The rows are run records, so every field is read with _get and a record file that
    would not parse arrives on the unreadable key and prints as a note. A blank verdict is
    the signal on a run parked at build rather than an absence worth hiding, so it prints
    as NONE_SHOWN rather than as a gap.
    """
    labels = [("run", W_LEAK_RUN), ("phase", W_LEAK_PHASE), ("verdict", W_LEAK_VERDICT),
              ("last seen", W_LEAK_SEEN), ("why", None)]

    def cells(row):
        return [(_field(row, "item"), W_LEAK_RUN),
                (_field(row, "phase") or NONE_SHOWN, W_LEAK_PHASE),
                (_field(row, "verdict") or NONE_SHOWN, W_LEAK_VERDICT),
                (_field(row, "heartbeat") or _field(row, "started") or NONE_SHOWN,
                 W_LEAK_SEEN),
                (_field(row, "why"), None)]
    return _section(LEAKS, model, "stuck", labels, cells)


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
    """
    def cells(row):
        days = _get(row, "days")
        return [(_field(row, "what"), W_DECISION_WHAT),
                (bar(days), W_DECISION_BAR),
                (_age(days), W_DECISION_AGE),
                (_field(row, "note"), None)]
    return _section(DECISIONS, model, "decisions", None, cells)


def _outside_section(model):
    """People outside the team who are holding something up.

    The difference between asked nine days ago and asked nobody yet is the whole content
    of the row, so asked prints as its own column and an unasked one says so rather than
    coming through as a blank.

    A blank is its own third answer and no longer borrows the second. This column used to
    default to NOT_ASKED, which turned a missing clause into a confident claim that nobody
    outside the team had been chased. NOT_ASKED is now only ever printed because a caller
    named it, and a row that simply carries no date gets UNDATED, which claims nothing.
    """
    labels = [("who", W_OUTSIDE_WHO), ("what", W_OUTSIDE_WHAT),
              ("asked", W_OUTSIDE_ASKED), ("waiting", None)]

    def cells(row):
        return [(_field(row, "who"), W_OUTSIDE_WHO),
                (_field(row, "what"), W_OUTSIDE_WHAT),
                (_field(row, "asked") or UNDATED, W_OUTSIDE_ASKED),
                (_field(row, "waiting") or NONE_SHOWN, None)]
    return _section(OUTSIDE, model, "outside", labels, cells)


def _today_section(model):
    """The proposed moves, one line each, written as sentences rather than columns."""
    def cells(row):
        return [(_field(row, "text"), None)]
    return _section(TODAY, model, "today", None, cells)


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


def _ado_section(model):
    """Work item state that moved since the last screen, as before then after.

    A departure comes through here as its last seen state moving to Closed or removed,
    which reads wide on purpose, because the reconcile filter drops Closed, Removed, Done
    and Completed alike and cannot tell a close from a removal.

    An arrival is the mirror of it and needs the same treatment. seen gives the before as
    its NEW sentinel, and printing that raw reads as "new -> New", which is the exact
    confusion the lowercase sentinel was chosen to avoid, so it prints as FIRST_SEEN
    instead. Only that one value is translated; every other before is a real state and
    goes through untouched.
    """
    def cells(row):
        before = _field(row, "before")
        if before == NEW:
            before = FIRST_SEEN
        move = "%s -> %s" % (before or "?", _field(row, "after") or "?")
        return [(_field(row, "item"), W_ADO_ITEM),
                (_field(row, "title"), W_ADO_TITLE),
                (move, W_ADO_MOVE),
                (_field(row, "why"), None)]
    return _section(ADO, model, "ado", None, cells)


def _undocketed_section(model):
    """Findings with no work item behind them, which is the category that evaporates."""
    labels = [("found by", W_UNDOCKETED_BY), ("finding", W_UNDOCKETED_FINDING),
              ("belongs under", None)]

    def cells(row):
        return [(_field(row, "found_by"), W_UNDOCKETED_BY),
                (_field(row, "finding"), W_UNDOCKETED_FINDING),
                (_field(row, "belongs"), None)]
    return _section(UNDOCKETED, model, "undocketed", labels, cells)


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
    return a row carrying only unreadable for a record file that would not parse, and
    feeds.items returns a row carrying only unavailable when reconcile refused or the
    board file was torn. Both are ordinary states rather than rare ones, so they are
    separated out and printed as the notes they are rather than run through a column
    layout that would read every field off them as blank.
    """
    notes = []
    real = []
    for row in rows:
        if isinstance(row, dict):
            if UNAVAILABLE in row:
                notes.append(_text(row.get(UNAVAILABLE)))
                continue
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

    Every read of every row on either screen goes through here. A row is a mapping nearly
    always and a bare string in the today section, and a bare string anywhere else would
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
