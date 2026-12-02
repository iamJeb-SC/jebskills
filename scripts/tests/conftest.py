"""Pins the site before ado_note or ai_tone is imported.

The scripts read the tracker and the strict repo names from site config, so a test that
let them read the real one would pass or fail by the machine it ran on. The pin is the
fixture the work and desk suites use, work/tests/site_fixture.json, plus the one key this
section added, tone.strict_repos. That file is not this section's to edit, which is why the
key is added here.

No test in this folder may call az, read the real home folder or read an installed site
file. Every test starts on the company pin and the pin is put back afterwards. A script
started as a child process is pinned through the environment, which siteconfig honours
only while PYTEST_CURRENT_TEST is set, and its PATH is cut down to the system folder so
the real az could not be found even by a script that went looking for it.
"""

import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
WORK = os.path.join(os.path.dirname(SCRIPTS), "work")

for _folder in (SCRIPTS, WORK):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)


def _load_the_guard():
    """The real paths guard, loaded from the work suite's folder by its file, since that
    folder is a package of its own and is not on the path here."""
    spec = importlib.util.spec_from_file_location(
        "jebskills_real_paths_guard", os.path.join(WORK, "tests", "real_paths_guard.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# The guard goes in before siteconfig or either script is imported. The fixture's home and
# the strict repository the pin names are real folders on the machine the fixture was
# written on, and from here on a read of one fails the way it would on any other machine.
# The children this suite starts run isolated, with -I, which ignores PYTHONPATH, so the
# guard is not loaded into them; they are kept off the real folders by the pin each is
# given and by a PATH cut down to the system folder.
real_paths_guard = _load_the_guard()
real_paths_guard.install()

import siteconfig  # noqa: E402

with open(os.path.join(WORK, "tests", "site_fixture.json"), "r", encoding="utf-8") as _fh:
    FIXTURE = json.load(_fh)

HOME = FIXTURE["home"]
COMPANY_SITE = dict(FIXTURE["site"], tone={"strict_repos": ["Cornerstone"]})
siteconfig.pin(site=COMPANY_SITE, home=HOME)

import ado_note  # noqa: E402
import ai_tone  # noqa: E402


def _forget_warning():
    ai_tone._SITE_WARNED = False


def pytest_collection_finish(session):
    """A module that read one of the fixture's real folders as it was imported stops the run."""
    stray = real_paths_guard.since()
    if stray:
        pytest.exit("a module read a real path while the suite was being collected: %s"
                    % real_paths_guard.describe(stray), returncode=3)


@pytest.fixture(autouse=True)
def no_test_reads_a_real_path():
    """A test that was refused a real path fails, even when the code under test swallowed
    the refusal. A test that means to be refused uses real_paths.expecting()."""
    before = real_paths_guard.mark()
    yield
    stray = real_paths_guard.since(before)
    if stray:
        pytest.fail("the test read a real path the fixture names: %s"
                    % real_paths_guard.describe(stray), pytrace=False)


@pytest.fixture
def real_paths():
    """The guard itself, for a test that has to ask it something."""
    return real_paths_guard


@pytest.fixture(autouse=True)
def company_pin(monkeypatch):
    """Start every test on the company pin, with the network shut, and put the pin back."""
    siteconfig.pin(site=copy.deepcopy(COMPANY_SITE), home=HOME)
    _forget_warning()

    def no_network(*args, **kwargs):
        raise AssertionError("a test reached the network")

    monkeypatch.setattr(ado_note.urllib.request, "urlopen", no_network)
    yield
    siteconfig.pin(site=copy.deepcopy(COMPANY_SITE), home=HOME)
    _forget_warning()


@pytest.fixture
def company_site():
    """A copy of the pinned company site a test may change and pin again."""
    return copy.deepcopy(COMPANY_SITE)


@pytest.fixture
def pin():
    """Pin another site, or a home alone so the site file under it is read."""
    def _pin(site=None, home=HOME):
        siteconfig.pin(site=site, home=home)
        _forget_warning()
    return _pin


@pytest.fixture
def damaged_home(tmp_path):
    """A home folder whose installed site file is there and is not JSON."""
    target = tmp_path / "home" / ".claude" / "hooks" / "work"
    target.mkdir(parents=True)
    (target / "site.json").write_text("{ this is not json", encoding="utf-8")
    return tmp_path / "home"


@pytest.fixture
def child(tmp_path):
    """Run a script as a child process, pinned through the environment.

    site is the site the child sees and home the home it sees. With site left as None the
    child reads the site file under home, which is how a damaged file is put in front of
    it. Returns the finished process.
    """
    def _child(argv, site=None, home=HOME, stdin=None):
        pin_file = tmp_path / ("pin-%d.json" % len(list(tmp_path.glob("pin-*.json"))))
        pin_file.write_text(json.dumps({"home": str(home), "site": site}), encoding="utf-8")
        system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        env = dict(os.environ, PATH=system, JEBSKILLS_SITE_PIN=str(pin_file),
                   PYTEST_CURRENT_TEST="scripts/tests")
        return subprocess.run([sys.executable, "-X", "utf8", "-I", "-B"] + list(argv),
                              input=stdin, capture_output=True, text=True,
                              encoding="utf-8", env=env)
    return _child


class InstalledHome:
    """A temp home laid out the way an install leaves one, run with no pin at all.

    The scripts sit in .claude/scripts and siteconfig.py in .claude/hooks/work, so this is
    the only place the unpinned path is exercised: the loader finding the installed copy,
    and siteconfig reading the site file beside it. The child is pointed at the temp home
    through USERPROFILE, which is what Path.home() reads on Windows, and both pin
    variables are taken out of its environment.
    """

    def __init__(self, root):
        self.home = root / "installed-home"
        self.scripts = self.home / ".claude" / "scripts"
        self.installed = self.home / ".claude" / "hooks" / "work"
        self.scripts.mkdir(parents=True)
        self.installed.mkdir(parents=True)
        for name in ("ai_tone.py", "ai_tone_hook.py", "ado_note.py"):
            shutil.copy2(os.path.join(SCRIPTS, name), self.scripts / name)
        shutil.copy2(os.path.join(WORK, "siteconfig.py"), self.installed / "siteconfig.py")

    def write_site(self, site):
        text = site if isinstance(site, str) else json.dumps(site)
        (self.installed / "site.json").write_text(text, encoding="utf-8")

    def run(self, script, argv=(), stdin=None):
        system = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        env = dict(os.environ, PATH=system, USERPROFILE=str(self.home))
        for name in ("JEBSKILLS_SITE_PIN", "PYTEST_CURRENT_TEST", "HOME"):
            env.pop(name, None)
        return subprocess.run([sys.executable, "-X", "utf8", "-I", "-B", str(self.scripts / script)] + list(argv),
                              input=stdin, capture_output=True, text=True,
                              encoding="utf-8", env=env)


@pytest.fixture
def installed_home(tmp_path):
    return InstalledHome(tmp_path)
