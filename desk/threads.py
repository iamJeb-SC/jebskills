r"""The thread store the desk foreman skill reads and writes.

A thread is one long-running concern, keyed by a work item number or a slug for
something that has not been given one yet, e.g. AB#94266 or scone-alerting. Its file
lives at <desk root>/threads/<key>.md and carries four fixed headings in a fixed order:
Rulings, Traps, Waiting on me and Blocked on a person. Beside the threads folder sits
status.md, the running log of screens the desk printed for that concern.

State lives outside any checkout, in DESK_ROOT, one folder per concern. The root is the
DESK_ROOT environment variable when it is set, else desk.root in the site config, else the
desk folder under the home folder. A concern is one desk's
worth of state, and each holds a concern.json naming the repository its stations run in.
Several desks can run at once because each one calls use(concern) for its own folder
and no two share a file. There is no default concern: root() raises until use or
open_concern has been called, so a desk that forgot to pick one fails loudly instead of
writing into somebody else's folder.

Waiting on me and Blocked on a person are two queues and not one, which is why the
fourth heading exists rather than everything unfinished sharing the third. A ruling the
foreman owes is his own to make and its clock is his own; a role assignment somebody
else has to grant is a person to chase, and the difference between asked nine days ago
and asked nobody yet is the whole content of that row. The open screen prints them as
DECISIONS and OUTSIDE, and one section holding both could not fill either.

Above the first heading the file carries its own status, being one line reading
`Opened YYYY-MM-DD` and, once the thread ends, one reading `Closed YYYY-MM-DD`. Both
live in the preamble the parser already carried through untouched, so a hand-written
title above them survives and so do they. The dates are in the file rather than taken
off the filesystem because every write here goes through write_text_atomic, which
replaces the destination with a fresh temp file, so a thread's creation time on disk is
really the time of its last write and would age every thread at zero days. A file this
module did not create carries no stamp, and list_threads answers None for it rather
than guessing a date.

Closing is what makes the set of open threads a finite thing to print. A thread file
persists after the work ends, so without a mark the morning screen would enumerate
every thread the desk has ever opened. There is no reopen: a thread is closed once and
the line is one a person can delete by hand if it was closed by mistake, which is the
honest tool for a mistake that should be rare rather than a second state machine.

DESK_ROOT is a module level path so a test can monkeypatch it: every function below
reads the bare name at call time rather than closing over a value taken at import time,
so rebinding threads.DESK_ROOT and calling open_concern redirects every path this module
computes.

Mirrors the work suite in its import shape: there is no __init__.py at the package
root, so pytest inserts this directory onto sys.path and `import threads` resolves
threads.py directly, the same way `import run_record` resolves there. Module names
across the two directories stay distinct on purpose.

A ruling's inputs live inside a fenced code block so the repository's prose lint, which
forbids a bullet list carrying numbers dressed as prose, leaves them alone; the block
holds one `name = value, measured YYYY-MM-DD` line per input. Traps and the blocked
list are plain one-line bullets with no numbers to protect. Nothing here writes over
part of a file it did not touch: append_ruling and append_trap always read the whole
file, add one entry to the section they own, and rewrite the whole file, so a thread
picked up after weeks away still opens intact.

Every one of those entries is a single line, so a line break inside a ruling's text, a
trap's text or an input's name, value or measured date is refused with a ValueError
before anything reaches disk. Escaping the break and unescaping it on read would round
trip too, but it would put a literal \n into a file whose whole point is that a person
opens it and reads it, and it would leave a second transformation sitting between what
the caller passed and what the file says. Refusing is loud, and the behaviour it
replaces was silent: the entry was written, then read_thread dropped it with no
exception, and an embedded line that happened to read `## Traps` moved every entry
after it under the wrong heading.

The same rule reaches further than line breaks. Every entry is handed to the reader
that will parse it on the way back in, and refused unless what comes back equals what
the caller passed, so a measured date of "09/01/2026", an empty value and an input
name that begins with three backticks are all refused rather than written and then
quietly dropped. The reader itself is the authority, not a pattern that models part of
it: modelling _INPUT_LINE alone let a fence-shaped name through, because _parse_rulings
tests _is_fence before it tests _INPUT_LINE. Section splitting treats the three
headings as hard boundaries that bound any fence, which is what keeps an unbalanced
fence in a hand-edited file from swallowing the two sections after it, and anything
written above the first heading is carried through rather than dropped.

A key is one path segment, letters, digits, dot, dash and underscore, and lowercased.
Lowercasing is the honest answer on the only platform this runs on: Windows compares
file names case insensitively, so `Scone` and `scone` are one file whatever this module
believes, and a case sensitive story would only have meant read, write and adopt each
guessing at a different one. The character set is ASCII, so lowercasing here matches
what the filesystem does exactly rather than approximately.
"""

import contextlib
import datetime as dt
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import warnings
from pathlib import Path

import desksite

# How far above the package a .git may sit and still be read as this package's own
# checkout. Three covers both layouts in use, <repo>/desk and <repo>/_Tooling/desk, with
# one level of slack. Anything deeper is a copy that wandered, not a layout.
NEAR = 3


def find_repo_root(start=None):
    """The checkout this package sits in, found by the .git marker close above it.

    Nothing in the package calls it now. impact.py used it to find the SQL catalog and
    takes catalog.repo from the site config instead, since the checkout this code lives in
    is no longer the one that holds the catalog. It is kept for a caller that needs the
    package's own checkout, and it plays no part in where desk state is stored. A marker
    within NEAR levels
    is the root; one only further up means the package is sitting inside a checkout it
    does not belong to, which raises; no marker anywhere falls back to three parents up.
    """
    here = Path(start).resolve() if start else Path(__file__).resolve()
    parents = list(here.parents)
    for parent in parents[:NEAR]:
        if (parent / ".git").exists():
            return parent
    for parent in parents[NEAR:]:
        if (parent / ".git").exists():
            raise RuntimeError(
                "the desk is at %s, %d levels inside the checkout rooted at %s; move it "
                "to <repo>/desk or <repo>/_Tooling/desk before use"
                % (here.parent, parents.index(parent), parent))
    return here.parent.parent.parent


# Resolved absolute at import, so a later chdir cannot move where the state lives. The
# DESK_ROOT environment variable wins, then desk.root in the site config, then the desk
# folder under the home folder; siteconfig.desk_root reads them in that order.
DESK_ROOT = desksite.siteconfig.desk_root().resolve()

# A letter or digit first, so a name cannot start with a hyphen and read as a flag.
_CONCERN = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_ACTIVE = None

RULINGS = "## Rulings"
TRAPS = "## Traps"
WAITING = "## Waiting on me"
BLOCKED = "## Blocked on a person"
HEADINGS = (RULINGS, TRAPS, WAITING, BLOCKED)

_RULING_HEAD = re.compile(r"^- (.*) \(dated (\d{4}-\d{2}-\d{2})\)$")
_INPUT_LINE = re.compile(r"^  (.+) = (.+), measured (\d{4}-\d{2}-\d{2})$")
_ITEM_LINE = re.compile(r"^- (.*)$")
# The dated form of an item line, which is what append_decision and append_blocked now
# write. Same shape as a ruling head on purpose, so the three dated sections of a thread
# file read the same way to a person opening it.
_DATED_ITEM = re.compile(r"^- (.*) \(dated (\d{4}-\d{2}-\d{2})\)$")
_OPENED_LINE = re.compile(r"^Opened (\d{4}-\d{2}-\d{2})$")
_CLOSED_LINE = re.compile(r"^Closed (\d{4}-\d{2}-\d{2})$")
_FENCE = re.compile(r"^\s*(?:```|~~~)")
# Matched with fullmatch, never with match: an anchored $ also matches just before a
# trailing newline, so "abc\n" and "con\n" both passed as keys and read as neither the
# abc thread nor an error, and the write died as an OSError from the filesystem.
_KEY = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")

_INPUT_KEYS = ("name", "value", "measured")

# Half a second at most for a refusal that can still clear, which is the only kind that
# reaches the loop at all: a destination that cannot be written is raised on the first
# look instead. The budget is what a reader holding the file needs, plus room for the
# scheduler; at a tenth of a second one append in roughly 1,400 still lost the race and
# raised, which is a flake rather than a fault but the wrong answer either way. It is
# never an unbounded loop, and half a second is inside what a person waits for a refusal.
_REPLACE_ATTEMPTS = 50
_REPLACE_PAUSE = 0.01

# Ten seconds at most for the lock, which is a different budget for a different thing: a
# writer queued behind other writers is waiting for work that is really happening, so the
# bound only has to be shorter than a person's patience and longer than a real queue.
_LOCK_ATTEMPTS = 1000
_LOCK_PAUSE = 0.01

# Half a second of contention before a waiter asks whether the holder is still alive, and
# it asks exactly once. Asking on every turn of the loop is what made the check cost more
# than the thing it fixed: with four threads appending forty traps each, a liveness probe
# per attempt turned a suite that ran in seconds into one that ran for 487, and 157 of the
# 160 appends then timed out rather than queueing. Contention that clears in half a second
# is a real writer ahead of you, so the question is only worth asking after that.
_LOCK_STALE_AFTER = 50

# Reserved on Windows with any extension, so threads/con.md is the console rather
# than a file: the write appears to succeed and the thread is simply never there.
_RESERVED = frozenset(
    ["con", "prn", "aux", "nul"]
    + ["com%d" % n for n in range(1, 10)]
    + ["lpt%d" % n for n in range(1, 10)])

# Every character str.splitlines breaks on, not just \n, because a lone \r or a U+2028
# would split a line in two on the way back in exactly the same way.
_LINE_BREAKS = "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"


def _is_fence(line):
    """True for a line that opens or closes a fenced block, indented or not.

    The ruling input block is written indented two spaces, so a bare equality test
    against three backticks misses it and leaves the parser blind to the one fence this
    module writes on purpose.
    """
    return bool(_FENCE.match(line))


def _one_line(label, value):
    """The value as the single line it will be written as, or a ValueError.

    A non string is refused rather than formatted. Coercing it with %s meant a value of
    None was written as the word None and read back as the word None, so a caller who
    had simply passed the wrong thing got a plausible looking entry instead of an
    error, and nothing downstream could tell the mistake from a deliberate note.
    """
    if not isinstance(value, str):
        raise ValueError(
            "%s must be a string; %r would be written as the text %r and read back as "
            "that text rather than as what was passed" % (label, value, "%s" % (value,)))
    text = value
    if text == "":
        raise ValueError(
            "%s may not be empty; an empty entry reads back as nothing worth having and "
            "an empty input field does not read back at all" % (label,))
    for char in _LINE_BREAKS:
        if char in text:
            raise ValueError(
                "%s may not contain a line break; a thread entry is one line, and an "
                "embedded break is either dropped on read or moves the entries after it "
                "under the wrong heading (got %r)" % (label, text))
    return text


def _reads_back_as(label, lines, reader, expected):
    """The entry's lines back again, or a ValueError if the reader returns anything else.

    The reader that will parse the entry is the only honest test of whether the entry
    can be parsed. An earlier version of this guard modelled _INPUT_LINE instead, and
    the model was wrong in a way the pattern could not show: _parse_rulings tests
    _is_fence before it tests _INPUT_LINE, so an input named with three backticks wrote
    a line the guard called perfect and the reader treated as a fence, dropping that
    input and flipping fence state so the rest of the block went with it. Three of
    three inputs written, one read back, no exception. Running the real reader over the
    real lines cannot drift from the reader that way, and it costs one parse of one
    entry per write.
    """
    got = reader(list(lines))
    if got != expected:
        raise ValueError(
            "%s does not read back as it was written and would be dropped or corrupted "
            "silently; %r reads back as %r rather than %r"
            % (label, list(lines), got, expected))
    return list(lines)


def _check_concern(name):
    if not isinstance(name, str) or not _CONCERN.fullmatch(name):
        raise ValueError(
            "a concern name is 1 to 32 lowercase letters, digits and hyphens, starting "
            "on a letter or digit (got %r)" % (name,))
    if name in _RESERVED:
        raise ValueError(
            "%r is a reserved device name on Windows, so a folder of that name cannot be "
            "made; pick another concern name" % (name,))
    return name


def _active_marker():
    """The file that carries the active concern across processes.

    Each desk command is a fresh process, so a module variable alone is lost between
    commands. The marker is keyed by the session id the harness sets, else the parent
    process id it sets, else the word default.
    """
    who = (os.environ.get("CLAUDE_CODE_SESSION_ID") or os.environ.get("CLAUDE_PID")
           or "default")
    who = re.sub(r"[^A-Za-z0-9._-]", "_", who)
    return DESK_ROOT / ".active" / ("%s.txt" % who)


# How long git may take to make the desk root a repository before the desk opens without
# one. An init writes a handful of small files, so anything near this is a program that
# has hung rather than one that is working.
_GIT_INIT_SECONDS = 30


def _git():
    """The git program, looked for the way the package looks for Git Bash's own tools.

    A function rather than a constant so the path is read when it is needed, and so a
    test can rebind it to a program that is not there.
    """
    return desksite.git_tool("git")


def _ensure_repository():
    """Make the desk root a git repository when it is not one, and say why if it could not.

    The check and the close commit a concern with git run against the desk root. In a
    folder that is not a repository the status that decides whether there is anything to
    commit prints its error on stderr and nothing on stdout, which reads as nothing to
    commit, so on a machine whose root was made as a plain folder every check skipped its
    commit without a word and the close then failed.

    A root that has a .git, which is every desk that existed before this function did, is
    answered by one look at the disk and nothing else happens to it. Otherwise git init
    runs there once. Nothing is configured: no name, no email, no remote and no branch
    name, because those are the person's own to set.

    Returns None when the root is a repository, already or as of this call, and otherwise
    one line saying what stopped git. It never raises, because a desk with no repository
    can still plan, dispatch and read; the one thing it cannot do is commit.

    Git runs with every GIT_ variable of the parent left out, the way the hands probe runs
    it, since a GIT_DIR in the parent would have init make that directory and not this one.
    """
    marker = DESK_ROOT / ".git"
    if marker.exists():
        return None
    program = _git()
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        done = subprocess.run([program, "-C", str(DESK_ROOT), "init", "-q"],
                              capture_output=True, env=env, shell=False,
                              stdin=subprocess.DEVNULL, timeout=_GIT_INIT_SECONDS)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return "%s could not run (%s)" % (program, exc)
    if done.returncode != 0 or not marker.exists():
        said = (done.stderr or b"").decode("utf-8", errors="replace").strip()
        first = said.splitlines()[0] if said else "no message"
        return "%s init exited %s: %s" % (program, done.returncode, first)
    return None


def use(concern):
    """Make one concern's folder the active root, and return it.

    The folder and its concern.json have to exist already. A desk that names a concern
    nobody opened gets told how to open it rather than a folder created behind its back.

    Every desk start comes through here, open_concern included, so this is also where a
    desk root that is not a git repository yet is made one. A root that could not be made
    one still opens, with a warning that says why and what to run by hand.
    """
    global _ACTIVE
    name = _check_concern(concern)
    folder = DESK_ROOT / name
    if not folder.is_dir() or not (folder / "concern.json").is_file():
        raise RuntimeError(
            "no concern %r under %s; call threads.open_concern(%r, repo) to create it"
            % (name, DESK_ROOT, name))
    _ACTIVE = folder.resolve()
    write_text_atomic(_active_marker(), name + "\n")
    problem = _ensure_repository()
    if problem:
        warnings.warn(
            "the desk root %s is not a git repository and could not be made one: %s. The "
            "desk is open, but the check and the close cannot commit until git init has "
            "been run in that folder." % (DESK_ROOT, problem), stacklevel=2)
    return _ACTIVE


def root():
    """The active concern's folder, or a RuntimeError when none has been chosen.

    With no concern chosen in this process it reads the marker use() left for this
    session, validates the name and the folder, and adopts it.
    """
    global _ACTIVE
    if _ACTIVE is None:
        try:
            name = _active_marker().read_text(encoding="utf-8").strip()
            folder = DESK_ROOT / _check_concern(name)
        except (OSError, ValueError):
            raise RuntimeError("call threads.use(concern) first")
        if not folder.is_dir() or not (folder / "concern.json").is_file():
            raise RuntimeError("call threads.use(concern) first")
        _ACTIVE = folder.resolve()
    return _ACTIVE


def _folder(concern=None):
    """The folder a reader works in: the active concern's, or a named one read directly.

    None is today's behaviour exactly, the active concern through root(). A named concern
    resolves straight to its folder under DESK_ROOT and touches nothing else: it never calls
    use, never assigns _ACTIVE and writes no marker, so a process with no session of its
    own, such as the desk board, can read any concern without becoming its desk. A name
    nobody opened raises the same way use does, rather than reading as an empty concern.
    """
    if concern is None:
        return root()
    name = _check_concern(concern)
    folder = DESK_ROOT / name
    if not folder.is_dir() or not (folder / "concern.json").is_file():
        raise RuntimeError(
            "no concern %r under %s; call threads.open_concern(%r, repo) to create it"
            % (name, DESK_ROOT, name))
    return folder.resolve()


def open_concern(concern, repo):
    """Create a concern's folder, its threads folder and its concern.json, then use it.

    repo is the checkout the concern's stations run in and is stored as an absolute path.
    An existing folder is refused so one desk cannot overwrite another's concern.
    """
    name = _check_concern(concern)
    folder = DESK_ROOT / name
    if folder.exists():
        raise ValueError("concern %r already exists at %s" % (name, folder))
    (folder / "threads").mkdir(parents=True)
    if not Path(repo).is_absolute():
        raise ValueError("repo must be an absolute path; %r would resolve against "
                         "whatever directory the desk happens to be in" % (str(repo),))
    meta = {"concern": name, "repo": str(Path(repo).resolve()),
            "opened": dt.date.today().isoformat()}
    write_text_atomic(folder / "concern.json", json.dumps(meta, indent=2) + "\n")
    return use(name)


def _meta(concern=None):
    return json.loads(read_text_tolerant(_folder(concern) / "concern.json"))


def concern(concern=None):
    """The active concern's name, or the named concern's as its concern.json records it."""
    return _meta(concern)["concern"]


def concern_repo():
    """The checkout the active concern's stations run in, which has to exist on disk."""
    meta = _meta()
    if not isinstance(meta.get("repo"), str) or not meta["repo"]:
        raise RuntimeError("concern.json for %r has no repo key; add the checkout's "
                           "absolute path as \"repo\"" % (meta.get("concern"),))
    repo = Path(meta["repo"])
    if not repo.is_absolute():
        raise RuntimeError("concern.json for %r holds a relative repo %r; it has to be "
                           "an absolute path" % (meta.get("concern"), meta["repo"]))
    if not repo.exists():
        raise RuntimeError("concern %r points at %s, which does not exist"
                           % (concern(), repo))
    return repo


def _store():
    """The work module that holds declarations, imported from the repo copy.

    Declarations live in the gate's guarded marker store and not in concern.json, so a
    run that can write a concern file cannot declare anything pre-production. The path
    is put on sys.path the way store.py does it for run_record.
    """
    work = str(Path(__file__).resolve().parent.parent / "work")
    if work not in sys.path:
        sys.path.insert(0, work)
    import preprod_store
    return preprod_store


def declare_preproduction(host, schema, until, note):
    """Declare host.schema pre-production for the active concern; validation is the store's."""
    return _store().declare(concern(), host, schema, until, note)


def preproduction(concern=None):
    """The active or named concern's declarations, expired ones kept and marked expired true."""
    return _store().live(_meta(concern)["concern"])


def retract_preproduction(host, schema):
    """Remove one declaration; returns True when one was there to remove."""
    return _store().retract(concern(), host, schema)


def concerns():
    """Every concern under DESK_ROOT, sorted; a folder counts when it has a concern.json."""
    if not DESK_ROOT.is_dir():
        return []
    return sorted(p.name for p in DESK_ROOT.iterdir()
                  if p.is_dir() and (p / "concern.json").is_file())


def live_threads_for_repo(repo):
    """The open threads of every concern whose repo is this one, each with its concern.

    Reads each concern's folder directly and leaves the active concern alone, so two
    desks on one checkout can see each other's open work without switching.
    """
    want = Path(repo).resolve()
    found = []
    for name in concerns():
        folder = DESK_ROOT / name
        try:
            meta = json.loads(read_text_tolerant(folder / "concern.json"))
            theirs = Path(meta["repo"]).resolve()
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if theirs != want:
            continue
        for thread in _list_threads_in(folder):
            if thread["closed"] is None:
                found.append(dict(thread, concern=name))
    return found


def thread_path(key):
    """The file for one thread key, which is one lowercased path segment and nothing else.

    Without this an innocent looking key walks straight out of the store: a key of
    "../../escaped" wrote a thread two directories above the threads folder, where nothing
    would ever read it again. The key is also lowercased, because the only platform
    this runs on compares file names case insensitively, so a thread written as Scone
    and read as scone is one file whatever this module pretends, and read, write and
    adopt have to agree on which name that is.
    """
    return _thread_path_in(root(), key)


def _thread_path_in(concern_folder, key):
    """thread_path against a given concern folder, with the same key checks."""
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        raise ValueError(
            "a thread key must be one path segment of letters, digits, dots, dashes and "
            "underscores, starting and ending on a letter or digit, so it cannot walk out "
            "of the thread directory (got %r)" % (key,))
    lowered = key.lower()
    if lowered.split(".")[0] in _RESERVED:
        raise ValueError(
            "%r is a reserved device name on Windows, so writing that thread would go to "
            "the device and the file would never appear" % (key,))
    return concern_folder / "threads" / ("%s.md" % lowered)


def prompt_folder(key, concern=None):
    """The folder holding one thread's dispatched prompts, beside its thread file.

    dispatch.save_prompt derives the same path from thread_path, so the two agree by
    construction rather than by both spelling the layout. Named here because adopt has
    to move it with the thread file and because the wave plan is rebuilt by reading it.
    A named concern reads that concern's folder without making it active.
    """
    if concern is None:
        return thread_path(key).with_suffix("")
    return _thread_path_in(_folder(concern), key).with_suffix("")


def status_path():
    """The concern's running log of screens, status.md beside the threads folder."""
    return root() / "status.md"


def write_text_atomic(path, text):
    """Replace a file's whole contents, or leave the old contents exactly as they were.

    Opening the destination for writing truncates it before a single byte of the new text
    is encoded, so a value Python cannot encode, a full disk or a crash part way through
    emptied the file and took the old contents with it. Every append here reads the whole
    file and rewrites it, so that window was the difference between refusing one entry and
    losing a thread. The new text goes to a sibling temp file first and os.replace moves
    it over the destination, which is atomic for a same directory replace on Windows as
    well as on posix, so a reader sees either the old file or the new one and never a half
    written one.

    The temp file's name comes from tempfile.mkstemp in the destination's own directory,
    not from the process id. A pid is only unique between processes, so two threads in one
    process shared one temp name and wrote over each other's partial file: measured under
    four threads, the destination was observably absent for hundreds of samples mid run
    and one run finished with it gone altogether. mkstemp costs nothing and removes the
    class of failure rather than narrowing it. The handle is flushed and fsynced before
    the replace, because without that a power loss can commit the rename ahead of the
    data and leave a present, empty, atomically renamed file.

    The text is encoded before the temp file is created, so a string Python cannot encode
    is refused without anything being created and deleted on the way. That guard lives
    here rather than in each caller so the thread store and the seen state behave
    identically, which is the honest version of the claim that they share one fix.

    Shared with seen.py, which writes the one other file this package owns.
    """
    text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        handle = io.open(fd, "w", encoding="utf-8", newline="\n")
    except BaseException:
        # io.open never took the descriptor, so this is the only owner that can close it.
        os.close(fd)
        _remove(tmp_name)
        raise
    try:
        # The with block owns the descriptor from here, which is why nothing below closes
        # it again: a second close can land on whatever file has since reused the number.
        with handle as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        _replace(tmp_name, str(path))
    except BaseException:
        _remove(tmp_name)
        raise


def _remove(name):
    try:
        os.unlink(name)
    except OSError:
        pass


def _replace(tmp_name, target):
    """os.replace, retried briefly while Windows refuses a rename another handle is on.

    The replace is atomic, but on Windows it is not contention free: a rename over a file
    another handle has open gets ACCESS_DENIED rather than a queue. Measured with four
    threads and 240 writes over one file, 67 raised PermissionError with winerror 5, while
    the destination was never missing and no temp was left behind, so the data was always
    safe and the call was not.

    Two things bound what this is allowed to cost. A destination that is not writable at
    all cannot clear however long anyone waits, so it is raised on the first look rather
    than after the whole budget: a read only file burned a measured 1.015 seconds before
    failing. And the budget itself is half a second rather than a second, because the
    writers in this module now serialize on a lock, so the only collisions left are
    against a reader holding the file for the length of one read. A tenth of a second was
    the first cut of that and was too short: one append in roughly 1,400 still lost the
    race and raised. A person with the thread open in an editor still gets a refusal, and
    now gets it promptly.

    Retrying a permanent condition is worse than useless: it makes the caller wait for a
    verdict that was available immediately, and the wait looks like work.
    """
    if _REPLACE_ATTEMPTS < 1:
        raise ValueError(
            "_REPLACE_ATTEMPTS is %r, so the replace would never run and the write would "
            "report success having done nothing" % (_REPLACE_ATTEMPTS,))
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(tmp_name, target)
            return
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1 or not _can_clear(target):
                raise
            time.sleep(_REPLACE_PAUSE)


def _can_clear(target):
    """False for a refusal no waiting will fix, being a destination that is not writable,
    which is a property of the file rather than of whoever is holding it open."""
    return not os.path.exists(target) or os.access(target, os.W_OK)


def read_text_tolerant(path, default=None):
    """The file's text, waiting out a rename that is in flight over it.

    The other half of the Windows behaviour _replace deals with: while a replace is in
    flight, an unrelated reader's open fails with PermissionError too, and every residual
    failure measured under concurrent appends came from this side rather than from the
    write. The wait is the same short bounded one and a file that cannot be read at all
    raises exactly as it did.

    default is returned when the file does not exist, so a caller that treats a missing
    file as empty does not have to test for that separately and then race its own test.
    """
    if _REPLACE_ATTEMPTS < 1:
        raise ValueError(
            "_REPLACE_ATTEMPTS is %r, so no read would be attempted" % (_REPLACE_ATTEMPTS,))
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            if default is None:
                raise
            return default
        except PermissionError:
            if attempt == _REPLACE_ATTEMPTS - 1 or not _can_clear(str(path)):
                raise
            time.sleep(_REPLACE_PAUSE)


_KERNEL32 = None


def _kernel32():
    """The three kernel32 calls _pid_is_live needs, bound once and kept.

    Building a WinDLL and binding argtypes is not free, and this sits in a retry loop.
    """
    global _KERNEL32
    if _KERNEL32 is None:
        import ctypes
        loaded = ctypes.WinDLL("kernel32", use_last_error=True)
        loaded.OpenProcess.restype = ctypes.c_void_p
        loaded.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
        loaded.CloseHandle.argtypes = (ctypes.c_void_p,)
        loaded.GetExitCodeProcess.argtypes = (ctypes.c_void_p,
                                              ctypes.POINTER(ctypes.c_uint32))
        _KERNEL32 = loaded
    return _KERNEL32


def _pid_is_live(pid):
    """True when a process with this id is running, asking and never signalling.

    os.kill(pid, 0) is the posix idiom for this and is a trap on Windows, where CPython
    implements os.kill as OpenProcess plus TerminateProcess with the signal number as the
    exit code, so the harmless sounding probe would kill the process it asked about.
    Windows therefore goes through OpenProcess with PROCESS_QUERY_LIMITED_INFORMATION,
    which only asks: a handle whose exit code still reads STILL_ACTIVE is running, a
    handle that reports any other exit code belongs to a process that has already gone
    but whose id something else is still holding open, and ERROR_INVALID_PARAMETER is the
    answer for an id that is not there at all. Access denied means it is running under an
    identity this one cannot open, which is still running. Anything unrecognized counts as
    live, because breaking a lock on a guess is the one outcome worse than waiting.
    """
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        kernel32 = _kernel32()
        handle = kernel32.OpenProcess(0x1000, 0, pid)
        if not handle:
            return ctypes.get_last_error() != 87
        code = ctypes.c_uint32()
        asked = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return not asked or code.value == 259
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _lock_holder(lock):
    """The process id written in a lock file, or None when there is not one to read.

    None covers a lock file that has gone, one that cannot be read, and the moment
    between a holder creating the file and writing its id into it. All three mean the
    same thing to a waiter: nothing here says the holder is gone, so do not break it.
    """
    try:
        with io.open(str(lock), "r", encoding="ascii", errors="replace") as handle:
            first = handle.readline(32).strip()
    except OSError:
        return None
    try:
        return int(first)
    except ValueError:
        return None


def _break_stale_lock(lock, holder):
    """Delete a lock file whose holder is gone, and say whether it really went.

    The id is read again first, so a lock that has already been released and retaken by
    somebody else in the meantime is left alone. On Windows the delete is refused outright
    while any process holds the descriptor open, which is the stronger half of the same
    guard: a live holder cannot be broken by a waiter that misread it.
    """
    if _lock_holder(lock) != holder:
        return False
    try:
        os.unlink(str(lock))
    except OSError:
        return False
    return True


@contextlib.contextmanager
def locked(path):
    """Hold an exclusive lock on one file for the length of a read, modify and write.

    Every append here reads the whole file, adds one entry and writes the whole file back.
    An atomic write makes each write all or nothing and does nothing at all about two
    writers reading the same file and then each writing their own version of it: the
    second write is a clean, complete, atomic replacement built on a read that went stale
    while it was being used, and the entry the first writer added is gone with no
    exception anywhere. Measured with four threads appending forty traps each to one
    thread file, 52 of 160 entries landed, 18 raised and 90 vanished silently. That is the
    exact failure this package refuses everywhere else, and it predates the replace retry
    rather than being caused by it, though the retry roughly doubled the silent half by
    converting refusals into successful writes over stale reads.

    The lock is a file created beside the target with O_CREAT and O_EXCL, which is one
    atomic operation on Windows as well as on posix, so exactly one caller holds it.
    Waiting is bounded, and a caller that cannot take it raises rather than proceeding
    without it, because proceeding without it is precisely the silent loss above. The
    holder's process id goes into the file, and a waiter reads it back rather than
    trusting the file's existence. A lock whose holder is no longer a running process is
    broken and taken, because a hard kill otherwise leaves a file that no later writer can
    get past: every append to that item then burned the whole budget and raised, measured
    at 12.84 seconds after a taskkill of the holder, until a person deleted the file by
    hand. The question is asked once per call and only after half a second of contention,
    because contention that clears faster than that is a real writer ahead of you and the
    probe costs more than the wait does. Breaking re-reads the id first, and warns when it
    happens, naming the process that left the lock behind.

    What this guards is a reader racing a writer on Windows rather than a second writer:
    A concern folder has one writing desk, the session that called use for it, and the concurrent-append
    failure above was reproduced with threads rather than observed in the wild.
    """
    lock = path.with_name(path.name + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = None
    ask_at = min(_LOCK_STALE_AFTER, _LOCK_ATTEMPTS // 2)
    for attempt in range(_LOCK_ATTEMPTS):
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if attempt == ask_at:
                holder = _lock_holder(lock)
                if holder is not None and not _pid_is_live(holder):
                    if _break_stale_lock(lock, holder):
                        warnings.warn(
                            "cleared a stale lock on %s: process %d wrote %s and is no "
                            "longer running" % (path, holder, lock), stacklevel=3)
                        continue
            time.sleep(_LOCK_PAUSE)
        except PermissionError:
            # The same contention wearing a different errno. On Windows a name whose
            # delete is still pending answers a create with ACCESS_DENIED rather than with
            # "already exists", so the lock a holder has just released refuses the next
            # taker for a moment. Measured once in three runs of 160 concurrent appends
            # before this branch existed, as one raised append out of 160. A directory
            # that genuinely cannot be written is a different thing and still raises at
            # once rather than after the whole budget.
            if not os.access(str(path.parent), os.W_OK):
                raise
            time.sleep(_LOCK_PAUSE)
    if fd is None:
        # Read the file once more rather than reporting what a waiter saw somewhere in the
        # middle of the wait, so the message says what is true at the moment it gives up.
        holder = _lock_holder(lock)
        if holder is None:
            reason = ("%s is there but carries no process id to check, so nothing here can "
                      "say whether a writer is still running; delete it once no desk write "
                      "is in flight" % (lock,))
        elif _pid_is_live(holder):
            reason = "process %d is still running and holding %s" % (holder, lock)
        else:
            reason = ("process %d that wrote %s is gone, but the file could not be cleared"
                      % (holder, lock))
        raise OSError("could not take the lock on %s within %.1f seconds; %s"
                      % (path, _LOCK_ATTEMPTS * _LOCK_PAUSE, reason))
    try:
        os.write(fd, ("%d\n" % os.getpid()).encode("ascii"))
    except OSError:
        pass
    try:
        yield
    finally:
        os.close(fd)
        _release_lock(str(lock))


# Half a second at most for a release that is refused, the same budget a refused replace
# gets, because the thing in the way is the same: another handle open on the file for the
# length of one short read.
_RELEASE_ATTEMPTS = 50
_RELEASE_PAUSE = 0.01


def _release_lock(lock):
    """Delete the lock file its holder is done with, waiting out a reader that has it open.

    A waiter that has contended for half a second opens the lock file to read the holder's
    process id, and Windows refuses a delete while another handle is open on the file. A
    release that landed in that moment failed, the failure was swallowed, and the lock
    stayed behind with a live process id in it, so nothing could break it and every later
    writer in that process waited out its whole budget and raised. Measured 2026-12-01 on
    a loaded machine: 134 of 160 concurrent appends timed out behind a lock whose holder
    had already finished, and the run took ten minutes to say so.

    The reader holds the file for one short read, so the delete is tried again for up to
    half a second. A lock that is already gone is released. One that still cannot be
    deleted after that is left, as it always was, and the next process to want it breaks
    it once this one has exited.
    """
    for _ in range(_RELEASE_ATTEMPTS):
        try:
            os.unlink(lock)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            time.sleep(_RELEASE_PAUSE)
        except OSError:
            return


def _blank_sections():
    """The three sections, plus a None bucket for anything above the first heading.

    None cannot collide with a heading, so the preamble rides along with the sections
    everywhere instead of needing a second return value threaded through every caller.
    """
    sections = {heading: [] for heading in HEADINGS}
    sections[None] = []
    return sections


def _parse_sections(text):
    """Split a thread file into its three sections, the headings bounding any fence.

    A heading at column zero closes whatever came before it, fence or no fence. Letting
    a fence suppress a heading here reads well right up until a file carries an
    unbalanced one, and then it is ruinous: the fence never closes, no later heading is
    recognized, the traps and the blocked list are swallowed into the rulings body and
    read back empty, and the next write emits a second copy of both headings, stranding
    the original entries under headings the parser can no longer reach. Bounding the
    fence at a heading makes that impossible, since no section can be swallowed by the
    one before it.

    Bounding is also why there is no fence state left in this function. It would be
    dead rather than merely unused: a fence can only suppress a heading if it is still
    open when that heading arrives, and a bounded fence never is, so tracking it here
    could not change a single answer. The fence is still tracked in _split_entries and
    _parse_rulings below, where it is load bearing and where no heading is in play.
    Keeping a caller from putting a heading inside a fence is the write side's job
    instead, and append_ruling and append_trap refuse a line break, so nothing they
    write can begin a line at all, let alone begin one with a heading.

    What that buys a hand-edited file is the property it needs most: the parser sees a
    heading exactly where the person editing the file sees one, and nothing in the file
    is dropped either way, because _render writes back every line it read.

    That last claim used to be false above the first heading, where a title or a note
    someone had put at the top of the file was read into nothing and vanished on the
    next write. It now collects under the None key and is written back out first.
    """
    sections = _blank_sections()
    current = None
    for line in text.splitlines():
        if line in HEADINGS:
            current = line
            continue
        sections[current].append(line)
    return sections


def _split_entries(body):
    """A section's raw lines, grouped back into the entries a blank line separates.

    Reads past whatever blank-line padding the file happens to carry around each
    entry, so it does not matter whether that padding came from _render below or from
    a file edited by hand. Fence aware, because a blank line inside a ruling's input
    block is part of that entry rather than the gap before the next one, and splitting
    there would tear one entry into two. Where an unbalanced fence appears, the rest of
    the section joins that one entry, which is accepted.

    What is not accepted, and is why every entry is stripped of its trailing blank
    lines: with the fence latched open, the blank line that _render had put between the
    last entry and the next heading was swallowed into the entry, and _render then added
    another, so the gap grew by one line on every single write and never stopped. Six
    appends took it from one blank line to seven. Stripping makes a rewrite idempotent
    no matter what state the fences are in, and it can never remove a wanted line,
    because an entry that ends inside a balanced fence ends on the closing fence.
    """
    entries = []
    current = []
    in_fence = False

    def flush():
        while current and current[-1] == "":
            current.pop()
        if current:
            entries.append(list(current))
        del current[:]

    for line in body:
        if _is_fence(line):
            in_fence = not in_fence
        elif not in_fence and line == "":
            flush()
            continue
        current.append(line)
    flush()
    return entries


def _join_entries(entries):
    body = []
    for entry in entries:
        if body:
            body.append("")
        body.extend(entry)
    return body


def _render(sections):
    """Render every section, spacing entries as one blank line apart and one blank
    line clear of the heading on either side, even for a section's first entry.

    Every section is re-split into entries and rejoined here, not only the one this
    call actually changed. A section carried over untouched still arrives as whatever
    raw lines _parse_sections read off disk, boundary blanks included, and wrapping
    those in another layer of spacing on every write is what doubled the blank lines
    around a section nothing here even touched.

    Anything the file carried above its first heading goes back on top, one blank line
    clear of the first heading, so a hand-written title survives a write it had no part
    in.
    """
    lines = []
    preamble = _join_entries(_split_entries(sections[None]))
    if preamble:
        lines.extend(preamble)
        lines.append("")
    for heading in HEADINGS:
        lines.append(heading)
        body = _join_entries(_split_entries(sections[heading]))
        if body:
            lines.append("")
            lines.extend(body)
        lines.append("")
    text = "\n".join(lines)
    if not text.endswith("\n"):
        text += "\n"
    return text


def _add_entry(sections, heading, entry_lines):
    entries = _split_entries(sections[heading])
    entries.append(list(entry_lines))
    sections[heading] = _join_entries(entries)


def _parse_status(body):
    """The opened and closed dates a thread's preamble carries, or None for each.

    The first line of each shape wins. A second Opened line is somebody's note rather
    than a second opening, and answering with the later one would move a thread's age
    every time the note was edited.
    """
    status = {"opened": None, "closed": None}
    for line in body:
        for field, pattern in (("opened", _OPENED_LINE), ("closed", _CLOSED_LINE)):
            match = pattern.match(line)
            if match and status[field] is None:
                status[field] = match.group(1)
    return status


def _stamp(field, date):
    """One status line, checked against the reader that will parse it on the way back."""
    line = "%s %s" % (field.capitalize(), date)
    return _reads_back_as("the thread's %s date" % field, [line], _parse_status,
                          {"opened": date if field == "opened" else None,
                           "closed": date if field == "closed" else None})


def _load_sections(key):
    """The thread's sections, stamped with today's date when the file is not there yet.

    Seeding here rather than in one named creator is what makes the stamp unmissable:
    append_ruling, append_trap and append_decision all create a thread the first time
    they are called on a key, so a stamp written by open_thread alone would be absent on
    every thread that was first written to rather than first opened, and list_threads
    would age exactly those threads at nothing.
    """
    path = thread_path(key)
    text = read_text_tolerant(path, default="")
    if text:
        return path, _parse_sections(text)
    sections = _blank_sections()
    sections[None] = _stamp("opened", dt.date.today().isoformat())
    return path, sections


def _parse_rulings(body):
    rulings = []
    current = None
    in_fence = False
    for line in body:
        head = _RULING_HEAD.match(line)
        if head:
            current = {"text": head.group(1), "dated": head.group(2), "inputs": []}
            rulings.append(current)
            in_fence = False
            continue
        if _is_fence(line):
            in_fence = not in_fence
            continue
        if in_fence and current is not None:
            match = _INPUT_LINE.match(line)
            if match:
                current["inputs"].append({
                    "name": match.group(1),
                    "value": match.group(2),
                    "measured": match.group(3),
                })
    return rulings


def _parse_items(body):
    items = []
    for line in body:
        match = _ITEM_LINE.match(line)
        if match:
            items.append(match.group(1))
    return items


def _parse_dated_items(body):
    """The two queue sections, each entry as its text and the date it was recorded.

    dated is None for a line written before this module dated its own entries, or for one
    a person added by hand, and that None is a fact the screen has to keep rather than
    round off. A blocked row printing a blank asked column reads as nobody having been
    asked, which is a confident claim about the outside world made out of a missing
    clause, and the difference between asked nine days ago and asked nobody yet is the
    whole content of that row. So an undated line comes back with dated None and the
    screen prints screen.UNDATED for it, leaving screen.NOT_ASKED for the case a caller
    states outright.
    """
    items = []
    for line in body:
        head = _DATED_ITEM.match(line)
        if head:
            items.append({"text": head.group(1), "dated": head.group(2)})
            continue
        match = _ITEM_LINE.match(line)
        if match:
            items.append({"text": match.group(1), "dated": None})
    return items


def read_thread(key, concern=None):
    """Everything one thread holds, plus the closed date when it has been closed.

    closed is a date rather than a flag so a reader can say when the thread ended
    without opening the file, and None reads as open, which is what a thread is unless
    it has been closed. A named concern reads that concern's thread without making it
    active.
    """
    if concern is None:
        path = thread_path(key)
    else:
        path = _thread_path_in(_folder(concern), key)
    text = read_text_tolerant(path, default="")
    if not text:
        return {"rulings": [], "traps": [], "waiting": [], "blocked": [], "closed": None}
    sections = _parse_sections(text)
    return {
        "rulings": _parse_rulings(sections[RULINGS]),
        "traps": _parse_items(sections[TRAPS]),
        "waiting": _parse_dated_items(sections[WAITING]),
        "blocked": _parse_dated_items(sections[BLOCKED]),
        "closed": _parse_status(sections[None])["closed"],
    }


def append_ruling(key, text, inputs=None):
    """Record one ruling and the numbers it was made on.

    inputs is a list of {"name", "value", "measured"} dicts, written one per line
    inside a fenced block so the numbers read back exactly as measured rather than
    being reformatted by whatever wrote them.

    Raises ValueError, before the file is touched, for anything that would not read
    back as it was written: a line break, an empty string or a non string in the text or
    in any input field, an input missing a key or carrying one this module does not
    store, a measured date that is not ISO, a name shaped like a fence, or any other
    shape the reader cannot recover. The whole entry is handed to _parse_rulings, the
    same function read_thread uses, and has to come back equal to what was asked for.
    """
    dated = dt.date.today().isoformat()
    text = _one_line("a ruling's text", text)
    entry_lines = ["- %s (dated %s)" % (text, dated)]
    expected = []
    for index, item in enumerate(inputs or []):
        label = "input %d" % (index + 1)
        try:
            raw = [item[part] for part in _INPUT_KEYS]
            extra = sorted(set(item) - set(_INPUT_KEYS))
        except (KeyError, TypeError, AttributeError):
            raise ValueError(
                "%s must be a mapping carrying a name, a value and a measured date "
                "(got %r)" % (label, item))
        if extra:
            raise ValueError(
                "%s carries %s, which a ruling does not store, so it would be written "
                "nowhere and read back as nothing; drop it or record it in the ruling's "
                "text (got %r)" % (label, ", ".join(repr(key) for key in extra), item))
        name, value, measured = [
            _one_line("%s's %s" % (label, part), raw[position])
            for position, part in enumerate(_INPUT_KEYS)]
        expected.append({"name": name, "value": value, "measured": measured})
        if index == 0:
            entry_lines.append("  ```")
        entry_lines.append("  %s = %s, measured %s" % (name, value, measured))
    if expected:
        entry_lines.append("  ```")
    _reads_back_as("this ruling", entry_lines, _parse_rulings,
                   [{"text": text, "dated": dated, "inputs": expected}])
    with locked(thread_path(key)):
        path, sections = _load_sections(key)
        _add_entry(sections, RULINGS, entry_lines)
        write_text_atomic(path, _render(sections))


def append_trap(key, text):
    """Record one trap, held to the same read-back rule a ruling is held to."""
    _append_item(key, TRAPS, "a trap's text", "this trap", text)


def append_decision(key, text):
    """Record one decision this thread is waiting on the foreman for.

    The other queue, and deliberately not the blocked one. This is a ruling that has
    not been made yet, whose clock belongs to the person reading the screen, while the
    blocked list is somebody outside the team who has to be chased. Once it is decided
    it goes to append_ruling with the numbers it was decided on, and the line here is
    deleted by hand, since nothing that reads this file can tell which ruling settled
    which pending decision and guessing would clear the wrong row.

    The entry dates itself the way a ruling does. An age is the only thing either queue
    row carries beyond its text, and a decision with no date prints an age of unknown,
    which is at least honest about what it does not know.
    """
    _append_dated_item(key, WAITING, "a decision's text", "this decision", text)


def append_blocked(key, text):
    """Record one thing somebody outside the team is holding up.

    This section had no writer, which quietly contradicted the rule the rest of the
    package keeps, that every write to a thread goes through this module. Rulings, traps
    and decisions each had a function and the blocked list was left to a hand edit, so
    the screen's whole OUTSIDE queue, and the blocked flag its header counts, had no
    sanctioned path to be filled by. A section nothing can write is a section that is
    always empty, and it reads as nobody holding anything up.

    The entry dates itself, and here that matters more than it does for a decision. An
    undated decision renders as an unknown age, which is honest; an undated blocked line
    rendered as not asked, which is a confident positive claim about somebody outside the
    team built out of a missing clause. The date is the whole content of the row, so this
    writer records it rather than hoping the text carried it.
    """
    _append_dated_item(key, BLOCKED, "a blocked line's text", "this blocked line", text)


def _append_item(key, heading, field_label, entry_label, text):
    """One bullet under one heading, for the sections whose entries carry no date."""
    text = _one_line(field_label, text)
    lines = _reads_back_as(entry_label, ["- %s" % text], _parse_items, [text])
    _commit_entry(key, heading, lines)


def _append_dated_item(key, heading, field_label, entry_label, text):
    """One bullet stamped with today, for the two queue sections whose rows carry an age.

    Held to the same read-back rule as everything else here. A text that already ends in
    a dated clause of its own is not refused: the pattern is greedy, the way the ruling
    head is, so both clauses survive and the date the row ages from is still the one this
    writer stamped rather than the one buried in the text.
    """
    text = _one_line(field_label, text)
    dated = dt.date.today().isoformat()
    lines = _reads_back_as(entry_label, ["- %s (dated %s)" % (text, dated)],
                           _parse_dated_items, [{"text": text, "dated": dated}])
    _commit_entry(key, heading, lines)


def _commit_entry(key, heading, lines):
    """Put one entry's lines under one heading and write the whole file back."""
    with locked(thread_path(key)):
        path, sections = _load_sections(key)
        _add_entry(sections, heading, lines)
        write_text_atomic(path, _render(sections))


def append_status(text, when=None):
    """Append one block to status.md under a heading carrying its ISO datetime."""
    stamp = (when or dt.datetime.now()).replace(microsecond=0).isoformat()
    path = status_path()
    with locked(path):
        current = read_text_tolerant(path, default="")
        block = "## %s\n\n%s\n" % (stamp, text.rstrip("\n"))
        updated = (current.rstrip("\n") + "\n\n" + block) if current else block
        write_text_atomic(path, updated)


def open_thread(key):
    """Create the thread file if it is not there, and return the date the thread opened.

    A thread that has only been dispatched has a prompt folder and no thread file,
    because save_prompt writes the folder and nothing else creates the file until the
    first ruling, trap or decision lands on it. That state broke two things at once:
    list_threads could not see the thread at all, and adopt raised on the ordinary path
    of a slug thread turning into a work item. Opening the thread is now a call the
    caller makes when the thread opens, and it is idempotent, so calling it on a thread
    that already exists returns the date it already carries rather than restamping it.
    """
    with locked(thread_path(key)):
        path, sections = _load_sections(key)
        if not path.exists():
            write_text_atomic(path, _render(sections))
        return _parse_status(sections[None])["opened"]


def close_thread(key):
    """Mark one thread closed, and return the date it closed on.

    Idempotent: a thread already carrying a closed date keeps that date and the file is
    not rewritten, so closing twice cannot move the date or add a second line. A thread
    with no file is refused rather than created and immediately closed, which would
    write a thread nobody ever opened.
    """
    with locked(thread_path(key)):
        path = thread_path(key)
        text = read_text_tolerant(path, default="")
        if not text:
            raise ValueError(
                "no thread file for %r to close; a thread is opened before it is closed "
                "and closing one that was never opened would write a thread that never "
                "existed" % (key,))
        sections = _parse_sections(text)
        already = _parse_status(sections[None])["closed"]
        if already:
            return already
        closed = dt.date.today().isoformat()
        _add_entry(sections, None, _stamp("closed", closed))
        write_text_atomic(path, _render(sections))
        return closed


def list_threads(concern=None):
    """Every thread in the store, with the date it opened and the date it closed.

    concern=None lists the active concern; a name lists that concern's folder directly
    without making it active and without writing anything.

    This is how a screen enumerates. Nothing else knows what threads exist: a run
    record is per work item and dies with the run, and the prompt folders only cover
    threads that have been dispatched, so a thread opened this morning and not yet sent
    anywhere would be invisible without this.

    opened is None for a thread file written by hand rather than through this module,
    since there is no stamp in it to read and the filesystem's own dates are the time of
    the last atomic replace rather than of the first write. Age it as unknown; do not
    read a None as today.

    A missing directory holds no threads, which is the ordinary state before the first
    thread is opened. A file whose name is not a legal thread key is not one of ours and
    is skipped, since read_thread could not address it under that name anyway.
    """
    return _list_threads_in(_folder(concern))


def _list_threads_in(concern_folder):
    folder = concern_folder / "threads"
    if not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.glob("*.md")):
        key = path.stem
        if not _KEY.fullmatch(key) or key.split(".")[0] in _RESERVED:
            continue
        status = _parse_status(_parse_sections(read_text_tolerant(path, default=""))[None])
        found.append({"key": key, "opened": status["opened"], "closed": status["closed"]})
    return found


def bind_key(key):
    """Bind a thread key to the active concern in the gate's state folder.

    The dispatching desk is the process that means to write the binding, so the opt-in
    variable is set for the duration of the call and put back as it was found.
    """
    work = str(Path(__file__).resolve().parent.parent / "work")
    if work not in sys.path:
        sys.path.insert(0, work)
    import run_record
    name = "WORK_STATE_REAL"
    before = os.environ.get(name)
    os.environ[name] = "1"
    try:
        return run_record.bind_concern(key, concern())
    finally:
        if before is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = before


def adopt(slug, item):
    """Move a slug's thread onto the item number it turned out to be, in place.

    Raises if the item already has its own thread file or its own prompt folder, since
    silently merging two threads would either lose one side's rulings or interleave them
    under headings that no longer say which entry came from which file.

    The prompt folder moves with the file. Leaving it behind cost the adopted thread
    both halves of what the desk reads off it: its age, which comes off the thread file
    but whose dispatch history does not, and its declared file set, which the wave plan
    rebuilds by reading the newest prompt in that folder and would have found empty. A
    thread with no prompt folder has simply never been dispatched, which is ordinary.

    The file is written first and the folder moved second, so a folder that cannot be
    moved takes the new thread file back out with it and leaves the slug exactly as it
    was, rather than leaving one half of the thread under each name.

    The item is bound to the concern before anything is moved, and after every refusal
    above has had its say. The binding used to be written last, so a binding that was
    refused, which is what a caller taken for a run gets, left the thread already moved
    and the slug gone, and a second call then stopped at the first refusal with no way
    forward. Bound first, a refused binding leaves the slug whole and the same call can
    simply be made again.
    """
    slug_path = thread_path(slug)
    item_path = thread_path(item)
    slug_folder = prompt_folder(slug)
    item_folder = prompt_folder(item)
    if item_path.exists():
        raise ValueError("a thread already exists for %r; adopt will not overwrite it"
                          % (item,))
    if item_folder.exists():
        raise ValueError(
            "%r already has a prompt folder at %s; adopt will not merge two threads' "
            "dispatched prompts" % (item, item_folder))
    if not slug_path.exists():
        raise ValueError("no thread file for slug %r to adopt" % (slug,))
    bind_key(item)
    write_text_atomic(item_path, read_text_tolerant(slug_path))
    if slug_folder.is_dir():
        try:
            os.replace(str(slug_folder), str(item_folder))
        except OSError:
            _remove(str(item_path))
            raise
    slug_path.unlink()
