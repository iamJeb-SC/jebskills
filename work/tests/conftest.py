"""Shared fixtures for the work suite.

The site config is pinned first, before any module of the package is imported. Every module
works its home folder, its tooling root and its production hosts out of siteconfig when it
is imported, and the literals in this suite assume the values in site_fixture.json, so the
pin is what makes the suite give the same answers under any user name and from any clone.
The same file is named in JEBSKILLS_SITE_PIN, so a hook a test starts as a child process
reads the fixture too and never the home folder of whoever runs the suite.

The structural fence on the binding and declaration writers refuses any caller that belongs
to a live run, by session id or by the session process. The suite runs under Jon's own
session process, and its fixtures start records that carry that same process id, so left
alone every test that binds a concern or declares pre-production would be refused as a run.
This patches the check to say no for every test. The tests of the fence itself read the real
function from run_record._real_caller_owns_a_run.
"""

import json
import os
import sys
from pathlib import Path

import pytest

import siteconfig

FIXTURE_FILE = Path(__file__).resolve().parent / "site_fixture.json"
FIXTURE = json.loads(FIXTURE_FILE.read_text(encoding="utf-8"))

siteconfig.pin(site=FIXTURE["site"], home=FIXTURE["home"])
os.environ[siteconfig.PIN_ENV] = str(FIXTURE_FILE)

# The tone lint the tracker writer imports is loaded here from this checkout's scripts
# folder, before ado_write goes looking for it under the pinned home. That home is a real
# folder only on the machine the fixture was written on, so without this the suite read an
# installed file there and failed at import on every other machine. The folder comes off
# the path again once the module is loaded, so a test that takes the lint away finds none.
REPO_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if (REPO_SCRIPTS / "ai_tone.py").is_file():
    sys.path.insert(0, str(REPO_SCRIPTS))
    try:
        import ai_tone  # noqa: E402,F401
    finally:
        sys.path.remove(str(REPO_SCRIPTS))

import run_record  # noqa: E402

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
