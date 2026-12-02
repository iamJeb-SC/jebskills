"""Every check runs before the first write, so a run that is refused leaves the home as it
found it. Each test here takes a picture of the home, is refused, and compares."""

import json
import os
import stat

import pytest

import jebskills_installer as installer
from install_helpers import (
    LINKS, ROOT, WINDOWS, company_site, installed, junction, link_target, profile, run,
    same_path, site_folder, snapshot)


def refused(home, *extra):
    """Run, expect a refusal, and return what it said."""
    with pytest.raises(SystemExit) as stopped:
        run(home, *extra)
    assert stopped.value.code not in (0, None)
    return str(stopped.value)


# --- something real where a link should go -------------------------------------------------

@pytest.mark.parametrize("flags", [[], ["--relink"], ["--relink", "--dry-run"]],
                         ids=["plain", "relink", "relink dry"])
def test_a_real_folder_where_a_link_should_go_is_refused_and_keeps_its_file(
        home, capsys, flags):
    folder = profile(home) / "skills" / "work"
    folder.mkdir(parents=True)
    (folder / "notes.md").write_text("somebody's own work\n", encoding="utf-8")
    before = snapshot(home)

    said = refused(home, *flags)
    assert "1 item(s) refused, so nothing was changed" in said
    assert snapshot(home) == before
    assert (folder / "notes.md").read_text(encoding="utf-8") == "somebody's own work\n"
    assert link_target(folder) is None and folder.is_dir()
    out = capsys.readouterr().out
    (line,) = [line for line in out.splitlines() if line.startswith("refused")]
    assert "skills/work" in line and "is a real folder, not a link, and is never removed" in line
    assert "--relink" not in line


@pytest.mark.parametrize("flags", [[], ["--relink"]], ids=["plain", "relink"])
def test_an_empty_real_folder_where_a_link_should_go_is_refused_too(home, flags):
    folder = profile(home) / "skills" / "desk-board"
    folder.mkdir(parents=True)
    before = snapshot(home)
    refused(home, *flags)
    assert snapshot(home) == before and folder.is_dir()


@pytest.mark.parametrize("flags", [[], ["--relink"]], ids=["plain", "relink"])
def test_a_file_where_a_link_should_go_is_refused(home, capsys, flags):
    path = profile(home) / "skills" / "desk"
    path.parent.mkdir(parents=True)
    path.write_text("not a folder\n", encoding="utf-8")
    before = snapshot(home)
    refused(home, *flags)
    assert snapshot(home) == before
    assert "is a real file, not a link" in capsys.readouterr().out


def test_remove_link_will_not_take_a_real_folder_even_when_it_is_empty(home):
    folder = home / "an-empty-folder"
    folder.mkdir()
    desk = installer._desk_installer()
    with pytest.raises(SystemExit) as stopped:
        installer.remove_link(desk, folder)
    assert "it is not a link" in str(stopped.value)
    assert folder.is_dir()


@pytest.mark.skipif(not WINDOWS, reason="a junction is a Windows link")
def test_remove_link_takes_the_junction_and_leaves_what_it_points_at(home, tmp_path):
    target = tmp_path / "pointed-at"
    (target / "deep").mkdir(parents=True)
    (target / "deep" / "kept.txt").write_text("still here\n", encoding="utf-8")
    link = home / "a-link"
    junction(link, target)
    assert (link / "deep" / "kept.txt").is_file()

    installer.remove_link(installer._desk_installer(), link)
    assert not os.path.lexists(str(link))
    assert (target / "deep" / "kept.txt").read_text(encoding="utf-8") == "still here\n"


def test_a_symbolic_link_that_points_elsewhere_is_repointed_with_relink(home, tmp_path):
    elsewhere = tmp_path / "elsewhere" / "work"
    elsewhere.mkdir(parents=True)
    (elsewhere / "SKILL.md").write_text("the old one\n", encoding="utf-8")
    link = profile(home) / "skills" / "work"
    link.parent.mkdir(parents=True)
    try:
        os.symlink(str(elsewhere), str(link), target_is_directory=True)
    except OSError as err:
        pytest.skip("this machine will not make a symbolic link: %s" % err)

    before = snapshot(home)
    refused(home)
    assert snapshot(home) == before
    assert run(home, "--relink") == 0
    assert same_path(link_target(link), LINKS["work"])
    assert (elsewhere / "SKILL.md").read_text(encoding="utf-8") == "the old one\n"


# --- the settings file ---------------------------------------------------------------------

@pytest.mark.parametrize("text", ["{", "[]", '{"hooks": '], ids=["not json", "a list", "cut off"])
def test_a_settings_file_that_does_not_parse_stops_the_run_before_any_write(
        home, tmp_path, text):
    profile(home).mkdir()
    (profile(home) / "settings.json").write_text(text, encoding="utf-8")
    before = snapshot(home)
    said = refused(home, "--site", site_folder(tmp_path))
    assert "nothing was installed" in said
    assert snapshot(home) == before == {".claude/": "folder", ".claude/settings.json": before[
        ".claude/settings.json"]}
    assert (profile(home) / "settings.json").read_text(encoding="utf-8") == text


@pytest.mark.parametrize("hooks", [
    [], {"Stop": {}}, {"Stop": ["gate_stop.py"]}, {"Stop": [{"hooks": "gate_stop.py"}]},
    {"Stop": [{"hooks": [{"command": 5}]}]},
], ids=["a list", "an event that is an object", "an entry that is text",
        "hooks that are text", "a command that is a number"])
def test_a_hooks_section_of_the_wrong_shape_stops_the_run_before_any_write(home, hooks):
    profile(home).mkdir()
    (profile(home) / "settings.json").write_text(json.dumps({"hooks": hooks}), encoding="utf-8")
    before = snapshot(home)
    said = refused(home)
    assert "has a hooks section this installer cannot read" in said
    assert snapshot(home) == before


# --- the site ------------------------------------------------------------------------------

def test_a_forgotten_site_on_a_home_that_holds_a_company_site_stops_before_any_write(
        home, tmp_path, capsys):
    folder = site_folder(tmp_path)
    assert run(home, "--site", folder) == 0
    before = snapshot(home)
    capsys.readouterr()

    for flags in ([], ["--relink"], ["--dry-run"]):
        said = refused(home, *flags)
        assert "names no --site" in said and "Nothing was changed" in said
        assert snapshot(home) == before
    assert json.loads((installed(home) / "site.json").read_text(encoding="utf-8"))[
        "production"]["hosts"] == company_site()["production"]["hosts"]
    assert capsys.readouterr().out == ""
    # With the site named again the same home is simply current.
    assert run(home, "--site", folder) == 0
    assert snapshot(home) == before


def test_a_forgotten_site_is_refused_when_the_site_file_cannot_be_read_either(home):
    path = installed(home) / "site.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"production": {"hosts": ["prodhost"', encoding="utf-8")
    before = snapshot(home)
    refused(home)
    assert snapshot(home) == before


def test_a_damaged_site_file_is_replaced_when_the_site_is_named(home, tmp_path):
    path = installed(home) / "site.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"production": {"hosts": ["prodhost"', encoding="utf-8")
    assert run(home, "--site", site_folder(tmp_path)) == 0
    assert json.loads(path.read_text(encoding="utf-8"))["tracker"]["kind"] == "ado"
    (backup,) = sorted(path.parent.glob("site.json.bak-*"))
    assert backup.read_text(encoding="utf-8") == '{"production": {"hosts": ["prodhost"'


@pytest.mark.parametrize("content,said", [
    ("{", "could not be read as JSON"),
    ("[]", "must hold a JSON object"),
    ({"production": {"hosts": "prodhost"}}, "the site cannot be installed"),
    ({"tone": {"hook": "yes"}}, "tone.hook must be true or false"),
    ({"commit_text": {"hook": 1}}, "commit_text.hook must be true or false"),
], ids=["not json", "a list", "hosts a string", "tone.hook text", "commit_text.hook a number"])
def test_a_site_that_cannot_be_installed_stops_before_anything_is_written(
        home, tmp_path, content, said):
    assert said in refused(home, "--site", site_folder(tmp_path, content))
    assert list(home.iterdir()) == []


def test_a_site_folder_that_is_missing_or_holds_no_site_file_is_refused(home, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert "there is no site.json" in refused(home, "--site", empty)
    assert "is not a folder" in refused(home, "--site", tmp_path / "never-made")
    assert list(home.iterdir()) == []


def test_a_hook_key_left_out_or_false_is_not_asked_for_and_a_null_one_is_refused(
        home, tmp_path, capsys):
    """A null hook key used to be the same as leaving it out. Site config now types the
    keys of these two sections, a null is not true or false, and the site is refused
    before anything is written. Leaving the key out, or false, is how a hook is not asked
    for."""
    site = company_site()
    site["tone"]["hook"] = None
    site["commit_text"]["hook"] = False
    assert "tone.hook must be true or false, found null" in refused(
        home, "--site", site_folder(tmp_path, site, name="null-hook"))
    assert list(home.iterdir()) == []
    capsys.readouterr()

    del site["tone"]["hook"]
    assert run(home, "--site", site_folder(tmp_path, site)) == 0
    out = capsys.readouterr().out
    assert out.count("not asked ") == 2
    assert "ai_tone_hook.py" not in (profile(home) / "settings.json").read_text(encoding="utf-8")


# --- the other targets ---------------------------------------------------------------------

def test_a_folder_sitting_where_a_script_goes_is_refused_before_any_write(home, capsys):
    (profile(home) / "scripts" / "ai_tone.py").mkdir(parents=True)
    before = snapshot(home)
    refused(home)
    assert snapshot(home) == before
    (line,) = [line for line in capsys.readouterr().out.splitlines()
               if line.startswith("refused")]
    assert "scripts/ai_tone.py" in line and "a folder is in the way" in line


def test_a_file_sitting_where_a_folder_goes_is_refused_before_any_write(home, capsys):
    profile(home).mkdir()
    (profile(home) / "agents").write_text("not a folder\n", encoding="utf-8")
    before = snapshot(home)
    refused(home)
    assert snapshot(home) == before
    out = capsys.readouterr().out
    assert out.count("refused") == 2 and "is a file, not a folder" in out


def test_a_source_missing_from_the_checkout_is_refused_before_any_write(
        home, monkeypatch, capsys):
    monkeypatch.setattr(installer, "SCRIPTS", installer.SCRIPTS + ("never_written.py",))
    refused(home)
    assert list(home.iterdir()) == []
    assert "the source %s is missing" % (ROOT / "scripts" / "never_written.py") in (
        capsys.readouterr().out)


# --- a file that cannot be replaced --------------------------------------------------------

def _writable_again(paths):
    for path in paths:
        os.chmod(str(path), stat.S_IREAD | stat.S_IWRITE)


def test_a_read_only_file_that_would_be_replaced_is_refused_before_any_write(home, capsys):
    run(home)
    capsys.readouterr()
    module = profile(home) / "hooks" / "work" / "policy.py"
    script = profile(home) / "scripts" / "ado_note.py"
    for path in (module, script):
        path.write_text("an older copy\n", encoding="utf-8")
        os.chmod(str(path), stat.S_IREAD)
    try:
        before = snapshot(home)
        said = refused(home)
        assert "2 item(s) refused, so nothing was changed" in said
        assert snapshot(home) == before
        lines = [line for line in capsys.readouterr().out.splitlines()
                 if line.startswith("refused")]
        assert len(lines) == 2
        assert all("is read-only, so it cannot be replaced" in line for line in lines)
        assert "hooks/work/policy.py" in lines[0] and "scripts/ado_note.py" in lines[1]
    finally:
        _writable_again((module, script))


def test_a_read_only_settings_file_that_needs_an_entry_is_refused_before_any_write(home):
    settings = profile(home) / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text("{}\n", encoding="utf-8")
    os.chmod(str(settings), stat.S_IREAD)
    try:
        before = snapshot(home)
        refused(home)
        assert snapshot(home) == before
    finally:
        _writable_again((settings,))


def test_a_read_only_file_that_is_already_current_is_left_alone(home, capsys):
    run(home)
    script = profile(home) / "scripts" / "ai_tone.py"
    os.chmod(str(script), stat.S_IREAD)
    try:
        capsys.readouterr()
        before = snapshot(home)
        assert run(home) == 0
        assert snapshot(home) == before
        assert "Nothing changed" in capsys.readouterr().out
    finally:
        _writable_again((script,))


def test_a_write_that_fails_part_way_says_to_run_again_and_shows_no_traceback(
        home, monkeypatch):
    def held_open(plan):
        raise PermissionError(13, "the file is held open by another program")

    monkeypatch.setattr(installer, "apply_plan", held_open)
    said = refused(home)
    assert said.startswith("The run stopped part way: ")
    assert "held open by another program" in said
    assert "run the installer again with the same arguments" in said
