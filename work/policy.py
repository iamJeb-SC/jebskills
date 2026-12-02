"""Work out which branches in a repository carry a blocking Azure DevOps branch policy.

A /work run must not push to a protected branch and must be free to push to one that is
not, so the answer has to be measured rather than guessed from a branch name. The
measurement is not where anyone would look for it first, which is the whole reason this
module exists.

Why the filter runs client-side. On 2026-09-02, `az repos policy list --repository-id
ef7aac80-7756-44ae-8350-f70a669e3409` returned an empty list for a repository that has
five real policy configurations, four of them enabled and blocking on refs/heads/master.
The CLI's own underlying request, GET /<project>/_apis/policy/configurations with the
scope set to that repository id with the dashes stripped, answered count 0 for the same
repository. Passing repositoryId= or refName= as query parameters is silently ignored
and returns every row unfiltered instead of erroring, 2515 rows in that project either
way. So there is exactly one honest read: pull the whole project's policy configurations
and filter the rows here. That takes under three seconds, which is cheap enough that
there is no reason to try to make the server do the filtering. If you came here about to
replace this with `az repos policy list` because it looks tidier, that call returns an
empty list and you will believe a protected branch is open.

Why the repository GUID cannot be skipped. A policy scope object carries repositoryId
and refName and never a repository name, so the rows can only be matched against a GUID.
`az repos show` is the cheapest way to turn a name into that GUID.

Why the read is paged and no shell is involved. The query string needs two parameters and
therefore an ampersand, and an ampersand in a bare argv element reaches cmd.exe through
the az batch file and splits the command there, which is why an earlier version built a
quoted shell string instead. Measured on 2026-09-02: passing the parameters through
`--uri-parameters api-version=7.1 $top=3000` leaves no ampersand in any argument, and the
no-shell call returned the same 2515 rows in three seconds. That removes the shell
entirely, and with it a command-injection path that ran through the remote url. The same
run showed $top is obeyed exactly and the response body carries only count and value, so
a full page is indistinguishable from a truncated one without the x-ms-continuationtoken
response header. See _policy_page for how that header is read and why a full page with no
readable token raises instead of answering.

Standard library plus the az CLI through subprocess. No third-party packages, no HTTP
library, no Azure SDK.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

import siteconfig

# The tracker's organisation url, from the site file. None on an install with no tracker.
ORG = siteconfig.get("tracker.org")
# What kind of tracker this install has. Branch policies are an Azure DevOps thing, so
# anything but ado has none to read and protected_branches says so without calling az.
TRACKER_KIND = str(siteconfig.get("tracker.kind") or "none").strip().lower()
ADO_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
POLICY_API = "7.1"
POLICY_PAGE = 3000
# A ceiling on the paging loop so a server that keeps handing back a token cannot spin
# forever. Twenty pages is 60000 configurations, against 2515 in the largest project here.
MAX_POLICY_PAGES = 20

CACHE_PATH = siteconfig.state_root() / "policy-cache.json"
CACHE_TTL_DAYS = 30
# How old a cached answer may be before it stops being usable even as an offline
# fallback. Past this the answer is old enough that a policy could have been added and
# nothing here would know, so the run is told the state is unknown instead.
CACHE_STALE_MAX_DAYS = 90

GIT_TIMEOUT = 30
AZ_TIMEOUT = 120

HEADS = "refs/heads/"
EVERY_BRANCH = "(every branch in the repository)"

# A project name this module is willing to put in a url or on an az command line. It is
# deliberately narrower than what Azure DevOps allows, because the name arrives from the
# origin remote and the projects it was written for have plain two-word names. A
# name outside this class raises PolicyUnknown, which reads as protected, so the cost of
# being too strict is a run that opens a pull request rather than one that pushes.
_SAFE_PROJECT = re.compile(r"^[A-Za-z0-9 ._~-]{1,200}$")

# The whole assembled url, checked before it is handed to az. The project segment used to
# be the only thing validated, on the claim that everything else was a module constant.
# That claim was false: org is built out of the origin remote, whose host group is [^/]+
# and therefore accepts quotes and ampersands. Measured on 2026-09-02, an origin of
# https://x.com"&echo PWNED>injected.txt&"y.com/Proj/_git/Repo made the old shell form
# write injected.txt before it raised. The shell is gone now, so this is defence in
# depth rather than the only guard, but a url is cheap to check and a remote url is
# attacker-controlled the moment a hostile clone or a fetched submodule sets it.
_SAFE_URL = re.compile(
    r"^https?://[A-Za-z0-9._~-]+(?::[0-9]{1,5})?"
    r"(?:/[A-Za-z0-9 ._~-]+)*/_apis/policy/configurations$")

# A continuation token as the API issues it, which is a policy configuration id. Anything
# outside this shape is refused rather than passed back to az.
_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9._~-]{1,200}$")

# az has no way to print a response header, so the only route to the continuation token
# is the header dump that --debug writes to stderr. Measured on 2026-09-02: a request for
# 100 of one project's 2515 configurations logged the line
# INFO: cli.azure.cli.core.util:     'x-ms-continuationtoken': '305'
# and a follow-up passing continuationToken=305 returned a page whose first row was id
# 305. A request that fits in one page logs no such line at all.
#
# The whole line is matched, logger name included, rather than searching the stream for
# the header name anywhere. A bare search over all of stderr also reads response bodies,
# which --debug dumps there too, so any policy field holding the text
# 'x-ms-continuationtoken': '999999' would be picked up as the token: measured, that
# skipped every row between the real end of a page and id 999999 and returned a short
# list with no error at all. This is a log format rather than an interface, so if az
# changes it no token is found, the page reads as possibly truncated, and the read raises
# rather than answering short.
_CONTINUATION = re.compile(
    r"^\s*(?:DEBUG|INFO|WARNING)\s*:\s*cli\.azure\.cli\.core\.util\s*:\s*"
    r"'x-ms-continuationtoken'\s*:\s*'([^']*)'\s*,?\s*$")

# The host group is a plain hostname with an optional port and nothing else. It used to
# be [^/]+, which accepts a quote, an ampersand and a redirect, and the host is the part
# of the org url every az call carries. Measured on 2026-09-02, an origin of
# https://x.com"&echo PWNED_BY_REMOTE_URL>injected.txt&"y.com/Proj/_git/Repo wrote
# injected.txt. Refusing the remote outright is the one guard that covers every az call
# rather than one of them, and a refused remote raises PolicyUnknown, which reads as
# protected.
_REMOTE = re.compile(
    r"^(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*)://(?:[^/@]+@)?"
    r"(?P<host>[A-Za-z0-9._~-]+(?::[0-9]{1,5})?)/(?P<path>.+)$")

# Characters cmd.exe acts on inside an argument. az on Windows resolves to az.CMD, and
# CreateProcess runs a .cmd through cmd.exe, so a bare argv element is re-expanded there
# and Python's own quoting does not stop it. Measured on 2026-09-02 with Python 3.12.10:
# the hostile origin above still wrote injected.txt through `az repos show --org <org>`
# in the no-shell argv form, after the same string had already been blocked from the az
# rest url. Every value that reaches an az argument is checked against this.
#
# A percent sign is in the set, and an earlier version of this line left it out on the
# reasoning that the policy url needs percent escapes and that the worst a %name% pair
# could do was substitute a variable and break the request. That was wrong and was
# measured wrong on 2026-09-02: az.cmd forwards its arguments with a bare %*, so cmd
# expands %name% inside the forwarded line, and a project name of %HOSTILE_VAR% out of a
# hostile remote, with that variable holding &echo INJECTED>file&, wrote the file. The
# url no longer needs an escape either, because az accepts an unencoded project segment
# and encodes it itself, measured returning the same 2515 rows for
# a project url with a space in its name.
_CMD_UNSAFE = re.compile(r'[&|<>^"%\r\n]')

# What the last protected_branches call did, so a caller can tell a fresh network read
# from a stale cache fallback. Rewritten on every call.
LAST_READ = {}


class PolicyUnknown(RuntimeError):
    """The branch policy state could not be measured.

    A caller treats PolicyUnknown as protected. Never as unprotected. That is not a
    stylistic preference: the failure mode this module was written around is a filter
    that returns nothing, and an empty result is indistinguishable from a broken filter
    or a dead token here. `az repos policy list` returns an empty list for a repository
    with four blocking policies on master, so "no rows came back" is not evidence that a
    branch is open, and anything that cannot be measured has to be assumed protected.
    """


def _fail(what, detail):
    return PolicyUnknown("%s: %s" % (what, (detail or "").strip() or "no output"))


def _child_env():
    """az is a Python application and its stdout encoding follows the locale.

    Without this, an az error page holding a character outside cp1252 crashed the CLI
    with a charmap encode error instead of reporting the real problem, which is how one
    failing call looked like a code defect rather than a bad URL.
    """
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run_argv(argv, timeout, what, want_stderr=False):
    """Run a command with no shell and return stdout, or raise PolicyUnknown.

    A non-zero exit carries the child's stderr into the exception and never turns into an
    empty list, because an empty list is the answer this module exists to distrust.

    Nothing in this module runs through a shell. The az rest call used to, because its
    query string holds an ampersand and an ampersand in a bare argv element is re-expanded
    by cmd.exe on its way through the az batch file. Passing the query through
    --uri-parameters removes the ampersand from every argument and makes the no-shell form
    work, which also removes the only place a remote url could reach a command line.

    want_stderr asks for the pair, which the policy read needs because the continuation
    token only exists in the --debug header dump on stderr.
    """
    try:
        proc = subprocess.run(argv, capture_output=True, encoding="utf-8",
                              errors="replace", timeout=timeout, env=_child_env())
    except subprocess.TimeoutExpired:
        raise _fail(what, "timed out after %ss" % timeout)
    except OSError as err:
        raise _fail(what, "could not run %s: %s" % (argv[0], err))
    if proc.returncode != 0:
        raise _fail(what, proc.stderr or proc.stdout)
    return (proc.stdout, proc.stderr) if want_stderr else proc.stdout


def _az():
    return shutil.which("az") or "az"


def _az_argv(what, *parts):
    """Build an az argv, refusing any argument cmd.exe would act on.

    There is no shell here, and this is still needed, which is the part that is easy to
    get wrong. az resolves to az.CMD on Windows and a .cmd is executed through cmd.exe,
    so cmd re-parses the command line that Python built and an ampersand or a redirect
    inside an argument runs there. Refusing the argument is cheaper than reasoning about
    cmd's quoting rules, and a refusal raises PolicyUnknown, which reads as protected.
    """
    argv = [_az()] + [str(p) for p in parts]
    for part in argv[1:]:
        if _CMD_UNSAFE.search(part):
            raise _fail(what, "an argument holds a character the command processor would "
                              "act on, so it will not be run: %r" % part)
    return argv


def _json(text, what):
    try:
        return json.loads(text)
    except ValueError as err:
        raise _fail(what, "could not parse the response: %s" % err)


def parse_remote(url):
    """Split an Azure DevOps remote url into org url, project and repository name.

    Two shapes are in use here and both have to parse. One checkout points at
    https://<org>.visualstudio.com/Some%20Project/_git/Some%20Repo with no collection
    segment, and another points at
    https://<org>.visualstudio.com/DefaultCollection/Other%20Project/_git/Other-Repo
    with one. The segment immediately before _git is always the project, so anything
    earlier is a collection and is returned separately rather than being mistaken for the
    project. Percent escapes are decoded, so the first url yields project "Some Project"
    and repository "Some Repo".

    The collection is left out of the returned org url on purpose. Both az calls work
    without it against a visualstudio.com host, and including it makes az repos
    show print a warning about Azure DevOps Server before answering correctly.
    """
    text = (url or "").strip()
    match = _REMOTE.match(text)
    if not match:
        raise ValueError("not an http remote url: %r" % text)
    segments = [s for s in match.group("path").split("/") if s]
    if "_git" not in segments:
        raise ValueError("no _git segment in remote url: %r" % text)
    cut = segments.index("_git")
    before, after = segments[:cut], segments[cut + 1:]
    if not before or not after:
        raise ValueError("remote url has no project or no repository: %r" % text)
    project = unquote(before[-1]).strip()
    repo = unquote(after[0]).strip()
    if repo.endswith(".git"):
        repo = repo[:-4].strip()
    if not project or not repo:
        raise ValueError("remote url has an empty project or repository: %r" % text)
    host = match.group("host")
    org = "%s://%s/" % (match.group("scheme"), host)
    collection = unquote(before[-2]) if len(before) > 1 else None
    if host.lower().endswith("dev.azure.com"):
        # On the modern host the organization is the first path segment rather than
        # part of the hostname, so the org url has to carry it. Returning the bare
        # host sent both az calls to a url with no organization in it, which cannot
        # answer for any project. None of the three repositories here are on this
        # host today, which is why it went unnoticed.
        org = "%s://%s/%s/" % (match.group("scheme"), host, before[0])
        if len(before) > 1:
            collection = unquote(before[-2]) if len(before) > 2 else None
        else:
            # dev.azure.com/org/_git/Repo is the shortened form Azure DevOps emits when
            # the repository name equals the project name, and it has no project segment
            # at all. Reading the organization as the project sent the az call to a
            # project that does not exist, which raised PolicyUnknown rather than
            # answering wrongly, but it is the same class of bug as the org handling
            # above.
            project = repo
            collection = None
    return {
        "org": org,
        "collection": collection,
        "project": project,
        "repo": repo,
        "remote": text,
    }


def default_branch(repo_path):
    """Short name of the remote default branch, or None when the remote head is unset.

    origin/HEAD is frequently missing in a fresh clone, and that is a normal state rather
    than a failed measurement, so this one git call is allowed to fail without raising.
    """
    argv = ["git", "-C", str(repo_path), "symbolic-ref", "--short",
            "refs/remotes/origin/HEAD"]
    try:
        out = _run_argv(argv, GIT_TIMEOUT, "git symbolic-ref")
    except PolicyUnknown:
        return None
    name = out.strip()
    if not name:
        return None
    return name.split("/", 1)[1] if name.startswith("origin/") else name


def repo_identity(repo_path):
    """Read the origin url and default branch locally, and parse the project out of them.

    Entirely offline and measured at 0.085 seconds, so it is safe to call on every gate
    check. The parsed project and repository name come back alongside the git facts
    because every later call needs them together.
    """
    path = Path(repo_path)
    out = _run_argv(["git", "-C", str(path), "remote", "get-url", "origin"],
                    GIT_TIMEOUT, "git remote get-url origin")
    try:
        parsed = parse_remote(out.strip())
    except ValueError as err:
        raise _fail("git remote get-url origin", str(err))
    parsed["repo_path"] = str(path)
    parsed["default_branch"] = default_branch(path)
    return parsed


def repo_id(org, project, repo_name):
    """Turn a repository name into its GUID, which is the only key policy scopes carry."""
    argv = _az_argv("az repos show", "repos", "show", "--org", org, "--project", project,
                    "--repository", repo_name, "-o", "json")
    raw = _json(_run_argv(argv, AZ_TIMEOUT, "az repos show"), "az repos show")
    guid = (raw or {}).get("id")
    if not guid:
        raise _fail("az repos show", "no id in the response for %r" % repo_name)
    return guid


WHAT_POLICY = "az rest policy configurations"


def configurations_url(org, project):
    """The policy configurations url for one project, with no query string on it.

    The query string is passed separately through --uri-parameters, so this returns the
    path only. Both the project segment and the whole assembled url are checked, because
    org comes out of the origin remote and is no more trustworthy than the project name.

    The project is not percent-encoded. It used to be, and the escapes it produced were
    the one legitimate reason a percent sign had to be allowed through to a command line
    that cmd.exe re-expands, which is what made the %HOSTILE_VAR% injection possible.
    Measured on 2026-09-02, az takes the segment unencoded and encodes it itself, so
    a project url with a space in its name returned the same 2515 rows. A name holding
    anything outside _SAFE_PROJECT is refused rather than escaped.
    """
    if not _SAFE_PROJECT.match(str(project or "")):
        raise _fail(WHAT_POLICY, "project name is not a plain name: %r" % project)
    url = "%s%s/_apis/policy/configurations" % (
        org if org.endswith("/") else org + "/", project)
    if not _SAFE_URL.match(url):
        raise _fail(WHAT_POLICY, "the assembled url is not a plain Azure DevOps policy "
                                 "configurations url: %r" % url)
    return url


def _policy_page(url, token=None):
    """One page of policy configurations, plus the continuation token if there is one.

    --debug is on because the token exists only in the header dump it writes to stderr.
    The body carries count and value and nothing else, so without the header a page that
    came back exactly full is indistinguishable from a page that was cut short, and a cut
    short read drops rows silently. Dropping one repository's four rows returns an empty
    protected list, which a caller reads as permission to push to master.
    """
    params = ["api-version=%s" % POLICY_API, "$top=%d" % POLICY_PAGE]
    if token is not None:
        if not _SAFE_TOKEN.match(str(token)):
            raise _fail(WHAT_POLICY, "the continuation token is not a plain id: %r" % token)
        params.append("continuationToken=%s" % token)
    argv = _az_argv(WHAT_POLICY, "rest", "--method", "get", "--url", url,
                    "--uri-parameters", *params,
                    *("--resource", ADO_RESOURCE, "-o", "json", "--debug"))
    out, err = _run_argv(argv, AZ_TIMEOUT, WHAT_POLICY, want_stderr=True)
    raw = _json(out, WHAT_POLICY)
    if not isinstance(raw, dict):
        # A bare list body used to reach (raw or {}).get and raise AttributeError, which
        # is not PolicyUnknown, so is_protected's handler did not convert it and the
        # exception escaped the module.
        raise _fail(WHAT_POLICY, "the response body is a %s, not an object"
                    % type(raw).__name__)
    rows = raw.get("value")
    if rows is None:
        raise _fail(WHAT_POLICY, "no value array in the response")
    if not isinstance(rows, list):
        raise _fail(WHAT_POLICY, "the value field is a %s, not a list" % type(rows).__name__)
    token = None
    for line in (err or "").splitlines():
        found = _CONTINUATION.match(line)
        if found:
            token = found.group(1)
    return rows, token


def blocking_policies(org, project):
    """Every policy configuration in the project, unfiltered, as raw rows.

    The whole project comes back because the server side filters do not work: see the
    module docstring. Filtering is blocking_branches' job.

    $top is a page size rather than a limit. Measured on 2026-09-02, the API obeys it
    exactly, one project holds 2515 configurations and 394 of them sit on refs/heads/master
    alone, so the old fixed 3000 left 16 percent of headroom in a project that grows. A
    page that comes back full is followed with the continuation token, and a full page
    with no readable token raises rather than answering, because the alternative is
    reporting a truncated read as a complete one.
    """
    url = configurations_url(org, project)
    rows = []
    token = None
    seen = set()
    for _ in range(MAX_POLICY_PAGES):
        page, token = _policy_page(url, token)
        rows.extend(page)
        if len(page) < POLICY_PAGE:
            return rows
        if not token:
            raise _fail(WHAT_POLICY,
                        "the read came back with a full page of %d rows and no "
                        "continuation token, so it may have been truncated and the "
                        "answer cannot be trusted" % POLICY_PAGE)
        if token in seen:
            raise _fail(WHAT_POLICY, "the continuation token %r repeated, so the paging "
                                     "is not advancing" % token)
        seen.add(token)
    raise _fail(WHAT_POLICY, "more than %d pages of policy configurations, which is far "
                             "past anything measured here" % MAX_POLICY_PAGES)


def _guid(text):
    """One repository GUID reduced to the form the comparison uses.

    Braces are stripped as well as whitespace and case, because Azure DevOps writes a
    GUID both ways and a repositoryId of {ef7aac80-...} against a bare ef7aac80-... was
    measured comparing unequal and returning no protected branches at all.
    """
    return str(text).strip().strip("{}").strip().lower()


def _wanted(guid):
    text = _guid(guid or "")
    if not text:
        raise ValueError("a repository GUID is required to filter policy rows")
    return text


def _counts(row):
    """A row only constrains a push when it is on, blocking, and not deleted.

    Only the JSON literal false turns isEnabled or isBlocking off, and only the JSON
    literal true turns isDeleted on. Every other value, absent and null included, leaves
    the row counting. Reading an absent field as false dropped the row, and a dropped row
    reads as an open branch, which is the one direction this module must never fail in.
    An earlier fix special cased None alone, which still dropped a row whose isEnabled
    was 0 or an empty list.

    A string "false" therefore counts as enabled. That is deliberate: it errs towards
    calling a branch protected. Zero of the 2515 rows measured on 2026-09-02 carry
    anything but a JSON boolean in any of the three fields, so nothing here is a live
    shape, and all of it is the safe reading of a shape nobody has seen.
    """
    return (row.get("isEnabled") is not False
            and row.get("isBlocking") is not False
            and row.get("isDeleted") is not True)


def _scopes_for(rows, wanted):
    """Every counting scope that covers this repository.

    A null repositoryId is Azure DevOps' project-wide scope and covers every repository
    in the project, this one included, so it has to match rather than be read as
    "some other repository". Treating null as a non-match dropped a blocking policy
    silently, and a dropped policy reads as an open branch.

    The shape of settings and scope is checked rather than assumed. A settings.scope that
    is a dict rather than a list used to raise AttributeError out of the iteration, which
    is not PolicyUnknown, so is_protected's handler did not convert it to True and the
    exception escaped the module instead of reading as protected.
    """
    for row in rows or []:
        if not isinstance(row, dict):
            raise _fail(WHAT_POLICY, "a policy row is a %s, not an object"
                        % type(row).__name__)
        if not _counts(row):
            continue
        settings = row.get("settings")
        if settings is None:
            settings = {}
        if not isinstance(settings, dict):
            raise _fail(WHAT_POLICY, "settings on policy %s is a %s, not an object"
                        % (row.get("id"), type(settings).__name__))
        scopes = settings.get("scope")
        if scopes is None:
            scopes = []
        if not isinstance(scopes, list):
            raise _fail(WHAT_POLICY, "settings.scope on policy %s is a %s, not a list"
                        % (row.get("id"), type(scopes).__name__))
        for scope in scopes:
            if not isinstance(scope, dict):
                raise _fail(WHAT_POLICY, "a scope on policy %s is a %s, not an object"
                            % (row.get("id"), type(scope).__name__))
            # refName and matchKind decide which branches a scope covers, so their type
            # is checked the same way the four fields above are. Measured on 2026-09-02:
            # a scope with matchKind Exact and a refName of 12345, ["refs","heads",
            # "master"], {"path": "refs/heads/master"} or true fell out of both
            # blocking_branches and blocking_prefixes with no error, because str() of it
            # is truthy and does not begin refs/heads/, so a protected branch vanished
            # from the answer entirely.
            for field in ("refName", "matchKind"):
                value = scope.get(field)
                if value is not None and not isinstance(value, str):
                    raise _fail(WHAT_POLICY, "%s on policy %s is a %s, not text"
                                % (field, row.get("id"), type(value).__name__))
            scoped = scope.get("repositoryId")
            if scoped is None or _guid(scoped) == wanted:
                yield scope


def _match_kind(scope):
    """The scope's matchKind, lowercased, or an empty string when it does not say one.

    Absent, null and empty all come back as the empty string rather than as Exact. An
    absent matchKind used to default to Exact, and a scope of {"repositoryId": ...,
    "refName": "refs/heads/releases/"} with no matchKind then answered with the branch
    name "releases", after which a caller was free to push to releases/2026-09. One of
    the 2515 scopes measured on 2026-09-02 omits matchKind, so the API really does leave
    it out, though that one carries no refName either and was already being read as
    covering every branch. An unknown match kind belongs to blocking_prefixes, which
    makes the module raise.
    """
    raw = scope.get("matchKind")
    if raw is None:
        return ""
    return str(raw).strip().lower()


def blocking_branches(rows, guid):
    """Branch short names in one repository that carry an enabled blocking policy.

    A row counts only when isEnabled and isBlocking are both true, it is not deleted, and
    one of its scope entries names this repository GUID with matchKind Exact and a
    refs/heads/ ref. One repository has a build policy on refs/heads/main that is disabled,
    and it must not count; its four enabled blocking policies on refs/heads/master are
    four separate rows and collapse to the single name "master". A nested name keeps all
    of its segments, because the corpus really does hold branches such as DV/47733 and
    reporting only the last segment would match nothing.

    Only exactly scoped branches come back here. A prefix scope, or a scope with no
    refName at all, protects a set of branches that cannot be written as a branch name,
    so those are blocking_prefixes' job and protected_branches refuses to answer when it
    finds any.
    """
    wanted = _wanted(guid)
    names = set()
    for scope in _scopes_for(rows, wanted):
        ref = str(scope.get("refName") or "").strip()
        # Only an Exact scope names a single branch. Anything else, an unknown match kind
        # included, is blocking_prefixes' job.
        if _match_kind(scope) != "exact":
            continue
        # Case-insensitive, because the refName casing is not guaranteed and a row
        # spelled REFS/HEADS/master was measured being dropped here while the GUID
        # comparison in _scopes_for was deliberately case-insensitive.
        if not ref.lower().startswith(HEADS):
            continue
        short = ref[len(HEADS):].strip().strip("/")
        if short:
            names.add(short)
    return sorted(names)


def blocking_prefixes(rows, guid):
    """Blocking scopes on this repository that cover a set of branches, not one branch.

    Two shapes land here. A scope with matchKind Prefix protects every branch under a
    prefix, so a Prefix scope on refs/heads/releases/ covers releases/2026-09 and every
    other branch in that folder. A scope with a repositoryId and no refName at all covers
    every branch in the repository; the measured corpus holds exactly one of those, an
    enabled blocking file size restriction on an unrelated repository.

    Neither can be written as a branch name, and reporting the folder string as if it
    were a branch is worse than useless: it makes releases/2026-09 read as free to push
    while looking like a real measurement. So they are collected separately and
    protected_branches raises PolicyUnknown when this returns anything, which a caller
    treats as protected. No Prefix row appears in the 2515 rows measured on 2026-09-02,
    so this is a fail-safe rather than a live code path.

    The match kind is tested before the refs/heads/ test, and the order is the whole
    point. With the ref test first, a Prefix scope whose refName is refs/, refs/he,
    REFS/, refs/heads with no trailing slash, or * was discarded by both functions and
    the pair answered branches [] and prefixes [], so a scope protecting every branch in
    the repository read as no protection at all. Against the real corpus, with
    one repository protected only by a Prefix scope on refs/heads, protected_branches
    returned an empty list. Any counting scope with a match kind that is not Exact lands
    here whatever its ref looks like.
    """
    wanted = _wanted(guid)
    found = set()
    for scope in _scopes_for(rows, wanted):
        ref = str(scope.get("refName") or "").strip()
        if not ref:
            found.add(EVERY_BRANCH)
            continue
        if _match_kind(scope) != "exact":
            found.add(ref)
    return sorted(found)


def load_cache():
    try:
        raw = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def save_cache(cache):
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CACHE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, CACHE_PATH)
    return cache


def _same_path(left, right):
    if not left or not right:
        return False
    return os.path.normcase(os.path.normpath(str(left))) == os.path.normcase(
        os.path.normpath(str(right)))


def _usable(guid, entry):
    """An entry only counts when it is shaped like one and sits under a real GUID key.

    The branches value has to be a list and every element has to be a string. An entry
    missing its branch list would otherwise read as a hit with no protected branches,
    which is the one wrong answer this module must never give, because a caller takes it
    as permission to push. Anything malformed is treated as absent, so the run either
    measures again or raises PolicyUnknown.

    The element check is not tidiness. A cached [123] came back as [123], and run_record
    then coerces with str(), so the record stored ["123"] while the gate's membership
    test against "master" failed and the push was allowed. A mixed ["master", 123] was
    worse still: sorted() raised TypeError, which is not PolicyUnknown, so is_protected's
    handler did not convert it and the exception escaped the module. SKILL.md calls
    protected_branches with no refresh, so the cache hit is the normal path rather than
    an edge.
    """
    if not (bool(guid) and isinstance(guid, str) and isinstance(entry, dict)):
        return False
    branches = entry.get("branches")
    return isinstance(branches, list) and all(isinstance(b, str) for b in branches)


def _rank(pair):
    """Freshest first, and on a tie the entry claiming more protected branches wins.

    Two entries can name the same repository path under different GUID keys, after a
    repository is recreated or a cache is merged by hand. Taking whichever came first in
    file order let a stale empty entry beat a correct one that named master, with both
    inside the TTL so neither the age check nor the stale note ever fired. Ordering makes
    that deterministic, and the tie-break leans towards reporting a branch as protected.
    """
    _, entry = pair
    age = entry_age_days(entry)
    return (age if age is not None else float("inf"), -len(entry.get("branches") or []))


def _find_entry(cache, identity):
    """Look an entry up by repository path, then by project and repository name.

    The cache is keyed by GUID because that is what the policy rows are keyed by, but a
    lookup cannot know the GUID without an az call, and a cache hit that still had to
    call az would not be a cache hit. So each entry stores the path and names it was
    measured for and the lookup goes through those.

    Both lookups check the project and repository name. The path lookup used to match on
    the path alone, and because a cache hit makes no az call the GUID key is never
    compared against the repository's real GUID either, so nothing checked that the entry
    described the same repository. An entry recording one repository with no
    protected branches, keyed under a made-up GUID but carrying the path of another
    checkout, was served for a lookup of that other repository and answered with an empty
    list. A path is reused whenever a working tree is deleted and re-cloned from a
    different repository, or a folder is renamed, and entries are pruned only when the
    matched entry's own GUID turns out to be wrong, so nothing ages the wrong one out.
    """
    usable = [(guid, entry) for guid, entry in cache.items() if _usable(guid, entry)]
    by_name = [p for p in usable
               if p[1].get("project") == identity.get("project")
               and p[1].get("repo") == identity.get("repo")]
    by_path = [p for p in by_name if _same_path(p[1].get("repo_path"),
                                                identity.get("repo_path"))]
    matches = by_path or by_name
    if not matches:
        return None, None
    matches.sort(key=_rank)
    if len(matches) > 1:
        _note("the cache holds %d entries for %s, so the freshest was used: %s"
              % (len(matches), identity.get("repo"), ", ".join(g for g, _ in matches)))
    return matches[0]


def entry_age_days(entry):
    """Age of a cache entry in days, or None when the timestamp cannot be read."""
    try:
        stamp = datetime.fromisoformat(entry.get("measured"))
    except (AttributeError, TypeError, ValueError):
        return None
    return (datetime.now() - stamp).total_seconds() / 86400.0


def _is_fresh(entry):
    """Fresh means measured, in the past, and inside the TTL.

    A future timestamp is rejected rather than treated as young, because a clock skew or
    a hand edit would otherwise make an entry fresh for as long as it sat there.
    """
    age = entry_age_days(entry)
    return age is not None and 0 <= age <= CACHE_TTL_DAYS


def _note(text):
    LAST_READ["note"] = text
    sys.stderr.write("policy: %s\n" % text)


def _refuse_stale(entry, err):
    """Raise unless this expired entry is still worth handing back offline.

    The offline fallback had no bounds at all and would serve anything the lookup found.
    Measured with the network stubbed to raise: an entry with no measured field, an entry
    dated nine days into the future and an entry four hundred days old were all returned
    as answers. _is_fresh refuses all three, but that only guards the cache hit path and
    the exception handler read the branches out regardless.

    Three bounds. The timestamp has to parse, because an answer whose age is unknown
    cannot be weighed at all. It cannot be in the future, since a clock skew or a hand
    edit would otherwise buy an entry unlimited life. And it has to be inside
    CACHE_STALE_MAX_DAYS.

    An empty branch list is refused outright however young it is. A stale answer is worth
    serving only when it says a branch is protected, because that is the direction that
    keeps a run safe. Serving an empty one is exactly the failure to avoid:
    one repository's master is genuinely unprotected today and cached as an empty
    list, so add a policy to it, let the az token expire, and an unbounded fallback hands
    back the old empty answer and the run pushes to master.
    """
    age = entry_age_days(entry)
    if age is None:
        raise PolicyUnknown(
            "could not reach Azure DevOps (%s) and the cached answer carries no readable "
            "measurement time, so its age cannot be judged. Treat every branch as "
            "protected." % err)
    if age < 0:
        raise PolicyUnknown(
            "could not reach Azure DevOps (%s) and the cached answer is dated %.1f days "
            "in the future, so it cannot be trusted. Treat every branch as protected."
            % (err, -age))
    if age > CACHE_STALE_MAX_DAYS:
        raise PolicyUnknown(
            "could not reach Azure DevOps (%s) and the cached answer is %.0f days old, "
            "past the %d day limit for an offline answer. Treat every branch as "
            "protected." % (err, age, CACHE_STALE_MAX_DAYS))
    if not entry.get("branches"):
        raise PolicyUnknown(
            "could not reach Azure DevOps (%s) and the only cached answer, measured %s, "
            "says no branch is protected. An empty answer that cannot be re-measured is "
            "worth nothing, because a policy added since would look identical. Treat "
            "every branch as protected." % (err, entry.get("measured")))


# What a run or its owner reads when an install with no tracker cannot tell which branch
# is the default one. The fix is a single git command, so the text says it.
NO_REMOTE_HEAD = ("this install has no tracker, so the one branch a run may not push is the "
                  "repository's default branch, and refs/remotes/origin/HEAD does not say "
                  "which that is in %s. Set it with git remote set-head origin -a and then "
                  "call run_record.refresh_policy again.")


def _without_a_tracker(repo_path):
    """The protected branches of a repository on an install with no tracker.

    With no Azure DevOps there is no branch policy to read, and the rule that is left is
    the house one: a run does not push the default branch. So the answer is that one
    branch, read from the local repository as whatever refs/remotes/origin/HEAD points
    at. Nothing here touches the network and az is never started. When the ref is missing
    the default branch is not known, and that is PolicyUnknown, which a caller treats as
    protected, with a message that says how to set it.
    """
    found = default_branch(repo_path)
    if not found:
        raise PolicyUnknown(NO_REMOTE_HEAD % (repo_path,))
    LAST_READ.update(source="local-git", repo_path=str(repo_path), default_branch=found)
    return [found]


def protected_branches(repo_path, refresh=False):
    """Sorted branch short names in this repository that carry a blocking policy.

    This is the one function a caller needs. It reads from the cache and only goes to the
    network when the cache has nothing usable for this repository, when the entry is
    older than the thirty day TTL, or when refresh is true.

    A present but expired entry is returned rather than treated as a miss when the
    network read fails, but only within limits, because the fallback used to have none.
    A laptop that is offline or holding a stale az token must not be the reason a run
    either blocks forever or wrongly believes a protected branch is open, so a stale
    answer is handed back with a note on stderr and in LAST_READ saying how old it is.
    The limits are in _stale_answer. A complete miss with no usable entry raises
    PolicyUnknown, and a caller treats that as protected. So does a repository carrying a
    prefix scoped policy, whose branch set cannot be written as a list of names.

    An install whose site file names no Azure DevOps tracker has no branch policy to read,
    and the answer there comes from the local repository alone: see _without_a_tracker.
    """
    LAST_READ.clear()
    if TRACKER_KIND != "ado":
        return _without_a_tracker(repo_path)
    identity = repo_identity(repo_path)
    cache = load_cache()
    guid, entry = _find_entry(cache, identity)

    if entry is not None and _is_fresh(entry) and not refresh:
        LAST_READ.update(source="cache", repo_id=guid, project=identity["project"],
                         repo=identity["repo"], measured=entry.get("measured"),
                         age_days=entry_age_days(entry))
        return sorted(entry["branches"])

    try:
        fresh_guid = repo_id(identity["org"], identity["project"], identity["repo"])
        rows = blocking_policies(identity["org"], identity["project"])
    except PolicyUnknown as err:
        if entry is None:
            raise
        _refuse_stale(entry, err)
        age = entry_age_days(entry)
        LAST_READ.update(source="cache-stale", repo_id=guid, project=identity["project"],
                         repo=identity["repo"], measured=entry.get("measured"),
                         age_days=age, error=str(err))
        _note("could not reach Azure DevOps (%s), so this is a cached answer measured %s"
              % (err, entry.get("measured")))
        return sorted(entry["branches"])

    branches = blocking_branches(rows, fresh_guid)
    prefixes = blocking_prefixes(rows, fresh_guid)
    if prefixes:
        raise PolicyUnknown(
            "%s in %s carries a blocking policy scoped to %s rather than to a named "
            "branch, so the protected set cannot be written as a list of branch names. "
            "Treat every branch here as protected and open a pull request."
            % (identity["repo"], identity["project"], "; ".join(prefixes)))

    if guid is not None and guid != fresh_guid:
        cache.pop(guid, None)
    measured = datetime.now().isoformat(timespec="seconds")
    cache[fresh_guid] = {
        "repo_path": identity["repo_path"],
        "project": identity["project"],
        "repo": identity["repo"],
        "branches": branches,
        "measured": measured,
    }
    # A cache write that fails must not throw away a measurement that succeeded. A
    # read-only cache file turned a good answer into an uncaught PermissionError, which
    # is not PolicyUnknown, so no caller here was catching it.
    try:
        save_cache(cache)
    except OSError as err:
        _note("measured, but the cache could not be written: %s" % err)
    LAST_READ.update(source="network", repo_id=fresh_guid, project=identity["project"],
                     repo=identity["repo"], measured=measured, age_days=0.0,
                     rows=len(rows))
    return branches


def is_protected(repo_path, branch, refresh=False):
    """True when this branch carries a blocking policy. PolicyUnknown counts as true."""
    try:
        return branch in protected_branches(repo_path, refresh=refresh)
    except PolicyUnknown:
        return True


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="policy.py",
        description="Report which branches in a repository carry a blocking "
                    "Azure DevOps branch policy.")
    parser.add_argument("repo_path", nargs="?", default=os.getcwd(),
                        help="path to the git working tree, default the current directory")
    parser.add_argument("--refresh", action="store_true",
                        help="measure against Azure DevOps instead of reading the cache")
    parser.add_argument("--show", action="store_true",
                        help="print the cache and exit")
    args = parser.parse_args(argv)

    if args.show:
        print("cache: %s" % CACHE_PATH)
        cache = load_cache()
        if not cache:
            print("  empty or unreadable")
            return 0
        for guid, entry in sorted(cache.items(), key=lambda kv: str(kv[1])):
            age = entry_age_days(entry)
            print("  %s  %s" % (guid, entry.get("repo_path")))
            print("    project %s, repo %s" % (entry.get("project"), entry.get("repo")))
            print("    protected: %s" % (", ".join(entry.get("branches") or []) or "none"))
            print("    measured %s%s" % (entry.get("measured"),
                                         "" if age is None else " (%.1f days old)" % age))
        return 0

    try:
        branches = protected_branches(args.repo_path, refresh=args.refresh)
    except PolicyUnknown as err:
        print("policy state unknown for %s: %s" % (args.repo_path, err))
        print("treat every branch as protected until this reads clean.")
        return 2

    print("repo path      %s" % args.repo_path)
    print("project        %s" % LAST_READ.get("project"))
    print("repository     %s (%s)" % (LAST_READ.get("repo"), LAST_READ.get("repo_id")))
    print("read from      %s" % LAST_READ.get("source"))
    if LAST_READ.get("rows") is not None:
        print("rows scanned   %s" % LAST_READ["rows"])
    print("measured       %s" % LAST_READ.get("measured"))
    print("protected      %s" % (", ".join(branches) or "none"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
