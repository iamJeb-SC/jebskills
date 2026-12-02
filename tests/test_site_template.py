"""The starter site folder in site-template, which SETUP.md tells a reader to copy and fill
in: it names every key a site folder may set, it installs, and installed as shipped it is
the machine with no site."""

import json

import pytest

import siteconfig
from install_helpers import BASELINE, ROOT, entries_of, installed, run, site_of

TEMPLATE = ROOT / "site-template"

# What a key holds when nobody has answered it. A flag the code reads as unset is written
# out as false, so the reader sees there is something to turn on.
UNANSWERED = (None, False, [], {}, "none")


def template_site():
    return json.loads((TEMPLATE / "site.json").read_text(encoding="utf-8"))


def refused(home, *extra):
    """Run, expect a refusal, and return what it said."""
    with pytest.raises(SystemExit) as stopped:
        run(home, *extra)
    assert stopped.value.code not in (0, None)
    return str(stopped.value)


def test_the_template_names_every_key_a_site_folder_may_set():
    """A key added to the code and left out of the starter is a key nobody is asked about."""
    expected = {section: set(keys) for section, keys in siteconfig._SHAPES.items()
                if section != "install"}

    assert {section: set(keys) for section, keys in template_site().items()} == expected


def test_the_template_answers_nothing():
    for section, keys in template_site().items():
        for key, value in keys.items():
            assert value in UNANSWERED, (section, key, value)
            if key in siteconfig.DEFAULTS.get(section, {}):
                assert value == siteconfig.DEFAULTS[section][key], (section, key, value)


def test_the_folder_holds_only_what_setup_md_describes():
    assert sorted(path.relative_to(TEMPLATE).as_posix()
                  for path in TEMPLATE.rglob("*") if path.is_file()) == ["house.md", "site.json"]


def test_the_template_installs_as_the_machine_with_no_site(home, capsys):
    assert run(home, "--site", TEMPLATE) == 0

    out = capsys.readouterr().out
    assert "site: tracker none, 0 production host(s), tooling root %s" % ROOT in out
    # Neither optional hook is wired by a flag that says false.
    assert sorted(entries_of(home), key=str) == sorted(BASELINE, key=str)
    site = site_of(home)
    site.pop("install")
    assert site == template_site()
    assert ((installed(home) / "site" / "house.md").read_bytes()
            == (TEMPLATE / "house.md").read_bytes())

    assert run(home, "--site", TEMPLATE) == 0
    assert "Nothing changed" in capsys.readouterr().out


def test_a_mistyped_key_in_a_copy_of_the_template_is_refused_before_any_write(home, tmp_path):
    copy = tmp_path / "my-site"
    copy.mkdir()
    site = template_site()
    site["production"]["host"] = site["production"].pop("hosts")
    (copy / "site.json").write_text(json.dumps(site, indent=2), encoding="utf-8")

    said = refused(home, "--site", copy)

    assert "production has no key 'host'" in said
    assert "the keys production takes are hosts" in said
    assert list(home.iterdir()) == []
