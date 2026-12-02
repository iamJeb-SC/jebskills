"""What this machine and this employer add to the desk, read once from the site config.

The desk used to carry a user folder, a tracker address and the canvas shim's path as
literals in four modules. They are read here instead, from siteconfig, the module /work
keeps beside this package, and every other desk module takes them from this one. Nothing
here is specific to an employer: with no site file installed the tracker is none, there is
no catalog, and the canvas shim is whatever nodeterm installed under the roaming
application data folder, or nothing.

Only the standard library and siteconfig are imported, so strays, which stays clear of
dispatch and everything dispatch imports, can still take the shim from here. Importing
this module reads the site file and nothing else. HOUSE_FILE is only a path; dispatch is
what reads it, so a test can point the name at its own copy before dispatch loads.

A site file that is there and damaged raises siteconfig.SiteConfigError from the first
read below, so the desk stops with that message rather than running as if nothing were
configured.
"""

import os
import shutil
import sys
from pathlib import Path

# work sits beside this package in the checkout, and siteconfig lives there.
WORK_DIR = Path(__file__).resolve().parent.parent / "work"
if str(WORK_DIR) not in sys.path:
    sys.path.insert(0, str(WORK_DIR))

import siteconfig  # noqa: E402

# The tracker kind that means there is no tracker, which is what a machine with no site
# file has.
NO_TRACKER = "none"
TRACKER_KIND = siteconfig.get("tracker.kind") or NO_TRACKER
TRACKER_ORG = siteconfig.get("tracker.org")

# The one kind of tracker whose items the desk can read, through ado_read in /work, and
# the prefix that kind writes an item with.
READABLE_TRACKER = "ado"
ITEM_PREFIX = "AB#"

# The nodeterm canvas shim as text, or None on a machine with no canvas. dispatch, approval
# and strays all take it from here, so there is one place it is decided.
_SHIM_PATH = siteconfig.canvas_shim()
SHIM = str(_SHIM_PATH) if _SHIM_PATH else None
NO_CANVAS = "no canvas shim is configured on this machine"

# The company's house rules, which the installer copies beside the installed hooks. The
# file is missing on a machine with no site folder, and the brief then carries the generic
# rules alone. A site that has house rules sets desk.house_required, and dispatch then
# refuses to load without the file rather than dispatching without the rules.
HOUSE_FILE = siteconfig.site_dir() / "house.md"


def has_tracker():
    """True when a tracker is configured, whatever its kind."""
    return TRACKER_KIND != NO_TRACKER


def item_label(item):
    """An item as a line names it: with the tracker's prefix, or bare when there is none.

    A thread on a machine with no tracker is a slug, and a slug written with a work item
    prefix reads as a number that does not exist.
    """
    if TRACKER_KIND == READABLE_TRACKER:
        return "%s%s" % (ITEM_PREFIX, item)
    return "%s" % (item,)


def git_tool(name):
    """Where one of Git Bash's own programs is: on the path, else under Program Files.

    The second place is read from the ProgramFiles variable rather than spelled, since the
    folder has another name on some machines. With neither, the bare name comes back and
    the caller's own check or its subprocess call says the program is not there.
    """
    found = shutil.which(name)
    if found:
        return found
    base = os.environ.get("ProgramFiles")
    if base:
        return str(Path(base) / "Git" / "usr" / "bin" / ("%s.exe" % name))
    return name
