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
import re
import subprocess
import sys
from pathlib import Path

import pytest

import siteconfig

from . import real_paths_guard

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
    for section, keys in named.items():
        assert keys <= typed[section], section
    siteconfig._check(siteconfig.DEFAULTS, "the defaults")
    # The known keys that have no default. Each is absent until a site sets it, and each
    # is one the code reads, so a new one has to be added here on purpose.
    without_a_default = {section: typed[section] - named.get(section, set())
                         for section in typed}
    assert without_a_default == {
        "tracker": set(), "catalog": set(), "canvas": set(),
        "production": {"preprod_databases", "read_helpers"},
        "desk": {"house_required"},
        "install": {"tooling_is_checkout", "claude_image"},
        "tone": {"strict_repos", "hook"},
        "commit_text": {"hook", "strict_clones", "strict_repo_ids"},
    }
    for path in ("production.preprod_databases", "production.read_helpers", "desk.house_required",
                 "install.tooling_is_checkout", "install.claude_image", "tone.strict_repos",
                 "tone.hook", "commit_text.hook", "commit_text.strict_clones"):
        assert siteconfig.get(path) is None, path
        assert siteconfig.get(path, "the caller's default") == "the caller's default", path


# Every key the code reads with get(), found by reading the code. A key read somewhere and
# missing from _SHAPES would be refused in a site file as a key the section does not take.
READ_KEY = re.compile(
    r"""(?:siteconfig|_siteconfig)\.get\(\s*["']([a-z_]+)\.([a-z_]+)["']"""
    r"""|\bget\(\s*["']([a-z_]+)\.([a-z_]+)["']""")


def test_every_key_the_code_reads_is_a_key_its_section_takes():
    repo = WORK.parent
    files = [path for folder in ("work", "desk", "scripts") for path in (repo / folder).rglob("*.py")
             if "tests" not in path.parts] + [repo / "install.py"]
    read = set()
    for path in files:
        for found in READ_KEY.finditer(path.read_text(encoding="utf-8")):
            section, key = (found.group(1), found.group(2)) if found.group(1) else (
                found.group(3), found.group(4))
            if section in siteconfig._SHAPES:
                read.add((section, key))
    assert len(read) >= 20, sorted(read)
    for section, key in sorted(read):
        assert key in siteconfig._SHAPES[section], "%s.%s" % (section, key)
    # The two hooks a site asks for are read through a table in the installer.
    for section, key in (("tone", "hook"), ("commit_text", "hook")):
        assert key in siteconfig._SHAPES[section]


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


def test_a_section_of_the_sites_own_is_kept_and_never_checked(home):
    write_site(home, {"house": {"rules": ["a", 1, None], "": 4}, "note": 3,
                      "Widgets": {"hosts": ["", 7]}})
    site = siteconfig.load()
    assert site["house"] == {"rules": ["a", 1, None], "": 4}
    assert site["note"] == 3
    assert site["Widgets"] == {"hosts": ["", 7]}
    assert site["tracker"]["kind"] == "none"
    assert site["production"]["hosts"] == []
    assert siteconfig.get("house.rules") == ["a", 1, None]
    assert siteconfig.get("house.area", "fallback") == "fallback"


# The site file must not lose protection to a typo. Each of these was measured loading
# without complaint and leaving the gate with no production hosts.

MEASURED_TYPOS = {
    "the key spelled host": ('{"production": {"host": ["prodhost"]}}', "'host'"),
    "the section spelled Production": ('{"Production": {"hosts": ["prodhost"]}}',
                                       "'Production'"),
    "hosts holding an empty string": ('{"production": {"hosts": [""]}}', "production.hosts"),
    "hosts holding spaces": ('{"production": {"hosts": [" "]}}', "production.hosts"),
    "the production section twice": (
        '{"production": {"hosts": ["prodhost"]}, "tracker": {"kind": "ado"}, '
        '"production": {}}', "'production' twice"),
}


@pytest.mark.parametrize("text,named", list(MEASURED_TYPOS.values()), ids=list(MEASURED_TYPOS))
def test_each_measured_typo_raises_and_is_never_a_site_with_no_hosts(home, text, named):
    assert json.loads(text) is not None    # every one of them is valid JSON
    path = write_site(home, text)
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert named in str(caught.value) and str(path) in str(caught.value)
    with pytest.raises(siteconfig.SiteConfigError):
        siteconfig.get("production.hosts", [])


UNKNOWN_KEYS = [("production", "host"), ("production", "Hosts"), ("production", "extra"),
                ("tracker", "area"), ("tracker", "organisation"), ("catalog", "repository"),
                ("desk", "house"), ("canvas", "path"), ("install", "checkout"),
                ("tone", "strict"), ("commit_text", "clones")]


@pytest.mark.parametrize("section,key", UNKNOWN_KEYS, ids=["%s.%s" % pair for pair in UNKNOWN_KEYS])
def test_a_key_a_known_section_does_not_take_raises_naming_it_and_the_keys_it_takes(
        home, section, key):
    whole = json.loads(json.dumps(FULL_SITE))
    whole.setdefault(section, {})[key] = ["anything"]
    path = write_site(home, whole)
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    message = str(caught.value)
    assert "%s has no key %r" % (section, key) in message and str(path) in message
    assert "the keys %s takes are %s" % (section, ", ".join(siteconfig._SHAPES[section])) in message
    siteconfig.pin(site={section: {key: 1}}, home=home)
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.get("tracker.kind")
    assert "the pinned site: %s has no key %r" % (section, key) in str(caught.value)


def test_the_unknown_key_message_reads_as_a_whole(home):
    path = write_site(home, {"production": {"host": ["prodhost"]}})
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert str(caught.value) == (
        "the site file %s: production has no key 'host', so it would be read as nothing; "
        "the keys production takes are hosts, always, preprod_hosts, refused_schemas, "
        "preprod_databases, read_helpers" % (path,))


@pytest.mark.parametrize("written,meant", [
    ("Production", "production"), ("PRODUCTION", "production"), ("Tracker", "tracker"),
    (" production", "production"), ("Commit_Text", "commit_text"), ("Tone", "tone"),
    ("INSTALL", "install")])
def test_a_known_section_in_another_case_raises_and_says_how_it_is_spelled(home, written, meant):
    path = write_site(home, {written: {}, "tracker": {"kind": "ado"}})
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert str(caught.value) == (
        "the site file %s: the section %r must be spelled %r, exactly and in lower case; "
        "as it is written nothing in it would be read" % (path, written, meant))


BLANKS = [
    ({"production": {"hosts": ["prodhost", ""]}}, "production.hosts", "a list holding an empty string"),
    ({"production": {"hosts": ["  "]}}, "production.hosts", "a list holding a string of spaces only"),
    ({"production": {"preprod_hosts": ["\t"]}}, "production.preprod_hosts", "a list holding a string of spaces only"),
    ({"production": {"refused_schemas": [""]}}, "production.refused_schemas", "a list holding an empty string"),
    ({"production": {"always": {"": ["locked"]}}}, "production.always", "an object with a blank key"),
    ({"production": {"always": {"warehouse": [" "]}}}, "production.always", "an object whose 'warehouse' is a list holding a string of spaces only"),
    ({"production": {"preprod_databases": {" ": "main"}}}, "production.preprod_databases", "an object with a blank key"),
    ({"tracker": {"project_team": {"": "Team"}}}, "tracker.project_team", "an object with a blank key"),
    ({"tracker": {"no_unattended_move": [""]}}, "tracker.no_unattended_move", "a list holding an empty string"),
    ({"catalog": {"targets": ["prodhost", " "]}}, "catalog.targets", "a list holding a string of spaces only"),
    ({"tone": {"strict_repos": [""]}}, "tone.strict_repos", "a list holding an empty string"),
    ({"commit_text": {"strict_clones": [" "]}}, "commit_text.strict_clones", "a list holding a string of spaces only"),
    ({"commit_text": {"strict_repo_ids": [""]}}, "commit_text.strict_repo_ids", "a list holding an empty string"),
]


@pytest.mark.parametrize("site,key,found", BLANKS, ids=["%s-%d" % (row[1], n) for n, row in enumerate(BLANKS)])
def test_a_blank_entry_in_a_list_or_a_blank_key_in_an_object_raises(home, site, key, found):
    siteconfig.pin(site=site, home=home)
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert "%s must be" % key in str(caught.value)
    assert str(caught.value).endswith("found " + found)


# The keys with no default are typed as well. Each row is a site and the key it gets wrong.
WRONG_NEW_TYPES = [
    ({"production": {"preprod_databases": ["warehouse"]}}, "production.preprod_databases"),
    ({"production": {"preprod_databases": {"warehouse": 5}}}, "production.preprod_databases"),
    ({"desk": {"house_required": "yes"}}, "desk.house_required"),
    ({"desk": {"house_required": None}}, "desk.house_required"),
    ({"desk": {"house_required": 1}}, "desk.house_required"),
    ({"install": {"tooling_is_checkout": "true"}}, "install.tooling_is_checkout"),
    ({"install": {"claude_image": 5}}, "install.claude_image"),
    ({"install": {"claude_image": ["D:/tools/claude.exe"]}}, "install.claude_image"),
    ({"tone": {"strict_repos": "Alpha"}}, "tone.strict_repos"),
    ({"tone": {"strict_repos": None}}, "tone.strict_repos"),
    ({"tone": {"strict_repos": ["Alpha", 3]}}, "tone.strict_repos"),
    ({"tone": {"hook": "true"}}, "tone.hook"),
    ({"tone": None}, "tone"),
    ({"commit_text": {"hook": 0}}, "commit_text.hook"),
    ({"commit_text": {"strict_clones": "D:/clone"}}, "commit_text.strict_clones"),
    ({"commit_text": {"strict_repo_ids": {"id": "x"}}}, "commit_text.strict_repo_ids"),
    ({"commit_text": []}, "commit_text"),
]


@pytest.mark.parametrize("site,key", WRONG_NEW_TYPES,
                         ids=["%s-%d" % (key, n) for n, (_, key) in enumerate(WRONG_NEW_TYPES)])
def test_a_key_with_no_default_is_typed_like_the_rest(home, site, key):
    path = write_site(home, site)
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert key + " must be" in str(caught.value) and str(path) in str(caught.value)


def test_the_keys_with_no_default_load_when_they_are_right(home):
    site = {"production": {"hosts": ["prodhost"], "preprod_hosts": ["prodhost"],
                           "preprod_databases": {"prodhost": "main"}},
            "desk": {"house_required": True},
            "install": {"tooling_is_checkout": False, "claude_image": "D:/tools/claude.exe"},
            "tone": {"strict_repos": ["Alpha"], "hook": True},
            "commit_text": {"hook": False, "strict_clones": ["D:/clone"],
                            "strict_repo_ids": ["abc"]}}
    write_site(home, site)
    loaded = siteconfig.load()
    for section, keys in site.items():
        for key, value in keys.items():
            assert loaded[section][key] == value, (section, key)
    assert siteconfig.get("install.claude_image") == "D:/tools/claude.exe"
    assert siteconfig.get("install.claude_image") != siteconfig.get("install.python")
    # A null where text or null is taken is a setting left unset.
    write_site(home, {"install": {"claude_image": None}})
    assert siteconfig.get("install.claude_image") is None


REPEATS = {
    "at the top": '{"tracker": {"kind": "ado"}, "tracker": {"kind": "none"}}',
    "inside a section": '{"production": {"hosts": ["prodhost"], "hosts": []}}',
    "deep in an object": '{"production": {"always": {"warehouse": ["a"], "warehouse": []}}}',
    "in a section of the site's own": '{"house": {"rule": 1, "rule": 2}}',
}


@pytest.mark.parametrize("text", list(REPEATS.values()), ids=list(REPEATS))
def test_a_key_written_twice_raises_at_any_depth(home, text):
    path = write_site(home, text)
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert "twice in one object" in str(caught.value) and str(path) in str(caught.value)
    assert "is not valid JSON" not in str(caught.value)


def test_the_repeated_key_message_reads_as_a_whole(home):
    path = write_site(home, '{"production": {"hosts": ["a"]}, "production": {}}')
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert str(caught.value) == (
        "the site file %s names the key 'production' twice in one object, and only the "
        "last of the two would be read, so which was meant cannot be told" % (path,))


def test_the_same_key_in_two_different_objects_is_not_a_repeat(home):
    write_site(home, {"tone": {"hook": True}, "commit_text": {"hook": False},
                      "house": {"hook": 1}})
    assert siteconfig.get("tone.hook") is True and siteconfig.get("commit_text.hook") is False


# A site machine that lost its site file is not a machine with no site.

def test_a_missing_site_file_beside_a_site_folder_that_holds_files_raises(home):
    folder = siteconfig.site_dir()
    (folder / "reference").mkdir(parents=True)
    siteconfig.reload()
    # An empty site folder, or one holding only empty folders, is not a site.
    assert siteconfig.load() == CONTRACT_DEFAULTS
    (folder / "reference" / "deploys.md").write_text("how a deploy goes\n", encoding="utf-8")
    siteconfig.reload()
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert str(caught.value) == (
        "the site file %s is missing, while the site folder %s is there and holds files. "
        "That is a machine whose site file was lost and not a machine with no site, so it "
        "is not read as one with no production hosts" % (site_path(home), folder))
    with pytest.raises(siteconfig.SiteConfigError):
        siteconfig.get("production.hosts", [])
    # The file put back, the machine reads as the site it is.
    write_site(home, {"production": {"hosts": ["prodhost"]}})
    assert siteconfig.get("production.hosts") == ["prodhost"]


def test_a_file_at_the_top_of_the_site_folder_counts_too(home):
    siteconfig.site_dir().mkdir(parents=True)
    (siteconfig.site_dir() / "house.md").write_text("the house rules\n", encoding="utf-8")
    siteconfig.reload()
    with pytest.raises(siteconfig.SiteConfigError) as caught:
        siteconfig.load()
    assert "is missing, while the site folder" in str(caught.value)


def test_a_pinned_site_is_not_asked_about_the_site_folder(home):
    siteconfig.site_dir().mkdir(parents=True)
    (siteconfig.site_dir() / "house.md").write_text("the house rules\n", encoding="utf-8")
    siteconfig.pin(site={}, home=home)
    assert siteconfig.load() == CONTRACT_DEFAULTS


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


# The company's own site folder, when somebody names it.

SITE_FOLDER_ENV = "WORK_TEST_SITE_FOLDER"


def test_the_company_site_file_passes_the_check_when_its_folder_is_named(tmp_path):
    """Skips unless WORK_TEST_SITE_FOLDER names the company's site folder.

    The check on a site file is strict, and the one file it must never refuse by mistake
    is the real one, which is kept outside this repository. With the variable set, that
    folder's site.json is copied to a home under tmp_path and loaded by a child with no pin
    at all, the way an installed hook loads it. The copy is the one read of a real file,
    and it is the one file the real paths guard lets through for it.
    """
    named = os.environ.get(SITE_FOLDER_ENV)
    if not named:
        pytest.skip("set %s to the company site folder to check its site.json" % SITE_FOLDER_ENV)
    source = Path(named) / "site.json"
    with real_paths_guard.allowing(source):
        text = source.read_text(encoding="utf-8-sig")
    own_home = tmp_path / "child-home"
    write_site(own_home, text)
    done = run_child(own_home)
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout)
    assert seen["site_file"] == str(site_path(own_home))
    assert seen["kind"] != "none" and seen["hosts"], seen
    # And every key it sets inside a known section is one that section takes.
    site = json.loads(text)
    for section, keys in siteconfig._SHAPES.items():
        assert set(site.get(section, {})) <= set(keys), section
