"""Tests for ai_tone, ai_tone_hook and the lint path of ado_note.

Run with:  py -X utf8 -I ai_tone_test.py

No framework, so the file runs under -I with nothing installed. Each test_* function
asserts and raises on failure; the runner prints pass and fail counts and exits 1 on
any failure. Fixtures that read the Cornerstone checkout are skipped, and counted as
skipped, when that checkout is not present.

The site is pinned before ai_tone is imported, so the result does not depend on the
machine, the user name or an installed site file. The pin is the fixture both suites use,
work/tests/site_fixture.json, plus the one key this lint reads, tone.strict_repos. A hook
or a script started as a child process is pinned through CHILD_ENV, which names a pin file
written to a temp folder.
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.normpath(os.path.join(HERE, os.pardir, "work"))
sys.path.insert(0, HERE)
sys.path.insert(0, WORK)

import siteconfig  # noqa: E402

with open(os.path.join(WORK, "tests", "site_fixture.json"), "r", encoding="utf-8") as _fh:
    FIXTURE = json.load(_fh)
SITE = dict(FIXTURE["site"], tone={"strict_repos": ["Cornerstone"]})
siteconfig.pin(site=SITE, home=FIXTURE["home"])

# siteconfig honours JEBSKILLS_SITE_PIN only while PYTEST_CURRENT_TEST is set too.
PIN_DIR = tempfile.mkdtemp(prefix="tone-test-pin-")
PIN_FILE = os.path.join(PIN_DIR, "pin.json")
with open(PIN_FILE, "w", encoding="utf-8") as _fh:
    json.dump({"home": FIXTURE["home"], "site": SITE}, _fh)
CHILD_ENV = dict(os.environ, JEBSKILLS_SITE_PIN=PIN_FILE, PYTEST_CURRENT_TEST="ai_tone_test.py")

import ai_tone  # noqa: E402
import ai_tone_hook  # noqa: E402
import ado_note  # noqa: E402
from ai_tone import BLOCK, WARN  # noqa: E402

REPO = "C:/Git/Cornerstone"
CS = REPO + "/"
HAS_REPO = os.path.isdir(REPO)

SKIPPED = []


def skip(reason):
    SKIPPED.append(reason)
    raise _Skip(reason)


class _Skip(Exception):
    pass


def read(path):
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def labels(findings, sev=None):
    return [f[2] for f in findings if sev is None or f[0] == sev]


def has(findings, sev, needle):
    return any(f[0] == sev and needle in f[2] for f in findings)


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


def hook_decision(out):
    if out.get("decision") == "block":
        return BLOCK
    if "hookSpecificOutput" in out:
        return WARN
    return None


# --- existing behaviour, pinned ------------------------------------------------


def test_existing_prose_rules_unchanged():
    f = ai_tone.scan("This is fine — no it is not.\n- a bullet\n**bold**", mode="prose")
    assert has(f, BLOCK, "em dash"), f
    assert has(f, BLOCK, "bullet list"), f
    assert has(f, BLOCK, "bold emphasis"), f


def test_existing_code_mode_warns_on_tool_name_and_blocks_authorship():
    f = ai_tone.scan("# launched by Claude\n# Co-Authored-By: x", mode="code")
    assert has(f, WARN, "reference to AI tooling"), f
    assert has(f, BLOCK, "machine written"), f
    assert not has(f, BLOCK, "bullet"), f


def test_existing_signatures_present():
    for name in ("scan", "format_findings", "find_hard_wraps", "BLOCK", "WARN"):
        assert hasattr(ai_tone, name), name
    assert ai_tone.scan.__code__.co_varnames[:2] == ("text", "mode")
    assert ai_tone_hook.pick_mode.__code__.co_varnames[:1] == ("path",)


# --- 1. code mode coverage -------------------------------------------------------


def test_new_extensions_are_code_mode():
    for ext in (".tsx", ".mjs", ".cjs", ".sh", ".prisma"):
        assert ai_tone_hook.pick_mode("C:/x/repo/src/thing" + ext) == "code", ext
    assert ai_tone_hook.pick_mode("C:/x/repo/src/thing.ts") == "code"
    assert ai_tone_hook.pick_mode("C:/x/repo/guide.md") == "doc"
    assert ai_tone_hook.pick_mode("C:/x/repo/notes.md") == "prose"
    assert ai_tone_hook.pick_mode("C:/Users/me/.claude/scripts/a.py") is None
    assert ai_tone_hook.pick_mode(CS + "scripts/build.ts") is None
    assert ai_tone_hook.pick_mode(CS + "apps/hcrm/CLAUDE.md") is None


# --- 2. work item id in a comment ------------------------------------------------


def test_work_item_id_in_sql_header_blocks():
    sql = "-- seed-lookups.sql\n-- task 95182: adds the rows\nINSERT INTO t VALUES (1);\n"
    f = ai_tone.scan_code(sql, CS + "apps/hcrm/prisma/sql/seed-lookups.sql")
    assert has(f, BLOCK, "work item id 95182"), f


def test_work_item_id_is_cornerstone_only():
    log = "-- 2026-09-25, AB#94828, Jon Eberly: widened the key\nSELECT 1;\n"
    for name in ("x.sql", "x.ps1", "x.tmdl", "x.py"):
        text = log if name.endswith(".sql") else log.replace("--", "#" if name.endswith((".ps1", ".py")) else "//")
        f = ai_tone.scan_code(text, "C:/Git/PowerBI/Reports/" + name)
        assert not f, (name, f)
        out = hook_run("Write", "C:/Git/PowerBI/Reports/" + name, content=text)
        assert out == {}, (name, out)
    f = ai_tone.scan_code(log, CS + "apps/hcrm/prisma/sql/x.sql")
    assert has(f, BLOCK, "work item id 94828"), f


def test_work_item_id_forms_and_comment_syntaxes():
    cases = [
        ("a.ts", "// AB#95173 fixed here\nconst a = 1;\n"),
        ("a.ts", "/* Bug 95173 */ const a = 1;\n"),
        ("a.ts", "// Task #95073 with the hash\n"),
        ("a.tsx", "{/* story 12345 */}\n"),
        ("a.py", "# Work Item 95173\nx = 1\n"),
        ("a.sh", "#!/bin/sh\n# bug 95173\necho hi\n"),
        ("a.prisma", "/// task 95173\nmodel A { id Int @id }\n"),
        ("a.yml", "key: 1 # task 95173\n"),
        ("a.xml", "<a><!-- AB#95173 --></a>\n"),
        ("a.ps1", "<# story 95173 #>\n$x = 1\n"),
        ("a.sql", "/* work item 95173 */ SELECT 1;\n"),
    ]
    for name, text in cases:
        f = ai_tone.scan_code(text, CS + "apps/hcrm/" + name)
        assert has(f, BLOCK, "work item id"), (name, f)


def test_work_item_id_outside_a_comment_does_not_fire():
    cases = [
        ("a.ts", "const title = 'Task 95173: create a lead';\nconst p = `AB#95173`;\n"),
        ("a.ts", "const url = \"https://x/_workitems/edit/95173\"; // see the deal\n"),
        ("a.sql", "INSERT INTO t (name) VALUES ('story 95173');\n"),
        ("a.py", 'def f():\n    """task 95173 is the docstring."""\n    return 1\n'),
        ("a.ts", "// ticket 95173 is not one of the forms\n"),
        ("a.ts", "// task 1234 is too short, task 1234567 too long\n"),
        ("a.ts", "// fixed bug 2024 and story 2026 are years, not ids\n"),
        ("migrations/20260101_95173_init/migration.sql", "CREATE TABLE t (id int);\n"),
    ]
    for name, text in cases:
        f = ai_tone.scan_code(text, CS + "apps/hcrm/" + name)
        assert not has(f, BLOCK, "work item id"), (name, f)


def test_tmdl_description_lines_are_not_comments():
    tmdl = "table Sales\n\t/// Rows per AB#95073 feed, task 95073\n\tcolumn Amount\n\t// story 95073 comment\n"
    comments = ai_tone.extract_comments(tmdl, ".tmdl")
    assert [c[3] for c in comments] == ["// story 95073 comment"], comments
    # Under apps, one of the repo's top-level folders, so the path reads as inside the
    # repo on a machine that has no checkout of it to look at.
    f = ai_tone.scan_code(tmdl, CS + "apps/model/Sales.tmdl")
    assert len([x for x in f if "work item id" in x[2]]) == 1, f


def test_edit_carrying_an_existing_comment_does_not_fire():
    old = "/**\n * Covers the envelope.\n */\n// task 95182\nconst a = 1;\n"
    new = old.replace("const a = 1;", "const a = 2;")
    f = ai_tone.scan_code(new, CS + "apps/hcrm/lib/a.test.ts", tool="Edit", old_text=old)
    assert not f, f
    out = hook_run("Edit", CS + "apps/hcrm/lib/a.test.ts", old_string=old, new_string=new)
    assert out == {}, out
    f = ai_tone.scan_code(new + "// bug 95183\n", CS + "apps/hcrm/lib/a.test.ts", tool="Edit", old_text=old)
    assert [x[2][:17] for x in f] == ["work item id 9518"], f


def test_ado_note_the_agent_blocks_except_business_phrases():
    for text in ("the agent found it", "the agents split the work", "the agent's report", "The Agent reran it"):
        assert any(x[0] == BLOCK for x in ado_note.agent_vocab_findings(text)), text
    for text in ("the agent number is 1", "the agent of record changed", "the agent id", "the agent name", "the agent code", "the agent's name", "the agent's number"):
        assert not ado_note.agent_vocab_findings(text), text


def test_edit_carry_over_counts_occurrences():
    doc = "/**\n * Returns the thing.\n */\n"
    old = doc + "export function a() {}\n"
    new = old + doc + "export function b() {}\n"
    f = ai_tone.scan_code(new, CS + "apps/hcrm/lib/a.ts", tool="Edit", old_text=old)
    assert len([x for x in f if "JSDoc" in x[2]]) == 1 and f[0][1] == 5, f
    f = ai_tone.scan_code(old, CS + "apps/hcrm/lib/a.ts", tool="Edit", old_text=new)
    assert not f, f
    root = fake_repo()
    path = os.path.join(root, "docs", "decisions", "0099-t.md")
    os.makedirs(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(adr(100, ("Decision", "Context", "Alternatives", "Consequences", "Decision")))
    out = hook_run("Edit", path, old_string="## Decision\n\nword0", new_string="## Decision\n\nword0 more\n\n## Decision\n\nagain")
    assert hook_decision(out) == BLOCK and "more than once" in out["reason"], out
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(adr(100, ("Decision", "Context", "Alternatives", "Consequences", "Status", "Stat")))
    out = hook_run("Edit", path, old_string="## Status\n\nword80", new_string="## Status\n\nword80\n\n## Stat\n\nnew")
    assert hook_decision(out) == BLOCK, out
    shutil.rmtree(root, ignore_errors=True)


def test_url_in_jsx_or_literal_is_not_a_comment():
    tsx = "const a = <a href=\"https://x\">see https://x.test/y — more</a>;\nconst b = `http://x`;\nconst c = 'https://x';\n// https://x real comment\n"
    comments = ai_tone.extract_comments(tsx, ".tsx")
    assert [c[3] for c in comments] == ["// https://x real comment"], comments
    out = hook_run("Write", CS + "apps/hcrm/components/x.tsx", content=tsx)
    assert out == {}, out


def test_mask_is_cornerstone_only_and_attribution_reads_everything():
    text = "const s = '—';\nconst t = 'Co-Authored-By: someone';\nconst u = 'built by Claude';\n"
    out = hook_run("Write", "C:/Git/Other/x.ts", content="const s = '—';\n")
    assert hook_decision(out) == BLOCK and "em dash" in out["reason"], out
    out = hook_run("Write", CS + "apps/hcrm/lib/x.ts", content=text)
    assert hook_decision(out) == BLOCK, out
    assert "em dash" not in out["reason"] and "machine written" in out["reason"] and "AI tooling" in out["reason"], out


def test_advisor_product_copy_passes_in_strings_but_not_comments():
    copy = "const a = 'AI-generated overview';\nconst b = <p>Ask the AI assistant</p>;\nconst c = `AI generated`;\n"
    out = hook_run("Write", CS + "packages/advisor/src/copy.tsx", content=copy)
    assert out == {}, out
    out = hook_run("Write", CS + "packages/advisor/src/copy.tsx", content="// AI-generated by the AI assistant\n" + copy)
    assert hook_decision(out) == BLOCK and "machine written" in out["reason"], out
    for s in ("Co-Authored-By: x", "generated with a tool", "generated by a tool"):
        out = hook_run("Write", CS + "packages/advisor/src/copy.tsx", content="const a = '%s';\n" % s)
        assert hook_decision(out) == BLOCK, (s, out)
    for s in ("Claude", "Anthropic", "Copilot", "ChatGPT"):
        out = hook_run("Write", CS + "packages/advisor/src/copy.tsx", content="const a = '%s';\n" % s)
        assert hook_decision(out) == WARN and "AI tooling" in out["hookSpecificOutput"]["additionalContext"], (s, out)
    out = hook_run("Write", "C:/Git/Other/src/copy.tsx", content="const a = 'AI-generated overview';\n")
    assert hook_decision(out) == BLOCK, out


def test_js_family_prose_rules_read_comments_only():
    tsx = "export function Cell() {\n  return <td>—</td>;\n}\nconst copy = 'AI-generated overview';\n"
    out = hook_run("Write", CS + "packages/advisor/src/cell.tsx", content=tsx)
    assert out == {}, out
    for ext in (".ts", ".js", ".mjs", ".cjs"):
        out = hook_run("Write", CS + "packages/advisor/src/cell" + ext, content="const s = '—';\n")
        assert out == {}, (ext, out)
    out = hook_run("Write", CS + "packages/advisor/src/cell.tsx", content="// an AI-generated overview — here\nconst a = 1;\n")
    assert hook_decision(out) == BLOCK and "em dash" in out["reason"] and "machine written" in out["reason"], out
    out = hook_run("Write", CS + "apps/hcrm/scripts2/x.py", content="s = '—'\n")
    assert hook_decision(out) == BLOCK, out


def test_cornerstone_detection_is_anchored():
    yes = [
        "C:/Git/Cornerstone/apps/x.ts",
        "c:\\git\\cornerstone\\apps\\x.ts",
        "C:/Git/.worktrees/Cornerstone-ab-95073/apps/x.ts",
        "C:/Git/.worktrees/Cornerstone-ab-95073-wavec/apps/x.ts",
        "C:/Git/.worktrees/cornerstone-95073/apps/x.ts",
    ]
    no = [
        "C:/Git/cornerstone-insurance/apps/x.ts",
        "C:/Git/CornerstoneOld/apps/x.ts",
        "C:/Git/cornerstone-notes/apps/x.ts",
        "C:/Git/PowerBI/docs/cornerstone/x.md",
        "C:/Git/Other/apps/x.ts",
    ]
    for p in yes:
        assert ai_tone.is_strict_repo(p), p
    for p in no:
        assert not ai_tone.is_strict_repo(p), p
    root = tempfile.mkdtemp(prefix="cornerstone")
    os.makedirs(os.path.join(root, "docs"))
    bare = os.path.join(root, "docs", "x.md")
    assert not ai_tone.is_strict_repo(bare), bare
    shutil.rmtree(root, ignore_errors=True)


# --- 3. JSDoc and comment density ----------------------------------------------


def test_jsdoc_blocks_in_cornerstone_and_warns_outside():
    ts = "/**\n * Returns the thing.\n */\nexport function thing() {}\n"
    f = ai_tone.scan_code(ts, CS + "apps/hcrm/lib/thing.ts")
    assert has(f, BLOCK, "JSDoc block"), f
    f = ai_tone.scan_code(ts, "C:/Git/.worktrees/Cornerstone-ab-95073/apps/hcrm/lib/thing.ts")
    assert has(f, BLOCK, "JSDoc block"), f
    f = ai_tone.scan_code(ts, "C:/Git/Other/lib/thing.ts")
    assert has(f, WARN, "JSDoc block"), f
    assert not has(f, BLOCK, "JSDoc block"), f


def test_jsdoc_allowed_in_ui_next_but_not_its_tests():
    ts = "/**\n * Valid values and how it interacts with size.\n */\nexport function Button() {}\n"
    for p in (CS + "packages/ui-next/src/button.tsx", "C:\\Git\\Cornerstone\\packages\\ui-next\\src\\button.ts"):
        f = ai_tone.scan_code(ts, p)
        assert not has(f, BLOCK, "JSDoc") and not has(f, WARN, "JSDoc"), (p, f)
    f = ai_tone.scan_code(ts, CS + "packages/ui-next/src/button.test.tsx")
    assert has(f, BLOCK, "JSDoc block in a test file"), f
    f = ai_tone.scan_code(ts, CS + "packages/ui/src/button.tsx")
    assert has(f, BLOCK, "JSDoc block"), f


def test_adopt_in_a_file_name_is_not_ado():
    assert ai_tone_hook.pick_mode(CS + "docs/decisions/0010-adopt-something.md") == "doc"
    assert ai_tone_hook.pick_mode(CS + "docs/decisions/0002-adopt-madr-minimal-immutable-adrs.md") == "doc"
    assert ai_tone_hook.pick_mode("C:/x/adopt-x.md") == "doc"
    assert ai_tone_hook.pick_mode("C:/x/shadow-draft.md") == "doc"
    assert ai_tone_hook.pick_mode("C:/x/tornado.md") == "doc"
    for name in ("ado-draft.md", "ado_body.md", "ado_95073.txt", "ado.md", "draft-ado.md", "draft.ado.md", "ADO comment 93494.md"):
        assert ai_tone_hook.pick_mode("C:/x/" + name) == "prose", name


def test_jsdoc_not_flagged_in_js_or_inside_strings():
    f = ai_tone.scan_code("/** doc */\nfunction a() {}\n", CS + "apps/hub/a.js")
    assert not labels(f), f
    f = ai_tone.scan_code("const s = `/** not a comment */`;\n", CS + "apps/hub/a.ts")
    assert not labels(f), f


def test_jsdoc_single_line_directives_exempt():
    for d in ("@type {import('x').Y}", "@ts-expect-error", "@ts-ignore", "@satisfies {X}", "@jsxImportSource react", "@deprecated use b", "@vitest-environment jsdom", "@typedef {X} Y", "@import {X} from 'y'"):
        f = ai_tone.scan_code("/** %s */\nconst a = 1;\n" % d, CS + "apps/hcrm/lib/a.ts")
        assert not has(f, BLOCK, "JSDoc"), (d, f)
    f = ai_tone.scan_code("/**\n * @type {X}\n */\nconst a = 1;\n", CS + "apps/hcrm/lib/a.ts")
    assert has(f, BLOCK, "JSDoc"), f


def test_comment_density_warns_on_write_only():
    code = "\n".join("const v%d = %d;" % (i, i) for i in range(20))
    text = "// first note\n// second note\n" + code + "\n"
    f = ai_tone.scan_code(text, CS + "apps/hcrm/lib/a.ts", tool="Write")
    assert has(f, WARN, "comment lines against"), f
    f = ai_tone.scan_code(text, CS + "apps/hcrm/lib/a.ts", tool="Edit")
    assert not has(f, WARN, "comment lines against"), f
    f = ai_tone.scan_code(text, "C:/Git/Other/a.ts", tool="Write")
    assert not has(f, WARN, "comment lines against"), f
    one = "// one note\n" + code + "\n"
    f = ai_tone.scan_code(one, CS + "apps/hcrm/lib/a.ts")
    assert not has(f, WARN, "comment lines against"), f
    directives = "// eslint-disable-next-line\n// @ts-expect-error\n// prettier-ignore\n" + code + "\n"
    f = ai_tone.scan_code(directives, CS + "apps/hcrm/lib/a.ts")
    assert not has(f, WARN, "comment lines against"), f
    f = ai_tone.scan_code(text.replace("//", "--"), CS + "apps/hcrm/prisma/sql/a.sql")
    assert has(f, WARN, "comment lines against"), f


# --- 4. doc caps -----------------------------------------------------------------


def adr(body_words, headings=("Decision", "Context", "Alternatives", "Consequences")):
    words = " ".join("word%d" % i for i in range(body_words))
    per = body_words // len(headings)
    chunks = [" ".join(words.split()[i * per : (i + 1) * per]) for i in range(len(headings))]
    sections = "\n\n".join("## %s\n\n%s" % (h, c) for h, c in zip(headings, chunks))
    return "---\nid: 0099\ntitle: T\nstatus: proposed\n---\n\n# 0099. T\n\n" + sections + "\n"


def test_body_words_strips_front_matter_and_headings():
    assert ai_tone.body_words(adr(100)) == 100
    assert ai_tone.body_words("---\na: b c d\n---\n# H one\n\ntwo three <!-- four five -->\n") == 2


def test_adr_over_500_blocks_and_under_passes():
    f = ai_tone.scan_doc(adr(520), CS + "docs/decisions/0099-t.md")
    assert has(f, BLOCK, "above the 500 cap"), f
    f = ai_tone.scan_doc(adr(520), CS + "apps/hcrm/docs/decisions/0099-t.md")
    assert has(f, BLOCK, "above the 500 cap"), f
    f = ai_tone.scan_doc(adr(480), CS + "docs/decisions/0099-t.md")
    assert not f, f
    f = ai_tone.scan_doc(adr(520), "C:/Git/Other/docs/decisions/0099-t.md")
    assert not f, f
    f = ai_tone.scan_doc(adr(520), CS + "docs/archive/decisions/0099-t.md")
    assert not f, f


def test_howto_over_600_blocks():
    f = ai_tone.scan_doc(adr(650), CS + "docs/how-to/do-a-thing.md")
    assert has(f, BLOCK, "above the 600 cap"), f
    f = ai_tone.scan_doc(adr(590), CS + "docs/how-to/do-a-thing.md")
    assert not f, f
    f = ai_tone.scan_doc(adr(650), CS + "docs/reference/do-a-thing.md")
    assert not f, f


def test_adr_headings_limited_to_the_standard_set():
    f = ai_tone.scan_doc(adr(100, ("Decision", "Context", "Alternatives", "Consequences", "Rationale")), CS + "docs/decisions/0099-t.md")
    assert has(f, BLOCK, "ADR heading outside"), f
    f = ai_tone.scan_doc(adr(100, ("Decision", "Context", "Alternatives", "Consequences", "Confirmation")), CS + "docs/decisions/0099-t.md")
    assert not f, f
    f = ai_tone.scan_doc(adr(100, ("Decision", "Context", "Decision", "Consequences")), CS + "docs/decisions/0099-t.md")
    assert has(f, BLOCK, "more than once"), f


def fake_repo():
    root = tempfile.mkdtemp(prefix="Cornerstone-ab-tone")
    with open(os.path.join(root, ".git"), "w", encoding="utf-8") as fh:
        fh.write("gitdir: nowhere\n")
    return root


def test_adr_cap_label_names_the_team_range_for_adrs_only():
    f = ai_tone.scan_doc(adr(520), CS + "docs/decisions/0099-t.md")
    assert any("400 to 450" in x[2] for x in f), f
    f = ai_tone.scan_doc(adr(650), CS + "docs/how-to/do-a-thing.md")
    assert f and not any("ADR" in x[2] or "400 to 450" in x[2] for x in f), f


def test_adr_edit_heading_severity():
    root = fake_repo()
    path = os.path.join(root, "docs", "decisions", "0099-t.md")
    os.makedirs(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(adr(100, ("Decision", "Context", "Alternatives", "Consequences", "Decision")))
    out = hook_run("Edit", path, old_string="## Consequences\n\nword", new_string="## Consequences\n\nword\n\n## Decision\n\nagain")
    assert hook_decision(out) == BLOCK and "more than once" in out["reason"], out
    out = hook_run("Edit", path, old_string="word5 word6", new_string="other words")
    assert hook_decision(out) == WARN, out
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(adr(100, ("Decision", "Context", "Alternatives", "Consequences", "Rationale")))
    out = hook_run("Edit", path, old_string="## Rationale\n\nword80", new_string="## Rationale\n\nreworded")
    assert hook_decision(out) == WARN, out
    out = hook_run("Edit", path, old_string="word80", new_string="## Rationale\n\nreworded")
    assert hook_decision(out) == BLOCK, out
    shutil.rmtree(root, ignore_errors=True)


def test_adr_edit_lints_the_file_on_disk():
    root = fake_repo()
    path = os.path.join(root, "docs", "decisions", "0099-t.md")
    os.makedirs(os.path.dirname(path))
    assert ai_tone.is_strict_repo(path), path
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(adr(560))
    grew = hook_run("Edit", path, old_string="word1", new_string="word1 and two more")
    assert hook_decision(grew) == BLOCK, grew
    shrank = hook_run("Edit", path, old_string="word1 word2 word3", new_string="word1")
    assert hook_decision(shrank) == WARN, shrank
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(adr(300))
    fine = hook_run("Edit", path, old_string="word1", new_string="word1 and two more")
    assert hook_decision(fine) is None, fine
    shutil.rmtree(root, ignore_errors=True)


def test_real_adrs_longest_blocks_and_median_passes():
    if not HAS_REPO:
        skip("Cornerstone checkout not present")
    longest = CS + "apps/hcrm/docs/decisions/0015-record-load-provenance-beside-the-loaded-rows.md"
    median = CS + "docs/decisions/0001-archive-original-docs-and-adrs.md"
    out = hook_run("Write", longest, content=read(longest))
    assert hook_decision(out) == BLOCK and "above the 500 cap" in out["reason"], out
    f = ai_tone.scan_doc(read(median), median)
    assert not f, f
    assert ai_tone.body_words(read(median)) <= 500


def test_real_howto_longest_blocks():
    if not HAS_REPO:
        skip("Cornerstone checkout not present")
    path = CS + "docs/how-to/set-up-a-local-hcrm-database.md"
    f = ai_tone.scan_doc(read(path), path)
    assert has(f, BLOCK, "above the 600 cap"), f


# --- 5. test files ---------------------------------------------------------------


def test_jsdoc_in_test_file_blocks_with_test_label():
    ts = "/**\n * Covers the envelope.\n */\nimport { it } from 'vitest';\n"
    for name in ("a.test.ts", "a.test.tsx", "a.spec.ts"):
        f = ai_tone.scan_code(ts, CS + "apps/hcrm/lib/" + name)
        assert has(f, BLOCK, "JSDoc block in a test file"), (name, f)


def test_real_jsdoc_test_file_blocks():
    if not HAS_REPO:
        skip("Cornerstone checkout not present")
    path = CS + "apps/hcrm/prisma/grants/migration-grant-envelope.test.ts"
    out = hook_run("Write", path, content=read(path))
    assert hook_decision(out) == BLOCK and "JSDoc block in a test file" in out["reason"], out


def test_real_comment_free_files_pass():
    if not HAS_REPO:
        skip("Cornerstone checkout not present")
    for rel in ("apps/hcrm/components/contacts/link-contact.tsx", "apps/hcrm/lib/domain/deal.ts"):
        out = hook_run("Write", CS + rel, content=read(CS + rel))
        assert out == {}, (rel, out)


def test_integration_test_length_and_helpers():
    long = "\n".join("const v%d = %d;" % (i, i) for i in range(210)) + "\n"
    f = ai_tone.scan_code(long, CS + "apps/hcrm/test/integration/a.integration.test.ts")
    assert has(f, WARN, "above the 200"), f
    f = ai_tone.scan_code(long, CS + "apps/hcrm/test/integration/a.integration.test.ts", tool="Edit")
    assert not has(f, WARN, "above the 200"), f
    f = ai_tone.scan_code(long, CS + "apps/hcrm/lib/a.test.ts")
    assert not has(f, WARN, "above the 200"), f
    helpers = "class RolledBack extends Error {}\nfunction findSqlState(e) {}\nconst isCheckViolation = () => 1;\nasync function withOwnerTeardown() {}\nconst unrelated = 1;\n"
    f = ai_tone.scan_code(helpers, CS + "apps/hcrm/test/integration/a.integration.test.ts")
    names = [l.split()[1] for l in labels(f, WARN) if l.startswith("helper ")]
    assert names == ["RolledBack", "findSqlState", "isCheckViolation", "withOwnerTeardown"], names
    assert all("apps/hcrm/test/helpers" in l for l in labels(f, WARN) if l.startswith("helper ")), f
    f = ai_tone.scan_code(helpers, CS + "apps/hcrm/lib/a.test.ts")
    assert not labels(f, WARN), f


def test_real_integration_test_warns():
    if not HAS_REPO:
        skip("Cornerstone checkout not present")
    path = CS + "apps/hcrm/test/integration/panel.integration.test.ts"
    out = hook_run("Write", path, content=read(path))
    assert hook_decision(out) == WARN, out
    ctx = out["hookSpecificOutput"]["additionalContext"]
    for name in ("RolledBack", "findSqlState", "isCheckViolation"):
        assert "helper %s declared" % name in ctx, ctx


# --- hook wiring -----------------------------------------------------------------


def test_hook_blocks_sql_task_header_and_passes_clean_tsx():
    out = hook_run("Write", CS + "apps/hcrm/prisma/sql/seed-lookups.sql", content="-- seed-lookups.sql\n-- task 95182\nSELECT 1;\n")
    assert hook_decision(out) == BLOCK and "work item id 95182" in out["reason"], out
    out = hook_run("Write", CS + "apps/hcrm/components/x.tsx", content="export function X() {\n  return <div>x</div>;\n}\n")
    assert out == {}, out
    out = hook_run("Edit", CS + "apps/hcrm/lib/x.ts", old_string="a", new_string="// AB#95173\nconst a = 2;\n")
    assert hook_decision(out) == BLOCK, out


def test_hook_as_subprocess_matches_settings_command():
    content = "/**\n * doc\n */\nconst a = 1;\n"
    payload = {"tool_name": "Write", "tool_input": {"file_path": CS + "apps/hcrm/lib/a.ts", "content": content}}
    proc = subprocess.run([sys.executable, "-X", "utf8", os.path.join(HERE, "ai_tone_hook.py")], input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", env=CHILD_ENV)
    assert proc.returncode == 0, proc
    assert json.loads(proc.stdout)["decision"] == "block", proc.stdout


def test_cli_applies_path_rules():
    root = fake_repo()
    path = os.path.join(root, "apps", "hcrm", "lib", "a.test.ts")
    os.makedirs(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("/**\n * doc\n */\nconst a = 1;\n")
    proc = subprocess.run([sys.executable, "-X", "utf8", "-I", os.path.join(HERE, "ai_tone.py"), path], capture_output=True, text=True, encoding="utf-8", env=CHILD_ENV)
    assert proc.returncode == 1 and "JSDoc block in a test file" in proc.stdout, proc
    shutil.rmtree(root, ignore_errors=True)


# --- 6. ado_note vocabulary ------------------------------------------------------


THIRTY = (
    "The falsifier found the join in usp_LoadRates drops the second rate line when "
    "two rows share an effective date, so I am reworking the key before the next deploy today."
)


def no_network(*a, **k):
    raise AssertionError("az was called")


def test_ado_note_refuses_agent_vocabulary_without_network():
    assert len(THIRTY.split()) == 30
    saved = (ado_note.run, ado_note.token, ado_note.request)
    ado_note.run = ado_note.token = ado_note.request = no_network
    try:
        old = sys.stdout
        sys.stdout = io.StringIO()
        try:
            ado_note.main(["--id", "1", "--text", THIRTY, "--lint-only"])
        except SystemExit as exc:
            msg = str(exc)
        else:
            raise AssertionError("no refusal")
        finally:
            printed = sys.stdout.getvalue()
            sys.stdout = old
        assert "refusing to post" in msg, msg
        assert "falsifier" in printed, printed
        sys.stdout = io.StringIO()
        try:
            ado_note.main(["--id", "1", "--text", THIRTY])
        except SystemExit as exc:
            assert "refusing to post" in str(exc)
        else:
            raise AssertionError("no refusal without --lint-only")
        finally:
            sys.stdout = old
    finally:
        ado_note.run, ado_note.token, ado_note.request = saved


def test_ado_note_lint_only_stops_before_az_on_clean_text():
    saved = (ado_note.run, ado_note.token, ado_note.request)
    ado_note.run = ado_note.token = ado_note.request = no_network
    try:
        old = sys.stdout
        sys.stdout = io.StringIO()
        try:
            ado_note.main(["--id", "1", "--text", "The join in usp_LoadRates drops a rate line, so I am reworking the key.", "--lint-only"])
        finally:
            sys.stdout = old
    finally:
        ado_note.run, ado_note.token, ado_note.request = saved


def test_ado_note_vocabulary_list():
    bad = [
        "I will falsify it", "falsified by data", "the falsification step", "the run is done",
        "ran unattended overnight", "it comes back to me", "a rehearsal first", "rehearse the deploy",
        "recon shows two servers", "orchestrating the work", "the orchestrator split it",
        "a subagent found it", "sub-agents found it", "wave 2 starts", "Wave 3 is next",
        "past the gate now", "the run, then the deploy",
    ]
    for text in bad:
        f = ado_note.agent_vocab_findings(text)
        assert any(x[0] == BLOCK for x in f), text
    good = [
        "the waves on the lake", "an agent of the insurer", "the gateway timed out",
        "a reconciliation run", "I ran the report", "the runner failed", "the run-time is fine",
        "Falsifiable is not in the list",
    ]
    for text in good:
        assert not ado_note.agent_vocab_findings(text), text


def test_ado_note_subprocess_lint_only_exit_code():
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", os.path.join(HERE, "ado_note.py"), "--id", "1", "--text", THIRTY, "--lint-only"],
        capture_output=True, text=True, encoding="utf-8", env=CHILD_ENV,
    )
    assert proc.returncode == 1 and "refusing to post" in proc.stderr, proc


def main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    passed = failed = 0
    for name, fn in tests:
        try:
            fn()
        except _Skip as exc:
            print("skip  %s  (%s)" % (name, exc))
            continue
        except Exception:
            failed += 1
            print("FAIL  %s" % name)
            traceback.print_exc()
            continue
        passed += 1
        print("ok    %s" % name)
    shutil.rmtree(PIN_DIR, ignore_errors=True)
    print("\n%d passed, %d failed, %d skipped" % (passed, failed, len(SKIPPED)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
