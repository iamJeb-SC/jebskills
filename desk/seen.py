r"""The cut point the desk foreman skill measures a work item against.

Nothing else anywhere stores a prior work item state. Reconcile selects state at query
time with no history, the board feed is a stateless overwrite, and the journal's own
state file holds counts rather than per item state. So the close screen's Active -> UAT
column and the open screen's new and changed markers have exactly one source, which is
this file: _Runs/.state/seen.json, holding item to last seen state and thread to last
screen time. It is the only derived thing the desk writes to disk.

The shape is {"items": {"94391": "Active"}, "screens": {"94266": "2026-09-08T17:02:00"}},
two flat maps of string to string and nothing else. transitions and marker take that
same nested shape as prev, and a flat item to state map as cur, which is what the feed
hands over. The two are not interchangeable and passing one where the other belongs is
refused rather than answered, because a nested state read as a flat one would report a
work item called items whose state was a dict.

REPO is a module level path so a test can rebind it, the way threads.REPO is rebound:
state_path reads the bare name at call time rather than closing over a value taken at
import time, so rebinding seen.REPO redirects the one path this module computes.

load is the one function here that does not raise, and that is deliberate. A cut point
that is missing, torn, undecodable or simply not this shape degrades to the empty shape,
which reads as every item being new. That is wrong in a way a person can see and correct
in one screen, where raising would stop the morning open over a file whose entire job is
to decorate it. Every other path is loud: save refuses anything json would not give back
unchanged, and transitions and marker refuse a prev or a cur they cannot trust.

save is held to the rule the thread store is held to, that what a caller writes reads
back identical or it raises. The silent losses json offers are all shut off by requiring
string keys and string values: a key of 94391 would be written as the text "94391" and
read back as that text rather than as what was passed, an item number that arrived as an
int alongside the same number as a str would collapse two entries into one, and a float
of NaN would be written as a bare NaN that this module's own loader accepts and a strict
JSON reader does not. A key this module does not store is refused too, for the same
reason a ruling refuses an input key it has no line for: load would drop it on the way
back in, so it would be written and read as nothing.

Every one of those checks runs before the file is touched, and the write itself goes
through threads.write_text_atomic, so a refused save leaves the last good cut point
intact rather than truncating it. Both halves of that are needed. Opening the
destination for writing truncates it before the text is encoded, so a value carrying a
lone surrogate raised UnicodeEncodeError, which subclasses ValueError and reads to a
caller as a clean refusal, while seen.json was already sitting at zero bytes and the
next load returned the empty shape. Validation alone would not have covered a full disk
or a crash mid write either. The encode guard that refuses an unencodable value before
any file is created lives in that shared helper, so this module and the thread store
behave identically rather than merely similarly.
"""

import json

import threads

# None rather than a value, because taking threads.repo_root() at import time is a
# snapshot: rebinding threads.REPO afterwards moved thread_path and left state_path
# pointing at the live worktree, so a test that rebound only the thread store's root
# would have written seen.json into the real _Runs. The sentinel keeps both halves. A
# test that rebinds seen.REPO directly still wins, and otherwise the checkout has exactly
# one definition, read at call time from the module that owns it.
REPO = None

MAPS = ("items", "screens")

# The before value for an item that has never been screened. Lowercase on purpose, so it
# cannot be mistaken for the work item state New, which is a real Azure Boards state.
NEW = "new"

# The after value for an item that has left the current set. Not a work item state and
# not meant to look like one: reconcile filters Closed, Removed, Done and Completed out
# together, so this is genuinely as far as the filter can tell them apart.
DEPARTED = "Closed or removed"


def state_path():
    """The cut point's file, under seen.REPO if one is set and the thread store's root
    otherwise, resolved at call time so rebinding either name moves this file too."""
    root = REPO if REPO is not None else threads.repo_root()
    return root / "_Runs" / ".state" / "seen.json"


def _empty():
    """A fresh empty state, built per call so no caller can mutate a shared default."""
    return {"items": {}, "screens": {}}


def _shaped(raw):
    """The state raw holds, or None if raw is not this shape.

    Used by load to decide whether to degrade and by save to decide whether to refuse,
    so the two can never disagree about what a valid cut point is.
    """
    if not isinstance(raw, dict) or set(raw) != set(MAPS):
        return None
    for name in MAPS:
        pairs = raw[name]
        if not isinstance(pairs, dict):
            return None
        for key, value in pairs.items():
            if not isinstance(key, str) or not isinstance(value, str):
                return None
    return {name: dict(raw[name]) for name in MAPS}


def _refuse_unless_shaped(state):
    """The state, or a ValueError naming what about it would not survive the file."""
    if not isinstance(state, dict):
        raise ValueError(
            "a seen state must be a mapping carrying items and screens (got %r)"
            % (state,))
    missing = [name for name in MAPS if name not in state]
    if missing:
        raise ValueError(
            "a seen state carries both items and screens; %s is missing, and load would "
            "read the file back as the empty shape (got %r)"
            % (" and ".join(missing), state))
    extra = sorted(set(state) - set(MAPS))
    if extra:
        raise ValueError(
            "a seen state does not store %s, so it would be written and read back as "
            "nothing; drop it (got %r)"
            % (", ".join(repr(name) for name in extra), state))
    for name in MAPS:
        pairs = state[name]
        if not isinstance(pairs, dict):
            raise ValueError(
                "%s must be a mapping of one string to another (got %r)" % (name, pairs))
        for key, value in pairs.items():
            if not isinstance(key, str):
                raise ValueError(
                    "%s is keyed by strings; %r would be written as the text %r and read "
                    "back as that text rather than as what was passed, and it would "
                    "collide with the same key given as a string"
                    % (name, key, json.dumps(key)))
            if not isinstance(value, str):
                raise ValueError(
                    "%s[%r] must be a string; %r reads back as a value no screen can "
                    "compare against a work item state" % (name, key, value))
    shaped = _shaped(state)
    if shaped is None:
        raise ValueError("this seen state is not a shape the file can carry (got %r)"
                         % (state,))
    return shaped


def load():
    """The last cut point, or the empty shape if there is not a usable one.

    This is the module's only silent path and it is a deliberate one. A missing file is
    the ordinary first run. A torn file, one written in some other encoding, or one
    holding valid json of the wrong shape are all a cut point that cannot be trusted,
    and the honest degradation is to read every item as new for one screen rather than
    to stop the open over a decoration. Every other function here raises.

    The read goes through the thread store's tolerant reader, so a save that happens to
    be renaming its temp over this file at the moment of the read is waited out rather
    than degraded past. Without that, a collision that lasts microseconds would have
    reported every item as new for a whole screen, which is a wrong answer dressed as a
    deliberate one.
    """
    path = state_path()
    try:
        text = threads.read_text_tolerant(path, default="")
    except (OSError, UnicodeDecodeError):
        return _empty()
    if not text:
        return _empty()
    try:
        raw = json.loads(text)
    except ValueError:
        return _empty()
    shaped = _shaped(raw)
    if shaped is None:
        return _empty()
    return shaped


def save(state):
    """Write the cut point, or raise before touching the file.

    The state is copied out of the caller's dict as it is now, so what lands on disk is
    what was passed at the call rather than whatever the caller does to that dict next.
    The serialized text is parsed back with the same reader load uses and has to come
    back equal, which is the only honest test of whether json kept what it was handed.
    The write is atomic, so nothing short of the whole new file ever replaces the old
    one, and a str Python cannot encode, which passes every check here and only fails at
    the encode, is refused by that same helper before any file is created.
    """
    shaped = _refuse_unless_shaped(state)
    text = json.dumps(shaped, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    back = _shaped(json.loads(text))
    if back != shaped:
        raise ValueError(
            "this seen state does not read back as it was written and would be corrupted "
            "silently; %r reads back as %r" % (shaped, back))
    threads.write_text_atomic(state_path(), text)


def _seen_items(prev):
    """The items map out of a prev in the shape load returns, or a ValueError.

    A prev missing its items key is a caller mistake rather than a corrupt file, and
    treating it as empty would mark every item new, which is exactly the answer that
    looks plausible and is wrong.
    """
    if not isinstance(prev, dict) or "items" not in prev:
        raise ValueError(
            "prev is the nested state load returns, carrying an items map; a flat item to "
            "state map belongs in cur instead (got %r)" % (prev,))
    return _pairs("prev items", prev["items"])


def _pairs(label, pairs):
    """A flat item to state map, or a ValueError naming what is not a string."""
    if not isinstance(pairs, dict):
        raise ValueError("%s must be a mapping of item to state (got %r)"
                         % (label, pairs))
    for key, value in pairs.items():
        if not isinstance(key, str):
            raise ValueError(
                "%s is keyed by the item number as a string; %r would match no item and "
                "read as a new arrival" % (label, key))
        if not isinstance(value, str):
            raise ValueError(
                "%s[%r] must be a work item state as a string (got %r); passing the "
                "nested state where the flat current set belongs looks exactly like this"
                % (label, key, value))
    return pairs


def transitions(prev, cur):
    """Every item that moved since the last screen, changes first and departures after.

    Three row shapes. An item whose state differs carries its old and new state. An item
    absent from prev is a new arrival and its before is the word new. An item present in
    prev and absent from cur has left the current set, and it is reported rather than
    dropped, because reconcile excludes Closed, Removed, Done and Completed from what it
    returns, so an item closed today falls out of cur entirely and comparing the two sets
    alone would never produce the Active to Closed row, which is the transition most
    worth seeing on a close screen. Its after is the literal Closed or removed, wide on
    purpose: the reconcile filter cannot tell a close from a removal, and saying so beats
    guessing or printing nothing.

    Owning that here rather than in the screen is deliberate. This is the module that
    owns the difference between two sets, and a screen that recomputed the difference to
    add the departures would be a second implementation of it, free to drift from this
    one.

    The changed and arrived rows keep cur's order, so the screen reads in the order the
    feed built. Departures follow them, because an item absent from cur has no place in
    cur's order and a stable rule beats an arbitrary interleave; among themselves they
    keep the order the seen state holds.
    """
    before_by_item = _seen_items(prev)
    current = _pairs("cur", cur)
    changed = []
    for item, after in current.items():
        before = before_by_item.get(item, NEW)
        if before != after:
            changed.append({"item": item, "before": before, "after": after})
    for item, before in before_by_item.items():
        if item not in current:
            changed.append({"item": item, "before": before, "after": DEPARTED})
    return changed


def marker(item, prev, cur):
    """The one character delta column for an item on screen.

    A plus for an arrival, absent from prev. A bang for a state that changed since the
    last screen. A dash for a departure, present in prev and absent from cur. A single
    space for one that sat still.

    The dash exists because transitions began returning departures and this function
    kept refusing them, so a caller walking that list to build the marker column got two
    glyphs and two exceptions out of a four row result, which would have taken the screen
    down. Every item transitions returns has a marker, and there is a test that walks a
    result and asserts exactly that, since that is the invariant that broke.

    An item in neither map still raises. That is not a departure and not an arrival, it
    is a question about an item nothing has ever seen, and answering it with any glyph
    would mean inventing a state.
    """
    before_by_item = _seen_items(prev)
    current = _pairs("cur", cur)
    if item not in current:
        if item in before_by_item:
            return "-"
        raise ValueError(
            "%r is in neither the seen state nor the current set, so there is no marker "
            "to give for it; every item a screen shows comes from one or the other"
            % (item,))
    if item not in before_by_item:
        return "+"
    if before_by_item[item] != current[item]:
        return "!"
    return " "
