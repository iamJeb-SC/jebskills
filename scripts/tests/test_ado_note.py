"""ado_note reads its tracker from site config and says so when there is none.

Nothing here reaches az or the network. In-process tests stand in for the three functions
that leave the process, or for subprocess itself when the point is that nothing was
started. Child-process tests run with a PATH that holds no az.
"""

import json
import os
import shutil

import pytest

import ado_note

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(SCRIPTS, "ado_note.py")

CLEAN = "The join in usp_LoadRates drops a rate line, so I am reworking the key."
REFUSED_BY_LINT = "The falsifier found the join drops a rate line, so I am reworking the key."
NO_TRACKER = "no tracker is configured on this machine, so there is nowhere to post a note"

COMPANY_ORG = "https://sevencorners.visualstudio.com/"
COMPANY_OWNER = "jon.eberly@sevencorners.com"


def item(mail=COMPANY_OWNER, name="Jon Eberly"):
    assigned = {"uniqueName": mail, "displayName": name} if mail else None
    return json.dumps({"fields": {
        "System.TeamProject": "Axis Code",
        "System.Title": "A title",
        "System.State": "Active",
        "System.AssignedTo": assigned,
    }})


@pytest.fixture
def az(monkeypatch):
    """Stand in for run, token and request, and keep what each was asked."""
    seen = {"commands": [], "requests": [], "item": item(), "posted": None}

    def run(cmd):
        seen["commands"].append(cmd)
        return seen["item"]

    def token():
        seen["commands"].append("token")
        return "a-token"

    def request(url, tok, method="GET", body=None):
        seen["requests"].append((method, url))
        if method == "POST":
            seen["posted"] = body["text"]
            return {"id": 55}
        return {"text": seen["posted"]}

    monkeypatch.setattr(ado_note, "run", run)
    monkeypatch.setattr(ado_note, "token", token)
    monkeypatch.setattr(ado_note, "request", request)
    return seen


@pytest.fixture
def started(monkeypatch):
    """Every subprocess ado_note tries to start, each refused. Empty means none was."""
    calls = []

    def refuse(*args, **kwargs):
        calls.append(args[0] if args else kwargs)
        raise AssertionError("a subprocess was started")

    monkeypatch.setattr(ado_note.subprocess, "run", refuse)
    monkeypatch.setattr(ado_note.subprocess, "Popen", refuse)
    return calls


def refusal(argv):
    with pytest.raises(SystemExit) as caught:
        ado_note.main(argv)
    assert caught.value.code not in (None, 0)
    return str(caught.value.code)


# The tracker comes from the pinned site.


def test_the_company_pin_gives_the_values_the_script_used_to_carry():
    assert ado_note.tracker() == (COMPANY_ORG, COMPANY_OWNER)
    for name in ("ORG", "OWNER_MAIL"):
        assert not hasattr(ado_note, name), name


def test_a_post_under_the_company_pin_reads_as_it_did(az, capsys):
    ado_note.main(["--id", "7", "--text", CLEAN])
    assert az["commands"] == [
        "az boards work-item show --id 7 --org https://sevencorners.visualstudio.com/ -o json",
        "token",
    ]
    assert az["requests"] == [
        ("POST", "https://sevencorners.visualstudio.com/Axis%20Code/_apis/wit/workItems/7/comments?api-version=7.0-preview.3"),
        ("GET", "https://sevencorners.visualstudio.com/Axis%20Code/_apis/wit/workItems/7/comments/55?api-version=7.0-preview.3"),
    ]
    assert capsys.readouterr().out.splitlines() == [
        "#7  A title  [Axis Code / Active]",
        "comment: " + CLEAN,
        "posted comment 55, %d chars verified" % len(CLEAN),
    ]


def test_the_address_and_the_owner_follow_the_pinned_site(pin, company_site, az, capsys):
    company_site["tracker"].update(org="https://tracker.example/acme", owner="Pat.Owner@Example.Test")
    pin(site=company_site)
    assert ado_note.tracker() == ("https://tracker.example/acme/", "pat.owner@example.test")
    az["item"] = item(mail="pat.owner@example.test", name="Pat Owner")
    ado_note.main(["--id", "7", "--text", CLEAN])
    assert az["commands"][0] == "az boards work-item show --id 7 --org https://tracker.example/acme/ -o json"
    assert [url for _method, url in az["requests"]] == [
        "https://tracker.example/acme/Axis%20Code/_apis/wit/workItems/7/comments?api-version=7.0-preview.3",
        "https://tracker.example/acme/Axis%20Code/_apis/wit/workItems/7/comments/55?api-version=7.0-preview.3",
    ]
    assert "posted comment 55" in capsys.readouterr().out


def test_the_owner_is_the_site_owner_and_not_a_name_in_the_code(pin, company_site, az):
    company_site["tracker"]["owner"] = "pat.owner@example.test"
    pin(site=company_site)
    az["item"] = item(mail=COMPANY_OWNER, name="Jon Eberly")
    message = refusal(["--id", "7", "--text", CLEAN])
    assert message.startswith("refusing to post: #7 is assigned to Jon Eberly, not Jon."), message
    assert az["requests"] == []


def test_refusals_under_the_company_pin_are_worded_as_they_were(az, capsys):
    az["item"] = item(mail="somebody.else@sevencorners.com", name="Somebody Else")
    assert refusal(["--id", "7", "--text", CLEAN]) == (
        "refusing to post: #7 is assigned to Somebody Else, not Jon. Commenting would notify "
        "the owner. Show the draft to Jon instead.")
    az["item"] = item(mail=None)
    assert refusal(["--id", "7", "--text", CLEAN]) == (
        "refusing to post: #7 has no assignee. Re-run with --force-unassigned if "
        "that is genuinely intended.")
    az["item"] = item(mail="Jon.Eberly@SevenCorners.com")
    ado_note.main(["--id", "7", "--text", CLEAN, "--dry-run"])
    assert capsys.readouterr().out.splitlines()[-1] == "dry run, nothing posted"
    assert az["requests"] == []
    assert refusal(["--id", "7", "--text", "   "]) == "empty comment"
    assert refusal(["--id", "7", "--text", REFUSED_BY_LINT]) == "refusing to post: rewrite the comment in plain prose first"


# No tracker.


@pytest.mark.parametrize("extra", [[], ["--dry-run"], ["--lint-only"], ["--force-unassigned"]])
@pytest.mark.parametrize("text", [CLEAN, REFUSED_BY_LINT, "   "])
def test_no_tracker_exits_with_one_line_before_anything_is_started(pin, started, capsys, extra, text):
    pin(site={})
    assert refusal(["--id", "1", "--text", text] + extra) == NO_TRACKER
    assert started == []
    printed = capsys.readouterr()
    assert printed.out == "" and printed.err == ""


def test_the_subprocess_stand_in_does_see_a_call_when_there_is_a_tracker(started):
    with pytest.raises(AssertionError, match="a subprocess was started"):
        ado_note.main(["--id", "1", "--text", CLEAN, "--dry-run"])
    assert len(started) == 1 and started[0].startswith("az boards work-item show --id 1 "), started


@pytest.mark.parametrize("kind", ["none", "NONE", " none ", "", None])
def test_every_spelling_of_no_tracker_is_no_tracker(pin, started, kind):
    pin(site={"tracker": {"kind": kind}} if kind is not None else {"tracker": {}})
    assert refusal(["--id", "1", "--text", CLEAN]) == NO_TRACKER
    assert started == []


def test_no_tracker_in_a_child_process(child):
    done = child([SCRIPT, "--id", "1", "--text", CLEAN], site={})
    assert done.returncode == 1, done
    assert done.stdout == "", done
    assert done.stderr.strip() == NO_TRACKER, done


def test_the_child_harness_does_reach_the_lint_when_there_is_a_tracker(child, company_site):
    done = child([SCRIPT, "--id", "1", "--text", REFUSED_BY_LINT, "--lint-only"], site=company_site)
    assert done.returncode == 1 and "refusing to post: rewrite the comment" in done.stderr, done
    done = child([SCRIPT, "--id", "1", "--text", CLEAN, "--lint-only"], site=company_site)
    assert done.returncode == 0 and done.stdout.strip() == "lint clean, nothing posted", done


def test_the_lint_functions_work_with_no_tracker(pin):
    pin(site={})
    assert any(f[0] == "BLOCK" for f in ado_note.lint(REFUSED_BY_LINT))
    assert ado_note.lint(CLEAN) == []


# A site that cannot be used.


def test_a_tracker_that_is_not_azure_devops_is_refused(pin, started):
    pin(site={"tracker": {"kind": "github", "org": "https://github.example/acme", "owner": "a@b.test"}})
    assert refusal(["--id", "1", "--text", CLEAN]) == (
        "the tracker configured on this machine is github, and this script posts to Azure DevOps only")
    assert started == []


@pytest.mark.parametrize("org", [None, "", "   ", "tracker.example/acme", "https://tracker.example/a b",
                                 "https://tracker.example/acme & whoami", "https://tracker.example/\"x"])
def test_a_tracker_address_that_is_not_a_plain_http_address_is_refused(pin, company_site, started, org):
    company_site["tracker"]["org"] = org
    pin(site=company_site)
    message = refusal(["--id", "1", "--text", CLEAN])
    assert message.startswith("refusing to post: tracker.org in the site file is not a plain http address"), message
    assert started == []


@pytest.mark.parametrize("owner", [None, "", "  "])
def test_a_tracker_with_no_owner_is_refused(pin, company_site, started, owner):
    company_site["tracker"]["owner"] = owner
    pin(site=company_site)
    message = refusal(["--id", "1", "--text", CLEAN])
    assert message.startswith("refusing to post: the site file names no tracker.owner"), message
    assert started == []


def test_a_damaged_site_file_refuses(pin, damaged_home, started, capsys):
    pin(site=None, home=damaged_home)
    message = refusal(["--id", "1", "--text", CLEAN])
    assert message.startswith("refusing to post: the site file "), message
    assert "is not valid JSON" in message and "\n" not in message, message
    assert started == []
    assert capsys.readouterr().out == ""


def test_a_damaged_site_file_refuses_in_a_child_process(child, damaged_home):
    done = child([SCRIPT, "--id", "1", "--text", CLEAN], site=None, home=damaged_home)
    assert done.returncode == 1 and done.stdout == "", done
    assert done.stderr.startswith("refusing to post: the site file "), done
    assert "is not valid JSON" in done.stderr and len(done.stderr.strip().splitlines()) == 1, done


def test_a_known_key_of_the_wrong_type_refuses(pin, started):
    pin(site={"tracker": {"kind": 5}})
    message = refusal(["--id", "1", "--text", CLEAN])
    assert message == "refusing to post: the pinned site: tracker.kind must be a string, found a number", message
    assert started == []


# An installed layout, with no pin at all.


def test_an_installed_layout_reads_the_tracker_from_the_site_file_beside_the_hooks(installed_home):
    done = installed_home.run("ado_note.py", ["--id", "1", "--text", CLEAN])
    assert done.returncode == 1 and done.stdout == "" and done.stderr.strip() == NO_TRACKER, done
    installed_home.write_site({"install": {"python": "py"}})
    done = installed_home.run("ado_note.py", ["--id", "1", "--text", CLEAN, "--lint-only"])
    assert done.returncode == 1 and done.stdout == "" and done.stderr.strip() == NO_TRACKER, done
    installed_home.write_site({"tracker": {"kind": "ado", "org": "https://tracker.example/zeta", "owner": "pat@example.test"}})
    done = installed_home.run("ado_note.py", ["--id", "1", "--text", CLEAN, "--lint-only"])
    assert done.returncode == 0 and done.stdout.strip() == "lint clean, nothing posted", done
    installed_home.write_site("{ this is not json")
    done = installed_home.run("ado_note.py", ["--id", "1", "--text", CLEAN, "--lint-only"])
    assert done.returncode == 1 and done.stdout == "", done
    assert done.stderr.startswith("refusing to post: the site file ") and "is not valid JSON" in done.stderr, done
    assert str(installed_home.installed / "site.json") in done.stderr, done


# No site config beside the script.


def lonely_scripts(tmp_path, *names):
    """A scripts folder with neither hooks/work nor work beside it."""
    folder = tmp_path / "lonely" / "scripts"
    folder.mkdir(parents=True)
    for name in names:
        shutil.copy2(os.path.join(SCRIPTS, name), folder / name)
    assert not (tmp_path / "lonely" / "work").exists()
    assert not (tmp_path / "lonely" / "hooks").exists()
    return folder


@pytest.mark.parametrize("extra", [[], ["--lint-only"]])
def test_a_missing_siteconfig_folder_gives_the_plain_message(tmp_path, child, extra):
    folder = lonely_scripts(tmp_path, "ado_note.py", "ai_tone.py")
    done = child([str(folder / "ado_note.py"), "--id", "1", "--text", CLEAN] + extra)
    assert done.returncode == 1 and done.stdout == "", done
    assert done.stderr.strip() == (
        "refusing to post: siteconfig.py was not found in hooks/work or work beside this "
        "script's folder, so no tracker is known on this machine"), done


def test_a_siteconfig_that_cannot_be_imported_gives_a_plain_message(tmp_path, child):
    folder = lonely_scripts(tmp_path, "ado_note.py", "ai_tone.py")
    broken = tmp_path / "lonely" / "hooks" / "work"
    broken.mkdir(parents=True)
    (broken / "siteconfig.py").write_text("this is not python (\n", encoding="utf-8")
    done = child([str(folder / "ado_note.py"), "--id", "1", "--text", CLEAN])
    assert done.returncode == 1 and done.stdout == "", done
    lines = done.stderr.strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith("refusing to post: siteconfig.py could not be imported: "), done
    assert lines[0].endswith(", so no tracker is known on this machine"), done


def test_the_installed_copy_is_found_before_the_repository_copy(tmp_path, child):
    folder = lonely_scripts(tmp_path, "ado_note.py", "ai_tone.py")
    work = os.path.join(os.path.dirname(SCRIPTS), "work", "siteconfig.py")
    installed = tmp_path / "lonely" / "hooks" / "work"
    installed.mkdir(parents=True)
    shutil.copy2(work, installed / "siteconfig.py")
    repo = tmp_path / "lonely" / "work"
    repo.mkdir()
    (repo / "siteconfig.py").write_text("raise RuntimeError('the repository copy was imported')\n", encoding="utf-8")
    done = child([str(folder / "ado_note.py"), "--id", "1", "--text", CLEAN], site={})
    assert done.returncode == 1 and done.stderr.strip() == NO_TRACKER, done
