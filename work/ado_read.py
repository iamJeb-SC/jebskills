"""Read an Azure DevOps work item and everything a specification draft needs from it.

The project is read off the item rather than assumed, because items moved between
projects in July 2026. Ownership is checked the way ado_note.py checks it, since every
downstream action either notifies the assignee or changes their item.
"""

import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

ORG = "https://sevencorners.visualstudio.com/"
ADO_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
WIT_API = "7.1"
COMMENTS_API = "7.1-preview.3"
OWNER_MAIL = "jon.eberly@sevencorners.com"

AC_TYPES = {"User Story", "Maintenance", "Research", "Compliance"}
AC_FIELD = "Microsoft.VSTS.Common.AcceptanceCriteria"
DESCRIPTION = "System.Description"


def token():
    cmd = ("az account get-access-token --resource %s --query accessToken -o tsv"
           % ADO_RESOURCE)
    proc = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit("could not get a token: %s" % proc.stderr.strip())
    return proc.stdout.strip()


def request(url, tok, method="GET", body=None, content_type="application/json-patch+json"):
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
    assigned = (fields.get("System.AssignedTo") or {}).get("uniqueName", "")
    if not assigned:
        raise SystemExit("refusing to touch #%s: it has no assignee" % item)
    if assigned.lower() != OWNER_MAIL:
        raise SystemExit("refusing to touch #%s: it is assigned to %s, not Jon"
                         % (item, assigned))


def read_item(item, check_owner=True):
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


def comments(item):
    tok = token()
    project = read_item(item)["project"]
    url = ("%s%s/_apis/wit/workItems/%s/comments?api-version=%s"
           % (ORG, urllib.parse.quote(project), item, COMMENTS_API))
    return request(url, tok).get("comments", [])


if __name__ == "__main__":
    print(json.dumps(read_item(int(sys.argv[1])), indent=2))
