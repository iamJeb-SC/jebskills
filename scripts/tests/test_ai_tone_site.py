"""Which repositories get ai_tone's strict rules comes from site config.

With no site there are none, so a folder that happens to carry the company repo's name
gets the general findings and nothing else. With the company pin the anchoring is what it
was when the name was written into the code. A site that cannot be read never stops the
lint: the general rules still run and one line on stderr says the strict ones did not.
"""

import io
import json
import os
import shutil
import sys

import pytest

import ai_tone
import ai_tone_hook
import siteconfig
from ai_tone import BLOCK, WARN

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK = os.path.join(SCRIPTS, "ai_tone_hook.py")
CLI = os.path.join(SCRIPTS, "ai_tone.py")

CS = "C:/Git/Cornerstone/"
OTHER = "C:/Git/Other/"

JSDOC = "/**\n * Returns the thing.\n */\nexport function thing() {}\n"
STRICT_JSDOC_LABEL = ("JSDoc block; the default is no comment, JSDoc included "
                      "(this repository's CLAUDE.md, docs/standards/comments.md)")
GENERIC_JSDOC_LABEL = "JSDoc block; check it carries something the signature cannot"
UNREADABLE = "ai_tone: the site file could not be read, so no repository got the strict rules and only the general rules ran: "


def adr(words):
    body = " ".join("word%d" % i for i in range(words))
    return "---\nid: 0099\ntitle: T\nstatus: proposed\n---\n\n# 0099. T\n\n## Decision\n\n" + body + "\n"


# Inputs the strict rules treat differently from the general ones: a relative path, the
# mode the hook would pick for it, and the text.
CASES = [
    ("apps/hcrm/lib/thing.ts", "code", JSDOC),
    ("apps/hcrm/lib/thing.test.ts", "code", JSDOC),
    ("apps/hcrm/prisma/sql/seed.sql", "code", "-- seed.sql\n-- task 95182: adds the rows\nINSERT INTO t VALUES (1);\n"),
    ("apps/hcrm/lib/a.ts", "code", "// AB#95173 fixed here\nconst a = 1;\n"),
    ("apps/hcrm/lib/dash.ts", "code", "const s = '\u2014';\n"),
    ("packages/advisor/src/copy.tsx", "code", "const a = 'AI-generated overview';\n"),
    ("apps/hcrm/lib/dense.ts", "code", "// first note\n// second note\n" + "\n".join("const v%d = %d;" % (i, i) for i in range(20)) + "\n"),
    ("apps/hcrm/test/integration/a.integration.test.ts", "code", "class RolledBack extends Error {}\n" + "\n".join("const v%d = %d;" % (i, i) for i in range(210)) + "\n"),
    ("docs/decisions/0099-t.md", "doc", adr(520)),
    ("docs/decisions/0098-t.md", "doc", adr(100).replace("## Decision", "## Rationale")),
    ("docs/how-to/do-a-thing.md", "doc", adr(650)),
]


def hook_run(tool, path, **tool_input):
    payload = {"tool_name": tool, "tool_input": dict(tool_input, file_path=path)}
    old_in, old_out = sys.stdin, sys.stdout
    sys.stdin = io.StringIO(json.dumps(payload))
    sys.stdout = io.StringIO()
    try:
        ai_tone_hook.main()
        raw = sys.stdout.getvalue()
    finally:
        sys.stdin, sys.stdout = old_in, old_out
    return json.loads(raw) if raw.strip() else {}


def decision(out):
    if out.get("decision") == "block":
        return BLOCK
    return WARN if "hookSpecificOutput" in out else None


def labels(findings):
    return [(f[0], f[2]) for f in findings]


@pytest.fixture
def strict_checkout(tmp_path):
    """A checkout of the strict repository under tmp, as a prefix that ends in a slash.

    The folder has the name the company pin lists and a .git entry, which is what makes a
    folder on disk a checkout, and it holds the helpers folder the integration test rule
    reads its names from. The rules that read a checkout read this one, so no test here
    opens a real checkout of that name, which exists on the machine the pin was written on
    and nowhere else.
    """
    root = tmp_path / "Cornerstone"
    helpers = root / "apps" / "hcrm" / "test" / "helpers"
    helpers.mkdir(parents=True)
    (root / ".git").write_text("gitdir: nowhere\n", encoding="utf-8")
    (helpers / "errors.ts").write_text(
        "export class RolledBack extends Error {}\nexport function onlyInThisCheckout() {}\n",
        encoding="utf-8")
    return str(root).replace("\\", "/") + "/"


def hook_child(child, path, content, **kwargs):
    payload = {"tool_name": "Write", "tool_input": {"file_path": path, "content": content}}
    done = child([kwargs.pop("hook", HOOK)], stdin=json.dumps(payload), **kwargs)
    assert done.returncode == 0, done
    return (json.loads(done.stdout) if done.stdout.strip() else {}), done.stderr


# The key itself.


def test_the_tone_section_loads_from_a_pin_and_from_a_site_file_and_is_checked(pin, tmp_path):
    """tone used to be a section site config did not know, loaded untouched whatever it
    held. It is a known section now, so its keys are closed and typed, and a section of a
    site's own is what still loads untouched."""
    assert siteconfig.load()["tone"] == {"strict_repos": ["Cornerstone"]}
    assert siteconfig.get("tone.strict_repos", []) == ["Cornerstone"]
    target = tmp_path / "home" / ".claude" / "hooks" / "work"
    target.mkdir(parents=True)
    (target / "site.json").write_text(json.dumps({"tone": {"strict_repos": ["Alpha", "Beta"]}, "tracker": {"kind": "ado"}, "house": {"rules": ["a", 3]}}), encoding="utf-8")
    pin(site=None, home=tmp_path / "home")
    assert siteconfig.get("tone.strict_repos", []) == ["Alpha", "Beta"]
    assert siteconfig.get("tracker.kind") == "ado"
    assert siteconfig.get("house.rules") == ["a", 3]
    for wrong in ({"strict_repos": ["Alpha", 3]}, {"strict_repo": ["Alpha"]}):
        (target / "site.json").write_text(json.dumps({"tone": wrong}), encoding="utf-8")
        siteconfig.reload()
        with pytest.raises(siteconfig.SiteConfigError):
            siteconfig.get("tone.strict_repos", [])


def test_the_hobby_default_is_no_strict_repo(pin, capsys):
    pin(site={})
    assert siteconfig.get("tone.strict_repos", []) == []
    assert ai_tone.strict_repos() == ()
    assert ai_tone.strict_repo_root(CS + "apps/x.ts") is None
    assert not ai_tone.is_strict_repo(CS + "apps/x.ts")
    assert capsys.readouterr().err == ""


# Hobby mode: the company repo's name means nothing.


@pytest.mark.parametrize("rel,mode,text", CASES, ids=[c[0] for c in CASES])
def test_hobby_mode_gives_a_folder_with_the_company_name_only_the_general_findings(pin, strict_checkout, rel, mode, text):
    strict = ai_tone.scan_path(text, strict_checkout + rel, mode)
    pin(site={})
    hobby = ai_tone.scan_path(text, strict_checkout + rel, mode)
    elsewhere = ai_tone.scan_path(text, OTHER + rel, mode)
    assert hobby == elsewhere, (hobby, elsewhere)
    assert hobby != strict, "the case does not tell the strict rules from the general ones"
    assert ai_tone.doc_kind(strict_checkout + rel) is None
    assert hook_run("Write", strict_checkout + rel, content=text) == hook_run("Write", OTHER + rel, content=text)


def test_hobby_mode_findings_named(pin):
    pin(site={})
    assert labels(ai_tone.scan_path(JSDOC, CS + "apps/hcrm/lib/thing.ts", "code")) == [(WARN, GENERIC_JSDOC_LABEL)]
    assert ai_tone.scan_path("// task 95182\nconst a = 1;\n", CS + "apps/hcrm/lib/a.ts", "code") == []
    assert labels(ai_tone.scan_path("const s = '\u2014';\n", CS + "apps/hcrm/lib/a.ts", "code")) == [(BLOCK, "em dash")]
    assert ai_tone.scan_doc(adr(520), CS + "docs/decisions/0099-t.md") == []
    assert decision(hook_run("Write", CS + "apps/hcrm/lib/thing.ts", content=JSDOC)) == WARN


def test_hobby_mode_ignores_a_real_checkout_with_the_company_name(pin, tmp_path):
    root = tmp_path / "Cornerstone"
    (root / "apps").mkdir(parents=True)
    (root / ".git").write_text("gitdir: nowhere\n", encoding="utf-8")
    path = str(root / "apps" / "thing.ts")
    assert ai_tone.is_strict_repo(path)
    assert (BLOCK, STRICT_JSDOC_LABEL) in labels(ai_tone.scan_path(JSDOC, path, "code"))
    pin(site={})
    assert not ai_tone.is_strict_repo(path)
    assert labels(ai_tone.scan_path(JSDOC, path, "code")) == [(WARN, GENERIC_JSDOC_LABEL)]


def test_hobby_mode_through_the_hook_as_a_child_process(child, company_site):
    out, err = hook_child(child, CS + "apps/hcrm/lib/thing.ts", JSDOC, site={})
    assert decision(out) == WARN and GENERIC_JSDOC_LABEL in out["hookSpecificOutput"]["additionalContext"], out
    assert err == ""
    out, err = hook_child(child, CS + "apps/hcrm/lib/thing.ts", JSDOC, site=company_site)
    assert decision(out) == BLOCK and STRICT_JSDOC_LABEL in out["reason"], out
    assert err == ""
    out, err = hook_child(child, OTHER + "docs/guide.md", "A dash \u2014 here.\n", site={})
    assert decision(out) == BLOCK and "em dash" in out["reason"], out


def test_the_cli_follows_the_site_too(child, company_site, tmp_path):
    root = tmp_path / "Cornerstone-ab-tone"
    (root / "apps").mkdir(parents=True)
    (root / ".git").write_text("gitdir: nowhere\n", encoding="utf-8")
    path = root / "apps" / "a.test.ts"
    path.write_text(JSDOC, encoding="utf-8")
    done = child([CLI, str(path)], site=company_site)
    assert done.returncode == 1 and "JSDoc block in a test file" in done.stdout, done
    done = child([CLI, str(path)], site={})
    assert done.returncode == 0 and GENERIC_JSDOC_LABEL in done.stdout, done


# The company pin: the anchoring the name had when it was written into the code.


def test_the_company_name_is_anchored_as_it_was():
    assert ai_tone.strict_repos() == ("Cornerstone",)
    yes = [
        "C:/Git/Cornerstone/apps/x.ts",
        "c:\\git\\cornerstone\\apps\\x.ts",
        "C:/Git/.worktrees/Cornerstone-ab-95073/apps/x.ts",
        "C:/Git/.worktrees/Cornerstone-ab-95073-wavec/packages/x.ts",
        "C:/Git/.worktrees/cornerstone-95073/docs/x.md",
        "D:/elsewhere/CORNERSTONE/.github/x.yml",
    ]
    no = [
        "C:/Git/cornerstone-insurance/apps/x.ts",
        "C:/Git/CornerstoneOld/apps/x.ts",
        "C:/Git/cornerstone-notes/apps/x.ts",
        "C:/Git/Cornerstone-ab/apps/x.ts",
        "C:/Git/Cornerstone-12a/apps/x.ts",
        "C:/Git/Other/docs/cornerstone/x.md",
        "C:/Git/.worktrees/Cornerstone-ab-0000000-nowhere/model/x.tmdl",
        "C:/Git/Other/apps/x.ts",
        "Cornerstone/apps/x.ts",
        "",
        None,
    ]
    for path in yes:
        assert ai_tone.is_strict_repo(path), path
    for path in no:
        assert not ai_tone.is_strict_repo(path), path
    assert ai_tone.strict_repo_root("C:/Git/.worktrees/Cornerstone-ab-95073/apps/x.ts") == "C:/Git/.worktrees/Cornerstone-ab-95073"


def test_a_folder_on_disk_needs_a_git_entry(tmp_path):
    bare = tmp_path / "Cornerstone"
    (bare / "docs").mkdir(parents=True)
    assert not ai_tone.is_strict_repo(str(bare / "docs" / "x.md"))
    (bare / ".git").mkdir()
    assert ai_tone.is_strict_repo(str(bare / "docs" / "x.md"))
    assert ai_tone.is_strict_repo(str(bare / "anything" / "x.md"))


def test_other_names_get_the_same_anchoring(pin, company_site):
    company_site["tone"]["strict_repos"] = ["Alpha", "Beta.Two"]
    pin(site=company_site)
    assert ai_tone.strict_repos() == ("Alpha", "Beta.Two")
    for path in ("C:/x/Alpha/apps/a.ts", "C:/x/alpha-123/docs/a.md", "C:/x/ALPHA-ab-9/packages/a.ts", "C:/x/beta.two/apps/a.ts"):
        assert ai_tone.is_strict_repo(path), path
    for path in ("C:/x/AlphaOld/apps/a.ts", "C:/x/alpha-notes/apps/a.ts", "C:/x/betaXtwo/apps/a.ts", "C:/Git/Cornerstone/apps/a.ts", "C:/x//apps/a.ts"):
        assert not ai_tone.is_strict_repo(path), path
    assert (BLOCK, STRICT_JSDOC_LABEL) in labels(ai_tone.scan_path(JSDOC, "C:/x/Alpha/apps/a.ts", "code"))
    assert labels(ai_tone.scan_path(JSDOC, CS + "apps/a.ts", "code")) == [(WARN, GENERIC_JSDOC_LABEL)]


def test_no_message_names_a_repository(strict_checkout):
    seen = 0
    for rel, mode, text in CASES:
        for finding in ai_tone.scan_path(text, strict_checkout + rel, mode):
            seen += 1
            assert "cornerstone" not in finding[2].lower(), finding
    assert seen >= len(CASES), seen
    assert (BLOCK, STRICT_JSDOC_LABEL) in labels(ai_tone.scan_path(JSDOC, strict_checkout + "apps/hcrm/lib/thing.ts", "code"))


def test_the_helper_names_come_from_the_checkout_being_linted(pin, strict_checkout):
    """The integration test rule reads the names a test must not declare from the helpers
    folder of the checkout the file is in. The two tests above used to reach that folder
    in a real checkout, which answered by whatever it held that day."""
    rel = "apps/hcrm/test/integration/a.integration.test.ts"
    text = "function onlyInThisCheckout() {}\n"
    assert "onlyInThisCheckout" in ai_tone._helper_names(strict_checkout + rel)
    assert "RolledBack" in ai_tone._helper_names(strict_checkout + rel)
    found = ai_tone.scan_path(text, strict_checkout + rel, "code")
    assert any("onlyInThisCheckout" in finding[2] or "onlyInThisCheckout" in finding[3]
               for finding in found), found
    # A checkout of the same name with no helpers folder falls back to the built in names.
    assert "onlyInThisCheckout" not in ai_tone._helper_names("D:/nowhere/Cornerstone/" + rel)
    assert "RolledBack" in ai_tone._helper_names("D:/nowhere/Cornerstone/" + rel)
    pin(site={})
    assert ai_tone.scan_path(text, strict_checkout + rel, "code") == []


# A site that cannot be read never stops the lint.


def test_a_damaged_site_file_leaves_the_general_rules_and_says_so_once(pin, damaged_home, capsys):
    pin(site=None, home=damaged_home)
    with pytest.raises(siteconfig.SiteConfigError):
        siteconfig.load()
    assert ai_tone.strict_repos() == ()
    assert labels(ai_tone.scan_path(JSDOC, CS + "apps/hcrm/lib/thing.ts", "code")) == [(WARN, GENERIC_JSDOC_LABEL)]
    assert labels(ai_tone.scan_path("A dash \u2014 here.\n", CS + "docs/guide.md", "doc")) == [(BLOCK, "em dash")]
    assert decision(hook_run("Write", CS + "docs/guide.md", content="A dash \u2014 here.\n")) == BLOCK
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and err.startswith(UNREADABLE + "the site file "), err
    assert "is not valid JSON" in err, err


def test_a_damaged_site_file_through_the_hook_as_a_child_process(child, damaged_home):
    out, err = hook_child(child, CS + "apps/hcrm/lib/thing.ts", JSDOC + "// a dash \u2014 here\n", site=None, home=damaged_home)
    assert decision(out) == BLOCK and "em dash" in out["reason"], out
    assert GENERIC_JSDOC_LABEL in out["reason"] and STRICT_JSDOC_LABEL not in out["reason"], out
    assert len(err.strip().splitlines()) == 1 and err.startswith(UNREADABLE), err


@pytest.mark.parametrize("value,found", [
    ("Cornerstone", "a string"), (7, "a number"), ({"name": "Cornerstone"}, "an object"),
    (["Cornerstone", 3], "a list holding a number"), (None, "null"),
    (["Cornerstone", " ", ""], "a list holding a string of spaces only")])
def test_a_wrongly_typed_list_gives_no_strict_repo_and_says_so_once(pin, company_site, capsys, value, found):
    """The refusal is site config's own since it began checking this section, so the line
    carries its wording. A null and a list with a blank name in it used to be quiet, the
    one read as a list left out and the other with its blanks dropped; both are refused now."""
    company_site["tone"]["strict_repos"] = value
    pin(site=company_site)
    assert ai_tone.strict_repos() == ()
    assert not ai_tone.is_strict_repo(CS + "apps/x.ts")
    assert labels(ai_tone.scan_path(JSDOC, CS + "apps/x.ts", "code")) == [(WARN, GENERIC_JSDOC_LABEL)]
    err = capsys.readouterr().err
    assert err == UNREADABLE + "the pinned site: tone.strict_repos must be a list of strings, found %s\n" % found, err


@pytest.mark.parametrize("tone", [None, {}, {"strict_repos": []}, {"hook": True}])
def test_a_site_that_names_no_strict_repo_is_quietly_not_strict(pin, company_site, capsys, tone):
    if tone is None:
        del company_site["tone"]
    else:
        company_site["tone"] = tone
    pin(site=company_site)
    assert ai_tone.strict_repos() == ()
    assert not ai_tone.is_strict_repo(CS + "apps/x.ts")
    assert capsys.readouterr().err == ""


# An installed layout, with no pin at all.


def test_an_installed_layout_reads_the_site_file_beside_the_hooks(installed_home):
    def write(path):
        payload = {"tool_name": "Write", "tool_input": {"file_path": path, "content": JSDOC}}
        done = installed_home.run("ai_tone_hook.py", stdin=json.dumps(payload))
        assert done.returncode == 0, done
        return json.loads(done.stdout), done.stderr

    out, err = write("C:/x/Zeta/apps/thing.ts")
    assert decision(out) == WARN and err == "", (out, err)
    installed_home.write_site({"tone": {"strict_repos": ["Zeta"]}})
    out, err = write("C:/x/Zeta/apps/thing.ts")
    assert decision(out) == BLOCK and STRICT_JSDOC_LABEL in out["reason"] and err == "", (out, err)
    out, err = write("C:/x/zeta-ab-1/packages/thing.ts")
    assert decision(out) == BLOCK, out
    out, err = write(CS + "apps/thing.ts")
    assert decision(out) == WARN and err == "", (out, err)
    installed_home.write_site("{ this is not json")
    out, err = write("C:/x/Zeta/apps/thing.ts")
    assert decision(out) == WARN and GENERIC_JSDOC_LABEL in out["hookSpecificOutput"]["additionalContext"], out
    assert len(err.strip().splitlines()) == 1 and err.startswith(UNREADABLE + "the site file "), err
    assert str(installed_home.installed / "site.json") in err, err


# No site config beside the scripts.


def lonely_scripts(tmp_path):
    folder = tmp_path / "lonely" / "scripts"
    folder.mkdir(parents=True)
    for name in ("ai_tone.py", "ai_tone_hook.py"):
        shutil.copy2(os.path.join(SCRIPTS, name), folder / name)
    return folder


def test_with_no_siteconfig_folder_the_hook_still_lints(tmp_path, child):
    hook = str(lonely_scripts(tmp_path) / "ai_tone_hook.py")
    out, err = hook_child(child, OTHER + "docs/guide.md", "A dash \u2014 here.\n", hook=hook)
    assert decision(out) == BLOCK and "em dash" in out["reason"], out
    assert err == ""
    out, err = hook_child(child, CS + "apps/hcrm/lib/thing.ts", JSDOC, hook=hook)
    assert decision(out) == WARN and GENERIC_JSDOC_LABEL in out["hookSpecificOutput"]["additionalContext"], out
    assert err == ""
    out, err = hook_child(child, OTHER + "src/clean.ts", "export const a = 1;\n", hook=hook)
    assert out == {} and err == ""


def test_the_installed_copy_is_found_before_the_repository_copy(tmp_path, child, company_site):
    hook = str(lonely_scripts(tmp_path) / "ai_tone_hook.py")
    installed = tmp_path / "lonely" / "hooks" / "work"
    installed.mkdir(parents=True)
    shutil.copy2(os.path.join(os.path.dirname(SCRIPTS), "work", "siteconfig.py"), installed / "siteconfig.py")
    repo = tmp_path / "lonely" / "work"
    repo.mkdir()
    (repo / "siteconfig.py").write_text("raise RuntimeError('the repository copy was imported')\n", encoding="utf-8")
    out, err = hook_child(child, CS + "apps/hcrm/lib/thing.ts", JSDOC, hook=hook, site=company_site)
    assert decision(out) == BLOCK and STRICT_JSDOC_LABEL in out["reason"], out
    assert err == ""


def test_both_scripts_carry_the_same_loader():
    import inspect

    import ado_note

    assert inspect.getsource(ado_note._load_siteconfig) == inspect.getsource(ai_tone._load_siteconfig)


def test_a_process_that_already_has_site_config_keeps_it_and_its_path(tmp_path, monkeypatch):
    """The gate and the work suite import these scripts with siteconfig already loaded.

    Putting the installed folder at the front of their path would let the installed
    copies of the gate's own modules shadow the ones that process meant to import.
    """
    import ado_note

    beside = tmp_path / "decoy" / "hooks" / "work"
    beside.mkdir(parents=True)
    (beside / "siteconfig.py").write_text("raise RuntimeError('the copy beside the script was imported')\n", encoding="utf-8")
    monkeypatch.setattr(sys, "path", list(sys.path))
    before = list(sys.path)
    for module in (ai_tone, ado_note):
        monkeypatch.setattr(module, "__file__", str(tmp_path / "decoy" / "scripts" / "x.py"))
        assert module._load_siteconfig() is siteconfig
    assert sys.path == before


def test_a_siteconfig_that_cannot_be_imported_does_not_stop_the_hook(tmp_path, child):
    hook = str(lonely_scripts(tmp_path) / "ai_tone_hook.py")
    broken = tmp_path / "lonely" / "hooks" / "work"
    broken.mkdir(parents=True)
    (broken / "siteconfig.py").write_text("this is not python (\n", encoding="utf-8")
    out, err = hook_child(child, CS + "apps/hcrm/lib/thing.ts", JSDOC + "// a dash \u2014 here\n", hook=hook)
    assert decision(out) == BLOCK and "em dash" in out["reason"], out
    assert len(err.strip().splitlines()) == 1 and err.startswith(UNREADABLE + "siteconfig.py could not be imported: "), err
