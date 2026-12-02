"""SessionEnd hook. Releases what the session that owned a run left behind.

A run releases its own record at the end of its report, so in the ordinary case this hook
finds nothing to do. It exists for the case that produced the outage this design was
rewritten after: a record left on disk with nobody watching, gating actions for a session
that no longer exists. It finishes a record that is at done or paused or has gone stale,
and marks anything still mid-build as orphaned rather than releasing it, so the baselines
and the verdict survive for whoever reads the run back while the record stops gating
anything.

This hook never blocks and never fails a session end. SessionEnd is documented to fire on
a clear, a resume, a logout and a normal exit, and is silent on a crash or a closed
terminal window, so it is a sweep rather than a guarantee; the staleness rule in
run_record is what covers the cases it never sees.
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
    # damaged site file must not fail a session end. Nothing is swept, and the reason goes
    # to stderr, which is all a SessionEnd hook has.
    if __name__ != "__main__":
        raise
    print("The work hooks cannot run: %s Nothing was swept."
          % siteconfig.repair_message(_site_error), file=sys.stderr)
    sys.exit(0)


def _writing_the_live_store_is_deliberate():
    """Say, for this process, that it means to write the live state store.

    Writing the live store is the whole job of this hook. It is started with an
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
        actions = run_record.sweep(payload.get("session_id", "none"))
    except Exception as exc:
        print("work sweep failed: %s" % exc, file=sys.stderr)
        sys.exit(0)
    for item, action in actions or []:
        print("AB#%s %s" % (item, action))
    sys.exit(0)


if __name__ == "__main__":
    main()
