"""Shared fixtures for the work suite.

The structural fence on the binding and declaration writers refuses any caller that belongs
to a live run, by session id or by the session process. The suite runs under Jon's own
session process, and its fixtures start records that carry that same process id, so left
alone every test that binds a concern or declares pre-production would be refused as a run.
This patches the check to say no for every test. The tests of the fence itself read the real
function from run_record._real_caller_owns_a_run.
"""

import pytest

import run_record

# Kept on the module itself, so a test reads the real function and not the patched one.
run_record._real_caller_owns_a_run = run_record.caller_owns_a_run
run_record._real_pause_marker_exists = run_record.pause_marker_exists
run_record._real_desk_names_concern = run_record.desk_names_concern


@pytest.fixture(autouse=True)
def _the_suite_is_not_a_run(monkeypatch):
    monkeypatch.setattr(run_record, "caller_owns_a_run", lambda: False)
    # Most tests move records to paused or bind and declare as a desk, with no typed word and
    # no marker on disk. The tests of those checks read the real functions saved above.
    monkeypatch.setattr(run_record, "pause_marker_exists", lambda item: True)
    monkeypatch.setattr(run_record, "desk_names_concern", lambda by, concern: True)
    # The desk's session, which writes bindings and declarations and has no run record.
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "desk-suite-session")
    yield
