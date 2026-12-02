"""The real paths guard is on for the desk suite.

The guard itself is tested in the work suite, where it lives. This only shows that conftest
put it on this process and on the children this suite starts, so a desk test that reads the
fixture's home, its desk root or its canvas shim fails here as it would on another machine.
"""

import subprocess
import sys
from pathlib import Path

import pytest

import siteconfig


def test_the_guard_keeps_this_suite_out_of_the_folders_the_fixture_names(real_paths, tmp_path):
    assert real_paths.installed()
    home = siteconfig.home()
    shim = Path(siteconfig.get("canvas.shim"))
    for path in (home / ".claude" / "settings.json", shim,
                 Path(siteconfig.get("desk.root")) / "a-concern" / "concern.json",
                 Path(siteconfig.get("catalog.repo")) / "_SqlCatalog" / "objects.csv"):
        assert real_paths.refuses(path), path
        with real_paths.expecting() as caught:
            with pytest.raises(FileNotFoundError):
                open(path, "r")
        assert [event for event, _, _ in caught] == ["open"], path
    note = tmp_path / "note.txt"
    note.write_text("kept", encoding="utf-8")
    assert note.read_text(encoding="utf-8") == "kept"
    assert not real_paths.refuses(note) and not real_paths.refuses(Path(__file__))


def test_a_child_this_suite_starts_is_guarded_too(real_paths, tmp_path):
    code = ("import sys; state = getattr(sys, '_jebskills_real_paths_guard', None); "
            "print(bool(state and state['installed']), state and state['role'])")
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True,
                          text=True)
    assert done.stdout.split() == ["True", "child"], (done.stdout, done.stderr)
