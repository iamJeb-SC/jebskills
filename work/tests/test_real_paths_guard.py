r"""Tests for the guard that makes the fixture's real folders unreadable.

The guard is already on this process, put there by conftest, so most of these ask it for a
refusal on purpose, inside expecting(), and read what it recorded. None of them needs the
folders to exist: a refusal is told apart from a file that is simply missing by the record
the guard keeps, so the tests give the same answers on a machine that has those folders and
on one that does not.
"""

import errno
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from . import real_paths_guard as guard

HOME = guard.fixture_home()
# The short name Windows gave the user folder on the machine the fixture was written on.
SHORT_HOME = r"C:\Users\JON~1.EBE"

FIVE = {
    "the settings folder": HOME + r"\.claude",
    "the canvas folder": HOME + r"\AppData\Roaming\node-terminal",
    "the catalog repository": r"C:\Git\PowerBI",
    "the desk root": r"C:\Git\desk",
    "the strict repository": r"C:\Git\Cornerstone",
}


def spellings(root):
    """Three ways of writing a file inside a folder: as it is, shouting with forward
    slashes, and in lower case behind a long path prefix."""
    inside = root + r"\some folder\a file.txt"
    return (inside, inside.upper().replace("\\", "/"), "\\\\?\\" + inside.lower())


EVERY_SPELLING = [(name, text) for name, root in FIVE.items() for text in spellings(root)]


def refused_error(call):
    """What a call raised and what the guard recorded for it."""
    raised = None
    with guard.expecting() as caught:
        try:
            call()
        except BaseException as error:  # noqa: B902 - the point is to see any kind
            raised = error
    return raised, caught


# What is refused.

@pytest.mark.parametrize("name,path", EVERY_SPELLING, ids=[n for n, _ in EVERY_SPELLING])
def test_each_of_the_five_folders_is_refused_in_three_spellings(name, path):
    assert guard.refuses(path), path
    raised, caught = refused_error(lambda: open(path, "r"))
    assert type(raised) is FileNotFoundError, (path, raised)
    assert [event for event, _, _ in caught] == ["open"]


@pytest.mark.parametrize("root", list(FIVE.values()), ids=list(FIVE))
def test_the_folder_itself_is_refused_to_a_listing_and_a_scan(root):
    for call, event in ((lambda: os.listdir(root), "os.listdir"),
                        (lambda: os.scandir(root), "os.scandir"),
                        (lambda: list(Path(root).iterdir()), None),
                        (lambda: Path(root, "x.json").read_text(encoding="utf-8"), "open")):
        raised, caught = refused_error(call)
        assert type(raised) is FileNotFoundError, (root, raised)
        assert len(caught) == 1
        assert event is None or caught[0][0] == event


def test_the_short_name_of_the_user_folder_is_refused_as_well():
    roots = guard.roots_for(HOME, (SHORT_HOME,))
    for inside in (r"\.claude\settings.json", r"\AppData\Roaming\node-terminal\x.sh"):
        for base in (SHORT_HOME, SHORT_HOME.lower(), SHORT_HOME.replace("\\", "/")):
            assert guard.under(guard.fold(base + inside), roots), base + inside
    # Nothing else under the short name is refused, the temp folder least of all.
    assert not guard.under(guard.fold(SHORT_HOME + r"\AppData\Local\Temp\x"), roots)
    # On a machine where the fixture's home is a real folder with a short name, the guard
    # that is installed knows that name too.
    short = guard.short_name(HOME)
    if short and short.lower() != HOME.lower():
        assert guard.refuses(short + r"\.claude\settings.json")
        raised, caught = refused_error(lambda: open(short + r"\.claude\settings.json"))
        assert type(raised) is FileNotFoundError and len(caught) == 1


def test_a_writing_open_is_refused_the_same_way():
    target = HOME + r"\.claude\state\never-written.json"
    for mode in ("w", "a", "x", "wb"):
        raised, caught = refused_error(lambda: open(target, mode))
        assert type(raised) is FileNotFoundError, mode
        assert len(caught) == 1


def test_a_dot_dot_route_into_a_folder_is_refused():
    for path in (r"C:\Git\jebskills\..\PowerBI\x.txt", r"C:\Git\\PowerBI\x.txt",
                 "C:/Git/./desk/concern.json", r"C:\Git\Cornerstone\\"):
        assert guard.refuses(path), path


def test_a_relative_path_is_read_against_the_working_directory():
    roots = guard.roots()
    assert guard.under(guard.fold("notes.md", cwd=r"C:\Git\PowerBI"), roots)
    assert guard.under(guard.fold(r"..\desk\x", cwd=r"C:\Git\PowerBI"), roots)
    assert guard.under(guard.fold(None, cwd=r"C:\Git\desk"), roots)
    assert not guard.under(guard.fold("notes.md", cwd=r"C:\Git\jebskills"), roots)
    assert not guard.under(guard.fold(r"..\jebskills\x", cwd=r"C:\Git\PowerBI"), roots)
    # A device is not a file in the working directory. subprocess opens nul for a child
    # that is given no input, and a suite started from inside a folder must still do that.
    for device in ("nul", "NUL", "con"):
        assert guard.fold(device, cwd=r"C:\Git\PowerBI") is None
    with open(os.devnull, "rb") as handle:
        assert handle.read() == b""


# What is let through.

def test_a_temp_path_and_the_checkout_are_let_through(tmp_path, monkeypatch):
    before = guard.mark()
    note = tmp_path / "note.txt"
    note.write_text("kept", encoding="utf-8")
    assert note.read_text(encoding="utf-8") == "kept"
    assert [entry.name for entry in os.scandir(tmp_path)] == ["note.txt"]
    assert os.listdir(tmp_path) == ["note.txt"]
    monkeypatch.chdir(tmp_path)
    assert os.listdir() == ["note.txt"]
    with open("note.txt", "r", encoding="utf-8") as handle:
        assert handle.read() == "kept"

    checkout = Path(guard.CHECKOUT)
    assert (checkout / "work" / "siteconfig.py").read_text(encoding="utf-8")
    assert "work" in os.listdir(checkout)
    assert not guard.refuses(note) and not guard.refuses(checkout / "README.md")
    assert not guard.refuses(Path(__file__)) and not guard.refuses(sys.executable)
    assert guard.since(before) == []


def test_a_folder_whose_name_only_starts_the_same_way_is_let_through():
    for path in (r"C:\Git\Cornerstone-Platform\apps\x.ts", r"C:\Git\PowerBI-catalog\x",
                 r"C:\Git\desk.old\concern.json", r"C:\Git\.worktrees\PowerBI-ab-1\x",
                 HOME + r"\.claude-backup\settings.json", HOME + r"\.claudex",
                 HOME + r"\AppData\Roaming\node-terminal-old\x",
                 HOME + r"\AppData\Local\Temp\pytest-of-someone\x",
                 HOME + r"\AppData\Local\Programs\Python\Python312\Lib\os.py",
                 HOME + r"\.local\bin\claude.exe", r"C:\Git", r"C:\Users", HOME):
        assert not guard.refuses(path), path


def test_what_is_not_a_path_is_never_refused_and_never_an_error(tmp_path):
    hook = guard._make_hook(guard._STATE, guard.EVENTS, guard._ENDS)
    before = guard.mark()
    for event, args in (("open", (7, "r", 0)), ("open", (object(), "r", 0)), ("open", ()),
                        ("open", (b"\xff\xfe\x00bad", "r", 0)), ("os.listdir", (3,)),
                        ("os.scandir", (object(),)), ("subprocess.Popen", ()),
                        ("subprocess.Popen", (None, None, None, None)),
                        ("subprocess.Popen", (None, [object(), 5, None], None, None)),
                        ("subprocess.Popen", (None, 12, 13, None)),
                        ("import", ("x", None, None, None, None)), ("exec", (None,)),
                        ("os.remove", (HOME + r"\.claude\x", -1))):
        assert hook(event, args) is None, (event, args)
    # A file opened by its descriptor, which is how a handle is wrapped.
    descriptor = os.open(tmp_path / "by-number.txt", os.O_CREAT | os.O_WRONLY)
    with open(descriptor, "w", encoding="utf-8") as handle:
        handle.write("x")
    assert guard.since(before) == []


def test_an_existence_check_is_not_seen_which_is_the_known_limit():
    """os.stat raises no audit event, so asking whether a folder is there is not refused.
    Recorded as a test so that nobody takes the guard for more than it is."""
    before = guard.mark()
    for root in FIVE.values():
        os.path.exists(root)
        Path(root).is_dir()
        Path(root, "x").is_file()
    assert guard.since(before) == []


# The control: a refusal is a missing file and nothing else.

def test_a_refused_open_raises_file_not_found_and_not_some_other_error(tmp_path):
    target = HOME + r"\.claude\settings.json"
    raised, caught = refused_error(lambda: open(target, "r", encoding="utf-8"))
    assert type(raised) is FileNotFoundError
    assert raised.errno == errno.ENOENT and raised.filename == target
    assert caught == [("open", target, os.environ.get("PYTEST_CURRENT_TEST", ""))]

    # The same call on a file that really is missing raises the same thing, so code that
    # copes with a machine that lacks the folder copes with the guard.
    missing, nothing = refused_error(lambda: open(tmp_path / "missing.json", "r"))
    assert type(missing) is type(raised) and missing.errno == raised.errno
    assert nothing == []

    def reads_or_default():
        try:
            return Path(target).read_text(encoding="utf-8")
        except FileNotFoundError:
            return "default"
    with guard.expecting():
        assert reads_or_default() == "default"


def test_a_refusal_is_recorded_with_the_test_that_caused_it():
    before = guard.mark()
    with guard.expecting() as caught:
        with pytest.raises(FileNotFoundError):
            os.listdir(r"C:\Git\desk")
        assert len(guard.since(before)) == 1
    assert "test_a_refusal_is_recorded_with_the_test_that_caused_it" in caught[0][2]
    # expecting() took its own refusals back out, so the test is not failed for them.
    assert guard.since(before) == []


def test_allowing_lets_one_named_file_through_and_nothing_beside_it():
    shim = HOME + r"\AppData\Roaming\node-terminal\canvas-control\nodeterm.sh"
    assert guard.refuses(shim)
    with guard.allowing(shim):
        assert not guard.refuses(shim)
        assert not guard.refuses(shim.upper().replace("\\", "/"))
        assert guard.refuses(shim + ".bak")
        assert guard.refuses(os.path.dirname(shim))
    assert guard.refuses(shim)


def test_installing_again_adds_no_second_hook(monkeypatch):
    def never(hook):
        raise AssertionError("a second audit hook was added")
    monkeypatch.setattr(sys, "addaudithook", never)
    assert guard.installed()
    assert guard.install() == guard.roots()
    assert guard.install(home=r"C:\Users\somebody.else") == guard.roots()
    assert len(guard.roots()) >= 5


# The import path.

def test_a_path_entry_under_a_folder_imports_nothing_and_is_never_listed(monkeypatch):
    """ado_write puts the scripts folder of the pinned home on sys.path as it loads, so
    without this every later import would list that folder, a real one on the machine the
    fixture was written on."""
    entry = HOME + r"\.claude\scripts"
    monkeypatch.syspath_prepend(entry)
    before = guard.mark()
    with pytest.raises(ModuleNotFoundError):
        __import__("a_module_nobody_has_for_the_guard_test")
    assert isinstance(sys.path_importer_cache[entry], guard.NothingToImport)
    assert guard.since(before) == []
    # Without the path hook the same lookup is a listing, and that is refused.
    raised, caught = refused_error(lambda: os.listdir(entry))
    assert type(raised) is FileNotFoundError and len(caught) == 1


def test_an_ordinary_path_entry_still_imports(tmp_path, monkeypatch):
    (tmp_path / "a_module_made_for_the_guard_test.py").write_text("ANSWER = 7\n",
                                                                 encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    module = __import__("a_module_made_for_the_guard_test")
    assert module.ANSWER == 7
    assert not isinstance(sys.path_importer_cache[str(tmp_path)], guard.NothingToImport)
    monkeypatch.delitem(sys.modules, "a_module_made_for_the_guard_test")


# Child processes.

def test_a_child_whose_directory_or_command_line_names_a_folder_is_not_started():
    quiet = [sys.executable, "-c", "pass"]
    for call in (lambda: subprocess.run(quiet, cwd=r"C:\Git\PowerBI"),
                 lambda: subprocess.run(quiet, cwd=Path(HOME) / ".claude" / "hooks"),
                 lambda: subprocess.run(quiet + [r"C:\Git\PowerBI\_Tooling\work\x.py"]),
                 lambda: subprocess.run(["git", "-C", "C:/Git/PowerBI", "config", "--get",
                                         "alias.lg"]),
                 lambda: subprocess.run('git -C "C:\\Git\\Cornerstone" status', shell=True),
                 lambda: subprocess.Popen(quiet + ["--file=%s\\.claude\\x.json" % HOME])):
        raised, caught = refused_error(call)
        assert type(raised) is FileNotFoundError, raised
        assert [event for event, _, _ in caught] == ["subprocess.Popen"]


def test_a_program_named_bare_is_not_a_file_in_the_working_directory(tmp_path):
    """git with no folder is found on PATH. Read against the working directory it would be
    a file under a folder whenever the suite was started from inside one."""
    hook = guard._make_hook(guard._STATE, guard.EVENTS, guard._ENDS)
    before = guard.mark()
    assert hook("subprocess.Popen", ("git", "git status", None, None)) is None
    assert hook("subprocess.Popen", ("py.exe", ["py", "-c", "pass"], str(tmp_path), None)) is None
    assert guard.since(before) == []
    with guard.expecting() as caught:
        with pytest.raises(FileNotFoundError):
            hook("subprocess.Popen", (r"C:\Git\PowerBI\tools\run.exe", "run", None, None))
    assert len(caught) == 1


def test_a_child_that_names_a_look_alike_folder_is_started(tmp_path):
    before = guard.mark()
    done = subprocess.run([sys.executable, "-c", "import sys; print(sys.argv[1])",
                           r"C:\Git\Cornerstone-Platform\apps"], cwd=tmp_path,
                          capture_output=True, text=True)
    assert done.returncode == 0 and "Cornerstone-Platform" in done.stdout
    assert guard.since(before) == []


CHILD = """
import json, os, sys
state = getattr(sys, "_jebskills_real_paths_guard", None)
target = sys.stdin.read().strip()
try:
    open(target, "r").close()
    outcome = "opened"
except Exception as error:
    outcome = type(error).__name__
print(json.dumps({"guarded": bool(state and state["installed"]), "outcome": outcome,
                  "refused": len(state["refused"]) if state else 0}))
"""


def child(tmp_path, *flags, log=None):
    """Start a child that tries to open a path under the fixture's home. The path goes in
    on stdin, because a command line that named it would not be started at all."""
    env = guard.with_guard(dict(os.environ))
    env.pop(guard.GUARD_LOG_ENV, None)
    if log is not None:
        env[guard.GUARD_LOG_ENV] = str(log)
    done = subprocess.run([sys.executable, *flags, "-c", CHILD], cwd=tmp_path, env=env,
                          input=HOME + r"\.claude\never-there-for-the-guard-test.json",
                          capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_a_child_started_with_the_guards_folder_on_its_path_is_guarded(tmp_path):
    log = tmp_path / "guard-log.jsonl"
    assert child(tmp_path, log=log) == {"guarded": True, "outcome": "FileNotFoundError",
                                        "refused": 1}
    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 1
    assert lines[0]["role"] == "child" and lines[0]["event"] == "open"
    assert lines[0]["path"].endswith("never-there-for-the-guard-test.json")


def test_the_suites_own_environment_guards_a_child_with_no_help():
    """conftest put the folder on PYTHONPATH for the whole run, so a test that starts a
    child with the environment it inherited gets a guarded one."""
    assert guard.CHILD_PATH in os.environ["PYTHONPATH"].split(os.pathsep)
    assert os.environ[guard.ROOTS_ENV].split(os.pathsep) == list(guard.roots())
    # The environment as it was inherited, less the variable that names a log, so that
    # this child's refusal, which is asked for, is not written down as a stray read.
    env = {name: value for name, value in os.environ.items() if name != guard.GUARD_LOG_ENV}
    done = subprocess.run([sys.executable, "-c", CHILD], capture_output=True, text=True,
                          env=env, input=HOME + r"\.claude\never-there-for-the-guard-test.json")
    assert json.loads(done.stdout.strip().splitlines()[-1]) == {
        "guarded": True, "outcome": "FileNotFoundError", "refused": 1}


def test_an_isolated_child_is_not_guarded_which_is_the_known_limit(tmp_path):
    """-I makes Python ignore PYTHONPATH, so nothing is loaded into that child. It still
    cannot open a file that is not there, which is all this path is."""
    for flag in ("-I", "-E", "-S"):
        found = child(tmp_path, flag)
        assert found["guarded"] is False, flag
        assert found["outcome"] == "FileNotFoundError" and found["refused"] == 0


def test_with_guard_adds_the_folder_once_and_keeps_what_was_there():
    env = guard.with_guard({"PYTHONPATH": "X:\\kept"})
    assert env["PYTHONPATH"].split(os.pathsep) == [guard.CHILD_PATH, "X:\\kept"]
    assert guard.with_guard(env)["PYTHONPATH"].split(os.pathsep) == [guard.CHILD_PATH,
                                                                    "X:\\kept"]
    assert guard.with_guard({})["PYTHONPATH"] == guard.CHILD_PATH
