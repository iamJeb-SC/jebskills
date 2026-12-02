"""A damaged site file refuses, and never reads as an install with nothing to protect.

Every hook is started the way the harness starts it, as a script fed its payload on stdin,
in a child pinned to a home folder under tmp_path. Two kinds of damage are tried on each:
a site file on disk that is not JSON, and a site whose production hosts are a string where
a list belongs. The production gate has to deny. The other hooks must not fail, and have to
say the same thing wherever their event gives them somewhere to say it.
"""

import json

import pytest

import siteconfig
from hooks import gate_production as gate

from . import pinned

WRONG_TYPE = {"production": {"hosts": "prodhost"}}


@pytest.fixture(params=["a site file that is not JSON", "a known key of the wrong type"])
def damaged(request, tmp_path):
    """(pin file, home, the text the message has to name) for one kind of damage."""
    home = tmp_path / "home"
    home.mkdir()
    if request.param == "a site file that is not JSON":
        path = pinned.write_site_file(home, '{"production": {"hosts": ["prodhost"')
        return pinned.write_pin(tmp_path, None, home), home, str(path)
    return (pinned.write_pin(tmp_path, WRONG_TYPE, home), home,
            str(pinned.site_file_under(home)))


def said_the_same_thing(text, named):
    """The parts every hook's message carries: the fault, the file and both ways out."""
    assert "the site config is damaged" in text, text
    assert named in text, text
    assert "Repair the file" in text, text
    assert "install_hooks.py" in text, text


BASH = {"tool_name": "Bash", "tool_input": {"command": "ls"}, "session_id": "session-a",
        "cwd": "C:/somewhere", "hook_event_name": "PreToolUse"}
WRITE = {"tool_name": "Write", "tool_input": {"file_path": "C:/somewhere/notes.txt",
                                              "content": "x"},
         "session_id": "session-a", "cwd": "C:/somewhere", "hook_event_name": "PreToolUse"}
SQL = {"tool_name": "Bash", "session_id": "session-a", "cwd": "C:/somewhere",
       "hook_event_name": "PreToolUse",
       "tool_input": {"command": 'sqlcmd -S prodhost -Q "DELETE FROM dbo.T"'}}


@pytest.mark.parametrize("payload", [BASH, WRITE, SQL], ids=["a read", "a write", "a delete"])
def test_the_production_gate_denies_every_call_on_a_damaged_site(damaged, payload):
    pin, home, named = damaged
    done = pinned.run_hook("gate_production.py", pin, home, payload)
    assert done.returncode == 2, done.stderr
    assert done.stderr.startswith("Denied: "), done.stderr
    said_the_same_thing(done.stderr, named)
    assert "Traceback" not in done.stderr
    assert done.stdout == ""


def test_the_prompt_hook_does_not_fail_and_says_so_to_jon_and_to_the_model(damaged):
    pin, home, named = damaged
    done = pinned.run_hook("gate_prompt.py", pin, home,
                           {"prompt": "approve", "session_id": "session-a", "cwd": "C:/x"})
    assert done.returncode == 0, done.stderr
    assert "Traceback" not in done.stderr
    out = json.loads(done.stdout)
    said_the_same_thing(out["systemMessage"], named)
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert out["hookSpecificOutput"]["additionalContext"] == out["systemMessage"]
    assert "No typed word was acted on" in out["systemMessage"]
    # Nothing was written under the pinned home's state store.
    assert not (home / ".claude" / "state").exists()


def test_the_stop_gate_lets_the_stop_through_and_says_so(damaged):
    pin, home, named = damaged
    done = pinned.run_hook("gate_stop.py", pin, home, {"session_id": "session-a", "cwd": "C:/x"})
    assert done.returncode == 0, done.stderr
    assert "Traceback" not in done.stderr
    said_the_same_thing(json.loads(done.stdout)["systemMessage"], named)


def test_the_session_end_sweep_exits_clean_and_says_so_on_stderr(damaged):
    pin, home, named = damaged
    done = pinned.run_hook("sweep_session.py", pin, home, {"session_id": "session-a"})
    assert done.returncode == 0, done.stderr
    assert "Traceback" not in done.stderr
    assert done.stdout == ""
    said_the_same_thing(done.stderr, named)
    assert "Nothing was swept" in done.stderr


def test_the_toast_hook_prints_nothing_the_harness_reads_and_says_so_on_stderr(damaged):
    pin, home, named = damaged
    done = pinned.run_hook("notify_finished.py", pin, home, {"session_id": "session-a"})
    assert done.returncode == 0, done.stderr
    assert "Traceback" not in done.stderr
    assert done.stdout == ""
    said_the_same_thing(done.stderr, named)


@pytest.mark.parametrize("event", ["UserPromptSubmit", "PostToolUse"])
def test_the_usage_guard_says_so_once_a_session_and_never_fails(damaged, event):
    pin, home, named = damaged
    payload = {"session_id": "session-a", "hook_event_name": event}
    first = pinned.run_hook("usage_guard.py", pin, home, payload)
    assert first.returncode == 0, first.stderr
    out = json.loads(first.stdout)
    said_the_same_thing(out["systemMessage"], named)
    assert out["hookSpecificOutput"] == {"hookEventName": event,
                                         "additionalContext": out["systemMessage"]}
    again = pinned.run_hook("usage_guard.py", pin, home, payload)
    assert again.returncode == 0, again.stderr
    assert again.stdout == ""
    other = pinned.run_hook("usage_guard.py", pin, home, dict(payload, session_id="session-b"))
    said_the_same_thing(json.loads(other.stdout)["systemMessage"], named)


def test_the_usage_guard_is_silent_about_it_inside_a_subagent(damaged):
    pin, home, _ = damaged
    done = pinned.run_hook("usage_guard.py", pin, home,
                           {"session_id": "session-a", "agent_id": "agent-1",
                            "hook_event_name": "PostToolUse"})
    assert done.returncode == 0, done.stderr
    assert done.stdout == ""


def test_the_usage_guard_says_nothing_about_a_site_that_is_whole(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    for site in ({}, {"production": {"hosts": ["prodhost"]}}):
        pin = pinned.write_pin(tmp_path, site, home)
        done = pinned.run_hook("usage_guard.py", pin, home,
                               {"session_id": "session-a", "hook_event_name": "UserPromptSubmit"})
        assert done.returncode == 0, done.stderr
        assert done.stdout == ""


MODULES = ["action_class", "run_record", "preprod_store", "readers", "policy",
           "hooks.gate_production", "hooks.gate_prompt", "hooks.gate_stop",
           "hooks.sweep_session", "hooks.notify_finished"]


@pytest.mark.parametrize("module", MODULES)
def test_a_module_imported_outside_a_hook_raises_and_never_falls_back(damaged, module):
    pin, home, named = damaged
    done = pinned.run_code("import %s\nprint('imported')\n" % module, pin, home)
    assert done.returncode != 0
    assert "SiteConfigError" in done.stderr
    assert "imported" not in done.stdout


def test_a_site_that_goes_bad_after_the_gate_was_imported_is_still_a_denial(monkeypatch):
    def raises(payload):
        raise siteconfig.SiteConfigError("the site file X:\\site.json is not valid JSON: cut off")
    monkeypatch.setattr(gate, "decide", raises)
    code, message = gate.decide_within(dict(BASH), budget=5)
    assert code == 2
    assert message.startswith("Denied: the site config is damaged: the site file X:\\site.json "
                              "is not valid JSON: cut off.")
    assert "install_hooks.py" in message


# The message itself.

def test_the_message_names_the_file_once_when_the_error_already_does():
    earlier = siteconfig.pin(site={}, home="X:\\home")
    try:
        where = str(siteconfig.site_file())
        text = siteconfig.repair_message(
            siteconfig.SiteConfigError("the site file %s is not valid JSON: cut off" % where))
        assert text.count(where) == 1
        assert text.startswith("the site config is damaged: the site file %s is not valid "
                               "JSON: cut off. The gate reads" % where)
    finally:
        siteconfig.pin(**earlier)


def test_the_message_adds_the_file_when_the_error_names_something_else():
    earlier = siteconfig.pin(site={}, home="X:\\home")
    try:
        where = str(siteconfig.site_file())
        text = siteconfig.repair_message(
            siteconfig.SiteConfigError("the pinned site: production.hosts must be a list"))
        assert "The site file is %s." % where in text
        assert "Repair the file, or rerun the installer, install_hooks.py" in text
    finally:
        siteconfig.pin(**earlier)


def test_the_message_survives_a_home_that_cannot_be_worked_out(tmp_path, monkeypatch):
    earlier = siteconfig.unpin()
    try:
        monkeypatch.setenv(siteconfig.PIN_ENV, str(tmp_path / "no-such-pin.json"))
        with pytest.raises(siteconfig.SiteConfigError) as caught:
            siteconfig.home()
        text = siteconfig.repair_message(caught.value)
        assert "site.json beside the installed hooks" in text
        assert "install_hooks.py" in text
    finally:
        monkeypatch.delenv(siteconfig.PIN_ENV)
        siteconfig.pin(**earlier)
