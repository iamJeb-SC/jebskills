"""The desk root as a git repository, on a machine that has never had a desk.

The check and the close commit a concern with git run against the desk root, and the
check decides whether to commit from what git status prints. A root made as a plain
folder printed nothing there, so nothing was ever committed and nothing said so. These
tests hold the fix: the first open makes the root a repository, a root that already is one
is not touched in any way, and a machine where git cannot run still gets its desk.

Every test here works in a home folder made for it. HOME and USERPROFILE point at that
folder, so git reads no identity and no configuration of the person running the suite,
which is also what a new machine looks like.
"""

import json
import os
import shutil
import subprocess
import sys
import warnings

import pytest

import desksite
import threads

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on the path")

# The identity the tests commit under, given on the command line and never configured.
AS_SOMEBODY = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")

# The function under test, taken as this file loads. Every test that opens a concern in a
# fresh root now pays for one git init, so a conftest may one day put a stand-in on the
# name for the rest of the suite; the fixture below puts this one back for these tests.
ENSURE_REPOSITORY = threads._ensure_repository


@pytest.fixture
def new_machine(tmp_path, monkeypatch):
    """A home nobody has used and a project to work in. Returns the desk root and the project."""
    home = tmp_path / "home"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setattr(threads, "DESK_ROOT", home / "desk")
    monkeypatch.setattr(threads, "_ACTIVE", None)
    monkeypatch.setattr(threads, "_ensure_repository", ENSURE_REPOSITORY)
    project = tmp_path / "project"
    project.mkdir()
    return home / "desk", project


def _run_git(root, *args):
    """git against one folder, with nothing inherited that could point it somewhere else."""
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith("GIT_")}
    return subprocess.run(["git", "-C", str(root)] + list(args), capture_output=True,
                          text=True, encoding="utf-8", env=env, stdin=subprocess.DEVNULL)


def _files(folder):
    """Every file under a folder, by its path from there, with the bytes it holds."""
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for path in sorted(folder.rglob("*")) if path.is_file()}


@needs_git
def test_a_new_root_is_a_repository_after_the_first_open(new_machine):
    root, project = new_machine
    assert not root.exists()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        folder = threads.open_concern("garden", project)
    assert folder == (root / "garden").resolve()
    assert (root / ".git").is_dir()

    # The command the check step runs, word for word, now has something to print.
    status = _run_git(root, "status", "--porcelain", "--", "garden")
    assert status.returncode == 0, status.stderr
    assert status.stdout.splitlines() == ["?? garden/"]
    every = _run_git(root, "status", "--porcelain", "-uall", "--", "garden")
    assert "?? garden/concern.json" in every.stdout.splitlines()


@needs_git
def test_the_control_a_plain_folder_prints_nothing_for_the_same_status(new_machine):
    """What the check step saw before: an error on stderr and an empty stdout."""
    root, _ = new_machine
    (root / "garden").mkdir(parents=True)
    (root / "garden" / "concern.json").write_text("{}\n", encoding="utf-8")
    status = _run_git(root, "status", "--porcelain", "--", "garden")
    assert status.returncode != 0
    assert status.stdout == ""
    assert "not a git repository" in status.stderr


@needs_git
def test_the_first_commit_the_close_makes_goes_through_and_nothing_is_pushed(new_machine):
    root, project = new_machine
    threads.open_concern("garden", project)
    threads.open_thread("mend-the-fence")
    threads.append_status("OPEN SCREEN")

    assert _run_git(root, "add", "--", "garden").returncode == 0
    commit = _run_git(root, *AS_SOMEBODY, "commit", "-q", "-m", "Opened the garden concern.")
    assert commit.returncode == 0, commit.stderr
    assert _run_git(root, "rev-list", "--count", "HEAD").stdout.strip() == "1"
    tracked = _run_git(root, "ls-files").stdout.splitlines()
    assert tracked == ["garden/concern.json", "garden/status.md",
                       "garden/threads/mend-the-fence.md"]
    # Committed, so the check step's question now has the answer no.
    assert _run_git(root, "status", "--porcelain", "--", "garden").stdout == ""
    # The close pushes only when this prints origin, and here it prints nothing at all.
    remote = _run_git(root, "remote")
    assert remote.returncode == 0 and remote.stdout == ""


@needs_git
def test_the_new_repository_carries_no_name_no_email_and_no_remote(new_machine):
    root, project = new_machine
    threads.open_concern("garden", project)
    config = (root / ".git" / "config").read_text(encoding="utf-8").lower()
    for section in ("[user]", "[remote", "[branch", "[init]"):
        assert section not in config, section
    local = _run_git(root, "config", "--local", "--list").stdout.lower().splitlines()
    assert local and all(line.startswith("core.") for line in local), local
    # Nothing was written for git under the home folder either.
    assert sorted(p.name for p in root.parent.iterdir()) == ["desk"]


@needs_git
def test_git_runs_once_for_a_root_and_never_again(new_machine, monkeypatch):
    root, project = new_machine
    threads.open_concern("garden", project)
    before = _files(root / ".git")
    asked = []
    monkeypatch.setattr(threads, "_git", lambda: asked.append("git") or "git")
    threads.open_concern("orchard", project)
    threads.use("garden")
    threads.use("orchard")
    assert asked == []
    assert _files(root / ".git") == before


@needs_git
def test_a_root_that_is_already_a_repository_is_left_exactly_as_it_was(new_machine, monkeypatch):
    root, project = new_machine
    root.mkdir()
    assert _run_git(root, "init", "-q").returncode == 0
    assert _run_git(root, "config", "desk.note", "kept as written").returncode == 0
    (root / "readme.txt").write_text("the desk\n", encoding="utf-8")
    assert _run_git(root, "add", "--", "readme.txt").returncode == 0
    first = _run_git(root, *AS_SOMEBODY, "commit", "-q", "-m", "First.")
    assert first.returncode == 0, first.stderr
    head = _run_git(root, "rev-parse", "HEAD").stdout.strip()
    assert len(head) == 40
    config = (root / ".git" / "config").read_bytes()
    assert b"kept as written" in config
    before = _files(root / ".git")

    asked = []
    monkeypatch.setattr(threads, "_git", lambda: asked.append("git") or "git")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        threads.open_concern("garden", project)

    assert asked == []
    assert (root / ".git" / "config").read_bytes() == config
    # Compared before git is asked anything, since a status rewrites the index.
    assert _files(root / ".git") == before
    assert _run_git(root, "rev-parse", "HEAD").stdout.strip() == head
    assert _run_git(root, "rev-list", "--count", "HEAD").stdout.strip() == "1"
    assert (root / "garden" / "concern.json").is_file()


@needs_git
def test_a_plain_root_that_already_holds_a_concern_is_made_one_at_the_next_start(new_machine):
    """A root an earlier build made, with a concern in it and no repository."""
    root, project = new_machine
    made = root / "garden"
    (made / "threads").mkdir(parents=True)
    meta = json.dumps({"concern": "garden", "repo": str(project), "opened": "2026-11-30"})
    (made / "concern.json").write_text(meta, encoding="utf-8")
    assert not (root / ".git").exists()
    threads.use("garden")
    assert (root / ".git").is_dir()
    assert (made / "concern.json").read_text(encoding="utf-8") == meta
    status = _run_git(root, "status", "--porcelain", "--", "garden")
    assert status.stdout.splitlines() == ["?? garden/"]


def test_a_start_that_is_refused_makes_no_repository(new_machine, monkeypatch):
    root, _ = new_machine
    (root / "nobody").mkdir(parents=True)
    asked = []
    monkeypatch.setattr(threads, "_git", lambda: asked.append("git") or "git")
    with pytest.raises(RuntimeError, match="open_concern"):
        threads.use("nobody")
    assert asked == [] and not (root / ".git").exists()


@needs_git
def test_a_git_dir_in_the_parent_does_not_send_the_repository_somewhere_else(
        new_machine, monkeypatch, tmp_path):
    root, project = new_machine
    elsewhere = tmp_path / "elsewhere"
    monkeypatch.setenv("GIT_DIR", str(elsewhere / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(elsewhere))
    threads.open_concern("garden", project)
    assert (root / ".git").is_dir()
    assert not elsewhere.exists()


def test_the_git_lookup_is_the_one_the_package_already_has(monkeypatch):
    monkeypatch.setattr(desksite, "git_tool", lambda name: "found:%s" % name)
    assert threads._git() == "found:git"


def test_a_root_where_git_cannot_run_still_opens(new_machine, monkeypatch):
    root, project = new_machine
    missing = str(root.parent / "no-such-folder" / "git.exe")
    monkeypatch.setattr(threads, "_git", lambda: missing)
    with pytest.warns(UserWarning, match="could not be made one") as caught:
        folder = threads.open_concern("garden", project)
    assert folder == (root / "garden").resolve()
    assert not (root / ".git").exists()
    said = str(caught[0].message)
    assert str(root) in said and missing in said and "could not run" in said
    assert "git init" in said

    # The desk is open and does everything a desk does short of a commit.
    assert threads.concern() == "garden"
    threads.open_thread("mend-the-fence")
    threads.append_trap("mend-the-fence", "the gate post is rotten")
    assert [row["key"] for row in threads.list_threads()] == ["mend-the-fence"]
    assert threads.read_thread("mend-the-fence")["traps"] == ["the gate post is rotten"]

    # It says so again at the next start, for as long as the root is not a repository.
    with pytest.warns(UserWarning, match="could not be made one"):
        assert threads.use("garden") == folder
    assert "could not run" in threads._ensure_repository()


def test_a_git_that_exits_with_an_error_still_opens_and_the_line_carries_what_it_said(
        new_machine, monkeypatch):
    """The interpreter stands in for a git that runs and refuses: it does not know -C."""
    root, project = new_machine
    monkeypatch.setattr(threads, "_git", lambda: sys.executable)
    with pytest.warns(UserWarning, match="init exited") as caught:
        folder = threads.open_concern("garden", project)
    assert folder == (root / "garden").resolve()
    assert not (root / ".git").exists()
    assert "init exited 0" not in str(caught[0].message)
    assert threads.concern() == "garden"


def test_a_git_that_hangs_still_opens(new_machine, monkeypatch):
    root, project = new_machine
    seen = []

    def hang(command, **kwargs):
        seen.append((list(command), kwargs.get("timeout")))
        raise subprocess.TimeoutExpired(command, kwargs.get("timeout"))

    monkeypatch.setattr(threads.subprocess, "run", hang)
    with pytest.warns(UserWarning, match="could not run"):
        folder = threads.open_concern("garden", project)
    assert folder == (root / "garden").resolve()
    command, timeout = seen[0]
    assert len(seen) == 1 and command[1:] == ["-C", str(root), "init", "-q"]
    assert timeout == threads._GIT_INIT_SECONDS
