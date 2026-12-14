"""The one door to the item a run works on, on a machine with a tracker or without one.

Every function here carries the name and the arguments of the ado_read or ado_write
function the skill text tells its reader to call. With a tracker (tracker.kind ado in the
site config) each one hands its arguments to that function exactly as they came and
returns its answer untouched, so nothing about a tracked run changes. With none, the item
is a notes file: one markdown file per key in NOTES_DIR, which sits in the state store
under the user's .claude folder and never inside a checkout. Each call prints that file's
path on stderr.

What each function does with no tracker:

read_item               the item in the shape ado_read gives it, filled from the notes file.
                        The id is the key, the title is the key until one is written, the
                        scope sits under the field scope_field names, and two more keys
                        say where the file is and whether it exists yet. Nothing is
                        written, and check_owner has nobody to check.
parent_chain            an empty list. A notes file has no parent.
comments                the entries post_comment appended, oldest first.
scope_field             one field for every type, the acceptance criteria field, so the
                        description create_item wrote and the scope stay apart.
write_scope             replaces the Scope section with the fenced block and returns the
                        field name, as ado_write does.
add_tag                 recorded on the tags line, and returns the tags as they now stand.
set_state               recorded on the state line and in the log, and returns the state.
                        The refusal of UAT over a blocking hands row still holds, since it
                        reads the run record and not a tracker.
ensure_current_iteration  nothing. There is no sprint, so it returns None, which is also
                        what ado_write returns when no move is needed.
create_item             a new notes file under a key cut from the title, which it returns
                        where ado_write returns the new number. The project and the type
                        are not kept, and nobody is assigned.
post_comment            appends a dated entry to Comments, and returns None where
                        ado_write returns the comment as stored. The cap on visible
                        length holds as it does there.

Every write goes to a staging file beside the notes file and is moved over it, then the
file is read back and compared with what was sent, and a write that does not read back
raises, because the skill stops on one. The tone lint ado_write runs is run here too when
it is installed, with the same refusals, and skipped when it is not. A key is checked by
run_record's own rule for a record name, so it can never name a file outside NOTES_DIR.
Nothing here starts a process or opens a URL when there is no tracker.

A notes file is plain markdown that a person may read and edit. A title line, then the
key, state and tags lines, then sections: Description, Scope, Comments and Log. A line of
text that starts with a hash is stored behind a backslash, which markdown shows as the
bare hash, so text can never be read as a heading. A section this module does not know is
kept as it was found. Line ends are stored as a single newline.
"""

import functools
import itertools
import os
import re
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import siteconfig  # noqa: E402
import ado_read  # noqa: E402
import ado_write  # noqa: E402
import run_record  # noqa: E402

# Where the notes files live. A module-level name so a test can point it somewhere else.
NOTES_DIR = siteconfig.state_root() / "notes"
_IMPORTED_NOTES_DIR = NOTES_DIR

NOTE_TYPE = "Note"
FIRST_STATE = "New"
SCOPE_FIELD = ado_read.AC_FIELD
SECTIONS = ("Description", "Scope", "Comments", "Log")

# How long a key cut from a title may run, cut at a word.
SLUG_MAX = 40

# The functions of each module the skill text tells its reader to call. A test holds this
# against the skill text and against this module, so the three cannot drift apart.
DOORS = {
    "ado_read": ("read_item", "parent_chain", "comments", "scope_field"),
    "ado_write": ("write_scope", "add_tag", "set_state", "ensure_current_iteration",
                  "create_item", "post_comment"),
}

_SECTION = re.compile(r"^## (.+?)\s*$")
_ENTRY = re.compile(r"^### (\d+) (\S+)\s*$")
_HASH_LED = re.compile(r"^\\*#")
_STORED_HASH = re.compile(r"^\\+#")

_REPLACE_ATTEMPTS = 6
_REPLACE_WAIT = 0.02
_stage_counter = itertools.count()


def tracked():
    """Whether this install has a tracker. ado_read holds the one answer."""
    return ado_read.TRACKER_KIND == "ado"


def _door(module):
    """Turn the notes-file function below it into a door onto module.

    With a tracker the call goes to the function of the same name on module, looked up
    when the call is made and handed the arguments exactly as they came. With none, the
    function below the decorator runs.
    """
    def wrap(on_notes):
        @functools.wraps(on_notes)
        def call(*args, **kwargs):
            if tracked():
                return getattr(module, on_notes.__name__)(*args, **kwargs)
            return on_notes(*args, **kwargs)
        return call
    return wrap


def notes_path(item):
    """The notes file for a key, whether or not it exists yet. A bad key raises."""
    key = run_record._key(item)
    name = "%s.md" % key
    if os.path.basename(name) != name:
        raise ValueError("item %r is not a usable notes file name" % (item,))
    return NOTES_DIR / name


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _say(path):
    print("notes file: %s" % path, file=sys.stderr)


def _plain(text):
    """Text as it is stored: line ends as one newline, and nothing blank at either end."""
    return str(text if text is not None else "").replace("\r\n", "\n").replace("\r", "\n").strip()


def _one_line(text, what):
    """A value that sits on one line of the file, its inner whitespace folded to spaces."""
    line = " ".join(str(text if text is not None else "").split())
    if not line:
        raise SystemExit("refusing an empty %s" % what)
    return line


def _stored(text):
    """The lines text is stored as, a line that starts with a hash put behind a backslash."""
    return ["\\" + line if _HASH_LED.match(line) else line for line in _plain(text).split("\n")]


def _trim(lines):
    """lines without the blank ones at either end."""
    lines = list(lines)
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def _text(lines):
    """The text a run of stored lines holds, the inverse of _stored."""
    return "\n".join(line[1:] if _STORED_HASH.match(line) else line
                     for line in _trim(lines)).strip()


def _blank(key):
    return {"title": key, "head": ["key: %s" % key, "state: %s" % FIRST_STATE, "tags:"],
            "sections": [], "exists": False}


def _parse(text, key):
    """A notes file as a title, the head lines above the first section, and its sections."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    note = {"title": key, "head": [], "sections": [], "exists": True}
    at = 0
    if lines and lines[0].startswith("# "):
        note["title"] = lines[0][2:].strip() or key
        at = 1
    current = note["head"]
    for line in lines[at:]:
        found = _SECTION.match(line)
        if found:
            current = []
            note["sections"].append([found.group(1), current])
        else:
            current.append(line)
    return note


def _render(note):
    out = ["# %s" % note["title"], ""]
    head = _trim(note["head"])
    if head:
        out += head + [""]
    for name, lines in note["sections"]:
        out += ["## %s" % name, ""]
        body = _trim(lines)
        if body:
            out += body + [""]
    return "\n".join(out)


def _load(path, key):
    """The note at path, or a blank one for a key nothing has been written under."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return _blank(key)
    return _parse(raw.decode("utf-8-sig"), key)


def _refuse_the_suite_its_own_store():
    """Stop a test in pytest's own process from writing notes where it was imported.

    The suite pins a home folder that is a real one on the work machine, so the notes
    folder this module works out at import is the live one there. A test that wants a
    notes file points NOTES_DIR at a temp folder first, or runs in a pinned child, where
    pytest is not loaded and this says nothing.
    """
    if "pytest" in sys.modules and NOTES_DIR == _IMPORTED_NOTES_DIR:
        raise RuntimeError("refusing to write notes under %s from a test process: point "
                           "tracker.NOTES_DIR at a temp folder first" % (NOTES_DIR,))


def _replace(path, text):
    """Write text to a staging file beside path, then move it over path."""
    _refuse_the_suite_its_own_store()
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name("%s.%d-%d.tmp" % (path.name, os.getpid(), next(_stage_counter)))
    staged.write_bytes(text.encode("utf-8"))
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(staged, path)
            return
        except PermissionError:
            # Windows refuses the move while another process holds the file open, even
            # for reading, and an editor or a reader holds it only briefly.
            if attempt == _REPLACE_ATTEMPTS - 1:
                try:
                    staged.unlink()
                except OSError:
                    pass
                raise
            time.sleep(_REPLACE_WAIT * (attempt + 1))


def _save(path, key, note):
    """Write the note and hand back what the file holds afterwards, read from disk."""
    sent = _render(note)
    _replace(path, sent)
    landed = path.read_bytes().decode("utf-8")
    if landed != sent:
        raise SystemExit("the notes file did not read back as written: %s" % path)
    return _parse(landed, key)


def _head(note, name, default=""):
    lead = "%s:" % name
    for line in note["head"]:
        if line.startswith(lead):
            return line[len(lead):].strip()
    return default


def _set_head(note, name, value):
    lead = "%s:" % name
    line = ("%s %s" % (lead, value)).rstrip()
    for at, held in enumerate(note["head"]):
        if held.startswith(lead):
            note["head"][at] = line
            return
    note["head"] = _trim(note["head"]) + [line]


def _section(note, name, make=False):
    """The stored lines of a section, or None. make adds a missing one in its usual place."""
    for held, lines in note["sections"]:
        if held == name:
            return lines
    if not make:
        return None
    lines = []
    later = SECTIONS[SECTIONS.index(name) + 1:] if name in SECTIONS else ()
    for at, (held, _) in enumerate(note["sections"]):
        if held in later:
            note["sections"].insert(at, [name, lines])
            return lines
    note["sections"].append([name, lines])
    return lines


def _section_text(note, name):
    lines = _section(note, name)
    return _text(lines) if lines is not None else ""


def _set_section(note, name, text):
    lines = _section(note, name, make=True)
    lines[:] = _stored(text)


def _entries(note, key):
    """The comments in the file, oldest first, in the shape the tracker's own come in."""
    found, current = [], None
    for line in _section(note, "Comments") or []:
        head = _ENTRY.match(line)
        if head:
            current = {"id": int(head.group(1)), "workItemId": key, "text": [],
                       "createdDate": head.group(2)}
            found.append(current)
        elif current is not None:
            current["text"].append(line)
    for entry in found:
        entry["text"] = _text(entry["text"])
    return found


def _log(note, what):
    lines = _section(note, "Log", make=True)
    lines[:] = _trim(lines) + ["- %s %s" % (_now(), what)]


def _as_item(key, path, note):
    return {
        "id": key,
        "project": None,
        "type": NOTE_TYPE,
        "fields": {
            "System.Title": note["title"],
            "System.WorkItemType": NOTE_TYPE,
            "System.State": _head(note, "state", FIRST_STATE) or FIRST_STATE,
            "System.Tags": _head(note, "tags"),
            ado_read.DESCRIPTION: _section_text(note, "Description"),
            SCOPE_FIELD: _section_text(note, "Scope"),
        },
        "relations": [],
        "attachments": [],
        "notes_file": str(path),
        "exists": note["exists"],
    }


def _slug(title):
    """A key cut from a title: lower case words joined by hyphens, cut short at a word."""
    slug = ""
    for word in re.findall(r"[a-z0-9]+", title.lower()):
        longer = "%s-%s" % (slug, word) if slug else word[:SLUG_MAX]
        if len(longer) > SLUG_MAX:
            break
        slug = longer
    if not slug:
        raise SystemExit("refusing to create: the title %r holds no plain letter or digit "
                         "to cut a key from" % (title,))
    if run_record._NUMBER_SHAPED.fullmatch(slug):
        # A key that reads as an item number would be taken for one by the typed words.
        slug = "note-%s" % slug
    return run_record._key(slug)


def _claim(slug):
    """A key nothing holds yet, the slug or the slug with a number after it, and its file.

    The file is made empty here, and only if it is not there, so two calls at one moment
    cannot both take a key. A key an earlier run's record still holds is passed over as
    well, because that record's open hands rows would follow the key onto a new item.
    """
    _refuse_the_suite_its_own_store()
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    for count in itertools.count(1):
        key = slug if count == 1 else "%s-%d" % (slug, count)
        path = notes_path(key)
        if run_record.record_files(key):
            continue
        try:
            with open(path, "x", encoding="utf-8"):
                pass
        except FileExistsError:
            continue
        return key, path


@_door(ado_read)
def read_item(item, check_owner=True):
    path = notes_path(item)
    key = run_record._key(item)
    _say(path)
    return _as_item(key, path, _load(path, key))


@_door(ado_read)
def parent_chain(item):
    _say(notes_path(item))
    return []


@_door(ado_read)
def comments(item):
    path = notes_path(item)
    key = run_record._key(item)
    _say(path)
    return _entries(_load(path, key), key)


@_door(ado_read)
def scope_field(wit_type):
    return SCOPE_FIELD


@_door(ado_write)
def write_scope(item, block_html, revision):
    path = notes_path(item)
    key = run_record._key(item)
    ado_write.refuse_unless_plain(block_html, "doc", "write scope", "the scope block")
    fenced = _plain(ado_write.splice_block("", block_html, revision))
    note = _load(path, key)
    _set_section(note, "Scope", fenced)
    landed = _save(path, key, note)
    if _section_text(landed, "Scope") != fenced:
        raise SystemExit("the scope did not read back as sent: %s" % path)
    _say(path)
    return SCOPE_FIELD


@_door(ado_write)
def add_tag(item, tag):
    path = notes_path(item)
    key = run_record._key(item)
    tag = _one_line(tag, "tag")
    note = _load(path, key)
    merged = ado_write.merge_tags(_head(note, "tags"), tag)
    _set_head(note, "tags", merged)
    landed = _save(path, key, note)
    if _head(landed, "tags") != merged:
        raise SystemExit("the tag did not read back as sent: %s" % path)
    _say(path)
    return merged


@_door(ado_write)
def set_state(item, state, unattended=False):
    path = notes_path(item)
    key = run_record._key(item)
    state = _one_line(state, "state")
    if state == "UAT":
        ado_write.refuse_uat_over_hands(key)
    note = _load(path, key)
    before = _head(note, "state", FIRST_STATE) or FIRST_STATE
    _set_head(note, "state", state)
    if before != state:
        _log(note, "state %s to %s" % (before, state))
    landed = _save(path, key, note)
    if _head(landed, "state") != state:
        raise SystemExit("state did not land: %s shows %s, not %s"
                         % (path, _head(landed, "state"), state))
    _say(path)
    return state


@_door(ado_write)
def ensure_current_iteration(item, reason, raw=None):
    _say(notes_path(item))
    return None


@_door(ado_write)
def create_item(project, wit_type, title, description):
    title = _one_line(title, "title")
    body = _plain(description)
    ado_write.refuse_unless_plain(title + "\n" + body, "prose", "create", "the new item")
    key, path = _claim(_slug(title))
    note = _blank(key)
    note["title"] = title
    if body:
        _set_section(note, "Description", body)
    _log(note, "opened")
    try:
        landed = _save(path, key, note)
    except BaseException:
        # Leave no empty file behind to hold the key when the note itself never landed.
        try:
            if path.stat().st_size == 0:
                path.unlink()
        except OSError:
            pass
        raise
    if landed["title"] != title or _section_text(landed, "Description") != body:
        raise SystemExit("the new item did not read back as sent: %s" % path)
    _say(path)
    return key


@_door(ado_write)
def post_comment(item, text, max_chars=None):
    path = notes_path(item)
    key = run_record._key(item)
    ado_write.refuse_over_cap(text, max_chars)
    ado_write.refuse_unless_plain(text, "prose", "post", "the comment body")
    body = _plain(text)
    if not body:
        raise SystemExit("refusing to post: the comment is empty")
    note = _load(path, key)
    number = max([entry["id"] for entry in _entries(note, key)] or [0]) + 1
    lines = _section(note, "Comments", make=True)
    lines[:] = _trim(lines) + ["", "### %d %s" % (number, _now()), ""] + _stored(body)
    landed = [entry for entry in _entries(_save(path, key, note), key)
              if entry["id"] == number]
    if len(landed) != 1 or landed[0]["text"] != body:
        raise SystemExit("the comment did not read back as sent: %s" % path)
    _say(path)
    return None
