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

# The guard goes in before anything else of ours is imported. The fixture's home and its
# tooling root are real folders on the machine the fixture was written on, and from here on
# a read of one fails the way it would on any other machine. The same guard is put on the
# path of every child process a test starts.
from . import real_paths_guard

real_paths_guard.install()
real_paths_guard.with_guard(os.environ)

import siteconfig  # noqa: E402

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

import action_class  # noqa: E402
import run_record  # noqa: E402

# Kept on the module itself, so a test reads the real function and not the patched one.
run_record._real_caller_owns_a_run = run_record.caller_owns_a_run
run_record._real_pause_marker_exists = run_record.pause_marker_exists
run_record._real_desk_names_concern = run_record.desk_names_concern
action_class._real_configured_alias = action_class._configured_alias


def pytest_collection_finish(session):
    """A module that read one of the fixture's real folders as it was imported stops the run."""
    stray = real_paths_guard.since()
    if stray:
        pytest.exit("a module read a real path while the suite was being collected: %s"
                    % real_paths_guard.describe(stray), returncode=3)


@pytest.fixture(autouse=True)
def _no_test_reads_a_real_path():
    """A test that was refused a real path fails, even when the code under test swallowed
    the refusal. A test that means to be refused uses real_paths_guard.expecting()."""
    before = real_paths_guard.mark()
    yield
    stray = real_paths_guard.since(before)
    if stray:
        pytest.fail("the test read a real path the fixture names: %s"
                    % real_paths_guard.describe(stray), pytrace=False)


@pytest.fixture(autouse=True)
def _the_state_store_is_under_tmp(tmp_path, monkeypatch):
    """No test reads or lists the real state store, whoever runs the suite.

    run_record works its four folders out of the pinned home as it loads, and on the machine
    the fixture was written on those are the live store. A test that set none of them, such
    as one asking preprod_store what is declared, listed the real run records there. Each
    is pointed at a folder under tmp before the test, the way the desk suite does it. A test
    that sets its own store does so after this and is not affected. DEFAULT_ROOT is left as
    it is, so a test of the fence on the real store can still name the real folders as a
    value. The folder is not made, so a test that counts what is in its tmp_path finds
    nothing new there unless it writes a record.
    """
    base = tmp_path / "state-nobody-set"
    monkeypatch.setattr(run_record, "RECORD_DIR", base)
    monkeypatch.setattr(run_record, "RUNS_DIR", base / "runs")
    monkeypatch.setattr(run_record, "FINISHED_DIR", base / "finished")
    monkeypatch.setattr(run_record, "MARKER_DIR", base / "markers")


@pytest.fixture(autouse=True)
def _git_is_not_asked_about_aliases(monkeypatch):
    """No test's answer depends on the git configuration of whoever runs the suite.

    The classifier asks git whether a word git does not ship is an alias for push, and git
    answers from the user's own configuration and from the folder the suite was started in.
    Here git is not asked and no word is an alias, which is what a machine with no aliases
    says. A test that needs an alias patches the name again, and the real function is kept
    as action_class._real_configured_alias.
    """
    monkeypatch.setattr(action_class, "_configured_alias", lambda word, cwd=None: None)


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
