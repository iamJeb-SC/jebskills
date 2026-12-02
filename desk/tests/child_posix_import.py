"""Run by test_portable in a second interpreter: every desk module, with the platform faked.

Windows is the only platform the desk has to work on, but a module that reaches for a
Windows call as it loads cannot even be imported anywhere else, and a guard that is only
ever run on Windows is a guard nobody has seen work. This file makes the process look
like a posix one and then imports every desk module and calls the guarded functions.

What is faked. os.name reads posix, which is the test every guard in the package makes.
The names ctypes and subprocess only have on Windows are taken away, so a module that
touched one at import, or outside a guard, fails here the way it would on a real posix
machine. msvcrt and winreg are refused, for the same reason.

What is deliberately left real. The standard library modules the desk uses are loaded
before the fake goes in, because several of them choose their own Windows internals as
they load and would not import half faked. pathlib is kept making Windows paths, since
the files this process has to find are still on a Windows disk and a posix path would
read a drive letter as a file name.

Nothing here sends a signal. threads._pid_is_live asks about a process with os.kill off
Windows, and on a real Windows machine os.kill ends the process it names, so that
function is never called from this file.
"""

import argparse  # noqa: F401
import contextlib  # noqa: F401
import csv  # noqa: F401
import ctypes
import ctypes.wintypes  # noqa: F401
import datetime  # noqa: F401
import errno  # noqa: F401
import html  # noqa: F401
import http.client  # noqa: F401
import http.server  # noqa: F401
import importlib
import io
import json
import os
import pathlib
import re  # noqa: F401
import secrets  # noqa: F401
import shutil  # noqa: F401
import socket  # noqa: F401
import subprocess
import sys
import tempfile  # noqa: F401
import threading  # noqa: F401
import time  # noqa: F401
import unicodedata  # noqa: F401
import urllib.parse  # noqa: F401
import warnings  # noqa: F401

REAL_NAME = os.name
HOME = pathlib.Path(sys.argv[1])
# The second argument is a file holding the site to pin, or a hyphen for an empty one.
SITE = {}
if len(sys.argv) > 2 and sys.argv[2] != "-":
    SITE = json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8"))
TESTS = pathlib.Path(__file__).resolve().parent
DESK = TESTS.parent
WORK = DESK.parent / "work"

os.name = "posix"
if REAL_NAME == "nt":
    # Path() picks its class from os.name each time it is called. The posix class cannot
    # be made on Windows at all, so the name is pointed back at the Windows one.
    flavour = sys.modules[pathlib.Path.__module__]
    flavour.PosixPath = flavour.WindowsPath
    pathlib.PosixPath = pathlib.WindowsPath

WINDOWS_ONLY = {
    ctypes: ("WinDLL", "windll", "OleDLL", "oledll", "WinError", "FormatError",
             "get_last_error", "set_last_error", "WINFUNCTYPE", "HRESULT"),
    subprocess: ("STARTUPINFO", "STARTF_USESHOWWINDOW", "STARTF_USESTDHANDLES",
                 "CREATE_NEW_CONSOLE", "CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW",
                 "DETACHED_PROCESS", "SW_HIDE", "CREATE_BREAKAWAY_FROM_JOB",
                 "CREATE_DEFAULT_ERROR_MODE"),
}
for module, names in WINDOWS_ONLY.items():
    for name in names:
        if hasattr(module, name):
            delattr(module, name)
for name in ("msvcrt", "winreg"):
    sys.modules[name] = None

for folder in (WORK, DESK):
    sys.path.insert(0, str(folder))

import siteconfig  # noqa: E402

siteconfig.pin(site=SITE, home=HOME)

NAMES = sorted(p.stem for p in DESK.glob("*.py"))
MODULES = {name: importlib.import_module(name) for name in NAMES}

if len(sys.argv) > 3:
    # The control: one more module, named by the test, imported under the same fake. The
    # test hands in one that touches a Windows name as it loads and expects this to fail.
    import importlib.util
    spec = importlib.util.spec_from_file_location("control_module", sys.argv[3])
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
board = MODULES["board"]
strays = MODULES["strays"]
hands_check = MODULES["hands_check"]

out = {"modules": NAMES, "os_name": os.name, "real_name": REAL_NAME}


def refusal(call):
    """What a guarded call says when it refuses, or the word returned when it does not."""
    try:
        call()
    except OSError as exc:
        return str(exc)
    return "returned"


out["read_processes"] = refusal(strays.read_processes)
out["read_memory"] = refusal(strays.read_memory)

said = io.StringIO()
with contextlib.redirect_stderr(said):
    out["detach"] = board.detach(47999, ado_thread=False, wait=0)
out["detach_said"] = said.getvalue()
out["creation_filetime"] = board._creation_filetime(os.getpid())
out["shared_holder"] = board._shared_holder(47999)
out["drive_is_remote"] = hands_check._drive_is_remote("Q:\\anything")
out["long_form"] = hands_check._long_form("C:\\somewhere\\file.txt")

sys.stdout.write(json.dumps(out, default=str))
