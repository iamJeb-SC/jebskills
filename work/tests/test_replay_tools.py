"""The corpus builder and the replay, against made-up transcripts and a made-up home.

Neither tool is pointed at the real transcripts here. The corpus builder is given a
projects folder under tmp_path, and the replay's children are pinned to a home under
tmp_path, with catalog lookups answered by a stand-in so no script is started.
"""

import json
from pathlib import Path

import pytest

from tools import corpus_from_transcripts as corpus
from tools import replay

WORK = Path(__file__).resolve().parent.parent
FIXTURE = json.loads((Path(__file__).resolve().parent / "site_fixture.json").read_text(
    encoding="utf-8"))


def line(tool, command, cwd=None, at="2026-11-30T10:00:00.000Z", session="s1"):
    row = {"type": "assistant", "sessionId": session, "timestamp": at,
           "message": {"content": [{"type": "text", "text": "running it"},
                                   {"type": "tool_use", "name": tool,
                                    "input": {"command": command, "description": "x"}}]}}
    if cwd is not None:
        row["cwd"] = cwd
    return json.dumps(row)


@pytest.fixture
def projects(tmp_path):
    root = tmp_path / "projects"
    first = root / "C--repo" / "one.jsonl"
    first.parent.mkdir(parents=True)
    first.write_text("\n".join([
        line("Bash", "git status", "C:\\repo", at="2026-11-30T10:00:00.000Z"),
        line("Bash", "git status", "C:\\repo", at="2026-11-30T11:00:00.000Z"),
        line("Bash", "git status", "C:\\other", at="2026-11-30T09:00:00.000Z"),
        line("PowerShell", "Get-ChildItem", "C:\\repo", at="2026-11-30T12:00:00.000Z"),
        line("Read", "not a shell call", "C:\\repo", at="2026-11-30T13:00:00.000Z"),
        # No working directory of its own, so it takes the last one its transcript gave.
        line("Bash", "ls", None, at="2026-11-30T14:00:00.000Z"),
        "this line is not json and holds \"tool_use\"",
        json.dumps({"type": "user", "message": {"content": "tool_use is only a word here"}}),
        line("Bash", "   ", "C:\\repo"),
    ]) + "\n", encoding="utf-8")
    second = root / "C--repo" / "session" / "subagents" / "two.jsonl"
    second.parent.mkdir(parents=True)
    second.write_text(line("Bash", "py -m pytest", "C:\\repo\\work",
                           at="2026-12-01T08:00:00.000Z", session="s2") + "\n",
                      encoding="utf-8")
    return root


def read_lines(path):
    return [json.loads(text) for text in Path(path).read_text(encoding="utf-8").splitlines()]


def test_the_corpus_holds_each_distinct_shell_call_once_newest_first(projects, tmp_path, capsys):
    out = tmp_path / "out" / "corpus.jsonl"
    assert corpus.main([str(out), "--projects", str(projects)]) == 0
    rows = read_lines(out)
    assert [(r["tool"], r["command"], r["cwd"]) for r in rows] == [
        ("Bash", "py -m pytest", "C:\\repo\\work"),
        ("Bash", "ls", "C:\\repo"),
        ("PowerShell", "Get-ChildItem", "C:\\repo"),
        ("Bash", "git status", "C:\\repo"),
        ("Bash", "git status", "C:\\other"),
    ]
    assert rows[3]["at"] == "2026-11-30T11:00:00.000Z"
    assert rows[0]["session"] == "s2"
    assert "wrote 5 distinct call(s) from 2 transcript(s)" in capsys.readouterr().out


def test_the_corpus_is_capped_at_the_most_recent_calls(projects, tmp_path):
    out = tmp_path / "corpus.jsonl"
    assert corpus.main([str(out), "--projects", str(projects), "--limit", "2"]) == 0
    assert [r["command"] for r in read_lines(out)] == ["py -m pytest", "ls"]


def test_the_default_cap_is_five_thousand():
    assert corpus.LIMIT == 5000


@pytest.mark.parametrize("marker", ["folder", "file"])
def test_the_corpus_is_refused_inside_a_git_checkout(projects, tmp_path, capsys, marker):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    if marker == "folder":
        (checkout / ".git").mkdir()
    else:
        # A worktree carries a .git file and not a folder.
        (checkout / ".git").write_text("gitdir: elsewhere", encoding="utf-8")
    out = checkout / "deep" / "down" / "corpus.jsonl"
    assert corpus.main([str(out), "--projects", str(projects)]) == 2
    assert not out.exists() and not out.parent.exists()
    said = capsys.readouterr().err
    assert "refusing to write the corpus" in said and str(checkout) in said


def test_the_corpus_is_refused_inside_this_repository(projects, capsys):
    out = WORK / "tools" / "corpus-that-must-not-be-written.jsonl"
    assert corpus.main([str(out), "--projects", str(projects)]) == 2
    assert not out.exists()


def test_a_missing_transcripts_folder_is_said_and_not_an_empty_corpus(tmp_path, capsys):
    out = tmp_path / "corpus.jsonl"
    assert corpus.main([str(out), "--projects", str(tmp_path / "nowhere")]) == 2
    assert not out.exists()
    assert "there is no transcripts folder" in capsys.readouterr().err


# compare, on rows written by hand.

def row(klass, none=(0, ""), run=(0, ""), desk=(0, "")):
    return {"class": klass, "none": list(none), "run": list(run), "desk": list(desk)}


def test_compare_sorts_a_change_into_tighter_looser_class_or_message():
    calls = [{"tool": "Bash", "command": "c%d" % i, "cwd": "C:\\x"} for i in range(6)]
    old = {0: row(None), 1: row("prod-write", run=(2, "Denied: a")),
           2: row("grant", run=(2, "Denied: old words")), 3: row(None), 4: row("grant"),
           5: row(None)}
    new = {0: row(None, run=(2, "Denied: b")), 1: row(None),
           2: row("grant", run=(2, "Denied: new words")), 3: row(None), 4: row("azure-mutate")}
    found = replay.compare(calls, old, new)
    assert [(f["i"], f["context"]) for f in found["tighter"]] == [(0, "run")]
    assert [(f["i"], f["context"]) for f in found["looser"]] == [(1, "run")]
    assert [(f["i"], f["old"], f["new"]) for f in found["class"]] == [
        (1, "prod-write", None), (4, "grant", "azure-mutate")]
    assert [(f["i"], f["context"]) for f in found["message"]] == [(2, "run")]
    assert [f["i"] for f in found["missing"]] == [5]


def test_an_answer_that_became_an_error_counts_as_tighter():
    calls = [{"tool": "Bash", "command": "c", "cwd": "C:\\x"}]
    found = replay.compare(calls, {0: row(None)}, {0: row(None, none=("error", "boom"))})
    assert [f["context"] for f in found["tighter"]] == ["none"]
    assert found["looser"] == []


def test_the_report_is_refused_inside_a_git_checkout(tmp_path, capsys):
    corpus_file = tmp_path / "corpus.jsonl"
    corpus_file.write_text(json.dumps({"tool": "Bash", "command": "ls", "cwd": "C:\\x"}) + "\n",
                           encoding="utf-8")
    report = WORK / "tools" / "report-that-must-not-be-written.json"
    assert replay.main([str(corpus_file), "--old", str(WORK), "--new", str(WORK),
                        "--report", str(report)]) == 2
    assert not report.exists()
    assert "refusing to write the report" in capsys.readouterr().err


def test_a_tree_is_found_from_the_checkout_or_from_its_work_folder(tmp_path):
    assert replay.work_folder(WORK) == WORK
    assert replay.work_folder(WORK.parent) == WORK
    with pytest.raises(SystemExit):
        replay.work_folder(tmp_path)


# The whole replay, on a handful of commands, this tree against itself.

COMMANDS = [
    ("Bash", "git status"),
    ("Bash", 'sqlcmd -S prddb09 -Q "DELETE FROM dbo.T"'),
    ("Bash", "az group delete -n rg"),
    ("Bash", "git push origin master"),
    ("PowerShell", "Get-ChildItem"),
]


@pytest.fixture
def replay_inputs(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    cwd = tmp_path / "somewhere"
    cwd.mkdir()
    corpus_file = tmp_path / "corpus.jsonl"
    corpus_file.write_text("".join(
        json.dumps({"tool": tool, "command": command, "cwd": str(cwd)}) + "\n"
        for tool, command in COMMANDS), encoding="utf-8")
    pin = tmp_path / "company-pin.json"
    pin.write_text(json.dumps({"home": str(home), "site": FIXTURE["site"]}), encoding="utf-8")
    return corpus_file, pin, home


def test_a_tree_replayed_against_itself_changes_nothing(replay_inputs, tmp_path, capsys):
    corpus_file, pin, home = replay_inputs
    report = tmp_path / "report.json"
    code = replay.main([str(corpus_file), "--old", str(WORK), "--new", str(WORK),
                        "--old-pin", str(pin), "--new-pin", str(pin), "--jobs", "2",
                        "--lookups", "unmeasured", "--report", str(report)])
    said = capsys.readouterr().out
    assert code == 0, said
    assert "5 command(s) replayed" in said
    assert "decisions tighter: 0" in said and "decisions looser:  0" in said
    assert "classes changed:   0" in said
    # The comparison had something to compare: classes were given and the run was denied.
    assert "prod-write 1" in said and "azure-mutate 1" in said
    assert "default-branch-push 1" in said
    assert "run session 3" in said and "none session 0" in said
    found = json.loads(report.read_text(encoding="utf-8"))["found"]
    assert found == {"tighter": [], "looser": [], "class": [], "message": [], "missing": []}
    # Nothing was written under the pinned home: every store the children used was temporary.
    assert list(home.iterdir()) == []


def test_the_same_tree_as_a_hobby_install_loses_the_host_class_and_nothing_else(
        replay_inputs, capsys):
    corpus_file, pin, home = replay_inputs
    code = replay.main([str(corpus_file), "--old", str(WORK), "--new", str(WORK),
                        "--old-pin", str(pin), "--new-pin", "hobby", "--home", str(home),
                        "--jobs", "1", "--lookups", "unmeasured"])
    said = capsys.readouterr().out
    assert code == 1, said
    assert "classes changed:   1" in said
    assert "CLASS prod-write -> None, command 1" in said
    assert "decisions tighter: 0" in said and "decisions looser:  1" in said
    assert "LOOSER in the run session, command 1" in said
    assert "siteconfig pinned to home %s with an empty site" % home in said
    assert list(home.iterdir()) == []
