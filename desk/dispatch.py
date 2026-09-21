r"""The dispatch half of the desk: the brief it saves, the launch line it prints, and the
check that stops two runs colliding on one file.

Nothing here runs anything. The desk writes a prompt, saves it under the thread, and
prints one launch line naming that saved prompt for a person to paste into a fresh
terminal by hand. So this module assembles text and writes exactly one file, and there is no
subprocess anywhere in it. A call that looks like it needs one belongs somewhere else.

The tier rule is asymmetric on purpose and the asymmetry is the whole argument. The
default is the ceiling, and dropping below it needs a positive reason rather than an
absence of one. A missed defect costs a whole rework cycle while an over-powered run
costs a little money, and the cheaper tier is not the saving it looks like: a weaker
model takes two to three times the turns on multi step work, so it often costs more in
both context and wall clock while also being the one that misses something. A run
therefore drops a tier only when the caller states why the work is mechanical, and a
run that deploys or that moves a number already published holds the ceiling whatever
reason is stated, because that is exactly where a missed defect is expensive.

Both flags were verified against the installed CLI on 2026-09-09, version 2.1.266.
--model takes an alias, --effort takes one of low, medium, high, xhigh or max, and -n
sets the session display name at startup with no way to set it from inside a running
session, which is why the name rides the launch line rather than being typed later.

The launch line also carries the /work invocation, with a pointer to the saved brief, so
Jon pastes one line and nothing else. That route was measured on 2026-09-19 against
version 2.1.278 with throwaway sessions driven through a pseudo console. A brief pasted
as one block never fires /work, 0 of 2, because the input box collapses a long paste to
a "[Pasted text #1 +N lines]" placeholder and refuses to run a command when the
placeholder does not start with a slash, even though the text behind it does. /work on
the launch line followed by a pasted brief fired 3 of 3 but the brief never arrived,
since the session was already busy. The whole brief as the launch argument fired at
10,000 characters and failed to start at 42,566 with "The filename or extension is too
long", which is the Windows command line limit. /work on the launch line naming the
saved file fired 3 of 3, a 42,566 character brief among them, and each session read the
file as its first act.

Three blocks go into every brief and this module writes all three, so an author cannot
forget one: the house constraints, the file ownership set, and the thread's trap
register. The house constraints are one module level constant, HOUSE, so there is one
place to change them.

Two more strings are constants for a different reason. OWNED_MARKER and DISPATCHED are
what the desk reads a saved prompt back by when it rebuilds which thread has which files
out, since nothing stores that map. Reworded where they were emitted, both would still
read perfectly to a person while the parse returned nothing, and check_conflict would
clear a dispatch that should have been waved. They are named so the skill can cite them
and so a test can assert a real brief still parses back by that rule.

Every write goes through threads.write_text_atomic inside threads.locked, which is
where all of this package's file writing lives.
"""

import datetime as dt
import re
from pathlib import Path

import threads

# A declaration that starts with a drive letter is rooted, and so is a UNC path. Both
# have to be placed against the repo root before they can be compared with the relative
# form the wave plan holds.
_DRIVE = re.compile(r"^[A-Za-z]:")

# The two tiers, written out rather than assembled from parts, so the whole flag string
# is greppable and a typo in either shows up as a wrong string rather than as a run that
# starts on a model nobody chose.
CEILING = "--model opus --effort high"
MECHANICAL = "--model sonnet --effort high"

# Every character str.splitlines breaks on, the same set threads uses. A lone carriage
# return or a U+2028 splits a launch line in two exactly the way a newline does, and the
# half that survives is a command that runs and does something else.
_LINE_BREAKS = "\n\r\v\f\x1c\x1d\x1e\x85" + chr(0x2028) + chr(0x2029)

# Characters that change what a double quoted argument means. A double quote ends the
# -n argument early and the rest of the title becomes further arguments; a dollar sign
# or a backtick is read as an expansion by PowerShell or by bash, so the session comes
# up under a name nobody typed and the desk's own thread lookup then misses it. A
# backslash escapes the closing quote on a posix shell, and an exclamation mark is
# history expansion in an interactive bash, which is what Jon pastes into. None of them
# belong in a title that is a few words of English.
_UNSAFE_IN_A_NAME = '"$`\\!'

# The two strings the wave plan reads back out of a saved prompt, and the reason both
# are constants rather than sentences written where they are emitted. Nothing stores the
# map of which thread has which files out, so the desk rebuilds it by finding
# OWNED_MARKER in each saved prompt and taking the fence immediately after it, block by
# block, where a block starts at DISPATCHED. Reworded in place, both would still read
# perfectly to a person and the parse would return an empty owned set, check_conflict
# would clear a dispatch that should have been waved, and two runs would edit one file
# with nothing anywhere saying so. Named here, the skill cites the constant, and
# test_dispatch asserts a real brief parses back by that rule, so a reword fails a test
# instead of silently unbinding the wave plan.
OWNED_MARKER = "You may create and edit these, and nothing else."
DISPATCHED = "## Dispatched"

# The one place in the house block that names a concrete path, and the only thing in it
# the desk knows and the constant cannot. It is a marker rather than a placeholder for a
# reader to fill: _house_for substitutes it on every brief and raises if it has gone, so
# an edit that drops it fails here rather than shipping a template to an agent that then
# creates a folder with an angle bracket in its name.
_ITEM_FOLDER = "@item-folder@"

# The house constraints, carried by every brief. Each paragraph is one line on purpose:
# a paragraph wrapped at a column pastes back wrapped, and these are read by a worker
# rather than by a person, so the wrapping only costs tokens and readability.
HOUSE = (
    "Never run an unbounded scan or an unbounded aggregate against prddb09 or "
    "sdproddw. Both are production, their tables run to millions of rows, and a large "
    "query can take the server down. A COUNT DISTINCT, a SUM or a COUNT over a whole "
    "table, and a GROUP BY across every row all count, even when they return in a few "
    "seconds, because speed is not the safety argument. Reach for these instead, in "
    "order: sys.dm_db_partition_stats for row counts, the _SqlCatalog schema store in "
    "this repo for indexes, columns and constraints, a statistics histogram for "
    "distribution which you must label an ESTIMATE, and a TOP or WHERE bounded probe "
    "when a real row read is unavoidable. Never scan BOP_Appointment_History. If your "
    "question genuinely cannot be answered without a broad pass, hand the query back "
    "and say so rather than deciding the cost is acceptable.\n"
    "\n"
    "Write nothing to production outside an approved change. That covers DDL, DML, and "
    "anything that reaches the Power BI service.\n"
    "\n"
    "Salesforce is read only. Use SOQL and never Apex, because SOQL cannot mutate and "
    "Apex can. One statement, beginning with SELECT, always carrying a LIMIT unless it "
    "is an aggregate, and prefer counts and GROUP BY to row dumps. Name the alias "
    "scprod on every call, as in sf data query -q \"SELECT ...\" -o scprod --json, "
    "because it is not the default target. Keep names, email addresses, phone numbers, "
    "dates of birth and postal addresses out of the select list unless the task names "
    "them. When a result comes back empty, say whether the thing does not exist or the "
    "signed in identity cannot see it, because privilege filtering has made those two "
    "look identical here before.\n"
    "\n"
    "Write temp files only inside your own subdirectory of the scratchpad directory "
    "named in your system prompt, and never into the repo. Make your own place under "
    "that directory: @item-folder@, and inside that a folder named for yourself, one "
    "short label you pick before you start and keep for the whole run. Two sessions "
    "have already collided over a shared root and one overwrote the other's query "
    "file.\n"
    "\n"
    "Ask every command for the narrowest output that answers your question. A tool "
    "result stays in your context for every turn that follows it, so a full JSON dump "
    "you skim once is paid for many times over. Project with az --query rather than "
    "taking -o json whole, name the columns in a SOQL select rather than dumping rows, "
    "read a file with a line range rather than end to end, and pipe a long output "
    "through a filter before you look at it. This is about the size of what comes "
    "back, never about asking a narrower question: if the answer needs the whole "
    "thing, take the whole thing.\n"
    "\n"
    "A parse only pre-check is not a dry run. A statement that parses can still be the "
    "wrong statement against the wrong rows, so never report something as verified "
    "because it compiled."
)


class Conflict(Exception):
    """Two runs declared the same file. Raised by check_conflict, naming the thread."""


def _house_for(item):
    """The house constraints with the one path they name filled in for this run.

    The block shipped with an unresolved template until 2026-09-09, so the most
    specific instruction in it was the one an agent could not act on: it read an angle
    bracket path carrying an item it was never told and a label that is not defined
    anywhere. The item is substituted when the desk has one, and where it does not the
    sentence says where to get the name rather than leaving a gap.
    """
    if item is None:
        folder = ("a folder named for this run, taking its name from the -n name on "
                  "the launch line")
    else:
        folder = "a folder named %s" % item
    if _ITEM_FOLDER not in HOUSE:
        raise ValueError(
            "the house constraints no longer carry %s, so the one path they name would "
            "go out unfilled; put the marker back where the scratchpad folder is named"
            % (_ITEM_FOLDER,))
    return HOUSE.replace(_ITEM_FOLDER, folder)


def _one_line(label, value):
    """The value as the single line it will be printed as, or a ValueError.

    A non string is refused rather than formatted, because coercing it with %s writes
    the word None into a launch line and reads back as a plausible looking name. A
    value that is blank once stripped is refused for the same reason a missing one is:
    it is a variable that came back empty, and it prints as a gap nobody can see.
    Surrounding whitespace is dropped, since a trailing space is invisible in a session
    name and turns a declared file path into one that matches nothing.
    """
    if not isinstance(value, str):
        raise ValueError(
            "%s must be a string; %r would be printed as the text %r and read as that "
            "text rather than as what was passed" % (label, value, "%s" % (value,)))
    for char in _LINE_BREAKS:
        if char in value:
            raise ValueError(
                "%s may not contain a line break; it is one line, and an embedded break "
                "either truncates the line or turns the rest of it into something else "
                "that runs (got %r)" % (label, value))
    text = value.strip()
    if not text:
        raise ValueError(
            "%s may not be empty or only whitespace; an empty value prints as a gap and "
            "reads as nothing anyone can see (got %r)" % (label, value))
    return text


def _safe_in_a_name(label, text):
    """The text back again, or a ValueError if it would not survive the quoting."""
    bad = sorted(set(char for char in _UNSAFE_IN_A_NAME if char in text))
    if bad:
        raise ValueError(
            "%s may not contain %s; the name is pasted inside double quotes, so those "
            "characters end the argument early or expand into something else and the "
            "session comes up under a name nobody typed (got %r)"
            % (label, ", ".join(repr(char) for char in bad), text))
    return text


def _a_date(label, value):
    if not isinstance(value, dt.date):
        raise ValueError(
            "%s must be a datetime.date; %r has no calendar fields to read and would "
            "either raise here or print as itself (got %r)"
            % (label, type(value).__name__, value))
    return value


def _file_list(label, value):
    """A list of declared file paths, each one line and none of them blank.

    A bare string is refused rather than iterated. Passing one path instead of a list of
    them is the easy mistake, and iterating it yields single characters, so the conflict
    check would compare letters against paths, find nothing, and report a clear
    dispatch. That is the silent pass this whole check exists to prevent.
    """
    if isinstance(value, str):
        raise ValueError(
            "%s must be a list of paths, not one string; a string iterates as single "
            "characters, so the ownership check would compare letters against file "
            "paths and pass without matching anything (got %r)" % (label, value))
    try:
        items = list(value)
    except TypeError:
        raise ValueError(
            "%s must be a list of paths (got %r)" % (label, value))
    return [_one_line("%s entry %d" % (label, index + 1), item)
            for index, item in enumerate(items)]


def _segments(path):
    """The path as lowercased segments, with separators and dot segments folded."""
    parts = []
    for part in path.replace("\\", "/").split("/"):
        if part in ("", "."):
            continue
        if part == ".." and parts and parts[-1] != "..":
            parts.pop()
            continue
        parts.append(part)
    return [part.lower() for part in parts]


def _same_file(path):
    """One path in the form every declaration of the same file reduces to.

    The desk runs on Windows, where file names compare case insensitively and either
    separator reaches the same file, so sql/11_cohort_latency.sql and
    SQL\\11_Cohort_Latency.SQL are one file and a check that compares the strings sees
    two. Dot segments fold for the same reason: sql/b/../a.sql is a.sql however it was
    written.

    An absolute path is made repo relative, because the two forms otherwise never
    compare equal and the absolute one is the form that actually arrives. The house
    rules tell an agent to report absolute paths, so a returning run's declared set
    comes back rooted while the wave plan holds the relative form, and comparing them
    as strings would report a clear dispatch on the one case this is written to catch.
    An absolute path that is not under the repo root is refused rather than passed,
    since a declaration this function cannot place is one it cannot compare, and
    quietly not matching is the failure rather than the safe answer. That covers a
    worktree path too: a run working under C:\\Git\\.worktrees is outside this root, so
    it is told to declare its files repo relative rather than being compared against
    the wrong tree. A leading slash with no drive is read as repo relative, which is
    what a person writing /sql/a.sql in a declaration means.

    Nothing here touches the filesystem, so a path that does not exist yet normalises
    exactly like one that does, which is the ordinary case for a file a run is about to
    create.
    """
    text = path.replace("\\", "/")
    rooted = bool(_DRIVE.match(text)) or text.startswith("//")
    parts = _segments(text)
    if rooted:
        root = _segments(str(threads.repo_root()))
        if parts[:len(root)] != root:
            raise ValueError(
                "%r is an absolute path outside %s, so nothing here can say which repo "
                "file it is and the ownership check would pass by not matching it; "
                "declare it relative to the repo root" % (path, threads.repo_root()))
        parts = parts[len(root):]
    if parts and parts[0] == "..":
        raise ValueError(
            "%r resolves above the repo root, so it names a file the ownership check "
            "cannot place; declare it relative to the repo root" % (path,))
    if not parts:
        raise ValueError(
            "%r names the repo root itself rather than a file or a folder in it, and a "
            "run owning the whole repo collides with every other run by definition; "
            "name what this run actually writes" % (path,))
    return "/".join(parts)


def _covers(mine, theirs):
    """True when two normalised paths are one file, or one of them contains the other.

    A wave author declaring a folder rather than each file inside it is ordinary, and
    an equality test reads that as no collision while both runs edit one file, which is
    the whole thing this check exists to stop. Containment counts in either direction,
    since it is the same collision whichever side declared the folder. The separator is
    part of the test, so docs2/x is not read as being inside docs.
    """
    return (mine == theirs or mine.startswith(theirs + "/")
            or theirs.startswith(mine + "/"))


def _fence_for(text):
    """A fence longer than any run of backticks inside the text.

    A brief carries fenced blocks of its own, so wrapping one in a plain three backtick
    fence ends the wrapper at the brief's first inner fence and leaves the rest of the
    prompt outside it. Markdown allows a longer fence to contain a shorter one, so the
    fence is measured against what it has to hold rather than fixed.
    """
    longest = 0
    run = 0
    for char in text:
        run = run + 1 if char == "`" else 0
        longest = max(longest, run)
    return "`" * max(3, longest + 1)


def _fenced(text):
    fence = _fence_for(text)
    return "%s\n%s\n%s" % (fence, text, fence)


def _tier(mechanical, deploys, published):
    """The model and effort flags for one run.

    mechanical is a reason, never a flag. A caller who passes True has stated nothing,
    and reading it for truth alone would drop the tier on a run whose brief nobody
    checked, which is the exact failure the asymmetry is written to prevent. A reason
    that is blank once stripped is an absence of a reason and holds the ceiling.
    """
    if mechanical is not None and not isinstance(mechanical, str):
        raise ValueError(
            "mechanical takes the stated reason the work is mechanical, not a flag; %r "
            "states nothing, and dropping a tier needs a positive reason rather than a "
            "truthy value" % (mechanical,))
    if deploys or published:
        return CEILING
    if mechanical is None or not mechanical.strip():
        return CEILING
    return MECHANICAL


def _heading(at):
    """The DISPATCHED heading one saved prompt sits under, stamped to the minute."""
    if not isinstance(at, dt.datetime):
        raise ValueError(
            "a dispatch time must be a datetime.datetime; %r carries no hour and minute "
            "for the heading the launch line points at" % (at,))
    return "%s %s" % (DISPATCHED, at.strftime("%H:%M"))


def launch_line(item, date, title, mechanical=None, deploys=False, published=False, *,
                brief, at):
    """The one line pasted into a fresh terminal to start one run, /work included.

    The name is <item>_<M-D>_<title>, and with no work item the item part drops and the
    title runs longer. item is None when no item exists yet; an empty string is refused
    instead, because that is a variable that came back empty rather than a decision, and
    it would print a name with a leading underscore that reads as a missing number.

    brief is the file save_prompt returned and at is the time it was given, so the line
    names the one block the session has to read. Both are required: a launch line with
    no /work on it starts an ordinary session, which writes no run record and edits the
    main checkout. The file has to exist and hold that heading exactly once before the
    line is printed, because a pointer to nothing starts /work with no brief at all.

    The line also carries the heading's line number, because naming the heading alone is
    not enough on a busy thread. Measured on 2026-09-20 against a file holding three
    42,000 character waves: the session read the file from the top, the read came back
    capped at 55 of 149 lines with no error and no truncation notice, and what it held
    was the first wave rather than the one the line named. That session noticed and went
    looking, but nothing made it do so, and one that stopped at the first read would have
    run the wrong brief believing it had the right one.
    """
    date = _a_date("a launch date", date)
    title = _safe_in_a_name("a launch title", _one_line("a launch title", title))
    heading = _heading(at)
    parts = []
    invoke = "/work"
    if item is not None:
        item = _safe_in_a_name("a work item", _one_line("a work item", item))
        parts.append(item)
        invoke = "/work %s" % item
    parts.append("%d-%d" % (date.month, date.day))
    parts.append(title)

    path = threads.Path(brief) if not isinstance(brief, threads.Path) else brief
    if not path.is_absolute():
        raise ValueError(
            "brief must be the absolute path save_prompt returned; %r resolves against "
            "whatever directory the new session starts in" % (str(brief),))
    text = threads.read_text_tolerant(path, default=None) if path.is_file() else None
    if text is None:
        raise ValueError("brief %s does not exist, so the session would start /work with "
                         "nothing to read; save the prompt first" % path)
    at_lines = [number for number, line in enumerate(text.splitlines(), 1)
                if line.rstrip() == heading]
    if len(at_lines) != 1:
        raise ValueError(
            "%s holds %d blocks headed %r, and the launch line has to name exactly one"
            % (path, len(at_lines), heading))
    pointer = _safe_in_a_name("a brief path", _one_line("a brief path", path.as_posix()))
    ask = ("%s brief: the block headed %s, starting at line %d, in %s. Read that block "
           "whole from that line and run it as the task."
           % (invoke, heading, at_lines[0], pointer))
    return 'claude -n "%s" %s "%s"' % (
        "_".join(parts), _tier(mechanical, deploys, published), ask)


def assemble(item, task_text, owned, forbidden, traps):
    """The prompt for one run, carrying the three blocks the desk never leaves out.

    owned, forbidden and traps have no defaults, so a caller who forgets one gets a
    TypeError rather than a brief that is quietly missing a block. An empty list is
    allowed and says so in the text, because a brief that silently omits its ownership
    section reads as though the run may touch anything.

    The brief opens with its # Dispatch heading and carries no /work line. /work rides
    the launch line instead, which names the saved file for the session to read, because
    a /work line at the top of a pasted block was measured never to fire: the input box
    collapses a long paste to a placeholder and will not run a command from it. A /work
    line left in the brief would also be the first thing anybody copied back out of the
    saved file, which invites that same paste again.
    """
    task_text = _one_line("the task text", task_text)
    owned = _file_list("the owned file set", owned)
    forbidden = _file_list("the forbidden file set", forbidden)
    traps = _file_list("the trap register", traps)

    heading = "# Dispatch"
    if item is not None:
        item = _one_line("a work item", item)
        heading = "# Dispatch %s" % item

    blocks = [heading, task_text, "## House constraints", _house_for(item),
              "## Files this run owns"]
    if owned:
        blocks.append(OWNED_MARKER)
        blocks.append(_fenced("\n".join(owned)))
    else:
        blocks.append(
            "This run declares no files, so it owns none and may write nothing in the "
            "repo. Name the files you need and have the desk check them for a conflict "
            "before you write anything.")

    blocks.append("## Files this run must not touch")
    if forbidden:
        blocks.append(_fenced("\n".join(forbidden)))
        blocks.append(
            "Those belong to a run that is live right now. Everything outside your "
            "owned set belongs to somebody, whether or not it is listed here.")
    else:
        blocks.append(
            "No file is called out by name, which does not widen the set above. "
            "Everything outside your owned set is somebody else's.")
    blocks.append(
        "Where a file outside your set has to change, hand the exact lines back in your "
        "report and let the desk merge them between waves, rather than editing the file "
        "yourself.")

    blocks.append("## Traps this thread has already found")
    if traps:
        blocks.append(_fenced("\n".join(traps)))
        blocks.append("Each one cost a run. Check yours against them before you start.")
    else:
        blocks.append(
            "There are no traps recorded on this thread yet. Anything that costs you an "
            "hour goes back in your report so the next run on this thread gets it.")
    return "\n\n".join(blocks) + "\n"


def check_conflict(owned, live_threads):
    """Return None, or raise Conflict naming every live thread that owns a declared file.

    This is the wave planning that held on the epic when an exclusive token scheme did
    not: a run is refused before it starts rather than being trusted to notice the
    collision once both are writing. live_threads maps a thread key to the files that
    thread has out.
    """
    mine = [(declared, _same_file(declared))
            for declared in _file_list("the owned file set", owned)]
    try:
        held = list(live_threads.items())
    except AttributeError:
        raise ValueError(
            "live_threads must map a thread key to that thread's declared files (got "
            "%r)" % (live_threads,))

    collisions = []
    seen = set()
    for key, files in sorted(held, key=lambda pair: str(pair[0])):
        key = _one_line("a live thread key", key)
        for path in _file_list("the files held by thread %s" % key, files):
            theirs = _same_file(path)
            for declared, wanted in mine:
                if not _covers(wanted, theirs):
                    continue
                if wanted == theirs:
                    note = "%s already owns %s" % (key, declared)
                else:
                    shape = ("which contains" if wanted.startswith(theirs + "/")
                             else "which is inside")
                    note = "%s already owns %s, %s %s" % (key, path, shape, declared)
                if note not in seen:
                    seen.add(note)
                    collisions.append(note)
    if not collisions:
        return None
    raise Conflict(
        "%s; wave this dispatch behind that thread, or narrow the ownership set until "
        "it does not overlap" % "; ".join(collisions))


def save_prompt(key, date, text, at=None):
    """Write one dispatched prompt under the thread and return the file it landed in.

    What was dispatched belongs on disk rather than only in terminal scrollback, since
    the scrollback is gone by the time a returned run has to be judged against what it
    was actually asked for. The file is the thread's own folder beside its thread file,
    so a key that adopt later renames keeps its prompts with it.

    A second dispatch on the same day appends rather than replacing, because two waves
    in one day is the ordinary case and overwriting the first would lose the brief the
    earlier run is still working from. The prompt goes inside a fence measured against
    its own content, so a brief that carries fenced blocks is held whole rather than
    ending the wrapper at its first inner fence.

    at is the time the block is headed with, and the same value goes to launch_line so
    the line can name this block and no other. It defaults to now. Two dispatches on one
    thread inside the same minute are refused rather than written under one heading,
    because the launch line could not then say which of the two to read.
    """
    date = _a_date("a dispatch date", date)
    heading = _heading(dt.datetime.now() if at is None else at)
    if not isinstance(text, str) or not text.strip():
        raise ValueError(
            "a saved prompt must be a non empty string; %r would write a record of a "
            "dispatch that says nothing about what was dispatched" % (text,))
    # thread_path validates the key, so a key that would walk out of the store or land
    # on a reserved device name is refused here rather than making a directory first.
    folder = threads.thread_path(key).with_suffix("")
    day = "%04d-%02d-%02d" % (date.year, date.month, date.day)
    path = folder / (day + ".md")
    block = "%s\n\n%s\n" % (heading, _fenced(text))
    with threads.locked(path):
        current = threads.read_text_tolerant(path, default="") or (
            "# Prompts dispatched on %s\n" % day)
        if any(line.rstrip() == heading for line in current.splitlines()):
            raise ValueError(
                "%s already holds a block headed %r, so a launch line naming that "
                "heading could start either brief; wait for the next minute and save "
                "again" % (path, heading))
        threads.write_text_atomic(path, current.rstrip("\n") + "\n\n" + block)
    return path
