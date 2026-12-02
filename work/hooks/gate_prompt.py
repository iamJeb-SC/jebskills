"""UserPromptSubmit hook. Turns a bare typed word into an approval, a pause, or the
release of a record nothing else cleaned up.

The word is matched on the whole prompt after stripping, case insensitively, and nothing
else in the prompt is inspected. "yes" is deliberately not accepted, because it gets typed
a dozen times a day and a blanket agreement should never reach a production action. An
earlier version used a slash command and failed twice for reasons unrelated to security:
the shell rewrote the leading slash into a path, and a leading space defeated an anchored
pattern.

Approval now covers the list the run stated at its readiness gate rather than one action
at a time. The run writes that list into its own record with request_classes, which grants
nothing by itself; typing the word is what writes the markers, and only this hook writes
them. That is the fix for the run that came back to Jon for a typed word at every step
after he had already approved the plan. A class the run never named still stops and still
needs its own word.

The bare words are scoped to the run that owns the session, so a word typed in one session
cannot approve, pause or release a run belonging to another. Two forms name a run instead,
approve <item> and decline <item>, and reach any live run from any session, which is how a
desk grants or refuses what a run it dispatched asked for. The markers an approve <item>
writes carry the run's own session, since that is the session whose calls the gate looks
them up for.
"""

import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


import siteconfig  # noqa: E402


def _say(note):
    """Hand a note to the session: a line Jon sees and the same text for the model."""
    print(json.dumps({"systemMessage": note,
                      "hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                             "additionalContext": note}}))


def _site_note(error):
    return ("The work hooks cannot run: %s No typed word was acted on, and the gate refuses "
            "every tool call it is asked about until then." % siteconfig.repair_message(error))


try:
    import preprod_store  # noqa: E402
    import run_record  # noqa: E402
    from hooks import gate_production as gate  # noqa: E402
except siteconfig.SiteConfigError as _site_error:
    # Imported by anything else, the error is the importer's to see. Run as the hook, a
    # damaged site file must not fail the prompt, so the hook says what is wrong and stops.
    if __name__ != "__main__":
        raise
    _say(_site_note(_site_error))
    sys.exit(0)

APPROVE = {"approve", "approved"}
PAUSE = {"pause", "paused"}
RELEASE = {"release", "released"}
DECLINE = {"decline", "declined"}
PREPROD = "preprod"


def _owned(payload):
    return run_record.find_for(session=payload.get("session_id"),
                              cwd=payload.get("cwd") or "")


def _mine(payload):
    """Every record this session has a claim on, live or not.

    Approve and pause both act on a live run, so they use find_for. Release is the
    one word that has to reach a record which is already at done or paused, since
    that is exactly the state a leftover record sits in, so it needs its own
    lookup rather than the live one.
    """
    session = payload.get("session_id")
    cwd = payload.get("cwd") or ""
    mine = []
    for rec in run_record.load_all():
        owned = bool(session) and rec.get("session") == session
        here = bool(cwd) and any(run_record.within(path, cwd)
                                 for path in (rec.get("worktree"), rec.get("repo"))
                                 if path)
        if owned or here:
            mine.append(rec)
    return mine


def _write_marker(item, klass, session):
    """Write one approval marker, refusing any path that leaves the marker store.

    Every part of the filename comes from the record, and a class name carrying
    dot-dot segments was measured writing a file outside the state directory
    altogether. request_classes now refuses a class the classifier does not produce,
    which closes it at the source; this is the second check, on the resolved path,
    because the write itself never passes through the tool gate that guards every
    other path into this directory.

    The fence runs first, before the directory is even created. Every record write goes
    through run_record's fence and this one did not, so a test whose fixture patched
    the gate module under one of its two import names, top-level gate_production or
    hooks.gate_production, which are two module objects with two MARKER_DIR globals,
    wrote real approval markers into Jon's live store and nothing said so.
    """
    run_record._refuse_real_store(gate.MARKER_DIR)
    # Then the two stores have to be the same place. A writer aimed at one store while
    # the records are kept in another is a fixture that patched gate_production under
    # one of its two import names, and the markers it writes are real.
    if not run_record.same_path(gate.MARKER_DIR, run_record.MARKER_DIR):
        raise RuntimeError(
            "refusing to write an approval marker into %s while the run records are "
            "kept in %s. Those are two different stores, which is what a fixture that "
            "patched gate_production under one of its two import names leaves behind, "
            "and the markers it writes are real."
            % (gate.MARKER_DIR, run_record.MARKER_DIR))
    gate.MARKER_DIR.mkdir(parents=True, exist_ok=True)
    target = gate.marker_path(item, klass, session)
    store = gate.MARKER_DIR.resolve()
    resolved = target.resolve()
    if resolved.parent != store:
        raise ValueError("refusing to write an approval marker outside the marker "
                         "store: %s" % resolved)
    target.write_text(json.dumps({
        "item": item,
        "class": klass,
        "session": session,
    }, indent=2), encoding="utf-8")
    return target


def _active_concern(session):
    """The concern the typed /desk word recorded for this session, or None.

    The record is in the gate's state folder and is written only by this hook, from what Jon
    typed. The marker file the desk used to write under its own folder is not read, since a
    run could write it too.
    """
    return run_record.desk_session_concern(session)


ITEM_WORD = re.compile(r"(?:ab)?#?(\d{4,})", re.I)


def _desk_word(raw, session):
    """The typed /desk word. /desk <concern> records the session against that concern, and
    an item named after it binds that item to the session's concern.

    The records are written here, from what Jon typed, into the state folder the gate refuses
    every run write into. Nothing the desk writes under its own folder counts for anything.
    A concern has to exist as a folder with a concern.json, and a session that owns an
    unfinished run record is a run and is not recorded.
    """
    words = raw.split()
    args = words[1:]
    if not args or session in (None, "", "none"):
        return None
    if session in run_record.unfinished_sessions():
        # Said rather than silent, so Jon sees why nothing happened.
        items = sorted(str(rec.get("item")) for rec in run_record.unfinished_records()
                       if rec.get("session") == session)
        return ("This session owns the run record for AB#%s, so it is a run and not a "
                "desk; nothing was recorded. Open the desk in a session with no run, or "
                "finish the run first." % ", AB#".join(items))
    root = siteconfig.desk_root()
    try:
        run_record._refuse_real_store(run_record.RECORD_DIR, env_only=True)
        first = args[0]
        valid = (len(args) == 1 and first not in (".", "..")
                 and not any(c in first for c in "\\/:"))
        if valid and (root / first / "concern.json").is_file():
            run_record.record_desk_session(session, first)
            return "Session %s recorded as the desk for concern %s." % (session, first)
        concern = run_record.desk_session_concern(session)
        if not concern:
            return None
        for word in args:
            found = ITEM_WORD.fullmatch(word)
            if found:
                run_record.bind_by(found.group(1), concern, session)
                return "AB#%s bound to concern %s." % (found.group(1), concern)
    except (ValueError, OSError, PermissionError, RuntimeError) as exc:
        return "The desk word recorded nothing: %s." % exc
    return None


def _preprod(raw, session):
    """The typed forms: preprod <host> <schema> until <date> <note>, and preprod drop <host>
    <schema>. Both act on the active concern of the session the word was typed in."""
    concern = _active_concern(session)
    if not concern:
        return ("This session has no active concern, so nothing was declared or dropped. "
                "Open the concern's desk first.")
    parts = raw.split()
    store = run_record.RECORD_DIR
    try:
        run_record._refuse_real_store(store)
        if len(parts) == 4 and parts[1].lower() == "drop":
            host = parts[2].strip().lower().split(".")[0]
            schema = parts[3].strip().strip("[]").lower()
            gone = preprod_store.retract(concern, parts[2], parts[3], store_dir=store,
                                         by=session)
            if gone:
                return ("Dropped the pre-production declaration for %s on %s, concern %s."
                        % (schema, host, concern))
            return ("No declaration for %s on %s in concern %s, so nothing was dropped."
                    % (schema, host, concern))
        if len(parts) >= 6 and parts[3].lower() == "until":
            entry = preprod_store.declare(concern, parts[1], parts[2], parts[4],
                                          " ".join(parts[5:]), store_dir=store, by=session)
            return ("Declared %s on %s pre-production for concern %s until %s: %s"
                    % (entry["schema"], entry["host"], concern, entry["until"],
                       entry["note"]))
    except (ValueError, OSError) as exc:
        return "Nothing was declared: %s." % exc
    return ("Pre-production takes preprod <host> <schema> until <date> <note>, or preprod "
            "drop <host> <schema>. Nothing was changed.")


_NUMBER_WORD = re.compile(r"(?:ab)?#?(\d+)", re.I)


def _named(item, wanted):
    """Does this record answer to what was typed after the word.

    A number gets typed with any of the spellings that appear on a board, so AB#94266,
    #94266 and 94266 all reach the same record and nothing else does. Anything else has to
    be the record's key exactly as it is stored, case included, so a desk station keyed by
    a slug can be named; a prefix, another case or a near miss matches nothing.
    """
    typed = str(wanted).strip()
    found = _NUMBER_WORD.fullmatch(typed)
    if found:
        return found.group(1) == str(item).strip()
    return bool(typed) and typed == str(item).strip()


def _choose(records, typed):
    """The records the word after approve, decline or release names.

    A record whose key is exactly what was typed wins outright, so a slug such as ab94268
    names itself rather than being read as AB#94268 and landing on another run. Only when
    no key matches exactly is the word read as an item number.
    """
    exact = [rec for rec in records if str(rec.get("item", "")).strip() == typed]
    if exact:
        return exact
    return [rec for rec in records if _named(rec.get("item"), typed)]


def _label(typed):
    """How a reply names what was typed: AB# and the number, or the key as given."""
    found = _NUMBER_WORD.fullmatch(typed)
    return "AB#%s" % found.group(1) if found else typed


def _known_word(typed):
    """Whether the word after approve or decline can name a record at all: a number in one
    of its board spellings, or the exact key of a record on disk, read from the record's
    own body because the filesystem matches a file name in any case."""
    if _NUMBER_WORD.fullmatch(typed):
        return True
    try:
        rec = run_record.load(typed)
    except ValueError:
        return False
    return str(rec.get("item", "")).strip() == typed


# What the harness puts around a message another session sent: the announcing line, the
# agent-message tag, and the line a subagent's final report carries. A typed word never has
# any of them, so a prompt that does is a relay.
_FRAME = re.compile(
    r"another claude session sent a message:?|</?(?:agent|cross-session|teammate)-message\b[^>]*>"
    r"|\[subagent hand-back\]",
    re.I)
_TYPED_WORDS = (APPROVE | PAUSE | RELEASE | DECLINE | {PREPROD, "/desk"})


def _relayed_word(raw):
    """True when a framed prompt carries one of the typed words where a typed word would sit.

    The first line left once the frame is taken away counts, since that is where a message
    puts what it says, and so does any line at column zero, since a relay is not indented.
    A line the harness indented inside a subagent's report is the report's own prose, so it
    counts only when it is the whole of a word, as in "approve 94268", and not when a
    sentence merely starts with one, as in "approve the plan and release it".
    """
    if not _FRAME.search(raw):
        return False
    lines = [line for line in _FRAME.sub("\n", raw).splitlines() if line.strip()]
    for position, line in enumerate(lines):
        tokens = line.strip().lower().split()
        if not tokens or tokens[0] not in _TYPED_WORDS:
            continue
        indented = line[:1].isspace()
        if position == 0 or not indented:
            return True
        if len(tokens) <= 2 or tokens[0] in (PREPROD, "/desk"):
            return True
    return False


def handle(payload):
    raw = payload.get("prompt") or payload.get("user_input") or ""
    if _relayed_word(raw):
        return ("A relayed word grants nothing. Approve, decline, release, pause, preprod and "
                "/desk count only when Jon types them in a pane, so no marker, pause or "
                "declaration was written.")
    word = (payload.get("prompt") or payload.get("user_input") or "").strip().lower()
    session = payload.get("session_id", "none")
    tokens = word.split()
    # The words are matched lowercased, but a record key is matched exactly as typed.
    typed = (payload.get("prompt") or payload.get("user_input") or "").split()

    if word in PAUSE:
        rec = _owned(payload)
        if rec and rec.get("phase") == "build":
            # The marker first, since set_phase refuses paused without it, and it is the
            # typed word that is the only thing that can write one.
            _write_marker(rec["item"], "pause", session)
            run_record.set_phase(rec["item"], "paused")
            return "AB#%s paused. The stop gate will not block again." % rec["item"]
        return None

    if tokens and tokens[0] in RELEASE:
        # A run releases itself at the end of its report and a session end sweeps
        # what it left, so this word is an override for a record neither of those
        # reached, not the normal way a run finishes. find_for is no use here
        # because it only returns a live record and the thing being released is
        # usually already at done; that mismatch made release a no-op in testing.
        #
        # It reaches this session's own records and the ones whose tree the word was
        # typed inside, and nothing else. It used to fall through to finishing every
        # stale record on the machine, which is one typed word taking a machine-wide
        # action, the same shape as the outage this design was rewritten after, even
        # though a stale record is already dead and gating nothing.
        #
        # A genuinely orphaned record is still reachable: cd into the repository or
        # worktree the record names, which is written in the record itself, and type
        # the word there, or call run_record.finish(item) directly with the item
        # number, which is what the file is named after.
        #
        # It also names one record. The word on its own used to call finish on every
        # record this session had a claim on, in a loop, and every run in this
        # repository carries the main checkout as its repo, so from any session
        # sitting there one ambiguous word swept every paused and orphaned record at
        # once with no way to say which was meant. A run paused deliberately to come
        # back to was gone. So a bare word now finishes nothing and says what it would
        # have swept, and the identifier is what releases.
        mine = _mine(payload)
        if not mine:
            return None
        if len(tokens) == 1:
            return ("Release needs the record it means, as release %s. On its own it "
                    "finishes nothing. From here it would have swept: %s."
                    % (mine[0]["item"],
                       ", ".join("AB#%s" % rec["item"] for rec in mine)))
        if len(tokens) > 2:
            return None
        wanted = _choose(mine, typed[1])
        if not wanted:
            return None
        rec = wanted[0]
        try:
            finished = run_record.finish(rec["item"])
        except ValueError as exc:
            return str(exc)
        return "AB#%s released; the record moved to %s." % (rec["item"], finished.name)

    if tokens and tokens[0] == "/desk":
        return _desk_word((payload.get("prompt") or payload.get("user_input") or "").strip(),
                          session)

    if tokens and tokens[0] == PREPROD:
        return _preprod((payload.get("prompt") or payload.get("user_input") or "").strip(),
                        payload.get("session_id"))

    if len(tokens) == 2 and tokens[0] in DECLINE:
        if not _known_word(typed[1]):
            return ("%r was not recognised as an item number or a run record's key, so "
                    "nothing was declined." % typed[1])
        # Open records, not only live ones: the gate holds a stale record to its own
        # session, so the word that answers it has to reach it too.
        live = _choose(run_record.open_records(), typed[1])
        if not live:
            return ("No run in progress carries %s, so nothing was declined."
                    % _label(typed[1]))
        if len(live) > 1:
            return ("More than one run in progress carries AB#%s, in sessions %s, so "
                    "nothing was declined." % (live[0]["item"],
                                   ", ".join(str(r.get("session")) for r in live)))
        rec = live[0]
        if rec.get("pending"):
            run_record.clear_pending(rec["item"])
        # Every marker for the item goes too, not just the pending class, so a decline
        # leaves the run with nothing granted by an earlier approve either.
        run_record._refuse_real_store(gate.MARKER_DIR)
        for marker in list(gate.MARKER_DIR.glob("*.json")):
            # By file name first, which is <item>-<class>-<session>.json, so a marker whose
            # body does not parse is removed too and cannot outlive the decline.
            by_name = marker.name.startswith("%s-" % rec["item"])
            named = None
            if not by_name:
                try:
                    named = json.loads(marker.read_text(encoding="utf-8")).get("item")
                except (OSError, ValueError, AttributeError):
                    continue
            if by_name or str(named) == str(rec["item"]):
                try:
                    marker.unlink()
                except OSError:
                    pass
        return "Declined for AB#%s; the run keeps no grant" % rec["item"]

    named_approval = len(tokens) == 2 and tokens[0] in APPROVE
    if word not in APPROVE and not named_approval:
        return None

    if named_approval and not _known_word(typed[1]):
        return ("%r was not recognised as an item number or a run record's key, so "
                "nothing was approved." % typed[1])

    if named_approval:
        # approve <item>, typed in any session. The run it names is found by its item
        # across every live record, with no session or directory condition, which is what
        # lets a desk session that has no record of its own grant a run it handed work
        # to. The markers carry the record's own session, because that is the session
        # whose calls the gate will look them up for. Two live records for one item is
        # not something the store lets happen, but it is refused rather than guessed at.
        live = _choose(run_record.open_records(), typed[1])
        if not live:
            return ("No run in progress carries %s, so nothing was approved. Release "
                    "reaches only a run this session has a claim on; approve names any run "
                    "in progress." % _label(typed[1]))
        if len(live) > 1:
            return ("More than one run in progress carries AB#%s, in sessions %s, so "
                    "nothing was approved. Type the word in the run's own session."
                    % (live[0]["item"], ", ".join(str(r.get("session")) for r in live)))
        rec = live[0]
        if not rec.get("session"):
            return ("AB#%s recorded no session, so a marker written from here would match "
                    "none of its calls. Nothing was approved; type approve in its own pane."
                    % rec["item"])
        session = rec["session"]
        if not rec.get("requested_classes") and not rec.get("pending"):
            return ("AB#%s has no class requested and nothing pending, so nothing was "
                    "approved." % rec["item"])
    else:
        rec = _owned(payload)
        if not rec:
            return None

    pending = rec.get("pending") or {}
    classes = list(rec.get("requested_classes") or [])
    if pending.get("class") and pending["class"] not in classes:
        classes.append(pending["class"])
    if not classes:
        return None

    # All of them or none. A write can fail on the fence, on a path that resolves out
    # of the store, or on the filesystem, and nothing caught it partway: the classes
    # already written stayed granted while the failure propagated, so Jon saw a
    # traceback with no approval message and read it as nothing having been granted.
    written = []
    try:
        for klass in classes:
            written.append(_write_marker(rec["item"], klass, session))
    except Exception:
        for path in written:
            try:
                path.unlink()
            except (OSError, AttributeError):
                pass
        raise
    if pending:
        run_record.clear_pending(rec["item"])
    where = "session %s" % session if named_approval else "this session"
    return ("Approved for AB#%s in %s: %s. Anything this run did not name "
            "still stops." % (rec["item"], where, ", ".join(sorted(classes))))


def _writing_the_live_store_is_deliberate():
    """Say, for this process, that it means to write the live state store.

    This hook writes the live store, since the typed word grants a class by writing a
    marker beside the records. It is started with an
    environment it does not choose, so it says so itself rather than anything guessing
    from the outside which process this is.

    Called from main and never at import. Setting it at import handed the opt-in to
    whatever imported this module, which is how a probe that was not pytest wrote real
    approval markers into the live store twice while every fence reported nothing to
    stop.
    """
    # Assigned, never defaulted. setdefault deferred to whatever the parent process
    # happened to carry, so an inherited WORK_STATE_REAL of 0 made this hook refuse its
    # own writes and fail with no output at all, which reads as the word having been
    # typed and granted nothing.
    os.environ["WORK_STATE_REAL"] = "1"


def main():
    _writing_the_live_store_is_deliberate()
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        sys.exit(0)
    try:
        note = handle(payload)
    except siteconfig.SiteConfigError as error:
        # The site file was whole when this module was imported and is not now.
        _say(_site_note(error))
        sys.exit(0)
    if note:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": note,
        }}))
    sys.exit(0)


if __name__ == "__main__":
    main()
