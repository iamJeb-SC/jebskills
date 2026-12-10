"""Resolve a tool call to a gated action class, or to None.

Deliberately not a content matcher. A gate that looked for a token in the command string
was defeated in seconds by splitting the token across two arguments and, separately, by
base64 decoding it. So the command is tokenised, quoting and empty-string concatenation
are collapsed, and the decision is made on the program and its target. Anything that
hands an opaque payload to a shell is denied on that basis alone rather than inspected.

A command is split into segments and every segment is classified, because deciding the
whole string from the first program recognised let one leading read disarm everything
after it. On 2026-09-02 `sf org display && sqlcmd -S <production host> -Q "DELETE FROM
dbo.T"` classified as nothing at all and ran with a live build record. The strictest class any
segment produces is now the answer, and salesforce-write and default-branch-push, the
two that have no approval word, win over anything weaker in the same command.

One thing this does not recognise is a production host reached by any spelling that is
not on the host list. An IP address is the obvious case, and a CNAME or any other
internal alias is the same hole: a connection string carrying a name that resolves to
a production host without saying so classifies as nothing and is allowed. The list is
a list of names and cannot be anything else without a resolver, so this is a disclosed
limit rather than an oversight, and it is wider than the IP case alone. The list itself
is production.hosts in the site file, and an install with no site file has none.

The other disclosed limit is a mutation this cannot see. The verb list plus the sp_ and
usp_ prefixes cover the spellings in use here, and a stored procedure called through
CommandType rather than through EXEC is caught only because StoredProcedure is itself
in the list. A procedure named without either prefix, invoked in a way that says none
of the verbs, reaches production and classifies as nothing.
"""

import json
import fnmatch
import functools
import os
import re
import shlex
import subprocess
import time
from datetime import date
from pathlib import Path

import siteconfig

try:
    import readers
except ImportError:  # an installed copy without readers.py fails closed, see _readers_verdict
    readers = None
try:
    import preprod_store
except ImportError:  # without it nothing is declared, which leaves every object production
    preprod_store = None

CLASSES = ("azure-mutate", "prod-write", "preprod-write", "workspace-publish",
           "default-branch-push", "grant", "outbound-message", "mcp-write",
           "salesforce-write")

# Which class wins when two segments of one command produce two different ones. The two
# at the front have no approval word at all, so a weaker class must never mask them: a
# command that opens a pull request and then pushes master is a push to master.
CLASS_PRECEDENCE = ("salesforce-write", "default-branch-push", "prod-write", "grant",
                    "azure-mutate", "workspace-publish", "outbound-message", "mcp-write",
                    "preprod-write")

MARKER_STORE = siteconfig.state_root()
# The folder that holds desk and work in the checkout, as the installer recorded it, or
# None on a machine where nothing recorded one. TOOLING_NAME is its last component as it
# is spelled on disk, which is what a copy of the tooling in any other checkout or
# worktree is recognised by.
TOOLING_SOURCE = siteconfig.get("install.tooling_root") or None
TOOLING_NAME = Path(TOOLING_SOURCE).name if TOOLING_SOURCE else ""


def _tooling_is_checkout():
    """Whether the installer recorded the tooling root as the root of a git checkout.

    When it is, a git worktree of that repository is a sibling folder named for it, with
    work and desk directly inside, and not a folder of the tooling root's own name one
    level down in some other checkout. The key is absent or false everywhere the tooling
    sits inside a larger repository. It is not a key siteconfig checks, so it is checked
    here, and anything but true or false is refused the way a damaged site is.
    """
    recorded = siteconfig.get("install.tooling_is_checkout", False)
    if not isinstance(recorded, bool):
        raise siteconfig.SiteConfigError(
            "the site file %s: install.tooling_is_checkout must be true or false"
            % (siteconfig.site_file(),))
    return recorded and bool(TOOLING_NAME)


TOOLING_IS_CHECKOUT = _tooling_is_checkout()
# Both the repository checkout, which is the source of truth, and the copy
# installed outside any git working tree, which is what the hooks actually
# run from once installed, are the gate's own code and are protected the
# same way: a branch switch in the repository must not change what a live
# session enforces, and a session must not be able to edit either copy of
# the rules it is judged by. With no tooling root recorded only the installed
# copy is known by its path.
TOOLING_ROOTS = tuple(
    ([Path(TOOLING_SOURCE) / "work"] if TOOLING_SOURCE else [])
    + [siteconfig.installed_root()])
SETTINGS_FILE = siteconfig.settings_file()
# How a denial names the two tooling folders, with the folder's own name when there is one.
# Under a checkout root the path that was refused may be in a worktree of another name, so
# the label says so and does not spell a path that might not be the one.
if not TOOLING_NAME:
    WORK_TOOLING_LABEL = "the work tooling directory"
    DESK_TOOLING_LABEL = "the desk's own code"
    DESK_TOOLING_WHERE = ""
elif TOOLING_IS_CHECKOUT:
    WORK_TOOLING_LABEL = ("the work tooling directory (work in %s or in a worktree of it)"
                          % TOOLING_NAME)
    DESK_TOOLING_LABEL = "the desk's own code (desk in %s or in a worktree of it)" % TOOLING_NAME
    DESK_TOOLING_WHERE = "the desk folder of %s or of a worktree of it" % TOOLING_NAME
else:
    WORK_TOOLING_LABEL = "the work tooling directory (%s\\work)" % TOOLING_NAME
    DESK_TOOLING_LABEL = "the desk's own code (%s\\desk)" % TOOLING_NAME
    DESK_TOOLING_WHERE = "%s\\desk" % TOOLING_NAME


def _lowered(values):
    """Site values as lower case text, with anything empty left out."""
    return tuple(str(value).strip().lower() for value in values or () if str(value).strip())

AZ_READ_VERBS = {"show", "list", "get", "get-access-token", "query", "check-name"}
GRANT_HEADS = (("role", "assignment"), ("ad", "app"), ("ad", "sp"), ("identity",))
OPAQUE = re.compile(r"\b(base64|frombase64string|iex|invoke-expression|eval)\b", re.I)
# The production hosts, from the site file. An install with none has no production to
# guard, so no command classes as a write to one because of a host it names.
PROD_HOSTS = _lowered(siteconfig.get("production.hosts", []))
# The hosts where a write can be shown to be pre-production, and the database each one is
# asked about. A host with no database named for it is taken to hold one of its own name.
PREPROD_HOSTS = _lowered(siteconfig.get("production.preprod_hosts", []))


def _preprod_databases():
    named = siteconfig.get("production.preprod_databases", {})
    if not isinstance(named, dict) or not all(isinstance(v, str) for v in named.values()):
        # Not a key siteconfig checks, so it is checked here, and a wrong one is refused the
        # way any other damaged site is and never read as an install with no databases.
        raise siteconfig.SiteConfigError(
            "the site file %s: production.preprod_databases must be an object of strings"
            % (siteconfig.site_file(),))
    named = {str(host).strip().lower(): name.strip().lower()
             for host, name in named.items() if name.strip()}
    return {host: named.get(host, host) for host in PREPROD_HOSTS}


PREPROD_DATABASES = _preprod_databases()

SF_HEADS = {"sf", "sfdx"}

# The programs that stand in front of the real one. A wrapper is stepped over when the
# segment's head program is worked out, because an adversarial pass got `sudo sf data
# delete record`, `env sf ...` and `time sf ...` past a check that read only the first
# token, and all three write to an org whose credential is System Administrator.
WRAPPER_PROGRAMS = {"npx", "sudo", "doas", "env", "time", "nohup", "timeout", "stdbuf",
                    "nice", "ionice", "busybox", "command", "exec", "winpty", "xargs",
                    "cmd", "bash", "sh", "powershell", "pwsh",
                    "builtin", "{", "if", "then", "do", "else", "elif", "while", "until"}

# What separates one command from the next. Newline and a single & were both missing and
# both let a destructive program hide on any line but the first: multi-line bash is how
# anything non-trivial gets written here, so `cd /c/Git` on line one and `rm policy.py`
# on line two was invisible. $( and a backtick are separators for the same reason, since
# what follows either one is a command in its own right.
SEGMENT_SPLIT = re.compile(r"&&|\|\||\$\(|[;|&\n\r`]")
SEPARATOR_SPLIT = re.compile(r"(&&|\|\||\$\(|[;|&\n\r`])")

# What opens a command substitution or a subshell, stripped off the front of a token
# before the program is read out of it, so `$(rm x` and `(rm x` both resolve to rm.
SUBSTITUTION_OPEN = ("$(", "${", "`", "(")

# A redirection operator: an optional descriptor number or the & that redirects both
# streams, then one or two > characters. Split on rather than searched for, so the text
# that follows the operator inside the same token is the target.
REDIRECT_OP = re.compile(r"(?:&|\d+)?>>?")
# A file-descriptor duplication, not a file write: an optional descriptor being replaced,
# the ">&" that spells duplication, then the target descriptor or a dash for close. It is
# removed from a token before any target is read out of it, so 2>&1 and 1>&2 leave nothing
# behind, while &> and &>>, which redirect into a filename, are untouched.
DESCRIPTOR_REDIRECT = re.compile(r"\d*>&(?:\d+|-)")
# The discard sinks. Writing to one of these is not writing to a file, and treating a
# 2>/dev/null on a read as a write is what made the gate deny plain reads of its own
# directory. NUL is Windows and $null is PowerShell; both are case insensitive there.
REDIRECT_SINKS = {"/dev/null", "$null", "nul"}
# A quoted span, blanked out before the operator scan so a > inside an argument is not
# read as a redirection.
QUOTED_SPAN = re.compile(r"\"[^\"]*\"|'[^']*'")
# Where a redirection target ends: the next separator or operator.
TARGET_END = re.compile(r"[;|&<>]")
# The stand-in a held-aside quoted span leaves behind, and how it is put back.
PLACEHOLDER = re.compile("\x00(\\d+)\x00")

# An administrative share and an extended-length prefix both name a local drive by
# another spelling, and Git Bash and PowerShell will follow either one to the real file.
# \\localhost\C$\Users\... reached the marker store past a check that only knew C:\.
UNC_DRIVE = re.compile(r"^[\\/]{2}(?:\?|localhost|127\.0\.0\.1)[\\/]([A-Za-z])[:$][\\/]")

# The read verbs are the ones actually used against the org on 2026-08-27 and 2026-08-28,
# when the Eligibility__c figures were gathered: data query, sobject describe, data
# export, org display and org list. Export reads rows out of the org and is not a write,
# so gating it would block the one thing the extract work needs. Apex is absent from the
# read set on purpose, because a SOQL statement cannot mutate and Apex can.
SF_READ_VERBS = {"query", "describe", "display", "list", "export", "open", "search",
                 "limits", "get", "version", "retrieve", "manifest", "report", "help"}
SF_WRITE_VERBS = {"create", "update", "delete", "upsert", "import", "deploy", "publish",
                  "run", "execute", "install", "uninstall", "assign", "generate",
                  "convert", "cancel", "purge", "reset", "restore", "enable", "disable",
                  "set", "unset", "login", "logout", "resume", "start", "stop", "apex"}

# The mutation words that make a command against a production host a write. exec,
# execute, sp_ and usp_ are here because a word boundary never fires inside an
# underscore-joined identifier, so `EXEC dbo.usp_DeleteAll` matched none of the plain
# verbs and was allowed against a production host. bcp writes rows in its `in` direction
# and the direction is a positional argument rather than a flag, so the program itself
# counts. StoredProcedure is here because a script can call one through CommandType and
# never say EXEC at all, which a falsifier reached on 2026-09-03 with the ordinary ADO.NET
# shape $cmd.CommandType = 'StoredProcedure' against the warehouse. The prefixes carry a
# negative lookbehind rather than sitting bare, because a bare sp_ matched inside
# resp_code and turned `SELECT resp_code FROM dbo.Health` against production into a write.
PROD_MUTATION = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|merge|exec|execute|bcp"
    r"|storedprocedure)\b"
    r"|(?<!\w)(?:sp_|usp_)", re.I)
# The clients that run whatever they are handed. Anything but a bare SELECT through one
# of these against a production host is a write, which is what catches `-i migrate.sql`:
# the script is a file the gate cannot read, so its content is not evidence of anything.
SQL_CLIENTS = {"sqlcmd", "osql", "invoke-sqlcmd", "bcp"}
SQL_QUERY_FLAGS = {"-q", "-query"}

# The file types a command can hand to an interpreter, which is the hole this whole
# block exists to close. Measured on 2026-09-03: a run deployed a stored procedure to
# the warehouse and then ran a procedure in its protected schema, and the gate saw
# neither, because `.\Deploy-Schema.ps1 -File 03_purchase_procedures.sql` and
# `& 'RunAll-94265.ps1'` carry no host and no verb on the command line. Both scripts name
# the host inside themselves. Every check above reads the command; a script is where the command
# actually lives, so the script has to be read too.
SCRIPT_SUFFIXES = ("ps1", "psm1", "py", "sql", "cmd", "bat", "sh", "mjs", "js")
SCRIPT_REF = re.compile(r"[^\s'\";|&<>]+\.(?:%s)\b" % "|".join(SCRIPT_SUFFIXES), re.I)
# The same match allowing spaces, for a quoted path. Repeat Purchase lives under
# "Analytics Team\Repeat Purchase Measurement & Customer Value Reporting", so a path
# that stops at the first space reaches nothing here.
SCRIPT_REF_SPACED = re.compile(r"[^'\";|&<>]+\.(?:%s)\b" % "|".join(SCRIPT_SUFFIXES),
                               re.I)
# A bare suffix match, used to recover a path that neither pattern above can span
# because it contains an ampersand. The folder this gate was written for is called
# "Repeat Purchase Measurement & Customer Value Reporting", and an ampersand is both a
# legal character in a Windows folder name and the character every separator pattern
# here cuts on, so the only reliable left edge is the quote the shell needed anyway.
SCRIPT_SUFFIX_AT = re.compile(r"\.(?:%s)\b" % "|".join(SCRIPT_SUFFIXES), re.I)
SCRIPT_READ_BYTES = 512 * 1024
SCRIPT_MAX_FILES = 8
# The programs that run a script rather than print it. The distinction matters because
# `Get-Content 03_purchase_procedures.sql` and `grep -n usp_ deploy.ps1` are recon, and
# gating those would ask for a production approval to read a file. A script is only
# read when something in the segment is actually going to execute it.
# cscript, wscript and wsl are all present on this machine and all run a script the
# suffix list already covers, so leaving them out meant `cscript deploy.js` and
# `wsl ./deploy.sh` opened nothing at all. invoke-item is here defensively: whether it
# runs a .ps1 depends on the file association, and the cost of reading a file that was
# only going to be opened in an editor is nothing.
SCRIPT_RUNNERS = {"powershell", "pwsh", "py", "python", "python3", "node", "bash",
                  "sh", "zsh", "cmd", "dotnet", "deno", "ruby", "perl", "php",
                  "cscript", "wscript", "wsl", "invoke-item", "start-process",
                  "uv", "ipython", "pipx"}
# The site's committed read-only query helpers, by absolute path: scripts whose own guard
# refuses anything but one SELECT. Their source names the production hosts and holds the
# mutation words in that guard, so reading it as a deploy made `py dwq.py --help` a
# production write. See is_read_helper for which copies count.
READ_HELPERS = tuple(str(value).strip() for value in
                     siteconfig.get("production.read_helpers", []) or () if str(value).strip())
# The pytest options that load code no test path names besides -p and an @ argument file,
# which pytest_test_run looks for word by word: another config file or rootdir and an ini
# override. A pytest run carrying one is read the way any other run is, test files included.
_PYTEST_LOADS_UNNAMED = re.compile(
    r"(?:^|\s)(?:--pyargs|--rootdir|--confcutdir|-c|-o|--override-ini)(?:[=\s]|$)", re.I)
# The same through the environment, looked for anywhere in the command, since an export in an
# earlier segment reaches the pytest run after it.
_PYTEST_ENVIRONMENT = re.compile(r"PYTEST_ADDOPTS|PYTEST_PLUGINS", re.I)
# Where a script sits when it is this gate's own code or its tests. Those files quote
# production hosts and mutation words as evidence in comments and fixtures, so reading
# them as if they were a deploy made `pytest tests/test_action_class.py` ask for a
# production approval, which stops the gate's own tests being run while it is worked on.
TOOLING_SUFFIXES = ("py",)
# How many leading space-separated words to try dropping when a spaced match picked up
# the call operator or a flag in front of the path, as in `& C:\a b\deploy.ps1`.
SCRIPT_TRIM_WORDS = 4
# How many segments after a script runner may belong to one path that holds a &.
SPLIT_PATH_SEGMENTS = 3

MCP_WRITE_WORDS = ("create", "update", "delete", "write", "set", "send", "upload",
                   "move", "copy", "rename", "publish", "deploy", "import",
                   "execute", "run", "modify", "trash", "rotate", "grant",
                   "finalize", "submit", "invoke", "manage", "change", "forward",
                   "add", "remove", "batch", "respond")
MCP_READ_WORDS = ("search", "list", "get", "read", "show", "query", "find",
                  "explore", "info", "schema", "knowledge", "insights", "context",
                  "availability", "count", "activity")


@functools.lru_cache(maxsize=8192)
def _split_words(collapsed):
    try:
        return tuple(shlex.split(collapsed, posix=False))
    except ValueError:
        return tuple(collapsed.split())


def _tokens(command):
    """The words of a command, as shlex reads them without POSIX quote removal. Read once per
    distinct text: a long command asks for the same segment several times over."""
    return list(_split_words(str(command or "").replace('""', "").replace("''", "")))


def _strip(token):
    return str(token or "").strip("'\"")


def _open_substitution(text):
    """A token with any command-substitution or subshell opener taken off the front.

    shlex leaves `$(rm` and `` `rm `` as single tokens, so a program that opened a
    substitution was never compared against anything: `echo $(rm policy.py)` and the
    backtick spelling both passed the gate that protects the gate's own code.
    """
    out = str(text or "")
    changed = True
    while changed:
        changed = False
        for opener in SUBSTITUTION_OPEN:
            if out.startswith(opener):
                out = out[len(opener):]
                changed = True
    return out


def _program(token):
    """A token reduced to the bare program name it would run.

    On Windows the same program is spelled several ways, so `git.exe`, `az.cmd` and a
    fully qualified `C:\\Program Files\\Git\\cmd\\git.exe` all have to answer to
    "git". Comparing the bare name only let `git.exe push origin master` classify as
    nothing at all, and `az.cmd role assignment create` skip the grant check.
    """
    return _program_name(_open_substitution(_strip(token or "")))


@functools.lru_cache(maxsize=8192)
def _program_name(text):
    return Path(text).stem.lower()


def looks_like_path(text):
    """True for a token shaped like a path rather than a word or a flag.

    Used to decide which tokens are worth resolving at all. Resolving every token of
    every command was measured raising on ordinary arguments, and the gate fails closed
    on a resolution error, so the scan has to be narrowed to the tokens that could
    plausibly be a file.
    """
    value = _strip(text)
    return bool(value) and (
        "/" in value or "\\" in value or value.startswith("~")
        or re.match(r"^[A-Za-z]:", value) is not None)


def split_with_separators(command):
    """The segments of a command and the separator that sits between each pair.

    seps[i] sits between segments[i] and segments[i + 1]. Quoted spans are held aside before
    the split and put back afterwards, as split_segments always did, so a separator inside an
    argument does not manufacture a segment that was never a command.
    """
    # A NUL in the command would collide with the placeholder the quoted spans are held
    # behind, and the restore then indexed a span that does not exist and raised.
    text = str(command or "").replace("\x00", "")
    spans = []

    def stash(match):
        spans.append(match.group(0))
        return "\x00%d\x00" % (len(spans) - 1)

    def restore(segment):
        return PLACEHOLDER.sub(lambda m: spans[int(m.group(1))], segment)

    pieces = SEPARATOR_SPLIT.split(QUOTED_SPAN.sub(stash, text))
    return [restore(part) for part in pieces[0::2]], pieces[1::2]


def split_segments(command):
    """One entry per command in a chained, piped, backgrounded or multi-line string."""
    return split_with_separators(command)[0]


def _classify_mcp(tool):
    """A write word wins over a read word, and an unrecognised tool is gated.

    Ordering matters: outlook_batch_delete_messages carries both "batch" and
    nothing readable, and must not pass. A tool nobody has classified is gated
    rather than allowed, because the cost is one typed word and the cost of the
    other default is an unattended write.
    """
    name = tool.rsplit("__", 1)[-1].lower()
    if any(w in name for w in MCP_WRITE_WORDS):
        return "mcp-write"
    if any(w in name for w in MCP_READ_WORDS):
        return None
    return "mcp-write"


def _push_destination(spec):
    """The branch one pushspec lands on, or None when it cannot be reduced to a branch.

    The destination is the right side of a colon when a colon is present and the whole
    token otherwise, so the local ref a refspec reads from is never mistaken for the
    remote ref it writes to. A leading plus, which only marks a force push, and a
    refs/heads/ prefix both come off before the comparison. Anything left that is not a
    branch name returns None rather than a guess: HEAD most of all, because `git push
    origin HEAD` really can land on master through the upstream, and a ref under refs/
    that is not a branch, because there is no short name to compare.
    """
    side = spec.lstrip("+")
    if ":" in side:
        side = side.rsplit(":", 1)[-1]
    side = side.lower()
    if side.startswith("refs/heads/"):
        side = side[len("refs/heads/"):]
    elif side.startswith("refs/"):
        return None
    if not side or side in ("head", "@"):
        return None
    return side


def push_destinations(command, cwd=None):
    """The destination branches a git push command writes to, one entry per pushspec.

    An entry is None when the destination cannot be resolved, which covers --mirror and
    --all, a command carrying fewer than two positional arguments, and a bare HEAD. The
    unresolved cases stay in the list rather than being dropped so a caller can tell
    "cannot resolve, assume the worst" apart from "resolved, and it is a feature branch".
    A command that is not a git push at all returns an empty list.
    """
    return _push_destinations(command, 0, cwd)


def _push_destinations(command, depth, cwd=None):
    found = []
    for segment in split_segments(command or ""):
        inner = wrapped_command([_strip(t) for t in _tokens(segment)])
        if inner is not None and depth < WRAP_DEPTH:
            found.extend(_push_destinations(inner, depth + 1, cwd))
            continue
        found.extend(_segment_push_destinations(segment, cwd))
    # Git reads config from the environment as well as from -c, so a push mapping or an
    # alias can arrive that way in any segment before the push.
    if found and GIT_CONFIG_ENV.search(str(command or "")):
        found.append(None)
    return found


# The shells that run a command handed to them as a string, and the flag that hands it.
# bash -c "git push origin master" put the whole push inside one token, and nothing read
# inside it, so it classified as nothing at all.
SHELL_STRING_FLAGS = {"bash": "-c", "sh": "-c", "zsh": "-c", "dash": "-c"}
WRAP_DEPTH = 3
GIT_CONFIG_ENV = re.compile(r"\bGIT_CONFIG_(?:COUNT|PARAMETERS|KEY_\d+|GLOBAL|SYSTEM)\b", re.I)


def wrapped_command(parts):
    """The command string a shell is handed to run, or None when the segment hands none.

    bash, sh, zsh and dash take it after -c, or a flag cluster ending in c such as -lc;
    cmd after /c or /k, with any /x:y switches in front; powershell and pwsh after
    -Command or any abbreviation of it down to -c. Everything after that flag is the
    command, since cmd and PowerShell read the rest of the line.
    """
    for index, token in enumerate(parts):
        program = _program(_strip(token))
        if program in SHELL_STRING_FLAGS:
            for at in range(index + 1, len(parts)):
                text = _strip(parts[at])
                if re.fullmatch(r"-[a-z]*c", text) and at + 1 < len(parts):
                    return " ".join(_strip(t) for t in parts[at + 1:at + 2])
                if not text.startswith("-"):
                    return None
            return None
        if program == "cmd":
            for at in range(index + 1, len(parts)):
                text = _strip(parts[at]).lower()
                if text in ("/c", "/k"):
                    return " ".join(_strip(t) for t in parts[at + 1:])
                if not text.startswith("/"):
                    return None
            return None
        if program in ("powershell", "pwsh"):
            for at in range(index + 1, len(parts)):
                text = _strip(parts[at]).lower()
                if text.startswith("-") and len(text) > 1 and "-command".startswith(text):
                    return " ".join(_strip(t) for t in parts[at + 1:])
            return None
    return None


# Global options of git that take their value as the next word. -C is a directory and -c a
# config pair, and both used to be read as the subcommand or skipped past the wrong word:
# `git -C push push origin` read the directory as the push.
GIT_GLOBAL_VALUE_OPTIONS = ("-C", "-c", "--git-dir", "--work-tree", "--namespace",
                            "--config-env", "--super-prefix")

# Config keys that decide where a push lands without the destination ever appearing on the
# command line: a push mapping, a push default, an upstream, a url rewrite, or an alias
# that is itself a push.
GIT_ROUTING_KEYS = ("remote.", "push.", "branch.", "url.", "alias.")

# Git's own subcommands. Anything else after git is an alias, which can be a push under
# another name, so it is read as one.
GIT_BUILTINS = frozenset("""
    add am annotate apply archive bisect blame branch bugreport bundle cat-file check-attr
    check-ignore check-mailmap check-ref-format checkout checkout-index cherry cherry-pick
    citool clean clone column commit commit-graph commit-tree config count-objects
    credential credential-manager describe diagnose diff diff-files diff-index diff-tree
    difftool fast-export fast-import fetch fetch-pack filter-branch fmt-merge-msg
    for-each-ref for-each-repo format-patch fsck fsmonitor--daemon gc get-tar-commit-id
    grep gui hash-object help hook http-backend index-pack init init-db instaweb
    interpret-trailers lfs log ls-files ls-remote ls-tree mailinfo mailsplit maintenance
    merge merge-base merge-file merge-index merge-tree mergetool mktag mktree
    multi-pack-index mv name-rev notes pack-objects pack-redundant pack-refs patch-id
    prune prune-packed pull push range-diff read-tree rebase receive-pack reflog refs
    remote repack replace replay request-pull rerere reset restore rev-list rev-parse
    revert rm scalar send-email send-pack shortlog show show-branch show-index show-ref
    sparse-checkout stash status stripspace submodule switch symbolic-ref tag
    unpack-file unpack-objects update-index update-ref update-server-info upload-archive
    upload-pack var verify-commit verify-pack verify-tag version whatchanged worktree
    write-tree backfill diff-pairs last-modified repo history survey update-git-for-windows
    credential-store credential-cache filter-repo p4 svn imap-send merge-one-file stage
""".split())

_ALIAS_CACHE = {}


def _configured_alias(word, cwd=None):
    """What git config holds for alias.<word>, or None.

    Read only for a word git does not ship, and cached per word and directory for the life
    of the process. A failure to read answers None, which classifies the word as before.
    """
    key = (word, str(cwd or ""))
    if key in _ALIAS_CACHE:
        return _ALIAS_CACHE[key]
    value = None
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", word or ""):
        argv = ["git"]
        if cwd and os.path.isdir(str(cwd)):
            argv += ["-C", str(cwd)]
        argv += ["config", "--get", "alias.%s" % word]
        try:
            import subprocess
            out = subprocess.run(argv, capture_output=True, text=True, timeout=5)
            if out.returncode == 0 and out.stdout.strip():
                value = out.stdout.strip()
        except Exception:
            value = None
    _ALIAS_CACHE[key] = value
    return value


def _an_alias_for_push(sub, configs, cwd=None):
    """Whether this git invocation is a push under another name: an alias handed in with -c,
    or a configured alias that runs push. Any other word git does not ship is not a push;
    reading every such word as one was hardening against a determined bypass, and it
    refused ordinary commands, so it is in the README ceiling instead."""
    if any(str(pair).lower().startswith("alias.") for pair in configs):
        return True
    if not sub or sub in GIT_BUILTINS:
        return False
    value = _configured_alias(sub, cwd)
    return bool(value) and re.search(r"(?:^|[\s!;&|])(?:git\s+)?push\b", value) is not None


SHELL_KEYWORDS = frozenset(("do", "then", "else", "elif", "if", "while", "until", "!", "{",
                            "(", "time", "exec"))


def _posix_parts(segment, fallback):
    """The segment split the way a POSIX shell would, so a -c value such as
    user.name="Jon Eberly" is one word; the plain tokens when it will not split."""
    try:
        return shlex.split(str(segment or "").replace("\\", "/"), posix=True)
    except ValueError:
        return fallback


def git_invocation(parts, segment=None):
    """(subcommand, index of the subcommand, config pairs given with -c) for a segment whose
    program is git, or None.

    The subcommand is lowercased and empty when git is run with options alone, as in
    git --version. -c pairs and --config-env names are collected so a caller can see a
    push mapping or an alias handed in on the command line.
    """
    if segment is not None:
        # The options are read from POSIX tokens, since the plain ones split
        # user.name="Jon Eberly" in two and read Eberly as the subcommand. The index handed
        # back is still into parts, found as the first word after git that is the
        # subcommand.
        found = git_invocation(_posix_parts(segment, parts))
        if found is None:
            return None
        sub, _, configs = found
        plain = git_invocation(parts)
        if plain is not None and plain[0] == sub:
            # The two readings agree, so the plain walk, which steps over -C and its
            # value, has the index.
            return sub, plain[1], configs
        head_at = next((i for i, t in enumerate(parts) if _program(_strip(t)) == "git"), 0)
        at = next((i for i in range(head_at + 1, len(parts))
                   if _strip(parts[i]).lower() == sub), len(parts)) if sub else -1
        return sub, at, configs
    # Shell keywords in front, as in `for b in x; do git push origin master; done`, are
    # stepped over so the loop body is still read as the git it runs.
    lead = 0
    while lead < len(parts) and _strip(parts[lead]) in SHELL_KEYWORDS:
        lead += 1
    head, at = segment_head(parts[lead:])
    if head != "git":
        return None
    at += lead
    configs = []
    index = at + 1
    while index < len(parts):
        text = _strip(parts[index])
        if text in GIT_GLOBAL_VALUE_OPTIONS:
            if text in ("-c", "--config-env") and index + 1 < len(parts):
                configs.append(_strip(parts[index + 1]))
            index += 2
            continue
        if text.startswith("--config-env="):
            configs.append(text.split("=", 1)[1])
        if text.startswith("-") or not text:
            index += 1
            continue
        return text.lower(), index, configs
    return "", -1, configs


def _routes_a_push(configs):
    return any(str(pair).lower().startswith(GIT_ROUTING_KEYS) for pair in configs)


# Options of git push that take their value as the next word, so the value is never read as
# the remote: `git push -o ci.skip origin` named ci.skip as the remote and origin as the
# destination, and pushed to wherever the current branch's upstream points.
PUSH_VALUE_OPTIONS = ("-o", "--push-option", "--repo", "--receive-pack", "--exec")

# Characters the shell expands before git ever sees the word, so the text on the line is not
# the branch the push lands on: a variable, a command substitution, an escape, a brace list
# or a glob, and cmd's %VAR% and delayed !VAR!. Any of them in a push's arguments fails
# closed.
SHELL_EXPANDED = re.compile(r"[$`\\{}*?%!]")


def _segment_push_destinations(segment, cwd=None):
    tokens = [_strip(t) for t in _tokens(segment)]
    found = git_invocation(tokens, segment)
    if found is None:
        return []
    sub, at, configs = found
    if sub != "push":
        # An alias for a push has no destination anyone reading the line can see.
        if _an_alias_for_push(sub, configs, cwd):
            return [None]
        return []
    if _routes_a_push(configs):
        return [None]
    tail = tokens[at + 1:]
    if any(SHELL_EXPANDED.search(t) for t in tail):
        return [None]
    if any(t.lower() in ("--mirror", "--all") for t in tail):
        return [None]
    pos, skip, remote_named = [], False, False
    for token in tail:
        if skip:
            skip = False
            continue
        lowered = token.lower()
        redirect = re.match(r"(?:\d*>>?|&>>?|<)(.*)$", token)
        if redirect:
            # A redirection is the shell's, not a refspec: 2>&1 or > push.log.
            skip = not redirect.group(1)
            continue
        if lowered in PUSH_VALUE_OPTIONS:
            skip = True
            remote_named = remote_named or lowered == "--repo"
            continue
        if lowered.startswith("--repo="):
            remote_named = True
            continue
        if token.startswith("-") or token in (")", "}"):
            continue
        pos.append(token)
    specs = pos if remote_named else pos[1:]
    if not specs:
        return [None]
    return [_push_destination(spec) for spec in specs]


def redirect_targets(command):
    """Every file a command redirects into, with the discard sinks left out.

    Separated from the bare "does this command contain a >" test because that test
    cannot tell `cat notes.md 2>/dev/null`, which reads, from `echo x > notes.md`, which
    overwrites, and denying the first one on the strength of its discard blocked ordinary
    reads of protected paths. Descriptor duplication such as 2>&1 or 1>&2 is removed
    before anything is read as a target, since it names a descriptor rather than a file.
    &> and &>> stay in, because those do redirect into a filename.

    The scan runs over tokens rather than the raw string so a > inside a quoted argument
    is not read as a redirection, and an operator glued to its target, as in `py x.py>out`,
    is still split apart.
    """
    # Quoted spans come out of the command first and are held aside behind a
    # placeholder, because shlex splits a quote that opens mid-token and left
    # `git log --pretty='%h >> %s'` looking like a redirection into a file named %s.
    # The placeholder carries no space, no quote and no operator, so it survives
    # tokenisation as one word and the real text is put back only once a target has
    # been picked out of it.
    text = str(command or "").replace("\x00", "").replace('""', "").replace("''", "")
    spans = []

    def stash(match):
        spans.append(match.group(0))
        return "\x00%d\x00" % (len(spans) - 1)

    targets = []
    pending = False
    for token in _tokens(QUOTED_SPAN.sub(stash, text)):
        cleaned = DESCRIPTOR_REDIRECT.sub("", token)
        ops = list(REDIRECT_OP.finditer(cleaned))
        if pending:
            pending = False
            if not ops:
                _keep_target(targets, cleaned, spans)
                continue
        if not ops:
            continue
        for n, op in enumerate(ops):
            stop = ops[n + 1].start() if n + 1 < len(ops) else len(cleaned)
            _keep_target(targets, cleaned[op.end():stop], spans)
        # An operator with nothing after it means the target is the next token, as in
        # `> out.txt` or `>> notes.txt` written with a space.
        pending = not cleaned[ops[-1].end():].strip()
    return targets


def _keep_target(targets, text, spans):
    """Add one redirection target, unless it is empty or a discard sink.

    The target is cut at the first separator, because a command written without a space
    around its separator, as in `echo a > one.txt; echo b`, leaves the semicolon glued
    to the filename and a caller comparing paths would never match it. A quoted target
    is a placeholder at this point, so nothing inside quotes is cut, and the quoted text
    goes back in whole once the cut is made.
    """
    target = TARGET_END.split(text.strip(), 1)[0].strip()
    target = _strip(PLACEHOLDER.sub(lambda m: spans[int(m.group(1))], target))
    if target and target.lower() not in REDIRECT_SINKS:
        targets.append(target)


def segment_head(tokens):
    """The program a segment actually runs, and the index it sits at.

    Not simply the first token. A wrapper such as sudo, env, time, timeout or npx stands
    in front of the real program, and every one of those was measured carrying a
    Salesforce delete past a check that read the first token only. Flags, a bare number
    such as timeout's seconds, and a VAR=value assignment such as env's argument are all
    stepped over. A single-letter DOS switch is a flag, but a Git Bash path such as
    /c/tools/sf/bin/sf is not, so the two are told apart on whether anything follows the
    first slash.
    """
    for index, token in enumerate(tokens):
        text = _open_substitution(_strip(token))
        if not text or text.startswith("-"):
            continue
        if text.startswith("/") and "/" not in text[1:] and "\\" not in text:
            continue
        if text.isdigit():
            continue
        if "=" in text and not looks_like_path(text):
            continue
        name = _program(token)
        if name in WRAPPER_PROGRAMS:
            continue
        return name, index
    return "", -1


def _sql_query_text(parts):
    """The query text a SQL client was handed, or None when it was handed none.

    None is the answer for `sqlcmd -S <host> -i migrate.sql`, and it has to stay
    distinguishable from an empty query: a script file is content the gate cannot read,
    so there is nothing in the command that could show it only reads.
    """
    for index, token in enumerate(parts):
        if token.lower() in SQL_QUERY_FLAGS and index + 1 < len(parts):
            return _strip(parts[index + 1])
    return None


# The one list in here that is Jon's rather than measured, production.always in the site
# file. A schema named there is production on that host whatever the catalog says about its
# readers, because the catalog only sees report queries and these hold data other things
# depend on. An install with no site file names none.
ALWAYS_PRODUCTION = {
    str(host).strip().lower(): _lowered(schemas)
    for host, schemas in (siteconfig.get("production.always", {}) or {}).items()}

# What the classifier knows about the call it is working on: the concern of the owning
# run, the working directory a relative -i file resolves against, and the entries a
# preprod-write decision made. Module level because the decision is made deep inside the
# segment walk and a hook is one process per call.
_CTX = {"concern": None, "cwd": "", "details": [], "lookups": [], "deadline": None,
        "lookups_on": True}

_PART = r"(?:\[[^\]]+\]|[\w$#@]+)"
_NAME = r"((?!@)(?:" + _PART + r"\.){0,2}" + _PART + r")"
_KINDS = r"(?:table|view|procedure|proc|function)"
_UPDATE = re.compile(r"\bupdate\s+(?!set\b)" + _NAME, re.I)
_MERGE = re.compile(r"\bmerge\s+into\s+" + _NAME, re.I)
_EXEC = re.compile(r"\bexec(?:ute)?\s+" + _NAME, re.I)
_MUTATION_STATEMENTS = (
    re.compile(r"\binsert\s+into\s+" + _NAME, re.I),
    _UPDATE,
    re.compile(r"\bdelete\s+from\s+" + _NAME, re.I),
    _MERGE,
    re.compile(r"\btruncate\s+table\s+" + _NAME, re.I),
    re.compile(r"\b(?:drop|alter|create)\s+(?:or\s+alter\s+)?" + _KINDS
               + r"\s+(?:if\s+(?:not\s+)?exists\s+)?" + _NAME, re.I),
    re.compile(r"\b(?:drop|alter|create)\s+(?:(?:unique|clustered|nonclustered)\s+)*index"
               r"\s+\S+\s+on\s+" + _NAME, re.I),
    _EXEC,
)


def _name_parts(raw):
    return [p.strip("[]").strip().lower()
            for p in re.findall(r"\[[^\]]+\]|[^.\[\]]+", raw)]


def _schema_and_object(raw):
    parts = _name_parts(raw)
    if len(parts) == 1:
        return "dbo", parts[0]
    return parts[-2], parts[-1]


_CTE_NAME = re.compile(r"(?:\bwith|,)\s*(\w+)\s*(?:\([^)]*\))?\s*as\s*\(", re.I)
_UNCOVERED = (
    re.compile(r"\b(?:disable|enable)\s+trigger\b", re.I),
    re.compile(r"\b(?:deny|revoke|grant)\b", re.I),
    re.compile(r"\b(?:switch|writetext|updatetext|dbcc)\b", re.I),
)
# The databases the pre-production hosts are asked about. A statement that names or moves
# to any other database is not covered.
_HOME_DATABASES = tuple(sorted(set(PREPROD_DATABASES.values())))


@functools.lru_cache(maxsize=None)
def _use_other(databases):
    """The pattern for a USE that leaves the given databases. Under one database it is
    \\buse\\s+\\[?\\"?(?!<name>\\b)\\w, and with none every USE leaves."""
    if not databases:
        keep = ""
    elif len(databases) == 1:
        keep = "(?!%s\\b)" % re.escape(databases[0])
    else:
        keep = "(?!(?:%s)\\b)" % "|".join(re.escape(name) for name in databases)
    return re.compile(r"\buse\s+\[?\"?" + keep + r"\w", re.I)


_USE_OTHER = _use_other(_HOME_DATABASES)
_DB_FLAG = re.compile(
    r"(?<!\S)(?:--database-name|--database|-database|-d)(?:\s*=\s*|\s+|(?=\w))[\[\"']*([^\s\"'\]]+)", re.I)
_DB_KEY = re.compile(r"\b(?:initial\s+catalog|database|sqlcmddbname)\s*=\s*[\[\"']*([^;\s\"'\]]+)", re.I)
# SQLCMDDBNAME set on one segment and sqlcmd run on the next, as in `export X=db; sqlcmd`.
_DB_ENV = re.compile(r"\bsqlcmddbname\s*=\s*[\[\"']*([^;\s\"'\]]+)", re.I)
# sqlcmd directives that run, include, redirect or shell out of the text being read.
# Anchored on a line start by hand rather than with re.M, because the client also treats a
# carriage return or a form of space the multiline anchor does not.
_SQLCMD_DIRECTIVE = re.compile(
    r"(?:^|[\r\n])[\s\u00a0\ufeff]*(?::(?:r|connect|setvar|out|exit|on\s+error)\b|!!)",
    re.I)
# A command substitution, or a sqlcmd variable flag, can put text into the statement that
# is not in the text being read.
_SUBSTITUTION = re.compile(r"\$\(|(?<!\S)-(?:variables|v)", re.I)
_AFTER_NAME = re.compile(r"\s*(?:[.,\"'`]|/\*|--)")
_WHEN_CLAUSE = re.compile(
    r"\bwhen\s+(?:not\s+)?matched\b[^;]*?\bthen\s+(?:update\s+set|insert|delete)\b", re.I)
_STATEMENT_TOKENS = re.compile(
    r"[();]|\b(?:insert|update|delete|merge|truncate|drop|alter|create|exec|execute"
    r"|select|with|from|join)\b", re.I)
_STOPPERS = {"insert", "update", "delete", "merge", "truncate", "drop", "alter", "create",
             "exec", "execute", "select"}


def _update_statement(text, start):
    """(has_outer_from, read_pairs) for the UPDATE statement whose target ends at start.

    Looks only inside that statement, which ends at a semicolon or at the next statement
    keyword outside any parenthesis. A FROM outside parentheses is the alias form, where the
    name after UPDATE is not the table. A FROM or JOIN inside parentheses is a subquery, and
    the object it reads comes back so the caller can look it up too.
    """
    depth, outer_from, reads = 0, False, []
    for token in _STATEMENT_TOKENS.finditer(text, start):
        word = token.group(0).lower()
        if word == "(":
            depth += 1
        elif word == ")":
            depth = max(0, depth - 1)
        elif word == ";" and depth == 0:
            break
        elif word in _STOPPERS and depth == 0:
            break
        elif word in ("from", "join"):
            if depth == 0:
                outer_from = True
            else:
                named = re.match(r"\s*" + _NAME, text[token.end():], re.I)
                if named:
                    pair = _schema_and_object(named.group(1))
                    if pair not in reads:
                        reads.append(pair)
    return outer_from, reads


def mutated_objects(text, databases=None):
    """(objects, covered), the (schema, object) pairs a SQL text mutates.

    covered is False when this cannot say the whole text is accounted for, and the caller
    then treats it as having no object it can name, which fails closed. That is a mutation
    word left over after every statement form has been taken out (EXEC of a variable, bcp,
    a bare sp_ name, CommandType = StoredProcedure), any mention of a schema on
    ALWAYS_PRODUCTION, an INTO the insert and merge forms did not consume (SELECT INTO),
    enabling or disabling a trigger, a permission change, a partition SWITCH, WRITETEXT,
    UPDATETEXT or DBCC, a USE or a -d that leaves the home database, a name from another
    database, a name followed by a comma, a dot or a comment (a comma list, a double dot, a
    comment inside the name), sys.sp_executesql, an UPDATE whose target is TOP or that has
    an outer FROM (the alias form), and a mutation aimed at a CTE name. A one part name
    takes the schema dbo. An UPDATE with a subquery reads objects too, and those come back
    as objects so they are looked up with the target.

    databases is the home database, the one the host being written to is asked about. It
    defaults to the database of every pre-production host the site names.
    """
    text = str(text or "")
    home = _HOME_DATABASES if databases is None else tuple(databases)
    use_other = _USE_OTHER if databases is None else _use_other(home)
    objects, covered = [], True
    # The when-clauses of a MERGE are taken out of its own statement only, from the MERGE
    # keyword to the terminating semicolon or the end of the text, so a later statement that
    # happens to say WHEN MATCHED THEN UPDATE SET is not excused by an earlier merge.
    base = text
    for merge in reversed(list(_MERGE.finditer(text))):
        end = text.find(";", merge.end())
        end = len(text) if end < 0 else end
        base = base[:merge.start()] + _WHEN_CLAUSE.sub(" ", base[merge.start():end]) + base[end:]
    rest = base
    for pattern in _MUTATION_STATEMENTS:
        for match in pattern.finditer(text):
            parts = _name_parts(match.group(1))
            pair = _schema_and_object(match.group(1))
            if pair not in objects:
                objects.append(pair)
            if len(parts) == 3 and parts[0] not in home:
                covered = False
            if any("." in part for part in parts):
                covered = False
            if _AFTER_NAME.match(text, match.end()):
                covered = False
            if pattern is _UPDATE:
                outer_from, reads = _update_statement(text, match.end())
                if pair[1] == "top" or outer_from:
                    covered = False
                for read in reads:
                    if read not in objects:
                        objects.append(read)
        rest = pattern.sub(" ", rest)
    for schema in {x for names in ALWAYS_PRODUCTION.values() for x in names}:
        if re.search(r"\b%s\s*\]?\s*\." % re.escape(schema), text, re.I):
            covered = False
    if re.search(r"\binto\b", rest, re.I) or any(q.search(text) for q in _UNCOVERED):
        covered = False
    if use_other.search(text) or _SQLCMD_DIRECTIVE.search(text) or _SUBSTITUTION.search(text):
        covered = False
    if any(m.group(1).lower() not in home
           for m in list(_DB_FLAG.finditer(text)) + list(_DB_KEY.finditer(text))):
        covered = False
    ctes = {m.group(1).lower() for m in _CTE_NAME.finditer(text)}
    if any(sch == "dbo" and name in ctes for sch, name in objects):
        covered = False
    # A system procedure runs text this cannot read.
    opaque = any((sch == "dbo" and name.startswith("sp_"))
                 or (sch == "sys" and name.startswith("sp_")) for sch, name in objects)
    return objects, covered and not opaque and not PROD_MUTATION.search(rest)


def exec_targets(text):
    """The (schema, procedure) pairs a text runs with EXEC or EXECUTE."""
    found = []
    for match in _EXEC.finditer(str(text or "")):
        pair = _schema_and_object(match.group(1))
        if pair not in found:
            found.append(pair)
    return found


def _preproduction_declared(concern, host, schema):
    """The live declaration that makes host.schema pre-production for this concern, or None.

    Read from preproduction.json in the guarded state folder through preprod_store, which
    is written only by the typed word. A date that has passed, a concern with no name and a
    store that does not read all answer None, which leaves the object production.
    """
    if preprod_store is None:
        return None
    host = str(host).lower().split(".")[0]
    for entry in preprod_store.live(concern, store_dir=MARKER_STORE, today=_today()):
        if (not entry.get("expired") and entry.get("host") == host
                and entry.get("schema") == str(schema).lower()):
            return entry
    return None


def _today():
    return date.today()


def _readers_verdict(host, schema, name):
    if readers is None:
        found = {"verdict": "unmeasured", "reason": "readers.py is not installed"}
    else:
        try:
            found = readers.lookup(host, schema, name, cache_dir=MARKER_STORE,
                                   deadline=_CTX["deadline"])
        except Exception as exc:
            found = {"verdict": "unmeasured", "reason": "the lookup failed: %s" % (exc,)}
    _record_lookup(host, schema, name, found)
    return found


def _record_lookup(host, schema, name, found):
    _CTX["lookups"].append({"host": host, "schema": schema, "object": name,
                            "verdict": found.get("verdict"), "count": found.get("count", 0),
                            "names": list(found.get("names") or []),
                            "reason": found.get("reason")})


def _decide_prod_write(text):
    """prod-write or preprod-write for a text that names a production host and mutates.

    Fails closed to prod-write on every doubt: more than the one host the catalog covers,
    no object that can be named, or any object that is not shown to have no report-facing
    reader. Only a host on PREPROD_HOSTS is ever relaxed, and a schema ALWAYS_PRODUCTION
    names for it never is. A call with no run behind it pays for no lookup, since nothing is
    being gated for it.

    EXEC of a procedure is measured through what the procedure touches. The catalog's
    dependency edges give the tables, views and procedures it references, and every one of
    them, and the procedure itself, has to come back none. A procedure with no edges is
    unmeasured, and if the catalog has no dependency edges at all the call is not covered.
    """
    if not _CTX["lookups_on"] or _CTX.get("db_env"):
        return "prod-write"
    lowered = text.lower()
    hosts = [h for h in PROD_HOSTS if h in lowered]
    if len(hosts) != 1 or hosts[0] not in PREPROD_HOSTS:
        return "prod-write"
    host = hosts[0]
    database = PREPROD_DATABASES[host]
    if any(name != database for name in _CTX.get("db_env_names") or ()):
        return "prod-write"
    objects, covered = mutated_objects(lowered, (database,))
    if not objects or not covered:
        return "prod-write"
    execs = exec_targets(lowered)
    targets = []
    for pair in objects:
        if pair in execs:
            refs = readers.referenced(host, pair[0], pair[1]) if readers else None
            if refs is None:
                return "prod-write"
            for ref in refs:
                if readers.is_procedure(host, ref[0], ref[1]):
                    _record_lookup(host, ref[0], ref[1], {
                        "verdict": "unmeasured",
                        "reason": "nested procedure, writes unknown"})
                    return "prod-write"
            targets.append((pair, not refs))
            targets.extend((ref, False) for ref in refs)
        else:
            targets.append((pair, False))
    entries = []
    for (schema, name), no_edges in targets:
        if schema in ALWAYS_PRODUCTION.get(host, ()):
            return "prod-write"
        if no_edges:
            found = {"verdict": "unmeasured", "ran": False,
                     "reason": "procedure with no dependency edges in the catalog"}
            _record_lookup(host, schema, name, found)
        else:
            found = _readers_verdict(host, schema, name)
        verdict = found.get("verdict")
        if verdict == "none":
            entries.append({"host": host, "schema": schema, "object": name,
                            "reason": found.get("reason") or "no report-facing reader"})
        elif (verdict == "unmeasured" and found.get("ran") is True
              and _preproduction_declared(_CTX["concern"], host, schema)):
            entries.append({"host": host, "schema": schema, "object": name,
                            "reason": "declared pre-production by concern %s; %s"
                            % (_CTX["concern"], found.get("reason") or "unmeasured")})
        else:
            return "prod-write"
    _CTX["details"].extend(entries)
    return "preprod-write"


def read_text_file(path):
    """The text of a script or input file, or None when it cannot be trusted as read.

    None for a file over SCRIPT_READ_BYTES, since reading the first part of it would call a
    long file with its write at the end a read. A UTF-16 file, which has a byte-order mark,
    is decoded as UTF-16 and refused when it does not decode, and a NUL with no mark is refused; the
    old read ignored errors and turned every character into a NUL-separated one, which no
    mutation word survived. Any NUL left in the text is dropped.
    """
    try:
        with Path(path).open("rb") as handle:
            raw = handle.read(SCRIPT_READ_BYTES + 1)
    except OSError:
        return None
    if len(raw) > SCRIPT_READ_BYTES:
        return None
    try:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = raw.decode("utf-16")
        elif b"\x00" in raw:
            # A NUL with no byte-order mark is not a file this can vouch for. Guessing
            # UTF-16 here read a crafted file as one text while a SQL client reads it as
            # another.
            return None
        elif raw.startswith(b"\xef\xbb\xbf"):
            text = raw.decode("utf-8-sig", "ignore")
        else:
            text = raw.decode("utf-8", "ignore")
    except UnicodeError:
        return None
    return text.replace("\x00", "")


NO_INPUT_FILE = object()


def _input_file_text(parts):
    """The text of the file a SQL client was told to run with -i.

    NO_INPUT_FILE when there is no such flag. None when the flag is there and the file does
    not resolve, cannot be read or is not to be trusted as read, which the caller treats as
    prod-write, since a statement that names a file it cannot show is not one this can clear.
    """
    for index, token in enumerate(parts):
        if token.lower() in ("-i", "-inputfile", "--input-file") and index + 1 < len(parts):
            path = _script_path(_strip(parts[index + 1]), _CTX["cwd"])
            if path is None or is_gate_source(path, _CTX.get("worktree")):
                return None
            return read_text_file(path)
    return NO_INPUT_FILE


def _classify_prod(parts, words, head):
    text = " ".join(words)
    if not any(host in text for host in PROD_HOSTS):
        return None
    mutates = bool(PROD_MUTATION.search(text))
    if head in SQL_CLIENTS and _input_file_text(parts) is None:
        return "prod-write"
    if not mutates and head in SQL_CLIENTS:
        query = _sql_query_text(parts)
        selects = query is not None and query.lstrip("( ").lower().startswith("select")
        # SELECT INTO creates and fills a table, so it is a write whatever it starts with.
        if selects and re.search(r"\binto\b", query, re.I):
            return "prod-write"
        if not selects:
            mutates = True
            if query is None:
                filetext = _input_file_text(parts)
                if filetext is NO_INPUT_FILE:
                    return "prod-write"
                text = text + "\n" + filetext
    elif mutates and head in SQL_CLIENTS and _sql_query_text(parts) is None:
        filetext = _input_file_text(parts)
        if filetext is not NO_INPUT_FILE:
            text = text + "\n" + filetext
    if not mutates:
        return None
    return _decide_prod_write(text)


def script_references(segment):
    """Every script file a segment names, quoted spellings included.

    Two passes, because the two spellings need different rules. A quoted span can hold
    a path with spaces in it and can also hold a whole nested command, as PowerShell's
    -Command does, so the span is searched rather than tested. The unquoted pass then
    runs over the same text and stops at the first space, which is right for a bare
    `.\\deploy.ps1`.
    """
    text = str(segment or "")
    found, seen = [], set()

    def keep(value):
        value = _strip(_open_substitution(str(value or ""))).strip()
        if value and value not in seen:
            seen.add(value)
            found.append(value)

    for span in QUOTED_SPAN.findall(text):
        for match in _runs_ending_in_a_suffix(_strip(span), SPACED_DELIMITERS):
            keep(match)
    for match in _runs_ending_in_a_suffix(text, BARE_DELIMITERS):
        keep(match)
    # Third pass, for a path a separator pattern cannot span. Take everything from the
    # nearest quote on the left up to the suffix; _script_path trims whatever call
    # operator or flag came with it and keeps the spelling that is a real file. The
    # nearest quote is carried forward in one walk rather than searched back for at each
    # suffix, which made this quadratic on a long command.
    last_quote, walked = -1, 0
    for match in SCRIPT_SUFFIX_AT.finditer(text):
        for index in range(walked, match.start()):
            if text[index] in "\"'":
                last_quote = index
        walked = max(walked, match.start())
        keep(text[last_quote + 1:match.end()])
    return found[:SCRIPT_MAX_FILES]


# The characters each script pattern stops at. SCRIPT_REF stops at whitespace as well;
# SCRIPT_REF_SPACED, for a quoted path, does not.
BARE_DELIMITERS = re.compile(r"[\s'\";|&<>]+")
SPACED_DELIMITERS = re.compile(r"['\";|&<>]+")


def _runs_ending_in_a_suffix(text, delimiters):
    """What SCRIPT_REF or SCRIPT_REF_SPACED findall returns, in one pass.

    Each pattern is a greedy run of non-delimiter characters ending in a script suffix, so
    within one run between delimiters it matches from the run's start to the end of the
    run's last suffix, and nothing more. findall reached that answer by retrying from
    every position and backtracking over the whole run each time, which took 36 seconds
    on a 47 KB command against a 45 second hook timeout.
    """
    out = []
    for run in delimiters.split(text):
        last = None
        for match in SCRIPT_SUFFIX_AT.finditer(run):
            if match.start() >= 1:
                last = match
        if last is not None:
            out.append(run[:last.end()])
    return out


def _script_path(raw, cwd):
    """A script reference resolved to a file that exists, or None.

    The spaced match keeps whatever sat in front of the path, so `& C:\\a b\\x.ps1`
    arrives with the call operator attached. Rather than guess where the path starts,
    drop one leading word at a time and take the first spelling that is a real file.
    """
    words = str(raw or "").split(" ")
    for start in range(min(len(words), SCRIPT_TRIM_WORDS + 1)):
        candidate = " ".join(words[start:]).strip().strip("&").strip()
        if not candidate:
            continue
        try:
            resolved = _resolve_against(candidate, cwd)
            if resolved.is_file():
                return resolved
        except (OSError, ValueError):
            continue
    return None


def script_text(segment, cwd, tests_exempt=False):
    """The text of every script a segment names, and whether one could not be read.

    Returns the concatenation rather than a class, because a deploy splits the evidence
    across two files: `Deploy-CustSchema.ps1 -File 03_purchase_procedures.sql` has the
    host in the first and the DDL in the second, and neither on its own is a write.
    Reading them as one body is what makes that command answer for what it does.

    A file that exists but cannot be read is reported separately so the caller can fail
    closed on it. A file that does not resolve is skipped, which is the same answer the
    gate gave before this existed.

    A site read helper is skipped too, see is_read_helper, and with tests_exempt, which the
    caller sets for a pytest segment only, so is a file under a tests folder; see
    pytest_test_run.
    """
    chunks, unreadable = [], False
    for raw in script_references(segment):
        path = _script_path(raw, cwd)
        if path is None:
            continue
        if is_gate_source(path, _CTX.get("worktree")):
            # This gate's own source and tests quote production hosts and mutation
            # words as evidence, so reading them as a deploy made running the gate's
            # own test file ask for a production approval.
            continue
        if (tests_exempt and under_a_tests_folder(path)) or is_read_helper(path):
            continue
        text = read_text_file(path)
        if text is None:
            unreadable = True
        else:
            chunks.append(text)
    return "\n".join(chunks), unreadable


# A literal path assigned to a shell variable. Only a quoted literal is followed, which
# is deliberate: this is a substitution for the one idiom that hid a script, not a
# dataflow analysis. `$p = '.\RunAll.ps1'; & $p` classified as nothing, because the
# segment holding the name never runs anything and the segment that runs it holds no
# name.
ASSIGNMENT = re.compile(r"\$(\w+)\s*=\s*(['\"])([^'\"]+)\2")


# Bash NAME=value, bare or quoted, with an optional export. A value built from another variable
# or a substitution holds a dollar or a backtick and is left alone.
BASH_ASSIGNMENT = re.compile(
    r"""(?:^|[\s;&|(])(?:export\s+)?([A-Za-z_]\w*)=("[^"$`]*"|'[^']*'|[^\s;&|$`"']+)""")


def _names_a_script_or_runner(value):
    """Whether an assigned value is a script file or an interpreter the line will run."""
    text = str(value or "")
    if text.rsplit(".", 1)[-1].lower() in SCRIPT_SUFFIXES:
        return True
    return _program(text) in SCRIPT_RUNNERS or _program(text) in SQL_CLIENTS


def script_variables(command):
    """Shell variables assigned a quoted literal that names a script."""
    out = {}
    for name, _quote, value in ASSIGNMENT.findall(str(command or "")):
        if value.rsplit(".", 1)[-1].lower() in SCRIPT_SUFFIXES:
            out[name.lower()] = value
    return out


def command_word_variables(command):
    """The Bash variables the line assigns a script or an interpreter, NAME=<script> or NAME=py. They
    are read where the variable is the command word and nowhere else: a script named through a
    variable as an operand is unresolved, and the gate's README says so."""
    out = {}
    for name, value in BASH_ASSIGNMENT.findall(str(command or "")):
        value = _strip(value)
        if _names_a_script_or_runner(value):
            out.setdefault(name.lower(), value)
    return out


_COMMAND_WORD_VARIABLE = re.compile(r"^((?:\s*[A-Za-z_]\w*=\S*)*\s*)\$\{?(\w+)\}?(?=\s|$)")


def expand_command_word(segment, variables):
    """A segment whose command word is $NAME or ${NAME}, a name the line assigned a script or an
    interpreter, with that word replaced by what the name holds."""
    if not variables or "$" not in segment:
        return segment
    found = _COMMAND_WORD_VARIABLE.match(segment)
    if found and found.group(2).lower() in variables:
        return found.group(1) + variables[found.group(2).lower()] + segment[found.end():]
    return segment


def expand_command_words(text):
    """The text with each variable in command position replaced by what the line assigned it."""
    variables = command_word_variables(text)
    if not variables or "$" not in str(text or ""):
        return str(text or "")
    segments, separators = split_with_separators(text)
    out = []
    for index, segment in enumerate(segments):
        out.append(expand_command_word(segment, variables))
        if index < len(separators):
            out.append(separators[index])
    return "".join(out)


def expand_variables(text, variables):
    """The text with any known script variable replaced by the literal it holds."""
    if not variables:
        return text
    def swap(match):
        return variables.get(match.group(1).lower(), match.group(0))
    return re.sub(r"\$\{?(\w+)\}?", swap, str(text or ""))


class OrderedSegment:
    """One segment of a command with the separators on either side of it."""

    __slots__ = ("raw", "text", "before", "after")

    def __init__(self, raw, before, after):
        self.raw = self.text = raw
        self.before, self.after = before, after


def ordered_segments(command):
    segments, seps = split_with_separators(command)
    return [OrderedSegment(raw, seps[index - 1] if index else "",
                           seps[index] if index < len(seps) else "")
            for index, raw in enumerate(segments)]


_WORD_END = " \t\r\n;&|<>()"


def _heredoc_tags(line, state):
    """(tags, state) for one line: the here-document tags it opens and the quote state it ends in.

    An opener counts only where bash reads one: outside quoted spans, which may run over lines
    and are carried in state, outside a comment, not after a third <, and not inside $(( or ((
    arithmetic. The tag is the word after quote removal, so a quoted E before OF and an escaped O both name EOF.
    """
    tags, k, n, arith = [], 0, len(line), 0
    while k < n:
        c = line[k]
        if state in ("'", "$'"):
            if state == "$'" and c == "\\":
                k += 2
                continue
            if c == "'":
                state = ""
            k += 1
            continue
        if state == '"':
            if c == "\\":
                k += 2
                continue
            if c == '"':
                state = ""
            k += 1
            continue
        if c == "\\":
            k += 2
            continue
        if c == "'":
            state, k = "'", k + 1
            continue
        if c == '"':
            state, k = '"', k + 1
            continue
        if c == "$" and line.startswith("$'", k):
            state, k = "$'", k + 2
            continue
        if c == "#" and (k == 0 or line[k - 1] in " \t;&|("):
            break
        if line.startswith("$((", k):
            arith, k = arith + 2, k + 3
            continue
        if line.startswith("((", k) and not arith:
            arith, k = 2, k + 2
            continue
        if arith:
            if c == "(":
                arith += 1
            elif c == ")":
                arith -= 1
            k += 1
            continue
        if line.startswith("<<<", k):
            k += 3
            continue
        if line.startswith("<<", k):
            k += 2
            if line.startswith("-", k):
                k += 1
            while k < n and line[k] in " \t":
                k += 1
            word = []
            while k < n and line[k] not in _WORD_END:
                c = line[k]
                if c == "\\":
                    word.append(line[k + 1:k + 2])
                    k += 2
                elif c in "'\"":
                    end = line.find(c, k + 1)
                    end = n if end < 0 else end
                    word.append(line[k + 1:end])
                    k = end + 1
                else:
                    word.append(c)
                    k += 1
            tag = "".join(word)
            if tag:
                tags.append(tag)
            continue
        k += 1
    return tags, state


def heredoc_blocks(command):
    """Every here-document in a command that ends, as (opening line, body, first line, after).

    first and after are indexes into the command's lines: the body and its terminator are the
    lines first to after. An opener whose body never reaches its terminator is not a block, and
    nor is any opener after it on that line, so nothing is hidden behind it.
    """
    lines = str(command or "").splitlines(True)
    blocks, state, at = [], "", 0
    while at < len(lines):
        line = lines[at]
        tags, state = _heredoc_tags(line, state)
        at += 1
        for tag in tags:
            end = at
            while end < len(lines) and lines[end].strip() != tag:
                end += 1
            if end >= len(lines):
                break
            blocks.append((line.rstrip("\r\n"), "".join(lines[at:end]).rstrip("\r\n"), at, end + 1))
            at = end + 1
    return blocks


def strip_heredoc_bodies(command):
    """The command with the contents of any here-document removed.

    A here-document body is data being written, not an argument being run, and the file it
    lands in is named by the redirection on the opening line, which every check here already
    sees. The terminator is the tag alone on its own line. An opener inside quotes or a
    comment, after <<<, or in arithmetic is not one, and a body that never terminates is left
    in place, since a command hidden behind a fake opener is the hole this closes.
    """
    lines = str(command or "").splitlines(True)
    drop = set()
    for _opening, _body, first, after in heredoc_blocks(command):
        drop.update(range(first, after))
    return "".join(line for index, line in enumerate(lines) if index not in drop)


_SHELL_FED = {"bash", "sh", "zsh", "dash", "pwsh", "powershell"}


def visible_command(command):
    """The command with the contents of any here-document removed, except one handed to a shell.

    A body fed to cat, tee or py - is data or a program in another language, and strip_heredoc_bodies
    leaves it out. A body fed to bash, sh, zsh, pwsh or powershell is a list of commands the shell
    runs, cd and relative scripts included, so it stays in the text the cd and script checks read.
    """
    lines = str(command or "").splitlines(True)
    drop = set()
    for opening, _body, first, after in heredoc_blocks(command):
        if any(_program(_strip(token)) in _SHELL_FED for token in _tokens(opening)):
            continue
        drop.update(range(first, after))
    return "".join(line for index, line in enumerate(lines) if index not in drop)


# Every spelling of a directory change. The gate follows none of them: a script, a stdin script, a
# -m module or a pytest path named by a relative path resolves against the working directory the
# hook is handed and nothing else, and a command that holds a cd, or anything else that could move
# the shell, denies one, because the directory it would be looked for in cannot be told. The skill
# tells a run to name a script by its absolute path.
_CD_WORD = re.compile(
    r"(?:^|[\s;&|(){}`\"'=])(?:cd|chdir|pushd|popd|sl|set-location|push-location)"
    r"(?=$|[\s;&|(){}`<>\"'])", re.I)
_CONTROL_WORD = re.compile(
    r"(?:^|[\s;&|(){}`])(?:if|for|while|until|case|select|function|builtin|eval|source|exec|"
    r"alias|trap|command)(?=$|[\s;&|(){}`])|(?:^|\s)\.(?=\s)", re.I)
# A variable standing where a command goes may be a cd, as in c=cd; $c somewhere.
_VAR_COMMAND = re.compile(r"(?:^|[;&|\n(`])\s*\$[{\w]")
# Programs that change the directory they start a command in, with no cd in sight: env -C dir,
# env --chdir=dir, start /D dir, wsl --cd dir and PowerShell's -WorkingDirectory.
_CHDIR_OPTION = re.compile(
    r"(?:^|[\s;&|(){}`])(?:env|nice|nohup|timeout|sudo)\b[^;&|\n]*\s(?:(?-i:-C)|--chdir)\b"
    r"|(?:^|[\s;&|(){}`])start\s+(?:[^;&|\n]*\s)?/D\b"
    r"|\s--cd\b|-WorkingDirectory\b", re.I)
_LITERAL_CD = re.compile(
    r"(?:^|[\s;&|(){}`])(?:cd|chdir|pushd|sl|set-location|push-location)\s+(?:-\w+\s+)*"
    r"(\"[^\"]*\"|'[^']*'|[^\s;&|(){}`<>]+)", re.I)


def is_absolute_text(text):
    word = _strip(text)
    return bool(re.match(r"^(?:[A-Za-z]:[\\/]|[\\/]|~)", word))


def holds_a_cd(stripped):
    """Whether a command, its here-document bodies already stripped, holds a directory change or
    anything that can move the shell without one: a control word, a variable in command position
    or CDPATH. Nothing is followed. A relative script after one is unresolvable."""
    text = str(stripped or "")
    # A backslash or an empty quote pair splits a word the shell still reads whole, c''d and
    # \cd, so each is closed up before the search.
    norm = text.replace("\\", "").replace("''", "").replace('""', "")
    bare = QUOTED_SPAN.sub('""', norm)
    # A cd is looked for in the quoted text too, since bash -c "cd x" is one; a control word or a
    # variable in command position only counts outside quotes, where the shell reads it.
    return bool(_CD_WORD.search(norm) or _CONTROL_WORD.search(bare) or _VAR_COMMAND.search(bare)
                or _CHDIR_OPTION.search(norm) or "CDPATH" in {name.upper() for name in os.environ})


_BACKSLASH = chr(92)
_PLAIN_WORD = re.compile(r"^~?[A-Za-z0-9._\-/:" + re.escape(_BACKSLASH) + r"]+$")
_PLAIN_VALUE = re.compile(r'^(?:[A-Za-z0-9._\-/:' + re.escape(_BACKSLASH) + r',=+@%~]|"")*$')
_ASSIGNMENT_WORD = re.compile(r"^([A-Za-z_]\w*)=(.*)$", re.S)
_MODULE_QUALIFIED = re.compile(r"^[A-Za-z_][\w.]*" + re.escape(_BACKSLASH) + r"[A-Za-z][\w-]*$")
_DYNAMIC_COMMANDS = {"iex", "invoke-expression", "gcm", "get-command"}
_PLAIN_SPLIT = re.compile(r"[;&|\n\r`(]")
_PLAIN_PREFIXES = {"time", "nohup", "exec", "command", "builtin", "env", "nice", "ionice", "sudo",
                   "doas", "timeout", "stdbuf", "xargs", "npx", "winpty", "call"}
_SHELL_STARTUP_VARIABLE = re.compile(r"(?<![A-Za-z0-9_])(?:BASH_ENV|ENV)\s*=")
_BACKSLASH_NEWLINE = re.compile(re.escape(_BACKSLASH) + r"[ \t]*\r?\n")
_CALL_PAREN = re.compile(r"&\s*\(")
# A command substitution glued to a word, c$()d, or opened where a command goes, $(echo cd) x, builds
# the word that is run.
_BUILT_COMMAND = re.compile(r"[\w.\-/:]\$\(|\$\([^)]*\)[\w.]|\)[\w.]|(?:^|[;&|\n\r(])[ \t]*(?:\$\(|`)")
_WHOLE_QUOTED_WORD = re.compile(
    r"""(?<![\w.\-/:$`"'\\])(['"])([A-Za-z0-9._\-/: ~\\]*)\1(?![\w.\-/:"'\\])""")


def is_plain(command):
    """Whether a shell command is plain enough that a relative operand in it means the file in the
    payload's directory. Plain means every word in command position is made of letters, digits, dot,
    dash, underscore, slash, colon and a backslash used as a path separator, with no quote, dollar,
    brace or backtick in it; no assignment to BASH_ENV or ENV anywhere; no backslash-newline; no
    iex, Invoke-Expression, gcm, Get-Command, module-qualified name or & call operator followed by a
    parenthesis. The shell can build the word cd, or any other command, out of what plain excludes,
    and no list of spellings of cd is complete, so the rest is read as though it held one."""
    text = str(command or "")
    if _SHELL_STARTUP_VARIABLE.search(text) or _BACKSLASH_NEWLINE.search(text):
        return False
    # A word that is one quoted literal, as in & 'C:\a b\x.ps1', names its command whole, so it is
    # read as the unquoted word. A quote against other characters, "c"d, builds a word and is not.
    text = _WHOLE_QUOTED_WORD.sub(lambda m: m.group(2).replace(" ", "_"), text)
    bare = _QUOTED_SPAN_ESCAPED.sub('""', text)
    if _CALL_PAREN.search(bare) or _BUILT_COMMAND.search(bare):
        return False
    for segment in _PLAIN_SPLIT.split(bare.replace("$(", ";").replace(")", " ")):
        words = segment.split()
        at = 0
        while at < len(words):
            word = words[at]
            found = _ASSIGNMENT_WORD.match(word)
            if found:
                if not _PLAIN_VALUE.match(found.group(2)):
                    return False
                at += 1
                continue
            if not _PLAIN_WORD.match(word) or _MODULE_QUALIFIED.match(word):
                return False
            if word.lower() in _DYNAMIC_COMMANDS:
                return False
            if word.lower() in _PLAIN_PREFIXES:
                at += 1
                while at < len(words) and (words[at].startswith("-") or words[at].isdigit()):
                    at += 1
                continue
            break
    return True


def cd_unsure(command):
    """Whether a relative operand in this raw command cannot be resolved against the payload's
    directory: it holds a directory change or anything that can move the shell (holds_a_cd), or it is
    not plain. The text read is the command with the bodies of its here-documents removed, except
    those fed to a shell."""
    visible = visible_command(command)
    return holds_a_cd(visible) or not is_plain(visible)


def literal_cd_targets(text):
    """Every literal directory operand of a cd, pushd, sl, Set-Location or Push-Location."""
    out = []
    for match in _LITERAL_CD.finditer(str(text or "")):
        word = _strip(match.group(1))
        if word and not any(ch in word for ch in "$`%"):
            out.append(word)
    return out


# A control word that can run a cd the line does not show: eval, source and . run text or a file,
# alias, trap, command, builtin and exec change what a word means. A loop or a conditional holds
# any cd it runs in plain sight, where the cd word itself is found.
_HIDING_CONTROL = re.compile(
    r"(?:^|[\s;&|(){}`])(?:builtin|eval|source|exec|alias|trap|command)(?=$|[\s;&|(){}`])"
    r"|(?:^|[;&|(\n`{]\s*)\.(?=\s)", re.I)

# A quoted span that honours a backslash inside double quotes, so a program handed to -c whose own
# text holds \" is one operand and not several.
_QUOTED_SPAN_ESCAPED = re.compile(r"""\"(?:\\.|[^\"\\])*\"|'[^']*'""", re.S)


def cd_phrase(command):
    """How a refusal should say why the shell may have moved: a cd the line shows, or only that the
    line is not plain."""
    visible = visible_command(command)
    norm = visible.replace("\\", "").replace("''", "").replace('""', "")
    if _CD_WORD.search(norm) or _CHDIR_OPTION.search(norm):
        return "the command holds a cd"
    return "the command is not plain, so a cd cannot be ruled out"


def cd_moves_the_shell(command):
    """Whether the line has a cd word, or anything that can move the shell without showing one: it
    is not plain, it holds a control word that hides a cd, a variable in command position, a chdir
    option or CDPATH. Narrower than cd_unsure, which also counts a for, if or while, so a program
    handed to -c that happens to hold a loop is not read as a cd."""
    visible = visible_command(command)
    norm = visible.replace("\\", "").replace("''", "").replace('""', "")
    bare = _QUOTED_SPAN_ESCAPED.sub('""', norm)
    return bool(_CD_WORD.search(norm) or _HIDING_CONTROL.search(bare) or _VAR_COMMAND.search(bare)
                or _CHDIR_OPTION.search(norm) or "CDPATH" in {name.upper() for name in os.environ}
                or not is_plain(visible))


def literal_cd_directories(command):
    """The directories a command's cd words land in, when every one of them names an absolute
    literal directory and nothing else can move the shell (no control word, variable in command
    position, popd, chdir option or CDPATH, and the command is plain); None otherwise. Nothing is
    followed through them: they are only the places a module named by an inline program could be
    found, so each is read as an import base the way a PYTHONPATH entry is."""
    visible = visible_command(command)
    if not is_plain(visible):
        return None
    norm = visible.replace("\\", "").replace("''", "").replace('""', "")
    bare = _QUOTED_SPAN_ESCAPED.sub('""', norm)
    if (_HIDING_CONTROL.search(bare) or _VAR_COMMAND.search(bare) or _CHDIR_OPTION.search(norm)
            or "CDPATH" in {name.upper() for name in os.environ}):
        return None
    words = [m.group(0).strip(" \t\r\n;&|(){}`\"'=").lower() for m in _CD_WORD.finditer(norm)]
    targets = literal_cd_targets(visible)
    if "popd" in words or non_literal_cd(visible) or len(targets) != len(words):
        return None
    if not all(is_absolute_text(t) for t in targets):
        return None
    return list(dict.fromkeys(targets))


def non_literal_cd(text):
    """Whether a cd names its directory through a variable, a substitution or a glob."""
    for match in _LITERAL_CD.finditer(str(text or "")):
        if any(ch in _strip(match.group(1)) for ch in "$`%*?"):
            return True
    return False


def segment_runs_scripts(parts):
    """True when this segment is going to execute a script rather than read one.

    Either an interpreter stands at the head, as in `py x.py` or `powershell -File
    x.ps1`, or the head is the script itself, as in `.\\Deploy-CustSchema.ps1`. A SQL
    client counts too, since `-i migrate.sql` is the same thing in a different spelling.
    """
    programs = {_program(p) for p in parts}
    # Every token, not segment_head, because segment_head treats an interpreter as a
    # wrapper and steps past it on purpose so that `powershell -Command "az group
    # delete"` answers for the az call. That is right for az and wrong here: with
    # `powershell.exe -Command "& 'deploy.ps1'"` the interpreter is the whole point,
    # and reading only the head found Bypass, the argument to -ExecutionPolicy.
    if programs & SCRIPT_RUNNERS or programs & SQL_CLIENTS:
        return True
    head, index = segment_head(parts)
    if not head:
        return False
    if 0 <= index < len(parts):
        suffix = _strip(parts[index]).rsplit(".", 1)[-1].lower()
        if suffix in SCRIPT_SUFFIXES:
            return True
    return False


def _classify_script(segment, cwd, tests_exempt=False):
    """The class a segment earns from the scripts it runs rather than from its own words.

    Deliberately blunt in one direction. A script naming a production host anywhere in
    it and carrying any mutation word anywhere in it is a write, even when the two are
    unrelated lines, because the alternative is parsing PowerShell and the cost of
    being wrong here is a stopped run rather than an unreviewed production change.

    One level only. The script's own segments are classified without a cwd, so a script
    that runs another script does not open a second round of file reads.
    """
    text, unreadable = script_text(segment, cwd, tests_exempt)
    return _classify_script_body(text, unreadable)


_ASSIGNMENT_ONLY = re.compile(r"^[A-Za-z_]\w*=")
_ASSIGNMENT_PREFIX = re.compile(r"^[A-Za-z_]\w*=")


def _writer_index(ordered, cwd):
    """Which segments write which resolved path, built once for a command: path -> [indices]."""
    index = {}
    for at, segment in enumerate(ordered):
        if not WRITE_WORDS.search(segment.raw):
            continue
        for path in _written_paths(segment.raw, cwd):
            index.setdefault(path, []).append(at)
    return index


def _classify_split_evidence(ordered, index, words, expanded, cwd, cache, refs,
                              tests_exempt=False):
    """The class a deploy earns when its evidence sits in two places: the script this segment runs
    names a file that does not exist yet, an earlier segment copies, moves or redirects it into
    place, and the file it came from holds the statement. Master read the whole line and found it;
    reading only the runner's segment lost it, so the text of the segment that writes the file is
    read as well, and with xargs the text of the segments that feed it. cache holds the writer index
    for the command, built on the first file that does not exist."""
    sources = []
    if "has_writes" not in cache:
        cache["has_writes"] = any(WRITE_WORDS.search(segment.raw) for segment in ordered)
    for raw in (refs if cache["has_writes"] else ()):
        if _script_path(raw, cwd) is not None:
            continue
        if "writers" not in cache:
            cache["writers"] = _writer_index(ordered, cwd)
        for candidate in _script_candidates(raw):
            resolved = _resolve_quietly(candidate, cwd)
            sources.extend(at for at in cache["writers"].get(resolved, ()) if at < index)
    if any(_program(word) == "xargs" for word in words):
        sources.extend(range(index - len(_pipe_producers(ordered, index)), index))
    if not sources:
        return None
    # Only the runner's own text takes the pytest exemption. The segment that writes the file
    # is read in full, so a test file copied in from a script elsewhere is read as that script.
    own, unreadable = script_text(expanded, cwd, tests_exempt)
    extra = []
    for at in dict.fromkeys(sources):
        text, bad = script_text(ordered[at].raw, cwd)
        extra.append(text)
        unreadable = unreadable or bad
        # What the writer is fed is the file it writes: the stages piped into a tee, and the
        # source an inline program copies, which is named inside a quoted program.
        for producer in _pipe_producers(ordered, at):
            text, bad = script_text(producer.raw, cwd)
            extra.append(text)
            unreadable = unreadable or bad
        for source, _dest in _inline_copies(ordered[at].raw, cwd):
            if is_gate_source(source, _CTX.get("worktree")):
                continue
            text = read_text_file(source)
            if text is None:
                unreadable = unreadable or source.exists()
            else:
                extra.append(text)
    return _classify_script_body(chr(10).join([own] + extra), unreadable)


def _classify_script_body(text, unreadable):
    """What the text of the scripts a command runs earns; see _classify_script."""
    if unreadable:
        return "prod-write"
    if not text:
        return None
    lowered = text.lower()
    if any(host in lowered for host in PROD_HOSTS) and PROD_MUTATION.search(lowered):
        decided = _decide_prod_write(text)
        if decided == "prod-write":
            return decided
        found_here = decided
    else:
        found_here = None
    found = {found_here} | {_classify_segment(inner) for inner in split_segments(text)}
    return _strictest(found)


def command_group(words, start):
    """The leading run of positional words after a program, stopping at the first flag.

    `az sql db delete -g g -s s -n show` has the group sql, db, delete: reading the
    whole tail instead let a resource named show turn a delete into a read.
    """
    group = []
    for token in words[start:]:
        if token.startswith("-"):
            break
        group.append(token)
    return group


# Command groups that cannot finish without somebody at the keyboard. az login opens a
# browser or prints a device code and then waits; az logout and az account clear throw
# away the credential every other call needs. A run that reached one of these while Jon
# was away would hang rather than fail, and a hang is worse than either a refusal or an
# error because nothing reports it. There is no approval word for these: a typed word
# cannot click a browser button, so the only correct behaviour is to stop, say what is
# needed, and wait.
INTERACTIVE_AZ_GROUPS = (("login",), ("logout",), ("account", "clear"))


def needs_a_person(tool, tool_input):
    """A reason string when this command cannot complete unattended, else None.

    Separate from classify because this is not a class of risk to be approved, it is a
    command that will sit there forever. Nothing here is about permission.
    """
    if tool not in ("Bash", "PowerShell"):
        return None
    command = (tool_input or {}).get("command", "") or ""
    for segment in split_segments(command):
        parts = [_strip(t) for t in _tokens(segment)]
        if not parts:
            continue
        head, index = segment_head(parts)
        if head != "az":
            continue
        group = command_group([p.lower() for p in parts], index + 1)
        for wanted in INTERACTIVE_AZ_GROUPS:
            if tuple(group[:len(wanted)]) == wanted:
                return ("az %s needs a person at the keyboard: it opens a browser "
                        "sign-in or prints a device code and then waits, and no typed "
                        "word can click it" % " ".join(wanted))
    return None


def _classify_segment(segment, depth=0):
    parts = [_strip(t) for t in _tokens(segment)]
    if not parts:
        return None
    # A command handed to a shell as a string is classified for what it runs, strictest
    # segment first.
    inner = wrapped_command(parts)
    if inner is not None and depth < WRAP_DEPTH:
        found = {_classify_segment(piece, depth + 1) for piece in split_segments(inner)}
        strictest = _strictest(found)
        if strictest:
            return strictest
    words = [p.lower() for p in parts]
    # A program can be written with its extension, and on Windows it usually can be:
    # az is az.cmd, sf is sf.cmd, git is git.exe. Matching the bare name only meant
    # `git.exe push origin master` classified as nothing at all and `az.cmd role
    # assignment create` fell straight through the grant check, so the program tokens
    # are compared on their stem. Only the program is normalised this way; refspecs
    # and paths keep their own spelling, since Path("ab/x").stem is "x" and that would
    # wreck the destination parsing below.
    progs = [_program(p) for p in parts]
    head, _ = segment_head(parts)

    if "az" in progs:
        i = progs.index("az")
        tail = words[i + 1:]
        # The command group is the leading run of positional words, and it stops at the
        # first flag. Reading the whole tail for a read verb meant a resource named
        # "show" turned `az sql db delete -g g -s s -n show` into a read, and appending
        # `&& az account list` turned any mutation at all into one.
        groups = command_group(tail, 0)
        # Nothing but flags is az itself answering: --version, -h, --help. Those reach
        # no subscription and gating them asked for a production approval to read a
        # version number.
        if not groups:
            return None
        if any(v in groups for v in AZ_READ_VERBS):
            return None
        # A run moves its own work item to Active and opens its own pull request, so
        # those two command groups are the run's own bookkeeping rather than a change
        # to the estate, and asking for an approval word to set a state the skill
        # itself prescribes was pure friction. The carve-out is positional, keyed on
        # the command group and not on a word appearing anywhere, so az repos policy
        # delete and az repos import stay gated. Removal is still gated inside both
        # groups: delete or destroy anywhere in the command, flag or subcommand, means
        # something is being thrown away and that keeps needing a person.
        removes = any(t.lstrip("-") in ("delete", "destroy") for t in tail)
        if groups[:1] == ["boards"] and not removes:
            return None
        if groups[:2] == ["repos", "pr"] and not removes:
            return None
        for grant_head in GRANT_HEADS:
            if all(h in tail for h in grant_head):
                return "grant"
        return "azure-mutate"

    if head in SF_HEADS:
        head_at = [_program(p) for p in parts].index(head)
        tail = words[head_at + 1:]
        # A flag is not a verb, so strip the leading dashes before looking one up.
        # Without this, sf --version and sf --help fell through to the gated default,
        # which is how a version check ended up asking for a production approval.
        verbs = {piece.lstrip("-") for t in tail for piece in t.split(":")
                 if piece.lstrip("-")}
        if not verbs:
            return None
        if SF_WRITE_VERBS & verbs:
            return "salesforce-write"
        if SF_READ_VERBS & verbs:
            return None
        return "salesforce-write"

    invocation = git_invocation(parts, segment)
    if invocation is not None:
        sub, _, configs = invocation
        # Every push, whatever the destination. Deciding here which branches are
        # protected meant the gate's own push rule was never reached for a branch
        # outside the four default names, so a push to release/2026, measured as
        # carrying a blocking policy, went through unattended. _push_decision owns that
        # question now, because it is the only place that reads the branch list this
        # repository actually measured. An alias counts as a push too when it is handed
        # in with -c alias.x or configured to run push, since
        # `git -c alias.ship=push ship origin master` moved master with nothing here
        # reading it as a push.
        if sub == "push" or _an_alias_for_push(sub, configs, _CTX.get("cwd")):
            return "default-branch-push"

    prod = _classify_prod(parts, words, head)
    if prod:
        return prod

    if "pbi" in words or "powerbi" in words:
        if any(v in words for v in ("publish", "deploy", "import")):
            return "workspace-publish"

    return None


def classify(tool, tool_input, cwd="", concern=None):
    """The gated class a tool call earns, or None. See classify_detail for the reasons."""
    return classify_detail(tool, tool_input, cwd, concern)[0]


def _strictest(found):
    """The strictest class in a set, leaving out any the current call was asked to skip.

    The gate asks again with default-branch-push skipped once it has decided the push, so
    a git line in a deploy script cannot stand in for the az line after it: the push class
    outranks azure-mutate and prod-write, and answering the whole call on the push let the
    deploy run with no word.
    """
    skip = _CTX.get("skip") or ()
    for klass in CLASS_PRECEDENCE:
        if klass in found and klass not in skip:
            return klass
    return None


def classify_detail(tool, tool_input, cwd="", concern=None, lookups=True, worktree=None,
                    skip=()):
    """(class, entries) for a tool call. entries is what a preprod-write rested on.

    For a preprod-write each entry is {host, schema, object, reason}, one per distinct
    object the call mutates. For a prod-write it is what the readers lookups returned,
    {host, schema, object, verdict, count, names, reason}, so a denial can say why. It is
    empty for every other class. concern is the owning run's concern, which
    is only read to find a pre-production declaration for an unmeasured object. lookups
    False is a call with no run behind it, which never pays for a catalog lookup and reads
    any mutation of a production host as prod-write.
    """
    _CTX["concern"] = concern
    _CTX["worktree"] = worktree
    _CTX["cwd"] = cwd
    _CTX["details"] = []
    _CTX["lookups"] = []
    # One budget for the whole call, however many segments, objects and statements it holds.
    _CTX["deadline"] = time.monotonic() + (readers.OVERALL_SECONDS if readers else 20)
    _CTX["lookups_on"] = bool(lookups)
    _CTX["skip"] = tuple(skip or ())
    klass = _classify_tool(tool, tool_input, cwd)
    if klass == "preprod-write":
        seen, kept = set(), []
        for entry in _CTX["details"]:
            key = (entry["host"], entry["schema"], entry["object"])
            if key not in seen:
                seen.add(key)
                kept.append(entry)
        return klass, kept
    return klass, (list(_CTX["lookups"]) if klass == "prod-write" else [])


def _classify_tool(tool, tool_input, cwd=""):
    """The gated class a tool call earns, or None.

    cwd is optional and defaults to empty, which keeps every existing caller working and
    means a relative script reference simply does not resolve. The hook passes the real
    one, so a run gets the script read and a test calling classify with two arguments
    still gets the command-only answer.
    """
    if tool.endswith(("outlook_send_mail", "outlook_send_draft", "outlook_forward_mail")):
        return "outbound-message"
    if tool.startswith("mcp__"):
        return _classify_mcp(tool)
    if tool not in ("Bash", "PowerShell"):
        return None

    command = str((tool_input or {}).get("command", "") or "")
    if OPAQUE.search(command):
        return "azure-mutate"

    command = command.replace("\x00", "")
    _CTX["db_env_names"] = [m.group(1).lower() for m in _DB_ENV.finditer(command)]
    _CTX["db_env"] = any(name not in _HOME_DATABASES for name in _CTX["db_env_names"])
    found = set()
    variables = script_variables(command)
    command_vars = command_word_variables(command)
    cd_held = cd_unsure(command)
    cd_moves = cd_held and cd_moves_the_shell(command)
    ordered = ordered_segments(command)
    runners = []
    evidence_cache = {}
    unknown_runner = False
    for opening, body, _first, _after in heredoc_blocks(command):
        opening_words = [_strip(t) for t in _tokens(opening)]
        if not any(_PYTHON_WORD.search(w) for w in opening_words) or _python_flags(opening_words) != (None, None):
            continue
        # py - <<EOF: the body is the program, and what it imports is read as a -c program's is.
        directories = literal_cd_directories(command) if cd_held else []
        names = python_imports(body)
        if cd_held and cd_moves_the_shell(command) and non_stdlib_imports(body) and directories is None:
            unknown_runner = True
        for path in _imported_files(names, [cwd] + list(directories or [])):
            if not is_gate_source(path, _CTX.get("worktree")):
                text = read_text_file(path)
                found.add(_classify_script_body(text or "", text is None))
    if tool == "Bash" and "$" in command:
        unknown_runner = _command_word_is_unresolved(command, variables, command_vars, cwd)
    for index, segment in enumerate(ordered):
        found.add(_classify_segment(segment.raw))
        # Expanded before the script questions are asked, so a PowerShell literal path the
        # line assigned is visible to both of them, and left alone for _classify_segment
        # above, which reasons about programs and flags rather than paths. Nothing else is
        # expanded: a script named through any other variable is not resolved.
        expanded = expand_command_word(expand_variables(segment.raw, variables), command_vars)
        words = [_strip(t) for t in _tokens(expanded)]
        if words and all(_ASSIGNMENT_ONLY.match(w) for w in words):
            # NAME=value alone runs nothing. The value is data, not a script operand.
            continue
        inner = wrapped_command(words) if cd_held else None
        for piece in split_segments(inner or ""):
            # A command a shell is handed as a string runs after whatever the line did to the
            # directory, so a relative script inside it is unresolvable like one outside it.
            inner_words = [_strip(t) for t in _tokens(piece)]
            if segment_runs_scripts(inner_words) and any(
                    _reference_is_relative(ref) for ref in
                    script_references(QUOTED_SPAN.sub('""', piece)) + runner_operands(inner_words)):
                unknown_runner = True
        if not segment_runs_scripts(words):
            continue
        # Nothing follows a cd: a relative script is looked for in the payload's directory.
        _CTX["cwd"] = cwd
        # What the shell resolves is the runner's own operand and any file named bare on the
        # line. A file named inside a quoted argument, an ado_note --text sentence or a py -c
        # program, is text and not an operand, so quoted spans are blanked before the search.
        operands = runner_operands(words)
        refs = script_references(QUOTED_SPAN.sub('""', expanded)) + operands
        # A leading NAME= belongs to the assignment, not to the path after it.
        refs = [_ASSIGNMENT_PREFIX.sub("", ref) for ref in refs]
        if any(_names_through_a_variable(ref) for ref in refs):
            # A script named through a variable or a substitution cannot be read.
            unknown_runner = True
        if cd_held and any(_reference_is_relative(ref) for ref in refs):
            # A cd comes before a script named by a relative path, so the directory it is
            # looked for in cannot be told, which reads like a script that cannot be read.
            unknown_runner = True
        # A pytest run is classed by its own words: its test files and fixtures quote production
        # hosts and mutation words as evidence. Only this segment and only files under a tests
        # folder; see pytest_test_run.
        tests_exempt = pytest_test_run(words, expanded, command)
        found.add(_classify_script(expanded, cwd, tests_exempt))
        # The operand whatever it is called, the -m module and the modules a -c program imports are
        # read as scripts as well, and so is the file an earlier segment wrote that this one names.
        for path, already_read in operand_files(words, cwd, operands=operands):
            if already_read or (tests_exempt and under_a_tests_folder(path)):
                continue
            body = read_text_file(path)
            found.add(_classify_script_body(body or "", body is None))
        if cd_moves:
            # A module a -c program imports is looked for beside the directory the cd lands in,
            # which nothing here follows.
            _module, program = _python_flags(words)
            if program and non_stdlib_imports(program):
                directories = literal_cd_directories(command)
                if directories is None:
                    unknown_runner = True
                else:
                    # Every cd names an absolute folder, so the module is one of the files found
                    # there or none of them.
                    for path in _imported_files(python_imports(program), directories):
                        if not is_gate_source(path, _CTX.get("worktree")):
                            body = read_text_file(path)
                            found.add(_classify_script_body(body or "", body is None))
        found.add(_classify_split_evidence(ordered, index, words, expanded, cwd, evidence_cache, refs,
                                           tests_exempt))
        runners.append((index, cwd, expanded))
        if _takes_its_script_from_elsewhere(words):
            if segment.after in ("$(", "`") and segment.before != "`":
                # The operand is a command substitution, which names no file at all.
                unknown_runner = True
            for producer in _pipe_producers(ordered, index):
                # A runner with no operand, or -, reads its program from the pipe, so the files
                # the producer prints are the script, whatever they are called.
                text = expand_variables(producer.raw, variables)
                found.add(_classify_script(text, cwd))
                if cd_held and any(_reference_is_relative(ref) for ref in script_references(text)):
                    unknown_runner = True
                for operand in _printed_files(text):
                    if cd_held and not is_absolute_text(operand):
                        unknown_runner = True
                    path = _script_path(operand, cwd)
                    if path is not None and not is_gate_source(path, _CTX.get("worktree")):
                        body = read_text_file(path)
                        found.add(_classify_script_body(body or "", body is None))
    if unknown_runner:
        found.add("prod-write")
    # split_segments cuts on a bare & and a real path here contains one: the Repeat
    # Purchase folder is called "Repeat Purchase Measurement & Customer Value Reporting",
    # so a deploy script under it was sliced in half and matched nothing. The command was
    # once re-read whole, which found the path again but classed every path anywhere on
    # the line by its file body. Now only a runner segment is stretched, across the segments
    # cut inside its own path, and only when the command holds a lone & at all.
    if LONE_AMPERSAND.search(command):
        for index, where, _ in runners:
            found.add(_classify_across_an_ampersand(ordered, index, where))
    # A command that holds a cd and writes a file by a relative path cannot say which script it
    # rewrote, so running any script after it is unknown, as it is in the fence.
    if runners and cd_held and writes_a_relative_target(command):
        found.add("prod-write")
    # A script the same command writes is classed by the text that writes it, not by what the
    # file held before, since that is what will run.
    if runners and WRITE_WORDS.search(command):
        written = _written_paths(command, cwd)
        if written:
            for index, where, expanded in runners:
                for raw in script_references(expanded):
                    if any(_resolve_quietly(candidate, where) in written
                           for candidate in _script_candidates(raw)):
                        found.add(_classify_script_body(command, False))
    return _strictest(found)


# The whole word is the variable, $R or ${R}: a path that starts with one, $HOME/bin/tool, and the
# pieces a nested quote breaks a line into, $C/, are not read as a variable standing for a command.
_BARE_VARIABLE_WORD = re.compile(r"^\$\{?[A-Za-z_]\w*\}?$")


def _command_word_is_unresolved(command, variables, command_vars, cwd):
    """Whether a segment's command word is a variable that does not expand, by the assignments on
    the line, to an interpreter or to a script file that can be read. Such a word runs something
    nothing here can see, so the line is classed prod-write. A PowerShell assignment, $x = 1 or
    $x=1, is not a command, and the bodies of here-documents are not commands either."""
    for segment in ordered_segments(visible_command(command)):
        raw = [_strip(t) for t in _tokens(segment.raw)]
        raw = [w for w in raw if not _ASSIGNMENT_ONLY.match(w)]
        if not raw or not _BARE_VARIABLE_WORD.match(raw[0]):
            continue
        if len(raw) > 1 and raw[1] in ("=", "+=", "-=", "++", "--"):
            continue
        expanded = [_strip(t) for t in _tokens(
            expand_command_word(expand_variables(segment.raw, variables), command_vars))]
        expanded = [w for w in expanded if not _ASSIGNMENT_ONLY.match(w)]
        first = expanded[0] if expanded else ""
        if first.startswith("$") or not first:
            return True
        if _program(first) in SCRIPT_RUNNERS or _program(first) in SQL_CLIENTS:
            continue
        if _script_path(first, cwd) is None:
            return True
    return False


_FLAG_WITH_VALUE = ("-x", "-w")
_PYTHONS = ("py", "python", "python3", "pythonw")
_SHELL_RUNNERS = ("bash", "sh", "zsh")
_POWERSHELL_VALUE_FLAGS = ("-executionpolicy", "-ep", "-windowstyle", "-workingdirectory",
                           "-configurationname", "-inputformat", "-outputformat", "-psconsolefile",
                           "-version", "-custompipename")


def runner_operands(words):
    """The words that name the file a runner segment runs: the first positional word of py,
    node and the shells, the value after -File for PowerShell, the word after /c for cmd, the -i
    value of a SQL client, a < redirect, or the head itself when it is the script, as in
    .\\Deploy.ps1. Empty for an inline program or a module, which name no file."""
    words = [str(w) for w in words]
    runner = None
    for at, word in enumerate(words):
        program = _program(word)
        if program in SCRIPT_RUNNERS or program in SQL_CLIENTS:
            runner = (at, program)
            break
    if runner is None:
        head, index = segment_head(words)
        return [words[index]] if 0 <= index < len(words) and head else []
    at, program = runner
    rest = words[at + 1:]
    out = []
    for index, word in enumerate(rest):
        if word == "<" and index + 1 < len(rest):
            out.append(rest[index + 1])
        elif word.startswith("<") and not word.startswith("<<") and len(word) > 1:
            out.append(word[1:])
    if program in SQL_CLIENTS:
        for index, word in enumerate(rest):
            if word.lower() in ("-i", "-inputfile", "--input-file") and index + 1 < len(rest):
                out.append(rest[index + 1])
        return out
    skip = False
    for index, word in enumerate(rest):
        if skip:
            skip = False
            continue
        lowered = word.lower()
        if program in _PYTHONS:
            if word in ("-W", "-X"):
                skip = True
                continue
            if word == "-":
                return out
            if re.fullmatch(r"-[A-Za-z]*[cm][A-Za-z]*", word):
                return out
            if word.startswith("-") or word.startswith(("<", ">", "|", "&")):
                continue
        elif program in ("powershell", "pwsh"):
            if lowered == "-file" and index + 1 < len(rest):
                return out + [rest[index + 1]]
            if lowered in ("-command", "-c", "-encodedcommand", "-ec", "-e"):
                return out
            if lowered in _POWERSHELL_VALUE_FLAGS:
                skip = True
                continue
            if word.startswith("-"):
                continue
        elif program in _SHELL_RUNNERS:
            if word == "-c":
                return out
            if word.startswith("-"):
                continue
        elif program == "cmd":
            if lowered in ("/c", "/k") and index + 1 < len(rest):
                return out + [rest[index + 1]]
            continue
        elif program in ("uv", "pipx"):
            # uv run b.py and pipx run b.py run a file; any other subcommand runs none.
            if word.startswith("-"):
                continue
            if word != "run":
                return out
            positional = [w for w in rest[index + 1:] if not w.startswith("-")]
            return out + positional[:1]
        else:
            if word in ("-e", "-p", "--eval", "--print"):
                return out
            if word.startswith("-"):
                continue
        if not word.startswith(("<", ">", "|", "&")) and not re.match(r"^\d*[<>]", word):
            return out + [word]
    return out
_IMPORT_STATEMENT = re.compile(
    r"""(?:^|[;\n(])[ \t]*(?:from[ \t]+([A-Za-z_][\w.]*)[ \t]+import\b"""
    r"""|import[ \t]+([A-Za-z_][\w.]*(?:[ \t]+as[ \t]+\w+)?(?:[ \t]*,[ \t]*[A-Za-z_][\w.]*(?:[ \t]+as[ \t]+\w+)?)*))""",
    re.M)
_DYNAMIC_IMPORT = re.compile(r"""(?:__import__|import_module)\s*\(\s*['"]([A-Za-z_][\w.]*)['"]""")
_SYS_PATH_LITERAL = re.compile(
    r"""sys\s*\.\s*path\s*\.\s*(?:insert\s*\(\s*-?\d+\s*,|append\s*\()\s*[rbuRBU]{0,2}(['"])(.*?)\1""")


def python_imports(text):
    """The module names a Python program imports by a literal name: import x, import x as y,
    import x, y, from x import z, __import__('x') and importlib.import_module('x')."""
    body = str(text or "")
    names = []
    for found in _IMPORT_STATEMENT.finditer(body):
        if found.group(1):
            names.append(found.group(1))
        else:
            names.extend(part.strip().split()[0] for part in found.group(2).split(",") if part.strip())
    names.extend(_DYNAMIC_IMPORT.findall(body))
    return list(dict.fromkeys(names))


def python_path_inserts(text):
    """The literal directories a Python program puts on sys.path with insert or append."""
    return [found.group(2) for found in _SYS_PATH_LITERAL.finditer(str(text or ""))]


def module_files(module, base):
    """The files Python would load for a module name under a directory: name.py, name/__init__.py
    and name/__main__.py. A dotted name is also looked up one package at a time."""
    if not module or not base or not re.fullmatch(r"[A-Za-z_][\w.]*", module):
        return []
    found = []
    pieces = module.split(".")
    for count in range(1, len(pieces) + 1):
        root = Path(base).joinpath(*pieces[:count])
        for candidate in (root.with_suffix(".py"), root / "__init__.py", root / "__main__.py"):
            try:
                if candidate.is_file():
                    found.append(candidate)
            except OSError:
                found.append(candidate)
    return found


_PYTHON_WORD = re.compile(r"(?:^|[/" + re.escape(_BACKSLASH) + r"])(?:py|python3?|pythonw)(?:\.exe)?$", re.I)


def _python_flags(words):
    """(module, program) of a python segment: the name after -m, the text after -c, else None."""
    for at, word in enumerate(words):
        if not _PYTHON_WORD.search(_strip(word)):
            continue
        rest = words[at + 1:]
        skip = False
        for index, value in enumerate(rest):
            if skip:
                skip = False
                continue
            if value in ("-W", "-X"):
                skip = True
                continue
            if value.startswith("--"):
                continue
            if re.fullmatch(r"-[A-Za-z]+", value):
                if "c" in value[1:] and index + 1 < len(rest):
                    return None, rest[index + 1]
                if "m" in value[1:] and index + 1 < len(rest):
                    return rest[index + 1], None
                continue
            if value.startswith("-"):
                continue
            return None, None
        return None, None
    return None, None


_PYTHONPATH_ENTRY_VALUE = re.compile(
    r"""(?:^|[\s;&|(])(?:export\s+)?(?:\$env:)?PYTHONPATH\s*=\s*("[^"]*"|'[^']*'|[^\s;&|]+)""", re.I)


def _python_path_pieces(command, outside_quotes=False):
    """Each entry a command's PYTHONPATH assignments name, as written. With outside_quotes, an
    assignment that sits inside a quoted argument, a --text sentence that mentions PYTHONPATH=., is
    prose and left out."""
    text = str(command or "")
    spans = [(m.start(), m.end()) for m in QUOTED_SPAN.finditer(text)] if outside_quotes else []
    for found in _PYTHONPATH_ENTRY_VALUE.finditer(text):
        if any(start < found.start() < end for start, end in spans):
            continue
        value = _strip(found.group(1))
        for piece in re.split(r";|:(?![\\/])", value):
            piece = piece.strip()
            if piece:
                yield piece


_PWD_WORD = re.compile(r"\$\{?PWD\}?|\$\(pwd\)")


def python_path_entries(command, cwd, bases=()):
    """The directories a command's PYTHONPATH assignments name, relative entries, ., $PWD and
    ${PWD} resolved against the working directory and against each folder in bases, which are the
    absolute folders every cd on the line names. An entry built from any other variable is not
    resolved here; python_path_unreadable names it so the caller can refuse it."""
    out = []
    for piece in _python_path_pieces(command):
        for where in [cwd] + list(bases):
            text = _PWD_WORD.sub(lambda _m: str(where or "."), piece)
            if "$" in text or "`" in text:
                continue
            try:
                out.append(_resolve_against(text, where))
            except (OSError, ValueError):
                continue
    return list(dict.fromkeys(out))


def python_path_unreadable(command, cd_held=False):
    """The first PYTHONPATH entry the gate cannot tell the directory of, or ''. An entry built
    from a variable or a substitution always is. When the line holds a cd, a relative entry, ., and
    $PWD are too, since nothing follows the cd."""
    for piece in _python_path_pieces(command, outside_quotes=True):
        bare = _PWD_WORD.sub("", piece)
        if "$" in bare or "`" in bare:
            return piece
        if cd_held and (_PWD_WORD.search(piece) or not is_absolute_text(piece)):
            return piece
    return ""


_SYS_PATH_FRONT = re.compile(r"""sys\s*\.\s*path\s*\.\s*insert\s*\(\s*0\s*,\s*[rbuRBU]{0,2}(['"])(.*?)\1""")


def non_stdlib_imports(program):
    """The top-level names a Python program imports by a literal name that neither the standard
    library nor a folder the program puts first on sys.path by an absolute path holds, so a file
    beside the program, in a directory nothing here follows, could be what they load. The
    documented lifecycle calls insert the tooling folder first and import run_record from it."""
    import sys
    standard = getattr(sys, "stdlib_module_names", frozenset())
    front = [found.group(2) for found in _SYS_PATH_FRONT.finditer(str(program or ""))
             if is_absolute_text(found.group(2))]
    out = []
    for name in python_imports(program):
        top = name.split(".")[0]
        if top and not top.startswith(".") and top in standard:
            continue
        if top and any(module_files(top, base) or under_tooling_dir(base, "") for base in front):
            continue
        out.append(name)
    return out


_MAX_OPERAND_FILES = 16
_INSTALLED_COPY = siteconfig.installed_root()


def _is_gate_module(path):
    """The gate's own source, in a configured tooling root, the installed copy or the run's own
    committed worktree copy. Its test files and modules quote production hosts as evidence, and the
    documented lifecycle calls import run_record from it."""
    return (is_gate_source(path, _CTX.get("worktree"))
            or _under_any(str(path), "", (_INSTALLED_COPY,), on_error=False))


_RUNNER_MODULE_SCRIPTS ={"runpy", "cprofile", "profile", "trace", "pdb", "doctest", "timeit"}


def _inserted_directories(program, cwd):
    """The directories a program puts on sys.path by a literal, resolved; one that cannot be is left out."""
    out = []
    for text in python_path_inserts(program):
        try:
            out.append(_resolve_against(text, cwd))
        except (OSError, ValueError):
            continue
    return out


def _imported_files(names, bases):
    """The files the named modules load from, found under each base directory in turn."""
    out = []
    for name in names:
        for base in bases:
            out.extend(module_files(name, base))
    return out


def operand_files(words, cwd, worktree=None, operands=None):
    """The (file, already read) pairs a runner segment runs that script_text does not read in full: its operand whatever it is
    called, the module after -m, the local modules a -c program imports, and the local modules each of
    those files imports one level down. The gate's own source is left out."""
    files, read = [], set()
    for operand in (runner_operands(words) if operands is None else operands):
        path = _script_path(operand, cwd)
        if path is not None:
            files.append(path)
            if path.suffix.lstrip(".").lower() in SCRIPT_SUFFIXES:
                # script_text reads any file the command names by a script suffix.
                read.add(path)
    module, program = _python_flags(words)
    if module:
        files.extend(module_files(module, cwd))
        if module.lower() in _RUNNER_MODULE_SCRIPTS:
            rest = words[[w for w in words].index(module) + 1:] if module in words else []
            target = next((w for w in rest if not w.startswith(("-", "<", ">", "|"))), "")
            path = _script_path(target, cwd) if target else None
            if path is not None:
                files.append(path)
            files.extend(module_files(target, cwd))
    if program:
        bases = [cwd] + _inserted_directories(program, cwd)
        files.extend(_imported_files(python_imports(program), bases))
    out = []
    for path in files:
        if path not in out and not _is_gate_module(path):
            out.append(path)
    for path in list(out):
        if path.suffix.lower() not in (".py", ".pyw", ".txt", "") or len(out) >= _MAX_OPERAND_FILES:
            continue
        body = read_text_file(path)
        if body is None:
            continue
        bases = [path.parent, cwd] + _inserted_directories(body, cwd)
        for nested in _imported_files(python_imports(body), bases):
            if nested not in out and not _is_gate_module(nested):
                out.append(nested)
    # A read helper is followed for what it imports, which is read, and is not read itself.
    return [(path, path in read) for path in out[:_MAX_OPERAND_FILES] if not is_read_helper(path)]


_FILE_PRINTERS = {"cat", "type", "get-content", "gc", "more", "head", "tail"}


def _printed_files(segment):
    """The operands of a cat, type, Get-Content, more, head or tail segment that can name a file."""
    parts = [_strip(t) for t in _tokens(segment)]
    head, index = segment_head(parts)
    if head not in _FILE_PRINTERS:
        return []
    return [word for word in parts[index + 1:]
            if word and not word.startswith("-") and not re.match(r"^\d*[<>]", word)
            and not word.isdigit()]


def _takes_its_script_from_elsewhere(words):
    """True for a runner handed no script, module or program: py, py -, python -X utf8 -,
    powershell -Command -. What it runs is a pipe or a substitution that comes with it."""
    rest = None
    for at, word in enumerate(words):
        if _program(word) in SCRIPT_RUNNERS:
            rest = words[at + 1:]
            break
    if rest is None:
        return False
    skip = False
    for word in rest:
        if skip:
            skip = False
            continue
        if word == "-":
            # The program is read from standard input, and whatever follows is its arguments.
            return True
        if word.lower() in _FLAG_WITH_VALUE:
            skip = True
            continue
        if not word.startswith("-"):
            return False
    return True


def _pipe_producers(ordered, index):
    """The segments joined to a runner by pipes, every stage before it, nearest first."""
    out, at = [], index
    while at > 0 and ordered[at].before == "|":
        at -= 1
        out.append(ordered[at])
    return out


def _names_through_a_variable(ref):
    """A script reference that holds a variable, a substitution or a backtick, which nothing
    here expands, so the file it names cannot be read."""
    return bool(re.search(r"[$`]|%[^%\s]+%", str(ref or "")))


WRITE_WORDS = re.compile(r">|\btee\b|\bcp\b|\bmv\b|\bcopy\b|Set-Content|Out-File|Copy-Item|"
                         r"Move-Item|Add-Content|\bprintf\b|\bln\b|\bshutil\b|\bcopyFile(?:Sync)?\b|"
                         r"\bcpSync\b|\bos\s*\.\s*(?:rename|replace)\b|\binstall\b|\brsync\b", re.I)


def _reference_is_relative(ref):
    """A script reference that no spelling of resolves as an absolute path."""
    return not any(is_absolute_text(candidate) for candidate in _script_candidates(ref))


def _script_candidates(raw):
    words = str(raw or "").split(" ")
    for start in range(min(len(words), SCRIPT_TRIM_WORDS + 1)):
        candidate = " ".join(words[start:]).strip().strip("&").strip()
        if candidate:
            yield candidate


def _resolve_quietly(text, cwd):
    try:
        return _resolve_against(text, cwd)
    except (OSError, ValueError):
        return None


_WRITE_LAST_OPERAND = {"cp", "mv", "copy", "move", "copy-item", "move-item", "cpi", "mi", "install",
                       "ln", "rsync", "xcopy", "robocopy", "ren", "rename", "rename-item"}
_WRITE_EVERY_OPERAND = {"tee", "touch", "truncate", "sed", "perl", "patch", "dd", "tar", "unzip", "7z",
                        "xz", "expand-archive", "mklink"}
_GIT_WRITING = {"checkout", "restore", "clean", "rm", "stash", "mv", "apply"}
_WRITE_PATH_PARAMETERS = ("-path", "-filepath", "-literalpath", "-destination", "-outfile")
_PS_WRITERS = {"set-content", "out-file", "add-content", "new-item", "sc", "ac", "ni", "clear-content"}


def _git_subcommand_word(words):
    """The git subcommand in the words after git, stepping over -C and -c and their values."""
    skip = False
    for word in words:
        if skip:
            skip = False
            continue
        if word in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
            skip = True
            continue
        if word and not word.startswith("-"):
            return word.lower()
    return ""


def writes_a_relative_target(command):
    """Whether a command writes a file named by a relative path: a redirect, tee, a copy or move
    destination, sed -i or perl -i, or a PowerShell writer. Heredoc bodies are not read."""
    text = visible_command(command)
    segments, separators = split_with_separators(text)
    env = {}
    for at, segment in enumerate(segments):
        if _writes_relative_in_segment(segment, env):
            return True
        before = separators[at - 1] if at else ""
        after = separators[at] if at < len(separators) else ""
        _record_assignments(segment, env, before in _OWN_PROCESS or after in _OWN_PROCESS)
    return False


# A segment on either side of one of these runs in a process of its own (a pipeline stage, a
# background job, a command substitution), so an assignment in it never reaches the shell.
_OWN_PROCESS = ("|", "&", "$(", "`")
_ASSIGNMENT_IN_TEXT = re.compile(
    r"""(?:^|[\s;&|(])(?:export\s+)?(?:\$env:|\$)?([A-Za-z_]\w*)[ \t]*=[ \t]*("[^"]*"|'[^']*'|[^\s;&|]+)""")
_ASSIGNMENTS_ONLY = re.compile(
    r"""^\s*(?:(?:export|declare|typeset|local|readonly)\s+(?:-[A-Za-z]+\s+)*)?"""
    r"""(?:(?:\$env:|\$)?[A-Za-z_]\w*[ \t]*=[ \t]*(?:"[^"]*"|'[^']*'|[^\s;&|]*)\s*)+$""")
_EXPANSION_ASSIGNS = re.compile(r"\$\{([A-Za-z_]\w*):?=")
_VARIABLE_READ = re.compile(r"\$(?:env:)?\{?[A-Za-z_]\w*\}?")
_BARE_WORD = re.compile(r"^([A-Za-z_]\w*)(?:\+?=|\[|$)")
_VARIABLE_ROOT = re.compile(r"^\$(?:env:)?\{?([A-Za-z_]\w*)\}?(?=[/\\]|$)")


def _record_assignments(segment, env, own_process=False):
    """What each variable a segment assigns now holds: True for an absolute literal, False for a
    relative literal or a value built by a substitution or another variable. A literal is recorded
    only when every word of the segment is an assignment, optionally led by export, declare,
    typeset, local or readonly, and the segment runs in the shell itself. A variable whose bare
    name turns up in any other position (a prefix assignment before a command, read, printf -v,
    mapfile, readarray, getopts, unset, a for loop, ${V:=x}, Set-Variable, a pipeline stage) is no
    longer known."""
    pure = bool(_ASSIGNMENTS_ONLY.match(segment))
    for name in _EXPANSION_ASSIGNS.findall(segment):
        env[name] = False
    if pure:
        for found in _ASSIGNMENT_IN_TEXT.finditer(segment):
            value = _strip(found.group(2))
            env[found.group(1)] = (not own_process and not any(ch in value for ch in "$`")
                                   and is_absolute_text(value))
        return
    names = set()
    for token in _tokens(_VARIABLE_READ.sub(" ", segment)):
        found = _BARE_WORD.match(_strip(token))
        if found:
            names.add(found.group(1))
    for name in list(env):
        if name in names:
            env[name] = False
    for found in _ASSIGNMENT_IN_TEXT.finditer(segment):
        env[found.group(1)] = False


def _writes_relative_in_segment(segment, env):
    """writes_a_relative_target for one segment. A target rooted in $VAR, ${VAR} or $env:VAR is
    absolute only when an earlier segment assigned that variable an absolute literal."""
    def absolute(text):
        word = _strip(text)
        rooted = _VARIABLE_ROOT.match(word)
        if rooted:
            return env.get(rooted.group(1), False)
        return is_absolute_text(word)

    if any(not absolute(t) for t in redirect_targets(segment)):
        return True
    if True:
        words = [_strip(t) for t in _tokens(segment)]
        head, index = segment_head(words)
        rest = words[index + 1:] if index >= 0 else []
        operands = [w for w in rest if w and not w.startswith("-") and not re.match(r"^\d*[<>]", w)]
        if head in _WRITE_LAST_OPERAND:
            if operands and not absolute(operands[-1]):
                return True
        elif head in ("sed", "perl"):
            in_place = any(w == "--in-place" or w.startswith("--in-place=") or
                           (re.fullmatch(r"-[A-Za-z]*i[^\s]*", w) and not w.startswith("--"))
                           for w in rest)
            # The program text is not a file: the word after -e, -f or --expression, or the first
            # operand when none is given.
            files = list(operands)
            scripted = [rest[at + 1] for at, w in enumerate(rest[:-1]) if w in ("-e", "-f", "--expression", "--file")]
            if scripted:
                files = [o for o in files if o not in scripted]
            elif files:
                files = files[1:]
            if in_place and any(not absolute(o) for o in files):
                return True
        elif head in _WRITE_EVERY_OPERAND - {"sed", "perl"}:
            if any(not absolute(o) for o in operands):
                return True
        elif head == "git":
            sub = _git_subcommand_word(rest)
            after = rest[rest.index(sub) + 1:] if sub in rest else []
            if sub in ("checkout", "stash") and "--" in after:
                # Only what follows -- is a path: git checkout -b name and git checkout branch name a
                # branch, not a file.
                after = after[after.index("--") + 1:]
            elif sub in ("checkout", "stash"):
                after = []
            if sub in _GIT_WRITING and any(
                    not absolute(w) for w in after if w and not w.startswith("-")):
                return True
        elif head in _PS_WRITERS:
            named = [rest[at + 1] for at, w in enumerate(rest[:-1]) if w.lower() in _WRITE_PATH_PARAMETERS]
            if any(not absolute(n) for n in (named or operands[:1])):
                return True
    return False


_INLINE_COPY = re.compile(
    r"""\b(?:copy2?|copyfile|copyfileobj|move|rename|replace|copyFile(?:Sync)?|cpSync|renameSync)\s*\(\s*"""
    r"""[rbfuRBFU]{0,2}(['"])([^'"]+)\1\s*,\s*[rbfuRBFU]{0,2}(['"])([^'"]+)\3""")
_COPY_HEADS = ("cp", "mv", "copy", "move", "copy-item", "move-item", "robocopy", "ln", "install", "rsync")


def _inline_copies(raw, cwd):
    """(source, destination) for each copy, move or rename an inline program names by two literal
    paths, both resolved against cwd."""
    out = []
    for found in _INLINE_COPY.finditer(str(raw or "")):
        source, dest = _resolve_quietly(found.group(2), cwd), _resolve_quietly(found.group(4), cwd)
        if source is not None and dest is not None:
            out.append((source, dest))
    return out


def _written_paths(command, cwd):
    """The files a command writes by redirect, tee, cp, mv, ln, copy, a PowerShell writer or an
    inline copy. A copy or move into a folder writes the folder's file of the source's name."""
    out = set()
    for target in redirect_targets(command):
        resolved = _resolve_quietly(target, cwd)
        if resolved is not None:
            out.add(resolved)
    for _source, dest in _inline_copies(command, cwd):
        out.add(dest)
    for segment in split_segments(command):
        words = [_strip(t) for t in _tokens(segment)]
        head, index = segment_head(words)
        if head == "tee":
            operands, skip = [], False
            for w in words[index + 1:]:
                if skip:
                    skip = False
                    continue
                if re.match(r"^\d*[<>]+&?\d*$", w):
                    skip = not re.match(r"^\d*[<>]+&\d+$", w)
                    continue
                if w and not w.startswith("-") and not re.match(r"^\d*[<>]", w):
                    operands.append(w)
            for operand in operands:
                resolved = _resolve_quietly(operand, cwd)
                if resolved is not None:
                    out.add(resolved)
        elif head in _COPY_HEADS:
            operands = [w for w in words[index + 1:] if w and not w.startswith("-")
                        and not re.match(r"^\d*[<>]", w)]
            if operands:
                resolved = _resolve_quietly(operands[-1], cwd)
                if resolved is not None:
                    out.add(resolved)
                    try:
                        into_folder = resolved.is_dir() or operands[-1].endswith(("/", chr(92)))
                    except OSError:
                        into_folder = False
                    if into_folder:
                        for source in operands[:-1]:
                            out.add(resolved / Path(source.replace(chr(92), "/")).name)
        elif head in ("set-content", "out-file", "add-content"):
            for at, word in enumerate(words):
                if word.lower() in ("-path", "-filepath", "-literalpath") and at + 1 < len(words):
                    resolved = _resolve_quietly(words[at + 1], cwd)
                    if resolved is not None:
                        out.add(resolved)
    return out


LONE_AMPERSAND = re.compile(r"(?<![&>])&(?![&>])")


def _script_path_at(raw, cwd):
    """(file, the spelling of it that resolved) for a script reference, or (None, '')."""
    words = str(raw or "").split(" ")
    for start in range(min(len(words), SCRIPT_TRIM_WORDS + 1)):
        candidate = " ".join(words[start:]).strip().strip("&").strip()
        if not candidate:
            continue
        try:
            resolved = _resolve_against(candidate, cwd)
            if resolved.is_file():
                return resolved, candidate
        except (OSError, ValueError):
            continue
    return None, ""


def _classify_across_an_ampersand(ordered, index, cwd):
    """The class of a script whose own path holds a & that cut its segment, or None.

    The runner segment is joined with up to SPLIT_PATH_SEGMENTS segments after it, using the
    separators the command had. A path counts only when it is a real file whose name holds a
    &, starts inside the runner segment and runs past its end, and only references that start
    inside the runner segment are read, so a path in another segment is never classed by its
    file body.
    """
    runner = ordered[index].text
    end = len(runner)
    stretched = runner
    for width in range(1, SPLIT_PATH_SEGMENTS + 1):
        at = index + width
        # A path cut at its own & is joined to the next segment by a lone &, and a chain of
        # && or ; between commands never is, so only that separator extends the stretch.
        if at >= len(ordered) or ordered[at].before != "&":
            break
        stretched += ordered[at].before + ordered[at].text
        located, crossing, seen = [], False, 0
        for raw in script_references(stretched):
            path, candidate = _script_path_at(raw, cwd)
            if path is None:
                continue
            start = stretched.find(candidate, max(0, stretched.find(raw, 0)))
            if start < 0 or start >= end:
                continue
            located.append(path)
            if "&" in str(path) and start + len(candidate) > end:
                crossing = True
        if not crossing:
            continue
        chunks, unreadable = [], False
        for path in located:
            if is_gate_source(path, _CTX.get("worktree")):
                continue
            text = read_text_file(path)
            if text is None:
                unreadable = True
            else:
                chunks.append(text)
        return _classify_script_body("\n".join(chunks), unreadable)
    return None


def _unc_to_drive(path_text):
    """An administrative share or an extended-length path rewritten as a drive path.

    A path under \\\\localhost\\C$ and one under \\\\?\\C: are the same file as the plain
    drive path, and both were measured reaching the marker store past a check that
    compared against the drive spelling only.
    """
    text = str(path_text or "")
    match = UNC_DRIVE.match(text)
    if match:
        return "%s:\\%s" % (match.group(1), text[match.end():])
    return text


# Where a url or another machine's share resolves to: a local path no protected root holds.
REMOTE_TARGET = Path("C:/__remote_target__")
_LOCAL_UNC_HOSTS = ("?", ".", "localhost", "127.0.0.1")


def is_remote_text(text):
    """Whether a token is a url or a UNC path on another machine, which is never a local
    file and must never be handed to Path.resolve."""
    value = _strip(str(text or "")).strip()
    if "://" in value:
        return True
    found = re.match(r"^[\\/]{2}([^\\/]+)", value)
    if not found:
        return False
    host = found.group(1).lower()
    local = set(_LOCAL_UNC_HOSTS) | {str(os.environ.get("COMPUTERNAME") or "").lower()}
    return host not in local


# One decision resolves the same path many times, once per protected root per check, and a resolve
# costs about 20 ms on this machine, so the gate keeps the answers for the length of one decision.
# Nothing is kept outside begin_resolve_cache and end_resolve_cache, so a test that makes a link
# between two calls never sees a stale answer.
_RESOLVE_CACHE = None


def begin_resolve_cache():
    global _RESOLVE_CACHE
    _RESOLVE_CACHE = {}


def end_resolve_cache():
    global _RESOLVE_CACHE
    _RESOLVE_CACHE = None


def _remembered(key, compute):
    cache = _RESOLVE_CACHE
    if cache is None:
        return compute()
    if key in cache:
        hit = cache[key]
        if isinstance(hit, BaseException):
            raise hit
        return hit
    try:
        value = compute()
    except (OSError, ValueError) as exc:
        cache[key] = exc
        raise
    cache[key] = value
    return value


def _resolve_against(path_text, cwd):
    return _remembered(("path", str(path_text), str(cwd)),
                       lambda: _resolve_against_uncached(path_text, cwd))


def expand_home(path):
    """Path.expanduser, with a leading ~ answered by siteconfig.home().

    The home folder is asked of siteconfig so that the gate and its paths agree on one
    home: the installed root, the state store and the settings file are all worked out
    from that same answer. Outside a test it is Path.home(), which is what expanduser
    uses. A ~name for another user is still expanduser's to answer.
    """
    path = Path(path)
    parts = path.parts
    if parts and parts[0] == "~":
        return siteconfig.home().joinpath(*parts[1:])
    return path.expanduser()


def expand_home_text(text):
    """os.path.expanduser for a word that is not a Path yet, on the same rule as expand_home."""
    text = str(text)
    if text == "~" or text[:2] in ("~/", "~\\"):
        return str(siteconfig.home()) + text[1:]
    return os.path.expanduser(text)


def _resolve_against_uncached(path_text, cwd):
    """A path made absolute and resolved, with ~ and the UNC spellings normalised first.

    Expanding ~ is not decoration. Git Bash expands ~ for real, so `echo x >
    ~/.claude/settings.json` wrote the settings file that installs this gate while every
    check here compared a literal ~ against the home folder and found no match.
    run_record._norm already expanded it; this did not, and the two disagreeing is what
    left the hole.
    """
    if is_remote_text(path_text):
        # Nothing local, so nothing to resolve. Resolving a url went looking for the host as
        # a share, 22 seconds for dev.azure.com, against a 30 second budget.
        return REMOTE_TARGET
    try:
        candidate = expand_home(_unc_to_drive(path_text))
        if not candidate.is_absolute():
            candidate = expand_home(str(cwd or "")) / candidate
        return candidate.resolve()
    except RuntimeError as exc:
        # ~name for a user that does not exist raises this; it is a path that cannot be told.
        raise ValueError("a path with an unresolvable home: %s" % exc)


def _under_any(path_text, cwd, bases, on_error=True):
    """True when path_text, resolved against cwd, is any base itself or sits inside it.

    One helper for every protected root, the marker store, the tooling
    directory (which is more than one root once the installed copy counts
    too), and the settings file, rather than a separate hardcoded check per
    root that could drift out of sync with what actually needs protecting.
    An earlier version of the marker store check alone was defeated by a
    relative path that was never made absolute before the comparison; every
    caller of this helper gets that fix for free, and under_marker_store and
    is_settings_file keep their existing single-root behaviour by simply
    passing a one-element tuple.

    on_error says what an unresolvable path means. A target already established as a
    write fails closed, which is the default. A token merely being swept for a
    resemblance to a protected path fails open, because most of those tokens are
    ordinary arguments and denying every one that would not resolve is how the gate
    started refusing plain reads.
    """
    try:
        resolved = _resolve_against(path_text, cwd)
    except (OSError, ValueError):
        return on_error
    for base in bases:
        based = _remembered(("base", str(base)), base.resolve)
        if resolved == based or based in resolved.parents:
            return True
    return False


def under_marker_store(path_text, cwd):
    return _under_any(path_text, cwd, (MARKER_STORE,))


def names_marker_store(path_text, cwd):
    """under_marker_store for a token that has not been established as a write target."""
    return _under_any(path_text, cwd, (MARKER_STORE,), on_error=False)


# The pair of folder names the tooling is known by in any checkout: the tooling root's own
# name, lower case, and then work or desk. Both are None when no tooling root is recorded,
# and then only the exact roots are protected by path. Under a checkout root these are the
# main checkout's pair, and is_tooling_folder_name says which other names count.
TOOLING_SHAPE = (TOOLING_NAME.lower(), "work") if TOOLING_NAME else None
DESK_TOOLING_SHAPE = (TOOLING_NAME.lower(), "desk") if TOOLING_NAME else None


def is_tooling_folder_name(component):
    """Whether one lower-case path component names the folder that holds work and desk.

    That is the tooling root's own name. When the tooling root is a checkout root it is
    also any name that begins with it and a hyphen or a dot, which is how a worktree of
    that repository is named: <repo>-ab-123, <repo>-a-slug, <repo>.wt-x. A name that only
    starts with the same letters, <repo>notes, is somebody else's folder. Text alone, so
    nothing here asks the filesystem or git.
    """
    name = TOOLING_NAME.lower()
    if not name:
        return False
    if component == name:
        return True
    return TOOLING_IS_CHECKOUT and component.startswith((name + "-", name + "."))


# What is_linked_tooling_worktree found, by folder, for the life of the process. A hook is
# one process per call and a worktree does not change hands inside one.
_LINKED_WORKTREES = {}
# How much of a .git file is read. The one line it holds is a few dozen bytes.
_GIT_FILE_BYTES = 4096


@functools.lru_cache(maxsize=1)
def _tooling_worktrees_dir():
    """Where git keeps the linked worktrees of the tooling repository: .git\\worktrees under
    the tooling root, resolved, or None when that cannot be worked out."""
    if not TOOLING_SOURCE:
        return None
    try:
        return (Path(TOOLING_SOURCE) / ".git" / "worktrees").resolve()
    except (OSError, ValueError, RuntimeError):
        return None


def _folder_of(parts):
    """The folder a run of path parts names, as text. A bare drive is given its separator,
    since c: joined to a name is a path relative to wherever that drive stands."""
    parts = [str(part) for part in parts]
    if not parts:
        return ""
    head = parts[0] + os.sep if parts[0].endswith(":") else parts[0]
    return os.path.join(head, *parts[1:])


def is_linked_tooling_worktree(folder):
    """Whether a folder is a linked git worktree of the tooling repository, whatever its name.

    `git worktree add` can put a worktree anywhere under any name, and a name that is not
    the repository's says nothing. What does is the .git entry git leaves in a linked
    worktree: a file whose one line reads `gitdir: <main checkout>/.git/worktrees/<name>`.
    A folder whose .git file points inside the tooling root's own .git\\worktrees is a
    copy of the tooling. A .git that is a folder is a clone of its own and is not looked
    into; a file that cannot be read, or says anything else, is not a worktree of the
    tooling. This never raises, and it is asked only when the tooling root is a checkout
    root: one stat and one short read for a folder, remembered after that.
    """
    if not TOOLING_IS_CHECKOUT or not folder:
        return False
    key = os.path.normcase(str(folder))
    known = _LINKED_WORKTREES.get(key)
    if known is None:
        try:
            known = _points_into_the_tooling(Path(str(folder)))
        except Exception:
            known = False
        _LINKED_WORKTREES[key] = known
    return known


def _points_into_the_tooling(folder):
    marker = folder / ".git"
    if not marker.is_file():
        return False
    with open(marker, "rb") as handle:
        lines = handle.read(_GIT_FILE_BYTES).decode("utf-8", "replace").splitlines()
    first = lines[0].strip() if lines else ""
    if first[:7].lower() != "gitdir:":
        return False
    named = first[7:].strip()
    base = _tooling_worktrees_dir()
    if not named or base is None:
        return False
    target = Path(named)
    if not target.is_absolute():
        # Git can be told to write the path relative to the worktree it sits in.
        target = folder / target
    # Both resolved, so the short and the long spelling of one folder, either slash and
    # either case compare as the one path they are.
    return base in target.resolve().parents


def runs_through_tooling(parts, leaves=("work", "desk"), then=()):
    """Whether lower-case path parts run through a tooling folder, then one of leaves
    directly inside it, then the names in then.

    A tooling folder is one is_tooling_folder_name knows by its name. Under a checkout
    root it is also any folder that is a linked worktree of the tooling repository, which
    is asked of the folder itself and only for a path that has work or desk in it.
    """
    then = tuple(then)
    for i in range(len(parts) - 1):
        if parts[i + 1] not in leaves or tuple(parts[i + 2:i + 2 + len(then)]) != then:
            continue
        if is_tooling_folder_name(parts[i]):
            return True
        if TOOLING_IS_CHECKOUT and is_linked_tooling_worktree(_folder_of(parts[:i + 1])):
            return True
    return False


def _worktree_copy(worktree):
    """Where a run's own worktree holds its copy of the gate, or None when it holds none.

    Inside a larger repository the copy is the tooling root's folder under the worktree.
    When the tooling root is a checkout root, the copy is work directly under a worktree
    of that repository: one named for it, or one whose .git file says it is. A run on any
    other repository that happens to have a work folder gets no exemption for it.
    """
    if not TOOLING_NAME:
        return None
    if not TOOLING_IS_CHECKOUT:
        return Path(worktree) / TOOLING_NAME / "work"
    if (is_tooling_folder_name(Path(worktree).name.lower())
            or is_linked_tooling_worktree(worktree)):
        return Path(worktree) / "work"
    return None


def is_gate_source(path, worktree=None):
    """Whether a file is the gate's own code, which a script scan leaves unread.

    The gate's source and tests quote production hosts and mutation words as evidence, so
    reading them as a deploy asked for an approval to run the gate's own test file. The skip
    is for the configured tooling roots, the checkout and the installed copy, and for the
    tooling's work folder in the run's own worktree. It is not for any path that merely looks
    like that folder, which a run could build anywhere to hide a script.
    """
    if _under_any(str(path), "", TOOLING_ROOTS, on_error=False):
        return True
    copy = _worktree_copy(worktree) if worktree else None
    if copy is not None and _under_any(str(path), "", (copy,), on_error=False):
        # The run's own copy is exempt only while it is the committed one. A file the run
        # has edited, or created and not committed, is exactly what the scan is for.
        return _unchanged_in_git(worktree, path)
    return False


def _unchanged_in_git(worktree, path):
    """True when git says the file is tracked and has no change against HEAD."""
    try:
        # Both resolved, since one may arrive in its short 8.3 spelling and the other not, and
        # a relative path between two spellings of one folder points out of the repository.
        worktree = Path(worktree).resolve()
        relative = os.path.relpath(str(Path(path).resolve()), str(worktree))
        tracked = subprocess.run(["git", "-C", str(worktree), "ls-files", "--error-unmatch",
                                  "--", relative], capture_output=True, timeout=10)
        if tracked.returncode != 0:
            return False
        clean = subprocess.run(["git", "-C", str(worktree), "diff", "--quiet", "HEAD", "--",
                                relative], capture_output=True, timeout=10)
        return clean.returncode == 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _checkout_of(path):
    """(top folder, common git folder) of the git checkout a file sits in, both resolved, or None.

    Two worktrees of one repository share the common folder, which is how a worktree copy of a
    file is told from a copy in some other checkout.
    """
    folder = Path(path).parent
    try:
        done = subprocess.run(["git", "-C", str(folder), "rev-parse", "--show-toplevel",
                               "--git-common-dir"], capture_output=True, text=True, timeout=10)
        lines = [line.strip() for line in done.stdout.splitlines() if line.strip()]
        if done.returncode != 0 or len(lines) != 2:
            return None
        common = Path(lines[1])
        if not common.is_absolute():
            common = folder / common
        return Path(lines[0]).resolve(), common.resolve()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _bytes_of(path):
    """A file's bytes up to the script read cap and one more, or None when it cannot be read."""
    try:
        with Path(path).open("rb") as handle:
            return handle.read(SCRIPT_READ_BYTES + 1)
    except OSError:
        return None


def is_read_helper(path):
    """Whether a file is one of the site's read-only query helpers, which a script scan leaves unread.

    production.read_helpers lists them by absolute path. A file counts when it is one of them, or
    sits at the same place in another worktree of the same repository, and only while each listed
    helper of that repository is tracked and unchanged against HEAD and the checkout holding this
    file has a byte for byte copy of every one of them. All of them and not this one alone, because
    one helper loads another from beside it. A file of the same name anywhere else, or one a run has
    edited, is read like any other script. Every failure answers False, which reads the file.
    """
    if not READ_HELPERS:
        return False
    try:
        target = Path(path).resolve()
        listed = [Path(entry).resolve() for entry in READ_HELPERS if os.path.isabs(entry)]
    except (OSError, ValueError):
        return False
    if not any(os.path.normcase(helper.name) == os.path.normcase(target.name)
               for helper in listed) or not target.is_file():
        return False
    here = _checkout_of(target)
    if here is None:
        return False
    top, common = here
    try:
        relative = os.path.normcase(os.path.relpath(str(target), str(top)))
    except ValueError:
        return False
    matched = False
    for helper in listed:
        place = _checkout_of(helper)
        if place is None or os.path.normcase(str(place[1])) != os.path.normcase(str(common)):
            continue
        try:
            helper_relative = os.path.relpath(str(helper), str(place[0]))
        except ValueError:
            return False
        if not _unchanged_in_git(place[0], helper):
            return False
        original = _bytes_of(helper)
        if original is None or _bytes_of(top / helper_relative) != original:
            return False
        matched = matched or os.path.normcase(helper_relative) == relative
    return matched


def under_a_tests_folder(path):
    """Whether a file sits anywhere below a folder named tests."""
    try:
        parts = Path(path).resolve().parts[:-1]
    except (OSError, ValueError):
        return False
    return any(part.lower() == "tests" for part in parts)


def pytest_test_run(words, raw, command=""):
    """Whether a segment is a pytest run whose files under a tests folder are left unread.

    Test files and their fixtures quote production hosts beside EXEC and usp_ text as evidence,
    so reading them as a deploy made running a suite a production write. A pytest run, `py -m
    pytest` or `pytest` itself, is therefore classed by its own words for those files; a file it
    names outside a tests folder is still read, and so is the code a test file imports from outside
    one. A run that loads code no test path names, with -p, an @ argument file, --pyargs, -c,
    --rootdir, --confcutdir or -o in the segment, or the PYTEST_ADDOPTS and PYTEST_PLUGINS variables
    anywhere in the command, gets no exemption, and -p no:name, which only switches a plugin off,
    does not count. Any other runner executing a file under tests, `py tests/do_thing.py`, is
    read as before.
    """
    words = [str(word) for word in words]
    module, _program_text = _python_flags(words)
    head, _index = segment_head(words)
    if module != "pytest" and _program(head or "") != "pytest":
        return False
    for at, word in enumerate(words):
        if word.startswith("@") and len(word) > 1:
            return False
        if word == "-p" and (at + 1 >= len(words) or not words[at + 1].startswith("no:")):
            return False
        if word.startswith("-p") and len(word) > 2 and word[2] != "-" and not word.startswith("-pno:"):
            return False
    return not (_PYTEST_LOADS_UNNAMED.search(" " + str(raw or ""))
                or _PYTEST_ENVIRONMENT.search(str(raw or "") + " " + str(command or "")))


def under_tooling_dir(path_text, cwd):
    """True for the gate's own code, wherever the checkout holding it happens to be.

    The two absolute roots cover the main checkout and the installed copy, but a run
    now works in its own git worktree, which holds another complete copy of
    the tooling at a path nobody can enumerate in advance. So the resolved path is
    also matched on its shape: any path running through the tooling folder's name
    followed by work is this tooling, in whichever tree it sits. is_tooling_folder_name
    says which names those are.
    """
    if _under_any(path_text, cwd, TOOLING_ROOTS):
        return True
    try:
        parts = [p.lower() for p in _resolve_against(path_text, cwd).parts]
    except (OSError, ValueError):
        return True
    return runs_through_tooling(parts, ("work",))


SETTINGS_NAMES = ("settings.json", "settings.local.json")


def is_settings_file(path_text, cwd):
    """The user settings file, or any .claude/settings.json or settings.local.json, in the
    user profile, a repository or a worktree, since each of them can install a hook."""
    if _under_any(path_text, cwd, (SETTINGS_FILE,)):
        return True
    try:
        parts = [piece.lower() for piece in _resolve_against(path_text, cwd).parts]
    except (OSError, ValueError):
        return True
    return len(parts) >= 2 and parts[-2] == ".claude" and parts[-1] in SETTINGS_NAMES


STARTUP_HOME_NAMES = (".bashrc", ".bash_profile", ".bash_login", ".bash_logout", ".profile", ".zshrc",
                      ".zprofile", ".zshenv", ".zlogin")


def _home_folders():
    out = []
    for text in (str(siteconfig.home()), os.environ.get("HOME", "")):
        if text:
            try:
                out.append(Path(text).resolve())
            except (OSError, ValueError):
                continue
    return out


def is_startup_file(path_text, cwd):
    """A file the hook shells read as they start: ~/.bashrc, ~/.bash_profile, ~/.profile, ~/.zshrc and
    the like in the user's home, the Git Bash /etc/profile and /etc/profile.d folder, and every
    PowerShell profile (a *profile*.ps1 in a PowerShell or WindowsPowerShell folder, or $PROFILE)."""
    text = _strip(path_text)
    if re.search(r"\$profile\b", text, re.I):
        return True
    try:
        resolved = _resolve_against(text, cwd)
    except (OSError, ValueError):
        return True
    name = resolved.name.lower()
    parts = [piece.lower() for piece in resolved.parts]
    if name in STARTUP_HOME_NAMES and resolved.parent in _home_folders():
        return True
    if len(parts) >= 3 and parts[-3] == "etc" and parts[-2] == "profile.d":
        return True
    if len(parts) >= 2 and parts[-2] == "etc" and name in ("profile", "bash.bashrc"):
        return True
    if "profile.d" in parts[:-1] and "etc" in parts:
        return True
    return (fnmatch.fnmatchcase(name, "*profile*.ps1")
            and any(piece in ("powershell", "windowspowershell") for piece in parts[:-1]))


SITE_FILE_NAMES = ("sitecustomize.py", "usercustomize.py")
# Files that decide which interpreter a hook is started with: py.ini, which the launcher reads
# beside itself and under %LOCALAPPDATA%, and pyvenv.cfg, which a python.exe reads beside itself or
# one level above.
LAUNCHER_FILE_NAMES = ("py.ini", "pyvenv.cfg")
_PYTHON_REGISTRY = re.compile(
    r"^\s*(?:microsoft\.powershell\.core[\\/])?(?:registry::)?"
    r"(?:hkcu|hkey_current_user|hklm|hkey_local_machine):?[\\/]*software[\\/]+python", re.I)


def is_python_registry(text):
    """True for HKCU or HKLM Software\\Python, in the reg and the PowerShell drive spelling."""
    return bool(_PYTHON_REGISTRY.match(_strip(text)))


@functools.lru_cache(maxsize=1)
def _launcher_directories():
    """The folder the py launcher lives in, in the user profile and from the environment."""
    found = []
    for base in (os.environ.get("LOCALAPPDATA"), siteconfig.home() / "AppData" / "Local"):
        if base:
            path = Path(base) / "Programs" / "Python" / "Launcher"
            if path not in found:
                found.append(path)
    return tuple(found)


def launcher_directories():
    return _launcher_directories()



@functools.lru_cache(maxsize=1)
def _site_directories():
    """The directories Python loads packages, .pth files and sitecustomize from: the interpreter's
    purelib and platlib, every entry of site.getsitepackages(), and the user site."""
    import site
    import sysconfig
    found = []
    try:
        names = [sysconfig.get_paths().get(key) for key in ("purelib", "platlib")]
        names += list(site.getsitepackages())
        names.append(site.getusersitepackages())
    except Exception:
        names = []
    for name in names:
        if name:
            try:
                path = Path(name).resolve()
            except (OSError, ValueError, RuntimeError):
                continue
            if path not in found:
                found.append(path)
    return tuple(found)


def site_directories():
    """_site_directories, a function of its own so a test can stand in for the interpreter."""
    return _site_directories()


def is_site_file(path_text, cwd):
    """True for a file under a Python site directory, or any .pth, sitecustomize.py or
    usercustomize.py anywhere. Each of them loads inside every gate hook, which runs the
    interpreter with the site machinery on."""
    try:
        resolved = _resolve_against(path_text, cwd)
    except (OSError, ValueError):
        return True
    name = resolved.name.lower()
    if name.endswith(".pth") or name in SITE_FILE_NAMES or name in LAUNCHER_FILE_NAMES:
        return True
    return _under_any(path_text, cwd, site_directories() + launcher_directories())


def under_desk_tooling(path_text, cwd):
    """True for the desk's own code, the tooling root's desk folder in any checkout, which
    holds the wrappers the desk runs to bind and declare."""
    try:
        parts = [piece.lower() for piece in _resolve_against(path_text, cwd).parts]
    except (OSError, ValueError):
        return True
    return runs_through_tooling(parts, ("desk",))
