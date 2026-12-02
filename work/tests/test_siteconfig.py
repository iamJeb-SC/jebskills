"""Tests for the site config module.

Every test runs pinned to a home folder under tmp_path and puts back whatever pin was in
place before it, so nothing here reads the real home folder or an installed site file,
and a pin the suite's conftest made survives this module. The unpinned home is moved
under tmp_path as well, through the variables Path.home() reads, for the tests that drop
the pin on purpose.
"""

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import siteconfig

WORK = Path(siteconfig.__file__).resolve().parent
FIXTURE = Path(__file__).resolve().parent / "site_fixture.json"

# The contract's DEFAULTS written out a second time, so a change to the module's copy
# shows up here as a failure and not as a silent change to hobby mode.
CONTRACT_DEFAULTS = {
    "tracker": {"kind": "none", "org": None, "owner": None, "project_team": {},
                "no_unattended_move": []},
    "production": {"hosts": [], "always": {}, "preprod_hosts": [], "refused_schemas": []},
    "catalog": {"repo": None, "targets": [], "default_target": None},
    "desk": {"root": None},
    "canvas": {"shim": None},
    "install": {"tooling_root": None, "python": None},
}

# A site that sets every known key, with made-up values.
FULL_SITE = {
    "tracker": {"kind": "ado", "org": "https://tracker.example/", "owner": "me@example.com",
                "project_team": {"Alpha": "Team One"}, "no_unattended_move": ["Legacy"]},
    "production": {"hosts": ["prodhost", "warehouse"], "always": {"warehouse": ["locked"]},
                   "preprod_hosts": ["warehouse"], "refused_schemas": ["locked"]},
    "catalog": {"repo": "D:/repo", "targets": ["prodhost", "warehouse"],
                "default_target": "warehouse"},
    "desk": {"root": "D:/desk"},
    "canvas": {"shim": None},
    "install": {"tooling_root": "D:/tooling", "python": "D:/python/py.exe"},
}


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """A pinned home under tmp_path for every test, and the earlier pin back afterwards."""
    unpinned = tmp_path / "unpinned-home"
    monkeypatch.setenv("USERPROFILE", str(unpinned))
    monkeypatch.setenv("HOME", str(unpinned))
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.delenv(siteconfig.PIN_ENV, raising=False)
    monkeypatch.delenv(siteconfig.DESK_ROOT_ENV, raising=False)
    pinned = tmp_path / "home"
    earlier = siteconfig.pin(home=pinned)
    yield pinned
    siteconfig.pin(**earlier)


def site_path(under):
    return under / ".claude" / "hooks" / "work" / "site.json"


def write_site(under, content):
    """Install a site file under a home, from bytes, from text, or from a dict."""
    path = site_path(under)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    elif isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_text(json.dumps(content), encoding="utf-8")
    siteconfig.reload()
    return path


def write_pin(folder, pinned_home, site):
    path = folder / "pin.json"
    path.write_text(json.dumps({"home": str(pinned_home), "site": site}), encoding="utf-8")
    return path


def shim_under(roaming):
    path = roaming / "node-terminal" / "canvas-control" / "nodeterm.sh"
    path.parent.mkdir(parents=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    return path


# The defaults and the paths.

def test_the_defaults_are_the_ones_the_contract_gives():
    assert siteconfig.DEFAULTS == CONTRACT_DEFAULTS


def test_every_default_key_has_a_type_and_the_defaults_pass_their_own_check():
    typed = {section: set(keys) for section, keys in siteconfig._SHAPES.items()}
    named = {section: set(keys) for section, keys in siteconfig.DEFAULTS.items()}
    assert typed == named
    siteconfig._check(siteconfig.DEFAULTS, "the defaults")


def test_every_path_hangs_off_the_pinned_home(home):
    base = home / ".claude"
    assert siteconfig.home() == home
    assert siteconfig.claude_dir() == base
    assert siteconfig.installed_root() == base / "hooks" / "work"
    assert siteconfig.state_root() == base / "state" / "work"
    assert siteconfig.settings_file() == base / "settings.json"
    assert siteconfig.scripts_dir() == base / "scripts"
    assert siteconfig.skills_dir() == base / "skills"
    assert siteconfig.agents_dir() == base / "agents"
    assert siteconfig.site_file() == base / "hooks" / "work" / "site.json"
    assert siteconfig.site_dir() == base / "hooks" / "work" / "site"


def test_the_module_imports_only_portable_standard_library_modules():
    tree = ast.parse(Path(siteconfig.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert imported <= {"copy", "json", "os", "pathlib"}


# No site file.

def test_no_site_file_is_hobby_mode_and_gives_the_defaults(home):
    assert not home.exists()
    assert siteconfig.load() == CONTRACT_DEFAULTS


def test_an_installed_folder_with_no_site_file_is_still_hobby_mode(home):
    siteconfig.installed_root().mkdir(parents=True)
    assert siteconfig.load() == CONTRACT_DEFAULTS
    assert siteconfig.get("production.hosts", ["fallback"]) == []
    assert siteconfig.get("tracker.kind") == "none"


# A site file that is there and whole.

def test_a_site_file_is_merged_over_the_defaults(home):
    write_site(home, FULL_SITE)
    assert siteconfig.load() == FULL_SITE


def test_a_partial_site_file_keeps_every_default_it_does_not_name(home):
    write_site(home, {"tracker": {"kind": "ado", "org": "https://tracker.example/"},
                      "production": {"hosts": ["prodhost"]}})
    site = siteconfig.load()
    assert site["tracker"] == {"kind": "ado", "org": "https://tracker.example/", "owner": None,
                               "project_team": {}, "no_unattended_move": []}
    assert site["production"] == {"hosts": ["prodhost"], "always": {}, "preprod_hosts": [],
                                  "refused_schemas": []}
    for section in ("catalog", "desk", "canvas", "install"):
        assert site[section] == CONTRACT_DEFAULTS[section]


def test_objects_merge_key_by_key_while_lists_and_scalars_replace(home, monkeypatch):
    # The real defaults are empty lists and objects, which cannot tell a replace from an
    # append, so this test gives them something to lose.
    monkeypatch.setitem(siteconfig.DEFAULTS["production"], "hosts", ["default-host"])
    monkeypatch.setitem(siteconfig.DEFAULTS["production"], "always",
                        {"default-host": ["a", "b"], "other-host": ["c"]})
    monkeypatch.setitem(siteconfig.DEFAULTS["tracker"], "project_team", {"Kept": "Team"})
    write_site(home, {"production": {"hosts": ["site-host"],
                                     "always": {"default-host": ["z"]}},
                      "tracker": {"kind": "ado", "project_team": {"Added": "Crew"}}})
    site = siteconfig.load()
    assert site["production"]["hosts"] == ["site-host"]
    assert site["production"]["always"] == {"default-host": ["z"], "other-host": ["c"]}
    assert site["tracker"]["project_team"] == {"Kept": "Team", "Added": "Crew"}
    assert site["tracker"]["kind"] == "ado"
    assert site["tracker"]["owner"] is None


def test_a_site_file_with_a_byte_order_mark_reads_the_same(home):
    write_site(home, b"\xef\xbb\xbf" + json.dumps({"tracker": {"kind": "ado"}}).encode("utf-8"))
    assert siteconfig.get("tracker.kind") == "ado"


def test_unknown_keys_are_kept_and_never_type_checked(home):
    write_site(home, {"house": {"rules": ["a", 1, None]}, "note": 3,
                      "tracker": {"area": 7}, "production": {"extra": {"deep": [True]}}})
    site = siteconfig.load()
    assert site["house"] == {"rules": ["a", 1, None]}
    assert site["note"] == 3
    assert site["tracker"]["area"] == 7
    assert site["tracker"]["kind"] == "none"
    assert site["production"]["extra"] == {"deep": [True]}
    assert site["production"]["hosts"] == []
    assert siteconfig.get("house.rules") == ["a", 1, None]
    assert siteconfig.get("tracker.area", "fallback") == 7


# A site file that is there and damaged.

DAMAGED_TEXT = {
    "cut off": '{"tracker": {"kind": "ado"',
    "empty": "",
    "not json": "tracker = ado",
    "a list": "[]",
    "a string": '"ado"',
    "a number": "7",
    "null": "null",
}


@pytest.mark.parametrize("text", list(DAMAGED_TEXT.values()), ids=list(DAMAGED_TEXT))
def test_a_damaged_site_file_raises_and_is_never_read_as_hobby_mode(home, text):
    path = write_site(home, text)
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert str(path) in str(caught.value)
    with pytest.raises(siteconfig.SiteConfigError):
        siteconfig.get("production.hosts", [])
    with pytest.raises(siteconfig.SiteConfigError):
        siteconfig.load()


def test_a_site_file_that_cannot_be_opened_raises(home):
    # A folder where the file belongs: it exists, and reading it fails.
    blocked = site_path(home)
    blocked.mkdir(parents=True)
    siteconfig.reload()
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert "could not be read" in str(caught.value)
    assert str(blocked) in str(caught.value)


def test_a_site_file_that_is_not_utf8_raises(home):
    path = write_site(home, b'{"tracker": {"kind": "\xff\xfe"}}')
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert "could not be read" in str(caught.value)
    assert str(path) in str(caught.value)


# Each row is a site and the key its message has to name.
WRONG_TYPES = [
    ({"production": {"hosts": "prodhost"}}, "production.hosts"),
    ({"production": {"hosts": None}}, "production.hosts"),
    ({"production": {"hosts": ["prodhost", 5]}}, "production.hosts"),
    ({"production": {"always": ["warehouse"]}}, "production.always"),
    ({"production": {"always": {"warehouse": "locked"}}}, "production.always"),
    ({"production": {"always": {"fine": ["x"], "warehouse": ["locked", 1]}}},
     "production.always"),
    ({"production": {"preprod_hosts": {"warehouse": True}}}, "production.preprod_hosts"),
    ({"production": {"refused_schemas": "locked"}}, "production.refused_schemas"),
    ({"production": ["prodhost"]}, "production"),
    ({"tracker": {"kind": None}}, "tracker.kind"),
    ({"tracker": {"kind": 1}}, "tracker.kind"),
    ({"tracker": {"org": 5}}, "tracker.org"),
    ({"tracker": {"owner": ["me@example.com"]}}, "tracker.owner"),
    ({"tracker": {"project_team": [["Alpha", "Team One"]]}}, "tracker.project_team"),
    ({"tracker": {"project_team": {"Fine": "Team", "Alpha": 1}}}, "tracker.project_team"),
    ({"tracker": {"no_unattended_move": "Legacy"}}, "tracker.no_unattended_move"),
    ({"tracker": "ado"}, "tracker"),
    ({"catalog": {"repo": ["D:/repo"]}}, "catalog.repo"),
    ({"catalog": {"targets": "prodhost"}}, "catalog.targets"),
    ({"catalog": {"default_target": 1}}, "catalog.default_target"),
    ({"desk": {"root": 3}}, "desk.root"),
    ({"desk": None}, "desk"),
    ({"canvas": {"shim": True}}, "canvas.shim"),
    ({"install": {"tooling_root": {}}}, "install.tooling_root"),
    ({"install": {"python": 3.12}}, "install.python"),
]
WRONG_IDS = ["%s-%d" % (key, index) for index, (_, key) in enumerate(WRONG_TYPES)]


@pytest.mark.parametrize("site,key", WRONG_TYPES, ids=WRONG_IDS)
def test_a_known_key_of_the_wrong_type_raises_naming_the_key_and_the_file(home, site, key):
    # Everything else in the file is right, and the one wrong key still refuses it all.
    whole = json.loads(json.dumps(FULL_SITE))
    for section, keys in site.items():
        if isinstance(keys, dict):
            whole[section].update(keys)
        else:
            whole[section] = keys
    path = write_site(home, whole)
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    message = str(caught.value)
    assert key + " must be" in message
    assert str(path) in message


@pytest.mark.parametrize("site,key", WRONG_TYPES, ids=WRONG_IDS)
def test_a_pinned_site_is_checked_the_way_a_file_is(home, site, key):
    siteconfig.pin(site=site, home=home)
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.get("tracker.kind")
    assert key + " must be" in str(caught.value)
    assert "the pinned site" in str(caught.value)


def test_a_string_where_a_list_belongs_says_what_it_found(home):
    path = write_site(home, {"production": {"hosts": "prodhost"}})
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert str(caught.value) == ("the site file %s: production.hosts must be a list of "
                                 "strings, found a string" % (path,))


def test_a_wrong_member_is_named_down_to_the_member(home):
    write_site(home, {"production": {"always": {"fine": ["x"], "warehouse": ["locked", 1]}}})
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert "found an object whose 'warehouse' is a list holding a number" in str(caught.value)


def test_a_pinned_site_that_is_not_an_object_raises(home):
    siteconfig.pin(site=["prodhost"], home=home)
    with pytest.raises(siteconfig.SiteConfigError):
        siteconfig.load()


def test_a_damaged_file_is_read_again_once_it_is_repaired(home):
    path = write_site(home, "{")
    with pytest.raises(siteconfig.SiteConfigError):
        siteconfig.load()
    path.write_text(json.dumps({"tracker": {"kind": "ado"}}), encoding="utf-8")
    assert siteconfig.get("tracker.kind") == "ado"


# What comes back is a copy, and the file is read once.

def test_load_returns_a_copy_the_caller_can_change(home):
    write_site(home, FULL_SITE)
    first = siteconfig.load()
    first["production"]["hosts"].append("mine")
    first["tracker"]["project_team"]["Mine"] = "Crew"
    del first["catalog"]
    assert siteconfig.load() == FULL_SITE
    assert siteconfig.load() is not siteconfig.load()


def test_the_defaults_cannot_be_changed_through_what_load_returns():
    site = siteconfig.load()
    site["production"]["hosts"].append("mine")
    site["tracker"]["kind"] = "ado"
    site["production"]["always"]["mine"] = ["x"]
    assert siteconfig.DEFAULTS == CONTRACT_DEFAULTS
    assert siteconfig.load() == CONTRACT_DEFAULTS


def test_get_returns_a_copy_too(home):
    write_site(home, FULL_SITE)
    siteconfig.get("production.hosts").append("mine")
    siteconfig.get("production")["always"]["mine"] = ["x"]
    assert siteconfig.get("production") == FULL_SITE["production"]


def test_the_file_is_read_once_until_reload(home):
    assert siteconfig.load() == CONTRACT_DEFAULTS
    path = site_path(home)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"tracker": {"kind": "ado"}}), encoding="utf-8")
    assert siteconfig.get("tracker.kind") == "none"
    siteconfig.reload()
    assert siteconfig.get("tracker.kind") == "ado"
    path.write_text(json.dumps({"tracker": {"kind": "other"}}), encoding="utf-8")
    assert siteconfig.get("tracker.kind") == "ado"
    siteconfig.reload()
    assert siteconfig.get("tracker.kind") == "other"


# get.

def test_get_walks_a_dotted_path(home):
    write_site(home, FULL_SITE)
    assert siteconfig.get("tracker.kind") == "ado"
    assert siteconfig.get("production.always.warehouse") == ["locked"]
    assert siteconfig.get("production") == FULL_SITE["production"]


def test_get_gives_the_default_only_for_a_path_that_is_absent():
    assert siteconfig.get("production.hosts", ["fallback"]) == []
    assert siteconfig.get("production.missing", "fallback") == "fallback"
    assert siteconfig.get("nowhere.at.all", 5) == 5
    assert siteconfig.get("nowhere") is None
    assert siteconfig.get("production.hosts.first", "fallback") == "fallback"
    assert siteconfig.get("tracker.kind.deeper", "fallback") == "fallback"
    # A key that is there and null answers None, the way dict.get does.
    assert siteconfig.get("tracker.org", "fallback") is None


# pin and unpin.

def test_an_empty_pinned_site_is_hobby_mode_whatever_file_is_installed(home):
    write_site(home, FULL_SITE)
    assert siteconfig.get("tracker.kind") == "ado"
    siteconfig.pin(site={}, home=home)
    assert siteconfig.load() == CONTRACT_DEFAULTS


def test_a_pinned_site_is_merged_the_way_a_file_is(home, tmp_path):
    partial = {"tracker": {"kind": "ado", "project_team": {"Alpha": "Team One"}},
               "production": {"hosts": ["prodhost"]}, "house": {"rules": 1}}
    write_site(home, partial)
    from_file = siteconfig.load()
    siteconfig.pin(site=partial, home=tmp_path / "elsewhere")
    assert siteconfig.load() == from_file
    assert from_file["tracker"]["owner"] is None
    assert from_file["house"] == {"rules": 1}


def test_a_pinned_home_is_used_as_given_and_never_resolved(tmp_path):
    for given in (r"C:\Users\nobody-at-all", tmp_path / "a" / ".." / "b", "relative/home"):
        siteconfig.pin(home=given)
        assert siteconfig.home() == Path(given)
        assert str(siteconfig.home()) == str(Path(given))
    assert ".." in str(tmp_path / "a" / ".." / "b")
    siteconfig.pin(home=tmp_path / "a" / ".." / "b")
    assert ".." in str(siteconfig.state_root())


def test_a_pinned_home_that_does_not_exist_is_hobby_mode(tmp_path):
    siteconfig.pin(home=tmp_path / "never" / "made")
    assert siteconfig.load() == CONTRACT_DEFAULTS


def test_the_pin_keeps_its_own_copy_of_the_site(home):
    site = {"production": {"hosts": ["prodhost"]}}
    siteconfig.pin(site=site, home=home)
    site["production"]["hosts"].append("later")
    assert siteconfig.get("production.hosts") == ["prodhost"]


def test_reload_keeps_the_pin(home):
    siteconfig.pin(site=FULL_SITE, home=home)
    siteconfig.reload()
    assert siteconfig.load() == FULL_SITE
    assert siteconfig.home() == home


def test_pin_returns_the_pin_it_replaced_so_a_test_can_put_it_back(home, tmp_path):
    first = siteconfig.pin(site=FULL_SITE, home=tmp_path / "one")
    assert first == {"site": None, "home": home}
    second = siteconfig.pin(site={}, home=tmp_path / "two")
    assert second == {"site": FULL_SITE, "home": tmp_path / "one"}
    assert siteconfig.get("tracker.kind") == "none"
    siteconfig.pin(**second)
    assert siteconfig.home() == tmp_path / "one"
    assert siteconfig.get("tracker.kind") == "ado"
    siteconfig.pin(**first)
    assert siteconfig.home() == home
    assert siteconfig.load() == CONTRACT_DEFAULTS


def test_each_pin_replaces_the_whole_pin(home, tmp_path):
    siteconfig.pin(site=FULL_SITE, home=home)
    siteconfig.pin(site={})
    assert siteconfig.home() == Path.home() == tmp_path / "unpinned-home"
    assert siteconfig.load() == CONTRACT_DEFAULTS


def test_unpin_goes_back_to_the_real_home_and_its_site_file(home, tmp_path):
    unpinned = tmp_path / "unpinned-home"
    write_site(unpinned, {"tracker": {"kind": "ado"}})
    siteconfig.pin(site={}, home=home)
    assert siteconfig.get("tracker.kind") == "none"
    assert siteconfig.unpin() == {"site": {}, "home": home}
    assert siteconfig.home() == Path.home() == unpinned
    assert siteconfig.site_file() == site_path(unpinned)
    assert siteconfig.get("tracker.kind") == "ado"
    assert siteconfig.unpin() == {"site": None, "home": None}


# The environment pin, inside this process, where PYTEST_CURRENT_TEST is always set.

def test_a_pin_made_in_process_wins_over_the_environment_pin(home, tmp_path, monkeypatch):
    assert os.environ.get(siteconfig.TEST_ENV)
    pin_file = write_pin(tmp_path, tmp_path / "env-home", {"tracker": {"kind": "from-env"}})
    monkeypatch.setenv(siteconfig.PIN_ENV, str(pin_file))
    assert siteconfig.home() == home
    assert siteconfig.get("tracker.kind") == "none"
    siteconfig.unpin()
    assert siteconfig.home() == tmp_path / "env-home"
    assert siteconfig.get("tracker.kind") == "from-env"
    assert siteconfig.get("tracker.owner", "fallback") is None


def test_an_environment_pin_with_a_home_alone_reads_the_site_file_under_it(tmp_path, monkeypatch):
    env_home = tmp_path / "env-home"
    write_site(env_home, {"tracker": {"kind": "from-the-file"}})
    pin_file = tmp_path / "pin.json"
    pin_file.write_text(json.dumps({"home": str(env_home)}), encoding="utf-8")
    monkeypatch.setenv(siteconfig.PIN_ENV, str(pin_file))
    siteconfig.unpin()
    assert siteconfig.home() == env_home
    assert siteconfig.get("tracker.kind") == "from-the-file"


@pytest.mark.parametrize("content", [None, "{", "[]", '{"home": 5}', '{"home": ""}'],
                         ids=["missing", "not json", "a list", "home a number", "home empty"])
def test_a_damaged_pin_file_raises_and_never_falls_back_to_the_real_home(
        tmp_path, monkeypatch, content):
    pin_file = tmp_path / "pin.json"
    if content is not None:
        pin_file.write_text(content, encoding="utf-8")
    monkeypatch.setenv(siteconfig.PIN_ENV, str(pin_file))
    siteconfig.unpin()
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.home()
    assert str(pin_file) in str(caught.value)
    with pytest.raises(siteconfig.SiteConfigError):
        siteconfig.load()
    with pytest.raises(siteconfig.SiteConfigError):
        siteconfig.state_root()


def test_a_pin_file_whose_site_is_wrong_raises_from_load_naming_the_file(tmp_path, monkeypatch):
    pin_file = write_pin(tmp_path, tmp_path / "env-home", {"production": {"hosts": "prodhost"}})
    monkeypatch.setenv(siteconfig.PIN_ENV, str(pin_file))
    siteconfig.unpin()
    assert siteconfig.home() == tmp_path / "env-home"
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert "production.hosts must be" in str(caught.value)
    assert str(pin_file) in str(caught.value)


# The environment pin, in a child process whose environment this test controls. The
# child's own home is a folder under tmp_path with a site file in it, so a child that
# ignores the pin reads that file and says so, and never reads the real home.

CHILD = (
    "import json, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "import siteconfig\n"
    "print(json.dumps({'home': str(siteconfig.home()),\n"
    "                  'site_file': str(siteconfig.site_file()),\n"
    "                  'kind': siteconfig.get('tracker.kind'),\n"
    "                  'hosts': siteconfig.get('production.hosts')}))\n"
)


def run_child(own_home, pin_file=None, under_pytest=False):
    env = dict(os.environ)
    for name in (siteconfig.PIN_ENV, siteconfig.TEST_ENV, siteconfig.DESK_ROOT_ENV):
        env.pop(name, None)
    env["USERPROFILE"] = str(own_home)
    env["HOME"] = str(own_home)
    if pin_file is not None:
        env[siteconfig.PIN_ENV] = str(pin_file)
    if under_pytest:
        env[siteconfig.TEST_ENV] = "work/tests/test_siteconfig.py::a_child (call)"
    return subprocess.run([sys.executable, "-X", "utf8", "-c", CHILD, str(WORK)],
                          env=env, capture_output=True, text=True, timeout=120)


@pytest.fixture
def child_setup(tmp_path):
    own_home = tmp_path / "child-home"
    write_site(own_home, {"tracker": {"kind": "from-the-site-file"},
                          "production": {"hosts": ["file-host"]}})
    pinned_home = tmp_path / "pinned-home"
    pin_file = write_pin(tmp_path, pinned_home, {"tracker": {"kind": "from-the-pin"},
                                                  "production": {"hosts": ["pin-host"]}})
    unpinned = {"home": str(own_home), "site_file": str(site_path(own_home)),
                "kind": "from-the-site-file", "hosts": ["file-host"]}
    pinned = {"home": str(pinned_home), "site_file": str(site_path(pinned_home)),
              "kind": "from-the-pin", "hosts": ["pin-host"]}
    return own_home, pin_file, unpinned, pinned


def test_a_child_is_pinned_when_the_pin_and_the_pytest_variable_are_both_set(child_setup):
    own_home, pin_file, _, pinned = child_setup
    done = run_child(own_home, pin_file, under_pytest=True)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == pinned


def test_a_child_ignores_the_pin_without_the_pytest_variable(child_setup):
    own_home, pin_file, unpinned, _ = child_setup
    done = run_child(own_home, pin_file, under_pytest=False)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == unpinned


def test_a_child_with_the_pytest_variable_and_no_pin_reads_its_own_home(child_setup):
    own_home, _, unpinned, _ = child_setup
    done = run_child(own_home, None, under_pytest=True)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == unpinned


def test_a_child_named_a_missing_pin_file_stops_only_under_pytest(child_setup, tmp_path):
    own_home, _, unpinned, _ = child_setup
    missing = tmp_path / "no-such-pin.json"
    stopped = run_child(own_home, missing, under_pytest=True)
    assert stopped.returncode != 0
    assert "SiteConfigError" in stopped.stderr
    assert stopped.stdout == ""
    ignored = run_child(own_home, missing, under_pytest=False)
    assert ignored.returncode == 0, ignored.stderr
    assert json.loads(ignored.stdout) == unpinned


# The canvas shim.

def test_a_configured_canvas_shim_wins_and_is_not_looked_for(home, tmp_path):
    shim_under(tmp_path / "roaming")
    siteconfig.pin(site={"canvas": {"shim": "D:/tools/nodeterm.sh"}}, home=home)
    assert siteconfig.canvas_shim() == Path("D:/tools/nodeterm.sh")


def test_the_canvas_shim_is_the_file_under_appdata_when_it_exists(tmp_path):
    shim = shim_under(tmp_path / "roaming")
    assert siteconfig.canvas_shim() == shim


def test_no_shim_file_under_appdata_means_no_canvas(tmp_path):
    (tmp_path / "roaming").mkdir()
    assert siteconfig.canvas_shim() is None


def test_a_folder_where_the_shim_belongs_is_not_a_canvas(tmp_path):
    (tmp_path / "roaming" / "node-terminal" / "canvas-control" / "nodeterm.sh").mkdir(
        parents=True)
    assert siteconfig.canvas_shim() is None


def test_without_appdata_the_shim_is_looked_for_under_the_home(home, monkeypatch):
    monkeypatch.delenv("APPDATA")
    assert siteconfig.canvas_shim() is None
    shim = shim_under(home / "AppData" / "Roaming")
    assert siteconfig.canvas_shim() == shim


def test_the_canvas_shim_raises_on_a_damaged_site(home, tmp_path):
    shim_under(tmp_path / "roaming")
    write_site(home, "{")
    with pytest.raises(siteconfig.SiteConfigError):
        siteconfig.canvas_shim()


# The desk root.

def test_the_desk_root_defaults_to_a_folder_under_the_home(home):
    assert siteconfig.desk_root() == home / "desk"


def test_a_configured_desk_root_wins_over_the_home(home):
    siteconfig.pin(site={"desk": {"root": "D:/desk"}}, home=home)
    assert siteconfig.desk_root() == Path("D:/desk")


def test_the_desk_root_variable_wins_over_both(home, tmp_path, monkeypatch):
    siteconfig.pin(site={"desk": {"root": "D:/desk"}}, home=home)
    monkeypatch.setenv("DESK_ROOT", str(tmp_path / "env-desk"))
    assert siteconfig.desk_root() == tmp_path / "env-desk"


def test_an_empty_desk_root_variable_counts_as_unset(home, monkeypatch):
    monkeypatch.setenv("DESK_ROOT", "")
    assert siteconfig.desk_root() == home / "desk"


def test_the_desk_root_is_returned_as_given_and_not_resolved(monkeypatch):
    monkeypatch.setenv("DESK_ROOT", "reldesk")
    assert siteconfig.desk_root() == Path("reldesk")
    assert not siteconfig.desk_root().is_absolute()


def test_the_desk_root_raises_on_a_damaged_site_unless_the_variable_names_it(
        home, tmp_path, monkeypatch):
    write_site(home, "{")
    with pytest.raises(siteconfig.SiteConfigError):
        siteconfig.desk_root()
    monkeypatch.setenv("DESK_ROOT", str(tmp_path / "env-desk"))
    assert siteconfig.desk_root() == tmp_path / "env-desk"


# The fixture both suites pin.

def test_the_fixture_pins_cleanly_and_names_every_default_key():
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert set(fixture) == {"home", "site"}
    assert fixture["home"] == r"C:\Users\jon.eberly"
    assert set(fixture["site"]) == set(CONTRACT_DEFAULTS)
    for section, keys in CONTRACT_DEFAULTS.items():
        assert set(fixture["site"][section]) == set(keys), section
    siteconfig.pin(site=fixture["site"], home=fixture["home"])
    assert siteconfig.load() == fixture["site"]
    assert siteconfig.home() == Path(r"C:\Users\jon.eberly")
    assert siteconfig.state_root() == Path(r"C:\Users\jon.eberly\.claude\state\work")
    assert siteconfig.installed_root() == Path(r"C:\Users\jon.eberly\.claude\hooks\work")
    assert siteconfig.get("tracker.kind") == "ado"
    assert siteconfig.get("canvas.shim") == (
        r"C:\Users\jon.eberly\AppData\Roaming\node-terminal\canvas-control\nodeterm.sh")
    assert siteconfig.get("install.tooling_root") == r"C:\Git\PowerBI\_Tooling"
    assert siteconfig.get("install.python") == (
        "C:/Users/Jon.Eberly/AppData/Local/Programs/Python/Launcher/py.exe")


def test_the_fixture_file_works_as_the_environment_pin(tmp_path):
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    done = run_child(tmp_path / "child-home", FIXTURE, under_pytest=True)
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout)
    assert seen["home"] == fixture["home"]
    assert seen["kind"] == fixture["site"]["tracker"]["kind"]
    assert seen["hosts"] == fixture["site"]["production"]["hosts"]
