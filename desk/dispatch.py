r"""The dispatch half of the desk: the brief it saves, the two lines that start a run on
it, and the check that stops two runs colliding on one file.

Nothing here runs anything. The desk writes a prompt, saves it under the thread, and
builds one line naming that saved prompt. The default is the canvas line, which the desk
itself runs with its Bash tool: it calls the nodeterm canvas shim, opens a /work session
as a station node under the desk on the canvas, and starts it at once. The fallback is
the launch line, printed for Jon to paste into a fresh terminal by hand, and the desk
takes it only when the shim answers that canvas control is not available in this session
(CANVAS_UNAVAILABLE is the exact text it prints). Either way this module assembles text
and writes exactly one file, and there is no subprocess anywhere in it. A call that looks
like it needs one belongs somewhere else.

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

The canvas line carries the same ask and was measured on 2026-10-16. The desk ran sh on
the shim with open-claude, --model, --cwd, its own --request-id, --prompt and --run-now
last on the line. The station came up as lineage under the desk with the orange arrow,
and a prompt starting with /work was taken as the /work command with everything after it
as the argument: session a035f85e started /work 94296 and wrote its run record. open-claude
has no effort flag and no session name flag, so the effort rides the prompt as a sentence
and nodeterm titles the station itself from Claude Code's own ai-title entry. The cwd is
the checkout of the active concern, threads.concern_repo().

The desk is a Claude Code session with a name, and the prompt carries that name. The
station sends its gate questions and its handback to that session with the SendMessage
tool, and runs report-outcome with a note keyed to the thread so the desk can match the
row in the shim's list output to its thread. If no session by that name is live the
station prints the handback in chat instead.

Three blocks go into every brief and this module writes all three, so an author cannot
forget one: the house constraints, the file ownership set, and the thread's trap
register. The house constraints are one module level constant, HOUSE, so there is one
place to read them. It is built once at import by house_text, from the generic rules
kept in this module and, where a site is installed, from the employer's own rules in
house.md in the site folder, which is where anything naming a host or a tool lives.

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
import secrets
import sys
from pathlib import Path, PurePath, PureWindowsPath

import desksite
import threads

# run_record is imported from the repo copy next to this package, the way store.py does it.
_WORK_DIR = Path(__file__).resolve().parent.parent / "work"
if str(_WORK_DIR) not in sys.path:
    sys.path.insert(0, str(_WORK_DIR))
import run_record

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

# The nodeterm canvas shim the canvas line calls and the text the shim prints when the
# session it runs in has no canvas control. The shim belongs to nodeterm, which rewrites
# it, and it lives outside the repo; desksite reads where from the site config, and
# approval and strays take the same value, so the three cannot disagree.
# CANVAS_UNAVAILABLE is copied from the shim's own guard, which echoes "Canvas control is
# not available in this session (not a nodeterm agent node)." to stderr and exits 1 when
# NODETERM_CANVAS_CONTROL is empty. It is the one answer that sends the desk to the launch
# line. The shim's other failures, an endpoint that is unreachable or stale, are a canvas
# that exists and did not answer, which is retried with the same saved line rather than
# abandoned for a paste.
#
# SHIM is None on a machine with no canvas at all. canvas_line and plain_line then return
# _no_canvas_line(), a line that does what the shim's guard does when it is run, so the
# desk reaches the launch line by the route it already takes in a session with no canvas
# control and nothing has to know the difference.
SHIM = desksite.SHIM
CANVAS_UNAVAILABLE = "Canvas control is not available in this session"

# Git Bash rewrites an argument that looks like a POSIX path before it reaches a native
# program, and the shim hands the prompt to curl.exe as arg.prompt=<text>. Measured on
# 2026-10-16 with --dry-run: "/work x" arrived as "C:/Program Files/Git/work x", and a
# prompt carrying a drive letter path was split at its colons into a Windows path list. The real
# ask survived only because "brief: " happens to stop the rewrite, which is luck rather
# than a rule. MSYS_NO_PATHCONV=1 is not the fix: under it the shim printed nothing and
# exited 0. Excluding the one argument by its prefix left the prompt whole and the cwd
# untouched, so the line sets that for the shim alone.
CANVAS_ENV = "MSYS2_ARG_CONV_EXCL=arg.prompt="


# The nodeterm rules, measured 2026-10-16. A request id is 1 to 64 letters, digits, '.',
# '_', ':' or '-' starting with a letter or digit, and an id the server refuses opens
# nothing. A station node id, which --after-success takes, is letters, digits, '-' and
# '_' starting with a letter or digit, as in term-mvb1ne2c-a38e101c. A desk session name
# is 1 to 64 letters, digits, '-', '_' or '.'. --after-success names at most 16 stations.
# Each is used with fullmatch, never match: a $ anchor also matches before a final
# newline, so a token ending in a newline passed match and broke the line in two after
# --request-id.
_REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}")
# The harness can disambiguate a name it already has as "name [3c0f31]", a space, an
# opening bracket, six hex characters and a closing bracket, so that form is valid too.
_DESK_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}(?: \[[0-9a-fA-F]{6}\])?")
_NODE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
_TOKEN = re.compile(r"[A-Za-z0-9]+")
_REQUEST_ID_MAX = 64
_AFTER_SUCCESS_MAX = 16

# What a station is told about the desk that opened it. The desk is a session with a name,
# and SendMessage reaches a bare name that exactly matches one live session, so a gate
# question or the handback goes straight to it. report-outcome is still run, because it
# stays on the station's row in the shim's list output, and its note leads with the thread
# key because list shows a node id and a title, and the title is nodeterm's own, so the
# key is the only thing that ties the row back to the thread. The handback's first line
# carries the same key prefix, for the same reason. If SendMessage finds no live session
# by that name the station prints the handback in chat, which is where Jon can still
# carry it by hand.
_ROUTING = (
    "Send to the desk by its bare name {bare} first. If SendMessage answers that the "
    "name is ambiguous or asks for a ref, call ListAgents once and send to the row "
    "{match}. If no agent by that name is listed, the desk has exited, the printed block "
    "is the handback, and a gate ask then waits for Jon in your own chat. A production "
    "ask goes to the desk as the structured block the work skill describes, and the desk "
    "answers with granted {key} or declined {key}, never with the approve word.")

_REPORT_BACK = (
    "The desk dispatching you is the session named {desk}. When you reach a gate question "
    "or a decision only Jon can make, send it to {bare} with the SendMessage tool as one "
    "short message and wait for the reply. " + _ROUTING + " At the end of the run, run "
    "report-outcome with "
    "--outcome succeeded or --outcome failed and a one line --note starting {key}: so the "
    "desk can match your outcome to its thread, then send your whole handback block to "
    "{bare} with SendMessage and print the same block in chat, first line {key}: "
    "succeeded or {key}: failed.")

# The same ask for a station Jon pasted by hand. It has no canvas control, so there is no
# report-outcome to run and the clause that asks for one is left out; the handback is
# still sent and still printed.
_REPORT_BACK_PASTED = (
    "The desk dispatching you is the session named {desk}. When you reach a gate question "
    "or a decision only Jon can make, send it to {bare} with the SendMessage tool as one "
    "short message and wait for the reply. " + _ROUTING + " At the end of the run, send "
    "your whole handback "
    "block to {bare} with SendMessage and print the same block in chat, first line {key}: "
    "succeeded or {key}: failed.")


def _report_text(template, desk, key):
    """A report-back template filled in, with the desk's bare name and how to find its row.

    desk may carry a bracketed ref after the name. SendMessage is tried on the bare name
    first, and only when it reports the name ambiguous does the station list agents and
    pick the row by that ref, so a desk with no ref is matched by its name alone.
    """
    bare, _, ref = desk.partition(" [")
    if ref:
        match = "whose bracketed ref is %s" % ref.rstrip("]")
    else:
        match = "whose name is %s" % bare
    return template.format(desk=desk, bare=bare, match=match, key=key)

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

# The generic house rules, true on any machine, each one paragraph on one line: a
# paragraph wrapped at a column pastes back wrapped, and these are read by a worker rather
# than by a person, so the wrapping only costs tokens and readability. Anything that names
# an employer's hosts, tables or tools is not here. It is in house.md in the site folder.
_SCRATCHPAD_RULE = (
    "Write temp files only inside your own subdirectory of the scratchpad directory "
    "named in your system prompt, and never into the repo. Make your own place under "
    "that directory: @item-folder@, and inside that a folder named for yourself, one "
    "short label you pick before you start and keep for the whole run. Two sessions "
    "have already collided over a shared root and one overwrote the other's query "
    "file.")

_ENCODED_COMMAND_RULE = (
    "Never run PowerShell with -EncodedCommand or with -ExecutionPolicy Bypass. A "
    "virus scanner reads either one as an attack and a person then has to answer for "
    "the alert. Write the script to a file in your scratchpad folder and run it with "
    "powershell -NoProfile -File and its full path. Name every scratch file for what "
    "it does, and never with attack, exploit, payload, redteam, pwn or bypass in the "
    "name, even when the work is adversarial testing.")

_NARROW_OUTPUT_RULE = (
    "Ask every command for the narrowest output that answers your question. A tool "
    "result stays in your context for every turn that follows it, so a full JSON dump "
    "you skim once is paid for many times over. Read a file with a line range rather "
    "than end to end, and pipe a long output through a filter before you look at it. "
    "This is about the size of what comes back, never about asking a narrower "
    "question: if the answer needs the whole thing, take the whole thing.")

_DRY_RUN_RULE = (
    "A parse only pre-check is not a dry run. A statement that parses can still be the "
    "wrong statement against the wrong rows, so never report something as verified "
    "because it compiled.")

# The generic rules by the marker a house.md places each one with, in the order a brief
# carries them when there is no house.md at all.
GENERIC_RULES = {
    "@house-scratchpad@": _SCRATCHPAD_RULE,
    "@house-encoded-commands@": _ENCODED_COMMAND_RULE,
    "@house-narrow-output@": _NARROW_OUTPUT_RULE,
    "@house-dry-run@": _DRY_RUN_RULE,
}
_RULE_MARKER = re.compile(r"@house-[a-z-]+@")


def house_text(path=None, required=None):
    """The house constraints: the generic rules, or a site's house.md laid over them.

    With no file at path, which is every machine with no site folder, the block is the
    generic rules in GENERIC_RULES order. A house.md is the whole block as that site wants
    it, in its own order: its paragraphs are carried as written, and a line holding only a
    marker from GENERIC_RULES is replaced by that rule, so the site says where each generic
    rule sits among its own and leaves out one it has written its own version of. The one
    rule a file cannot leave out is the scratchpad rule, which is added at the end when the
    file did not place it, because it carries the marker _house_for fills and a brief
    without it tells an agent nothing about where its temp files go.

    A file that is there and cannot be read raises rather than falling back to the generic
    rules. The company rules are the ones that keep a worker off production, and a brief
    that quietly lost them would read as a complete one. A marker this module does not
    know, or one that does not stand alone on its line, raises for the same reason a
    missing item folder marker does: it would go out to an agent as text.

    required says a missing or empty file is that same failure and not a machine with no
    site. It is read from desk.house_required in the site config when the caller passes
    nothing, and a site that has house rules sets it, so an install that copied the site
    file and lost the house file stops here instead of dispatching without them.
    """
    if required is None:
        required = bool(desksite.siteconfig.get("desk.house_required", False))
    generic = "\n\n".join(GENERIC_RULES.values())
    if path is None:
        return generic
    missing = ValueError(
        "the site config says this machine has house rules (desk.house_required) and %s "
        "is missing or empty, so every brief would go out without them and look "
        "complete; install the site folder again" % (path,))
    try:
        raw = Path(path).read_text(encoding="utf-8-sig")
    except (FileNotFoundError, NotADirectoryError):
        if required:
            raise missing
        return generic
    except (OSError, UnicodeError) as exc:
        raise ValueError(
            "the house rules file %s is there and could not be read (%s), and a brief "
            "without it would carry no company rule and look complete; repair or remove "
            "the file" % (path, exc))
    lines = []
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        word = line.strip()
        if _RULE_MARKER.fullmatch(word):
            if word not in GENERIC_RULES:
                raise ValueError(
                    "%s places %s, which is not a generic house rule; the markers are %s"
                    % (path, word, ", ".join(GENERIC_RULES)))
            lines.append(GENERIC_RULES[word])
        else:
            lines.append(line.rstrip())
    text = "\n".join(lines).strip("\n")
    if not text.strip():
        if required:
            raise missing
        return generic
    stray = _RULE_MARKER.search(text)
    if stray:
        raise ValueError(
            "%s carries %s inside a line of its own text; a marker places a rule only "
            "when it is the whole line, and left there it would go out to an agent as "
            "text" % (path, stray.group(0)))
    if _ITEM_FOLDER not in text:
        text = text + "\n\n" + _SCRATCHPAD_RULE
    return text


# The house constraints, carried by every brief and built once at import. desksite names
# the file, so a test points that name at its own copy before this module loads.
HOUSE = house_text(desksite.HOUSE_FILE)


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
    worktree path too: a run working in the .worktrees folder beside the repository is
    outside this root, so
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
        root = _segments(str(threads.concern_repo()))
        if parts[:len(root)] != root:
            raise ValueError(
                "%r is an absolute path outside %s, so nothing here can say which repo "
                "file it is and the ownership check would pass by not matching it; "
                "declare it relative to the repo root" % (path, threads.concern_repo()))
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
                brief, at, desk=None):
    """The one line pasted into a fresh terminal to start one run, /work included.

    This is the fallback route. The desk prints it only when the shim says canvas
    control is not available; otherwise canvas_line opens the run on the canvas with the
    same ask. The session starts in whatever directory Jon pastes the line into.

    desk is the name of the desk session. When it is passed the ask also carries the
    desk sentence, so a pasted station can send its gate questions and its handback to
    the desk with SendMessage as a canvas station does. Without it the ask is unchanged.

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
    ask = _ask(invoke, heading, brief)
    if desk is not None:
        if item is None:
            raise ValueError(
                "a launch line with a desk needs the thread key as item; the handback's "
                "first line leads with it, and None leaves the desk nothing to match")
        ask = _safe_in_a_name("a launch ask", _one_line("a launch ask", "%s %s" % (
            ask, _report_text(_REPORT_BACK_PASTED, _desk_name("desk", desk), item))))
    if item is not None:
        _bind(item)
    return 'claude -n "%s" %s "%s"' % (
        "_".join(parts), _tier(mechanical, deploys, published), ask)


def _ask(invoke, heading, brief):
    """The /work ask both lines carry: the one block of the saved brief the run reads.

    One helper for both routes, so the station on the canvas and the session Jon pastes
    are told exactly the same thing and a later edit to the wording cannot move one of
    them and not the other. The brief has to exist and hold the heading exactly once,
    because a pointer to nothing starts /work with no brief at all, and a pointer to a
    heading that appears twice leaves the session to pick either brief.
    """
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
    return ("%s brief: the block headed %s, starting at line %d, in %s. Read that block "
            "whole from that line and run it as the task."
            % (invoke, heading, at_lines[0], pointer))


def _tier_flags(tier):
    """The model alias and the effort word out of one tier string.

    Read off the string _tier returned rather than decided a second time, so the canvas
    line can never put a run on a model the launch line would not have chosen for the
    same brief. open-claude takes --model and has no effort flag, so the effort goes
    into the prompt as a sentence instead.
    """
    words = tier.split()
    flags = dict(zip(words[0::2], words[1::2]))
    if len(words) % 2 or set(flags) != {"--model", "--effort"}:
        raise ValueError(
            "the tier %r is not one --model and one --effort pair, so the canvas line "
            "cannot say which model or effort the run gets" % (tier,))
    return flags["--model"], flags["--effort"]


def _node_id(label, value):
    """One nodeterm node id, or a ValueError.

    A blank id is refused for the reason _one_line gives, and here it matters more than
    usual: NODETERM_NODE_ID read from an environment that does not carry it comes back
    empty, and a station told to report to an empty node reports to nobody while the
    desk waits for it.
    """
    text = _one_line(label, value)
    if not _NODE_ID.fullmatch(text):
        raise ValueError(
            "%s must be a nodeterm node id, letters, digits, '-' and '_' starting with a "
            "letter or digit, as in term-mvb1ne2c-a38e101c (got %r)" % (label, value))
    return text


def _desk_name(label, value):
    """The name of the desk session, or a ValueError.

    SendMessage reaches a bare name that matches one live session exactly, so the name
    is checked against the charset the prompt can carry whole: 1 to 64 letters, digits,
    '-', '_' or '.'. A blank name is refused for the reason _one_line gives, since a
    station told to message nobody waits on a reply that never comes.
    """
    text = _one_line(label, value)
    if not _DESK_NAME.fullmatch(text):
        raise ValueError(
            "%s must be a session name, a letter or digit then letters, digits, '-', '_' "
            "or '.', up to 64, optionally followed by ' [' and six hex characters and "
            "']', as in project-20 (got %r)" % (label, value))
    return text


def _node_ids(label, value):
    """The stations an armed open waits on, as a list of node ids, or a ValueError.

    A bare string is refused rather than iterated, for the reason _file_list gives: one
    id passed where a list belongs iterates as single characters, and each character of
    term-mvb1ne2c is a valid node id on its own, so the open would arm against a dozen
    stations that do not exist rather than the one that does. An empty list is refused
    because it waits on nothing, which is --run-now said less clearly, and nodeterm
    names at most 16 stations on one open.
    """
    if isinstance(value, str):
        raise ValueError(
            "%s must be a list of node ids, not one string; a string iterates as single "
            "characters and each one would be read as a station (got %r)" % (label, value))
    try:
        items = list(value)
    except TypeError:
        raise ValueError("%s must be a list of node ids (got %r)" % (label, value))
    if not items:
        raise ValueError(
            "%s may not be empty; an open that waits on no station is --run-now, so pass "
            "None for that" % (label,))
    if len(items) > _AFTER_SUCCESS_MAX:
        raise ValueError(
            "%s names %d stations and nodeterm takes at most %d on one open"
            % (label, len(items), _AFTER_SUCCESS_MAX))
    return [_node_id("%s entry %d" % (label, index + 1), item)
            for index, item in enumerate(items)]


def _request_id(key, title, date, token):
    """<key>-<label>-<MMDD>-<token>, cut to the nodeterm limit and checked against it.

    The id is what makes a retry safe. nodeterm remembers it per node for 24 hours and
    answers a repeat with the first reply, so a reply lost to a timeout is retried with
    the same saved line and opens nothing new, while a fresh id would open a second
    station on the same brief. The label is only there so a person reading the id can
    tell which run it is; the key and the token carry the identity, so the label is the
    part that gets cut when the whole would pass 64 characters, and it drops out
    entirely when the key leaves no room for it or the title has no letters or digits.
    A key too long to fit even alone is cut too, never refused.
    """
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise ValueError(
            "a request id token must be letters and digits, as secrets.token_hex(3) "
            "gives, so the id stays inside the nodeterm charset (got %r)" % (token,))
    stamp = "%02d%02d" % (date.month, date.day)
    tail = "-%s-%s" % (stamp, token)
    # A thread key has no length limit and a request id does, so a long slug is cut
    # rather than refused: refusing left the desk with a valid thread and no route to
    # open it, since only the unavailable text sends it to the launch line. The token
    # carries the uniqueness, and the station's note still leads with the whole key.
    key = key[:max(_REQUEST_ID_MAX - len(tail), 1)].rstrip("-._:") or key[:1]
    fixed = key + tail
    label = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    room = _REQUEST_ID_MAX - len(fixed) - 1
    label = label[:max(room, 0)].strip("-")
    request = "%s-%s-%s-%s" % (key, label, stamp, token) if label else fixed
    if not _REQUEST_ID.fullmatch(request):
        raise ValueError(
            "the request id %r is not 1 to 64 letters, digits, '.', '_', ':' or '-' "
            "starting with a letter or digit, so nodeterm would refuse it and open "
            "nothing; the thread key is the part that broke it" % (request,))
    return request


def canvas_line(item, date, title, mechanical=None, deploys=False, published=False, *,
                brief, at, desk, after_success=None, token=None):
    """The one line the desk runs to open a run as a station on the nodeterm canvas.

    It is sh on the shim, with CANVAS_ENV set for that one command, calling open-claude
    with the model, the concern's checkout as cwd (threads.concern_repo()), a request id,
    the prompt, and --run-now last, which the shim requires because an older shim reads
    the token after a flag as that flag's value. The prompt is the same ask launch_line
    carries, then the effort sentence, then the report-back sentence naming the desk, so
    the station starts in /work on the same block of the same brief.

    item is the thread key and None is refused. launch_line takes None for a dispatch
    with no thread; this line cannot, because the request id and the note the station
    reports with both lead with the key, and a station with no key reports a row the
    desk has no thread to match against.

    The model comes from the same _tier call as launch_line, CEILING giving opus and
    MECHANICAL giving sonnet, and the effort word from the same tier string. desk is the
    name of the desk's own session and is required, since it is the session the station
    sends to; it is 1 to 64 letters, digits, '-', '_' or '.', else ValueError. token defaults to six random
    hex characters and is injectable so a test can pin the id.

    after_success, when given, is the list of stations this one waits on, and the line
    then carries --after-success with those ids in place of --run-now, because nodeterm
    refuses the two together. The station is created at once and starts only when
    every named station has run report-outcome with --outcome succeeded.

    Every character that changes a double quoted argument is refused in the prompt
    rather than escaped, by the same test the launch name uses: the line is written to
    a file and run by sh, and an escape that read correctly in one shell would be the
    one place the prompt arrived different from what was saved.
    """
    if item is None:
        raise ValueError(
            "a canvas line needs the thread key as item; the request id and the note the "
            "station reports with both lead with it, and None leaves the desk nothing to "
            "match the station's row against")
    date = _a_date("a launch date", date)
    title = _safe_in_a_name("a launch title", _one_line("a launch title", title))
    heading = _heading(at)
    key = _safe_in_a_name("a work item", _one_line("a work item", item))
    desk = _desk_name("desk", desk)
    waits = None if after_success is None else _node_ids("after_success", after_success)
    request = _request_id(key, title, date,
                          secrets.token_hex(3) if token is None else token)
    model, effort = _tier_flags(_tier(mechanical, deploys, published))

    prompt = "%s Run at %s effort. %s" % (
        _ask("/work %s" % key, heading, brief), effort,
        _report_text(_REPORT_BACK, desk, key))
    prompt = _safe_in_a_name("a canvas prompt", _one_line("a canvas prompt", prompt))
    if not prompt.startswith("/work"):
        raise ValueError(
            "a canvas prompt has to start with /work or the station starts an ordinary "
            "session that writes no run record (got %r)" % (prompt[:40],))
    cwd = _safe_in_a_name("the concern repo", _one_line(
        "the concern repo", threads.concern_repo().as_posix()))
    start = "--run-now" if waits is None else "--after-success %s" % ",".join(waits)
    _bind(key)
    if not SHIM:
        return _no_canvas_line()
    return '%s sh "%s" open-claude --model %s --cwd "%s" --request-id %s --prompt "%s" %s' % (
        CANVAS_ENV, SHIM, model, cwd, request, prompt, start)


def _no_canvas_line():
    """What canvas_line and plain_line return on a machine with no canvas shim.

    Run with sh, it prints CANVAS_UNAVAILABLE to stderr and exits 1, which is what the
    shim's own guard does in a session with no canvas control. The desk already reads that
    text as the one answer that sends it to the launch line, so a machine with no nodeterm
    takes the same route as a plain terminal on a machine that has it, and no caller has
    to test for the difference. Every check the real line makes has already run by the
    time this is returned, and the thread is bound, as it is on that route today.
    """
    return 'echo "%s (%s)." >&2; exit 1' % (CANVAS_UNAVAILABLE, desksite.NO_CANVAS)


# Characters refused anywhere in a plain session's prompt. The desk used to hand a plain
# session its whole brief through open-claude --prompt-file, and on 2026-11-03 nodeterm
# cut two of those prompts at a double quote, so neither session saw its handback section
# (jebskills#19). The prompt is therefore one short line pointing at the brief, and the
# line passes through sh on the desk side and then through whatever shell nodeterm types
# it into, PowerShell by default. Each character here either ends a quoted argument in
# one of those shells (the three quote marks, and the typographic quotes PowerShell also
# reads as quotes), expands into something else (the dollar sign, the backtick, the
# percent sign in cmd, the exclamation mark in an interactive bash), escapes the next
# character (the backslash on sh, the caret in cmd) or ends or redirects the command (the
# semicolon, the ampersand, the pipe and the angle brackets). Any character outside
# printable ASCII is refused as well, which takes in every line break and control
# character and leaves no lookalike to slip a quote through.
_UNSAFE_IN_A_PLAIN_PROMPT = "\"'`$%;&|<>^\\!" + "".join(
    chr(code) for code in (0x2018, 0x2019, 0x201A, 0x201B, 0x201C, 0x201D, 0x201E, 0x201F))

# What open-claude --model takes on a plain line: an alias such as opus or a model id such
# as claude-opus-5-5. Anything else fails inside the session on its first turn rather than
# at open time, so a typo is refused here instead.
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")

_PLAIN_ASK = ("Read and follow {brief} with the Read tool, then send the handback it names "
              "to {desk}.")

# The only path shapes a plain line carries: a drive letter, then segments of letters,
# digits, '.', '_', '~' and '-'. Checking characters alone let words through, so a folder
# named with a space and a sentence could rewrite who the handback goes to, and a space
# then '@' reads to the session as a file mention. The drive letter keeps out device
# paths (//?/ and //./) and UNC paths, which the existence check would otherwise send to
# a network host. '~' stays because 8.3 short names carry it, as the scratchpad path does
# before it is resolved.
_BRIEF_PATH = re.compile(r"[A-Za-z]:(?:/[A-Za-z0-9._~-]+)+")
_CWD_PATH = re.compile(r"[A-Za-z]:(?:/[A-Za-z0-9._~-]+)*/?")


def _plain_path(label, value, shape):
    """The path as the slashed text a plain line carries, or a ValueError.

    A str or a Path is taken; anything else, a str subclass included, is refused, since
    its __str__ is what would be printed. Surrounding whitespace and line breaks are
    refused rather than trimmed, the characters are checked by _plain_safe so the error
    names the one that failed, and the whole is then held to shape.
    """
    if type(value) is not str and not isinstance(value, PurePath):
        raise ValueError("%s must be a str or a Path (got %s %r)"
                         % (label, type(value).__name__, value))
    raw = str(value)
    _one_line(label, raw)
    if raw != raw.strip():
        raise ValueError(
            "%s may not start or end with whitespace; it would be dropped from the line "
            "and name a different place (got %r)" % (label, raw))
    text = PureWindowsPath(raw).as_posix()
    _plain_safe(label, text)
    if not shape.fullmatch(text):
        raise ValueError(
            "%s must be an absolute path on a drive letter whose segments are letters, "
            "digits, '.', '_', '~' and '-' only, so nothing in it reads as words, a "
            "mention or a network path (got %r)" % (label, text))
    return text


def _plain_safe(label, text):
    """The text back again, or a ValueError naming every character that would not survive.

    Refused rather than escaped, for the reason canvas_line gives: the line is run by sh
    and then retyped by nodeterm into another shell, and an escape that reads correctly in
    one of them is the place the prompt arrives different from what was written. A run of
    two spaces is refused too, because nodeterm collapses every run of whitespace in a
    prompt to one space, so a path holding two would arrive naming a file that does not
    exist.
    """
    bad = sorted(set(char for char in text
                     if char in _UNSAFE_IN_A_PLAIN_PROMPT
                     or not (0x20 <= ord(char) <= 0x7E)))
    if bad:
        raise ValueError(
            "%s may not contain %s; the prompt passes through sh and then the shell "
            "nodeterm types it into, where those characters end the argument, expand, "
            "escape or start another command, and the session gets a different prompt "
            "from the one written (got %r)"
            % (label, ", ".join(repr(char) for char in bad), text))
    if "  " in text:
        raise ValueError(
            "%s may not contain two spaces in a row; nodeterm collapses whitespace in a "
            "prompt, so the session would read a different text (got %r)" % (label, text))
    return text


def plain_line(brief, *, model, request_id, desk, group=None, cwd=None,
               after_success=None):
    """The one line the desk runs to open a plain session, one that is not /work.

    It is sh on the shim with CANVAS_ENV set, calling open-claude with the model, either
    --group naming the worktree group the session opens into or --cwd naming its working
    directory, the request id, and a prompt of one line telling the session to Read the
    brief file and send the handback it names to the desk. It ends with --run-now, or
    --after-success with one station id in place of it, since nodeterm refuses the two
    together.

    This is the only route for a plain session. Passing the whole brief with --prompt-file
    let nodeterm cut the prompt at some double quotes on 2026-11-03, and two sessions never
    saw their handback section; a one line prompt with no shell characters in it always
    arrived whole, so the brief stays in its file and the session reads it with the Read
    tool.

    brief is the absolute path of a .md file that exists. desk is the desk session's name,
    with or without the bracketed ref ListAgents shows, as in project-e3 [2520b7]. Exactly
    one of group and cwd is given: group is a nodeterm node id, and cwd is an absolute
    directory that exists. request_id follows the nodeterm rule, and a retry passes the
    same one so nodeterm replays the first reply rather than opening a second session.

    Every value placed on the line is refused, never repaired, when it carries a character
    in _UNSAFE_IN_A_PLAIN_PROMPT or anything outside printable ASCII. Nothing is written:
    unlike canvas_line, no thread is bound, because a plain session runs no /work and the
    gate has nothing to bind it to.
    """
    # Each value that goes on the line has to be a plain str, checked by exact type. A str
    # subclass passes every regex on its real characters and is then printed by %s through
    # its own __str__, which the falsifier pass of 2026-11-03 used to put a second command
    # on the line through model, request_id, group and after_success.
    for label, value in (("model", model), ("request_id", request_id), ("desk", desk),
                         ("group", group), ("after_success", after_success)):
        if value is None and label in ("group", "after_success"):
            continue
        if type(value) is not str:
            raise ValueError("%s must be a plain str (got %s %r)"
                             % (label, type(value).__name__, value))
        if value != value.strip():
            raise ValueError(
                "%s may not start or end with whitespace; it would be trimmed rather than "
                "used as written (got %r)" % (label, value))

    pointer = _plain_path("brief", brief, _BRIEF_PATH)
    path = threads.Path(pointer)
    if path.suffix.lower() != ".md":
        raise ValueError(
            "brief must be a .md file, the saved brief the session reads (got %r)" % (pointer,))
    if not path.is_file():
        raise ValueError(
            "brief %s does not exist, so the session would start with nothing to read; "
            "write the brief first" % (pointer,))
    # An 8.3 short name or an alternate data stream can pass the suffix test on the name
    # as written while naming something else, so the file is resolved to its long name
    # and that form is checked again and is the one the prompt carries.
    pointer = _plain_path("brief", path.resolve(strict=True), _BRIEF_PATH)
    if threads.Path(pointer).suffix.lower() != ".md":
        raise ValueError(
            "brief resolves to %s, which is not a .md file" % (pointer,))

    _plain_safe("desk", desk)
    desk = _plain_safe("desk", _desk_name("desk", desk))

    if not _MODEL.fullmatch(model):
        raise ValueError(
            "model must be an alias or model id, letters, digits, '.', '_' and '-', as in "
            "opus or claude-opus-5-5 (got %r)" % (model,))
    if not _REQUEST_ID.fullmatch(request_id):
        raise ValueError(
            "request_id must be 1 to 64 letters, digits, '.', '_', ':' or '-' starting "
            "with a letter or digit, or nodeterm refuses it and opens nothing (got %r)"
            % (request_id,))

    if (group is None) == (cwd is None):
        raise ValueError(
            "pass exactly one of group and cwd; group opens the session in a worktree "
            "group's directory and cwd names one, and nodeterm takes one place to start")
    if group is not None:
        place = "--group %s" % _node_id("group", group)
    else:
        where = _plain_path("cwd", cwd, _CWD_PATH)
        if not threads.Path(where).is_dir():
            raise ValueError("cwd must be a directory that exists (got %r)" % (where,))
        place = '--cwd "%s"' % _plain_path(
            "cwd", threads.Path(where).resolve(strict=True), _CWD_PATH)

    if after_success is None:
        start = "--run-now"
    else:
        start = "--after-success %s" % _node_id("after_success", after_success)

    prompt = _plain_safe("a plain prompt", _one_line(
        "a plain prompt", _PLAIN_ASK.format(brief=pointer, desk=desk)))
    if not SHIM:
        return _no_canvas_line()
    return '%s sh "%s" open-claude --model %s %s --request-id %s --prompt "%s" %s' % (
        CANVAS_ENV, SHIM, model, place, request_id, prompt, start)


def _bind(key):
    """Tell the gate which concern this thread's run belongs to, before the line goes out.

    The desk writes the binding because it has no run record and so is not gated, and the
    run cannot pick its own concern. Writing the live store needs WORK_STATE_REAL=1, which
    threads.bind_key sets for the call and restores, since this process is the one that
    means to write.
    """
    threads.bind_key(key)


def _listed(names):
    """Names as prose: one, two joined by and, or a comma list ending in and."""
    names = [str(name) for name in names]
    if len(names) < 2:
        return "".join(names)
    return "%s and %s" % (", ".join(names[:-1]), names[-1])


def _gate_sentences():
    """What the gate does with a write, said from the same site config the gate reads.

    The hosts are production.hosts, the ones relaxed by readers are
    production.preprod_hosts, and production.always names the schemas on a host that stay
    production whatever the closure says. Reading them here rather than writing the names
    into the sentence is what keeps the brief and the gate from telling a worker two
    different things after the site file changes. The first host that is not relaxed is
    named and the rest are called every other production host, since a worker needs the
    rule and one example of it rather than the list.

    With no production host configured, which is a machine with no site file, the gate
    has no host to class a write by, and the paragraph says that.
    """
    config = desksite.siteconfig
    hosts = [str(host) for host in config.get("production.hosts", []) or []]
    relaxed = [str(host) for host in config.get("production.preprod_hosts", []) or []]
    always = config.get("production.always", {}) or {}
    out = ["The gate classes a write by where it lands."]
    if not hosts:
        out.append("No production host is configured on this machine, so no write is "
                   "production because of the host it lands on and a declaration has "
                   "nothing to lift.")
        return out
    if relaxed:
        out.append(
            "Only %s %s relaxed by readers: the gate checks the catalog closure for "
            "report facing readers, and an object nobody reads there is pre-production "
            "and needs no word." % (_listed(relaxed), "is" if len(relaxed) == 1 else "are"))
    else:
        out.append("No host is relaxed by readers.")
    held = ["the %s schema on %s" % (_listed(schemas), host)
            for host, schemas in always.items() if schemas]
    rest = [host for host in hosts if host not in relaxed]
    if rest:
        held.append("everything on %s" % rest[0])
    if len(rest) > 1:
        held.append("every other production host")
    if held:
        subject = _listed(held)
        out.append("%s%s is production always, whatever the closure says."
                   % (subject[:1].upper(), subject[1:]))
    if relaxed:
        out.append(
            "A declaration below only lifts a closure that could not be measured, and "
            "readers always win, so an object with a report facing reader stays "
            "production.")
    return out


def _production_block():
    """The production paragraph and the live pre-production declarations, as prose."""
    lines = []
    for entry in threads.preproduction():
        if entry.get("expired"):
            continue
        lines.append("%s %s is pre-production until %s: %s"
                     % (entry["host"], entry["schema"], entry["until"], entry["note"]))
    if not lines:
        lines = ["no declarations"]
    return (
        " ".join(_gate_sentences())
        + " The desk has already bound the concern "
        "to this item, so your run record passes nothing for it. Declarations this "
        "concern has made:\n\n"
        + "\n".join(lines))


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

    blocks = [heading + "\nconcern: %s" % threads.concern(), task_text,
              "## House constraints", _house_for(item), "## Production",
              _production_block(), "## Files this run owns"]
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
