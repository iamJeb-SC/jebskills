"""Post a short running-commentary comment to an Azure DevOps work item.

Written for frequent, small updates rather than one long end-of-session write-up. The
script is deliberately strict about three things that have gone wrong before.

First, it never assumes the project from the work item number. Work items moved between
projects in July 2026, so the project is read off the item itself.

Second, it refuses to comment on an item somebody else is assigned, because a comment
notifies the assignee.

Third, it posts through the REST API rather than "az boards --discussion", which
silently truncates a comment at its first blank line, and it reads the comment back to
prove the whole text landed.

The comment body is also linted for AI tone before it is sent. A comment that reads as
machine written is worse than no comment.

Usage:
  py ado_note.py --id 93494 --text "One sentence in Jon's voice."
  py ado_note.py --id 93494 --text "..." --dry-run
  py ado_note.py --id 93494 --text "..." --lint-only   # lint and stop, no az call
"""

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ai_tone import scan, format_findings, BLOCK  # noqa: E402

ORG = "https://sevencorners.visualstudio.com/"
ADO_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
API = "7.0-preview.3"
OWNER_MAIL = "jon.eberly@sevencorners.com"

# Words from the agent workflow that describe how the work was run rather than the
# work. None of them belongs on a work item a teammate reads.
AGENT_VOCAB = [
    (r"\bfalsif(?:y|ies|ied|ier|iers|ying|ication|ications)\b", "falsifier vocabulary"),
    (r"\bthe run\b(?!-)", '"the run"'),
    (r"\bunattended\b", '"unattended"'),
    (r"\bcomes back to me\b", '"comes back to me"'),
    (r"\brehears(?:e|es|ed|ing|al|als)\b", "rehearsal vocabulary"),
    (r"\brecon\b", '"recon"'),
    (r"\borchestrat\w*", "orchestration vocabulary"),
    (r"\bsub-?agents?\b", '"subagent"'),
    # An insurance agent is a person; the agent number, id, name, code and agent of
    # record are business phrases and pass.
    (r"\bthe agent(?:s|'s)?\b(?!(?:'s)?\s+(?:number|of record|id|name|code)\b)", '"the agent"'),
    (r"\bwaves?\s?(?:\d+|[a-d])\b", '"wave N"'),
    (r"\bthe gate\b", '"the gate"'),
]


def agent_vocab_findings(text):
    """Agent-workflow words in the comment, in the same tuple shape ai_tone uses."""
    out = []
    for pat, label in AGENT_VOCAB:
        for m in re.finditer(pat, text, re.IGNORECASE):
            line = text.count("\n", 0, m.start()) + 1
            out.append((BLOCK, line, "agent vocabulary %s must not reach Azure DevOps" % label, m.group(0)))
    return out


def lint(text):
    """Every finding for the comment body; the caller refuses on any BLOCK."""
    return list(scan(text, mode="prose")) + agent_vocab_findings(text)


def run(cmd):
    # az on Windows writes cp1252 unless told otherwise, and a smart quote in a
    # work item's HTML then breaks the utf-8 decode, so force utf-8 both ways.
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        cmd, shell=True, capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=env,
    )
    if proc.returncode != 0:
        raise SystemExit("command failed: %s\n%s" % (cmd, proc.stderr.strip()))
    return proc.stdout


def token():
    return run(
        'az account get-access-token --resource %s --query accessToken -o tsv' % ADO_RESOURCE
    ).strip()


def request(url, tok, method="GET", body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer %s" % tok)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", "replace")[:400]
        raise SystemExit("HTTP %s from %s\n%s" % (err.code, url, detail))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--id", required=True, type=int)
    ap.add_argument("--text", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument(
        "--lint-only",
        action="store_true",
        help="lint the text and stop before any az call; exit 0 when it would post",
    )
    ap.add_argument(
        "--force-unassigned",
        action="store_true",
        help="allow posting when the item has no assignee at all",
    )
    args = ap.parse_args(argv)

    text = args.text.strip()
    if not text:
        raise SystemExit("empty comment")

    findings = lint(text)
    if any(f[0] == BLOCK for f in findings):
        print(format_findings(findings, "the comment body"))
        raise SystemExit("refusing to post: rewrite the comment in plain prose first")
    soft = format_findings(findings, "the comment body")
    if soft:
        print(soft)

    if args.lint_only:
        print("lint clean, nothing posted")
        return

    item = json.loads(
        run(
            'az boards work-item show --id %d --org %s -o json' % (args.id, ORG)
        )
    )
    fields = item.get("fields", {})
    project = fields.get("System.TeamProject")
    title = fields.get("System.Title", "")
    state = fields.get("System.State", "")
    assigned = fields.get("System.AssignedTo") or {}
    mail = (assigned.get("uniqueName") or "").lower()

    if mail and mail != OWNER_MAIL:
        raise SystemExit(
            "refusing to post: #%d is assigned to %s, not Jon. Commenting would notify "
            "the owner. Show the draft to Jon instead." % (args.id, assigned.get("displayName") or mail)
        )
    if not mail and not args.force_unassigned:
        raise SystemExit(
            "refusing to post: #%d has no assignee. Re-run with --force-unassigned if "
            "that is genuinely intended." % args.id
        )

    print("#%d  %s  [%s / %s]" % (args.id, title, project, state))
    print("comment: %s" % text)

    if args.dry_run:
        print("dry run, nothing posted")
        return

    url = "%s%s/_apis/wit/workItems/%d/comments?api-version=%s" % (
        ORG,
        urllib.parse.quote(project),
        args.id,
        API,
    )
    tok = token()
    created = request(url, tok, method="POST", body={"text": text})
    cid = created.get("id")

    # Read it back. The write reporting success is not proof the whole body landed.
    back = request(
        "%s%s/_apis/wit/workItems/%d/comments/%s?api-version=%s"
        % (ORG, urllib.parse.quote(project), args.id, cid, API),
        tok,
    )
    landed = back.get("text", "")
    if len(landed.strip()) < len(text.strip()):
        raise SystemExit(
            "comment %s posted TRUNCATED: sent %d chars, stored %d. Fix it by PATCHing "
            "that comment id." % (cid, len(text), len(landed))
        )
    print("posted comment %s, %d chars verified" % (cid, len(landed)))


if __name__ == "__main__":
    main()
