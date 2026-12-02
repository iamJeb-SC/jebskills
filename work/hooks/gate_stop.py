"""Stop hook. Blocks once when the run this session owns is in its build phase with no
falsifier verdict.

It blocks once and then lets go. An unconditional version ran one hundred and sixteen
consecutive times in testing, well past the eight the documentation promises, so the cap
is not something to lean on. The payload's own stop_hook_active flag resets at every turn
boundary rather than staying set for the whole run, so relying on it alone turned "block
once per run" into "block once per turn": it fired four times in a single session before
this was caught. stop_hook_active is kept as a free, correct short-circuit for a
re-entrant call within the same turn, but the real once-per-run cap is a sentinel file
keyed on the item and the session, since the run record itself belongs to the loop and is
not this hook's to write.

The sentinel now lives beside the run record so that run_record.finish removes it along
with the run's approvals. A finished run used to leave its sentinels behind; two of them
from this morning were still on disk hours later.
"""

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


import siteconfig  # noqa: E402

try:
    import run_record  # noqa: E402
except siteconfig.SiteConfigError as _site_error:
    # Imported by anything else, the error is the importer's to see. Run as the hook, a
    # damaged site file must never hold a stop open, so the hook says what is wrong in a
    # line Jon sees and lets the stop through.
    if __name__ != "__main__":
        raise
    print(json.dumps({"systemMessage": "The work hooks cannot run: %s"
                      % siteconfig.repair_message(_site_error)}))
    sys.exit(0)


def nag_marker_path(item, session):
    return run_record.RECORD_DIR / (".stop-nagged-%s-%s" % (item, session))


def decide(payload):
    if payload.get("stop_hook_active"):
        return 0, ""
    rec = run_record.needs_stop_block(session=payload.get("session_id"),
                                     cwd=payload.get("cwd") or "")
    if not rec:
        return 0, ""
    item = rec.get("item")
    session = payload.get("session_id", "none")
    marker = nag_marker_path(item, session)
    if marker.exists():
        return 0, ""
    # Fenced like every other write into the state store. This one had no fence at
    # all, and it is a file that suppresses the stop block for an item and a session.
    run_record._refuse_real_store(run_record.RECORD_DIR)
    marker.parent.mkdir(parents=True, exist_ok=True)
    # The item goes inside the file as well as into its name, so finishing a run can
    # tell its own sentinels from those of a run whose item merely starts the same way.
    marker.write_text(json.dumps({"item": item, "session": session}),
                      encoding="utf-8")
    return 2, ("AB#%s is still in the build phase with no falsifier verdict. "
               "Run the falsifier and record a verdict with measured numbers, "
               "or type the single word pause to stop here." % item)


def _writing_the_live_store_is_deliberate():
    """Say, for this process, that it means to write the live state store.

    This hook writes its own nag sentinel beside the records. It is started with an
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
    code, message = decide(payload)
    if code == 2:
        print(message, file=sys.stderr)
    sys.exit(code)


if __name__ == "__main__":
    main()
