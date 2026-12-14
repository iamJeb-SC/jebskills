"""Pins the site before post_brief or the work modules are imported.

The pin is the fixture the work suite uses, work/tests/site_fixture.json, so the tracker is
the company's and the owner is Jon. The real paths guard from the work suite goes in first,
so a read of the fixture's home folder fails here the way it would on any other machine.
The tone lint is loaded from this checkout's scripts folder before ado_write looks for it
under the pinned home. Every test starts with the HTTP layer refusing.
"""

import importlib.util
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BRIEF = os.path.dirname(HERE)
ROOT = os.path.dirname(BRIEF)
WORK = os.path.join(ROOT, "work")
SCRIPTS = os.path.join(ROOT, "scripts")


def _load_the_guard():
    spec = importlib.util.spec_from_file_location(
        "jebskills_real_paths_guard", os.path.join(WORK, "tests", "real_paths_guard.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


real_paths_guard = _load_the_guard()
real_paths_guard.install()

for _folder in (WORK, BRIEF):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)

import siteconfig  # noqa: E402

with open(os.path.join(WORK, "tests", "site_fixture.json"), "r", encoding="utf-8") as _fh:
    FIXTURE = json.load(_fh)

siteconfig.pin(site=FIXTURE["site"], home=FIXTURE["home"])

sys.path.insert(0, SCRIPTS)
try:
    import ai_tone  # noqa: E402,F401
finally:
    sys.path.remove(SCRIPTS)

import ado_read  # noqa: E402
import ado_write  # noqa: E402
import post_brief  # noqa: E402


def pytest_collection_finish(session):
    stray = real_paths_guard.since()
    if stray:
        pytest.exit("a module read a real path while the suite was being collected: %s"
                    % real_paths_guard.describe(stray), returncode=3)


@pytest.fixture(autouse=True)
def no_test_reads_a_real_path():
    before = real_paths_guard.mark()
    yield
    stray = real_paths_guard.since(before)
    if stray:
        pytest.fail("the test read a real path the fixture names: %s"
                    % real_paths_guard.describe(stray), pytrace=False)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test reached Azure DevOps over HTTP")
    monkeypatch.setattr(ado_read, "request", refuse)
    monkeypatch.setattr(ado_read, "token", refuse)
