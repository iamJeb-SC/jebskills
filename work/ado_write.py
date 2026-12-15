"""Write the agreed scope, the tag and the report back to a work item.

The scope block is fenced by two visible sentinel lines rather than HTML comments. Thirty
recent items were checked and not one carries a surviving comment anywhere in its
description, so whether Azure DevOps preserves comments through its sanitiser is untested
rather than known, and a fence that silently vanishes turns an idempotent rewrite into a
field clobber. A visible line survives by construction and is legible to a person.

Every write path reads the item first, which enforces ownership through
ado_read.read_item's default check_owner=True. Nothing here ever passes
check_owner=False.

The team each project's sprint is read from and the projects a loop may not move on its
own come from the site config, as tracker.project_team and tracker.no_unattended_move, and
the text lint is imported from the scripts folder under the user's .claude folder. On an
install with no tracker this module still imports, with or without the lint, and every
function that would reach the tracker raises ado_read.NoTracker before anything is asked
of az or sent anywhere. With a tracker a missing lint stops the import, as it always did.
"""

import html
import os
import re
import sys
import urllib.parse
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import siteconfig  # noqa: E402

sys.path.insert(0, str(siteconfig.scripts_dir()))

import ado_read  # noqa: E402
import run_record  # noqa: E402

try:
    from ai_tone import scan, format_findings, BLOCK  # noqa: E402
except ModuleNotFoundError as missing:
    # Only the lint itself being absent is excused, and only where there is no tracker.
    # A lint that is there and cannot load something of its own is a fault to be seen.
    if missing.name != "ai_tone" or ado_read.TRACKER_KIND == "ado":
        raise
    # Nothing here can post without a tracker, so nothing needs linting, and tracker.py
    # skips the lint on a notes file when these are None.
    scan = format_findings = BLOCK = None

SENTINEL_START = "Agreed scope, revision %d, %s"
SENTINEL_END = "End agreed scope"

START_RE = re.compile(r"<p>\s*Agreed scope, revision \d+, \d{4}-\d{2}-\d{2}\s*</p>",
                      re.I)
END_RE = re.compile(r"<p>\s*End agreed scope\s*</p>", re.I)


def splice_block(existing_html, block_html, revision, today=None):
    today = today or date.today().isoformat()
    existing = existing_html or ""
    fenced = ("<p>Agreed scope, revision %d, %s</p>%s<p>End agreed scope</p>"
              % (revision, today, block_html))
    start = START_RE.search(existing)
    end = END_RE.search(existing)
    if start and end and end.start() > start.start():
        return existing[:start.start()] + fenced + existing[end.end():]
    return existing + fenced if existing else fenced


def merge_tags(existing, new_tag):
    parts = [p.strip() for p in (existing or "").split(";") if p.strip()]
    if any(p.lower() == new_tag.lower() for p in parts):
        return "; ".join(parts)
    parts.append(new_tag)
    return "; ".join(parts)


def split_tag(existing, tag):
    parts = [p.strip() for p in (existing or "").split(";") if p.strip()]
    parts = [p for p in parts if p.lower() != (tag or "").lower()]
    return "; ".join(parts)


def refuse_unless_plain(text, mode, doing, label):
    """Raise unless text passes the tone lint, with the findings under the refusal.

    doing finishes the sentence "refusing to ...", and label names the text in the
    findings. tracker.py calls this for a notes file as well, where no lint may be
    installed, and then nothing is checked.
    """
    if scan is None:
        return
    findings = scan(text, mode=mode)
    if any(f[0] == BLOCK for f in findings):
        raise SystemExit("refusing to %s: rewrite in plain prose first\n%s"
                         % (doing, format_findings(findings, label)))


def refuse_over_cap(text, max_chars):
    """Raise when a comment's visible text runs past max_chars. None is no cap."""
    if max_chars is None:
        return
    seen = visible_length(text)
    if seen > max_chars:
        raise SystemExit("refusing to post: the comment is %d visible characters, over "
                         "the cap of %d; cut it and post again" % (seen, max_chars))


def refuse_uat_over_hands(item):
    """Raise while the item's run record, live or archived, holds a blocking hands row."""
    held = run_record.blocking_hands(item)
    if held:
        raise SystemExit("refusing to move #%s to UAT while %d blocking hands row(s) "
                         "are open: %s. Move it to On Hold instead; UAT waits until "
                         "Jon releases each row by name."
                         % (item, len(held),
                            "; ".join(repr(entry.get("task")) for entry in held)))


def _patch(item, ops):
    ado_read.require_tracker("ado_write._patch")
    tok = ado_read.token()
    url = "%s_apis/wit/workitems/%s?api-version=%s" % (ado_read.ORG, item, ado_read.WIT_API)
    return ado_read.request(url, tok, method="PATCH", body=ops)


def write_scope(item, block_html, revision):
    ado_read.require_tracker("ado_write.write_scope")
    refuse_unless_plain(block_html, "doc", "write scope", "the scope block")
    raw = ado_read.read_item(item)
    field = ado_read.scope_field(raw["type"])
    existing = raw["fields"].get(field, "")
    updated = splice_block(existing, block_html, revision)
    _patch(item, [{"op": "add", "path": "/fields/%s" % field, "value": updated}])
    return field


def add_tag(item, tag):
    ado_read.require_tracker("ado_write.add_tag")
    raw = ado_read.read_item(item)
    merged = merge_tags(raw["fields"].get("System.Tags"), tag)
    _patch(item, [{"op": "replace", "path": "/fields/System.Tags", "value": merged}])
    return merged


def remove_tag(item, tag):
    ado_read.require_tracker("ado_write.remove_tag")
    raw = ado_read.read_item(item)
    remaining = split_tag(raw["fields"].get("System.Tags"), tag)
    _patch(item, [{"op": "replace", "path": "/fields/System.Tags", "value": remaining}])
    return remaining


def _valid_states(project, wit_type):
    ado_read.require_tracker("ado_write._valid_states")
    tok = ado_read.token()
    url = ("%s%s/_apis/wit/workitemtypes/%s/states?api-version=%s"
           % (ado_read.ORG, urllib.parse.quote(project), urllib.parse.quote(wit_type),
              ado_read.WIT_API))
    raw = ado_read.request(url, tok)
    return [s["name"] for s in raw.get("value", [])]


def assert_state_valid(wit_type, state, valid_states):
    if state not in valid_states:
        raise SystemExit("refusing to move a %s to %s: valid states are %s"
                         % (wit_type, state, ", ".join(valid_states)))


# The team whose current sprint an item in each project moves into, from the site config.
# A project with no entry here is never moved.
PROJECT_TEAM = dict(siteconfig.get("tracker.project_team", {}) or {})
# The projects where a state change notifies outside the team, so a loop may not make one
# there without Jon watching.
NO_UNATTENDED_MOVE = tuple(siteconfig.get("tracker.no_unattended_move", []) or [])
ITERATION_API = "7.1"

ITERATION_EXEMPT_STATES = ("Closed", "Removed")

_current_iteration_cache = {}


def _today():
    return date.today().isoformat()


def current_iteration(project):
    """The path of the mapped team's current sprint in `project`, or None when it has none.

    Read once per project per calendar day, keyed on today's date, so a process that
    runs past midnight into a new sprint reads again rather than writing an ended one.
    None means the team has no current sprint, which happens on the weekend gap
    between two sprints; more than one current sprint raises, since that is a
    misconfigured team rather than a gap.

    An unmapped project is skipped: one that is no longer worked, holding only old
    resolved items, is given no team in the site config, so it has no entry in
    PROJECT_TEAM and ensure_current_iteration and set_state leave its items where they
    are without calling this. Calling it directly for an unmapped project raises and
    names it.
    """
    ado_read.require_tracker("ado_write.current_iteration")
    key = (project, _today())
    if key in _current_iteration_cache:
        return _current_iteration_cache[key]
    team = PROJECT_TEAM.get(project)
    if not team:
        raise SystemExit("no team mapped for project %s, so its current sprint is unknown; "
                         "its items are skipped by the sprint move" % project)
    tok = ado_read.token()
    url = ("%s%s/%s/_apis/work/teamsettings/iterations?$timeframe=current&api-version=%s"
           % (ado_read.ORG, urllib.parse.quote(project), urllib.parse.quote(team),
              ITERATION_API))
    found = ado_read.request(url, tok).get("value", [])
    if len(found) > 1:
        raise SystemExit("expected at most one current sprint for %s / %s, found %d"
                         % (project, team, len(found)))
    path = found[0]["path"] if found else None
    _current_iteration_cache[key] = path
    return path


def iteration_op(item, raw=None):
    """The single replace op that moves `item` into its team's current sprint, or None.

    Takes an already read item as `raw` so a caller that has read it does not read it
    twice. None means no move is needed: the item is Closed or Removed, so its
    history stays in the sprint it ended in; its project has no mapped team, which
    is how a project that is no longer worked is left alone; the team has no
    current sprint, on the gap between two sprints; or it already sits in the
    current sprint, compared without regard to case.
    """
    ado_read.require_tracker("ado_write.iteration_op")
    if raw is None:
        raw = ado_read.read_item(item)
    fields = raw["fields"]
    if fields.get("System.State") in ITERATION_EXEMPT_STATES:
        return None
    if raw["project"] not in PROJECT_TEAM:
        return None
    target = current_iteration(raw["project"])
    if target is None:
        return None
    before = fields.get("System.IterationPath") or ""
    if before.lower() == target.lower():
        return None
    return {"op": "replace", "path": "/fields/System.IterationPath", "value": target}


def ensure_current_iteration(item, reason, raw=None):
    """Move a work item into its team's current sprint on its own, ahead of a commit.

    set_state carries the same move inside its own patch, so this is for a commit
    under the item's AB# where no state changes. It writes nothing where iteration_op
    returns None. Returns None when nothing was written, otherwise a dict of the path
    before, the path after, and why the move happened. Reads back and raises if the
    path did not land, in the same shape as set_state.
    """
    ado_read.require_tracker("ado_write.ensure_current_iteration")
    if raw is None:
        raw = ado_read.read_item(item)
    op = iteration_op(item, raw)
    if op is None:
        return None
    before = raw["fields"].get("System.IterationPath") or ""
    target = op["value"]
    _patch(item, [op])
    landed = ado_read.read_item(item)["fields"].get("System.IterationPath") or ""
    if landed.lower() != target.lower():
        raise SystemExit("sprint move did not land: #%s shows %s, not %s"
                         % (item, landed, target))
    return {"before": before, "after": landed, "reason": reason}


def set_state(item, state, unattended=False):
    """Move a work item's System.State, in the same shape as add_tag, with two guards.

    The first guard refuses a state the item's own type does not carry, since the
    state list differs per type on this process and a patch with a state the type
    lacks fails obscurely rather than saying what it should have been. The second
    guard, the one that matters more, refuses an unattended move in a project the
    site config lists under tracker.no_unattended_move: such a project carries an
    enabled service hook firing an outbound webhook on every state change, so a state
    move there has an effect outside the team and is not a loop's call to make on its
    own. A project left off that list carries no work item hook, so a move there
    stays contained.

    Unlike add_tag, this reads the item back after the patch and raises if the
    state did not land, because the completion report depends on the board
    actually reflecting what this call claims it set.

    Every state move also moves the item into the current sprint, in the same patch
    body as the state with the iteration op first, so work never closes in a sprint
    that has ended and a refused state leaves the sprint where it was. The item is
    read once for the guards and the sprint op, and once after the patch, which
    raises if either the state or the sprint did not land. With no current sprint,
    on the gap between two sprints, the state moves alone.

    A third guard, checked before anything is read: UAT is refused while the item's run
    record, live or archived, holds a hands row with done false and blocks not exactly
    false. Such a row is a step Jon still owes before the requester can review anything,
    so the item goes to On Hold instead, and the row is released by name once it is done.
    """
    ado_read.require_tracker("ado_write.set_state")
    if state == "UAT":
        refuse_uat_over_hands(item)
    raw = ado_read.read_item(item)
    if unattended and raw["project"] in NO_UNATTENDED_MOVE:
        raise SystemExit("refusing to move #%s to %s unattended: %s "
                         "notifies outside the team on every state change, this needs Jon"
                         % (item, state, raw["project"]))
    assert_state_valid(raw["type"], state, _valid_states(raw["project"], raw["type"]))
    sprint_op = iteration_op(item, raw)
    ops = [sprint_op] if sprint_op else []
    ops.append({"op": "replace", "path": "/fields/System.State", "value": state})
    _patch(item, ops)
    landed = ado_read.read_item(item)
    landed_state = landed["fields"].get("System.State")
    if landed_state != state:
        raise SystemExit("state did not land: #%s shows %s, not %s"
                         % (item, landed_state, state))
    if sprint_op:
        landed_path = landed["fields"].get("System.IterationPath") or ""
        if landed_path.lower() != sprint_op["value"].lower():
            raise SystemExit("sprint move did not land: #%s shows %s, not %s"
                             % (item, landed_path, sprint_op["value"]))
    return landed_state


def create_item(project, wit_type, title, description):
    ado_read.require_tracker("ado_write.create_item")
    refuse_unless_plain(title + "\n" + description, "prose", "create", "the new item")
    tok = ado_read.token()
    url = ("%s%s/_apis/wit/workitems/$%s?api-version=%s"
           % (ado_read.ORG, urllib.parse.quote(project), urllib.parse.quote(wit_type),
              ado_read.WIT_API))
    ops = [
        {"op": "add", "path": "/fields/System.Title", "value": title},
        {"op": "add", "path": "/fields/System.Description", "value": description},
        {"op": "add", "path": "/fields/System.AssignedTo", "value": ado_read.OWNER_MAIL},
    ]
    return ado_read.request(url, tok, method="POST", body=ops)["id"]


def create_child_task(parent, title, description, assignee):
    """Create a Task under an already read item, assigned to one mailbox. Returns it read back.

    The fields and the parent link go in one request, so a task never exists without its
    parent. The task takes the parent's area, and the team's current sprint where there is
    one, otherwise the parent's. The parent has to be the owner's, the task does not.
    Raises, naming the task, when the assignee, the parent or the description did not land.
    """
    ado_read.require_tracker("ado_write.create_child_task")
    ado_read.assert_owned(parent["fields"], parent["id"])
    refuse_unless_plain(title + "\n" + _lint_text(description), "prose", "create", "the new task")
    project = parent["project"]
    sprint = current_iteration(project) if project in PROJECT_TEAM else None
    ops = [{"op": "add", "path": "/fields/" + name, "value": value} for name, value in (
        ("System.Title", title),
        ("System.Description", description),
        ("System.AssignedTo", assignee),
        ("System.AreaPath", parent["fields"].get("System.AreaPath")),
        ("System.IterationPath", sprint or parent["fields"].get("System.IterationPath")),
    ) if value]
    ops.append({"op": "add", "path": "/relations/-",
                "value": {"rel": "System.LinkTypes.Hierarchy-Reverse",
                          "url": "%s_apis/wit/workItems/%s" % (ado_read.ORG, parent["id"])}})
    url = ("%s%s/_apis/wit/workitems/$Task?api-version=%s"
           % (ado_read.ORG, urllib.parse.quote(project), ado_read.WIT_API))
    made = ado_read.request(url, ado_read.token(), method="POST", body=ops)["id"]
    landed = ado_read.read_item(made, check_owner=False)
    holder = (landed["fields"].get("System.AssignedTo") or {}).get("uniqueName", "")
    if holder.lower() != assignee.lower():
        raise SystemExit("task #%s was created but is assigned to %s, not %s"
                         % (made, holder or "nobody", assignee))
    if not any(r.get("rel") == "System.LinkTypes.Hierarchy-Reverse"
               and r["url"].rstrip("/").split("/")[-1] == str(parent["id"])
               for r in landed["relations"]):
        raise SystemExit("task #%s was created but is not under #%s" % (made, parent["id"]))
    if visible_length(landed["fields"].get("System.Description", "")) < visible_length(description):
        raise SystemExit("task #%s was created but its description landed truncated" % made)
    return landed


# Real markup only: a comment, a script or style element with everything inside it, or a
# known HTML tag whose attributes, if any, carry quoted values, which is the only shape
# Azure DevOps writes. Any <...> span used to go, so "a < b ... > c" in prose hid
# everything between the two from the cap, and then any letter after < did, so "<b and c>"
# and "<limit ... x>" still did.
_TAG_NAMES = ("a|abbr|b|blockquote|br|caption|code|col|colgroup|dd|del|div|dl|dt|em|font|"
              "h[1-6]|hr|i|img|ins|kbd|li|ol|p|pre|q|s|small|span|strike|strong|sub|sup|"
              "table|tbody|td|tfoot|th|thead|tr|u|ul")
_TAG = re.compile(
    r"<!--.*?-->|<(script|style)\b.*?</\1\s*>"
    r"|<(?:%s)(?:\s+[\w:.-]+\s*=\s*(?:\"[^\"]*\"|'[^']*'))*\s*/?>"
    r"|</(?:%s)\s*>" % (_TAG_NAMES, _TAG_NAMES), re.S | re.I)


def visible_length(text):
    """How many characters a reader sees: tags stripped, entities decoded, ends trimmed.

    A mention anchor carries about ninety characters of markup for the eleven a reader
    sees, so counting the raw HTML against a cap would spend most of it on the mention.
    """
    return len(html.unescape(_TAG.sub("", text or "")).strip())


# The tags that end a line a reader sees. They become line breaks in the text the lint
# reads, so two paragraphs are not run together into one line.
_BREAK = re.compile(r"</(?:blockquote|div|h[1-6]|li|p|pre|tr)\s*>|<br\s*/?>", re.I)


def _lint_text(text):
    """What a reader sees, for the lint: tags stripped, entities decoded, blocks on lines
    of their own. Plain text with no markup and no entities comes back as it was sent."""
    return html.unescape(_TAG.sub("", _BREAK.sub("\n\n", text or "")))


_GUID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")


def mention_html(guid, name):
    """The anchor that mentions one person in a comment and notifies them.

    This is the form measured to notify on 2026-09-09. A plain @mailbox in the text is
    stripped by Azure DevOps and notifies nobody. The guid is the person's tracker
    identity, from ado_read.identity, and anything not shaped like one is refused.
    """
    guid = str(guid or "").strip()
    if not _GUID.fullmatch(guid):
        raise SystemExit("refusing to build a mention: %r is not an identity guid" % (guid,))
    return ('<a href="#" data-vss-mention="version:2.0,%s">@%s</a>'
            % (guid, html.escape(str(name or ""))))


def post_comment(item, text, max_chars=None):
    """Post a comment, linted as prose, and raise unless it landed whole. Returns the
    comment as Azure DevOps stored it.

    max_chars caps the visible text, counted by visible_length, and an over-long comment
    is refused before the item is even read. It is optional and no caller passes it by
    default; the skill's gap comment and completion report pass 1200.

    The lint reads what a reader sees, so a mention anchor's markup is not read as prose.
    Whether the comment landed whole is judged on visible length too, because Azure DevOps
    may rewrite the markup it is sent.
    """
    ado_read.require_tracker("ado_write.post_comment")
    refuse_over_cap(text, max_chars)
    refuse_unless_plain(_lint_text(text), "prose", "post", "the comment body")
    raw = ado_read.read_item(item)
    tok = ado_read.token()
    url = ("%s%s/_apis/wit/workItems/%s/comments?api-version=%s"
           % (ado_read.ORG, urllib.parse.quote(raw["project"]), item, ado_read.COMMENTS_API))
    landed = ado_read.request(url, tok, method="POST", body={"text": text},
                              content_type="application/json")
    if visible_length(landed.get("text", "")) < visible_length(text):
        raise SystemExit("comment landed truncated")
    return landed
