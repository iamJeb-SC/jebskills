"""The skill text and the tracker modules, held to what a machine with no employer needs.

Nothing here imports ado_write or tracker, because both import the tone lint from the home
folder the suite is pinned to and these checks have to run on a machine that has no such
folder. The door in tracker.py is read as source instead. The identifier names below are
the reason this file may hold them: everything under tests keeps its company strings.
"""

import ast
import os
import re
from pathlib import Path

import pytest

from . import real_paths_guard

WORK = Path(__file__).resolve().parent.parent
SKILL = WORK / "SKILL.md"
PROFILES = sorted((WORK / "profiles").glob("*.md"))
REFERENCE = sorted((WORK / "reference").glob("*.md"))
MODULES = [WORK / "ado_read.py", WORK / "ado_write.py", WORK / "tracker.py"]
SKILL_TEXT = [SKILL] + PROFILES + REFERENCE

# Where the company keeps its own site folder on the work machine. It exists nowhere else,
# and it sits in a checkout the real paths guard keeps every test out of, so the one test
# that reads it runs only when SITE_FOLDER_ENV names the site folder to read.
SITE_REFERENCE = Path("C:/Git/PowerBI/_Tooling/jebskills-site/reference")
SITE_FOLDER_ENV = "WORK_TEST_SITE_FOLDER"

# What SKILL.md weighed, with the CRLF line ends a checkout gives it on Windows, after three
# more rare branches moved into reference/ on 2026-12-10. It may not grow past that.
SKILL_BYTES = 17981

IDENTIFIERS = re.compile(
    r"jon\.eberly|sevencorners|prddb09|sdproddw|scprod|aqprodintegrations|prdsql"
    r"|\be20\b|\be21\b|\be50\b|Cornerstone|Axis Code|Business Intelligence"
    r"|Platform Engineering|\bcust\b|C:[\\/]+Git|C:[\\/]+Users|_Tooling", re.I)

TOOLING_SENTENCE = (
    "`<tooling>` stands for the tooling folder: read `install.tooling_root` from "
    "`~/.claude/hooks/work/site.json` once and write the literal absolute path in every "
    "command, because the gate refuses a command whose path holds a variable.")

# Files a pointer may name that are not reference files.
NOT_REFERENCE = {"SKILL.md", "README.md", "recon-facts.md"}


def read(path):
    return path.read_text(encoding="utf-8")


def hits(path):
    text = read(path)
    return ["%s:%d: %s" % (path.name, text.count("\n", 0, found.start()) + 1, found.group(0))
            for found in IDENTIFIERS.finditer(text)]


def test_no_employer_identifier_is_left_in_the_code_or_the_skill_text():
    assert len(PROFILES) == 3 and len(REFERENCE) >= 10
    for path in MODULES + SKILL_TEXT:
        assert path.is_file(), path
    found = [hit for path in MODULES + SKILL_TEXT for hit in hits(path)]
    assert found == []
    # The control: the same pattern over a file that is meant to keep its company strings.
    assert len(hits(WORK / "tests" / "test_ado_write.py")) > 20
    # And over the two halves of the pattern that are easy to get wrong, a word boundary
    # and a path written with either slash.
    for sample in ("schema cust on", "the E21 instance", r"C:\Git\x", "C:/Users/x",
                   "_tooling/work"):
        assert IDENTIFIERS.search(sample), sample
    for sample in ("customer", "the gate", "site/reference"):
        assert not IDENTIFIERS.search(sample), sample


def test_skill_md_is_no_larger_than_it_was():
    raw = SKILL.read_bytes().replace(b"\r\n", b"\n")
    # Counted with CRLF line ends whatever this checkout holds, which is the larger of the
    # two forms and the one the limit was measured in.
    assert len(raw.replace(b"\n", b"\r\n")) <= SKILL_BYTES
    assert len(raw) < SKILL_BYTES


def test_the_skill_says_the_three_things_a_machine_with_no_employer_needs_once():
    text = read(SKILL)
    assert text.count(TOOLING_SENTENCE) == 1
    assert text.count("`~/.claude/hooks/work/site/reference/<name>.md`") == 1
    assert "present only where a site folder was installed and skipped where it is not" in text
    # No tracker is said once, near the top, before the first section.
    opening = text.split("\n## ", 1)[0]
    assert opening.count("No tracker: ") == 1 and text.count("No tracker: ") == 1
    said = [line for line in opening.split("\n") if line.startswith("No tracker: ")][0]
    for part in ("`tracker.kind` in that site file is `none`",
                 "the key is a slug",
                 "every `ado_read` or `ado_write` call named in the skill is made on "
                 "`tracker` under the same name",
                 "the item is a notes file whose path each call prints",
                 "(sprint, state, assignment, the tracker's own comment format)",
                 "are skipped or recorded as the module does"):
        assert part in said, part
    # A missing site file is no longer a way of having no tracker. It means the installer
    # was never run, which test_missing_site_file_text.py holds the skill to saying.
    assert "the file is missing" not in said


def test_every_reference_file_the_skill_text_points_at_exists():
    held = {path.name for path in REFERENCE}
    pointed = set()
    for path in [SKILL] + PROFILES:
        pointed |= set(re.findall(r"`reference/([A-Za-z0-9_-]+\.md)`", read(path)))
    assert len(pointed) >= 9
    assert pointed <= held, sorted(pointed - held)
    # A reference file names its neighbours bare, and those have to be there as well.
    for path in REFERENCE:
        text = re.sub(r"site reference `[^`]+`", "", read(path))
        for name in re.findall(r"`([A-Za-z0-9_-]+\.md)`", text):
            assert name in held or name in NOT_REFERENCE, (path.name, name)
        # A block moved out of the skill keeps its pointers as the skill wrote them.
        for name in re.findall(r"`reference/([A-Za-z0-9_-]+\.md)`", text):
            assert name in held, (path.name, name)
    # Every reference file is reached from the skill or from a neighbour.
    named = set(pointed)
    for path in REFERENCE:
        named |= set(re.findall(r"`([A-Za-z0-9_-]+\.md)`", read(path)))
        named |= set(re.findall(r"`reference/([A-Za-z0-9_-]+\.md)`", read(path)))
    assert held <= named, sorted(held - named)


def site_references():
    found = set()
    for path in SKILL_TEXT:
        found |= set(re.findall(r"site reference `([A-Za-z0-9_-]+\.md)`", read(path)))
    return found


def test_a_site_reference_is_never_a_file_in_this_package():
    pointed = site_references()
    assert pointed == {"repositories.md", "salesforce.md"}
    held = {path.name for path in REFERENCE}
    assert not pointed & held
    # The two files about the employer's own systems moved out with them.
    assert not {"cornerstone.md", "salesforce.md"} & held
    # Nothing in the package points at a site reference by the path of an ordinary one.
    for path in SKILL_TEXT:
        for name in pointed:
            assert "`reference/%s`" % name not in read(path), (path.name, name)


def test_every_site_reference_exists_in_the_company_site_folder():
    """Skips unless WORK_TEST_SITE_FOLDER names the company's site folder.

    That folder is not part of this repository, and where it sits on the work machine the
    real paths guard refuses every read, so left alone this skips on every machine. To run
    it, set the variable to the site folder, for example the jebskills-site folder beside
    the old tooling. The test then reads one file there, reference/repositories.md, which
    is the one file the guard lets through, and only for this read.
    """
    named = os.environ.get(SITE_FOLDER_ENV)
    if not named:
        reference = SITE_REFERENCE
        if real_paths_guard.refuses(reference) or not reference.is_dir():
            pytest.skip("the company site folder cannot be read from a test; set %s to the "
                        "folder to check it" % SITE_FOLDER_ENV)
    else:
        reference = Path(named) / "reference"
        assert reference.is_dir(), "%s names %s, which has no reference folder" % (
            SITE_FOLDER_ENV, named)
    for name in sorted(site_references()):
        assert (reference / name).is_file(), name
    # repositories.md is the way in to the one site reference the skill cannot name,
    # because its file name is itself on the identifier list.
    with real_paths_guard.allowing(reference / "repositories.md"):
        way_in = read(reference / "repositories.md")
    assert "`cornerstone.md`" in way_in
    assert (reference / "cornerstone.md").is_file()


def door_table():
    """DOORS as tracker.py writes it, and the functions it decorates as doors, from source."""
    tree = ast.parse(read(WORK / "tracker.py"))
    table, decorated = None, {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "DOORS" for target in node.targets):
            table = ast.literal_eval(node.value)
        if isinstance(node, ast.FunctionDef):
            for decorator in node.decorator_list:
                if (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Name)
                        and decorator.func.id == "_door"):
                    decorated[node.name] = decorator.args[0].id
    return table, decorated


def test_the_door_holds_every_ado_function_the_skill_text_names_and_no_other():
    named = set()
    for path in SKILL_TEXT:
        named |= {(module, name) for module, name in
                  re.findall(r"\b(ado_read|ado_write)\.([A-Za-z_]+)", read(path))
                  if name != "py"}
    table, decorated = door_table()
    in_table = {(module, name) for module, names in table.items() for name in names}
    assert named == in_table
    assert decorated == {name: module for module, name in in_table}
    # Each of them is a real function of the module it is said to belong to.
    for module, name in sorted(in_table):
        source = ast.parse(read(WORK / ("%s.py" % module)))
        assert name in {node.name for node in source.body if isinstance(node, ast.FunctionDef)}


def test_the_door_itself_imports_nothing_that_starts_a_process_or_opens_a_url():
    tree = ast.parse(read(WORK / "tracker.py"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        if isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert not imported & {"subprocess", "urllib", "socket", "http", "webbrowser",
                           "multiprocessing", "ctypes"}
    assert {"ado_read", "ado_write", "run_record", "siteconfig"} <= imported
