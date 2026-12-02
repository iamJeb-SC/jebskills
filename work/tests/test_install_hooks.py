"""The installer, run against a home folder under tmp_path and never the real one.

Every test passes --home, which is the only way the installer is allowed to run from a
test at all, and the suite's own pin is checked to be back in place afterwards.
"""

import json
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
