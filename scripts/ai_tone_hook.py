"""PostToolUse hook. Lints what was just written for AI tone.

Runs after Write, Edit and NotebookEdit. On a Write the whole file content is scanned;
on an Edit only the replacement text is scanned, so pre-existing wording in a legacy
document does not block an unrelated edit.

Instruction and configuration files are skipped. They are written for an agent to read,
not for a person, so their bullet lists and bold labels are correct as they are.
"""

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ai_tone import scan, scan_path, doc_kind, format_findings, BLOCK  # noqa: E402,F401

SKIP_NAMES = {
    "claude.md",
    "agents.md",
    "gemini.md",
    "skill.md",
    "readme.md",
    "memory.md",
    "package.json",
    "package-lock.json",
    "settings.json",
    "settings.local.json",
}

SKIP_PARTS = (
    os.sep + ".claude" + os.sep,
    os.sep + ".git" + os.sep,
    os.sep + "node_modules" + os.sep,
    os.sep + "commands" + os.sep,
    os.sep + "scripts" + os.sep,
    os.sep + "skills" + os.sep,
    os.sep + "output-styles" + os.sep,
    os.sep + "memory" + os.sep,
)

# "ado" counts only as a whole token of the file name, delimited by its start or end,
# an underscore, a hyphen or a dot, so adopt-x.md is a doc and ado_body.md is prose.
PROSE_HINTS = re.compile(r"((?:^|[_.\-])ado(?:$|[_.\-])|comment|discussion|commit|email|note)", re.I)

# Day files and the scratch bodies fed to the journal helpers. Their bullet skeleton is
# written by the journal tooling, so it gets the journal rule set rather than the prose
# one; the vocabulary rules still apply to the text inside each entry.
JOURNAL_HINTS = re.compile(r"(journal|standup|session[_-]?entry|entry[_-]?body)", re.I)

CODE_EXT = {
    ".sql", ".ps1", ".psm1", ".py", ".js", ".ts", ".tsx", ".mjs", ".cjs", ".sh",
    ".prisma", ".tmdl", ".json", ".yml", ".yaml", ".xml", ".bim",
}
TEXT_EXT = {".md", ".txt", ".markdown"}


def pick_mode(path):
    """Decide which rule set applies, or None to skip the file entirely."""
    norm = path.replace("/", os.sep)
    low = norm.lower()
    name = os.path.basename(low)

    if name in SKIP_NAMES:
        return None
    if any(part in low for part in SKIP_PARTS):
        return None

    ext = os.path.splitext(low)[1]
    if ext in CODE_EXT:
        return "code"
    if ext not in TEXT_EXT:
        return None

    # A journal day file, or a body being staged for one, keeps its generated skeleton.
    # The class needs both separators: on Windows the path arrives backslashed, and an
    # earlier "[\/]" here was a forward slash only, so this never matched a day file.
    if re.search(r"_journal[\\/]\d{4}[\\/]", low) or JOURNAL_HINTS.search(name):
        return "journal"

    # Anything staged as a comment, commit message or email body is narrative prose and
    # gets no headings or bullets at all.
    if PROSE_HINTS.search(name):
        return "prose"
    return "doc"


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0

    tool = payload.get("tool_name") or ""
    tin = payload.get("tool_input") or {}
    path = tin.get("file_path") or tin.get("notebook_path") or ""
    if not path:
        return 0

    mode = pick_mode(path)
    if not mode:
        return 0

    old_text = None
    disk_text = None
    if tool == "Write":
        text = tin.get("content") or ""
        where = os.path.basename(path)
    elif tool == "Edit":
        text = tin.get("new_string") or ""
        old_text = tin.get("old_string") or ""
        where = "the text just inserted into %s" % os.path.basename(path)
        # An ADR or how-to cap is about the whole file, which the fragment cannot
        # tell. The hook runs after the write, so the file on disk is the result.
        if doc_kind(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    disk_text = fh.read()
            except OSError:
                disk_text = None
    elif tool == "NotebookEdit":
        text = tin.get("new_source") or ""
        where = "the cell just written in %s" % os.path.basename(path)
    else:
        return 0

    if not text.strip():
        return 0

    if tool == "NotebookEdit":
        findings = scan(text, mode=mode)
    else:
        findings = scan_path(text, path, mode, tool=tool, old_text=old_text, disk_text=disk_text)
    if not findings:
        return 0

    report = format_findings(findings, where)
    has_block = any(f[0] == BLOCK for f in findings)

    if has_block:
        out = {
            "decision": "block",
            "reason": report
            + "\n\nRewrite the offending lines in plain human prose and apply the fix now."
            + " Do not report the work as finished until the lint is clean.",
        }
    else:
        out = {
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": report,
            }
        }

    sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
