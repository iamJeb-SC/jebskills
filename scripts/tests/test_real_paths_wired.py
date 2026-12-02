"""The real paths guard is on for the scripts suite.

The guard itself is tested in the work suite, where it lives. This only shows that conftest
put it on this process, so a test here that opens the strict repository the company pin
names, or anything under the fixture's home, fails as it would on another machine. The
children this suite starts run isolated and are not guarded, which the last test records.
"""

import os
from pathlib import Path

import pytest

import siteconfig


def test_the_guard_keeps_this_suite_out_of_the_folders_the_pin_names(real_paths, tmp_path):
    assert real_paths.installed()
    home = siteconfig.home()
    for path in (Path("C:/Git/Cornerstone/apps/hcrm/test/helpers/errors.ts"),
                 home / ".claude" / "hooks" / "work" / "site.json",
                 home / ".claude" / "scripts" / "ai_tone.py"):
        assert real_paths.refuses(path), path
        with real_paths.expecting() as caught:
            with pytest.raises(FileNotFoundError):
                open(path, "r")
        assert [event for event, _, _ in caught] == ["open"], path
    with real_paths.expecting() as caught:
        with pytest.raises(FileNotFoundError):
            os.scandir("C:/Git/Cornerstone/apps/hcrm/test/helpers")
    assert len(caught) == 1
    # A look-alike folder and this suite's own files are let through.
    assert not real_paths.refuses("C:/Git/Cornerstone-Platform/apps/x.ts")
    assert not real_paths.refuses(tmp_path / "x") and not real_paths.refuses(Path(__file__))


def test_a_child_of_this_suite_runs_isolated_and_so_without_the_guard(child):
    """The children here are started with -I, the way the installed hooks are, and -I makes
    Python ignore PYTHONPATH, which is the only way the guard gets into a child. What keeps
    them off the real folders is the pin each is given and the PATH cut down to the system
    folder. Recorded as a test so the limit is not forgotten."""
    probe = Path(__file__).with_name("child_reports_the_guard.py")
    done = child([str(probe)], site={})
    assert done.returncode == 0, done
    assert done.stdout.strip() == "False"
