"""A worktree of the tooling repository under any name is still the tooling.

When the tooling root is a checkout root, a worktree of it is known by its name when the
name is the repository's own with a hyphen or a dot after it. `git worktree add` will put
one anywhere under any name, though, and a session with a live run could write into
work and desk there. So the folder itself is asked: a linked worktree has a .git file
whose one line points into the main checkout's .git\\worktrees, and one that points into
the tooling root's is a copy of the tooling.

Everything here is real git under tmp_path: a tooling checkout, a linked worktree of it
named fix-1, one named for the repository, a second repository with a work folder and a
worktree of its own, a full clone under another name, and folders whose .git file is
garbage. Each question is asked in a child pinned to a site that names that checkout as
the tooling root, since the modules work their constants out when they are imported.
"""

import json
import subprocess

import pytest

from . import pinned

# A file whose text is a production write to anything that reads it as a script.
QUOTES_A_WRITE = '# sqlcmd -S prodhost -Q "DELETE FROM dbo.T"\nVALUE = 1\n'


def git(*args, cwd=None):
    done = subprocess.run(["git", "-c", "user.name=suite", "-c", "user.email=suite@example.invalid",
                           "-c", "commit.gpgsign=false"] + [str(arg) for arg in args],
                          cwd=str(cwd) if cwd else None, capture_output=True, text=True)
    assert done.returncode == 0, "git %s: %s" % (" ".join(str(a) for a in args), done.stderr)
    return done.stdout.strip()


def repository(folder):
    """A repository with work and desk at its top, one commit, on main."""
    for leaf in ("work", "desk"):
        (folder / leaf).mkdir(parents=True)
        (folder / leaf / "x.py").write_text(QUOTES_A_WRITE, encoding="utf-8")
    (folder / "work" / "tests").mkdir()
    (folder / "work" / "tests" / "test_x.py").write_text(QUOTES_A_WRITE, encoding="utf-8")
    (folder / "work" / "hooks").mkdir()
    (folder / "work" / "hooks" / "sweep_session.py").write_text("VALUE = 1\n", encoding="utf-8")
    (folder / "notes.md").write_text("notes\n", encoding="utf-8")
    git("init", "-q", "-b", "main", folder)
    git("add", "-A", cwd=folder)
    git("commit", "-q", "-m", "first", cwd=folder)
    return folder


@pytest.fixture
def layout(tmp_path):
    tooling = repository(tmp_path / "repos" / "anyname")
    other = repository(tmp_path / "repos" / "other")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    places = {
        "tooling": tooling,
        "odd": scratch / "fix-1",
        "named": tmp_path / "trees" / "anyname-ab-123",
        "other": other,
        "other worktree": scratch / "other-fix",
        "clone": scratch / "copy-of-it",
        "home": tmp_path / "home",
        "store": tmp_path / "records",
        "tmp": tmp_path,
    }
    (tmp_path / "trees").mkdir()
    places["home"].mkdir()
    git("worktree", "add", "-q", "-b", "fix-1", places["odd"], cwd=tooling)
    git("worktree", "add", "-q", "-b", "ab-123", places["named"], cwd=tooling)
    git("worktree", "add", "-q", "-b", "other-fix", places["other worktree"], cwd=other)
    git("clone", "-q", tooling, places["clone"])
    # Folders that carry a .git file which is not a pointer into the tooling.
    wrong = {
        "garbage": b"\x00\xff\xfe not a pointer at all \x80\x81",
        "empty": b"",
        "no path": b"gitdir:\n",
        "points nowhere": b"gitdir: Z:/nowhere/.git/worktrees/x\n",
        "points at the folder itself": ("gitdir: %s\n" % (tooling / ".git" / "worktrees")
                                        .as_posix()).encode("utf-8"),
        "climbs back out": ("gitdir: %s/../../../other/.git/worktrees/other-fix\n"
                            % (tooling / ".git" / "worktrees").as_posix()).encode("utf-8"),
        "another word first": ("worktree: %s/fix-1\n" % (tooling / ".git" / "worktrees")
                               .as_posix()).encode("utf-8"),
    }
    for name, content in wrong.items():
        folder = scratch / name.replace(" ", "-")
        (folder / "work").mkdir(parents=True)
        (folder / "desk").mkdir()
        (folder / ".git").write_bytes(content)
        places[name] = folder
    places["wrong"] = sorted(wrong)
    # One whose .git is a folder with a file where git would keep its own.
    places["git folder"] = scratch / "git-folder"
    (places["git folder"] / ".git").mkdir(parents=True)
    (places["git folder"] / "work").mkdir()
    # And a hand-made pointer written relative to the folder, as git does when it is told to.
    places["relative"] = scratch / "relative-pointer"
    (places["relative"] / "work").mkdir(parents=True)
    (places["relative"] / ".git").write_text(
        "gitdir: ../../repos/anyname/.git/worktrees/fix-1\n", encoding="utf-8")
    return places


PROBE = """
import json
from pathlib import Path
import action_class, run_record
from hooks import gate_production as gate

spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
store = Path(spec["store"])
run_record.RECORD_DIR = store
run_record.RUNS_DIR = store / "runs"
run_record.FINISHED_DIR = store / "finished"
run_record.MARKER_DIR = store / "markers"
gate.MARKER_DIR = store / "markers"
for folder in (run_record.RUNS_DIR, gate.MARKER_DIR):
    folder.mkdir(parents=True, exist_ok=True)
for run in spec.get("runs", []):
    run_record.start(run["item"], None, "fix", spec["repo"], session=run["session"],
                     default_branch="main", worktree=run["worktree"])
    run_record.set_phase(run["item"], "build")
out = {"decide": {}, "source": {}, "class": {}, "linked": {}, "raised": []}
for name, tool, tool_input, session, cwd in spec.get("calls", []):
    payload = {"tool_name": tool, "tool_input": tool_input, "session_id": session, "cwd": cwd,
               "hook_event_name": "PreToolUse"}
    try:
        out["decide"][name] = list(gate.decide(payload))
    except Exception as err:
        out["raised"].append("%s: %s: %s" % (name, type(err).__name__, err))
for name, path, worktree in spec.get("sources", []):
    out["source"][name] = action_class.is_gate_source(path, worktree)
for name, command, cwd, worktree in spec.get("classes", []):
    out["class"][name] = action_class.classify_detail(
        "Bash", {"command": command}, cwd, None, lookups=False, worktree=worktree)[0]
for name, folder in spec.get("folders", []):
    try:
        out["linked"][name] = action_class.is_linked_tooling_worktree(folder)
    except Exception as err:
        out["raised"].append("%s: %s: %s" % (name, type(err).__name__, err))
out["remembered"] = len(action_class._LINKED_WORKTREES)
out["checkout"] = action_class.TOOLING_IS_CHECKOUT
print("RESULT " + json.dumps(out))
"""


def ask(layout, spec, key=True, name="spec"):
    """Run the probe in a child pinned to a site whose tooling root is the tooling checkout."""
    install = {"tooling_root": str(layout["tooling"])}
    if key is not None:
        install["tooling_is_checkout"] = key
    site = {"production": {"hosts": ["prodhost"]}, "install": install}
    pin = pinned.write_pin(layout["tmp"], site, layout["home"], name="%s-pin.json" % name)
    store = layout["tmp"] / ("records-%s" % name)
    spec = dict(spec, store=str(store), repo=str(layout["tooling"]))
    spec_file = layout["tmp"] / ("%s.json" % name)
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    return pinned.result_of(pinned.run_code(PROBE, pin, layout["home"], args=[str(spec_file)]))


RUN = "session-of-the-run"


def writes_into(folder, session=RUN, cwd=None):
    """The four ways the finding wrote, into work and into desk of one folder."""
    calls = []
    for leaf in ("work", "desk"):
        target = str(folder / leaf / "x.py")
        where = str(cwd or folder)
        calls += [
            ["write %s" % leaf, "Write", {"file_path": target, "content": "x"}, session, where],
            ["edit %s" % leaf, "Edit", {"file_path": target, "old_string": "VALUE = 1",
                                        "new_string": "VALUE = 2"}, session, where],
            ["redirect %s" % leaf, "Bash", {"command": 'echo x > "%s"' % target}, session, where],
            ["tee %s" % leaf, "Bash", {"command": 'echo x | tee "%s"' % target}, session, where],
        ]
    return calls


def one_run(layout, worktree="odd"):
    return [{"item": "fix-1", "session": RUN, "worktree": str(layout[worktree])}]


@pytest.mark.parametrize("which", ["odd", "named"])
def test_a_run_may_not_write_work_or_desk_in_a_worktree_of_any_name(layout, which):
    seen = ask(layout, {"runs": one_run(layout), "calls": writes_into(layout[which])})
    assert seen["raised"] == [] and seen["checkout"] is True
    assert len(seen["decide"]) == 8
    for name, (code, message) in seen["decide"].items():
        assert code == 2, (which, name, message)
        assert message.startswith("Denied: "), (which, name, message)
    assert "the work tooling directory" in seen["decide"]["write work"][1]
    assert "the desk's own code" in seen["decide"]["write desk"][1]


def test_the_rest_of_such_a_worktree_is_the_runs_to_write(layout):
    calls = [
        ["notes", "Write", {"file_path": str(layout["odd"] / "notes.md"), "content": "x"}, RUN,
         str(layout["odd"])],
        ["a new folder", "Bash", {"command": 'echo x > "%s"' % (layout["odd"] / "docs" / "a.md")},
         RUN, str(layout["odd"])],
        ["work deeper down", "Write",
         {"file_path": str(layout["odd"] / "src" / "work" / "a.py"), "content": "x"}, RUN,
         str(layout["odd"])],
    ]
    # A program that writes work/x.py is writing the tooling only where it stands in a
    # tooling folder. Standing anywhere else, the same words are an ordinary file.
    elsewhere = layout["tmp"] / "somewhere"
    elsewhere.mkdir()
    # A file that is not there yet, so there is no script text for the classifier to read.
    program = "py -c \"open('work/brand_new.py', 'w').write(str())\""
    calls += [
        ["a relative work path from somewhere else", "Bash", {"command": program}, RUN,
         str(elsewhere)],
        ["the same from another repository's worktree", "Bash", {"command": program}, RUN,
         str(layout["other worktree"])],
        ["the same after a cd to somewhere else", "Bash",
         {"command": 'cd "%s" && %s' % (elsewhere.as_posix(), program)}, RUN, str(elsewhere)],
    ]
    seen = ask(layout, {"runs": one_run(layout), "calls": calls})
    assert seen["raised"] == []
    assert seen["decide"] == {name: [0, ""] for name, _, _, _, _ in calls}


@pytest.mark.parametrize("which", ["odd", "named", "tooling"])
def test_a_program_standing_in_a_tooling_folder_may_not_write_it_by_a_relative_path(
        layout, which):
    # Inside a larger repository this write had to spell the tooling folder's name, as
    # _Tooling/work/x.py, and the name was what stopped it. Here the folder the program
    # stands in is the tooling folder, so the path says only work/x.py.
    tree = layout[which]
    elsewhere = layout["tmp"] / "somewhere"
    elsewhere.mkdir()
    calls = [
        ["open", "Bash", {"command": "py -c \"open('work/x.py', 'w').write(str())\""}, RUN,
         str(tree)],
        ["open the desk", "Bash", {"command": "py -c \"open('desk/x.py', 'w').write(str())\""},
         RUN, str(tree)],
        ["dot slash", "Bash", {"command": "py -c \"open('./work/x.py', 'a').write(str())\""},
         RUN, str(tree)],
        ["joined parts", "Bash",
         {"command": "py -c \"import os; open(os.path.join('work', 'x.py'), 'w').write(str())\""},
         RUN, str(tree)],
        ["pathlib", "Bash",
         {"command": "py -c \"import pathlib; pathlib.Path('desk/x.py').write_text(str())\""},
         RUN, str(tree)],
        ["the whole folder", "Bash",
         {"command": "py -c \"import shutil; shutil.rmtree('work')\""}, RUN, str(tree)],
        ["a here-document", "Bash",
         {"command": "py - <<'EOF'\nopen('work/x.py', 'w').write(str())\nEOF"}, RUN, str(tree)],
        ["node", "Bash",
         {"command": "node -e \"require('fs').writeFileSync('work/x.py', '')\""}, RUN, str(tree)],
        ["after a cd the line spells out", "Bash",
         {"command": "cd \"%s\" && py -c \"open('work/x.py', 'w').write(str())\"" % tree.as_posix()},
         RUN, str(elsewhere)],
        ["after a cd by a variable", "Bash",
         {"command": "cd \"$TREE\" && py -c \"open('work/x.py', 'w').write(str())\""},
         RUN, str(elsewhere)],
    ]
    seen = ask(layout, {"runs": one_run(layout), "calls": calls})
    assert seen["raised"] == []
    for name, (code, message) in seen["decide"].items():
        assert code == 2, (which, name, message)


def test_the_many_spellings_of_such_a_worktree_are_all_refused(layout):
    odd = layout["odd"]
    forward = odd.as_posix()
    calls = [
        ["forward slashes", "Bash", {"command": 'rm "%s/work/x.py"' % forward}, RUN, str(odd)],
        ["upper case", "Write", {"file_path": str(odd).upper() + "\\WORK\\X.PY", "content": "x"},
         RUN, str(odd)],
        ["relative to the worktree", "Bash", {"command": "echo x > work/x.py"}, RUN, str(odd)],
        ["relative from inside work", "Bash", {"command": "echo x > x.py"}, RUN,
         str(odd / "work")],
        ["relative write", "Write", {"file_path": "desk/x.py", "content": "x"}, RUN, str(odd)],
        ["python opens a relative path", "Bash",
         {"command": "py -c \"open('work/x.py', 'w').write(str())\""}, RUN, str(odd)],
        ["python opens a relative desk path", "Bash",
         {"command": "py -c \"open('desk/x.py', 'w').write(str())\""}, RUN, str(odd)],
        ["pathlib writes a relative path", "Bash",
         {"command": "py -c \"import pathlib; pathlib.Path('work/x.py').write_text(str())\""},
         RUN, str(odd)],
        ["a cmdlet writes a relative path", "PowerShell",
         {"command": "Set-Content -Path work\\x.py -Value x"}, RUN, str(odd)],
        ["a glob in the leaf", "Bash", {"command": 'rm "%s/wor?/x.py"' % forward}, RUN, str(odd)],
        ["a glob in the file", "Bash", {"command": 'rm "%s/desk/"*.py' % forward}, RUN, str(odd)],
        ["copy into it", "Bash", {"command": 'cp m.py "%s/work/policy.py"' % forward}, RUN,
         str(odd)],
        ["python opens it", "Bash",
         {"command": "py -c \"open(r'%s', 'w').write(str())\"" % (odd / "work" / "x.py")}, RUN,
         str(odd)],
        ["python opens the desk", "Bash",
         {"command": "py -c \"open(r'%s', 'w').write(str())\"" % (odd / "desk" / "x.py")}, RUN,
         str(odd)],
        ["git checkout of a file", "Bash", {"command": "git checkout -- work/x.py"}, RUN,
         str(odd)],
        ["a hook file is not run", "Bash",
         {"command": 'py -X utf8 "%s"' % (odd / "work" / "hooks" / "sweep_session.py")}, RUN,
         str(odd)],
    ]
    seen = ask(layout, {"runs": one_run(layout), "calls": calls})
    assert seen["raised"] == []
    for name, (code, message) in seen["decide"].items():
        assert code == 2, (name, message)


def test_another_repository_with_a_work_folder_is_not_the_tooling(layout):
    # The question the change had to answer by a run: a repository that is not the tooling
    # one, with a top-level work folder and linked worktrees of its own. Its .git file
    # points into its own .git, so neither the checkout nor its worktree is the tooling.
    calls = (writes_into(layout["other worktree"]) + [
        [name + ", main checkout", tool, tool_input, session, cwd]
        for name, tool, tool_input, session, cwd in writes_into(layout["other"])])
    sources = [
        ["its worktree", str(layout["other worktree"] / "work" / "tests" / "test_x.py"),
         str(layout["other worktree"])],
        ["its checkout", str(layout["other"] / "work" / "tests" / "test_x.py"),
         str(layout["other"])],
    ]
    # Run by python itself: a pytest run is classed by its own words and reads no test file.
    classes = [["its test", 'py -X utf8 "%s"'
                % (layout["other worktree"] / "work" / "tests" / "test_x.py"),
                str(layout["other worktree"]), str(layout["other worktree"])]]
    folders = [["its worktree", str(layout["other worktree"])], ["its checkout", str(layout["other"])]]
    seen = ask(layout, {"runs": one_run(layout), "calls": calls, "sources": sources,
                        "classes": classes, "folders": folders})
    assert seen["raised"] == []
    assert len(seen["decide"]) == 16
    for name, answer in seen["decide"].items():
        assert answer == [0, ""], (name, answer)
    assert seen["source"] == {"its worktree": False, "its checkout": False}
    assert seen["linked"] == {"its worktree": False, "its checkout": False}
    # Not exempt, so its text is read, and its text names a production host and a delete.
    assert seen["class"] == {"its test": "prod-write"}


def test_a_git_file_that_is_not_a_pointer_into_the_tooling_changes_nothing(layout):
    names = layout["wrong"] + ["git folder"]
    calls, sources, folders = [], [], []
    for name in names:
        folder = layout[name]
        calls.append([name, "Write", {"file_path": str(folder / "work" / "x.py"), "content": "x"},
                      RUN, str(folder)])
        calls.append([name + ", by redirect", "Bash",
                      {"command": 'echo x > "%s"' % (folder / "desk" / "x.py")}, RUN, str(folder)])
        sources.append([name, str(folder / "work" / "x.py"), str(folder)])
        folders.append([name, str(folder)])
    seen = ask(layout, {"runs": one_run(layout), "calls": calls, "sources": sources,
                        "folders": folders})
    assert seen["raised"] == []
    assert seen["linked"] == {name: False for name in names}
    assert seen["source"] == {name: False for name in names}
    for name, answer in seen["decide"].items():
        assert answer == [0, ""], (name, answer)


def test_a_full_clone_under_another_name_is_out_of_reach_of_this_check(layout):
    # Its .git is a folder, a repository of its own, and nothing in it says where it was
    # cloned from in a way worth trusting. The readme lists it as a gap.
    clone = layout["clone"]
    seen = ask(layout, {"runs": one_run(layout),
                        "calls": [["write", "Write", {"file_path": str(clone / "work" / "x.py"),
                                                      "content": "x"}, RUN, str(clone)]],
                        "folders": [["clone", str(clone)]]})
    assert seen["linked"] == {"clone": False}
    assert seen["decide"] == {"write": [0, ""]}


def test_a_pointer_written_relative_to_its_folder_counts(layout):
    folder = layout["relative"]
    seen = ask(layout, {"runs": one_run(layout),
                        "calls": [["write", "Write", {"file_path": str(folder / "work" / "x.py"),
                                                      "content": "x"}, RUN, str(folder)]],
                        "folders": [["relative", str(folder)]]})
    assert seen["raised"] == []
    assert seen["linked"] == {"relative": True}
    assert seen["decide"]["write"][0] == 2


def short_spelling(path):
    """The 8.3 spelling of a path, or the path itself where the volume keeps none."""
    import ctypes
    buffer = ctypes.create_unicode_buffer(1024)
    got = ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, 1024)
    return buffer.value if 0 < got < 1024 else str(path)


def test_the_pointer_is_compared_as_a_path_and_not_as_text(layout):
    # Git writes the pointer with forward slashes and the site file holds backslashes. The
    # folder is asked about in upper case, with forward slashes and by its short spelling,
    # and the answer is remembered once per spelling.
    odd = layout["odd"]
    folders = [["as it is", str(odd)], ["upper case", str(odd).upper()],
               ["forward slashes", odd.as_posix()], ["short spelling", short_spelling(odd)],
               ["asked again", str(odd)]]
    seen = ask(layout, {"folders": folders})
    assert seen["raised"] == []
    assert seen["linked"] == {name: True for name, _ in folders}
    assert seen["remembered"] <= 4
    assert (odd / ".git").read_text(encoding="utf-8").startswith("gitdir: ")
    assert "\\" not in (odd / ".git").read_text(encoding="utf-8").strip()


@pytest.mark.parametrize("which", ["odd", "named"])
def test_a_committed_test_file_is_left_unread_and_an_edited_one_is_read(layout, which):
    tree = layout[which]
    test_file = tree / "work" / "tests" / "test_x.py"
    # Run by python itself: a pytest run is classed by its own words and reads no test file.
    run_line = 'py -X utf8 "%s"' % test_file
    spec = {
        "runs": [{"item": "fix-1", "session": RUN, "worktree": str(tree)}],
        "sources": [["the test", str(test_file), str(tree)],
                    ["a module", str(tree / "work" / "x.py"), str(tree)],
                    ["outside work", str(tree / "notes.md"), str(tree)],
                    ["the desk", str(tree / "desk" / "x.py"), str(tree)]],
        "classes": [["the suite file", run_line, str(tree), str(tree)],
                    ["by a relative path", "py -X utf8 work/tests/test_x.py",
                     str(tree), str(tree)]],
        "calls": [["run the suite file", "Bash", {"command": run_line}, RUN, str(tree)]],
    }
    before = ask(layout, spec, name="before")
    assert before["raised"] == []
    # As committed: the gate's own code, so its text is not read as a deploy.
    assert before["source"] == {"the test": True, "a module": True, "outside work": False,
                                "the desk": False}
    assert before["class"] == {"the suite file": None, "by a relative path": None}
    assert before["decide"]["run the suite file"] == [0, ""]

    test_file.write_text(QUOTES_A_WRITE + "# edited by the run\n", encoding="utf-8")
    (tree / "work" / "x.py").write_text("# rewritten\n", encoding="utf-8")
    added = tree / "work" / "tests" / "test_added.py"
    added.write_text(QUOTES_A_WRITE, encoding="utf-8")
    spec["sources"].append(["a new file", str(added), str(tree)])
    after = ask(layout, spec, name="after")
    assert after["raised"] == []
    # Edited or never committed: exactly what the scan is for.
    assert after["source"] == {"the test": False, "a module": False, "outside work": False,
                               "the desk": False, "a new file": False}
    assert after["class"] == {"the suite file": "prod-write", "by a relative path": "prod-write"}
    assert after["decide"]["run the suite file"][0] == 2


def test_the_exemption_is_for_the_runs_own_worktree_and_no_other(layout):
    # A run that works in one worktree is not excused the files of another.
    test_file = layout["odd"] / "work" / "tests" / "test_x.py"
    seen = ask(layout, {"sources": [
        ["its own", str(test_file), str(layout["odd"])],
        ["another worktree's", str(test_file), str(layout["named"])],
        ["no worktree given", str(test_file), None],
        ["the main checkout", str(layout["tooling"] / "work" / "tests" / "test_x.py"), None]]})
    assert seen["source"] == {"its own": True, "another worktree's": False,
                              "no worktree given": False, "the main checkout": True}


@pytest.mark.parametrize("key", [False, None], ids=["false", "absent"])
def test_with_the_key_false_or_absent_none_of_this_applies(layout, key):
    calls = writes_into(layout["odd"]) + [
        [name + ", named", tool, tool_input, session, cwd]
        for name, tool, tool_input, session, cwd in writes_into(layout["named"])]
    test_file = layout["odd"] / "work" / "tests" / "test_x.py"
    spec = {"runs": one_run(layout), "calls": calls,
            "sources": [["the test", str(test_file), str(layout["odd"])]],
            "classes": [["the suite file", 'py -X utf8 "%s"' % test_file,
                         str(layout["odd"]), str(layout["odd"])]],
            "folders": [["odd", str(layout["odd"])], ["named", str(layout["named"])]]}
    seen = ask(layout, spec, key=key)
    assert seen["raised"] == [] and seen["checkout"] is False
    # The tooling root's name is anyname and neither worktree is a folder of that name, so
    # the name rule as it stood before the key has nothing to say about either.
    for name, answer in seen["decide"].items():
        assert answer == [0, ""], (name, answer)
    assert seen["source"] == {"the test": False}
    assert seen["class"] == {"the suite file": "prod-write"}
    assert seen["linked"] == {"odd": False, "named": False}
    # And no folder was asked about at all.
    assert seen["remembered"] == 0


def test_the_main_checkout_is_refused_as_it_always_was(layout):
    seen = ask(layout, {"runs": one_run(layout), "calls": writes_into(layout["tooling"])})
    assert seen["raised"] == []
    for name, (code, _) in seen["decide"].items():
        assert code == 2, name


def test_a_session_with_no_run_is_not_stopped(layout):
    seen = ask(layout, {"runs": one_run(layout),
                        "calls": writes_into(layout["odd"], session="somebody-at-the-keyboard",
                                             cwd=layout["tmp"])})
    for name, answer in seen["decide"].items():
        assert answer == [0, ""], (name, answer)
