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

import desksite  # noqa: E402

# The company's house rules are read from under the site folder, and with the fixture's
# home that folder is a real installed path on the machine the fixture was written on. So
# the name is pointed at a copy kept beside the tests before dispatch loads and builds
# HOUSE from it, and no test reads the installed file.
HOUSE_COPY = TESTS / "house_company.md"
desksite.HOUSE_FILE = HOUSE_COPY

import preprod_store  # noqa: E402
import run_record  # noqa: E402


@pytest.fixture(scope="session")
def child_site_pin(tmp_path_factory):
    """The pin file a child process reads, and the home it names, written once a session.

    The home is a folder made for the suite and never the fixture's own, so nothing a
    child derives from it, the session registry or the site folder, is a real path. It is
    not any test's tmp_path either, because several tests count what is in theirs.
    """
    folder = tmp_path_factory.mktemp("child-site")
    home = folder / "home"
    pin = folder / "pin.json"
    pin.write_text(json.dumps({"home": str(home), "site": FIXTURE["site"]}),
                   encoding="utf-8")
    return pin, home


@pytest.fixture(autouse=True)
def pinned_child_processes(child_site_pin, monkeypatch):
    """A desk module started as a child process reads the fixture's site, never the real one.

    The pin above lives in this process only. A test that starts board.py or imports
    threads in a second interpreter would otherwise load the site file under the real
    home, so the child is pinned through the variable siteconfig honours while a test is
    running. Returns the home the child is pinned to.
    """
    pin, home = child_site_pin
    monkeypatch.setenv(siteconfig.PIN_ENV, str(pin))
    return home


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
