import json
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
WORK = TESTS.parent.parent / "work"
sys.path.insert(0, str(WORK))

import siteconfig  # noqa: E402

# The pin goes in before any desk or work module is imported, because those modules read
# the site config into module level constants as they load. The fixture holds the company
# shaped values and the home folder the suite's literals were written against, so the
# suite gives the same answers under any user name and from any clone location.
FIXTURE = json.loads((WORK / "tests" / "site_fixture.json").read_text(encoding="utf-8"))
siteconfig.pin(site=FIXTURE["site"], home=FIXTURE["home"])

import preprod_store  # noqa: E402
import run_record  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_preproduction_store(tmp_path, monkeypatch):
    """Declarations go to a throwaway folder, never the gate's real marker store."""
    monkeypatch.setattr(preprod_store, "STORE_DIR", tmp_path / "preprod-store")
    monkeypatch.setenv("WORK_STATE_REAL", "1")


@pytest.fixture(autouse=True)
def isolated_binding_store(tmp_path, monkeypatch):
    """No desk test reads or writes the gate's real state folder, whoever is running it."""
    base = tmp_path / "bind-store"
    monkeypatch.setattr(run_record, "RECORD_DIR", base)
    monkeypatch.setattr(run_record, "RUNS_DIR", base / "runs")
    monkeypatch.setattr(run_record, "FINISHED_DIR", base / "finished")
    monkeypatch.setattr(run_record, "MARKER_DIR", base / "markers")
    monkeypatch.setattr(run_record, "caller_owns_a_run", lambda: False)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "desk-test-session")
    # The typed /desk word is what records a desk session for the gate, and these tests never
    # type it, so the check that a binding or declaration came from a recorded desk session is
    # answered yes here. The work suite tests that check itself.
    monkeypatch.setattr(run_record, "desk_names_concern", lambda by, concern: True)
    monkeypatch.setenv("DESK_ROOT", str(tmp_path / "desk"))
