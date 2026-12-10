import datetime as dt
import json
import os
import shutil
import subprocess
import types

import pytest

import hands_check
import run_record
import store

TODAY = dt.date(2026, 10, 21)


def _ago(days):
    return (TODAY - dt.timedelta(days=days)).isoformat()


# The date the patched clock answers. A writing pass may only age rows against the
# clock's date, so a test that writes on another day moves the clock there with _at.
_CLOCK = {"today": TODAY}


def _at(day):
    _CLOCK["today"] = dt.date.fromisoformat(day) if isinstance(day, str) else day
    return day


@pytest.fixture
def tree(isolated_binding_store, monkeypatch):
    """store reads the same temp tree the conftest points run_record at.

    The clock reads _CLOCK, which starts each test at TODAY, so a writing pass dated
    TODAY runs and a test that writes on another day says so with _at; the date guard
    has its own tests.
    """
    monkeypatch.setattr(store, "RUNS_DIR", run_record.RUNS_DIR)
    monkeypatch.setattr(store, "FINISHED_DIR", run_record.FINISHED_DIR)
    monkeypatch.setattr(hands_check, "_clock_today", lambda: _CLOCK["today"])
    _CLOCK["today"] = TODAY
    return run_record.RECORD_DIR


def _hand(task="t", check=None, since=None, **extra):
    entry = {"where": "Desktop", "task": task, "blocks": True, "check": check,
             "precondition": None, "done": False, "since": since or TODAY.isoformat()}
    entry.update(extra)
    return entry


def _put(item, hands, archived=True, stamp="20261001-000000-000001"):
    if archived:
        folder = run_record.FINISHED_DIR
        name = "finished-%s-%s.json" % (item, stamp)
    else:
        folder = run_record.RUNS_DIR
        name = "%s.json" % item
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    rec = {"item": item, "phase": "done", "heartbeat": "2026-10-01T00:00:00",
           "hands": hands}
    path.write_text(json.dumps(rec, indent=2), encoding="utf-8")
    return path


def _entries(path):
    return json.loads(path.read_text(encoding="utf-8"))["hands"]


class _Calls:
    """A stand-in for subprocess.run that records each call and answers as told."""

    def __init__(self, answer=None, raises=None):
        self.calls = []
        self.answer = answer
        self.raises = raises

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        if self.raises is not None:
            raise self.raises
        return self.answer


def _answer(stdout=b"", returncode=0):
    return types.SimpleNamespace(stdout=stdout, stderr=b"", returncode=returncode)


# --- run_check, with the child faked. ---

def test_the_child_is_isolated_bounded_and_has_no_shell(tmp_path, monkeypatch):
    fake = _Calls(_answer(json.dumps({"status": "pass", "detail": "ok"}).encode()))
    monkeypatch.setattr(hands_check.subprocess, "run", fake)
    status, detail = hands_check.run_check(
        {"kind": "path_exists", "path": str(tmp_path)}, timeout=3)
    assert (status, detail) == ("pass", "ok")
    cmd, kwargs = fake.calls[0]
    assert cmd[1:5] == ["-I", "-X", "utf8", os.path.abspath(hands_check.__file__)]
    assert cmd[5] == "--probe"
    assert kwargs["shell"] is False and kwargs["timeout"] == 3
    assert kwargs["capture_output"] is True
    sent = json.loads(kwargs["input"].decode("utf-8"))
    assert sent["kind"] == "path_exists" and sent["expect"] is True


def test_a_timeout_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(hands_check.subprocess, "run",
                        _Calls(raises=subprocess.TimeoutExpired("py", 1)))
    status, detail = hands_check.run_check({"kind": "path_exists", "path": str(tmp_path)})
    assert status == "error" and "longer than" in detail


@pytest.mark.parametrize("answer", [
    _answer(returncode=1),
    _answer(b"not json"),
    _answer(b"[]"),
    _answer(json.dumps({"status": "maybe", "detail": "x"}).encode()),
    _answer(json.dumps({"status": "pass"}).encode()),
    _answer(json.dumps({"status": "pass", "detail": "x"}).encode(), returncode=3),
])
def test_a_child_that_breaks_or_babbles_is_an_error(tmp_path, monkeypatch, answer):
    monkeypatch.setattr(hands_check.subprocess, "run", _Calls(answer))
    status, _ = hands_check.run_check({"kind": "path_exists", "path": str(tmp_path)})
    assert status == "error"


@pytest.mark.parametrize("check", [
    {"kind": "path_exists", "path": "\\\\host\\share\\x"},
    {"kind": "path_exists", "path": "//host/share/x"},
    {"kind": "path_exists", "path": "relative\\x"},
    {"kind": "path_exists", "path": "C:\\a\\..\\b"},
    {"kind": "file_contains", "path": "\\\\host\\share\\x", "text": "y"},
    {"kind": "git_ancestor", "repo": "\\\\host\\share", "commit": "abcdef1" * 5 + "abcde",
     "ref": "main"},
    {"kind": "git_ancestor", "repo": "C:\\x", "commit": "abcdef1", "ref": "main"},
    {"kind": "path_exists", "path": "C:\\x\\a*b", "expect": False},
    {"kind": "path_exists", "path": "C:\\x\\real.txt.", "expect": True},
    {"kind": "path_exists", "path": "C:\\x", "expect": "yes"},
    {"kind": "run_agent", "path": "C:\\x"},
    {},
    "card reads 1,207",
    None,
])
def test_a_refused_or_free_text_check_never_starts_a_child(monkeypatch, check):
    fake = _Calls(_answer(json.dumps({"status": "pass", "detail": "x"}).encode()))
    monkeypatch.setattr(hands_check.subprocess, "run", fake)
    status, _ = hands_check.run_check(check)
    assert status == "error"
    assert fake.calls == []


def test_a_network_drive_never_starts_a_child(monkeypatch):
    fake = _Calls(_answer(json.dumps({"status": "pass", "detail": "x"}).encode()))
    monkeypatch.setattr(hands_check.subprocess, "run", fake)
    monkeypatch.setattr(hands_check, "_drive_is_remote", lambda path: True)
    status, detail = hands_check.run_check({"kind": "path_exists", "path": "Z:\\x"})
    assert status == "error" and "network drive" in detail
    assert fake.calls == []


@pytest.mark.skipif(os.name != "nt", reason="drive types are a Windows question")
def test_the_system_drive_reads_as_local():
    assert hands_check._drive_is_remote(os.environ.get("SystemDrive", "C:") + "\\") is False


@pytest.mark.skipif(os.name != "nt", reason="drive types are a Windows question")
@pytest.mark.parametrize("kind, refused", [
    (None, True), (0, True), (1, True), (2, False), (3, False), (4, True), (5, True),
    (6, True),
])
def test_only_a_fixed_or_removable_drive_lets_a_probe_run(monkeypatch, kind, refused):
    monkeypatch.setattr(hands_check, "_drive_type", lambda path: kind)
    assert hands_check._drive_is_remote("Q:\\anything") is refused


@pytest.mark.skipif(os.name != "nt", reason="drive types are a Windows question")
def test_an_unmapped_drive_letter_never_starts_a_child(monkeypatch):
    letters = [chr(c) for c in range(ord("Z"), ord("D"), -1)]
    free = next((letter for letter in letters
                 if hands_check._drive_type(letter + ":\\") == 1), None)
    if free is None:
        pytest.skip("every drive letter from E to Z is in use")
    fake = _Calls(_answer(json.dumps({"status": "pass", "detail": "x"}).encode()))
    monkeypatch.setattr(hands_check.subprocess, "run", fake)
    status, _ = hands_check.run_check({"kind": "path_exists", "path": free + ":\\x",
                                       "expect": False})
    assert status == "error" and fake.calls == []


# --- the probe itself, in this process, for the ways it can fail to look. ---

@pytest.mark.parametrize("raised, expect, status", [
    (FileNotFoundError(2, "gone"), False, "pass"),
    (FileNotFoundError(2, "gone"), True, "fail"),
    (NotADirectoryError(20, "not a folder"), False, "pass"),
    (PermissionError(13, "denied"), False, "error"),
    (PermissionError(13, "denied"), True, "error"),
    (OSError(22, "invalid name"), False, "error"),
    (ValueError("embedded null character"), False, "error"),
])
def test_path_exists_answers_no_only_for_not_found(monkeypatch, raised, expect, status):
    real_stat = os.stat

    def stat(path, *args, **kwargs):
        if str(path).endswith("C:\\x"):
            raise raised
        return real_stat(path, *args, **kwargs)
    monkeypatch.setattr(hands_check.os, "stat", stat)
    got, _ = hands_check._probe({"kind": "path_exists", "path": "C:\\x", "expect": expect})
    assert got == status


@pytest.mark.skipif(os.name != "nt", reason="a name Windows refuses is a Windows question")
def test_a_name_windows_refuses_is_an_error_and_never_a_pass(tmp_path):
    check = {"kind": "path_exists", "path": str(tmp_path / "a*b"), "expect": False}
    assert hands_check._probe(check)[0] == "error"


def test_file_contains_past_the_cap_is_an_error_unless_the_text_was_found(tmp_path,
                                                                         monkeypatch):
    monkeypatch.setattr(hands_check, "READ_CAP_BYTES", 10)
    page = tmp_path / "page.txt"
    page.write_bytes(b"0123456789MARKER")
    for expect in (True, False):
        got, detail = hands_check._probe({"kind": "file_contains", "path": str(page),
                                          "text": "MARKER", "expect": expect})
        assert got == "error" and "read cap" in detail
    assert hands_check._probe({"kind": "file_contains", "path": str(page),
                               "text": "2345"})[0] == "pass"
    exact = tmp_path / "exact.txt"
    exact.write_bytes(b"0123456789")
    assert hands_check._probe({"kind": "file_contains", "path": str(exact),
                               "text": "MARKER", "expect": False})[0] == "pass"


def test_a_real_probe_reads_one_byte_past_the_real_cap(tmp_path):
    big = tmp_path / "big.txt"
    with open(big, "wb") as handle:
        handle.write(b"a" * hands_check.READ_CAP_BYTES)
        handle.write(b"MARKER-PRESENT")
    for expect in (True, False):
        status, _ = hands_check.run_check({"kind": "file_contains", "path": str(big),
                                           "text": "MARKER-PRESENT", "expect": expect})
        assert status == "error"


@pytest.mark.parametrize("raw", [
    "deploy done".encode("utf-16"),
    "deploy done".encode("utf-16-be"),
    b"\xfe\xff" + "deploy done".encode("utf-16-be"),
    b"deploy\x00done",
])
def test_utf16_or_a_nul_byte_is_an_error(tmp_path, raw):
    page = tmp_path / "page.txt"
    page.write_bytes(raw)
    for expect in (True, False):
        status, _ = hands_check.run_check({"kind": "file_contains", "path": str(page),
                                           "text": "deploy", "expect": expect})
        assert status == "error"


def test_the_probes_git_inherits_no_git_variable(monkeypatch, tmp_path):
    monkeypatch.setenv("GIT_DIR", "C:\\elsewhere\\.git")
    monkeypatch.setenv("GIT_WORK_TREE", "C:\\elsewhere")
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'core.bare=true'")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "1")
    repo = tmp_path / "repo"
    env = hands_check._git_env(str(repo))
    assert not [key for key in env if key.upper().startswith("GIT_") and key not in (
        "GIT_TERMINAL_PROMPT", "GIT_OPTIONAL_LOCKS", "GIT_NO_REPLACE_OBJECTS",
        "GIT_CEILING_DIRECTORIES")]
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GIT_OPTIONAL_LOCKS"] == "0"
    assert env["GIT_NO_REPLACE_OBJECTS"] == "1"
    assert os.path.normcase(env["GIT_CEILING_DIRECTORIES"]) == os.path.normcase(
        os.path.realpath(str(tmp_path)))
    assert "PATH" in {key.upper() for key in env}


# --- run_check against a real child, one pass and one fail for each kind. ---

def test_a_real_probe_for_path_exists(tmp_path):
    there = tmp_path / "there.txt"
    there.write_text("x", encoding="utf-8")
    assert hands_check.run_check({"kind": "path_exists", "path": str(there)})[0] == "pass"
    assert hands_check.run_check(
        {"kind": "path_exists", "path": str(tmp_path / "gone.txt")})[0] == "fail"
    assert hands_check.run_check(
        {"kind": "path_exists", "path": str(tmp_path / "gone.txt"),
         "expect": False})[0] == "pass"


def test_a_real_probe_for_file_contains(tmp_path):
    page = tmp_path / "page.tmdl"
    page.write_text("measure 'Ready to Invoice' = 1\n", encoding="utf-8")
    assert hands_check.run_check(
        {"kind": "file_contains", "path": str(page), "text": "Ready to Invoice"})[0] == "pass"
    assert hands_check.run_check(
        {"kind": "file_contains", "path": str(page), "text": "Original Charges"})[0] == "fail"
    status, _ = hands_check.run_check(
        {"kind": "file_contains", "path": str(tmp_path / "gone.tmdl"), "text": "x"})
    assert status == "error"


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not on the path")
def test_a_real_probe_for_git_ancestor(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t",
                               "-c", "user.email=t@example.invalid",
                               "-c", "commit.gpgsign=false"] + list(args),
                              capture_output=True, text=True, check=True).stdout.strip()
    git("init", "-q")
    (repo / "a.txt").write_text("a", encoding="utf-8")
    git("add", "a.txt")
    git("commit", "-q", "-m", "first")
    first = git("rev-parse", "HEAD")
    (repo / "b.txt").write_text("b", encoding="utf-8")
    git("add", "b.txt")
    git("commit", "-q", "-m", "second")
    second = git("rev-parse", "HEAD")
    assert hands_check.run_check({"kind": "git_ancestor", "repo": str(repo),
                                  "commit": first, "ref": "HEAD"})[0] == "pass"
    assert hands_check.run_check({"kind": "git_ancestor", "repo": str(repo),
                                  "commit": second, "ref": first})[0] == "fail"


def _git_repo(path):
    """A repository at path with one commit, and the commit's full hash."""
    path.mkdir()

    def git(*args):
        return subprocess.run(["git", "-C", str(path), "-c", "user.name=t",
                               "-c", "user.email=t@example.invalid",
                               "-c", "commit.gpgsign=false"] + list(args),
                              capture_output=True, text=True, check=True).stdout.strip()
    git("init", "-q")
    (path / "a.txt").write_text(path.name, encoding="utf-8")
    git("add", "a.txt")
    git("commit", "-q", "-m", "first")
    return git("rev-parse", "HEAD")


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not on the path")
def test_a_git_dir_in_the_parent_cannot_answer_for_another_repo(tmp_path, monkeypatch):
    commit = _git_repo(tmp_path / "holds")
    _git_repo(tmp_path / "other")
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "holds" / ".git"))
    status, _ = hands_check.run_check({"kind": "git_ancestor",
                                       "repo": str(tmp_path / "other"),
                                       "commit": commit, "ref": "HEAD"})
    assert status == "error"


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not on the path")
def test_a_folder_inside_a_repo_does_not_walk_up_to_it(tmp_path):
    commit = _git_repo(tmp_path / "repo")
    inner = tmp_path / "repo" / "notarepo"
    inner.mkdir()
    status, detail = hands_check.run_check({"kind": "git_ancestor", "repo": str(inner),
                                            "commit": commit, "ref": "HEAD"})
    assert status == "error" and "git exited" in detail
    assert hands_check.run_check({"kind": "git_ancestor", "repo": str(tmp_path / "repo"),
                                  "commit": commit, "ref": "HEAD"})[0] == "pass"


# --- check(), the pass over a concern's rows. ---

def test_a_passing_check_clears_the_row(tree, tmp_path):
    there = tmp_path / "there.txt"
    there.write_text("x", encoding="utf-8")
    path = _put("94001", [_hand(check={"kind": "path_exists", "path": str(there)})])
    out = hands_check.check({"94001"}, today=TODAY)
    assert out["lines"] == ["cleared AB#94001: t"]
    assert out["cleared"] == 1
    entry = _entries(path)[0]
    assert entry["done"] is True and entry["done_how"] == "check"
    assert entry["done_note"].startswith("check passed on 2026-10-21: ")
    assert store.hands({"94001"}) == []


def test_a_failing_check_leaves_the_row_and_says_nothing(tree, tmp_path):
    path = _put("94001", [_hand(check={"kind": "path_exists",
                                       "path": str(tmp_path / "gone.txt")})])
    before = path.read_bytes()
    out = hands_check.check({"94001"}, today=TODAY)
    assert out == {"lines": [], "cleared": 0, "reasked": 0, "dropped": 0, "errors": 0,
                   "unmatched": 0}
    assert path.read_bytes() == before


def test_a_timeout_in_the_pass_leaves_the_row_and_reports_it(tree, tmp_path, monkeypatch):
    path = _put("94001", [_hand(check={"kind": "path_exists", "path": str(tmp_path)})])
    before = path.read_bytes()
    monkeypatch.setattr(hands_check.subprocess, "run",
                        _Calls(raises=subprocess.TimeoutExpired("py", 10)))
    out = hands_check.check({"94001"}, today=TODAY)
    assert len(out["lines"]) == 1
    assert out["lines"][0].startswith("could not check AB#94001: t (")
    assert out["errors"] == 1 and out["cleared"] == 0
    assert path.read_bytes() == before


def test_a_free_text_row_is_never_run(tree, monkeypatch):
    fake = _Calls(_answer(json.dumps({"status": "pass", "detail": "x"}).encode()))
    monkeypatch.setattr(hands_check.subprocess, "run", fake)
    _put("94001", [_hand("a", check="card reads 1,207"), _hand("b", check=None)])
    out = hands_check.check({"94001"}, today=TODAY)
    assert out["lines"] == [] and fake.calls == []
    assert len(store.hands({"94001"})) == 2


def test_a_row_is_reasked_at_fourteen_days_and_not_at_thirteen(tree):
    young = _put("94001", [_hand(since=_ago(13))])
    old = _put("94002", [_hand(since=_ago(14))])
    young_bytes = young.read_bytes()
    out = hands_check.check({"94001", "94002"}, today=TODAY)
    assert out["lines"] == ["re-asked AB#94002: t, open 14 days"]
    assert out["reasked"] == 1
    assert young.read_bytes() == young_bytes
    entry = _entries(old)[0]
    assert entry["reasked"] == "2026-10-21" and entry["done"] is False


def test_a_second_pass_does_not_restamp(tree):
    path = _put("94002", [_hand(since=_ago(14))])
    hands_check.check({"94002"}, today=TODAY)
    stamped = path.read_bytes()
    later = TODAY + dt.timedelta(days=3)
    _at(later)
    out = hands_check.check({"94002"}, today=later)
    assert out["lines"] == []
    assert path.read_bytes() == stamped
    assert _entries(path)[0]["reasked"] == "2026-10-21"


def test_a_row_drops_fourteen_days_after_the_reask_and_stays_in_the_file(tree):
    path = _put("94003", [_hand(since=_ago(30), reasked=_ago(14), blocks=False),
                          _hand("u", since=_ago(27), reasked=_ago(13), blocks=False)])
    out = hands_check.check({"94003"}, today=TODAY)
    assert out["lines"] == ["dropped AB#94003: t"]
    assert out["dropped"] == 1
    entries = _entries(path)
    assert len(entries) == 2
    assert entries[0]["done"] is True and entries[0]["done_how"] == "dropped"
    assert entries[0]["done_note"] == (
        "dropped on 2026-10-21: open since 2026-09-21, re-asked on 2026-10-07 and still "
        "open 14 days later")
    assert entries[1]["done"] is False and "done_how" not in entries[1]


def test_a_blocking_row_is_reasked_once_and_never_dropped(tree):
    path = _put("94010", [_hand("open RPM and CV", since=_ago(14))])
    out = hands_check.check({"94010"}, today=TODAY)
    assert out["lines"] == ["re-asked AB#94010: open RPM and CV, open 14 days"]
    stamped = path.read_bytes()
    for days in (14, 15, 40, 100):
        out = hands_check.check({"94010"}, today=_at(TODAY + dt.timedelta(days=days)))
        assert out == {"lines": [], "cleared": 0, "reasked": 0, "dropped": 0,
                       "errors": 0, "unmatched": 0}
    assert path.read_bytes() == stamped
    entry = _entries(path)[0]
    assert entry["done"] is False and entry["reasked"] == "2026-10-21"
    assert "done_how" not in entry
    rows = store.hands({"94010"})
    assert len(rows) == 1
    assert hands_check.decision_rows(rows)[0]["note"] == hands_check.BLOCKING_NOTE


def test_a_non_blocking_row_beside_it_still_drops(tree):
    path = _put("94011", [_hand("hold", since=_ago(40), reasked=_ago(20)),
                          _hand("go", since=_ago(40), reasked=_ago(20), blocks=False)])
    out = hands_check.check({"94011"}, today=TODAY)
    assert out["lines"] == ["dropped AB#94011: go"]
    entries = _entries(path)
    assert entries[0]["done"] is False and "done_how" not in entries[0]
    assert entries[1]["done"] is True and entries[1]["done_how"] == "dropped"


@pytest.mark.parametrize("blocks", [None, "false", "no", 0, "", "missing"])
def test_a_blocks_that_is_not_a_bool_counts_as_blocking(tree, blocks):
    entry = _hand(since=_ago(140), reasked=_ago(100))
    if blocks == "missing":
        del entry["blocks"]
    else:
        entry["blocks"] = blocks
    path = _put("94012", [entry])
    before = path.read_bytes()
    assert hands_check.check({"94012"}, today=TODAY)["lines"] == []
    assert path.read_bytes() == before
    rows = store.hands({"94012"})
    assert hands_check.decision_rows(rows)[0]["note"] == hands_check.BLOCKING_NOTE


def test_decision_rows_promise_a_drop_date_only_to_a_row_that_will_drop():
    rows = [
        {"item": "94013", "task": "a", "since": "2026-09-20", "reasked": "2026-10-07",
         "blocks": True},
        {"item": "94013", "task": "b", "since": "2026-09-20", "reasked": "2026-10-07",
         "blocks": False},
        {"item": "94013", "task": "c", "since": "2026-09-20", "reasked": "2026-10-07"},
    ]
    notes = [row["note"] for row in hands_check.decision_rows(rows, today=TODAY)]
    assert notes == ["holds UAT, will not drop; release by name", "drops on 2026-10-21",
                     "holds UAT, will not drop; release by name"]


def test_an_unreadable_since_is_never_reasked_or_dropped(tree):
    path = _put("94004", [_hand("a", since="whenever", reasked=_ago(40), blocks=False),
                          _hand("b", since="", reasked=_ago(40), blocks=False)])
    data = json.loads(path.read_text(encoding="utf-8"))
    data["hands"][1]["since"] = None
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    out = hands_check.check({"94004"}, today=TODAY)
    assert out["lines"] == []
    assert path.read_bytes() == before


def test_keys_are_required_and_must_be_a_collection(tree):
    with pytest.raises(ValueError):
        hands_check.check(None, today=TODAY)
    with pytest.raises(ValueError):
        hands_check.check("94001", today=TODAY)
    assert hands_check.check(set(), today=TODAY) == {
        "lines": [], "cleared": 0, "reasked": 0, "dropped": 0, "errors": 0,
        "unmatched": 0}


def test_the_key_filter_leaves_another_concerns_rows_alone(tree):
    mine = _put("94001", [_hand(since=_ago(20))])
    theirs = _put("94002", [_hand(since=_ago(20))])
    before = theirs.read_bytes()
    out = hands_check.check(["94001"], today=TODAY)
    assert out["lines"] == ["re-asked AB#94001: t, open 20 days"]
    assert theirs.read_bytes() == before
    assert _entries(mine)[0]["reasked"] == "2026-10-21"


def test_a_dry_run_changes_no_byte(tree, tmp_path):
    there = tmp_path / "there.txt"
    there.write_text("x", encoding="utf-8")
    paths = [
        _put("94001", [_hand("clear", check={"kind": "path_exists", "path": str(there)})]),
        _put("94002", [_hand("ask", since=_ago(20))]),
        _put("94003", [_hand("drop", since=_ago(40), reasked=_ago(20), blocks=False)],
             archived=False),
    ]
    before = [path.read_bytes() for path in paths]
    out = hands_check.check({"94001", "94002", "94003"}, today=TODAY, write=False)
    assert [path.read_bytes() for path in paths] == before
    assert sorted(out["lines"]) == sorted([
        "would have cleared AB#94001: clear",
        "would have re-asked AB#94002: ask, open 20 days",
        "would have dropped AB#94003: drop"])
    assert (out["cleared"], out["reasked"], out["dropped"]) == (1, 1, 1)


def test_a_writer_that_raises_is_reported_and_the_pass_goes_on(tree, monkeypatch):
    _put("94001", [_hand("a", since=_ago(20))])
    _put("94002", [_hand("b", since=_ago(20))])

    def refuse(item, task, on=None, **kwargs):
        if str(item) == "94001":
            raise RuntimeError("refusing to write")
        return {"already_reasked": False}
    monkeypatch.setattr(run_record, "reask_hands", refuse)
    out = hands_check.check({"94001", "94002"}, today=TODAY)
    assert "could not write AB#94001: a (refusing to write)" in out["lines"]
    assert "re-asked AB#94002: b, open 20 days" in out["lines"]
    assert out["errors"] == 1 and out["reasked"] == 1


def test_an_unreadable_record_is_named(tree):
    run_record.RUNS_DIR.mkdir(parents=True, exist_ok=True)
    (run_record.RUNS_DIR / "94005.json").write_text('{"item": "940', encoding="utf-8")
    out = hands_check.check({"94005"}, today=TODAY)
    # A torn file has no item to filter on, so the store's key filter would drop it; the
    # pass names it off the whole store instead, once.
    assert out["lines"] == ["could not read 94005.json", "no record for 94005"]
    assert out["errors"] == 1
    (run_record.RUNS_DIR / "94005.json").unlink()
    _put("94006", "not a list")
    out = hands_check.check({"94006"}, today=TODAY)
    assert out["lines"] == ["could not read the record for AB#94006"]
    assert out["errors"] == 1


def test_a_torn_archive_is_named_under_any_keyed_pass_and_the_rest_still_runs(tree):
    _put("94300", [_hand(since=_ago(20))])
    torn = run_record.FINISHED_DIR / "finished-94300-20261002-120000-000001.json"
    torn.write_text("{torn", encoding="utf-8")
    out = hands_check.check({"94300"}, today=TODAY)
    assert out["lines"] == ["could not read %s" % torn.name,
                            "re-asked AB#94300: t, open 20 days"]
    assert out["errors"] == 1 and out["reasked"] == 1
    assert hands_check.check({"94999"}, today=TODAY)["lines"] == [
        "could not read %s" % torn.name, "no record for 94999"]


def test_a_pass_never_writes_the_row_of_a_longer_key(tree, tmp_path):
    there = tmp_path / "there.txt"
    there.write_text("x", encoding="utf-8")
    mine = _put("94262", [_hand("read the card",
                                check={"kind": "path_exists", "path": str(there)})])
    theirs = _put("94262-b", [_hand("read the card", since=_ago(40), reasked=_ago(20))])
    before = theirs.read_bytes()
    out = hands_check.check({"94262"}, today=TODAY)
    assert out["lines"] == ["cleared AB#94262: read the card"]
    assert _entries(mine)[0]["done_how"] == "check"
    assert theirs.read_bytes() == before
    aged = _put("94263", [_hand("click Update app", since=_ago(40), reasked=_ago(20),
                                blocks=False)])
    other = _put("94263-b", [_hand("click Update app", since=_ago(1))])
    other_before = other.read_bytes()
    out = hands_check.check({"94263"}, today=TODAY)
    assert out["lines"] == ["dropped AB#94263: click Update app"]
    assert _entries(aged)[0]["done_how"] == "dropped"
    assert other.read_bytes() == other_before


def test_done_on_is_the_date_the_pass_ran_as(tree, tmp_path):
    there = tmp_path / "there.txt"
    there.write_text("x", encoding="utf-8")
    path = _put("94302", [_hand("drop", since="2026-09-01", reasked="2026-09-20",
                                blocks=False),
                          _hand("clear", check={"kind": "path_exists", "path": str(there)})])
    out = hands_check.check({"94302"}, today=_at("2026-12-01"))
    assert sorted(out["lines"]) == ["cleared AB#94302: clear", "dropped AB#94302: drop"]
    assert [entry["done_on"] for entry in _entries(path)] == ["2026-12-01", "2026-12-01"]


@pytest.mark.parametrize("keys", [[" 94305"], ["94305 "], ("\t94305\n",), {" 94305 ", "94305"}])
def test_the_python_keys_are_stripped_like_the_command_lines(tree, keys):
    _put("94305", [_hand("ask", since=_ago(20))])
    out = hands_check.check(keys, today=TODAY, write=False)
    assert out["lines"] == ["would have re-asked AB#94305: ask, open 20 days"]


def test_keys_that_are_only_blanks_are_named_as_unmatched(tree):
    path = _put("94305", [_hand("ask", since=_ago(20))])
    before = path.read_bytes()
    out = hands_check.check(["", "  "], today=TODAY)
    assert out["lines"] == ["no record for ''", "no record for '  '"]
    assert out["unmatched"] == 2 and out["errors"] == 0
    assert path.read_bytes() == before


@pytest.mark.parametrize("key", ["#", "AB#", "", "# ", "ab# "])
def test_a_key_that_strips_to_nothing_is_reported_with_its_original_text(tree, key):
    _put("94305", [_hand("ask", since=_ago(20))])
    out = hands_check.check([key, "94305"], today=TODAY, write=False)
    assert out["lines"][0] == "no record for %r" % (key,)
    assert out["unmatched"] == 1
    assert out["lines"][1:] == ["would have re-asked AB#94305: ask, open 20 days"]


def test_the_command_names_a_key_that_strips_to_nothing(tree, capsys):
    assert hands_check.main(["check", "--keys", "#", "--dry-run",
                             "--today", TODAY.isoformat()]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "no record for '#'",
        "hands check: 0 cleared, 0 re-asked, 0 dropped, 0 could not be checked, "
        "1 with no record"]


def test_a_task_open_in_two_records_is_left_alone(tree):
    first = _put("94007", [_hand(since=_ago(40), reasked=_ago(20))],
                 stamp="20261001-000000-000001")
    second = _put("94007", [_hand(since=_ago(20))], stamp="20261010-000000-000001")
    before = (first.read_bytes(), second.read_bytes())
    out = hands_check.check({"94007"}, today=TODAY)
    assert len(out["lines"]) == 1
    assert out["lines"][0].startswith("could not check AB#94007: t (open in 2 records")
    assert (first.read_bytes(), second.read_bytes()) == before


# --- decision_rows. ---

def test_decision_rows_come_only_from_reasked_rows():
    rows = [
        {"item": "94001", "task": "verify 1,207", "since": "2026-09-20",
         "reasked": "2026-10-07", "blocks": False},
        {"item": "94002", "task": "click Update app", "since": "2026-10-20"},
        {"unreadable": "94003.json"},
        {"item": "94004", "task": "odd", "reasked": "soon"},
    ]
    out = hands_check.decision_rows(rows, today=TODAY)
    assert out[0] == {"what": "AB#94001 keep or drop: verify 1,207",
                      "dated": "2026-10-07", "note": "drops on 2026-10-21"}
    assert len(out) == 2
    assert "will not drop" in out[1]["note"]


@pytest.mark.parametrize("since", ["not a date", "", None, "soon-ish"])
def test_decision_rows_promise_no_drop_date_when_since_does_not_read(tree, since):
    rows = [{"item": "94301", "task": "t", "since": since, "reasked": "2026-09-01",
             "blocks": False}]
    out = hands_check.decision_rows(rows, today=TODAY)
    assert len(out) == 1
    assert "drops on" not in out[0]["note"] and "will not drop" in out[0]["note"]
    path = _put("94301", [_hand(since="x", reasked="2026-09-01", blocks=False)])
    data = json.loads(path.read_text(encoding="utf-8"))
    data["hands"][0]["since"] = since
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    assert hands_check.check({"94301"}, today=TODAY)["lines"] == []
    assert path.read_bytes() == before


# --- the command line. ---

def test_the_command_prints_lines_and_a_summary(tree, capsys):
    _put("94002", [_hand("ask", since=_ago(20))])
    assert hands_check.main(["check", "--keys", "94002, 94009", "--dry-run",
                             "--today", "2026-10-21"]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed == ["no record for 94009",
                       "would have re-asked AB#94002: ask, open 20 days",
                       "hands check: 0 cleared, 1 re-asked, 0 dropped, "
                       "0 could not be checked, 1 with no record"]


# --- the second adversarial pass, 2026-10-22. ---

def test_a_drop_never_lands_on_an_entry_added_while_the_pass_ran(tree, tmp_path, monkeypatch):
    there = tmp_path / "there.txt"
    there.write_text("x", encoding="utf-8")
    archived = _put("96500", [
        _hand("read the card", check={"kind": "path_exists", "path": str(there),
                                      "expect": False}),
        _hand("click Update app", since=_ago(50), reasked=_ago(30), blocks=False)])
    live = _put("96500", [], archived=False)
    real = hands_check.run_check

    def work_writes_mid_pass(check, **kwargs):
        run_record.add_hands("96500", "Power BI service", "click Update app", blocks=True)
        return real(check, **kwargs)
    monkeypatch.setattr(hands_check, "run_check", work_writes_mid_pass)
    archived_before = archived.read_bytes()
    out = hands_check.check({"96500"}, today=TODAY)
    assert not [line for line in out["lines"] if line.startswith("dropped")]
    assert any(line.startswith("could not write AB#96500: click Update app")
               for line in out["lines"])
    new = _entries(live)[0]
    assert new["blocks"] is True and new["done"] is False and "done_how" not in new
    assert archived.read_bytes() == archived_before


def test_a_record_item_with_a_space_is_seen_and_never_written_blind(tree):
    old = _put("95700", [_hand("click Update app", since=_ago(80), reasked=_ago(50),
                               blocks=False)], stamp="20261001-000000-000001")
    path = run_record.FINISHED_DIR / "finished-95700-20261009-000000-000001.json"
    path.write_text(json.dumps({"item": " 95700", "phase": "done", "hands": [
        _hand("click Update app", since=_ago(6))]}), encoding="utf-8")
    before = (old.read_bytes(), path.read_bytes())
    out = hands_check.check({"95700"}, today=TODAY)
    assert out["lines"][0].startswith("could not check AB#95700: click Update app "
                                      "(open in 2 records")
    assert (old.read_bytes(), path.read_bytes()) == before


def test_a_clear_is_guarded_by_the_check_the_pass_ran(tree, tmp_path, monkeypatch):
    there = tmp_path / "there.txt"
    there.write_text("x", encoding="utf-8")
    path = _put("96501", [_hand("t", check={"kind": "path_exists", "path": str(there)})])
    seen = []
    real = run_record.release_hands

    def spy(*args, **kwargs):
        seen.append(kwargs.get("expect"))
        return real(*args, **kwargs)
    monkeypatch.setattr(run_record, "release_hands", spy)
    hands_check.check({"96501"}, today=TODAY)
    assert seen == [{"where": "Desktop", "blocks": True,
                     "check": {"kind": "path_exists", "path": str(there)},
                     "precondition": None, "since": TODAY.isoformat(), "reasked": None}]
    assert _entries(path)[0]["done_how"] == "check"


def test_a_reask_and_a_drop_carry_what_the_pass_read(tree, monkeypatch):
    _put("96502", [_hand("ask", since=_ago(20)),
                   _hand("drop", since=_ago(50), reasked=_ago(20), blocks=False)])
    asks, drops = [], []
    real_ask, real_release = run_record.reask_hands, run_record.release_hands
    monkeypatch.setattr(run_record, "reask_hands",
                        lambda *a, **k: asks.append(k["expect"]) or real_ask(*a, **k))
    monkeypatch.setattr(run_record, "release_hands",
                        lambda *a, **k: drops.append(k["expect"]) or real_release(*a, **k))
    out = hands_check.check({"96502"}, today=TODAY)
    assert sorted(out["lines"]) == ["dropped AB#96502: drop",
                                    "re-asked AB#96502: ask, open 20 days"]
    assert asks == [{"where": "Desktop", "blocks": True, "check": None,
                     "precondition": None, "since": _ago(20), "reasked": None}]
    assert drops == [{"where": "Desktop", "blocks": False, "check": None,
                      "precondition": None, "since": _ago(50), "reasked": _ago(20)}]


# --- the third adversarial pass, 2026-10-22: the guard carries the whole row. ---

def test_a_clear_never_lands_on_a_blocking_twin_added_mid_pass(tree, tmp_path, monkeypatch):
    there = tmp_path / "there.txt"
    there.write_text("x", encoding="utf-8")
    check = {"kind": "path_exists", "path": str(there), "expect": True}
    archived = _put("97001", [_hand("read the card", check=dict(check), blocks=False)])
    live = _put("97001", [], archived=False)
    real = hands_check.run_check

    def work_adds_the_same_task(probe, **kwargs):
        run_record.add_hands("97001", "Power BI service", "read the card", blocks=True,
                             check=dict(check))
        return real(probe, **kwargs)
    monkeypatch.setattr(hands_check, "run_check", work_adds_the_same_task)
    out = hands_check.check({"97001"}, today=TODAY)
    assert out["cleared"] == 0
    assert any(line.startswith("could not write AB#97001: read the card")
               for line in out["lines"])
    added = _entries(live)[0]
    assert added["done"] is False and "done_how" not in added
    judged = _entries(archived)[0]
    assert judged["done"] is False and "done_how" not in judged


def test_a_clear_never_lands_on_a_twin_that_differs_only_in_where(tree, tmp_path,
                                                                   monkeypatch):
    there = tmp_path / "there.txt"
    there.write_text("x", encoding="utf-8")
    check = {"kind": "path_exists", "path": str(there), "expect": True}
    archived = _put("97002", [_hand("read the card", check=dict(check), blocks=False)])
    live = run_record.RUNS_DIR / "97002.json"
    live.parent.mkdir(parents=True, exist_ok=True)
    real = hands_check.run_check

    def hand_edit_a_twin(probe, **kwargs):
        twin = _hand("read the card", check=dict(check), blocks=False, where="Service")
        live.write_text(json.dumps({"item": "97002", "phase": "done", "hands": [twin]}),
                        encoding="utf-8")
        return real(probe, **kwargs)
    monkeypatch.setattr(hands_check, "run_check", hand_edit_a_twin)
    out = hands_check.check({"97002"}, today=TODAY)
    assert out["cleared"] == 0
    assert "its where is 'Service', not 'Desktop'" in " ".join(out["lines"])
    assert _entries(live)[0]["done"] is False
    assert _entries(archived)[0]["done"] is False


def test_a_reask_never_lands_on_a_blocking_twin_with_the_old_since(tree, monkeypatch):
    archived = _put("97017", [_hand("click Update app", since=_ago(50), blocks=False)])
    live = run_record.RUNS_DIR / "97017.json"
    live.parent.mkdir(parents=True, exist_ok=True)
    real = run_record.reask_hands

    def hand_edit_then_reask(*args, **kwargs):
        twin = _hand("click Update app", since=_ago(50), blocks=True, where="Service")
        live.write_text(json.dumps({"item": "97017", "phase": "done", "hands": [twin]}),
                        encoding="utf-8")
        return real(*args, **kwargs)
    monkeypatch.setattr(run_record, "reask_hands", hand_edit_then_reask)
    out = hands_check.check({"97017"}, today=TODAY)
    assert out["reasked"] == 0
    assert any(line.startswith("could not write AB#97017: click Update app")
               for line in out["lines"])
    assert "reasked" not in _entries(live)[0]
    assert "reasked" not in _entries(archived)[0]


@pytest.mark.skipif(os.name != "nt", reason="the 260 character limit is a Windows one")
def test_a_long_path_that_exists_is_found(tmp_path):
    deep = tmp_path
    while len(str(deep)) < 300:
        deep = deep / ("d" * 40)
    target = deep / "real.txt"
    os.makedirs("\\\\?\\" + str(deep), exist_ok=True)
    with open("\\\\?\\" + str(target), "w", encoding="utf-8") as handle:
        handle.write("deploy done")
    assert len(str(target)) > 260
    assert hands_check.run_check({"kind": "path_exists", "path": str(target),
                                  "expect": False})[0] == "fail"
    assert hands_check.run_check({"kind": "path_exists", "path": str(target)})[0] == "pass"
    assert hands_check.run_check({"kind": "file_contains", "path": str(target),
                                  "text": "deploy done", "expect": False})[0] == "fail"
    assert hands_check.run_check({"kind": "path_exists", "path": str(deep / "gone.txt"),
                                  "expect": False})[0] == "pass"


@pytest.mark.parametrize("raw, text", [
    ("Résumé sent to Zoë".encode("cp1252"), "Zoë"),
    (b"ok \xff\xfe broken", "ok"),
])
def test_text_that_is_not_utf8_is_an_error(tmp_path, raw, text):
    page = tmp_path / "page.txt"
    page.write_bytes(raw)
    for expect in (True, False):
        status, detail = hands_check.run_check({"kind": "file_contains",
                                                "path": str(page), "text": text,
                                                "expect": expect})
        assert status == "error" and "not UTF-8" in detail


def test_a_crlf_file_reads_as_lf(tmp_path):
    page = tmp_path / "page.txt"
    page.write_bytes(b"step one\r\nstep two\r\n")
    assert hands_check._probe({"kind": "file_contains", "path": str(page),
                               "text": "one\nstep"})[0] == "pass"
    assert hands_check.run_check({"kind": "file_contains", "path": str(page),
                                  "text": "step two"})[0] == "pass"


def test_a_utf8_sequence_cut_by_the_cap_is_trimmed_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(hands_check, "READ_CAP_BYTES", 10)
    page = tmp_path / "page.txt"
    page.write_bytes(b"MARK12345" + "é".encode("utf-8") + b"tail")
    assert hands_check._probe({"kind": "file_contains", "path": str(page),
                               "text": "MARK"})[0] == "pass"
    broken = tmp_path / "broken.txt"
    broken.write_bytes(b"MARK\xe9" + b"12345678")
    assert hands_check._probe({"kind": "file_contains", "path": str(broken),
                               "text": "MARK"})[0] == "error"


def test_a_nul_past_the_cap_is_not_held_against_the_part_read(tmp_path, monkeypatch):
    monkeypatch.setattr(hands_check, "READ_CAP_BYTES", 10)
    page = tmp_path / "page.txt"
    page.write_bytes(b"MARK" + b"a" * 6 + b"\x00")
    assert hands_check._probe({"kind": "file_contains", "path": str(page),
                               "text": "MARK"})[0] == "pass"
    inside = tmp_path / "inside.txt"
    inside.write_bytes(b"MARK\x00" + b"a" * 5 + b"b")
    assert hands_check._probe({"kind": "file_contains", "path": str(inside),
                               "text": "MARK"})[0] == "error"


@pytest.mark.parametrize("other", [TODAY + dt.timedelta(days=1), "2027-10-21",
                                   TODAY - dt.timedelta(days=1), "2026-09-01"])
def test_a_writing_pass_refuses_any_today_but_the_clocks_before_reading(tree, monkeypatch,
                                                                         other):
    path = _put("96200", [_hand("t", since=_ago(40), blocks=False)])
    before = path.read_bytes()

    def no_read():
        raise AssertionError("the store was read")
    monkeypatch.setattr(store, "all_records", no_read)
    with pytest.raises(ValueError) as caught:
        hands_check.check({"96200"}, today=other)
    assert "not the clock's date" in str(caught.value)
    assert path.read_bytes() == before


def test_a_back_dated_writing_pass_stamps_nothing(tree):
    path = _put("96203", [_hand("t", since="2026-08-15", blocks=False)])
    before = path.read_bytes()
    with pytest.raises(ValueError):
        hands_check.check({"96203"}, today="2026-09-01")
    assert path.read_bytes() == before
    out = hands_check.check({"96203"}, today=TODAY)
    assert out["lines"] == ["re-asked AB#96203: t, open 67 days"]
    assert _entries(path)[0]["reasked"] == TODAY.isoformat()


def test_a_dry_run_may_use_any_date(tree):
    _put("96201", [_hand("t", since=_ago(1), blocks=False)])
    out = hands_check.check({"96201"}, today=TODAY + dt.timedelta(days=13), write=False)
    assert out["lines"] == ["would have re-asked AB#96201: t, open 14 days"]
    out = hands_check.check({"96201"}, today=TODAY - dt.timedelta(days=5), write=False)
    assert out["lines"] == []


def test_the_command_refuses_another_today_and_exits_non_zero(tree, capsys):
    path = _put("96202", [_hand("t", since=_ago(40), blocks=False)])
    before = path.read_bytes()
    for other in ("2027-10-21", "2026-09-01"):
        assert hands_check.main(["check", "--keys", "96202", "--today", other]) == 2
        captured = capsys.readouterr()
        assert captured.out == "" and "not the clock's date" in captured.err
    assert hands_check.main(["check", "--keys", "96202", "--today", "soon"]) == 2
    assert path.read_bytes() == before


@pytest.mark.parametrize("key", ["AB#96100", "ab#96100", "#96100", " AB# 96100 "])
def test_a_work_item_prefix_is_taken_off_a_key(tree, key):
    _put("96100", [_hand("t", since=_ago(20))])
    out = hands_check.check([key], today=TODAY, write=False)
    assert out["lines"] == ["would have re-asked AB#96100: t, open 20 days"]
    assert out["unmatched"] == 0


def test_a_key_no_record_carries_is_reported_as_unmatched(tree):
    _put("96100", [_hand("t", since=_ago(1))])
    out = hands_check.check(["96100", "96100.0", "9610"], today=TODAY)
    assert out["lines"] == ["no record for 9610", "no record for 96100.0"]
    assert out["unmatched"] == 2 and out["errors"] == 0


# --- Issue 26: one row open in several records of the item. ---

def _install(there, since, precondition, **extra):
    """The checkswap install row as add_hands stores it: non-blocking, check normalised."""
    row = _hand("install checkswap", since=since, blocks=False,
                check=run_record.check_shape({"kind": "path_exists", "path": str(there)}),
                precondition=precondition)
    row.update(extra)
    return row


def _four_copies(item, there, **extra):
    stamps = ["20261202-175045-083071", "20261202-195712-066696",
              "20261202-220321-351553", "20261203-004011-332335"]
    return [_put(item, [_install(there, _ago(19 - n), "pulled to commit %d" % n, **extra)],
                 stamp=stamp) for n, stamp in enumerate(stamps)]


def test_one_row_open_in_four_records_clears_in_one_pass(tree, tmp_path):
    there = tmp_path / "checkswap.md"
    there.write_text("x", encoding="utf-8")
    paths = _four_copies("94007", there)
    out = hands_check.check({"94007"}, today=TODAY)
    assert out["lines"] == ["cleared AB#94007: install checkswap (in 4 records)"]
    assert out["cleared"] == 4 and out["errors"] == 0
    for path in paths:
        entry = _entries(path)[0]
        assert entry["done"] is True and entry["done_how"] == "check"
        assert entry["done_on"] == TODAY.isoformat()
    assert store.hands({"94007"}) == []


def test_a_dry_run_says_it_would_clear_every_copy_and_writes_nothing(tree, tmp_path):
    there = tmp_path / "checkswap.md"
    there.write_text("x", encoding="utf-8")
    paths = _four_copies("94007", there)
    before = [path.read_bytes() for path in paths]
    out = hands_check.check({"94007"}, today=TODAY, write=False)
    assert out["lines"] == ["would have cleared AB#94007: install checkswap (in 4 records)"]
    assert [path.read_bytes() for path in paths] == before


def test_copies_whose_check_fails_are_left_alone(tree, tmp_path):
    paths = _four_copies("94007", tmp_path / "missing.md")
    before = [path.read_bytes() for path in paths]
    out = hands_check.check({"94007"}, today=TODAY)
    assert len(out["lines"]) == 1
    assert out["lines"][0].startswith("could not check AB#94007: install checkswap "
                                      "(open in 4 records")
    assert [path.read_bytes() for path in paths] == before


def test_copies_that_are_not_one_row_are_never_probed_or_written(tree, tmp_path,
                                                                 monkeypatch):
    there = tmp_path / "checkswap.md"
    there.write_text("x", encoding="utf-8")
    first = _put("94007", [_install(there, _ago(9), None)], stamp="20261001-000000-000001")
    second = _put("94007", [_install(there, _ago(8), None, blocks=True)],
                  stamp="20261002-000000-000001")
    ran = []
    monkeypatch.setattr(hands_check, "run_check", lambda *a, **k: ran.append(a) or
                        ("pass", "ok"))
    before = (first.read_bytes(), second.read_bytes())
    out = hands_check.check({"94007"}, today=TODAY)
    assert ran == []
    assert out["lines"][0].startswith("could not check AB#94007: install checkswap "
                                      "(open in 2 records")
    assert (first.read_bytes(), second.read_bytes()) == before


def test_a_copy_added_while_the_pass_ran_stops_the_clear(tree, tmp_path, monkeypatch):
    there = tmp_path / "checkswap.md"
    there.write_text("x", encoding="utf-8")
    paths = _four_copies("94007", there)
    extra = _put("94007", [], stamp="20261204-000000-000001")
    real = hands_check.run_check

    def another_run_finishes_mid_pass(check, **kwargs):
        data = json.loads(extra.read_text(encoding="utf-8"))
        data["hands"] = [_install(there, _ago(1), "pulled to commit 9")]
        extra.write_text(json.dumps(data), encoding="utf-8")
        return real(check, **kwargs)
    monkeypatch.setattr(hands_check, "run_check", another_run_finishes_mid_pass)
    before = [path.read_bytes() for path in paths]
    out = hands_check.check({"94007"}, today=TODAY)
    assert out["lines"][0].startswith("could not write AB#94007: install checkswap")
    assert out["cleared"] == 0 and out["errors"] == 1
    assert [path.read_bytes() for path in paths] == before
    assert _entries(extra)[0]["done"] is False


def test_a_probe_error_on_copies_gets_its_own_line(tree, tmp_path, monkeypatch):
    paths = _four_copies("94007", tmp_path / "x.md")
    monkeypatch.setattr(hands_check, "run_check", lambda *a, **k: ("error", "boom"))
    before = [path.read_bytes() for path in paths]
    out = hands_check.check({"94007"}, today=TODAY)
    assert out["lines"] == ["could not check AB#94007: install checkswap (boom)"]
    assert [path.read_bytes() for path in paths] == before
