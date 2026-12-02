"""UserPromptSubmit and PostToolUse hook. Warns when this session's context passes 150,000
tokens, again at each further 25,000, and once per weekly window when the weekly rate
limit reaches 90 percent.

_Tooling/Token-Usage-Analysis.md measured that cost grows with the square of session
length, that sessions here run to 400 to 600 turns without ever compacting, and that
ending or compacting at about 150K context is the single largest saving. The thresholds
are Jon's. The status line writes the numbers through usage_state.py, since no hook
payload carries them, and this reads them back.

It runs after every tool call as well as on every prompt. Prompt-only missed most of it:
replayed against 127 real sessions, context was already at a median of 188K by the first
prompt that could warn, and three one-prompt /work sessions at 366K, 301K and 208K never
warned at all, because a /work run does its whole job inside a single prompt. Inside a
subagent it says nothing, since the subagent's calls share the session id and would spend
the main thread's warning on a model that cannot act on it.

It never blocks anything. It prints a hook JSON with a short systemMessage for Jon and an
additionalContext for the model, labelled with the event that called it, or prints
nothing, and it always exits 0; any error at all is swallowed, because a guardrail that
can stop a prompt or a tool call is worse than none.

The context figure has no age limit. The status line redraws after every API call and
every /compact, so the last figure is the current one however long ago it was written; a
ten-minute limit left 10 of 146 replayed sessions never warned. The weekly figure is
dropped once its own resets_at has passed, because after that it describes a window that
is over.

The context warning repeats only when the count crosses into a new 25K step, so running
on every tool call does not nag, and it arms again only when the count falls back under
150,000, which is what a /compact does. Any drop used to arm it, and three repeat
warnings in 1,057 replayed turns came from drops that were not compactions at all: a
model switch from 171K to 135K, and 314K down to 283K. The weekly warning is keyed on the
window's resets_at, so it fires once per window rather than once per session.

Each warning is claimed with an exclusive file creation before it is shown. Two tool
results landing within a few milliseconds both read the marks before either wrote them,
and both warned, in 15 of 20 staged trials; about half a percent of real tool results
land inside 500 ms of each other. The claim is the one step that cannot be done twice,
and it is released again if the marks then fail to save.
"""

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


import siteconfig  # noqa: E402

try:
    from hooks import usage_state  # noqa: E402
except siteconfig.SiteConfigError:
    # Only a pin that cannot be read gets here, since the cache folder hangs off the home
    # folder and nothing else. Run as the hook it stays silent, as it does on any error.
    if __name__ != "__main__":
        raise
    sys.exit(0)

CONTEXT_THRESHOLD = 150_000
CONTEXT_STEP = 25_000
WEEKLY_THRESHOLD = 90

# resets_at is a server epoch that should not move within a window. A later value only
# counts as a new window when it is at least this much later, so a value that wobbles by
# a few seconds between responses cannot turn the weekly warning into a nag.
NEW_WINDOW_SECONDS = 3600

EVENTS = ("UserPromptSubmit", "PostToolUse")

_UNSET = object()


def _step_for(tokens):
    """The 25K step a count sits in, counted from the threshold."""
    return CONTEXT_THRESHOLD + int((tokens - CONTEXT_THRESHOLD) // CONTEXT_STEP) * CONTEXT_STEP


def _live_weekly(state, now):
    """The weekly percent, or None once the window it describes has reset."""
    weekly = state.get("weekly_percent")
    if not usage_state.is_number(weekly):
        return None
    resets = state.get("weekly_resets_at")
    if usage_state.is_number(resets) and resets <= now:
        return None
    return weekly


def _claim(session, name):
    """Take a warning that can only be taken once, and say whether this call took it.

    The file creation is the whole mechanism: O_EXCL either creates the file or fails,
    with nothing in between for a second process to slip into, which a read of the marks
    followed by a write of them plainly has. Returns the claim's path so the caller can
    give it back if the warning does not go out after all, or None when another call
    already holds it or the filesystem refused.
    """
    path = usage_state.CACHE_DIR / ("%s.%s.claim" % (session, name))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except OSError:
        return None
    os.close(handle)
    return path


def _release(paths):
    for path in paths:
        try:
            path.unlink()
        except OSError:
            pass


def _new_window(marks, resets):
    warned_for = marks.get("weekly_warned_for", _UNSET)
    if warned_for is _UNSET:
        return True
    if usage_state.is_number(warned_for) and usage_state.is_number(resets):
        return resets - warned_for >= NEW_WINDOW_SECONDS
    return resets != warned_for


def decide(payload, now=None):
    """The hook output for one prompt or tool call, or None to stay silent."""
    if not isinstance(payload, dict) or payload.get("agent_id"):
        return None
    session = payload.get("session_id")
    state = usage_state.read(session)
    if not state:
        return None
    now = time.time() if now is None else now

    marks = usage_state.read_guard(session) or {}
    before = dict(marks)
    notes = []
    context = []
    claimed = []

    tokens = state.get("context_tokens")
    if usage_state.is_number(tokens):
        warned = marks.get("context_step")
        warned = warned if usage_state.is_number(warned) else 0
        arm = marks.get("arm")
        arm = int(arm) if usage_state.is_number(arm) else 0
        if warned and tokens < CONTEXT_THRESHOLD:
            # Armed again, and counted, because the claim for a step is spent once and
            # the ladder starts at 150K again after a compaction.
            warned = 0
            arm += 1
            marks["context_step"] = 0
            marks["arm"] = arm
        if tokens >= CONTEXT_THRESHOLD:
            step = _step_for(tokens)
            claim = _claim(session, "step-%d-%d" % (arm, step)) if step > warned else None
            if claim:
                claimed.append(claim)
                marks["context_step"] = step
                notes.append("Context is at %dK tokens, past the 150K guardrail. Finish the "
                             "current item, then /clear or /compact." % int(tokens // 1000))
                context.append(
                    "Usage guardrail: this session's context is at %s tokens, past the "
                    "150,000 point where each turn's cost climbs fastest. Finish the item "
                    "you are on without starting new work, and at that boundary suggest "
                    "that Jon run /clear or /compact before going further."
                    % format(int(tokens), ","))
        if marks != before:
            marks["last_seen"] = int(tokens)

    weekly = _live_weekly(state, now)
    if weekly is not None and weekly >= WEEKLY_THRESHOLD:
        resets = state.get("weekly_resets_at")
        resets = resets if usage_state.is_number(resets) else None
        window = "weekly-%d" % resets if resets is not None else "weekly-none"
        claim = _claim(session, window) if _new_window(marks, resets) else None
        if claim:
            claimed.append(claim)
            marks["weekly_warned_for"] = resets
            notes.append("Weekly rate limit is at %s percent." % _percent(weekly))
            context.append(
                "Usage guardrail: the weekly rate limit is at %s percent. Keep the "
                "remaining work lean and tell Jon before starting anything large, such as "
                "a fan-out of subagents." % _percent(weekly))

    if marks != before and not usage_state.write_guard(session, marks):
        # A mark that cannot be saved would fire on every call, which is the nagging
        # this is built to avoid, so an unsaved warning is not shown at all, and the
        # claim goes back so the warning is not lost either.
        _release(claimed)
        return None
    if not notes:
        return None
    out = {"systemMessage": " ".join(notes)}
    event = payload.get("hook_event_name") or "UserPromptSubmit"
    if event in EVENTS:
        out["hookSpecificOutput"] = {"hookEventName": event,
                                     "additionalContext": " ".join(context)}
    return out


def _percent(value):
    return ("%d" % value) if float(value).is_integer() else ("%.1f" % value)


def site_warning(payload):
    """A hook output saying the site file is damaged, once per session, or None.

    This hook reads nothing from the site file, so a damaged one does not stop it. It still
    says so, because it is one of the two hooks whose output Jon sees on every prompt, and
    the fault is the same one the production gate is refusing tool calls for. Once per
    session, claimed the way a usage warning is, so it does not repeat after every tool
    call. Inside a subagent it says nothing, like the rest of this hook.
    """
    if not isinstance(payload, dict) or payload.get("agent_id"):
        return None
    try:
        siteconfig.load()
        return None
    except siteconfig.SiteConfigError as error:
        note = "The work hooks cannot run: %s" % siteconfig.repair_message(error)
    session = payload.get("session_id")
    if not usage_state.safe_session(session) or not _claim(session, "site-damaged"):
        return None
    out = {"systemMessage": note}
    event = payload.get("hook_event_name") or "UserPromptSubmit"
    if event in EVENTS:
        out["hookSpecificOutput"] = {"hookEventName": event, "additionalContext": note}
    return out


def _merged(first, second):
    """Two hook outputs as one, since the hook prints a single JSON document."""
    if not first or not second:
        return first or second
    out = {"systemMessage": "%s %s" % (first["systemMessage"], second["systemMessage"])}
    specific = [o["hookSpecificOutput"] for o in (first, second) if "hookSpecificOutput" in o]
    if specific:
        out["hookSpecificOutput"] = {
            "hookEventName": specific[0]["hookEventName"],
            "additionalContext": " ".join(s["additionalContext"] for s in specific)}
    return out


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        sys.exit(0)
    out = None
    try:
        out = decide(payload)
    except Exception:
        pass
    try:
        out = _merged(out, site_warning(payload))
    except Exception:
        pass
    try:
        if out:
            print(json.dumps(out))
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    main()
