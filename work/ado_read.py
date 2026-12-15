"""Read an Azure DevOps work item and everything a specification draft needs from it.

The project is read off the item rather than assumed, because items moved between
projects in July 2026. Ownership is checked the way ado_note.py checks it, since every
downstream action either notifies the assignee or changes their item.

Where the tracker lives and whose items a run may touch come from the site config, as
tracker.org and tracker.owner. An install whose site config names no tracker, which is
also what a missing site file means, still imports this module. Every function here that
would reach the tracker then raises NoTracker before az is started, a token is asked for
or a URL is opened, and tracker.py is the door to use instead.
"""

import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

import siteconfig

def _with_one_slash(value):
    """An organisation url ending in exactly one slash, or None when the site names none."""
    text = str(value or "").strip().rstrip("/")
    return text + "/" if text else None


# What kind of tracker this install has. Anything but ado is no tracker at all.
TRACKER_KIND = str(siteconfig.get("tracker.kind") or "none").strip().lower()
# Where the tracker lives. Every url below is built by writing a path straight after it.
ORG = _with_one_slash(siteconfig.get("tracker.org"))
ADO_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
WIT_API = "7.1"
COMMENTS_API = "7.1-preview.3"
# The mailbox whose items a run may touch, lower case, or None when the site names none.
OWNER_MAIL = str(siteconfig.get("tracker.owner") or "").strip().lower() or None

AC_TYPES = {"User Story", "Maintenance", "Research", "Compliance"}
AC_FIELD = "Microsoft.VSTS.Common.AcceptanceCriteria"
DESCRIPTION = "System.Description"

NO_TRACKER = ("no tracker is configured on this machine (tracker.kind in the site config "
              "is %s), so %s reached nothing: az was not started and no URL was opened. "
              "The tracker module is the door to use here; it keeps the item as a notes "
              "file.")


class NoTracker(SystemExit):
    """A function that reaches the tracker was called on an install that has none.

    A SystemExit like every other refusal in this module, so a caller that already
    catches those catches this one too.
    """


def require_tracker(doing):
    """Raise unless this install has a tracker to reach. doing names the caller."""
    if TRACKER_KIND != "ado":
        raise NoTracker(NO_TRACKER % (TRACKER_KIND, doing))
    if not ORG:
        raise SystemExit("the site config names a tracker but no tracker.org, so %s has "
                         "no address to reach" % doing)


def token():
    require_tracker("ado_read.token")
    cmd = ("az account get-access-token --resource %s --query accessToken -o tsv"
           % ADO_RESOURCE)
    proc = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit("could not get a token: %s" % proc.stderr.strip())
    return proc.stdout.strip()


def request(url, tok, method="GET", body=None, content_type="application/json-patch+json"):
    require_tracker("ado_read.request")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer %s" % tok)
    if data is not None:
        req.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(req) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        raise SystemExit("%s %s: %s" % (err.code, url, err.read().decode("utf-8")[:400]))
    return json.loads(raw) if raw else {}


def scope_field(wit_type):
    return AC_FIELD if wit_type in AC_TYPES else DESCRIPTION


def assert_owned(fields, item):
    if not OWNER_MAIL:
        raise SystemExit("refusing to touch #%s: the site config names no tracker.owner "
                         "to check its assignee against" % item)
    assigned = (fields.get("System.AssignedTo") or {}).get("uniqueName", "")
    if not assigned:
        raise SystemExit("refusing to touch #%s: it has no assignee" % item)
    if assigned.lower() != OWNER_MAIL:
        raise SystemExit("refusing to touch #%s: it is assigned to %s, not Jon"
                         % (item, assigned))


def read_item(item, check_owner=True):
    require_tracker("ado_read.read_item")
    tok = token()
    url = "%s_apis/wit/workitems/%s?$expand=all&api-version=%s" % (ORG, item, WIT_API)
    raw = request(url, tok)
    fields = raw.get("fields", {})
    if check_owner:
        assert_owned(fields, item)
    relations = raw.get("relations", []) or []
    return {
        "id": raw.get("id"),
        "project": fields.get("System.TeamProject"),
        "type": fields.get("System.WorkItemType"),
        "fields": fields,
        "relations": relations,
        "attachments": [r for r in relations if r.get("rel") == "AttachedFile"],
    }


def parent_chain(item):
    require_tracker("ado_read.parent_chain")
    chain = []
    current = item
    for _ in range(6):
        raw = read_item(current, check_owner=False)
        parents = [r for r in raw["relations"]
                   if r.get("rel") == "System.LinkTypes.Hierarchy-Reverse"]
        if not parents:
            break
        current = int(parents[0]["url"].rstrip("/").split("/")[-1])
        chain.append({"id": current})
    return chain


def children(raw):
    """The direct children of an already read item, as {"id", "type", "title", "state"}."""
    require_tracker("ado_read.children")
    ids = [r["url"].rstrip("/").split("/")[-1] for r in raw["relations"]
           if r.get("rel") == "System.LinkTypes.Hierarchy-Forward"]
    if not ids:
        return []
    tok = token()
    found = []
    # The batch read takes 200 ids at most.
    for at in range(0, len(ids), 200):
        url = ("%s_apis/wit/workitems?ids=%s&fields=System.WorkItemType,System.Title,"
               "System.State&api-version=%s" % (ORG, ",".join(ids[at:at + 200]), WIT_API))
        for item in request(url, tok).get("value", []) or []:
            fields = item.get("fields", {})
            found.append({"id": item.get("id"), "type": fields.get("System.WorkItemType"),
                          "title": fields.get("System.Title") or "",
                          "state": fields.get("System.State")})
    return found


def vssps_base(org=None):
    """The identity service address for an organisation url, with no slash at the end.

    https://<acct>.visualstudio.com/ becomes https://<acct>.vssps.visualstudio.com and
    https://dev.azure.com/<acct>/ becomes https://vssps.dev.azure.com/<acct>. Any other
    shape raises, since a guessed host would send the token somewhere it does not belong.
    """
    text = str(org if org is not None else ORG or "").strip().rstrip("/")
    parts = urllib.parse.urlsplit(text)
    host = parts.netloc.lower()
    path = parts.path.strip("/")
    if parts.scheme == "https" and host.endswith(".visualstudio.com") and not path:
        account = host[:-len(".visualstudio.com")]
        if account and "." not in account:
            return "https://%s.vssps.visualstudio.com" % account
    if parts.scheme == "https" and host == "dev.azure.com" and path and "/" not in path:
        return "https://vssps.dev.azure.com/%s" % path
    raise SystemExit("cannot work out the identity service for the tracker address %r"
                     % (text,))


def identity(email):
    """The tracker identity behind one mailbox, as {"id": guid, "name": display name}.

    Exactly one match is taken. None, or more than one, raises and names the mailbox,
    because a mention that lands on the wrong person notifies them.
    """
    require_tracker("ado_read.identity")
    tok = token()
    url = ("%s/_apis/identities?searchFilter=General&filterValue=%s&queryMembership=None"
           "&api-version=%s" % (vssps_base(), urllib.parse.quote(str(email).strip()), WIT_API))
    found = request(url, tok).get("value", []) or []
    if len(found) != 1:
        raise SystemExit("expected one tracker identity for %s, found %d"
                         % (email, len(found)))
    return {"id": str(found[0]["id"]), "name": found[0].get("providerDisplayName") or ""}


def comments(item):
    require_tracker("ado_read.comments")
    tok = token()
    project = read_item(item)["project"]
    url = ("%s%s/_apis/wit/workItems/%s/comments?api-version=%s"
           % (ORG, urllib.parse.quote(project), item, COMMENTS_API))
    return request(url, tok).get("comments", [])


if __name__ == "__main__":
    print(json.dumps(read_item(int(sys.argv[1])), indent=2))
