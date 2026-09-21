"""A stand-in for the run store the /work skill owns, so the desk can be read here.

The desk does not carry /work. That skill builds one work item in its own git worktree
and owns the record store the desk reports on, and it lives in another repository.

There are two readers on this side and they want different things. store.py binds
RUNS_DIR, FINISHED_DIR and STALE_HOURS at import and calls nothing, so with the store
absent its leaks and hands sections read empty rather than failing, which is the same
answer they give against a real store with no live runs. SKILL.md is the second reader
and it does call functions: release_hands and record_files at lines 54 and 144, and
add_hands, release_hands and record_files again in the hands section around line 291.
Those are writes against a store that is not here, so they raise with a message naming
the reason instead of returning a plausible empty value. A silent no-op would tell the
desk a hand-back was recorded when nothing recorded it.

The import in store.py is a hard one. Without a module of this name on the path,
`import store` raises ModuleNotFoundError before any test can run, which is why this
file exists rather than a guard around the import. The file sits under `work/` next to
the desk directory because store.py resolves that directory itself and refuses a
run_record loaded from anywhere else.
"""

from pathlib import Path

# The same location the real module defaults to, written relative to the home directory
# rather than as a literal so a different account resolves it correctly. No environment
# override, because the real module has none and two checkouts that answer differently
# to the same environment is a worse problem than a hardcoded default.
DEFAULT_ROOT = Path.home() / ".claude" / "state" / "work"

RECORD_DIR = DEFAULT_ROOT
RUNS_DIR = RECORD_DIR / "runs"
FINISHED_DIR = RECORD_DIR / "finished"

# Hours without a heartbeat before a live record reads as stale. Four, matching the real
# module. store.py binds this and applies the reading itself in _is_stale.
STALE_HOURS = 4

_ABSENT = (
    "%s belongs to the /work skill, which is not installed in this repository. The "
    "desk reads its run store but does not own it, so there is nothing here to write "
    "to. Install /work alongside this repository, or drop the hands section.")


def _refuse(name):
    raise NotImplementedError(_ABSENT % name)


def add_hands(item, where, task, blocks=True, check=None, precondition=None):
    _refuse("add_hands")


def release_hands(item, task):
    _refuse("release_hands")


def record_files(item):
    _refuse("record_files")


def touch(item):
    _refuse("touch")
