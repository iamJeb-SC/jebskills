"""Start a child process whose site config is pinned, for the tests that need another site.

The suite's own process is pinned to the fixture once, in conftest, before any module is
imported, and every module works its constants out at import. A test of another site, the
hobby install or a damaged file, therefore needs a fresh interpreter, and this starts one
with JEBSKILLS_SITE_PIN naming a pin file the test wrote. The child's own home variables
are moved to the pinned home as well, so a child that somehow ignored the pin would still
not read the home folder of whoever runs the suite.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import siteconfig

from . import real_paths_guard

WORK = Path(__file__).resolve().parent.parent
HOOKS = WORK / "hooks"

# Printed by a child as its last line, so a test can tell a result from stray output.
RESULT = "RESULT "


def write_pin(folder, site, home, name="pin.json"):
    """A pin file under folder. site None pins the home alone, so the child reads the site
    file under that home."""
    data = {"home": str(home)}
    if site is not None:
        data["site"] = site
    path = Path(folder) / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def site_file_under(home):
    return Path(home) / ".claude" / "hooks" / "work" / "site.json"


def write_site_file(home, text):
    """Install a site file under a home, from text as given or from a dict."""
    path = site_file_under(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")
    return path


def child_env(pin, home, **extra):
    env = dict(os.environ)
    for name in ("WORK_STATE_REAL", "WORK_READERS_REPO", "DESK_ROOT", "PYTHONPATH",
                 "CLAUDE_CODE_SESSION_ID"):
        env.pop(name, None)
    env[siteconfig.PIN_ENV] = str(pin)
    # The test that started the child when there is one, so that what the child's guard
    # refuses can be traced to it.
    env[siteconfig.TEST_ENV] = (os.environ.get(siteconfig.TEST_ENV)
                                or "work/tests pinned child (call)")
    # PYTHONPATH was dropped above with whatever the caller's shell had put in it. The
    # guard's folder goes back on, so the child cannot read the fixture's real folders.
    real_paths_guard.with_guard(env)
    env["USERPROFILE"] = str(home)
    env["HOME"] = str(home)
    env.update({key: str(value) for key, value in extra.items()})
    return env


def run_code(code, pin, home, args=(), stdin="", timeout=180, **extra):
    """Run a piece of Python with the work folder first on its path, pinned."""
    preamble = "import sys\nsys.path.insert(0, %r)\n" % str(WORK)
    return subprocess.run([sys.executable, "-X", "utf8", "-c", preamble + code] + list(args),
                          input=stdin, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env=child_env(pin, home, **extra))


def run_hook(script, pin, home, payload, timeout=180, **extra):
    """Run one hook the way the harness does, as a script fed its payload on stdin."""
    return subprocess.run([sys.executable, "-X", "utf8", str(HOOKS / script)],
                          input=json.dumps(payload), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout,
                          env=child_env(pin, home, **extra))


def result_of(done):
    """The JSON a child printed after RESULT, or a failure that shows what it printed."""
    assert done.returncode == 0, "exit %s\nstdout: %s\nstderr: %s" % (
        done.returncode, done.stdout[-2000:], done.stderr[-4000:])
    for line in reversed(done.stdout.splitlines()):
        if line.startswith(RESULT):
            return json.loads(line[len(RESULT):])
    raise AssertionError("the child printed no result\nstdout: %s\nstderr: %s"
                         % (done.stdout[-2000:], done.stderr[-4000:]))
