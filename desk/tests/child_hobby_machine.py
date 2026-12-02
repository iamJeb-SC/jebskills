"""Run by test_portable in a second interpreter: the whole desk on a machine with no site.

The suite's own process is pinned to the company shaped fixture before any desk module
loads, and the desk reads its site values into module level constants as it loads, so a
machine with no site file cannot be shown in that process. This file is that machine. It
pins an empty site and the home folder named on the command line, imports every desk
module, and does the ordinary things a desk does: opens a concern, opens a slug thread
and writes an entry to it, assembles a brief, builds the lines that start a run, renders
a screen and asks the impact lookup about an object. It prints one JSON object for the
test to read.

Two things are refused while it runs, and each refusal is recorded so the test can show
that none happened. An import of ado_read or ado_write is refused by a finder at the
front of the import path, and a child process whose program is az is refused before it
starts.
"""

import datetime as dt
import importlib
import importlib.abc
import json
import os
import subprocess
import sys
from pathlib import Path

HOME = Path(sys.argv[1])
TESTS = Path(__file__).resolve().parent
DESK = TESTS.parent
WORK = DESK.parent / "work"
for folder in (WORK, DESK):
    sys.path.insert(0, str(folder))

import siteconfig  # noqa: E402

siteconfig.pin(site={}, home=HOME)

REFUSED = {"tracker_imports": [], "az_calls": []}
TRACKER_MODULES = ("ado_read", "ado_write")
AZ_NAMES = ("az", "az.cmd", "az.exe", "az.bat", "az.ps1")


class NoTrackerModules(importlib.abc.MetaPathFinder):
    """Refuse the tracker's reader and writer, and keep a note of who asked."""

    def find_spec(self, name, path, target=None):
        if name in TRACKER_MODULES:
            REFUSED["tracker_imports"].append(name)
            raise ImportError("%s was imported on a machine with no tracker" % name)
        return None


sys.meta_path.insert(0, NoTrackerModules())

_Popen = subprocess.Popen


class WatchedPopen(_Popen):
    """subprocess.Popen, refusing az. subprocess.run starts its child through this name."""

    def __init__(self, args, *rest, **kwargs):
        words = [str(a) for a in args] if isinstance(args, (list, tuple)) else str(args).split()
        if words and os.path.basename(words[0]).lower() in AZ_NAMES:
            REFUSED["az_calls"].append(words)
            raise AssertionError("az was called on a machine with no tracker")
        super().__init__(args, *rest, **kwargs)


subprocess.Popen = WatchedPopen

import preprod_store  # noqa: E402
import run_record  # noqa: E402

# The gate's stores go under the pinned home by name as well, the way the suite's conftest
# moves them, so nothing here depends on how /work derives them.
STATE = HOME / "state-for-the-test"
preprod_store.STORE_DIR = STATE / "preprod"
run_record.RECORD_DIR = STATE
run_record.RUNS_DIR = STATE / "runs"
run_record.FINISHED_DIR = STATE / "finished"
run_record.MARKER_DIR = STATE / "markers"
run_record.caller_owns_a_run = lambda: False
run_record.desk_names_concern = lambda by, concern: True

NAMES = sorted(p.stem for p in DESK.glob("*.py"))
MODULES = {name: importlib.import_module(name) for name in NAMES}

approval = MODULES["approval"]
board = MODULES["board"]
desksite = MODULES["desksite"]
dispatch = MODULES["dispatch"]
hands_check = MODULES["hands_check"]
impact = MODULES["impact"]
screen = MODULES["screen"]
threads = MODULES["threads"]

KEY = "mend-the-fence"
AT = dt.datetime(2026, 12, 1, 9, 30)

out = {"modules": NAMES,
       "tracker_kind": desksite.TRACKER_KIND,
       "has_tracker": desksite.has_tracker(),
       "shim": desksite.SHIM,
       "house_file": str(desksite.HOUSE_FILE),
       "desk_root": str(threads.DESK_ROOT)}

repo = HOME / "project"
repo.mkdir(parents=True)
threads.open_concern("hobby", repo)
out["opened"] = threads.open_thread(KEY)
threads.append_trap(KEY, "the gate post is rotten")
out["threads"] = threads.list_threads()
out["traps"] = threads.read_thread(KEY)["traps"]

brief = dispatch.assemble(KEY, "Mend the fence along the lane.", ["fence/plan.md"], [],
                          out["traps"])
out["brief"] = brief
out["house"] = dispatch.HOUSE
out["generic"] = "\n\n".join(dispatch.GENERIC_RULES.values())

saved = dispatch.save_prompt(KEY, AT.date(), brief, at=AT)
out["canvas_line"] = dispatch.canvas_line(KEY, AT.date(), "mend the fence", brief=saved,
                                          at=AT, desk="hobby-desk")
out["no_canvas_line"] = dispatch._no_canvas_line()
out["launch_line"] = dispatch.launch_line(KEY, AT.date(), "mend the fence", brief=saved,
                                          at=AT, desk="hobby-desk")
out["show_line"] = approval.show_line(str(HOME / "page.html"))

model = board.build("hobby")
out["model_tracker"] = model.get("tracker")
out["screen"] = screen.render_status(model, final=False)
data = board.build_board()
out["board_tracker"] = data["tracker"]
out["board_titles"] = [t["title"] for c in data["concerns"] for t in c["model"]["threads"]]
out["board_urls"] = [view["url"] for c in data["concerns"] for view in c["ado"].values()]
out["title_cache"] = type(board._title_cache()).__name__
out["refresh"] = list(board.AdoCache(folder=HOME / "cache").refresh(["94001"]))
out["cache_written"] = (HOME / "cache").exists()
# Said to hold canvas control, so the read gets as far as looking for the shim.
os.environ["NODETERM_CANVAS_CONTROL"] = "1"
out["shim_list"] = board.read_shim_list()

out["impact"] = impact.readers("dbo.Thing")
out["label"] = desksite.item_label(KEY)
out["decision_row"] = hands_check.decision_rows(
    [{"item": KEY, "task": "paint it", "blocks": False, "since": "2026-11-01",
      "reasked": "2026-11-15"}])
out["refused"] = {key: list(value) for key, value in REFUSED.items()}

if "--self-check" in sys.argv[2:]:
    # The control for the two empty lists above: do both forbidden things on purpose and
    # report what the watchers recorded, so the test can show they would have seen one.
    for forbidden in (lambda: importlib.import_module("ado_read"),
                      lambda: subprocess.run(["az", "--version"], capture_output=True)):
        try:
            forbidden()
        except (ImportError, AssertionError):
            pass
    out["self_check"] = REFUSED

sys.stdout.write(json.dumps(out, default=str))
