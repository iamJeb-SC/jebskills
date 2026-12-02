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

The tracker's address and the owner's mailbox come from the site file, as tracker.org and
tracker.owner. On a machine whose site names no tracker the script says so in one line and
exits non-zero before az is asked anything, and it refuses the same way when the site
file is damaged or the site config module is not installed beside it.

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


def _load_siteconfig():
    """The site config module, or None when it is not installed beside this script.

    A process that has already imported it, the gate or a pinned test, keeps the one it
    has and its path is left alone. Otherwise the module is not on the path. The
    installed copy sits in hooks/work beside the scripts folder and the repository copy
    in work beside it, so those two are tried in that order and the first that holds
    siteconfig.py is put on the path and imported.
    """
    if "siteconfig" in sys.modules:
        return sys.modules["siteconfig"]
    here = os.path.dirname(os.path.abspath(__file__))
    for parts in (("hooks", "work"), ("work",)):
        folder = os.path.normpath(os.path.join(here, os.pardir, *parts))
        if os.path.isfile(os.path.join(folder, "siteconfig.py")):
            if folder not in sys.path:
                sys.path.insert(0, folder)
            import siteconfig

            return siteconfig
    return None


# Importing this module must not exit, because the lint functions below are used without
# a tracker. A site config that is missing or cannot be imported is reported by tracker().
try:
    siteconfig = _load_siteconfig()
    _SITE_PROBLEM = None
except Exception as exc:  # noqa: BLE001
    siteconfig = None
    _SITE_PROBLEM = "siteconfig.py could not be imported: %s" % (exc,)

ADO_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
API = "7.0-preview.3"

# The tracker address goes into an az command line as it stands, so it has to be a plain
# http address with nothing in it a shell would read.
ORG_SHAPE = re.compile(r"https?://[A-Za-z0-9._~:/%\-]+")


def tracker():
    """The tracker's address and the owner's mailbox from the site file, as (org, owner).

    Exits with one plain line when there is nothing to post to: no site config beside
    this script, a site file that cannot be read, a site that names no tracker or one
    that is not Azure DevOps, or a tracker with no address or no owner. Nothing here
    calls az. The address comes back ending in a slash and the mailbox in lower case,
    which is how the rest of the script uses them.
    """
    if siteconfig is None:
        raise SystemExit(
            "refusing to post: %s, so no tracker is known on this machine"
            % (_SITE_PROBLEM or "siteconfig.py was not found in hooks/work or work beside this script's folder")
        )
    try:
        site = siteconfig.get("tracker", {})
    except siteconfig.SiteConfigError as exc:
        raise SystemExit("refusing to post: %s" % (exc,))
    if not isinstance(site, dict):
        site = {}
    kind = str(site.get("kind") or "none").strip().lower()
    if kind == "none":
        raise SystemExit("no tracker is configured on this machine, so there is nowhere to post a note")
    if kind != "ado":
        raise SystemExit(
            "the tracker configured on this machine is %s, and this script posts to Azure DevOps only" % kind
        )
    org = (site.get("org") or "").strip()
    owner = (site.get("owner") or "").strip().lower()
    if not org or not ORG_SHAPE.fullmatch(org):
        raise SystemExit("refusing to post: tracker.org in the site file is not a plain http address: %r" % (org,))
    if not owner:
        raise SystemExit(
            "refusing to post: the site file names no tracker.owner, so there is no telling "
            "whose items may be commented on"
        )
    return (org if org.endswith("/") else org + "/"), owner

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

    # Before the lint and before az: a machine with no tracker gets its one line and
    # nothing else, whatever the text was.
    org, owner = tracker()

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
            'az boards work-item show --id %d --org %s -o json' % (args.id, org)
        )
    )
    fields = item.get("fields", {})
    project = fields.get("System.TeamProject")
    title = fields.get("System.Title", "")
    state = fields.get("System.State", "")
    assigned = fields.get("System.AssignedTo") or {}
    mail = (assigned.get("uniqueName") or "").lower()

    if mail and mail != owner:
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
        org,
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
        % (org, urllib.parse.quote(project), args.id, cid, API),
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
