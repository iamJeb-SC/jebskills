"""What the installer tests share: how a run is started, how a home is read back, and the
homes and site folders the tests build.

Nothing here touches a real profile. A home is always a folder under tmp_path, handed in by
the test.
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import jebskills_installer as installer

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
FIXTURE = json.loads((ROOT / "work" / "tests" / "site_fixture.json").read_text(encoding="utf-8"))

WINDOWS = os.name == "nt"

# The seven entries the work installer wires: event, matcher, script, timeout.
BASELINE = [
    ("PreToolUse", "Bash|PowerShell|Write|Edit|NotebookEdit|mcp__.*", "gate_production.py", 45),
    ("UserPromptSubmit", None, "gate_prompt.py", None),
    ("UserPromptSubmit", None, "usage_guard.py", None),
    ("PostToolUse", None, "usage_guard.py", None),
    ("Stop", None, "gate_stop.py", None),
    ("Stop", None, "notify_finished.py", None),
    ("SessionEnd", None, "sweep_session.py", None),
]
# The two a site may ask for on top of them.
TONE_ENTRY = ("PostToolUse", "Write|Edit|NotebookEdit", "ai_tone_hook.py", None)
COMMIT_ENTRY = ("PreToolUse", "Bash", "gate_commit_pr_text.py", 15)

MODULES = ["siteconfig.py", "action_class.py", "run_record.py", "policy.py", "readers.py",
           "preprod_store.py"]
HOOK_FILES = ["__init__.py", "gate_production.py", "gate_prompt.py", "gate_stop.py",
              "sweep_session.py", "usage_state.py", "usage_guard.py", "notify_finished.py",
              "show_toast.ps1", "gate_commit_pr_text.py"]
SCRIPTS = ["ai_tone.py", "ai_tone_hook.py", "ado_note.py"]
LINKS = {"desk": ROOT / "desk", "desk-board": ROOT / "desk" / "desk-board",
         "work": ROOT / "work", "brief": ROOT / "brief"}

STRICT_CLONE = "C:/Git/Cornerstone"
STRICT_ID = "ef7aac80-7756-44ae-8350-f70a669e3409"
SITE_RECON = "the company's own recon agent\n"


def run(home, *extra):
    """Start the installer against a home under tmp_path. Every run names the home."""
    return installer.main(["--home", str(home)] + [str(word) for word in extra])


def profile(home):
    return Path(home) / ".claude"


def installed(home):
    return profile(home) / "hooks" / "work"


def settings_of(home):
    return json.loads((profile(home) / "settings.json").read_text(encoding="utf-8"))


def site_of(home):
    return json.loads((installed(home) / "site.json").read_text(encoding="utf-8"))


def entries_of(home):
    """(event, matcher, script, timeout) for every hook entry the settings file carries."""
    found = []
    for event, blocks in settings_of(home).get("hooks", {}).items():
        for block in blocks:
            for hook in block["hooks"]:
                parts = hook["command"].split('"')
                # Another tool's hook may quote no path at all, and is named by its command.
                script = Path(parts[-2]).name if len(parts) >= 3 else hook["command"]
                found.append((event, block.get("matcher"), script, hook.get("timeout")))
    return found


def link_target(path):
    """Where a junction or a symbolic link points, or None for anything that is not one."""
    try:
        raw = os.readlink(str(path))
    except OSError:
        return None
    return Path(raw[4:] if raw.startswith("\\\\?\\") else raw)


def same_path(a, b):
    return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))


def snapshot(home):
    """Every file under a home with a hash of its bytes, every folder, and every link with
    where it points. A link is never followed, so what it points at is not part of this."""
    found = {}

    def walk(folder):
        for entry in sorted(os.scandir(str(folder)), key=lambda e: e.name):
            path = Path(entry.path)
            name = path.relative_to(home).as_posix()
            pointed = link_target(path)
            if pointed is not None:
                found[name] = "link to %s" % pointed
            elif entry.is_dir(follow_symlinks=False):
                found[name + "/"] = "folder"
                walk(path)
            else:
                found[name] = hashlib.sha256(path.read_bytes()).hexdigest()

    if Path(home).exists():
        walk(Path(home))
    return found


def backups_of(path):
    return sorted(Path(path).parent.glob(Path(path).name + ".bak-*"))


def all_backups(home):
    return sorted(name for name in snapshot(home) if ".bak-" in name)


def junction(link, target):
    """Make a junction the way a person would have made the ones on a machine today."""
    Path(link).parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr or done.stdout


def company_site():
    """The fixture's company shaped values, plus the two hooks a site asks for and the
    strict repositories, as a site.json would hold them."""
    site = json.loads(json.dumps(FIXTURE["site"]))
    site.pop("install", None)
    site["tone"] = {"strict_repos": ["Cornerstone"], "hook": True}
    site["commit_text"] = {"hook": True, "strict_clones": [STRICT_CLONE],
                           "strict_repo_ids": [STRICT_ID]}
    return site


def site_folder(tmp_path, site=None, name="company-site"):
    """A site folder: site.json, house rules, an agent of the site's own, a reference file
    and an additions note that must never be installed."""
    folder = Path(tmp_path) / name
    folder.mkdir()
    content = company_site() if site is None else site
    (folder / "site.json").write_text(
        content if isinstance(content, str) else json.dumps(content, indent=2), encoding="utf-8")
    (folder / "house.md").write_text("the house rules\n", encoding="utf-8")
    (folder / "agents").mkdir()
    (folder / "agents" / "recon.md").write_text(SITE_RECON, encoding="utf-8")
    (folder / "reference").mkdir()
    (folder / "reference" / "deploys.md").write_text("how a deploy goes\n", encoding="utf-8")
    (folder / "site.work.additions.json").write_text("{}", encoding="utf-8")
    return folder


def run_installed(home, script, payload=None, argv=()):
    """Run a file from an installed home as a child with no pin at all.

    The child is pointed at the home through USERPROFILE, which is what Path.home() reads
    on Windows, and both pin variables are taken out of its environment, so it finds
    siteconfig and the site file the way an installed hook does.
    """
    env = dict(os.environ, USERPROFILE=str(home), HOME=str(home))
    for name in ("JEBSKILLS_SITE_PIN", "PYTEST_CURRENT_TEST"):
        env.pop(name, None)
    return subprocess.run([sys.executable, "-X", "utf8", "-B", str(script)] + list(argv),
                          input="" if payload is None else json.dumps(payload),
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env=env, timeout=120)
