"""Windows is the only platform that has to work, and nothing may fail at import elsewhere.

The child tells the os module it is on posix before anything else is imported, which is as
close to another platform as a Windows machine gets, and then imports every module. The
calls that reach for kernel32 or for Windows PowerShell have to answer quietly there.

pid_alive is not called in the child. Off Windows it asks with os.kill and signal 0, and on
the Windows that is really underneath, signal 0 is a console control event.
"""

import json
from pathlib import Path

import pytest

from hooks import notify_finished

from . import pinned

FIXTURE = json.loads((Path(__file__).resolve().parent / "site_fixture.json").read_text(
    encoding="utf-8"))

MODULES = ["siteconfig", "action_class", "run_record", "preprod_store", "readers", "policy",
           "hooks.gate_production", "hooks.gate_prompt", "hooks.gate_stop",
           "hooks.sweep_session", "hooks.usage_guard", "hooks.usage_state",
           "hooks.notify_finished", "install.install_hooks", "tools.replay",
           "tools.corpus_from_transcripts"]

POSIX = """
import os
# The standard library's own shutil asks for the posix module when it is first imported
# with os.name saying posix, and Windows has none. That is the fake's doing and nothing
# the package does, so shutil and tempfile, which brings it in, are imported beforehand.
import shutil, tempfile
os.name = "posix"
import importlib, json
imported = []
for name in json.loads(sys.argv[1]):
    importlib.import_module(name)
    imported.append(name)
import readers, run_record
from hooks import notify_finished
from pathlib import Path
found = readers.lookup("sdproddw", "stg", "Scratch", cache_dir=Path(sys.argv[2]))
print("RESULT " + json.dumps({
    "name": os.name, "imported": imported,
    "table": run_record._process_table(), "image": run_record._image_path(os.getpid()),
    "toast": notify_finished.launch_toast("title", "message"),
    "verdict": found["verdict"], "reason": found["reason"],
}))
"""


@pytest.mark.parametrize("site", [FIXTURE["site"], {}], ids=["a company site", "no site"])
def test_every_module_imports_with_the_platform_faked_to_posix(tmp_path, site):
    home = tmp_path / "home"
    home.mkdir()
    pin = pinned.write_pin(tmp_path, site, home)
    seen = pinned.result_of(pinned.run_code(
        POSIX, pin, home, args=[json.dumps(MODULES), str(tmp_path / "cache")]))
    assert seen["name"] == "posix"
    assert seen["imported"] == MODULES
    assert seen["table"] == {} and seen["image"] is None
    assert seen["toast"] is False
    assert seen["verdict"] == "unmeasured"
    if site:
        assert "not available on this platform" in seen["reason"]
    else:
        assert "no catalog is configured" in seen["reason"]


def test_a_toast_that_cannot_start_powershell_returns_quietly(tmp_path, monkeypatch):
    script = tmp_path / "show_toast.ps1"
    script.write_text("# stand-in", encoding="utf-8")
    monkeypatch.setattr(notify_finished, "TOAST_SCRIPT", script)

    def missing(*args, **kwargs):
        raise FileNotFoundError("powershell is not on this machine")
    monkeypatch.setattr(notify_finished.subprocess, "Popen", missing)
    assert notify_finished.launch_toast("title", "message") is False


def test_a_toast_is_not_tried_at_all_off_windows(tmp_path, monkeypatch):
    script = tmp_path / "show_toast.ps1"
    script.write_text("# stand-in", encoding="utf-8")
    monkeypatch.setattr(notify_finished, "TOAST_SCRIPT", script)
    started = []
    monkeypatch.setattr(notify_finished.subprocess, "Popen",
                        lambda *args, **kwargs: started.append(args))
    monkeypatch.setattr(notify_finished.os, "name", "posix")
    assert notify_finished.launch_toast("title", "message") is False
    assert started == []
