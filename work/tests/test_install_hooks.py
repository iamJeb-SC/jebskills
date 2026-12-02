"""The installer, run against a home folder under tmp_path and never the real one.

Every test passes --home, which is the only way the installer is allowed to run from a
test at all, and the suite's own pin is checked to be back in place afterwards.
"""

import json
import os
import sys
from pathlib import Path

import pytest

import siteconfig
from install import install_hooks

FIXTURE = json.loads((Path(__file__).resolve().parent / "site_fixture.json").read_text(
    encoding="utf-8"))

# The WANTED list of the installer as it stood before it read anything from site config,
# written out a second time: event, matcher, script, and the timeout its entry carried.
BASELINE = [
    ("PreToolUse", "Bash|PowerShell|Write|Edit|NotebookEdit|mcp__.*", "gate_production.py", 45),
    ("UserPromptSubmit", None, "gate_prompt.py", None),
    ("UserPromptSubmit", None, "usage_guard.py", None),
    ("PostToolUse", None, "usage_guard.py", None),
    ("Stop", None, "gate_stop.py", None),
    ("Stop", None, "notify_finished.py", None),
    ("SessionEnd", None, "sweep_session.py", None),
]
MODULES = ["siteconfig.py", "action_class.py", "run_record.py", "policy.py", "readers.py",
           "preprod_store.py"]
HOOK_FILES = ["__init__.py", "gate_production.py", "gate_prompt.py", "gate_stop.py",
              "sweep_session.py", "usage_state.py", "usage_guard.py", "notify_finished.py",
              "show_toast.ps1"]
TOOLING_ROOT = Path(install_hooks.__file__).resolve().parent.parent.parent
# Whether the folder this suite stands in is the root of a git checkout. True in a clone and
# false in a copy exported to a plain folder, and the installer has to say whichever it is.
IS_CHECKOUT = (TOOLING_ROOT / ".git").exists()


@pytest.fixture(autouse=True)
def the_suite_pin_survives():
    before = (siteconfig.home(), siteconfig.load())
    yield
    assert (siteconfig.home(), siteconfig.load()) == before


@pytest.fixture(autouse=True)
def no_claude_on_the_path(monkeypatch):
    """The installer asks the shell where the session program is, and what the shell says
    depends on the machine. Here it finds none, so no install records one unless the test
    puts one there. Returns a function that sets what the shell finds."""
    found = {"path": None}
    monkeypatch.setattr(install_hooks, "_claude_on_path", lambda: found["path"])

    def find(path):
        found["path"] = None if path is None else str(path)
    return find


@pytest.fixture
def home(tmp_path):
    path = tmp_path / "home"
    path.mkdir()
    return path


@pytest.fixture
def launcher(tmp_path, monkeypatch):
    """A py launcher where the installer looks for one, so the command does not depend on
    what this machine has installed."""
    local = tmp_path / "local"
    path = local / "Programs" / "Python" / "Launcher" / "py.exe"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    return path


def site_folder(tmp_path, site=None, name="site"):
    folder = tmp_path / name
    folder.mkdir()
    content = FIXTURE["site"] if site is None else site
    (folder / "site.json").write_text(
        content if isinstance(content, str) else json.dumps(content, indent=2), encoding="utf-8")
    return folder


def install(home, folder=None):
    argv = ["--home", str(home)]
    if folder is not None:
        argv += ["--site", str(folder)]
    return install_hooks.main(argv)


def profile(home):
    return home / ".claude"


def installed(home):
    return profile(home) / "hooks" / "work"


def settings_of(home):
    return json.loads((profile(home) / "settings.json").read_text(encoding="utf-8"))


def site_of(home):
    return json.loads((installed(home) / "site.json").read_text(encoding="utf-8"))


def entries_of(home):
    """(event, matcher, script, timeout) for every hook entry the settings file carries."""
    found = []
    for event, blocks in settings_of(home)["hooks"].items():
        for block in blocks:
            for hook in block["hooks"]:
                parts = hook["command"].split('"')
                # Another tool's hook may quote no path at all, and is named by its command.
                script = Path(parts[-2]).name if len(parts) >= 3 else hook["command"]
                found.append((event, block.get("matcher"), script, hook.get("timeout")))
    return found


def test_an_install_with_the_fixture_site_writes_the_seven_baseline_entries(
        home, tmp_path, launcher, capsys):
    assert install(home, site_folder(tmp_path)) == 0
    assert entries_of(home) == BASELINE
    hooks = settings_of(home)["hooks"]
    assert list(hooks) == ["PreToolUse", "UserPromptSubmit", "PostToolUse", "Stop", "SessionEnd"]
    for event, blocks in hooks.items():
        for block in blocks:
            assert set(block) <= {"matcher", "hooks"}
            (hook,) = block["hooks"]
            assert hook["type"] == "command"
            script = Path(hook["command"].split('"')[-2])
            assert hook["command"] == '"%s" -X utf8 "%s"' % (launcher.as_posix(), script)
            assert script.parent == installed(home) / "hooks"
            assert script.is_file()
    assert "site: tracker ado, 4 production host(s)" in capsys.readouterr().out


def test_the_modules_and_the_hooks_are_copied_siteconfig_among_them(home, tmp_path):
    install(home, site_folder(tmp_path))
    for name in MODULES:
        assert (installed(home) / name).is_file(), name
    for name in HOOK_FILES:
        assert (installed(home) / "hooks" / name).is_file(), name
    source = Path(install_hooks.__file__).resolve().parent.parent / "siteconfig.py"
    assert (installed(home) / "siteconfig.py").read_bytes() == source.read_bytes()


def test_the_site_file_is_the_sites_content_plus_what_the_installer_found(
        home, tmp_path, launcher):
    install(home, site_folder(tmp_path))
    written = site_of(home)
    wanted = json.loads(json.dumps(FIXTURE["site"]))
    wanted["install"] = {"tooling_root": str(TOOLING_ROOT), "tooling_is_checkout": IS_CHECKOUT,
                         "python": launcher.as_posix()}
    assert written == wanted
    assert (TOOLING_ROOT / "work" / "install" / "install_hooks.py").is_file()
    # And siteconfig reads it back as the site it is.
    earlier = siteconfig.pin(home=home)
    try:
        assert siteconfig.load() == wanted
        assert siteconfig.get("tracker.kind") == "ado"
    finally:
        siteconfig.pin(**earlier)


def test_a_key_the_site_adds_of_its_own_is_carried_into_the_site_file(home, tmp_path):
    site = {"production": {"hosts": ["prodhost"], "preprod_databases": {"prodhost": "main"}},
            "house": {"rules": ["a", 1]}}
    install(home, site_folder(tmp_path, site))
    written = site_of(home)
    assert written["production"] == site["production"]
    assert written["house"] == site["house"]
    assert set(written) == {"production", "house", "install"}


def test_the_rest_of_the_site_folder_is_copied_and_the_additions_notes_are_not(home, tmp_path):
    folder = site_folder(tmp_path)
    (folder / "house.md").write_text("house rules", encoding="utf-8")
    (folder / "reference").mkdir()
    (folder / "reference" / "deploys.md").write_text("how", encoding="utf-8")
    (folder / "agents" / "deep").mkdir(parents=True)
    (folder / "agents" / "deep" / "falsifier.md").write_text("agent", encoding="utf-8")
    (folder / "site.work.additions.json").write_text("{}", encoding="utf-8")
    (folder / "site.desk.additions.json").write_text("{}", encoding="utf-8")
    install(home, folder)
    site_dir = installed(home) / "site"
    copied = sorted(str(path.relative_to(site_dir)).replace("\\", "/")
                    for path in site_dir.rglob("*") if path.is_file())
    assert copied == ["agents/deep/falsifier.md", "house.md", "reference/deploys.md"]
    assert (site_dir / "house.md").read_text(encoding="utf-8") == "house rules"


def test_with_no_site_the_file_holds_the_install_section_alone(home, launcher, capsys):
    assert install(home) == 0
    assert site_of(home) == {"install": {"tooling_root": str(TOOLING_ROOT),
                                         "tooling_is_checkout": IS_CHECKOUT,
                                         "python": launcher.as_posix()}}
    assert entries_of(home) == BASELINE
    assert not (installed(home) / "site").exists()
    out = capsys.readouterr().out
    assert "holding the install section only" in out
    assert "site: tracker none, 0 production host(s)" in out
    earlier = siteconfig.pin(home=home)
    try:
        site = siteconfig.load()
        assert site["tracker"] == siteconfig.DEFAULTS["tracker"]
        assert site["production"] == siteconfig.DEFAULTS["production"]
        assert site["install"]["tooling_root"] == str(TOOLING_ROOT)
    finally:
        siteconfig.pin(**earlier)


def test_an_install_on_top_of_a_hobby_install_needs_no_site_either(home):
    install(home)
    assert install(home) == 0
    assert entries_of(home) == BASELINE


def test_a_site_file_already_there_is_backed_up_before_it_is_replaced(home, tmp_path):
    install(home)
    first = (installed(home) / "site.json").read_text(encoding="utf-8")
    install(home, site_folder(tmp_path))
    backups = sorted(installed(home).glob("site.json.bak-*"))
    assert backups, list(installed(home).iterdir())
    assert backups[-1].read_text(encoding="utf-8") == first
    assert site_of(home)["tracker"]["kind"] == "ado"


def test_no_site_refuses_to_replace_a_site_that_names_production(home, tmp_path):
    install(home, site_folder(tmp_path))
    settings = (profile(home) / "settings.json").read_text(encoding="utf-8")
    site = (installed(home) / "site.json").read_text(encoding="utf-8")
    marker = installed(home) / "action_class.py"
    marker.write_text("# the copy that was there", encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        install(home)
    assert "--site" in str(stopped.value) and "Nothing was changed" in str(stopped.value)
    assert (profile(home) / "settings.json").read_text(encoding="utf-8") == settings
    assert (installed(home) / "site.json").read_text(encoding="utf-8") == site
    assert marker.read_text(encoding="utf-8") == "# the copy that was there"


def test_no_site_refuses_to_replace_a_site_file_it_cannot_read(home):
    path = installed(home) / "site.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"production": {"hosts": ["prodhost"', encoding="utf-8")
    with pytest.raises(SystemExit):
        install(home)
    assert path.read_text(encoding="utf-8") == '{"production": {"hosts": ["prodhost"'
    assert not (profile(home) / "settings.json").exists()


@pytest.mark.parametrize("content,said", [
    ("{", "could not be read as JSON"),
    ("[]", "must hold a JSON object"),
    ({"production": {"hosts": "prodhost"}}, "the site cannot be installed"),
    ({"tracker": {"kind": 5}}, "the site cannot be installed"),
], ids=["not json", "a list", "hosts a string", "kind a number"])
def test_a_site_that_cannot_be_installed_stops_before_anything_is_written(
        home, tmp_path, content, said):
    with pytest.raises(SystemExit) as stopped:
        install(home, site_folder(tmp_path, content))
    assert said in str(stopped.value)
    assert not profile(home).exists()


@pytest.mark.parametrize("text", ["{", "[]"], ids=["not json", "a list"])
def test_a_settings_file_that_does_not_parse_stops_the_install_before_any_write(
        home, tmp_path, text):
    profile(home).mkdir()
    (profile(home) / "settings.json").write_text(text, encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        install(home, site_folder(tmp_path))
    assert "nothing was installed" in str(stopped.value)
    assert [path.name for path in profile(home).iterdir()] == ["settings.json"]
    assert (profile(home) / "settings.json").read_text(encoding="utf-8") == text


def test_a_site_folder_with_no_site_file_or_that_is_not_a_folder_is_refused(home, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SystemExit) as stopped:
        install(home, empty)
    assert "there is no site.json" in str(stopped.value)
    with pytest.raises(SystemExit):
        install(home, tmp_path / "never-made")
    assert not profile(home).exists()


def test_an_existing_settings_file_keeps_everything_else_it_held(home, tmp_path):
    profile(home).mkdir()
    before = {
        "model": "x", "statusLine": {"type": "command", "command": "py status.py"},
        "note": "caf\u00e9 \u2014 na\u00efve",
        "hooks": {
            "SessionEnd": [{"hooks": [{"type": "command",
                                       "command": 'py "D:/journal/session_end.py"'}]}],
            "PreToolUse": [{"matcher": "Bash",
                            "hooks": [{"type": "command", "command": "sh -c 'test -f x'"}]}],
        },
    }
    path = profile(home) / "settings.json"
    path.write_text(json.dumps(before, indent=2, ensure_ascii=False), encoding="utf-8")
    install(home, site_folder(tmp_path))
    after = settings_of(home)
    assert {key: after[key] for key in ("model", "statusLine", "note")} == {
        key: before[key] for key in ("model", "statusLine", "note")}
    assert "caf\u00e9 \u2014 na\u00efve" in path.read_text(encoding="utf-8")
    assert after["hooks"]["SessionEnd"][0] == before["hooks"]["SessionEnd"][0]
    assert after["hooks"]["PreToolUse"][0] == before["hooks"]["PreToolUse"][0]
    scripts = [entry[2] for entry in entries_of(home)]
    assert sorted(scripts) == sorted([row[2] for row in BASELINE]
                                     + ["session_end.py", "sh -c 'test -f x'"])
    backups = list(profile(home).glob("settings.json.bak-*"))
    assert len(backups) == 1
    assert json.loads(backups[0].read_text(encoding="utf-8")) == before


def test_a_second_install_adds_nothing_and_repoints_an_entry_that_strayed(home, tmp_path):
    folder = site_folder(tmp_path)
    install(home, folder)
    settings = settings_of(home)
    strayed = settings["hooks"]["Stop"][0]["hooks"][0]
    good = strayed["command"]
    strayed["command"] = '"py" -X utf8 "D:/checkout/work/hooks/gate_stop.py"'
    settings["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"] = 5
    (profile(home) / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    install(home, folder)
    assert entries_of(home) == BASELINE
    assert settings_of(home)["hooks"]["Stop"][0]["hooks"][0]["command"] == good


def test_the_python_is_the_launcher_when_there_is_one_and_this_interpreter_when_not(
        tmp_path, monkeypatch, launcher):
    assert install_hooks.python_command() == launcher.as_posix()
    launcher.unlink()
    assert install_hooks.python_command() == Path(sys.executable).as_posix()
    monkeypatch.delenv("LOCALAPPDATA")
    assert install_hooks.python_command() == Path(sys.executable).as_posix()


def test_the_installer_refuses_the_real_home_from_a_test():
    with pytest.raises(SystemExit) as stopped:
        install_hooks.main([])
    assert "--home" in str(stopped.value)


def test_the_tooling_root_is_the_folder_that_holds_desk_and_work():
    assert install_hooks.TOOLING_ROOT == TOOLING_ROOT
    assert install_hooks.SOURCE == TOOLING_ROOT / "work"
    assert (install_hooks.SOURCE / "action_class.py").is_file()


@pytest.mark.parametrize("marker,wanted", [("a .git folder", True), ("a .git file", True),
                                           ("no .git at all", False)])
def test_the_installer_records_whether_the_tooling_root_is_a_checkout_root(
        home, tmp_path, monkeypatch, marker, wanted):
    # A clone has a .git folder at its root and a worktree has a .git file. A tooling
    # folder one level inside a larger repository has neither.
    root = tmp_path / "repos" / "skills"
    root.mkdir(parents=True)
    if marker == "a .git folder":
        (root / ".git").mkdir()
    elif marker == "a .git file":
        (root / ".git").write_text("gitdir: elsewhere", encoding="utf-8")
    monkeypatch.setattr(install_hooks, "TOOLING_ROOT", root)
    install(home)
    section = site_of(home)["install"]
    assert section["tooling_root"] == str(root)
    assert section["tooling_is_checkout"] is wanted
    # A site folder that says otherwise does not win: the installer found it out itself.
    folder = site_folder(tmp_path, {"install": {"tooling_is_checkout": not wanted,
                                                "tooling_root": "D:/somewhere/else"}})
    install(home, folder)
    assert site_of(home)["install"]["tooling_is_checkout"] is wanted
    assert site_of(home)["install"]["tooling_root"] == str(root)


def test_nothing_in_the_installer_is_worked_out_before_the_home_is_known(home):
    # The paths are asked of siteconfig when they are needed, so the same module installs
    # into whichever home it is pointed at.
    earlier = siteconfig.pin(home=home)
    try:
        assert install_hooks.installed() == installed(home)
        assert install_hooks.entry(None, "gate_stop.py")["hooks"][0]["command"].endswith(
            '"%s"' % (installed(home) / "hooks" / "gate_stop.py"))
    finally:
        siteconfig.pin(**earlier)


def snapshot(folder):
    """Every file under a folder with its bytes, and every folder, to compare before and after."""
    found = {}
    for path in sorted(Path(folder).rglob("*")):
        name = path.relative_to(folder).as_posix()
        found[name] = "folder" if path.is_dir() else path.read_bytes()
    return found


def staged_files(folder):
    return sorted(path.name for path in Path(folder).rglob("*.tmp"))


# --- the program a session runs as, recorded only when it is not in the standard place ------

def standard_program(home):
    path = home / ".local" / "bin" / "claude.exe"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    return path


def program_elsewhere(tmp_path, name="claude.exe"):
    path = tmp_path / "tools" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def test_the_program_is_recorded_when_the_standard_one_is_missing_and_the_shell_finds_another(
        home, tmp_path, no_claude_on_the_path):
    elsewhere = program_elsewhere(tmp_path)
    no_claude_on_the_path(elsewhere)
    install(home)
    assert site_of(home)["install"]["claude_image"] == str(elsewhere)
    # The gate, reading that file, takes the recorded program for the session's.
    import run_record
    earlier = siteconfig.pin(home=home)
    try:
        assert siteconfig.get("install.claude_image") == str(elsewhere)
        assert run_record._claude_image() == elsewhere
    finally:
        siteconfig.pin(**earlier)


def test_nothing_is_recorded_in_every_other_case(home, tmp_path, no_claude_on_the_path):
    earlier = siteconfig.pin(home=home)
    try:
        # Nothing called claude is found.
        assert install_hooks.claude_image_elsewhere() is None
        # What is found is a script, or has no suffix, or is not there at all.
        for name in ("claude.cmd", "claude.ps1", "claude"):
            no_claude_on_the_path(program_elsewhere(tmp_path, name))
            assert install_hooks.claude_image_elsewhere() is None, name
        no_claude_on_the_path(tmp_path / "gone" / "claude.exe")
        assert install_hooks.claude_image_elsewhere() is None
        # An .exe somewhere else is found, and is the one case that is recorded.
        elsewhere = program_elsewhere(tmp_path)
        no_claude_on_the_path(elsewhere)
        assert install_hooks.claude_image_elsewhere() == str(elsewhere)
        # The standard file is there, so the default is right whatever the shell finds.
        standard_program(home)
        assert install_hooks.claude_image_elsewhere() is None
    finally:
        siteconfig.pin(**earlier)
    install(home)
    assert "claude_image" not in site_of(home)["install"]


def test_a_recorded_program_does_not_outlive_the_install_that_found_it(
        home, tmp_path, no_claude_on_the_path):
    no_claude_on_the_path(program_elsewhere(tmp_path))
    install(home)
    assert "claude_image" in site_of(home)["install"]
    standard_program(home)
    install(home)
    assert "claude_image" not in site_of(home)["install"]


def test_a_program_the_site_folder_names_is_kept_as_it_is(home, tmp_path, no_claude_on_the_path):
    no_claude_on_the_path(program_elsewhere(tmp_path))
    folder = site_folder(tmp_path, {"install": {"claude_image": "D:/odd place/claude.exe"}})
    install(home, folder)
    assert site_of(home)["install"]["claude_image"] == "D:/odd place/claude.exe"


def test_a_program_of_the_wrong_type_in_a_site_folder_stops_the_install(home, tmp_path):
    folder = site_folder(tmp_path, {"install": {"claude_image": 5}})
    with pytest.raises(SystemExit) as stopped:
        install(home, folder)
    assert "the site cannot be installed" in str(stopped.value)
    assert "install.claude_image must be a string or null" in str(stopped.value)
    assert not profile(home).exists()


# --- a real install is not made from a linked worktree --------------------------------------

def linked_worktree(tmp_path, gitdir=None, name="skills.wt-fix"):
    """A folder shaped like a linked worktree of a main checkout beside it."""
    main = tmp_path / "repos" / "skills"
    (main / ".git" / "worktrees" / name).mkdir(parents=True)
    tree = tmp_path / "repos" / name
    tree.mkdir()
    pointed = main / ".git" / "worktrees" / name if gitdir is None else gitdir
    (tree / ".git").write_text("gitdir: %s\n" % (str(pointed).replace("\\", "/"),),
                               encoding="utf-8")
    return main, tree


def test_a_linked_worktree_is_known_by_its_git_file_and_names_its_main_checkout(tmp_path):
    main, tree = linked_worktree(tmp_path)
    assert install_hooks.worktree_main_checkout(tree) == main
    # A clone has a .git folder, and a folder inside a larger repository has none.
    assert install_hooks.worktree_main_checkout(main) is None
    plain = tmp_path / "plain"
    plain.mkdir()
    assert install_hooks.worktree_main_checkout(plain) is None
    # A relative gitdir is read against the worktree.
    (tree / ".git").write_text("gitdir: ../skills/.git/worktrees/skills.wt-fix\n",
                               encoding="utf-8")
    found = install_hooks.worktree_main_checkout(tree)
    assert Path(os.path.normpath(found)) == main
    # A .git file that points somewhere that is not a worktree folder, as a submodule's
    # does, is still not a main checkout, and what it says is handed back as text.
    (tree / ".git").write_text("gitdir: ../skills/.git/modules/inner\n", encoding="utf-8")
    assert install_hooks.worktree_main_checkout(tree) == "../skills/.git/modules/inner"
    (tree / ".git").write_text("nothing useful\n", encoding="utf-8")
    assert install_hooks.worktree_main_checkout(tree) == "a .git file with no gitdir line"


def test_a_real_install_from_a_worktree_is_refused_and_names_the_main_checkout(tmp_path):
    main, tree = linked_worktree(tmp_path)
    with pytest.raises(SystemExit) as stopped:
        install_hooks.check_not_a_worktree(False, tree)
    assert str(stopped.value) == (
        "%s is a git worktree of %s. An install from here would record this folder as the "
        "gate's own source, and the gate would then protect its work and desk folders and "
        "leave the main checkout's unprotected. Nothing was changed. Run the installer from "
        "the main checkout instead: py -X utf8 %s" % (tree, main, main / "install.py"))
    # A clone, and a folder with no .git of its own, are installed from as before.
    assert install_hooks.check_not_a_worktree(False, main) is None
    assert install_hooks.check_not_a_worktree(True, main) is None
    # A .git file that names no worktree folder is refused as well, without a path to give.
    (tree / ".git").write_text("gitdir: ../skills/.git/modules/inner\n", encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        install_hooks.check_not_a_worktree(False, tree)
    assert "is not a main checkout: its .git is a file" in str(stopped.value)
    assert str(stopped.value).endswith(
        "Nothing was changed. Run the installer from the main checkout instead.")


def test_with_a_home_named_a_worktree_installs_and_says_what_it_recorded(
        home, tmp_path, monkeypatch, capsys):
    main, tree = linked_worktree(tmp_path)
    assert install_hooks.check_not_a_worktree(True, tree) == (
        "note: the tooling root recorded here, %s, is a git worktree of %s. Without --home "
        "this run stops, because a real install has to come from the main checkout."
        % (tree, main))
    monkeypatch.setattr(install_hooks, "TOOLING_ROOT", tree)
    assert install(home) == 0
    assert site_of(home)["install"]["tooling_root"] == str(tree)
    out = capsys.readouterr().out
    assert out.count("note: the tooling root recorded here, %s, is a git worktree of %s."
                     % (tree, main)) == 1
    # From a clone the line is not printed.
    monkeypatch.setattr(install_hooks, "TOOLING_ROOT", main)
    install(home)
    assert "note: the tooling root" not in capsys.readouterr().out


# --- an install with no site over a gate that has no site file ------------------------------

OLD_GATE_REFUSAL = (
    "%s holds an installed gate and no site file beside it, which is what a gate from "
    "before site files looks like. That gate carried its production hosts in its own code, "
    "and this run names no --site, so the gate it installs would protect no production "
    "host at all. Pass --site <folder> to give this machine its site. If a machine with no "
    "production hosts really is what is wanted, pass --no-site. Nothing was changed.")


def old_gate(home):
    """A home as a gate from before site files left it: the modules, and no site file."""
    installed(home).mkdir(parents=True)
    (installed(home) / "action_class.py").write_text(
        "PROD_HOSTS = ('prodhost',)\n", encoding="utf-8")
    (profile(home) / "settings.json").write_text("{}", encoding="utf-8")


def test_no_site_over_a_gate_with_no_site_file_is_refused_before_any_write(home):
    old_gate(home)
    before = snapshot(home)
    with pytest.raises(SystemExit) as stopped:
        install(home)
    assert str(stopped.value) == OLD_GATE_REFUSAL % (installed(home),)
    assert snapshot(home) == before


def test_the_old_gate_installs_once_it_is_given_a_site_or_told_there_is_none(home, tmp_path):
    old_gate(home)
    assert install(home, site_folder(tmp_path)) == 0
    assert site_of(home)["production"]["hosts"] == FIXTURE["site"]["production"]["hosts"]

    other = tmp_path / "other-home"
    other.mkdir()
    old_gate(other)
    assert install_hooks.main(["--home", str(other), "--no-site"]) == 0
    assert set(site_of(other)) == {"install"}
    assert (installed(other) / "action_class.py").read_bytes() == (
        TOOLING_ROOT / "work" / "action_class.py").read_bytes()


def test_a_fresh_home_and_a_second_install_need_no_flag(home):
    assert install(home) == 0
    # The installed folder now holds action_class.py, and its site file is beside it.
    assert (installed(home) / "action_class.py").is_file()
    assert install(home) == 0
    assert install_hooks.main(["--home", str(home), "--no-site"]) == 0


def test_no_site_and_a_site_together_are_an_error(home, tmp_path, capsys):
    with pytest.raises(SystemExit) as stopped:
        install_hooks.main(["--home", str(home), "--site", str(site_folder(tmp_path)),
                            "--no-site"])
    assert stopped.value.code == 2
    assert "not allowed with argument" in capsys.readouterr().err
    assert not profile(home).exists()


def test_no_site_does_not_replace_a_site_that_is_there(home, tmp_path):
    install(home, site_folder(tmp_path))
    before = snapshot(home)
    with pytest.raises(SystemExit) as stopped:
        install_hooks.main(["--home", str(home), "--no-site"])
    assert "delete that file first and then install with --no-site" in str(stopped.value)
    assert snapshot(home) == before


@pytest.mark.parametrize("site,warned", [
    ({"tracker": {"kind": "ado", "org": "https://tracker.example/"}}, True),
    ({"tracker": {"kind": "ado"}, "production": {"hosts": []}}, True),
    ({"tracker": {"kind": "ado"}, "production": {"hosts": ["prodhost"]}}, False),
    ({"tracker": {"kind": "none"}}, False),
    ({"house": {"rules": 1}}, False),
], ids=["a tracker and no production section", "a tracker and an empty list",
        "a tracker and a host", "no tracker", "a section of its own only"])
def test_a_site_with_a_tracker_and_no_production_hosts_is_warned_about_not_refused(
        home, tmp_path, capsys, site, warned):
    assert install(home, site_folder(tmp_path, site)) == 0
    lines = [line for line in capsys.readouterr().out.splitlines()
             if line.startswith("warning:")]
    if warned:
        assert lines == [
            "warning: this site has a tracker (ado) and names no production hosts, so the "
            "gate will protect no host. If the machine has production hosts, add them to "
            "production.hosts in the site folder's site.json and install again."]
    else:
        assert lines == []


def test_an_install_with_no_site_is_never_warned_about_its_hosts(home, capsys):
    install(home)
    assert "warning:" not in capsys.readouterr().out


def test_a_site_folder_that_writes_a_section_twice_is_refused(home, tmp_path):
    text = '{"production": {"hosts": ["prodhost"]}, "tracker": {"kind": "ado"}, "production": {}}'
    folder = site_folder(tmp_path, text)
    with pytest.raises(SystemExit) as stopped:
        install(home, folder)
    assert str(stopped.value) == (
        "%s names the key 'production' twice in one object, and only the last of the two "
        "would be read, so which was meant cannot be told. Nothing was changed."
        % (folder / "site.json",))
    assert not profile(home).exists()


@pytest.mark.parametrize("site,said", [
    ({"production": {"host": ["prodhost"]}}, "production has no key 'host'"),
    ({"Production": {"hosts": ["prodhost"]}}, "the section 'Production' must be spelled"),
    ({"production": {"hosts": [""]}}, "found a list holding an empty string"),
    ({"production": {"hosts": [" "]}}, "found a list holding a string of spaces only"),
], ids=["host", "Production", "an empty host", "a blank host"])
def test_a_site_folder_with_a_measured_typo_is_refused_before_anything_is_written(
        home, tmp_path, site, said):
    with pytest.raises(SystemExit) as stopped:
        install(home, site_folder(tmp_path, site))
    assert "the site cannot be installed" in str(stopped.value) and said in str(stopped.value)
    assert not profile(home).exists()


# --- every file is written whole -------------------------------------------------------------

def old_and_new(tmp_path, count=5):
    """Sources holding new text and targets holding old text, as (source, target) pairs."""
    pairs = []
    for number in range(count):
        source = tmp_path / "source" / ("module_%d.py" % number)
        target = tmp_path / "installed" / ("module_%d.py" % number)
        for path, text in ((source, "new %d\n" % number), (target, "old %d\n" % number)):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode() * 200)
        pairs.append((source, target))
    return pairs


def states(pairs):
    """old, new or torn for each target, by its bytes."""
    found = []
    for number, (source, target) in enumerate(pairs):
        data = target.read_bytes()
        found.append("new" if data == source.read_bytes()
                     else "old" if data == ("old %d\n" % number).encode() * 200 else "torn")
    return found


def test_a_copy_that_fails_at_the_third_file_leaves_every_file_wholly_old(
        tmp_path, monkeypatch):
    pairs = old_and_new(tmp_path)
    real_copy, calls = install_hooks.shutil.copy2, []

    def failing(source, target):
        calls.append(target)
        if len(calls) == 3:
            # Half the file reaches the staged name, and then the copy dies.
            Path(target).write_bytes(Path(source).read_bytes()[:50])
            raise OSError("the disk went away")
        return real_copy(source, target)
    monkeypatch.setattr(install_hooks.shutil, "copy2", failing)
    with pytest.raises(OSError):
        install_hooks.put_files(pairs)
    assert states(pairs) == ["old"] * 5
    assert staged_files(tmp_path) == []


def test_a_move_that_fails_at_the_third_file_leaves_each_file_old_or_new_and_none_torn(
        tmp_path, monkeypatch):
    pairs = old_and_new(tmp_path)
    monkeypatch.setattr(install_hooks, "_REPLACE_WAIT", 0)
    real_replace, calls = os.replace, []

    def failing(staged, target):
        calls.append(target)
        if Path(target).name == "module_2.py":
            raise PermissionError("the target is read only")
        return real_replace(staged, target)
    monkeypatch.setattr(install_hooks.os, "replace", failing)
    with pytest.raises(PermissionError):
        install_hooks.put_files(pairs)
    assert states(pairs) == ["new", "new", "old", "old", "old"]
    assert staged_files(tmp_path) == []


def test_a_reader_holding_the_target_open_for_a_moment_is_waited_out(tmp_path, monkeypatch):
    pairs = old_and_new(tmp_path, count=2)
    monkeypatch.setattr(install_hooks, "_REPLACE_WAIT", 0)
    real_replace, calls = os.replace, []

    def busy_twice(staged, target):
        calls.append(target)
        if len(calls) <= 2:
            raise PermissionError("another process has the file open")
        return real_replace(staged, target)
    monkeypatch.setattr(install_hooks.os, "replace", busy_twice)
    install_hooks.put_files(pairs)
    assert states(pairs) == ["new", "new"] and len(calls) == 4
    assert staged_files(tmp_path) == []


def test_the_installed_modules_are_all_old_when_the_third_copy_fails(home, monkeypatch):
    install(home)
    files = [installed(home) / name for name in MODULES] + [
        installed(home) / "hooks" / name for name in HOOK_FILES]
    for path in files:
        path.write_bytes(b"# the copy that was there\n")
    real_copy, calls = install_hooks.shutil.copy2, []

    def failing(source, target):
        calls.append(target)
        if len(calls) == 3:
            Path(target).write_bytes(b"half")
            raise OSError("the disk went away")
        return real_copy(source, target)
    monkeypatch.setattr(install_hooks.shutil, "copy2", failing)
    earlier = siteconfig.pin(home=home)
    try:
        with pytest.raises(OSError):
            install_hooks.copy_modules()
    finally:
        siteconfig.pin(**earlier)
    for path in files:
        assert path.read_bytes() == b"# the copy that was there\n", path.name
    assert staged_files(home) == []


def test_a_text_file_whose_write_fails_is_left_as_it_was(tmp_path, monkeypatch):
    target = tmp_path / "settings.json"
    target.write_text('{"kept": true}', encoding="utf-8")

    def failing(staged, wanted):
        raise OSError("no room")
    monkeypatch.setattr(install_hooks.os, "replace", failing)
    with pytest.raises(OSError):
        install_hooks.write_text_whole(target, '{"kept": false}')
    assert target.read_text(encoding="utf-8") == '{"kept": true}'
    assert staged_files(tmp_path) == []


def test_a_whole_install_leaves_no_staged_file_and_copies_the_site_folder_whole(home, tmp_path):
    folder = site_folder(tmp_path)
    (folder / "house.md").write_text("house rules", encoding="utf-8")
    (folder / "reference" / "deep").mkdir(parents=True)
    (folder / "reference" / "deep" / "deploys.md").write_text("how", encoding="utf-8")
    (folder / "reference" / "empty").mkdir()
    install(home, folder)
    install(home, folder)
    assert staged_files(home) == []
    site_dir = installed(home) / "site"
    assert (site_dir / "reference" / "deep" / "deploys.md").read_text(encoding="utf-8") == "how"
    assert (site_dir / "reference" / "empty").is_dir()
    assert (site_dir / "house.md").read_text(encoding="utf-8") == "house rules"
