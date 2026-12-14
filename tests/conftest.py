"""Pins the site before the installer is loaded, and keeps every test out of the real home.

The installer at the top of the repository is install.py, the work installer lives in a
folder called install and the desk has an install.py of its own, so the one under test is
loaded here by path under a name nothing else has, jebskills_installer.

The pin is the fixture the work and desk suites use, work/tests/site_fixture.json, and it
goes in before anything else is imported. Its home is a real folder on the machine it was
written on, so no test here installs against it: every run passes --home with a folder
under tmp_path, the installer refuses to run from a test without one, and for good measure
the variables Path.home() reads are pointed at an empty folder for the length of each test
and that folder is checked to be empty still when the test is over.
"""

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
WORK = ROOT / "work"

if str(WORK) not in sys.path:
    sys.path.insert(0, str(WORK))

import siteconfig  # noqa: E402

FIXTURE = json.loads((WORK / "tests" / "site_fixture.json").read_text(encoding="utf-8"))
siteconfig.pin(site=FIXTURE["site"], home=FIXTURE["home"])

_spec = importlib.util.spec_from_file_location("jebskills_installer", str(ROOT / "install.py"))
installer = importlib.util.module_from_spec(_spec)
sys.modules["jebskills_installer"] = installer
_spec.loader.exec_module(installer)


@pytest.fixture(autouse=True)
def the_real_home_is_out_of_reach(tmp_path_factory, monkeypatch):
    """Path.home() answers with an empty folder, which is still empty afterwards, and the
    suite's pin is what it was."""
    nowhere = tmp_path_factory.mktemp("not-a-home")
    monkeypatch.setenv("USERPROFILE", str(nowhere))
    monkeypatch.setenv("HOME", str(nowhere))
    before = (siteconfig.home(), siteconfig.load())
    yield
    assert (siteconfig.home(), siteconfig.load()) == before
    assert list(nowhere.iterdir()) == []


def remove_links_under(folder):
    """Take away every junction and symbolic link under a folder, the link only, and say
    how many there were. A link is never followed, here or by the walk."""
    removed = 0
    for entry in list(os.scandir(str(folder))):
        try:
            os.readlink(entry.path)
        except OSError:
            if entry.is_dir(follow_symlinks=False):
                removed += remove_links_under(entry.path)
            continue
        if os.path.islink(entry.path):
            os.unlink(entry.path)
        else:
            os.rmdir(entry.path)
        removed += 1
    return removed


@pytest.fixture(autouse=True)
def no_link_is_left_behind(tmp_path):
    """The links a test made are removed when it is over.

    An installed home holds four junctions that point at desk, work and brief in this checkout.
    Left in a temp folder they are a way into the checkout for whatever clears that folder
    later: before Python 3.12 shutil.rmtree, which pytest clears old temp folders with,
    walked through a junction and deleted what was behind it. So no home outlives its test
    with a link in it, and the checkout is checked to be whole.
    """
    yield
    remove_links_under(tmp_path)
    for name in ("desk/SKILL.md", "desk/desk-board/SKILL.md", "work/SKILL.md",
                 "brief/SKILL.md", "work/siteconfig.py"):
        assert (ROOT / name).is_file(), name


@pytest.fixture
def home(tmp_path):
    path = tmp_path / "home"
    path.mkdir()
    return path


@pytest.fixture(autouse=True)
def launcher(tmp_path, monkeypatch):
    """A py launcher where the installer looks for one, so the commands it writes do not
    depend on what this machine has installed."""
    local = tmp_path / "local"
    path = local / "Programs" / "Python" / "Launcher" / "py.exe"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    return path


@pytest.fixture(autouse=True)
def session_program(monkeypatch):
    """The installer asks the shell where the session program is, and records it when it is
    not in the standard place under the home. What the shell says depends on the machine,
    so here it finds none and no install records one unless the test sets one. Returns a
    function that sets what the shell finds."""
    found = {"path": None}
    monkeypatch.setattr(installer.gate_installer, "_claude_on_path", lambda: found["path"])

    def find(path):
        found["path"] = None if path is None else str(path)
    return find
