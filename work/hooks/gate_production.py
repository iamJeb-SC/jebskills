"""PreToolUse gate. Denies a production action unless a marker for this run, this class
and this session exists, and denies a push to a branch that carries a blocking branch
policy outright.

Everything here is scoped to the run that owns the tool call, which is the whole point of
this version. A run is matched by session id first, stale or not, and only then by the
call's working directory sitting inside a live run's own worktree, so a run for a Power BI
item cannot gate an action in another session. On 2026-09-02 the previous version,
which read one machine-wide record, shut down two unrelated sessions for about an hour and
stopped one of them committing the day's journal. A call that matches no run is Jon at the
keyboard and is allowed, the same as with no gate installed.

A record that cannot be read at all is the exception to that allowance, and it is checked
before anything else. A single unparseable file used to deny a production write and then
allow a push to master and a rewrite of the gate's own code in the same breath, because
those two branches returned before the corruption check was ever reached. Not knowing
whether a run owns the call denies everything until the file is fixed. A record that
parses but carries no work item is the same thing wearing a better disguise: it was
measured allowing a DELETE against a production host with a live build record, because
the marker lookup asked for a marker named after a work item that was None.

Three things are denied regardless of any run. A write into the marker store, whatever
syntax produced the path, because approvals must never be writable by the loop. A
Salesforce CLI write, because that credential is System Administrator with ModifyAllData
true and the read-only guarantee has to live here rather than in the profile. And a push
whose destination branch carries an enabled blocking policy, which has no approval word
either: the answer to that one is a pull request, not a typed word.

Two things are denied only while the calling session owns a live run: a write to the
gate's own code, in the repository checkout the installer recorded as install.tooling_root
or the installed copy under the user's .claude\\hooks\\work, and a write to the settings
file that installs the hooks. A run must not rewrite the rules it is judged by; Jon
editing them himself with nothing running is not what that rule is for.

A damaged site file denies everything. The hosts, the paths and the tooling root all come
from siteconfig, and a site file that is there and cannot be read says nothing about which
of them to protect, so the hook refuses the call and names the file rather than carrying
on as an install with no production. Only a file that was never installed means that.

What decides a shell command is the target of a write rather than the presence of a
redirection character. The previous version denied any command that mentioned a protected
path and contained a `>` anywhere, which meant an ordinary read that discarded stderr, as
in `wc -l work/*.py 2>/dev/null`, came back denied, and denied even with nothing
running. Two sessions hit that in one hour. So the redirect targets are extracted, null
sinks are excluded, the arguments of a destructive program are added, and the decision is
made on whether any of those resolve into a protected path. The reverse mistake is guarded
too: a program that only reads contributes no targets at all, so `sed -n '1,40p'` on the
gate's own code and `cp` out of it are both allowed, and only the destination of a copy
counts as written.

The marker store gets a second, wider rule. Any path resolving inside it, named anywhere
in a command by any syntax, is a write unless the program that names it only reads,
because no legitimate command writes there and every field of a marker filename is
readable from the run's own record. Five programs were measured forging an approval past
the target list alone, Tee-Object and dd and install and tar among them.

What this still does not stop is any interpreter. The check reads a tool name and a
command or a file path, so a one-line script that writes a protected path looks exactly
like one that only reads it. That gap is accepted rather than overlooked: the threat here
is a run doing something careless while unattended, not a run setting out to defeat its
own gate.
"""

import fnmatch
import glob
import json
import posixpath
import os
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))


import siteconfig  # noqa: E402

try:
    import action_class  # noqa: E402
    import run_record  # noqa: E402
    MARKER_DIR = siteconfig.state_root() / "markers"
    # What kind of tracker this install has. Branch policies belong to Azure DevOps, so the
    # push rule reads differently on an install with none.
    TRACKER_KIND = str(siteconfig.get("tracker.kind") or "none").strip().lower()
except siteconfig.SiteConfigError as _site_error:
    # Imported by anything else, the error is the importer's to see. Run as the hook it is
    # a refusal: an exception here would exit 1, which the harness reads as a hook that
    # failed and lets the call run with nothing protected.
    if __name__ != "__main__":
        raise
    print("Denied: " + siteconfig.repair_message(_site_error), file=sys.stderr)
    sys.exit(2)

WRITE_TOOLS = {"Write", "Edit", "NotebookEdit"}

DESTRUCTIVE_PROGRAMS = {"rm", "del", "erase", "rmdir", "rd", "remove-item", "ri",
                        "mv", "move", "move-item", "ren", "rename", "rename-item",
                        "cp", "copy", "copy-item", "set-content", "add-content",
                        "out-file", "tee", "truncate", "touch", "new-item",
                        # sed -i edits in place, and xcopy and robocopy overwrite,
                        # so all three write a protected path without a redirection
                        # character anywhere in the command. sed was measured getting
                        # a write to the gate's own code past this list.
                        "sed", "xcopy", "robocopy",
                        # The second wave, every one of them measured writing a forged
                        # approval into the marker store or overwriting the gate's own
                        # code. tee-object is PowerShell's spelling and stems to
                        # tee-object rather than tee, which is how it slipped past.
                        # tar, unzip, 7z and xz all unpack into a directory given by a
                        # flag, and attrib, takeown, icacls and chmod change a file so
                        # that something else can.
                        "tee-object", "dd", "install", "tar", "unzip", "7z", "xz",
                        "attrib", "takeown", "icacls", "chmod",
                        # links, patches and the PowerShell aliases of the writers above, each
                        # measured writing the live gate or a settings file past the list.
                        "ln", "patch", "mklink", "ni", "sc", "ac", "cpi", "mi", "rni",
                        "expand-archive", "rsync",
                        "clear-content", "set-itemproperty", "new-itemproperty",
                        # Download and decode tools write the file they are told to as surely as cp
                        # does, and curl can read a file:// url, so it is a plain copy. Measured
                        # overwriting the installed gate and the settings file on every tree.
                        "curl", "wget", "invoke-webrequest", "iwr", "invoke-restmethod", "irm",
                        "start-bitstransfer", "certutil", "bitsadmin",
                        # pip unpacks a package into --target, --prefix or --root, and reg writes
                        # the registry keys the Python launcher reads.
                        "pip", "pip3", "reg",
                        # aria2c -d and -o, gh release download -D and -O and a scp whose destination
                        # is local write what they download.
                        "aria2c", "gh", "scp"}

# A copy reads its source and writes its destination, so only the destination counts.
# Counting the source denied `cp work/policy.py <scratchpad>/out.txt`, which
# writes nothing protected at all, and that class of false deny is what makes a gate get
# switched off. xcopy and robocopy take the destination as their second positional
# argument; dd takes it as of=; the rest take it last.
DESTINATION_ONLY = {"cp", "copy", "copy-item", "cpi", "mv", "move", "move-item", "mi",
                    "install", "ln", "rsync"}
SECOND_POSITIONAL = {"xcopy", "robocopy"}
# mklink LINK TARGET creates the first path; its switches are written /J, /D and /H.
FIRST_POSITIONAL = {"mklink"}

# Flags whose value is a directory or a file being written into. Needed because the
# destination is not always positional: `python -m pip install --target <tooling>/work pkg`
# unpacks a package over the gate's own code and its last positional argument is the
# package name. Only consulted once a destructive program has already been found, so an
# ordinary -c or -d on a program that writes nothing never reaches it.
DIRECTORY_FLAGS = {"-c", "-d", "--target", "--directory", "--output", "--output-dir",
                   "--prefix", "--root", "--destination", "--dest", "--filepath",
                   "--path", "--outfile", "--extract-dir"}

# Programs that cannot write. A segment whose head is one of these contributes no
# targets and is exempt from the marker-store rule, because reading a run record is
# ordinary and denying it is the `wc -l work/*.py 2>/dev/null` failure that
# cost two sessions an hour. sed is here conditionally: it reads with -n and writes
# with -i, and only the second one counts.
READ_ONLY_PROGRAMS = {"cat", "type", "bat", "less", "more", "head", "tail", "wc",
                      "nl", "od", "xxd", "strings", "grep", "egrep", "fgrep", "rg",
                      "findstr", "select-string", "sls", "get-content", "gc",
                      "ls", "dir", "get-childitem", "gci", "stat", "file", "du",
                      "tree", "diff", "cmp", "md5sum", "sha1sum", "sha256sum",
                      "get-filehash", "test-path", "resolve-path", "get-item",
                      "jq", "basename", "dirname", "realpath", "readlink", "pwd",
                      "which", "where", "sed"}

# git is one program that both reads and writes, so the subcommand decides. checkout and
# clean are the realistic accident rather than the attack: a run tidying its own tree
# with `git checkout -- <tooling>/work` or `git clean -fd` wipes uncommitted changes to
# the gate, and both were measured doing exactly that.
GIT_WRITE_SUBCOMMANDS = {"checkout", "restore", "clean", "rm", "stash", "mv", "apply"}
# The other way round for a path inside the state folder: only these subcommands read, and
# any other git subcommand that names the store is a write, whatever it is called.
GIT_READ_SUBCOMMANDS = {"log", "diff", "show", "status", "blame", "grep", "rev-parse",
                        "ls-files", "cat-file"}

SED_IN_PLACE = ("-i", "--in-place")


def _clean_target(text):
    """One token reduced to the path it names.

    A trailing bracket or backtick is left behind by a command substitution, since
    `echo $(rm policy.py)` puts the closing bracket on the last token, and a path
    carrying one compares equal to nothing.
    """
    return action_class._strip(str(text or "")).rstrip("`)").strip()


def _glued_value(text):
    """The value glued to a flag or a key with : or =, or an empty string.

    PowerShell writes `-Path:C:\\...` as readily as `-Path C:\\...` and dd writes
    `of=C:\\...`, and a token starting with a dash used to be discarded whole, which
    left `Remove-Item -Path:<policy.py> -Force` with no targets at all. A drive letter
    is not a separator, so C:\\ is never split on its own colon.
    """
    value = str(text or "")
    cut = min((value.index(ch) for ch in ":=" if ch in value), default=-1)
    if cut < 1:
        return ""
    if len(value[:cut]) == 1 and value[:cut].isalpha():
        return ""
    return _clean_target(value[cut + 1:])


def _arguments(tokens):
    """The tokens of a command that name something, flags dropped, glued values kept."""
    out = []
    for token in tokens:
        text = _clean_target(token)
        if not text or text in ("--", "-"):
            continue
        if text.startswith("-"):
            glued = _glued_value(text)
            if glued:
                out.append(glued)
            continue
        out.append(text)
    return out


def _flatten(tokens, depth=0):
    """Tokens, with the quoted payload a wrapper hands a shell opened up as well.

    `powershell -Command "rm <path>"` and `bash -c "rm <path>"` both hide the whole
    command inside one quoted token, and a scan that only compared tokens found no
    destructive program in either. The quoted text is added alongside the token rather
    than replacing it, so nothing that was already visible is lost, and the recursion
    stops at two levels because nothing legitimate nests deeper than that.
    """
    out = []
    for token in tokens:
        out.append(token)
        inner = action_class._strip(token)
        # A space is the tell. shlex only ever hands back a token carrying one when it
        # was quoted, and the quotes may already have been stripped by the caller, so
        # comparing against the original spelling missed `powershell -Command "rm x"`
        # entirely.
        if depth < 2 and " " in inner and len(inner) < 2000:
            out.extend(_flatten(action_class._tokens(inner), depth + 1))
    return out


def _sed_writes(tokens):
    return any(action_class._strip(t).split("=", 1)[0] in SED_IN_PLACE for t in tokens)


GIT_VALUE_FLAGS = ("-c", "--git-dir", "--work-tree", "--namespace")


def _git_subcommand(tokens):
    """The git subcommand, stepping over the global options that take a value.

    `git -C <dir> checkout` named the directory as its subcommand and read as a plain
    read, so a checkout or a stash pop aimed at the state folder through -C, --git-dir,
    --work-tree, -c or --namespace passed as harmless. The value after one of those flags,
    written with a space, is skipped; the = form is a single token that starts with a dash
    and is skipped already.
    """
    skip = False
    for token in tokens[1:]:
        text = _clean_target(token)
        if skip:
            skip = False
            continue
        if text.lower() in GIT_VALUE_FLAGS:
            skip = True
            continue
        if text and not text.startswith("-"):
            return text.lower()
    return ""


def _find_writes(tokens):
    return any(_clean_target(t).lower().startswith(("-delete", "-exec")) for t in tokens)


def _reads_only(head, tokens):
    """Whether a segment's head program can write at all.

    Three programs answer conditionally. sed reads with -n and writes with -i. find
    lists until it is given -delete or -exec. git is half of each, and the subcommand is
    what decides, so `git diff --` and `git log --` on the gate's own code stay ordinary
    reads while `git checkout --` on it does not.
    """
    if head == "sed":
        return not _sed_writes(tokens)
    if head == "find":
        return not _find_writes(tokens)
    if head == "git":
        return _git_subcommand(tokens) in GIT_READ_SUBCOMMANDS
    return head in READ_ONLY_PROGRAMS


def _directory_flag_values(tokens):
    out = []
    for index, token in enumerate(tokens):
        text = _clean_target(token)
        if text.lower() in DIRECTORY_FLAGS and index + 1 < len(tokens):
            out.append(_clean_target(tokens[index + 1]))
    return out


DOWNLOAD_PROGRAMS = {"curl", "wget", "invoke-webrequest", "iwr", "invoke-restmethod", "irm",
                     "start-bitstransfer", "certutil", "bitsadmin"}
_TARGET_DIRECTORY_PROGRAMS = {"cp", "mv", "install", "ln"}
_PIP_TARGET_FLAGS = ("--target", "-t", "--prefix", "--root")
_REGISTRY_ROOTS = r"(?:hkcu|hkey_current_user|hklm|hkey_local_machine)"
PYTHON_REGISTRY_TARGET = "HKCU" + chr(92) + "Software" + chr(92) + "Python"


def _flag_values(words, exact, glued=(), cluster_end=""):
    """The values a command gives the named flags: the next word, a glued =value, a glued short
    value such as -Otarget, and a short cluster that ends in the flag letter such as -sSLo."""
    out = []
    for at, word in enumerate(words):
        nxt = words[at + 1] if at + 1 < len(words) else ""
        low = word.lower()
        if word in exact or low in exact:
            if nxt:
                out.append(nxt)
            continue
        for prefix in glued:
            if low.startswith(prefix + "=") or low.startswith(prefix + ":"):
                out.append(word[len(prefix) + 1:])
        if cluster_end and re.fullmatch(r"-[A-Za-z]+", word) and word[-1] == cluster_end and nxt:
            out.append(nxt)
    return out


def _download_targets(program, rest):
    """The file a download or decode tool writes: curl -o, wget -O, -OutFile, -Destination, and the
    last positional of certutil and bitsadmin."""
    words = [_clean_target(t) for t in rest]
    lowered = [w.lower() for w in words]
    positional = [w for w in words if w and not w.startswith(("-", "/"))]
    if program == "curl":
        out = _flag_values(words, ("--output", "-o"), glued=("--output",), cluster_end="o")
        out += [w[2:] for w in words if w.startswith("-o") and len(w) > 2 and not w.startswith("--")]
        return out
    if program == "wget":
        out = _flag_values(words, ("-O", "--output-document", "-P", "--directory-prefix"),
                           glued=("--output-document", "--directory-prefix"))
        out += [w[2:] for w in words if w.startswith(("-O", "-P")) and len(w) > 2
                and not w.startswith("--")]
        return out
    if program in ("certutil",):
        return positional[-1:] if len(positional) >= 2 else []
    if program == "bitsadmin":
        return positional[-1:] if len(positional) >= 3 else []
    out = _flag_values(lowered, ("-outfile", "-destination"), glued=("-outfile", "-destination"))
    return [_clean_target(v) for v in out]


def _aria2c_targets(rest):
    words = [_clean_target(t) for t in rest]
    out = _flag_values(words, ("-d", "--dir", "-o", "--out"), glued=("--dir", "--out"))
    out += [w[2:] for w in words if w.startswith(("-d", "-o")) and len(w) > 2 and not w.startswith("--")]
    return out


def _gh_targets(rest):
    """gh release download writes into -D/--dir and to -O/--output; no other gh command writes a
    local file by a flag."""
    words = [_clean_target(t) for t in rest]
    lowered = [w.lower() for w in words]
    if "release" not in lowered or "download" not in lowered:
        return []
    return _flag_values(words, ("-D", "--dir", "-O", "--output"), glued=("--dir", "--output"))


_SCP_VALUE_FLAGS = ("-P", "-i", "-o", "-F", "-c", "-l", "-S", "-J", "-D")


def _scp_targets(rest):
    """The last operand of a scp when it is a local path: a word that is not host:path, where a
    one letter drive is not a host."""
    words = [_clean_target(t) for t in rest]
    operands, skip = [], False
    for word in words:
        if skip:
            skip = False
            continue
        if word in _SCP_VALUE_FLAGS:
            skip = True
            continue
        if word and not word.startswith("-"):
            operands.append(word)
    if len(operands) < 2:
        return []
    last = operands[-1]
    if re.match(r"^[^/\\:]{2,}:", last) or last.lower().startswith("scp://"):
        return []
    return [last]


def _target_directory(rest):
    """The directory a cp, mv, install or ln is told to write into with -t or --target-directory,
    which is the destination and not the last positional word."""
    words = [_clean_target(t) for t in rest]
    for at, word in enumerate(words):
        nxt = words[at + 1] if at + 1 < len(words) else ""
        if word in ("--target-directory",) and nxt:
            return nxt
        if word.startswith("--target-directory="):
            return word.split("=", 1)[1]
        if re.fullmatch(r"-[A-Za-z]*t", word) and nxt:
            return nxt
        if word.startswith("-t") and len(word) > 2 and not word.startswith("--"):
            return word[2:]
    return ""


def _pip_targets(rest):
    words = [_clean_target(t) for t in rest]
    return _flag_values(words, _PIP_TARGET_FLAGS, glued=("--target", "--prefix", "--root"))


def _reg_targets(rest):
    """The registry key or file a reg command writes. reg import, restore and load take their keys
    from a file the gate cannot read, so each counts as a write to the Python key."""
    words = [_clean_target(t) for t in rest]
    positional = [w for w in words if w and not w.startswith("/")]
    if not positional:
        return []
    verb = positional[0].lower()
    if verb in ("add", "delete"):
        return positional[1:2]
    if verb == "copy":
        return positional[2:3]
    if verb in ("import", "restore", "load"):
        return [PYTHON_REGISTRY_TARGET]
    if verb in ("export", "save"):
        return positional[-1:]
    return []


def _targets_for(program, rest):
    """The paths one destructive program actually writes, out of what follows it."""
    if program in DOWNLOAD_PROGRAMS:
        return _download_targets(program, rest) + _directory_flag_values(rest)
    if program == "aria2c":
        return _aria2c_targets(rest)
    if program == "gh":
        return _gh_targets(rest)
    if program == "scp":
        return _scp_targets(rest)
    if program in ("pip", "pip3"):
        return _pip_targets(rest)
    if program == "reg":
        return _reg_targets(rest)
    if program in _TARGET_DIRECTORY_PROGRAMS:
        directory = _target_directory(rest)
        if directory:
            return [directory] + _directory_flag_values(rest)
    if program == "dd":
        return [_clean_target(t.split("=", 1)[1]) for t in rest
                if action_class._strip(t).lower().startswith("of=")]
    args = _arguments(rest)
    named = _directory_flag_values(rest)
    if program in FIRST_POSITIONAL:
        return [a for a in args if not re.fullmatch(r"/[A-Za-z]", a)][:1] + named
    if program in SECOND_POSITIONAL:
        return args[1:2] + named
    if program in DESTINATION_ONLY:
        return args[-1:] + named
    return args + named


_DOTNET_FILE = re.compile(r"\[(?:System\.)?IO\.(?:File|Directory)\]\s*::\s*(\w+)\s*\(([^)]*)\)", re.I)
_DOTNET_WRITES = ("writealltext", "writeallbytes", "writealllines", "appendalltext",
                  "appendalllines", "appendtext", "copy", "move", "delete", "replace", "create",
                  "createtext", "createdirectory", "setattributes", "open", "openwrite")


def _dotnet_targets(segment):
    """The paths a [IO.File]:: or [IO.Directory]:: call writes, read out of the call's quoted
    arguments. Copy and Move count their destination only."""
    out = []
    for method, body in _DOTNET_FILE.findall(str(segment or "")):
        if method.lower() not in _DOTNET_WRITES:
            continue
        args = [a.strip() for a in re.findall(r"""['"]([^'"]+)['"]""", body)]
        if method.lower() in ("copy", "move"):
            args = args[1:2]
        out.extend(args)
    return out


def _perl_in_place(tokens):
    """Whether a perl command edits in place: -i, -i.bak or a cluster such as -pi or -pie."""
    for token in tokens:
        text = action_class._strip(token)
        if re.fullmatch(r"-[A-Za-z]*i[^\s]*", text) and not text.startswith("--"):
            return True
    return False


_TREE_REWRITES = ("apply", "stash", "checkout", "switch", "restore", "reset", "pull", "merge",
                  "rebase", "cherry-pick", "am", "revert", "read-tree", "clean")
_RESET_HARD = ("--hard", "--merge", "--keep")
_NEW_BRANCH_FLAGS = ("-b", "-B", "-c", "-C", "--orphan")
_READING_APPLY = ("--check", "--stat", "--numstat", "--summary")


def _git_rewrites_a_tree(tokens):
    """Whether a git command rewrites the files of the tree it runs in: apply, stash, checkout of
    a revision or paths, switch, restore, reset --hard, pull, merge, rebase, cherry-pick, am,
    revert and read-tree. A checkout that only makes a branch from HEAD, apply --check and
    stash list or show do not."""
    subcommand = _git_subcommand(tokens)
    if subcommand not in _TREE_REWRITES:
        return False
    words = [_clean_target(t) for t in tokens]
    lowered = [w.lower() for w in words]
    try:
        after = words[lowered.index(subcommand) + 1:]
    except ValueError:
        after = []
    flags = [w for w in after if w.startswith("-")]
    if subcommand == "reset":
        return any(f in _RESET_HARD for f in flags)
    if subcommand == "apply":
        return not any(f in _READING_APPLY for f in flags)
    if subcommand == "stash":
        verb = next((w for w in after if not w.startswith("-")), "push")
        return verb.lower() not in ("list", "show")
    if subcommand == "clean":
        return not any(f in ("-n", "--dry-run") or (f.startswith("-") and not f.startswith("--") and "n" in f)
                       for f in flags)
    if subcommand in ("checkout", "switch"):
        if any(f in ("-f", "--force", "--discard-changes", "-m", "--merge") for f in flags):
            return True
        positional, skip = [], False
        for word in after:
            if skip:
                skip = False
                continue
            if word in _NEW_BRANCH_FLAGS:
                skip = True
                continue
            if not word.startswith("-"):
                positional.append(word)
        return bool(positional)
    return True


def _git_trees(tokens, cwd, extra=()):
    """The working trees a git command acts on: -C and --work-tree and --git-dir applied in
    order, else the working directory and any directory a literal cd named."""
    words = [_clean_target(t) for t in tokens]
    here, named, at = str(cwd or ""), [], 1
    while at < len(words):
        word = words[at]
        value = words[at + 1] if at + 1 < len(words) else ""
        if word == "-C":
            here = str(Path(here) / value)
            at += 2
            continue
        if word.startswith("--work-tree="):
            named.append(word.split("=", 1)[1])
        elif word == "--work-tree":
            named.append(value)
        elif word.startswith("--git-dir="):
            named.append(str(Path(word.split("=", 1)[1]).parent))
        elif word == "--git-dir":
            named.append(str(Path(value).parent))
        at += 1
    if named:
        return named
    seen = [here] + ([] if here != str(cwd or "") else list(extra))
    return seen


def _tree_holding_tooling(tree, cwd):
    """The tooling root a working tree holds or sits inside, as a path, or None."""
    try:
        base = action_class._resolve_against(tree, cwd)
    except (OSError, ValueError):
        return str(action_class.TOOLING_ROOTS[0])
    for root in action_class.TOOLING_ROOTS:
        try:
            real = Path(root).resolve()
        except (OSError, ValueError):
            return str(root)
        if real == base or base in real.parents or real in base.parents:
            return str(root)
    return None


_CLONE_VALUE_FLAGS = ("--depth", "-b", "--branch", "-o", "--origin", "--reference", "--separate-git-dir",
                      "-c", "--config", "--template", "-j", "--jobs", "--filter", "--server-option",
                      "-u", "--upload-pack", "--shallow-since", "--shallow-exclude", "--bundle-uri",
                      "--ref-format", "--revision", "--reference-if-able")
_WORKTREE_VALUE_FLAGS = ("-b", "-B", "--reason", "--orphan")


def _git_creates(tokens, subcommand, cwd, extra):
    """The directory git worktree add or git clone creates files in, as a path: the first
    positional of worktree add, the second positional of clone."""
    words = [_clean_target(t) for t in tokens]
    lowered = [w.lower() for w in words]
    try:
        after = words[lowered.index(subcommand) + 1:]
    except ValueError:
        return []
    values = _WORKTREE_VALUE_FLAGS if subcommand == "worktree" else _CLONE_VALUE_FLAGS
    positional, skip = [], False
    for word in after:
        if skip:
            skip = False
            continue
        if word in values:
            skip = True
            continue
        if word.startswith("-"):
            continue
        positional.append(word)
    if subcommand == "worktree":
        if not positional or positional[0].lower() != "add":
            return []
        positional = positional[1:2]
    else:
        positional = positional[1:2]
    if not positional:
        return []
    base = _git_trees(tokens, cwd, extra)[0]
    return [str(Path(base) / positional[0])]


def _desk_may_pull(tokens, tree, cwd):
    """Whether a desk's git pull is exempt from the tooling-tree rule. Jon exempted the desk's
    pull on 2026-10-29 so it can bring the main checkout up to date; a pull in a tree a live run
    owns stays a write to the tooling there."""
    if _git_subcommand(tokens) != "pull":
        return False
    try:
        base = str(action_class._resolve_against(tree, cwd))
    except (OSError, ValueError):
        return False
    for other in run_record.live_records():
        theirs = run_record.tree(other)
        if theirs and run_record.within(theirs, base):
            return False
    return True


def _git_targets(tokens, cwd="", extra=(), desk=False):
    """The paths a git subcommand writes, or nothing when it only reads. A command that rewrites
    the files of a tree holding a tooling root is a write to that root, except a desk's pull of
    a tree no live run owns."""
    found = []
    if _git_rewrites_a_tree(tokens):
        for tree in _git_trees(tokens, cwd, extra):
            held = _tree_holding_tooling(tree, cwd)
            if held and not (desk and _desk_may_pull(tokens, tree, cwd)):
                found.append(held)
    subcommand = _git_subcommand(tokens)
    if subcommand in ("worktree", "clone"):
        found.extend(_git_creates(tokens, subcommand, cwd, extra))
    if subcommand not in GIT_WRITE_SUBCOMMANDS:
        return found
    words = [_clean_target(t).lower() for t in tokens]
    try:
        start = words.index(subcommand) + 1
    except ValueError:
        start = 1
    return found + _arguments(tokens[start:])


_PROSE_PRONE = {"patch", "ln", "mklink", "ni", "sc", "ac", "cpi", "mi", "rni"}
_SHELL_FLAG = re.compile(r"^(?:-c|-command|/c|/k)$", re.I)


def _really_runs(program, head, raw):
    """Whether a word that is also prose is a command here: the head of the segment, or behind a
    shell or PowerShell that was handed it as a string with -c, -Command or /c."""
    if head == program:
        return True
    return head in ("powershell", "pwsh", "cmd", "bash", "sh", "zsh") and any(
        _SHELL_FLAG.match(action_class._strip(t)) for t in raw[:8])


def _segment_targets(segment, cwd="", extra=(), desk=False):
    """Every path one segment of a command could write.

    A destructive program is looked for at every position rather than only at the head,
    because `sudo rm`, `cmd /c del`, `timeout 5 rm`, `busybox rm` and `find -exec rm`
    all put it somewhere else, and every one of those was measured deleting the gate's
    own code. The extra false positives that costs are accepted; the ones that were
    genuinely in the way, a read through sed and the source side of a copy, are handled
    by _reads_only and _targets_for instead.
    """
    raw = [action_class._strip(t) for t in action_class._tokens(segment)]
    if not raw:
        return []
    head, _ = action_class.segment_head(raw)
    if _reads_only(head, raw):
        return []
    if head == "git":
        return _git_targets(raw, cwd, extra, desk)

    tokens = _flatten(raw)
    targets = _dotnet_targets(segment)
    for index, token in enumerate(tokens):
        program = action_class._program(token)
        if program == "perl" and _perl_in_place(tokens[index + 1:]):
            targets.extend(_targets_for("perl", tokens[index + 1:]))
        elif program in _PROSE_PRONE:
            # patch, ln, mklink and the two letter PowerShell aliases are also ordinary words in a
            # --note or --text argument, so they count only where the command itself runs them:
            # as its head, or inside the string a shell or PowerShell is handed with -c or -Command.
            if not _really_runs(program, head, raw):
                continue
            targets.extend(_targets_for(program, tokens[index + 1:]))
            if program == "patch":
                for tree in _patch_trees(tokens[index + 1:], cwd, extra):
                    held = _tree_holding_tooling(tree, cwd)
                    if held:
                        targets.append(held)
        elif program in DESTRUCTIVE_PROGRAMS:
            targets.extend(_targets_for(program, tokens[index + 1:]))
    # find carries its own destructive verb rather than calling one, so -delete is a
    # removal with no program name anywhere in the command, and -exec puts the program
    # after the paths it will be handed.
    if head == "find" and any(_clean_target(t).lower().startswith(("-delete", "-exec"))
                              for t in tokens):
        targets.extend(a for a in _arguments(tokens[1:])
                       if action_class.looks_like_path(a))
    return targets


strip_heredoc_bodies = action_class.visible_command


def _patch_trees(rest, cwd, extra=()):
    """The directories a patch command works in: -d or --directory, else where it stands."""
    words = [_clean_target(t) for t in rest]
    for at, word in enumerate(words):
        if word in ("-d", "--directory") and at + 1 < len(words):
            return [words[at + 1]]
        if word.startswith("--directory="):
            return [word.split("=", 1)[1]]
    return [str(cwd or "")] + list(extra)


_WORD_CHARS = r"[\w.\-/:*?\[\]~]"
_WORD_SPAN = re.compile(
    r"""(?<=%s)(["'])(%s*)\1|(["'])(%s*)\3(?=%s)""" % (_WORD_CHARS, _WORD_CHARS, _WORD_CHARS, _WORD_CHARS))


def _glue_quotes(segment):
    """A segment with each quoted span that holds only word characters, and sits against other
    characters, closed up: the shell reads "site"customize.py as one word, and a tokenizer that
    breaks at a quote reads it as two."""
    # $'...' and $"..." are the shell's ANSI-C and locale quotes: the dollar goes and the span is read.
    text = re.sub(r"\$(?=['\"])", "", str(segment or ""))
    previous = None
    while previous != text:
        previous = text
        text = _WORD_SPAN.sub(lambda m: m.group(2) if m.group(1) else m.group(4), text)
    return text


def write_targets(command, cwd="", desk=False):
    """Every path this command could plausibly write, overwrite or remove.

    Two sources, because a write happens either through a redirection or through a
    program whose job is to move, copy or delete. Redirection targets come from
    action_class.redirect_targets, which already drops a descriptor duplication such
    as 2>&1 and a null sink such as /dev/null or $null; a destructive program anywhere
    in any segment of a chained, piped, backgrounded or multi-line command contributes
    its own arguments, since `cd X && rm Y` writes just as much as a command that opens
    with rm, and so does an rm on the second line.

    Naming a protected path with neither of those present is a read, such as cat,
    grep, ls or a du that discards its errors, and nothing here flags it.
    """
    text = strip_heredoc_bodies(command)
    segments = action_class.split_segments(text)
    targets = list(action_class.redirect_targets(text))
    # A cd is not followed, but a git command or a patch with no directory of its own may act on
    # the one a literal cd names, so those are counted beside the working directory.
    cds = []
    for named in action_class.literal_cd_targets(text):
        try:
            cds.append(str(action_class._resolve_against(named, cwd)))
        except (OSError, ValueError):
            continue
    for segment in segments:
        targets.extend(_segment_targets(_glue_quotes(segment), cwd, cds, desk))

    # `echo <path> | xargs rm` puts the program in one segment and the path it will be
    # handed in another, so neither segment on its own names a write. When a pipeline
    # feeds xargs a destructive program, every path-shaped token in the whole command
    # is a candidate.
    programs = [action_class._program(t) for segment in segments
                for t in action_class._tokens(segment)]
    if "xargs" in programs and any(p in DESTRUCTIVE_PROGRAMS for p in programs):
        for segment in segments:
            targets.extend(a for a in _arguments(
                [action_class._strip(t) for t in action_class._tokens(segment)])
                if action_class.looks_like_path(a))
    folded = []
    for target in targets:
        folded.append(target)
        folded.extend(s for s in _spellings(target) if s != target)
    return folded


def marker_store_write(command, cwd):
    """True when a command names a path inside the marker store and could write it.

    Wider than the write-target list on purpose. Every field of a marker filename, the
    item, the class and the session, is readable from the run's own record with an
    allowed cat, so a run that can write that directory at all can grant itself any
    approval it likes, and five separate programs were measured doing it. No legitimate
    command writes there, so naming the path in any syntax at all is enough. Reading is
    the one exception, since `sed -n 1p` and `cat` on a run record are ordinary and
    denying them with no run in flight is the false deny that started all this.
    """
    for segment in action_class.split_segments(strip_heredoc_bodies(command)):
        raw = [action_class._strip(t) for t in action_class._tokens(segment)]
        if not raw:
            continue
        head, _ = action_class.segment_head(raw)
        if _reads_only(head, raw):
            continue
        for token in _flatten(raw):
            for candidate in _path_candidates(token):
                if action_class.names_marker_store(candidate, cwd):
                    return True
    return False


def _path_candidates(token):
    text = _clean_target(token)
    out = []
    if action_class.looks_like_path(text):
        out.append(text)
    glued = _glued_value(text)
    if glued and action_class.looks_like_path(glued):
        out.append(glued)
    # A drive path buried in a token, as in open('C:/...') or dir=C:\\..., which neither
    # shape above finds because the token does not start with it.
    for found in re.finditer(r"[A-Za-z]:[\\/][^\s\"'`)]*", text):
        if found.group(0) not in out:
            out.append(found.group(0))
    return out


def _spellings(target):
    """The other names the shell reads a target word as: with its quotes removed, and with the
    escapes removed as well, so a quoted or half-escaped spelling of settings.json is the file it
    names. A Windows drive path written with backslashes keeps them, since PowerShell and cmd read
    those as separators."""
    text = str(target or "")
    if not any(ch in text for ch in "'\"{" + chr(92)):
        return []
    out = []
    for word in _brace_alternatives(text):
        quoted = re.sub(r"'([^']*)'|\"([^\"]*)\"",
                        lambda m: m.group(1) if m.group(1) is not None else m.group(2),
                        re.sub(r"\$(?=['\"])", "", word))
        out.append(quoted)
        if not re.match(r"^(?:[A-Za-z]:" + re.escape(chr(92)) + "|" + re.escape(chr(92) * 2) + ")", quoted):
            out.append(re.sub(re.escape(chr(92)) + r"(?=[^\s])", "", quoted))
    return [s for s in dict.fromkeys(out) if s and s != text]


def _brace_alternatives(word):
    """The words a brace expansion makes of one, as in site{customize,x}.py, at most 32."""
    found = re.search(r"\{([^{}]*,[^{}]*)\}", word)
    if not found:
        return [word]
    out = []
    for alternative in found.group(1).split(","):
        out.extend(_brace_alternatives(word[:found.start()] + alternative + word[found.end():]))
        if len(out) >= 32:
            break
    return out[:32]


def _glob_components(word, cwd):
    """A path word as lower case components, made absolute against the working directory in text
    alone, since a glob cannot be resolved."""
    text = str(word or "").replace(chr(92), "/")
    if text.startswith("~"):
        text = action_class.expand_home_text(text).replace(chr(92), "/")
    found = re.match(r"^/([A-Za-z])(?:/|$)", text)
    if found:
        text = found.group(1).upper() + ":" + text[2:]
    if not re.match(r"^[A-Za-z]:/", text):
        text = str(cwd or "").replace(chr(92), "/") + "/" + text
    return [c.lower() for c in posixpath.normpath(text).split("/") if c]


def _comp_matches(pattern, name):
    return fnmatch.fnmatchcase(name, pattern)


def _glob_tokens(pattern):
    """A glob pattern as its tokens: *, ?, a bracketed class, or one literal character."""
    tokens, at = [], 0
    while at < len(pattern):
        char = pattern[at]
        if char == "[":
            close = pattern.find("]", at + 2 if pattern[at + 1:at + 2] in ("!", "]") else at + 1)
            if close > at:
                tokens.append(pattern[at:close + 1])
                at = close + 1
                continue
        tokens.append(char)
        at += 1
    return tokens


def _glob_reaches(pattern, start):
    """Whether some name the glob pattern matches begins with start.

    A worktree of the tooling repository is named for it and then anything, so the question
    a glob has to answer is whether it can get as far as the name and its hyphen or dot.
    What it wants after that does not matter, since any rest of a pattern matches something.
    """
    tokens = _glob_tokens(pattern)

    def with_empty_stars(states):
        out, pending = set(states), list(states)
        while pending:
            at = pending.pop()
            if at < len(tokens) and tokens[at] == "*" and at + 1 not in out:
                out.add(at + 1)
                pending.append(at + 1)
        return out

    states = with_empty_stars({0})
    for char in start:
        following = set()
        for at in states:
            if at >= len(tokens):
                continue
            token = tokens[at]
            if token == "*":
                following.add(at)
            elif token == "?" or token == char or (
                    len(token) > 1 and fnmatch.fnmatchcase(char, token)):
                following.add(at + 1)
        states = with_empty_stars(following)
        if not states:
            return False
    return True


def _could_be_tooling_folder(component):
    """Whether a path component, which may hold a glob, could name the folder that holds work
    and desk: the tooling root's own name, or under a checkout root a worktree named for it."""
    name = action_class.TOOLING_NAME.lower()
    if not name:
        return False
    if _comp_matches(component, name):
        return True
    if not action_class.TOOLING_IS_CHECKOUT:
        return False
    if not _has_glob(component):
        return action_class.is_tooling_folder_name(component)
    return any(_glob_reaches(component, name + mark) for mark in "-.")


def _glob_protected(word, cwd):
    """Why a word that holds a glob character could match a protected path, or an empty string:
    the pattern is compared component by component with the tooling roots, the desk root, the
    marker store, the site directories, the launcher folder and the settings files."""
    comps = _glob_components(word, cwd)
    if not comps:
        return ""

    def covers(root):
        base = _glob_components(str(root), "")
        return len(comps) >= len(base) and all(
            _comp_matches(q, d) for q, d in zip(comps, base))

    for root in action_class.TOOLING_ROOTS:
        if covers(root):
            return action_class.WORK_TOOLING_LABEL
        if covers(Path(root).parent / "desk"):
            return action_class.DESK_TOOLING_LABEL
    for at in range(len(comps) - 1):
        first, second = comps[at], comps[at + 1]
        for leaf, why in (("work", action_class.WORK_TOOLING_LABEL),
                          ("desk", action_class.DESK_TOOLING_LABEL)):
            if not _comp_matches(second, leaf):
                continue
            if _could_be_tooling_folder(first) and not (_has_glob(first) and _has_glob(second)):
                return why
            # A worktree of the tooling repository under a name of its own is known by what
            # its .git file says, which can be asked only of a folder spelled out in full.
            if (action_class.TOOLING_IS_CHECKOUT
                    and not any(_has_glob(piece) for piece in comps[:at + 1])
                    and action_class.is_linked_tooling_worktree(
                        action_class._folder_of(comps[:at + 1]))):
                return why
    last = comps[-1]
    parent = comps[-2] if len(comps) > 1 else ""
    # A settings file is named by any glob that matches it, however few literal characters the
    # glob keeps: s????????json is settings.json and so is ????????.json.
    if _comp_matches(last, "settings.json") or _comp_matches(last, "settings.local.json"):
        if _comp_matches(parent, ".claude"):
            return "a settings file that installs the gate"
        settings_parts = _glob_components(str(action_class.SETTINGS_FILE), "")
        if len(comps) == len(settings_parts) and all(_comp_matches(q, d) for q, d in zip(comps, settings_parts)):
            return "a settings file that installs the gate"
    literal = len(re.sub(r"[*?\[\]]", "", last))
    if literal >= 6:
        if any(_comp_matches(last, name) for name in action_class.SITE_FILE_NAMES
               + action_class.LAUNCHER_FILE_NAMES):
            return "a Python site directory, .pth or sitecustomize file, which loads inside every hook"
    for root in list(action_class.site_directories()) + list(action_class.launcher_directories()):
        if covers(root):
            return "a Python site directory, .pth or sitecustomize file, which loads inside every hook"
    if covers(action_class.MARKER_STORE):
        return "the marker store"
    return ""


def _has_glob(text):
    return any(ch in text for ch in "*?[")


def protected_target(target, cwd):
    """Why a path may be written by neither a run nor the desk, or an empty string. Each spelling
    of the word the shell reads it as is asked, and a word that holds a glob is matched against the
    protected paths with fnmatch."""
    for word in [str(target or "")] + _spellings(target):
        why = _protected_word(word, cwd)
        if why:
            return why
    return ""


def _protected_word(target, cwd):
    if action_class.is_python_registry(target):
        return "the Python registry keys the launcher reads"
    if action_class.is_startup_file(target, cwd):
        return "a shell start-up file that the hook shells read before every command"
    if _has_glob(target):
        why = _glob_protected(target, cwd)
        if why:
            return why
    if action_class.under_desk_tooling(target, cwd):
        return action_class.DESK_TOOLING_LABEL
    if action_class.under_tooling_dir(target, cwd):
        return action_class.WORK_TOOLING_LABEL
    if action_class.is_settings_file(target, cwd):
        return "a settings file that installs the gate"
    if action_class.is_site_file(target, cwd):
        return "a Python site directory, .pth or sitecustomize file, which loads inside every hook"
    return ""


def someone_elses_tree(target, cwd, rec, session=None):
    """The live run whose worktree this write lands in, when it is not this run's.

    Two runs in one repository are only isolated if each stays inside its own tree, and
    a rehearsal showed one run happily removing a file from the other's. A run reaching
    into another run's tree is either a glob that went too wide or a confusion about
    which tree it is in, and both are worth stopping. Jon writing there by hand is not
    a matched run and is not affected, the same allowance every other check here makes.
    A run owned by the calling session is not someone else's: one session can own two
    runs in two repositories, and its write into the second one's tree was refused.
    """
    if not rec:
        return None
    try:
        resolved = action_class._resolve_against(target, cwd)
    except (OSError, ValueError):
        return None
    mine = run_record.tree(rec)
    for other in run_record.live_records():
        if str(other.get("item")) == str(rec.get("item")):
            continue
        if session and other.get("session") == session:
            continue
        theirs = run_record.tree(other)
        if not theirs or run_record.same_path(theirs, mine):
            continue
        if run_record.within(theirs, resolved):
            return other
    return None


def marker_path(item, klass, session):
    # Three fields joined by a dash with nothing escaping a dash inside a field, so item
    # "94268-prod" with class "write-x" would name the same file as item "94268" with
    # class "prod-write-x". No pair of the eight real class names concatenates into
    # another and a real item is a work item number, so this is latent rather than live.
    return MARKER_DIR / ("%s-%s-%s.json" % (item, klass, session))


def has_marker(item, klass, session):
    """Whether an approval marker for this run, class and session is on disk.

    The body is read, not just the filename. run_record clears markers by the item each
    one names, so a marker whose body named a different item was granted here, survived
    the finish that should have cleared it, and was invisible to the check that asks
    whether a record holds an approval at all. A body that names nothing is answered
    for by its name, which is all a marker written before the bodies existed has.
    """
    path = marker_path(item, klass, session)
    if not path.exists():
        return False
    ok, marker = run_record._read_json(path)
    named = marker.get("item") if ok and isinstance(marker, dict) else None
    return named is None or str(named) == str(item)


def owning_run(payload):
    """The run this tool call belongs to, or an empty dict.

    Session first: an unfinished record whose session is the caller's owns the call
    wherever it stands, whether or not its heartbeat is stale or its pid is dead, since
    that is what a resumed session looks like and liveness decides only what the sweep
    does. When the session owns two such records, the one whose tree holds the working
    directory answers, and a directory in neither answers nothing. Only a call with no
    session match falls back to the working directory, and then only against a live
    run's own worktree, never the main checkout, which covers a builder subagent whose
    payload carries a session id of its own. A record in finished, or at done, paused or
    orphaned, owns nothing. Anything that matches none of this is not a run's business
    and is allowed through, apart from the exceptions decide makes.
    """
    return run_record.find_for(session=payload.get("session_id"),
                               cwd=payload.get("cwd") or "")


def _push_decision(command, rec, cwd=None):
    """Allow or deny a push, on the destination branch's measured policy.

    The old rule denied every push that did not name a non-default branch, which is
    why a finished record kept blocking the daily journal commit. The rule now is the
    real constraint: a branch that carries an enabled blocking policy needs a pull
    request, and a branch that carries none can be pushed by the run that owns the
    work. One repository's master carried four blocking policies when this was written
    and is refused here; two others' carried none and are not.

    This is the only authority on which branches are protected. The classifier used to
    decide that for itself against four hardcoded default names, so a push to
    release/2026, which policy.py had measured as carrying a blocking policy, never
    reached this function at all and went through unattended.

    protected_branches is measured by policy.py at run start and stored on the record,
    or written later by run_record.refresh_policy. None means it was never measured,
    which is not assumed open for the default branch, because az repos policy list
    returns an empty list for a repository that has five real policies and an
    unmeasured answer is indistinguishable from an unprotected one. It used to refuse
    every push, so a run whose policy read failed at start could not push its own
    feature branch or open a pull request for the rest of its life. Now an unmeasured
    record lets through only a branch carrying the run's own key, as ab/94268-x or
    US94268-AddThing, and refuses the default branch by name and everything else,
    release/2026 included, since a prefix-scoped policy is one reason a read fails.
    """
    destinations = action_class.push_destinations(command, cwd)
    if any(d is None for d in destinations):
        return 2, ("Denied: I cannot tell which branch this push lands on. Name the "
                   "destination branch explicitly, as in git push origin "
                   "ab/<item>-<slug>.")
    protected = rec.get("protected_branches")
    if TRACKER_KIND != "ado":
        return _push_without_a_tracker(destinations, rec, protected)
    if protected is None:
        default = _default_branch(rec)
        if not default:
            return 2, ("Denied: this run has not measured which branches carry a blocking "
                       "policy and I cannot tell its default branch either, so no push can "
                       "be allowed. Call run_record.refresh_policy(%s) once the policy read "
                       "works." % rec.get("item"))
        if default.lower() in destinations:
            return 2, ("Denied: this run has not measured which branches carry a blocking "
                       "policy, so a push to the default branch %s cannot be allowed. Call "
                       "run_record.refresh_policy(%s) once the policy read works, or push "
                       "the run's own branch and open a pull request."
                       % (default, rec.get("item")))
        # With no list, a policy scoped to a prefix such as release/* is as unknown as one on
        # master, so only a branch named for this run goes: one carrying its key whole.
        stray = [d for d in destinations if not _named_for_the_run(d, rec.get("item"))]
        if stray:
            return 2, ("Denied: this run has not measured which branches carry a blocking "
                       "policy, so it may push only a branch carrying its own key, %s, and "
                       "%s does not. Call run_record.refresh_policy(%s) once the policy read "
                       "works." % (rec.get("item"), ", ".join(stray), rec.get("item")))
        return 0, ""
    # A plain membership test is right here, but only because policy.py guarantees the
    # list holds exactly scoped branch names and nothing else: a prefix scope or a
    # repository-wide scope cannot be written as a branch name, so policy.py raises
    # PolicyUnknown rather than returning one, the run stores no list, and the branch
    # above refuses the push.
    hit = [d for d in destinations if d in {b.lower() for b in protected}]
    if hit:
        return 2, ("Denied: %s carries an enabled blocking branch policy, so nothing "
                   "lands on it by push. Open a pull request with the work item linked "
                   "and a squash merge, and stop there. There is no approval word for "
                   "this one." % ", ".join(hit))
    return 0, ""


def _push_without_a_tracker(destinations, rec, protected):
    """The push rule on an install with no tracker, where no branch policy exists to measure.

    The one rule left is the house one: a run does not push the repository's default
    branch. policy.protected_branches answers with that branch from the local repository,
    so a record that measured holds it and every other branch goes. A record that never
    measured is held to a branch named for the run, as it is with a tracker, and when the
    default branch cannot be told at all nothing goes. What differs from the tracker rule
    is only the words: nothing here tells anyone to wait for a policy read or to open a
    pull request against a tracker that is not there, and the way out, setting the remote
    head, is said in the denial.
    """
    item = rec.get("item")
    if protected is None:
        default = _default_branch(rec)
        if not default:
            return 2, ("Denied: this run does not know which branch is the repository's "
                       "default, which is the one branch it may not push, so no push can be "
                       "allowed. Set the remote head with git remote set-head origin -a and "
                       "then call run_record.refresh_policy(%s)." % item)
        if default.lower() in destinations:
            return 2, ("Denied: %s is the repository's default branch, and a run does not "
                       "push it. Push the run's own branch and merge it yourself. There is "
                       "no approval word for this one." % default)
        stray = [d for d in destinations if not _named_for_the_run(d, item)]
        if stray:
            return 2, ("Denied: this run has not recorded the repository's default branch, "
                       "so it may push only a branch carrying its own key, %s, and %s does "
                       "not. Call run_record.refresh_policy(%s) to record it, after git remote "
                       "set-head origin -a if the remote head is not set."
                       % (item, ", ".join(stray), item))
        return 0, ""
    hit = [d for d in destinations if d in {b.lower() for b in protected}]
    if hit:
        return 2, ("Denied: %s is the repository's default branch, or one this run recorded "
                   "as protected, and a run does not push it. Push the run's own branch and "
                   "merge it yourself. There is no approval word for this one."
                   % ", ".join(hit))
    return 0, ""


def _named_for_the_run(branch, item):
    """Whether a branch is named for the run: an optional ab/, US or tooling/ prefix, the
    run's key, and then nothing or a separator and the rest, as ab/94268-x,
    US94268-AddThing or tooling/hands-rows. Anchored at both ends, since a key anywhere in
    the name passed release/94268 and v94268, and a short slug such as rel passed
    release/2026."""
    key = str(item or "").strip()
    if not key or not branch:
        return False
    return bool(re.fullmatch(r"(?:ab/|us|tooling/)?%s(?:[-_./].*)?" % re.escape(key),
                             str(branch), re.I))


def _short_branch(name):
    """A branch name with a refs/heads/, refs/remotes/origin/ or origin/ prefix taken off."""
    return run_record.short_branch(name)


def _default_branch(rec):
    """The run's default branch, as start stored it, or as git answers for an older record.

    start writes the field from what the run measured, so it is read rather than asked
    for again. A record written before the gate read it may carry nothing there, and then
    git is asked once, through policy.default_branch, against the run's tree. None when
    neither can say.
    """
    stored = rec.get("default_branch")
    if isinstance(stored, str) and _short_branch(stored):
        return _short_branch(stored)
    try:
        import policy
        found = policy.default_branch(run_record.tree(rec))
    except Exception:
        return None
    return _short_branch(found) if isinstance(found, str) and _short_branch(found) else None


def _readers_note(lookups):
    """What the readers lookup found, for a denial, when one was computed."""
    parts = []
    for found in lookups or []:
        if not found.get("verdict"):
            continue
        names = ", ".join(found.get("names") or [])
        parts.append("%s.%s on %s: %s, %s reader(s)%s" % (
            found.get("schema"), found.get("object"), found.get("host"),
            found.get("verdict"), found.get("count", 0), " (%s)" % names if names else ""))
    return " Readers lookup: %s." % "; ".join(parts) if parts else ""


# What an interpreter segment, or a script it runs, may not name: the writers of the binding,
# the desk sessions and the declarations, and the files they write. Kept as a table of module
# and function names, which a test holds against the modules themselves, because the pattern
# drifted twice: it missed bind_by, record_desk_session and desk-sessions.json, and then the
# private writers and path helpers, which wrote all three files from a live run's scratchpad
# without naming anything it held. The desk's own wrappers in desk/threads.py are here too,
# since bind_key opts in to the live store itself. This stops an accidental write, not a
# determined one: getattr on a built string, a sitecustomize on a path the run chose, or a
# program the run compiles all name nothing here. The lifecycle calls a run makes, start, set_worktree, touch, refresh_policy,
# add_baseline, request_classes, set_phase, set_verdict, finish and release_hands, are
# documented in the skill and are not here, and neither is the variable the skill tells a
# run to set. The real fence is on the reader side, where a binding or a declaration written
# by a session that has an unfinished run record is ignored.
_STORE_WRITERS = {
    "run_record": ("bind_concern", "bind_by", "record_desk_session", "_write_at",
                   "_bindings_path", "_desk_sessions_path", "BINDINGS_NAME",
                   "DESK_SESSIONS_NAME"),
    "preprod_store": ("declare", "retract", "_write", "STORE_DIR", "FILE_NAME"),
    "desk/threads": ("bind_key", "declare_preproduction", "retract_preproduction"),
    "hooks/gate_prompt": ("_write_marker",),
}
_STORE_FILES = ("preproduction.json", "concern-bindings.json", "desk-sessions.json")
# declare and retract are ordinary words, so they count only as a call. A private name or a
# constant, such as _write or FILE_NAME, is just as ordinary in somebody else's script, so it
# counts only beside the name of the module that holds it. The rest are distinctive and are
# matched anywhere, as they always were.
_CALL_ONLY = ("declare", "retract")


def _qualified(name):
    return name.startswith("_") or name.isupper()


class _StoreFence:
    """Whether a text names a store writer or file, by the rules above.

    A class rather than one pattern because the qualified names need two searches over a
    script body that can run to half a megabyte, and an alternation of lazy spans between a
    module name and a function name is quadratic on a body full of one and not the other.
    """

    def __init__(self, skip=(), files=True):
        writers = {module: names for module, names in _STORE_WRITERS.items() if module not in skip}
        plain = [re.escape(name) for names in writers.values() for name in names
                 if name not in _CALL_ONLY and not _qualified(name)]
        self._anywhere = re.compile("|".join(
            plain + [r"\b(?:%s)\s*\(" % "|".join(_CALL_ONLY)]
            + ([re.escape(name) for name in _STORE_FILES] if files else [])), re.I)
        self._qualified = []
        for module, names in writers.items():
            names = [name for name in names if _qualified(name)]
            if names:
                self._qualified.append((module.rsplit("/", 1)[-1], names))

    def search(self, text):
        text = str(text or "")
        if self._anywhere.search(text):
            return True
        return any(self._names_qualified(text, module, names)
                   for module, names in self._qualified)

    @staticmethod
    def _names_qualified(text, module, names):
        """Whether a private name or constant is reached through its own module.

        Only the qualified forms count: module.name, alias.name for an alias the text
        binds to the module by import ... as, from ... import ... as or import_module,
        and from module import name or from module import *. Both words anywhere in a
        text denied a script that imported preprod_store and defined its own _write.
        """
        if module not in text:
            return False
        mod = re.escape(module)
        aliases = {module}
        for pattern in (r"\bimport\s+(?:[\w.]+\.)?%s\s+as\s+(\w+)" % mod,
                        r"\bfrom\s+[\w.]+\s+import\s+%s\s+as\s+(\w+)" % mod,
                        r"(\w+)\s*=\s*(?:importlib\s*\.\s*)?(?:import_module|__import__)"
                        r"\(\s*['\"](?:[\w.]+\.)?%s['\"]" % mod):
            aliases.update(found.group(1) for found in re.finditer(pattern, text))
        wanted = "|".join(re.escape(name) for name in names)
        for alias in aliases:
            if re.search(r"\b%s\s*\.\s*(?:%s)\b" % (re.escape(alias), wanted), text):
                return True
        for found in re.finditer(r"\bfrom\s+(?:[\w.]+\.)?%s\s+import\s+([^\n;]+)" % mod,
                                 text):
            imported = found.group(1)
            if "*" in imported:
                if re.search(r"\b(?:%s)\b" % wanted, text):
                    return True
            elif re.search(r"\b(?:%s)\b" % wanted, imported):
                return True
        return False


_STORE_INTERNALS = _StoreFence()
# The desk calls the wrappers in desk/threads.py, bind_key and the two preproduction calls, so they
# are not writers to it. Everything else is, run_record's included.
# The store file names are left out of the desk's reading: its memory notes and reports name
# desk-sessions.json in prose, and a write to one is still caught as a protected path argument.
_DESK_STORE_INTERNALS = _StoreFence(skip=("desk/threads",), files=False)
INTERPRETERS = {"py", "python", "python3", "pythonw", "powershell", "pwsh", "node", "perl",
                "ruby", "cmd", "pytest", "uv", "pipx", "poetry", "hatch", "ipython", "source"}
_STEP_OVER = {"sudo", "doas", "env", "time", "nohup", "timeout", "stdbuf", "nice", "ionice",
              "command", "exec", "winpty", "xargs", "npx"}


SYSTEM_DIRS = (r"C:\Windows", r"C:\Program Files", r"C:\Program Files (x86)")
EXECUTABLE_SUFFIXES = (".exe", ".com", ".bat", ".cmd")


def _under_system_dir(path_text):
    try:
        resolved = os.path.normcase(os.path.realpath(path_text))
    except OSError:
        return False
    for base in SYSTEM_DIRS:
        base = os.path.normcase(base)
        if resolved == base or resolved.startswith(base + os.sep):
            return True
    return False


def _foreign_executable(text):
    """Whether a program token is an executable this machine did not ship, or a claude.exe
    that is not the installed one.

    A run can build or copy a program anywhere and run it, and nothing here can read what it
    does, so one outside the system folders is treated like an interpreter: it may not carry
    the names of the store writers. claude.exe is the same case with a sharper edge, since a
    copy of it outside its install path is not a session. The installed one is not flagged
    here; a session it starts is fenced through the ancestor check.
    """
    name = os.path.basename(text.replace("\\", "/")).lower()
    pathful = ("/" in text) or ("\\" in text)
    if name in ("claude", "claude.exe"):
        located = text if pathful else shutil.which(name)
        return not (located and run_record._same_file(located, run_record._claude_image()))
    if not name.endswith(EXECUTABLE_SUFFIXES) or not pathful:
        return False
    if os.path.isabs(text):
        return not _under_system_dir(text)
    return True


def _interpreter_led(parts):
    """Whether a segment runs an interpreter, which is where a script can name an import.

    The first real program decides: env assignments, flags, numbers and the wrappers that
    stand in front are stepped over. sh and bash count with -c or -s, with a here-document
    handed to them, or with no script file to run, which means they read their program from
    a pipe. A program outside the system folders counts as well. A plain grep, git log or cat
    that merely mentions a store module is not running anything.
    """
    value_follows = False
    for index, token in enumerate(parts):
        text = action_class._strip(token)
        if value_follows:
            # env -C dir, env -u name and env -S string take a value the next word is not a program of.
            value_follows = False
            continue
        if text in ("-C", "-u", "-S", "--chdir", "--unset", "--split-string") and index:
            value_follows = True
            continue
        if not text or text.startswith("-") or text.isdigit():
            continue
        if re.match(r"^[A-Za-z_]\w*=", text):
            continue
        if text == ".":
            return True
        program = action_class._program(text)
        if program in INTERPRETERS:
            return True
        if program in ("sh", "bash"):
            # Always an interpreter: with -c, -s, a here-document or a pipe it reads its
            # program from what it is fed, and with a script file the file is read instead.
            return True
        if program in _STEP_OVER:
            continue
        return _foreign_executable(text)
    return False


def _script_argument(parts):
    """The script file an interpreter segment runs, or an empty string.

    python takes the first argument that is not a flag, and nothing when it is given -c or
    -m. powershell and pwsh take the value after -File. sh and bash take their first
    argument that is not a flag.
    """
    for index, token in enumerate(parts):
        program = action_class._program(action_class._strip(token))
        if action_class._strip(token) == "." or program == "source":
            rest = [action_class._strip(t) for t in parts[index + 1:]]
            return next((w for w in rest if w and not w.startswith(("-", "<", ">", "|"))), "")
        if program in ("uv", "pipx", "poetry", "hatch", "ipython"):
            rest = [action_class._strip(t) for t in parts[index + 1:]]
            if program != "ipython":
                if "run" not in rest:
                    return ""
                rest = rest[rest.index("run") + 1:]
            rest = [w for w in rest if w and not w.startswith(("-", "<", ">", "|"))]
            if rest and action_class._program(rest[0]) in ("py", "python", "python3", "pythonw"):
                return _script_argument(rest)
            return rest[0] if rest else ""
        if program in ("powershell", "pwsh"):
            for at, value in enumerate(parts[index + 1:], start=index + 1):
                if action_class._strip(value).lower() == "-file" and at + 1 < len(parts):
                    return action_class._strip(parts[at + 1])
            return ""
        if program in ("sh", "bash"):
            for value in parts[index + 1:]:
                text = action_class._strip(value)
                if text in ("-c", "-s") or "<<" in text:
                    return ""
                if text and not text.startswith(("-", "<", ">", "|", "2>")):
                    return text
            return ""
        if program in ("py", "python", "python3", "pythonw"):
            rest = parts[index + 1:]
            skip = False
            for value in rest:
                text = action_class._strip(value)
                if skip:
                    skip = False
                    continue
                if text in ("-c", "-m", "-"):
                    return ""
                if text in ("-W", "-X"):
                    skip = True
                    continue
                if re.fullmatch(r"-[A-Za-z]+", text):
                    # A cluster of short flags. -Im mod runs a module and -Ic a command,
                    # neither of them a script file; a W or X takes a value.
                    cluster = re.split(r"[WX]", text[1:], maxsplit=1)
                    if re.search(r"[cm]", cluster[0]):
                        return ""
                    skip = len(cluster) > 1 and not cluster[1]
                    continue
                if text.startswith(("-", "<", ">", "|")):
                    continue
                return text
            return ""
    return ""


_PYTHONS = ("py", "python", "python3", "pythonw")
_PYTHON_ENV = re.compile(r"(?:^|[\s;&|(])(?:\$env:)?PYTHON(?:PATH|STARTUP|HOME)\s*=", re.I)


def _module_argument(parts):
    """The module a python segment runs with -m, or an empty string."""
    for index, token in enumerate(parts):
        if action_class._program(action_class._strip(token)) == "pytest":
            return "pytest"
        if action_class._program(action_class._strip(token)) not in _PYTHONS:
            continue
        rest = [action_class._strip(t) for t in parts[index + 1:]]
        skip = False
        for at, text in enumerate(rest):
            if skip:
                skip = False
                continue
            if text.startswith("--"):
                continue
            if not text.startswith("-") or text == "-":
                return ""
            # A cluster of short flags, as python reads one: -Im mod and -Imod both run
            # mod, -c ends the options, and -W or -X take a value glued or next.
            cluster = text[1:]
            for place, flag in enumerate(cluster):
                if flag == "c":
                    return ""
                if flag == "m":
                    glued = cluster[place + 1:]
                    if glued:
                        return glued
                    return rest[at + 1] if at + 1 < len(rest) else ""
                if flag in "WX":
                    skip = not cluster[place + 1:]
                    break
        return ""
    return ""


# The two suites by the folder names they run through: the tooling root's own name, then
# work or desk, then tests. Empty when no tooling root is recorded. These are the main
# checkout's own; action_class.runs_through_tooling is what decides, and under a checkout
# root it takes a worktree named for the repository as well.
_TOOLING_SHAPES = tuple(shape for shape in (action_class.TOOLING_SHAPE,
                                            action_class.DESK_TOOLING_SHAPE) if shape)
_SUITE_SHAPES = tuple(shape + ("tests",) for shape in _TOOLING_SHAPES)


def _pytest_paths(parts):
    """The test paths a pytest segment names, in order, or None when it is not pytest."""
    words = [action_class._strip(t) for t in parts]
    lowered = [w.lower() for w in words]
    if "pytest" not in lowered:
        return None
    named, skip = [], False
    for word in words[lowered.index("pytest") + 1:]:
        if skip:
            skip = False
            continue
        # A redirect target and an option's value are not test paths: pytest writing its
        # output to a scratch file, or a --basetemp, used to be read as one.
        redirect = re.match(r"(?:\d*>>?|&>>?|<)(.*)$", word)
        if redirect:
            skip = not redirect.group(1)
            continue
        if word in _PYTEST_VALUE_OPTIONS:
            skip = True
            continue
        if word.startswith("-"):
            continue
        # A bare file name such as test_evil.py is a test path as much as one with a slash.
        if (not action_class.looks_like_path(word) and word != "tests"
                and not word.split("::")[0].lower().endswith(".py")):
            continue
        named.append(word)
    return named


def _only_the_test_suites(parts, cwd):
    """Whether a python -m pytest segment names test paths and every one of them lies in
    the tooling's work/tests or desk/tests folder, in whichever tree.

    Those are the suites the README tells anyone to run, a live run included. The work
    suite is the gate's own code, which a run cannot write; the desk suite is not fenced,
    which is a ceiling the README states. A test path anywhere else is code the run wrote, so
    it makes the answer no.
    """
    named = _pytest_paths(parts)
    if named is None:
        return False
    tooling = []
    for word in named:
        try:
            pieces = [piece.lower() for piece in action_class._resolve_against(
                word.split("::")[0], cwd).parts]
        except (OSError, ValueError):
            return False
        if action_class.runs_through_tooling(pieces):
            tooling.append(pieces)
        else:
            # A test file outside the two suites is code the run wrote, run from the tooling.
            return False
    # Only words inside a work or desk tooling tree count, and every one has to be a suite.
    if not tooling:
        return False
    return all(action_class.runs_through_tooling(pieces, then=("tests",)) for pieces in tooling)


_PYTEST_VALUE_OPTIONS = ("--basetemp", "--rootdir", "--confcutdir", "-c", "-o", "--junitxml",
                         "--junit-xml", "-p", "-k", "-m", "--deselect", "--ignore",
                         "--ignore-glob", "--log-file", "--cov", "--cov-report",
                         "--override-ini", "--durations", "--maxfail", "-W")

# Standard library and lint modules that only read the files they are handed, which a run
# checking its own tooling edits uses.
_READING_MODULES = ("py_compile", "compileall", "json.tool", "pyflakes")


# Ways to run code the scan never sees: runpy, an exec of a file's contents, and a command
# substitution that builds the program text at run time.
_LOADS_CODE = re.compile(r"\brunpy\b|\bexec\s*\(\s*open\s*\(")
# An escaped \$( or \` inside double quotes is a literal, as in a regex held in a -c
# program, so only an unescaped one counts.
_SUBSTITUTION = re.compile(r"(?<!\\)\$\(|(?<!\\)`")
_SHELLS = ("sh", "bash", "zsh", "dash")


def _module_file(module, cwd):
    """The file a module name resolves to under the working directory, or None.

    Only the working directory is looked in, which is where a run would leave a helper. A
    module that is not there, pytest or json.tool, is an installed one and is not read.
    """
    if not module or not cwd or not re.fullmatch(r"[A-Za-z_][\w.]*", module):
        return None
    base = Path(cwd).joinpath(*module.split("."))
    for candidate in (base.with_suffix(".py"), base / "__main__.py"):
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            return candidate
    return None


def _stdin_script(parts):
    """The file an interpreter segment is fed with a < redirect, glued or spaced, or ''.

    A null sink is no script, and neither is stdin when the segment runs -c or -m, since
    the program then comes from the command line and stdin is only its data.
    """
    if _program_text(parts) is not None or _module_argument(parts):
        return ""
    for index, token in enumerate(parts):
        text = action_class._strip(token)
        if text.startswith("<<"):
            continue
        fed = ""
        if text == "<" and index + 1 < len(parts):
            fed = action_class._strip(parts[index + 1])
        elif text.startswith("<") and len(text) > 1:
            fed = text[1:]
        if fed:
            return "" if fed.lower() in action_class.REDIRECT_SINKS else fed
    return ""


def _program_text(parts, raw=None):
    """The program a python or shell segment is handed with -c, or None when it has none.

    raw, the unstripped tokens, is passed when the caller needs the quoting: a value in
    single quotes is handed over as written, with no substitution inside it.
    """
    for index, token in enumerate(parts):
        program = action_class._program(action_class._strip(token))
        if program not in _PYTHONS + _SHELLS:
            continue
        skip = False
        for at in range(index + 1, len(parts)):
            text = action_class._strip(parts[at])
            if skip:
                skip = False
                continue
            if re.fullmatch(r"-[A-Za-z]*c", text) and at + 1 < len(parts):
                if raw is not None:
                    return raw[at + 1]
                return action_class._strip(parts[at + 1])
            if text in ("-W", "-X"):
                skip = True
                continue
            if not text.startswith("-"):
                return None
        return None
    return None


def _names_the_tooling(command, cwd):
    """Whether any path in a command lands in the work tooling, checkout or installed copy."""
    for token in action_class._tokens(command):
        for candidate in _path_candidates(token):
            try:
                if (action_class.under_tooling_dir(candidate, cwd)
                        or run_record.within(run_record.INSTALLED_ROOT, candidate)):
                    return True
            except (OSError, ValueError):
                return True
    return False


def _is_gate_hook_file(path):
    """Whether a file is gate_prompt.py or any file of the hooks, in the installed copy, in the
    hooks folder of every tooling root, or in the tooling's work/hooks folder of any checkout or
    worktree.

    Resolved through the real path, so a short 8.3 spelling or a link names the same file, and
    checked before any skip for the gate's own code: that code is exactly what cannot be run
    by a session whose approvals it writes. sweep_session.py finishes or orphans the record of
    whatever session a forged payload names, so every hook script counts, not only the prompt.
    """
    try:
        real = os.path.realpath(str(path))
        root = os.path.realpath(str(run_record.INSTALLED_ROOT))
        hooks = [os.path.realpath(str(Path(r) / "hooks")) for r in action_class.TOOLING_ROOTS]
    except (OSError, ValueError):
        return True
    if os.path.basename(real).lower() == "gate_prompt.py":
        return True
    real, root = os.path.normcase(real), os.path.normcase(root)
    if real == root or real.startswith(root + os.sep):
        return True
    for folder in hooks:
        folder = os.path.normcase(folder)
        if real == folder or real.startswith(folder + os.sep):
            return True
    return action_class.runs_through_tooling(real.split(os.sep), ("work",), ("hooks",))


def _read_for_writers(path, label, worktree, cwd=""):
    """Why a file an interpreter will run cannot be cleared, or an empty string."""
    if _is_gate_hook_file(path):
        return "%s is the gate's own hook code, which writes the approval markers" % label
    if action_class.is_gate_source(path, worktree):
        return ""
    body = action_class.read_text_file(path)
    if body is None:
        return "%s cannot be read, so it cannot be cleared" % label
    if _names_writers(body, body=True):
        return "%s names the store writers or the files they write" % label
    if _writes_a_protected_path(body, cwd):
        return "%s writes a protected path (the gate, a settings file or a site directory)" % label
    return ""


def _heredoc_bodies(command):
    """(opening line, body) for each here-document in a command.

    The body of a here-document is data to the checks that look for writes, and they skip
    it. But a body handed to an interpreter is a script, so the internals check reads it.
    """
    return [(opening, body) for opening, body, _first, _after in action_class.heredoc_blocks(command)]


_PIPE = re.compile(r"(?<!\|)\|(?!\|)")
_FILE_PRODUCERS = {"cat", "type", "get-content", "gc", "more", "head", "tail"}


def _pipe_pieces(line):
    """One line cut at its single pipes, with quoted spans held aside so a pipe inside a
    string does not cut it."""
    spans = []

    def stash(match):
        spans.append(match.group(0))
        return "\x00%d\x00" % (len(spans) - 1)

    held = action_class.QUOTED_SPAN.sub(stash, str(line or "").replace("\x00", ""))
    return [action_class.PLACEHOLDER.sub(lambda m: spans[int(m.group(1))], piece)
            for piece in _PIPE.split(held)]


def _produced_text(piece, cwd):
    """What a pipeline's producer hands on: its own words, and the file it prints. A piece may
    hold a chain before the pipe, as in cd x && cat f | py -, so every segment of it is read."""
    text = piece
    for segment in action_class.split_segments(piece):
        parts = [action_class._strip(t) for t in action_class._tokens(segment)]
        head = action_class._program(parts[0]) if parts else ""
        if head in _FILE_PRODUCERS:
            for arg in parts[1:]:
                if arg.startswith("-"):
                    continue
                path = action_class._script_path(arg, cwd)
                if path is not None:
                    body = action_class.read_text_file(path)
                    text += "\n" + (body if body is not None else "bind_key")  # unreadable: refuse
    return text


# What writes an approval or pause marker, or hands the typed words to a handler. It holds for
# a run, which must not grant itself, and for the desk, which holds no run and has to keep
# calling the binding and declaration wrappers in desk/threads.py: a marker the desk wrote
# itself would make the "granted" it sends a station mean something it must not.
_HOOK_MODULES = "sweep_session|gate_stop|notify_finished|usage_guard|gate_production"
_MARKER_NAMES = re.compile(
    r"gate_prompt|_write_marker|marker_path|MARKER_DIR|MARKER_STORE|\bmarkers[\\/]|[\\/]markers\b"
    r"|\b\d+-[a-z-]+-[\w-]+\.json\b"
    # Every other hook script is run by importing it as well, and sweep_session finishes or orphans
    # the record of whatever session a forged payload names.
    r"|\bhooks\s*\.\s*(?:%s)\b|\bfrom\s+hooks\s+import\s+[^\n;]*\b(?:%s)\b" % (_HOOK_MODULES, _HOOK_MODULES),
    re.I)
# The folder as a quoted path part. The bare word is ordinary prose and an ordinary dictionary
# key, so it counts only when something builds a path with it: it sits inside a join call, is
# set beside a / or a + or a backslash, or the text names the state folder, or builds with os.sep.
_MARKER_PART = re.compile(r"[\"']markers[\"']", re.I)
_PATH_BUILT = re.compile(
    r"(?:join|joinpath)\([^)]*[\"']markers[\"']|[/+\\]\s*[\"']markers[\"']"
    r"|[\"']markers[\"']\s*[/+\\]|os\.sep|\.claude|state[\\/]+work", re.I)


class _MarkerNames:
    """Whether a text names the marker writers or builds the markers folder's path."""

    @staticmethod
    def search(text):
        text = str(text or "")
        if _MARKER_NAMES.search(text):
            return True
        return bool(_MARKER_PART.search(text) and _PATH_BUILT.search(text))


_MARKER_INTERNALS = _MarkerNames()
_MARKER_BODY = _MARKER_INTERNALS


def _unresolved(script):
    """A script operand that still holds a variable after literal parsing."""
    text = str(script or "")
    return bool(re.search(r"[$`]", text) or re.search(r"%[^%\s]+%", text))


def _resolve_script(script, cwd):
    """A script operand as a file, reading Git Bash's /c/... as C:/..., or None.

    An operand that holds $, ${, %NAME% or a backtick is a variable nothing here expands, so it
    is unresolved and fails closed as a script that cannot be found.
    """
    script = str(script or "")
    if _unresolved(script):
        return None
    if re.match(r"^/[A-Za-z](/|$)", script):
        script = script[1].upper() + ":" + script[2:]
    return action_class._script_path(script, cwd)


def _clean_script(script):
    return str(script or "").replace("'", "").replace('"', "").strip()


def _script_files(script, cwd):
    """Every file a script operand can name: the one file, or all that a glob matches."""
    script = _clean_script(script)
    if not script or _unresolved(script):
        return []
    if any(ch in script for ch in "*?["):
        base = script if os.path.isabs(script) else os.path.join(cwd or "", script)
        return [Path(m) for m in sorted(glob.glob(base)) if os.path.isfile(m)]
    path = _resolve_script(script, cwd)
    return [path] if path is not None else []


def _dir_tests(word, cwd):
    """The python files under a directory a pytest segment names, capped."""
    try:
        base = action_class._resolve_against(word.split("::")[0], cwd)
        if not base.is_dir():
            return []
        return list(base.rglob("*.py"))[:200]
    except (OSError, ValueError):
        return []


def _names_the_hooks_folder(text, parts=()):
    """Whether a text or any of its words is the installed hooks folder or lies under it.

    Each word is also resolved through the real path, so a short 8.3 spelling of the folder
    is the folder.
    """
    try:
        root = os.path.normcase(os.path.realpath(str(run_record.INSTALLED_ROOT)))
    except (OSError, ValueError):
        return True
    flat = os.path.normcase(str(text or "").replace("/", os.sep).replace("'", "").replace('"', ""))
    if root in flat or "gate_prompt" in flat:
        return True
    for word in parts:
        word = _clean_script(word)
        if not word or word.startswith("-") or len(word) > 400:
            continue
        try:
            real = os.path.normcase(os.path.realpath(word))
        except (OSError, ValueError):
            continue
        if real == root or real.startswith(root + os.sep):
            return True
    return False


_COPY_VERBS = ("cp", "mv", "copy", "move", "copy-item", "move-item", "robocopy", "tar", "unzip",
               "install", "rsync", "xcopy", "expand-archive", "ln", "mklink")


_SINGLE_QUOTED = re.compile(r"""'([^'\n]{1,260})'""")
_DOUBLE_QUOTED = re.compile(r"""\"([^\"\n]{1,260})\"""")


def _inline_write_sources(command, wanted, cwd):
    """None when no inline program in the command writes the file wanted; otherwise the existing
    files that program names besides it, which is what it copies or reads into it. An inline program
    is a segment that holds a write call and names the file by a quoted literal."""
    found = None
    for segment in action_class.split_segments(strip_heredoc_bodies(command)):
        if not _WRITES_A_FILE.search(segment):
            continue
        named = []
        for literal in _SINGLE_QUOTED.findall(segment) + _DOUBLE_QUOTED.findall(segment):
            try:
                named.append((literal, action_class._resolve_against(literal, cwd)))
            except (OSError, ValueError):
                continue
        if not any(os.path.normcase(str(where)) == wanted for _text, where in named):
            continue
        found = found or []
        for _text, where in named:
            try:
                if os.path.normcase(str(where)) != wanted and where.is_file():
                    found.append(where)
            except OSError:
                found.append(where)
    return found


def _tree_change_reason(stripped, cwd):
    """Why a script the command runs cannot be cleared when a git command earlier on the line
    changes the working tree under it: a checkout of a revision or branch, stash pop or apply,
    reset or switch rewrites the file after it was read. A script named by a relative path is in
    the tree the command stands in, and one named by an absolute path is in it when it sits under
    a tree the git command acts on."""
    ordered = action_class.ordered_segments(stripped)
    trees, first = [], None
    for at, segment in enumerate(ordered):
        parts = [action_class._strip(t) for t in action_class._tokens(segment.raw)]
        if not parts or action_class.segment_head(parts)[0] != "git":
            continue
        if _git_rewrites_a_tree(parts) or _git_subcommand(parts) == "reset":
            trees.extend(_git_trees(parts, cwd))
            first = at if first is None else first
    if first is None:
        return ""
    for segment in ordered[first + 1:]:
        parts = [action_class._strip(t) for t in action_class._tokens(segment.raw)]
        if not parts or not _interpreter_led(parts):
            continue
        module = _module_argument(parts)
        operands = [_script_argument(parts), _stdin_script(parts)]
        if module == "pytest":
            operands += _pytest_paths(parts) or []
        for operand in operands:
            if not operand:
                continue
            inside = not action_class.is_absolute_text(operand)
            if not inside:
                try:
                    where = action_class._resolve_against(operand, cwd)
                    inside = any(Path(action_class._resolve_against(tree, cwd)) in where.parents
                                 for tree in trees)
                except (OSError, ValueError):
                    inside = True
            if inside:
                return ("a git command on the line changes the working tree before the script %s "
                        "is read, so what runs is not what was cleared" % operand)
    return ""


def _written_script_reason(command, path, cwd, names):
    """Why a script the same command writes cannot be cleared, or an empty string.

    What the file held before is not what will run. A copy, a move or an archive extracted
    over it brings in code the command does not show, so it is denied outright; a here-document,
    echo or printf is literal text in the command, which is scanned for the writers.
    """
    try:
        wanted = os.path.normcase(str(path))
        written = write_targets(command, cwd)
        targets = {os.path.normcase(str(action_class._resolve_against(t, cwd))) for t in written}
    except (OSError, ValueError):
        return "the command writes files it cannot be read for"
    if action_class.cd_unsure(command) and action_class.writes_a_relative_target(command):
        # A relative target resolves in a directory the gate does not follow, so it cannot be
        # told whether it is the script that runs.
        return ("the command holds a cd, which the gate does not follow, and writes a file by a "
                "relative path, so which script it rewrote cannot be told")
    sources = _inline_write_sources(command, wanted, cwd)
    if sources is not None:
        # An inline program copies, moves or writes the script, so what it came from is what runs.
        for source in sources:
            body = action_class.read_text_file(source)
            if body is None or names(body):
                return ("the command copies or writes a script from %s, which names the writers or "
                        "cannot be read" % Path(source).name)
        if names(command):
            return "the command writes a script with text that names the writers"
    if wanted not in targets:
        return ""
    for segment in action_class.split_segments(strip_heredoc_bodies(command)):
        words = [action_class._strip(t) for t in action_class._tokens(segment)]
        head, at = action_class.segment_head(words)
        if head in _COPY_VERBS:
            return "the command copies, moves or extracts a file over a script it then runs"
        try:
            here = {os.path.normcase(str(action_class._resolve_against(t, cwd)))
                    for t in write_targets(segment, cwd)}
        except (OSError, ValueError):
            here = set()
        if wanted not in here:
            continue
        # Literal text is what the scan can read: echo, printf, a here-document through cat
        # and tee. Any other writer brings content the command does not show.
        operands, skip = [], False
        for w in words[at + 1:]:
            if skip:
                skip = False
                continue
            if re.match(r"^\d*[<>]+$", w) or w == "&>":
                skip = True
                continue
            if not w or w == "-" or w.startswith(("-", ">", "<", "&")) or re.match(r"^\d*[<>]", w):
                continue
            operands.append(w)
        if head in ("echo", "printf", "true", ":", "tee"):
            continue
        if head == "cat" and not operands:
            continue
        return ("the command writes a script with %s, which brings in content the gate "
                "cannot read" % (head or "a program"))
    if names(command):
        return "the command writes a script with text that names the writers"
    return ""


_PYTEST_FAIL_CLOSED = re.compile(
    r"(?:^|\s)(?:--pyargs|--rootdir|--confcutdir|-c)(?:[=\s]|$)|PYTEST_ADDOPTS|PYTEST_PLUGINS", re.I)


def _pytest_opens_code(parts, raw):
    """Why a pytest command loads code it names no file for, or an empty string."""
    words = [action_class._strip(t) for t in parts]
    for at, word in enumerate(words):
        if word.startswith("@") and len(word) > 1:
            return "an argument file hands pytest its arguments"
        if word == "-p" and at + 1 < len(words) and not words[at + 1].startswith("no:"):
            return "a pytest plugin is named with -p"
        if word.startswith("-p") and len(word) > 2 and not word.startswith("-pno:") and word[2] != "-":
            return "a pytest plugin is named with -p"
    if _PYTEST_FAIL_CLOSED.search(" " + str(raw or "")):
        return "pytest is given --pyargs, -c, --rootdir, --confcutdir or PYTEST_ADDOPTS"
    return ""


def _module_write_reason(command, module, cwd, names):
    """Why a module the same command writes cannot be cleared, or an empty string. The file need
    not exist yet: cp evil n.py && py -m n has no n.py to read."""
    if not command or not module or not re.fullmatch(r"[A-Za-z_][\w.]*", module):
        return ""
    base = Path(cwd or ".").joinpath(*module.split("."))
    for candidate in (base.with_suffix(".py"), base / "__main__.py"):
        try:
            where = action_class._resolve_against(str(candidate), cwd)
        except (OSError, ValueError):
            return "the command writes files it cannot be read for"
        reason = _written_script_reason(command, where, cwd, names)
        if reason:
            return reason
    return ""


def _test_files_reason(parts, cwd, module, names, worktree, check_gate=True, command=None):
    """Why the test files a pytest or unittest segment names cannot be cleared, or ''.

    Every named file and every python file under a named directory is read, and so is each
    conftest.py from there up to the drive, since pytest loads those without being asked. With no
    path named pytest collects the working directory, so its conftest chain is read. When the
    command text is given, a test file or conftest.py the same command writes is read as the text
    that writes it, whether or not it exists yet.
    """
    if module == "pytest":
        named = _pytest_paths(parts) or []
    else:
        words = [action_class._strip(t) for t in parts]
        named = [w for w in words[words.index("unittest") + 1:]
                 if w and not w.startswith("-")] if "unittest" in words else []
    seen = set()
    for word in named or ["."]:
        base = word.split("::")[0]
        # With no path named only the conftest chain is read; the test files pytest would collect
        # from the working directory were never read, and still are not.
        files = (_script_files(base, cwd) or _dir_tests(word, cwd)) if named else []
        folders = []
        if command and named:
            try:
                target = action_class._resolve_against(base, cwd)
            except (OSError, ValueError):
                return "a test path cannot be resolved"
            reason = _written_script_reason(command, target, cwd, names)
            if reason:
                return reason
        for path in files:
            if path in seen:
                continue
            seen.add(path)
            if _is_gate_hook_file(path):
                return "a test file is the gate's own hook code"
            if action_class.is_gate_source(path, worktree):
                continue
            body = action_class.read_text_file(path)
            if body is None or names(body):
                return "the test file %s names the writers or cannot be read" % path
            folders.append(path.parent)
        try:
            start = action_class._resolve_against(base, cwd)
            start = start if start.is_dir() else start.parent
        except (OSError, ValueError):
            continue
        for level, folder in enumerate([start, *start.parents]):
            if level > 8:
                break
            conf = folder / "conftest.py"
            if command:
                reason = _written_script_reason(command, conf, cwd, names)
                if reason:
                    return reason
            try:
                if conf.is_file() and conf not in seen:
                    seen.add(conf)
                    if action_class.is_gate_source(conf, worktree):
                        continue
                    body = action_class.read_text_file(conf)
                    if body is None or names(body):
                        return "the conftest.py at %s names the writers or cannot be read" % conf
            except OSError:
                return "a conftest.py cannot be read"
    return ""


_INTERPRETER_WORD = re.compile(
    r"(?:^|[\s\"'/\\=])(?:py|python3?|pythonw|node|powershell|pwsh|perl|ruby|bash|sh|zsh|uv|uvx|"
    r"pipx|poetry|hatch|ipython|pytest|cmd)(?:\.exe)?(?=$|[\s\"';&|])", re.I)
_NESTING_WRAPPERS = ("xargs", "parallel", "wsl", "uvx", "start", "cmd", "bash", "sh", "zsh",
                     "powershell", "pwsh", "eval")


def _wrapper_reason(parts, raw):
    """Why a wrapper that hands a script on to an interpreter cannot be read, or ''.

    xargs, parallel, wsl, uvx, start, cmd /c, bash -c and powershell -Command take a program
    and its script as operands the gate cannot tell apart, so a segment that puts an
    interpreter behind one of them fails closed, naming the wrapper. uvx runs a tool by name,
    which is code, so it always does.
    """
    words = [action_class._strip(t) for t in parts]
    first = ""
    for word in words:
        if not word or word.startswith("-") or re.match(r"^[A-Za-z_]\w*=", word):
            continue
        first = action_class._program(word)
        break
    if first not in _NESTING_WRAPPERS:
        return ""
    tail = " ".join(words[1:])
    if first == "uvx":
        return "uvx runs a tool by name, which is a program the gate cannot read"
    nested_flag = first in ("bash", "sh", "zsh", "powershell", "pwsh", "cmd")
    if nested_flag and not re.search(r"(?:^|\s)(?:-c|-command|/c|/k)(?=\s|$)", tail, re.I):
        return ""
    if _INTERPRETER_WORD.search(tail):
        return ("%s hands an interpreter its script as an operand the gate cannot tell apart, "
                "so it cannot be cleared" % first)
    return ""


def _unknown_directory_reason(parts, module, cd_held):
    """Why a relative script cannot be resolved in a command that holds a cd, or ''.

    Nothing follows a cd, so a script, stdin script, -m module or pytest path named by a relative
    path has no directory the gate can tell. Scripts are named by absolute path."""
    if not cd_held:
        return ""
    for operand in (_script_argument(parts), _stdin_script(parts)):
        if operand and not action_class.is_absolute_text(operand):
            return ("the command holds a cd, which the gate does not follow, and the script %s is "
                    "named by a relative path, so which file it is cannot be told; name the "
                    "script by its absolute path" % operand)
    for operand, label in _runner_operands(parts, module):
        if label == "script" and not action_class.is_absolute_text(operand):
            return ("the command holds a cd, which the gate does not follow, and python -m %s "
                    "runs %s, named by a relative path" % (module, operand))
    if module and module not in _READING_MODULES and module not in ("pytest", "unittest"):
        return "the command holds a cd, which the gate does not follow, and runs python -m %s" % module
    if module == "pytest":
        for word in _pytest_paths(parts) or []:
            if not action_class.is_absolute_text(word):
                return ("the command holds a cd, which the gate does not follow, and the pytest "
                        "path %s is named by a relative path" % word)
    return ""


def _joined(text):
    """A text with the empty quote pairs and the backslashes before a letter closed up, the way
    the shell reads a name split by empty quotes or by a backslash: one word."""
    out = str(text or "").replace("''", "").replace('""', "")
    return re.sub(r"\\(?=[A-Za-z_])", "", out)


# What an interpreter hands over inline can write a path with no program name the target scan
# knows: open(..., 'w'), write_text, shutil, os.rename, fs.writeFileSync, PowerShell's writers and
# the .NET File methods. A protected path in the same text makes it a write to that path.
_WRITES_A_FILE = re.compile(
    r"""\bopen\s*\([^\n]{0,300}?['"](?:[wax][bt]?\+?|r[bt]?\+)['"]"""
    r"""|\bmode\s*=\s*['"][wax]"""
    r"""|\.write_(?:text|bytes)\s*\(|\.(?:rename|unlink|symlink_to|hardlink_to|rmdir|touch|mkdir)\s*\("""
    r"""|\bshutil\s*\.\s*\w+|\bos\s*\.\s*(?:rename|replace|remove|unlink|symlink|link|truncate|"""
    r"""makedirs|mkdir|rmdir|chmod|write)\b"""
    r"""|\b(?:writeFile|appendFile|copyFile|rename|unlink|rm|symlink|cp)(?:Sync)?\s*\("""
    r"""|\bcreateWriteStream\b|\bfs\s*\.\s*(?:write|append|copy|rename|unlink|rm|symlink)\w*"""
    r"""|\b(?:Set-Content|Add-Content|Out-File|New-Item|Copy-Item|Move-Item|Remove-Item|"""
    r"""Rename-Item|Clear-Content|Set-ItemProperty)\b|\b(?:sc|ac|ni|cpi|mi|rni|ri)\b\s+['"$.\\/A-Za-z~]"""
    r"""|::\s*(?:WriteAll\w*|AppendAll\w*|Copy|Move|Delete|Replace|Create\w*|Open\w*|SetValue)\s*\("""
    r"""|\bwinreg\s*\.\s*(?:CreateKey\w*|SetValue\w*|DeleteKey\w*|DeleteValue)\b"""
    r"""|\.\s*(?:CreateKey|CreateKeyEx|SetValue|SetValueEx|DeleteKey|DeleteKeyEx|DeleteValue)\s*\(""",
    re.I)
# The tooling root's own name as a pattern, lower case, or nothing when no root is recorded.
# Both patterns below are matched without regard to case, and with a root named _Tooling
# they are character for character what they were when the name was written into them.
# Under a checkout root the folder may be a worktree named for the repository, so the name
# may run on after a hyphen or a dot to the next separator before work or desk follows.
_TOOLING_WORD = re.escape(action_class.TOOLING_NAME.lower())
_TOOLING_FOLDER = _TOOLING_WORD + (r"(?:[-.][^\\/\s'\"]*)?" if action_class.TOOLING_IS_CHECKOUT
                                   else "")
_PROTECTED_FRAGMENT = re.compile(
    r"settings(?:\.local)?\.json|"
    + (_TOOLING_FOLDER + r"[\\/]+(?:work|desk)|" if _TOOLING_WORD else "")
    + r"\.claude[\\/]+hooks|hooks[\\/]+work"
    r"|site-packages|sitecustomize|usercustomize|\.pth\b|state[\\/]+work"
    r"|preproduction\.json|concern-bindings\.json|desk-sessions\.json|software[\\/]+python"
    r"|\$profile\b|\.bashrc|\.bash_profile|\.zshrc|(?<![\w.])\.profile\b|profile\.d[\\/]"
    r"|powershell[\\/]+[^\s'\"]*profile[^\s'\"]*\.ps1", re.I)
_DRIVE_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|~[\\/]|/[A-Za-z]/)[^\s\"'`)<>|]*")
# A path that names none of these cannot be a protected one, so it is not resolved: resolving
# every drive path a long script mentions took 6 seconds on one corpus row.
_MAYBE_PROTECTED = re.compile(
    (_TOOLING_WORD + "|" if _TOOLING_WORD else "")
    + r"settings|settin~|\.claude|claude~|hooks|skills[\\/]+work|site-packages|sitecustomize"
    r"|usercustomize|\.pth\b|state[\\/]+work|[\\/]work\b", re.I)
# Under a checkout root a worktree copy may sit in a folder of any name, so a path through
# a desk folder has to be resolved and asked about, as one through a work folder always
# was. With no checkout root this matches nothing.
_MAYBE_A_WORKTREE_DESK = re.compile(r"[\\/]desk\b" if action_class.TOOLING_IS_CHECKOUT
                                    else r"(?!)", re.I)
_MAX_RESOLVED_CANDIDATES = 30


_WRITE_WINDOW = 600


_PATH_CALL = re.compile(
    r"""(?:\.\s*(?:CreateKey|OpenKey|DeleteKey|SetValue)\w*|\b(?:open|Path|PurePath|PureWindowsPath|WindowsPath|shutil\s*\.\s*\w+|os\s*\.\s*\w+|winreg\s*\.\s*\w+"""
    r"""|(?:fs\s*\.\s*)?\w*(?:writeFile|appendFile|copyFile|rename|unlink|rmSync|symlink|cpSync"""
    r"""|createWriteStream|mkdir)\w*)|::\s*\w+)\s*\(""", re.I)
_CMDLET_PATH_PARAMETERS = ("-path", "-literalpath", "-filepath", "-destination", "-outfile", "-name")
_ASSIGNED_VALUE = re.compile(r"""\b([A-Za-z_]\w*)\s*=(?!=)\s*([^;\n]{1,300})""")
_METHOD_WRITE = re.compile(
    r"\.\s*(write_text|write_bytes|open|rename|replace|unlink|symlink_to|hardlink_to|touch|mkdir)\s*\(")
_ARGUMENT_CAP = 500


def _call_arguments(text, start):
    """The text of a call's arguments, from just after its opening bracket to the matching one."""
    depth, quote, at = 1, "", start
    end = min(len(text), start + _ARGUMENT_CAP)
    while at < end:
        char = text[at]
        if quote:
            if char == chr(92):
                at += 1
            elif char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
            if depth == 0:
                return text[start:at]
        at += 1
    return text[start:end]


def _split_arguments(text):
    """A call's arguments cut at its top-level commas."""
    out, depth, quote, start = [], 0, "", 0
    at = 0
    while at < len(text):
        char = text[at]
        if quote:
            if char == chr(92):
                at += 1
            elif char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "," and depth == 0:
            out.append(text[start:at])
            start = at + 1
        at += 1
    out.append(text[start:])
    return out


_PATH_BUILT_BY_HAND = re.compile(
    r"""\b(?:Path|PurePath|WindowsPath|PosixPath)\s*\(|\bpathlib\b|\.\s*home\s*\(|\.\s*joinpath\s*\("""
    r"""|\bos\s*\.\s*path\b|\bJoin-Path\b|\)\s*/\s*['"]|['"]\s*/\s*['"]""", re.I)
_WRITE_MODE = re.compile(r"""['"](?:[wax][bt]?\+?|r[bt]?\+)['"]|\bmode\s*=\s*['"][wax]""")


def _receiver_texts(window):
    """The text a method that writes is called on, from the start of its statement to the dot, as
    in (Path.home()/'.claude'/'settings.json').write_text(x): the path is the receiver there and the
    call's own arguments hold only what is written. A replace names its destination as well."""
    out = []
    for call in _METHOD_WRITE.finditer(window):
        method = call.group(1)
        arguments = _split_arguments(_call_arguments(window, call.end()))
        if method == "open" and not _WRITE_MODE.search(",".join(arguments)):
            continue
        cut = max(window.rfind(";", 0, call.start()), window.rfind("\n", 0, call.start()))
        receiver = window[cut + 1:call.start()]
        if receiver.rstrip()[-1:] in ("'", '"'):
            continue  # a string literal's own method, str.replace and the like, is not a path
        if method == "replace":
            # str.replace shares the name: it is a path's only when what it is called on is built
            # as a path, directly or through a variable the window assigned.
            held = _with_assigned_literals([receiver], window)
            if not any(_PATH_BUILT_BY_HAND.search(text) for text in held):
                continue
            out.extend(arguments[:1])
        out.append(receiver)
    return out


def _path_arguments(window):
    """The text a write names its path in, within a window of a program: the arguments of every
    call that opens, builds or moves a path, and what follows a PowerShell writer's path
    parameters. The value written, a string handed to write() or -Value, is not a path argument,
    and prose that names settings.json in it does not make the write one to settings.json."""
    out = []
    for call in _PATH_CALL.finditer(window):
        arguments = _split_arguments(_call_arguments(window, call.end()))
        name = re.sub(r"\s+", "", call.group(0)).lower()
        # A copy, a move or a rename names two paths; any other call names its path first and
        # hands the text it writes after it.
        two = bool(re.search(r"copy|move|rename|replace|symlink|link|cp\b|cpsync|shutil|os\.|winreg|createkey|openkey|deletekey|setvalue", name))
        out.extend(arguments[:2] if two else arguments[:1])
    out.extend(_receiver_texts(window))
    for cmdlet in _WRITES_A_FILE.finditer(window):
        if cmdlet.group(0).endswith("(") or "::" in cmdlet.group(0) or "winreg" in cmdlet.group(0).lower():
            continue
        line = re.split(r"[\n;|]", window[cmdlet.end():cmdlet.end() + _ARGUMENT_CAP], maxsplit=1)[0]
        words = action_class._tokens(line)
        positional = True
        for at, word in enumerate(words):
            plain = action_class._strip(word)
            if plain.startswith("-"):
                positional = False
                glued = plain.split(":", 1)
                if glued[0].lower() in _CMDLET_PATH_PARAMETERS and len(glued) > 1:
                    out.append(glued[1])
                elif plain.lower() in _CMDLET_PATH_PARAMETERS and at + 1 < len(words):
                    out.append(action_class._strip(words[at + 1]))
                continue
            if positional:
                out.append(plain)
                positional = False
    return out


def _with_assigned_literals(arguments, window):
    """The arguments with each variable they name replaced by the whole right-hand side the window
    assigned it, a literal or an expression, so p = Path.home()/'.claude'/'settings.json';
    p.write_text(x) and $p = Join-Path $HOME '.claude/settings.json'; Set-Content $p x both name
    settings.json. A right-hand side that names another variable is followed three levels."""
    values = {}
    for found in _ASSIGNED_VALUE.finditer(window):
        values.setdefault(found.group(1), []).append(found.group(2))
    if not values:
        return arguments
    out = list(arguments)
    frontier = list(arguments)
    for _level in range(3):
        following = []
        for text in frontier:
            for name in re.findall(r"[A-Za-z_]\w*", text):
                for value in values.get(name, ()):
                    if value not in out:
                        out.append(value)
                        following.append(value)
        frontier = following
        if not frontier:
            break
    return out


_JOINED_PARTS = re.compile(r"""['"]\s*\)?\s*(?:/|,|\+)\s*[rbfuRBFU]{0,2}['"]""")

# Where a relative path in the command being decided may be standing when it runs: the
# directory of every cd the line spells out, and whether it holds one that cannot be read.
# Kept only under a checkout root. There a worktree's own folder is the tooling folder, so
# a program standing in it writes the gate's code as work/x.py, a path that names nothing
# the text screen knows. Inside a larger repository the same write had to say the tooling
# folder's name, and the screen caught the name.
_STANDING = {"bases": (), "unsure": False}
_A_PATH_WORD = re.compile(r"""[^\s"'`()<>|,;=]+""")
_LEAVES = ("work", "desk")


def _note_where_the_command_stands(payload):
    """Record the cd targets of the command about to be decided. A no-op without a checkout root."""
    _STANDING.update(bases=(), unsure=False)
    if not action_class.TOOLING_IS_CHECKOUT or not isinstance(payload, dict):
        return
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str) or not command:
        return
    cwd = str(payload.get("cwd") or "")
    try:
        stripped = strip_heredoc_bodies(action_class.expand_command_words(command))
        bases = []
        for target in action_class.literal_cd_targets(stripped):
            text = target.replace(chr(92), "/")
            drive = re.match(r"^/([A-Za-z])(?:/|$)", text)
            if drive:
                text = drive.group(1).upper() + ":" + text[2:]
            if not action_class.is_absolute_text(text) and cwd:
                text = cwd.replace(chr(92), "/").rstrip("/") + "/" + text
            bases.append(text)
        _STANDING.update(bases=tuple(bases), unsure=bool(action_class.non_literal_cd(stripped)))
    except Exception:
        # Not knowing where the command stands is the unsure case, never the clear one.
        _STANDING.update(bases=(), unsure=True)


def _relative_tooling_write(candidate, cwd, tried):
    """Whether a write call's argument names, by a relative path, a file under work or desk
    of a tooling folder the command may be standing in. Asked only under a checkout root."""
    for word in _A_PATH_WORD.findall(candidate):
        if (word in tried or len(tried) >= _MAX_RESOLVED_CANDIDATES
                or word[:1] in "$~%-" or "://" in word or action_class.is_absolute_text(word)
                or word[:1] in "/\\"):
            continue
        if not any(piece.lower() in _LEAVES for piece in re.split(r"[\\/]+", word)):
            continue
        tried.add(word)
        if _STANDING["unsure"]:
            return True
        for base in (cwd,) + tuple(_STANDING["bases"]):
            if not base:
                continue
            try:
                if (action_class.under_tooling_dir(word, base)
                        or action_class.under_desk_tooling(word, base)):
                    return True
            except (OSError, ValueError):
                return True
    return False


def _argument_is_protected(argument, cwd, sites, tried):
    for candidate in {argument, _joined(argument), _JOINED_PARTS.sub("/", argument)}:
        if _PROTECTED_FRAGMENT.search(candidate):
            return True
        if action_class.TOOLING_IS_CHECKOUT and _relative_tooling_write(candidate, cwd, tried):
            return True
    flat = os.path.normcase(argument.replace("/", os.sep))
    if any(site in flat for site in sites):
        return True
    for found in _DRIVE_PATH.findall(argument):
        if (found in tried or len(tried) >= _MAX_RESOLVED_CANDIDATES
                or not (_MAYBE_PROTECTED.search(found) or _MAYBE_A_WORKTREE_DESK.search(found))):
            continue
        tried.add(found)
        try:
            if protected_target(found, cwd) or action_class.under_marker_store(found, cwd):
                return True
        except (OSError, ValueError):
            return True
    return False


def _writes_a_protected_path(text, cwd=""):
    """Whether an inline program, here-document body or script body writes a file within a few
    lines of naming a protected path: the gate's code, a settings file, the desk's code, the
    marker store or a site directory. Only the path argument of the call that writes counts: the
    open, write_text, Path, shutil, os, fs, [IO.File]:: or PowerShell writer call. Naming one in
    prose, as the text a program writes, is not a write to it. Naming one with no write near it is
    a read and passes, which the lifecycle calls' sys.path.insert of the tooling folder depends on,
    and a long script that mentions the tooling in one place and writes a file in another is not a
    write to it."""
    body = str(text or "")
    sites = [os.path.normcase(str(d)) for d in action_class.site_directories()]
    tried = set()
    for count, hit in enumerate(_WRITES_A_FILE.finditer(body)):
        if count > 40:
            return True
        window = body[max(0, hit.start() - _WRITE_WINDOW):hit.end() + _WRITE_WINDOW]
        arguments = _with_assigned_literals(_path_arguments(window), window)
        if any(_argument_is_protected(a, cwd, sites, tried) for a in arguments):
            return True
    # Path.replace is a write whose name str.replace shares, so it opens no window of its own
    # and never counts toward the cap; its receiver and destination are read the same way.
    for count, hit in enumerate(re.finditer(r"\.\s*replace\s*\(", body)):
        if count > 40:
            break
        window = body[max(0, hit.start() - _WRITE_WINDOW):hit.end() + _WRITE_WINDOW]
        arguments = _with_assigned_literals(
            [a for a in _receiver_texts(window) if a.strip()], window)
        if any(_argument_is_protected(a, cwd, sites, tried) for a in arguments):
            return True
    return False


_SPAWNS = re.compile(
    r"\bsubprocess\b|\bos\s*\.\s*(?:system|popen|exec\w*|spawn\w*|startfile)\b|\bpty\s*\.\s*spawn\b"
    r"|child_process|\b(?:execSync|spawnSync|execFileSync|execFile|spawn)\s*\(|\bStart-Process\b"
    r"|\bsaps\b|\bInvoke-Command\b|\bpopen\b", re.I)


def _inline_program(parts):
    """The program an interpreter segment is handed on its command line: python or a shell with
    -c, node with -e or -p, PowerShell with -Command. None when it has none."""
    text = _program_text(parts)
    if text is not None:
        return text
    words = [action_class._strip(t) for t in parts]
    for at, word in enumerate(words):
        program = action_class._program(word)
        if program in ("node", "deno", "bun"):
            for k in range(at + 1, len(words) - 1):
                if words[k] in ("-e", "-p", "--eval", "--print"):
                    return words[k + 1]
        if program in ("powershell", "pwsh"):
            for k in range(at + 1, len(words) - 1):
                if words[k].lower() in ("-command", "-c"):
                    return " ".join(words[k + 1:])
    return None


def _spawn_reason(parts):
    """Why an inline program that starts another interpreter cannot be cleared, or ''. What it
    starts is a script the gate never reads, so it is a wrapper that fails closed."""
    text = _inline_program(parts)
    if text and _SPAWNS.search(text) and _INTERPRETER_WORD.search(text):
        return ("an inline program starts another interpreter, with subprocess, os.system, "
                "execSync or Start-Process, so the script it runs cannot be cleared")
    return ""


def _protected_inline_reason(raw, cwd):
    if _writes_a_protected_path(raw, cwd):
        return ("that command writes a protected path from inside a program: the gate's code, a "
                "settings file, the desk's code, the marker store or a Python site directory")
    return ""


def _substitution_operand_reason(parts, segment):
    """Why a runner whose operand is a command substitution cannot be cleared, or ''."""
    words = [action_class._strip(t) for t in parts]
    if (action_class._takes_its_script_from_elsewhere(words)
            and segment.after in ("$(", "`") and segment.before != "`"):
        return ("a runner is handed its script by a command substitution, which names no file "
                "the gate can read")
    return ""


def _relative_producer_file(piece):
    """The file a pipeline's producer prints when it is named by a relative path, or ''."""
    for segment in action_class.split_segments(piece):
        parts = [action_class._strip(t) for t in action_class._tokens(segment)]
        if not parts or action_class._program(parts[0]) not in _FILE_PRODUCERS:
            continue
        for arg in parts[1:]:
            if arg.startswith("-") or not re.search(r"[./\\]", arg):
                continue
            if not action_class.is_absolute_text(arg):
                return arg
    return ""


_RUNNER_MODULES = {"runpy": "module", "cprofile": "script", "profile": "script",
                   "trace": "script", "pdb": "script", "doctest": "script", "timeit": "imports"}
_RUNNER_VALUE_FLAGS = {"cprofile": ("-o", "-s", "--outfile", "--sort"),
                       "profile": ("-o", "-s", "--outfile", "--sort"),
                       "trace": ("-C", "--coverdir", "-f", "--file", "--ignore-dir",
                                 "--ignore-module"),
                       "pdb": ("-c", "--command"), "doctest": ("-o", "--option"),
                       "runpy": (), "timeit": ()}


def _runner_operands(parts, module):
    """[(operand, 'script' | 'module')] a python -m runner is told to run. runpy takes a module,
    cProfile, profile, trace, pdb and doctest take a script file, and timeit imports whatever its
    setup and statements import. Empty for any other module."""
    kind = _RUNNER_MODULES.get(str(module or "").lower())
    if not kind:
        return []
    words = [action_class._strip(t) for t in parts]
    try:
        rest = words[words.index(module) + 1:]
    except ValueError:
        return []
    if kind == "imports":
        text = " ".join(rest)
        return [(name, "module") for name in
                re.findall(r"\b(?:import|from)\s+([A-Za-z_][\w.]*)", text)]
    flags = _RUNNER_VALUE_FLAGS.get(module.lower(), ())
    skip, positional = False, []
    for at, word in enumerate(rest):
        if skip:
            skip = False
            continue
        if word == "-m" and at + 1 < len(rest) and module.lower() in ("cprofile", "profile"):
            return [(rest[at + 1], "module")]
        if word in flags:
            skip = True
            continue
        if word.startswith("-") or word.startswith(("<", ">", "|")):
            continue
        positional.append(word)
        break
    if not positional:
        return []
    return [(positional[0], "script" if kind == "script" else "module")]


_ENV_PATH = re.compile(
    r"""(?:^|[\s;&|(])(?:export\s+)?(?:\$env:)?PYTHON(?:PATH|STARTUP|HOME)\s*=\s*("[^"]*"|'[^']*'|[^\s;&|]+)""",
    re.I)


def _python_env_points_at_the_tooling(text, cwd):
    """Whether a PYTHONPATH, PYTHONSTARTUP or PYTHONHOME value names the work tooling or the
    installed hooks. The desk's own PYTHONPATH at _Tooling/desk is its ordinary preamble."""
    for found in _ENV_PATH.finditer(str(text or "")):
        value = action_class._strip(found.group(1))
        for piece in re.split(r"[;]", value) if ";" in value else [value]:
            for candidate in (piece, *_path_candidates(piece)):
                if not candidate:
                    continue
                try:
                    if (action_class.under_tooling_dir(candidate, cwd)
                            or run_record.within(run_record.INSTALLED_ROOT, candidate)):
                        return True
                except (OSError, ValueError):
                    return True
    return False


def _in_a_hooks_folder(path_text, cwd):
    """Whether a path is a hooks folder of the work tooling, in the installed copy or any
    checkout: the folder that holds gate_prompt.py and the other hook scripts."""
    try:
        parts = [p.lower() for p in action_class._resolve_against(path_text, cwd).parts]
    except (OSError, ValueError):
        return True
    return any(tuple(parts[i:i + 2]) == ("work", "hooks") for i in range(len(parts) - 1))


_NODE_IMPORT = re.compile(
    r"""\brequire\s*\(\s*['"]([^'"]+)['"]|\bimport\s*\(\s*['"]([^'"]+)['"]|\bfrom\s+['"]([^'"]+)['"]"""
    r"""|\bimport\s+['"]([^'"]+)['"]""")
_POWERSHELL_LOAD = re.compile(
    r"""(?:^|[;\n(|])[ \t]*(?:\.|&)[ \t]+['"]?([^\s'";)|]+)|\b(?:Import-Module|ipmo)\s+(?:-Name\s+)?['"]?([^\s'";)|]+)""",
    re.I | re.M)


def _inline_kind(parts):
    """python, node or powershell, by the first of them a segment runs, or ''."""
    for token in parts:
        program = action_class._program(action_class._strip(token))
        if program in _PYTHONS:
            return "python"
        if program in ("node", "deno", "bun"):
            return "node"
        if program in ("powershell", "pwsh"):
            return "powershell"
    return ""


def _existing(path, cwd, suffixes):
    """The files a path names, as it is, with each suffix and as a folder's index, under cwd."""
    try:
        base = action_class._resolve_against(path, cwd)
    except (OSError, ValueError):
        return []
    found = []
    for candidate in [base] + [Path(str(base) + suffix) for suffix in suffixes] + [base / "index.js"]:
        try:
            if candidate.is_file():
                found.append(candidate)
        except OSError:
            found.append(candidate)
    return found


def _inline_import_files(kind, program, cwd, command):
    """The local files an inline program loads by a literal name, for a run or the desk: the modules
    a python program imports, looked for in the working directory, in every directory the program
    puts on sys.path and in every PYTHONPATH entry; the files a node program requires by a relative
    path; the scripts and modules a PowerShell program dot-sources, calls or imports."""
    program = str(program or "")
    if kind == "python":
        bases = [cwd] + action_class._inserted_directories(program, cwd)
        bases += action_class.python_path_entries(command, cwd, action_class.literal_cd_directories(command) or ())
        bases += action_class.literal_cd_directories(command) or []
        return action_class._imported_files(action_class.python_imports(program), bases)
    if kind == "node":
        out = []
        for found in _NODE_IMPORT.finditer(program):
            name = next((g for g in found.groups() if g), "")
            if name.startswith((".", "/")) or re.match(r"^[A-Za-z]:[\\/]", name):
                for base in [cwd] + (action_class.literal_cd_directories(command) or []):
                    out.extend(_existing(name, base, (".js", ".mjs", ".cjs", ".json")))
        return out
    if kind == "powershell":
        out = []
        for found in _POWERSHELL_LOAD.finditer(program):
            name = next((g for g in found.groups() if g), "")
            if name and not name.startswith("$"):
                for base in [cwd] + (action_class.literal_cd_directories(command) or []):
                    out.extend(_existing(name, base, (".ps1", ".psm1")))
        return out
    return []


def _file_reason(path, label, cwd, worktree, desk):
    """Why a file a run or the desk is about to load cannot be cleared, or an empty string."""
    if not desk:
        return _read_for_writers(path, label, worktree, cwd)
    if _is_gate_hook_file(path):
        return "%s is the gate's own hook code, which writes the approval markers" % label
    if action_class.is_gate_source(path, None):
        return ""
    body = action_class.read_text_file(path)
    if body is None or _desk_body_names(body):
        return "%s names the marker writers or cannot be read" % label
    if _writes_a_protected_path(body, cwd):
        return "%s writes a protected path" % label
    return ""


def _loaded_beside_a_cd(kind, program, command=""):
    """The first thing an inline program loads that a cd could change the meaning of: a python
    import of a name the standard library does not hold, a node require of a relative path, or a
    PowerShell dot-source or import of a relative one. '' when there is none."""
    if action_class.literal_cd_directories(command) is not None:
        # Every cd names an absolute folder, and each is read as an import base below.
        return ""
    if kind == "python":
        names = action_class.non_stdlib_imports(program)
        return names[0] if names else ""
    if kind == "node":
        for found in _NODE_IMPORT.finditer(str(program or "")):
            name = next((g for g in found.groups() if g), "")
            if name.startswith("."):
                return name
        return ""
    for found in _POWERSHELL_LOAD.finditer(str(program or "")):
        name = next((g for g in found.groups() if g), "")
        if (name and not name.startswith("$") and not action_class.is_absolute_text(name)
                and re.search(r"[\\/]|\.psm?1$|^\.", name, re.I)):
            return name
    return ""


def _import_reason(parts, program, cwd, command, worktree, desk):
    """Why a local file an inline program imports by a literal name cannot be cleared, or ''."""
    if _inline_kind(parts) and action_class.cd_moves_the_shell(command):
        loaded = _loaded_beside_a_cd(_inline_kind(parts), program, command)
        if loaded:
            return ("the command holds a cd, which the gate does not follow, and the inline "
                    "program loads %s, so which file that is cannot be told" % loaded)
    for path in _inline_import_files(_inline_kind(parts), program, cwd, command)[:16]:
        if action_class.under_desk_tooling(str(path), cwd):
            # The desk's own modules are the code the desk runs, and no run or desk may write them.
            continue
        if ((action_class.is_gate_source(path, worktree) or run_record.within(run_record.INSTALLED_ROOT, path))
                and not _in_a_hooks_folder(str(path), cwd)):
            # run_record and the other tooling modules are what the documented lifecycle calls
            # import; only the hook scripts themselves are code a session may not load.
            continue
        reason = _file_reason(path, "the imported file %s" % Path(path).name, cwd, worktree, desk)
        if reason:
            return reason
    return ""


def _customize_reason(command, cwd, worktree, desk):
    """Why a sitecustomize.py or usercustomize.py in a PYTHONPATH entry cannot be cleared. Python
    imports both from every sys.path entry before the program starts. A .pth file there is ignored
    by Python and is left alone."""
    folders = action_class.literal_cd_directories(command)
    unreadable = action_class.python_path_unreadable(
        command, folders is None and action_class.cd_moves_the_shell(command))
    if unreadable:
        return ("PYTHONPATH names %s, which the gate cannot resolve to a folder (a variable, or a "
                "relative entry after a cd, which it does not follow)" % unreadable)
    for entry in action_class.python_path_entries(command, cwd, folders or ()):
        for name in action_class.SITE_FILE_NAMES:
            path = Path(entry) / name
            try:
                if not path.is_file():
                    continue
            except OSError:
                return "PYTHONPATH names a folder whose %s cannot be read" % name
            reason = _file_reason(path, "%s in PYTHONPATH entry %s" % (name, entry), cwd, worktree, desk)
            if reason:
                return reason
    return ""


def _desk_names(text):
    """Whether a text names the marker writers, as written or with split quotes closed up."""
    return any(_MARKER_INTERNALS.search(c) for c in {str(text or ""), _joined(text)})


def _desk_body_names(text):
    """Whether a script body, module or here-document names the marker writers or the store writers
    and files, as written or with its split quotes closed up."""
    return any(_MARKER_BODY.search(c) or _DESK_STORE_INTERNALS.search(c)
               for c in {str(text or ""), _joined(text)})


def _desk_reaches_the_markers(command, cwd):
    """Why a command from a recorded desk session may not run, or an empty string.

    An interpreter led segment, the script, module, test file, here-document or pipe feeding
    it, that names the marker writers or the markers folder or runs the installed hook code, or
    a script that cannot be found. A plain cat, grep or ls of a marker is not running anything
    and passes, as it does for a run. The wrapper rule, the split-quote reading, the PYTHONPATH
    rule and the cd into the tooling are the run's own, whatever the command text names.
    """
    # A variable the line assigns an interpreter or a script is read as what it holds, so
    # P=py; $P evil.py is a run of evil.py.
    text = str(command or "")
    text = action_class.expand_command_words(text)
    stripped = strip_heredoc_bodies(text)
    cd_held = action_class.cd_unsure(text)
    led_anywhere = any(
        _interpreter_led([action_class._strip(t) for t in action_class._tokens(seg)])
        for seg in action_class.split_segments(stripped))
    if led_anywhere and _python_env_points_at_the_tooling(text, cwd):
        return "an interpreter is given a search path or start-up file in the work tooling"
    if led_anywhere and any(_in_a_hooks_folder(target, cwd)
                            for target in action_class.literal_cd_targets(stripped)):
        return "a cd into a hooks folder comes with an interpreter"
    if led_anywhere:
        reason = _customize_reason(text, cwd, None, True)
        if reason:
            return reason
    for opening, body in _heredoc_bodies(text):
        led = any(_interpreter_led([action_class._strip(t) for t in action_class._tokens(seg)])
                  for seg in action_class.split_segments(opening))
        if led and _desk_body_names(body):
            return "a here-document handed to an interpreter names the marker writers or folder"
        if led and _writes_a_protected_path(body, cwd):
            return "a here-document handed to an interpreter writes a protected path"
        if led:
            reason = _import_reason(action_class._tokens(opening), body, cwd, text, None, True)
            if reason:
                return reason
    for line in stripped.splitlines():
        pieces = _pipe_pieces(line)
        for at in range(1, len(pieces)):
            parts = [action_class._strip(t) for t in action_class._tokens(pieces[at])]
            if parts and _interpreter_led(parts):
                for producer in pieces[:at]:
                    produced = _produced_text(producer, cwd)
                    if _desk_body_names(produced):
                        return "what is piped to an interpreter names the marker writers or folder"
                    if _writes_a_protected_path(produced, cwd):
                        return "what is piped to an interpreter writes a protected path"
                    if cd_held and _relative_producer_file(producer):
                        return ("the command holds a cd, which the gate does not follow, and a file "
                                "named by a relative path is piped to an interpreter")
    for segment in action_class.ordered_segments(stripped):
        parts = [action_class._strip(t) for t in action_class._tokens(segment.text)]
        if not parts:
            continue
        head, _ = action_class.segment_head(parts)
        if head in ("find", "xargs", "fd") and _names_the_hooks_folder(segment.text, parts) and any(
                action_class._program(p) in INTERPRETERS for p in parts):
            return "a find or xargs that runs an interpreter over the gate's hook folder"
        reason = _wrapper_reason(parts, segment.raw)
        if reason:
            return reason
        if not _interpreter_led(parts):
            continue
        reason = _substitution_operand_reason(parts, segment)
        if reason:
            return reason
        module = _module_argument(parts)
        suites_only = module == "pytest" and _only_the_test_suites(parts, cwd)
        if not suites_only and _desk_names(segment.raw):
            return "that command names the marker writers or the folder they write"
        reason = _spawn_reason(parts) or _protected_inline_reason(segment.raw, cwd)
        if reason:
            return reason
        if _inline_program(parts) is not None:
            reason = _import_reason(parts, _inline_program(parts), cwd, text, None, True)
            if reason:
                return reason
        reason = _unknown_directory_reason(parts, module, cd_held)
        if reason:
            return reason
        if not suites_only and module in ("pytest", "unittest"):
            reason = _test_files_reason(parts, cwd, module, _desk_body_names, None, command=text)
            if reason:
                return reason
        runner = [(name, "the script %s" if kind == "script" else None)
                  for name, kind in _runner_operands(parts, module)]
        operands = [(_script_argument(parts), "the script %s"),
                    (_stdin_script(parts), "the script %s fed to an interpreter")]
        operands += [(name, label) for name, label in runner if label]
        for operand, label in operands:
            if not operand:
                continue
            files = _script_files(operand, cwd)
            if not files:
                return "the script %s does not exist yet or cannot be found, so it cannot be cleared" % operand
            for path in files:
                if _is_gate_hook_file(path):
                    return "the script %s is the gate's own hook code, which writes the approval markers" % operand
                reason = _written_script_reason(text, path, cwd, _desk_body_names)
                if reason:
                    return reason
                if action_class.is_gate_source(path, None):
                    continue
                body = action_class.read_text_file(path)
                if body is None or _desk_body_names(body):
                    return "the script %s names the marker writers or cannot be read" % operand
                if _writes_a_protected_path(body, cwd):
                    return "the script %s writes a protected path" % operand
        modules = [module] if module and not suites_only and module not in ("pytest", "unittest") else []
        modules += [name for name, label in runner if label is None]
        for name in modules:
            reason = _module_write_reason(text, name, cwd, _desk_body_names)
            if reason:
                return reason
            path = _module_file(name, cwd)
            if path is not None:
                if _is_gate_hook_file(path):
                    return "the module %s is the gate's own hook code" % name
                body = action_class.read_text_file(path)
                if body is None or _desk_body_names(body):
                    return "the module %s names the marker writers or cannot be read" % name
                if _writes_a_protected_path(body, cwd):
                    return "the module %s writes a protected path" % name
    return ""


def _names_writers(text, suites_only=False, body=False):
    """Whether a text names a store writer or file, or a marker writer, as written or with the
    quotes and backslashes the shell drops closed up."""
    for candidate in {str(text or ""), _joined(text)}:
        if _STORE_INTERNALS.search(candidate):
            return True
        if suites_only:
            continue
        if (_MARKER_BODY if body else _MARKER_INTERNALS).search(candidate):
            return True
    return False


def _reaches_the_stores_internals(command, cwd, rec=None):
    """Why a command may not run while a run is live, or an empty string.

    The writers of the concern binding, of the pre-production declarations and of the approval
    markers are code a run can import, so an interpreter segment, the script it runs, a
    here-document or a pipe it is fed may not name them or the files they write, and may not
    run the gate's own hook code. A script is read the way a SQL client's -i file is read, and
    one that cannot be read, does not exist yet or is named through a variable counts against
    it. Nothing follows a cd: a script named by a relative path resolves against the payload's
    directory, and a command that holds a cd denies one. A plain grep, git log or cat is not
    running anything and passes, and so does standing in the tooling folder when no
    interpreter runs there.
    """
    text = str(command or "")
    text = action_class.expand_command_words(text)
    worktree = (rec or {}).get("worktree")
    stripped = strip_heredoc_bodies(text)
    cd_held = action_class.cd_unsure(text)
    reason = _tree_change_reason(stripped, cwd)
    if reason:
        return reason
    led_anywhere = any(
        _interpreter_led([action_class._strip(t) for t in action_class._tokens(seg)])
        for seg in action_class.split_segments(stripped))
    tooling_named = led_anywhere and _names_the_tooling(text, cwd)
    # A PYTHONPATH or PYTHONSTARTUP pointing an interpreter at the tooling hands it the
    # store's modules without any import line the scan could read.
    if tooling_named and _PYTHON_ENV.search(text):
        return "an interpreter is given a search path or start-up file in the work tooling"
    if led_anywhere:
        reason = _customize_reason(text, cwd, worktree, False)
        if reason:
            return reason
    for opening, body in _heredoc_bodies(text):
        led = any(_interpreter_led([action_class._strip(t) for t in action_class._tokens(seg)])
                  for seg in action_class.split_segments(opening))
        if led and _names_writers(body, body=True):
            return "a here-document handed to an interpreter names the store writers or files"
        if led and _writes_a_protected_path(body, cwd):
            return "a here-document handed to an interpreter writes a protected path"
        if led:
            reason = _import_reason(action_class._tokens(opening), body, cwd, text, worktree, False)
            if reason:
                return reason
    for line in stripped.splitlines():
        pieces = _pipe_pieces(line)
        for at in range(1, len(pieces)):
            parts = [action_class._strip(t) for t in action_class._tokens(pieces[at])]
            if parts and _interpreter_led(parts):
                for producer in pieces[:at]:
                    produced = _produced_text(producer, cwd)
                    if _names_writers(produced, body=True):
                        return "what is piped to an interpreter names the store writers or files"
                    if _writes_a_protected_path(produced, cwd):
                        return "what is piped to an interpreter writes a protected path"
                    if cd_held and _relative_producer_file(producer):
                        return ("the command holds a cd, which the gate does not follow, and a file "
                                "named by a relative path is piped to an interpreter")
    # A cd into the tooling folder, the skills junction or the installed hooks is denied
    # wherever it sits and whether or not the shell would run it, as long as an interpreter
    # appears anywhere in the command.
    cd_into_tooling = any(action_class.under_tooling_dir(target, cwd)
                          for target in action_class.literal_cd_targets(stripped))
    cd_by_variable = action_class.non_literal_cd(stripped)
    for segment in action_class.ordered_segments(stripped):
        parts = [action_class._strip(t) for t in action_class._tokens(segment.text)]
        if not parts:
            continue
        reason = _wrapper_reason(parts, segment.raw)
        if reason:
            return reason
        if not _interpreter_led(parts):
            continue
        reason = _substitution_operand_reason(parts, segment)
        if reason:
            return reason
        module = _module_argument(parts)
        suites_only = module == "pytest" and _only_the_test_suites(parts, cwd)
        if _names_writers(segment.raw, suites_only):
            return "that command names the store writers or the files they write"
        raw = action_class._tokens(segment.text)
        program_raw = _program_text(parts, raw) if len(raw) == len(parts) else _program_text(parts)
        if program_raw is not None:
            program_text = action_class._strip(program_raw)
            single_quoted = str(program_raw).startswith("'")
            # A runpy call or an exec of a file's contents loads code the scan never reads,
            # and a substitution builds the program at run time, unless the program is in
            # single quotes, which hand it over as written. A substitution anywhere else in
            # the segment, a script argument such as "$(cat q.sql)", is data.
            if (_LOADS_CODE.search(program_text)
                    or (not single_quoted and _SUBSTITUTION.search(program_text))):
                return ("that command builds or loads its program at run time, with runpy, "
                        "an exec of a file or a command substitution, so it cannot be "
                        "cleared")
        reason = _spawn_reason(parts) or _protected_inline_reason(segment.raw, cwd)
        if reason:
            return reason
        if program_raw is not None or _inline_program(parts) is not None:
            reason = _import_reason(parts, _inline_program(parts), cwd, text, worktree, False)
            if reason:
                return reason
        # The payload's directory, and any literal cd into the tooling anywhere in the command,
        # count. A cd is not followed, so the directory it leaves is never looked at.
        # The suites exception is for the payload directory only: a cd into the tooling beside
        # pytest is refused like one beside any interpreter.
        if cd_into_tooling or (bool(cwd and action_class.under_tooling_dir(cwd, "")) and not suites_only):
            return "an interpreter would run from the work tooling folder"
        if cd_by_variable:
            return "a cd names its directory through a variable, so where an interpreter runs cannot be told"
        reason = _unknown_directory_reason(parts, module, cd_held)
        if reason:
            return reason
        if module == "pytest":
            reason = _pytest_opens_code(parts, segment.raw)
            if reason:
                return reason
        runner = [(name, "the script %s" if kind == "script" else None)
                  for name, kind in _runner_operands(parts, module)]
        operands = [(_script_argument(parts), "the script %s"),
                    (_stdin_script(parts), "the script %s fed to an interpreter")]
        operands += [(name, label) for name, label in runner if label]
        for operand, label in operands:
            if not operand:
                continue
            path = _resolve_script(operand, cwd)
            if path is None:
                return "the script %s does not exist yet or cannot be found, so it cannot be cleared" % operand
            reason = _read_for_writers(path, label % operand, worktree, cwd)
            if reason:
                return reason
            reason = _written_script_reason(text, path, cwd, _names_writers)
            if reason:
                return reason
        # python -m runs a module by name. One in the working directory is a helper the run
        # left there and is read; one elsewhere is an installed module, which is let through
        # unless the command also names the tooling, since that is how a module elsewhere
        # would reach the store. A module the same command writes is read as what writes it.
        modules = [module] if module else []
        modules += [name for name, label in runner if label is None]
        for name in modules:
            reason = _module_write_reason(text, name, cwd, _names_writers)
            if reason:
                return reason
            path = _module_file(name, cwd)
            if path is not None:
                reason = _read_for_writers(path, "the module %s" % name, worktree, cwd)
                if reason:
                    return reason
            elif (name == module and tooling_named and module not in _READING_MODULES
                    and not suites_only):
                return ("the module %s is not in the working directory and the command names "
                        "the work tooling, so it cannot be cleared" % module)
        if module in ("pytest", "unittest") and not suites_only:
            reason = _test_files_reason(parts, cwd, module, _names_writers, worktree,
                                        command=text)
            if reason:
                return reason
    return ""


_REMOTE_WRITES = ("set-url", "add", "rename", "remove", "rm", "set-head", "set-branches")
_CONFIG_READS = ("--get", "--get-all", "--get-regexp", "--get-urlmatch", "-l", "--list")
_CONFIG_READ_VERBS = ("get", "list")
_CONFIG_WRITE_VERBS = ("set", "unset", "rename-section", "remove-section")
_CONFIG_VALUE_OPTIONS = ("-f", "--file", "--blob", "--type", "--default", "--comment",
                         "--value", "--url")


def repoints_a_remote(command):
    """Whether a command changes where a remote points or where a push lands: git remote
    set-url, add, rename or remove, or git config writing any remote., push., branch.,
    url. or alias. key, --global and --add included, or opening the config in an editor.

    refresh_policy measures the branch policies of whatever origin the repository names,
    so a run that could repoint origin could have a repository with no policies measured
    in place of its own.
    """
    for segment in action_class.split_segments(strip_heredoc_bodies(command)):
        raw = [action_class._strip(t) for t in action_class._tokens(segment)]
        if not raw or action_class.segment_head(raw)[0] != "git":
            continue
        sub = _git_subcommand(raw)
        words = [_clean_target(t).lower() for t in raw]
        try:
            after = words[words.index(sub) + 1:]
        except ValueError:
            after = []
        if sub == "remote":
            verbs = [w for w in after if not w.startswith("-")]
            if verbs and verbs[0] in _REMOTE_WRITES:
                return True
        if sub == "config" and _config_routes_a_push(after):
            return True
    return False


def _config_routes_a_push(after):
    """Whether the words after git config write a key that decides where a push lands.

    A push mapping, a push default, an upstream, a url rewrite such as insteadOf, or an
    alias each moved master with the destination on the command line reading as the run's
    own branch, and an insteadOf on the origin url also changes what refresh_policy reads.
    """
    if any(w in _CONFIG_READS for w in after):
        return False
    if any(w in ("-e", "--edit") for w in after):
        return True
    # These write whatever follows them, with or without a value.
    flagged = any(w in _CONFIG_WRITE_FLAGS for w in after)
    words, skip = [], False
    for word in after:
        if skip:
            skip = False
            continue
        if word in _CONFIG_VALUE_OPTIONS:
            skip = True
            continue
        if word.startswith("-"):
            continue
        words.append(word)
    if not words:
        return False
    if words[0] in _CONFIG_READ_VERBS:
        return False
    if words[0] in _CONFIG_WRITE_VERBS:
        words = words[1:]
        flagged = True
    if not words or not words[0].startswith(action_class.GIT_ROUTING_KEYS):
        return False
    # git config <key> on its own prints the value; it is a write only with a value after
    # the key or a flag or verb that writes.
    return flagged or len(words) >= 2


_CONFIG_WRITE_FLAGS = ("--unset", "--unset-all", "--add", "--replace-all", "--rename-section",
                       "--remove-section")


def _claims_this_call(rec, tool, tool_input, cwd):
    """Whether the no-worktree denial applies to this call, as against letting it through.

    Past the spec phase it applies to every call. In the spec phase it applies only to a
    file write and to a call that classifies as a gated class.
    """
    # An orphaned record is judged by the phase it left, so a resumed spec run is not
    # denied the touch that reopens it.
    phase = run_record.working_phase(rec)
    if phase not in ("spec", ""):
        return True
    if tool in WRITE_TOOLS:
        # Only a write into the run's own repository can spend an approval over it. A
        # file in the scratchpad or anywhere else is nobody's tree.
        target = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        try:
            resolved = action_class._resolve_against(target, cwd)
            return bool(rec.get("repo")) and run_record.within(rec["repo"], str(resolved))
        except (OSError, ValueError):
            return True
    if tool in ("Bash", "PowerShell"):
        # A shell write into the run's repository is the same thing as a Write there.
        command = str(tool_input.get("command", "") or "")
        for target in write_targets(command, cwd):
            try:
                resolved = action_class._resolve_against(target, cwd)
            except (OSError, ValueError):
                return True
            if rec.get("repo") and run_record.within(rec["repo"], str(resolved)):
                return True
    return action_class.classify(tool, tool_input, cwd,
                                 run_record.bound_concern(rec.get("item"))) is not None


_CD_CLAIM = "the command holds a cd, which the gate does not follow"


def _truthful(result, payload):
    """A denial that says the command holds a cd, for a line that holds none and is only not plain,
    says that instead."""
    code, message = result
    if code == 2 and isinstance(message, str) and _CD_CLAIM in message:
        command = str((payload.get("tool_input") or {}).get("command", "") or "")
        phrase = action_class.cd_phrase(command)
        if not phrase.startswith("the command holds a cd"):
            message = message.replace(_CD_CLAIM, phrase + ", which the gate does not follow")
    return code, message


def decide(payload, item=None):
    action_class.begin_resolve_cache()
    _note_where_the_command_stands(payload)
    try:
        return _truthful(_decide(payload, item), payload)
    finally:
        action_class.end_resolve_cache()
        _STANDING.update(bases=(), unsure=False)


def _decide(payload, item=None):
    tool = payload.get("tool_name", "")
    tool_input = payload.get("tool_input", {}) or {}
    session = payload.get("session_id", "none")
    cwd = payload.get("cwd", "")

    # First, before any class dispatch. A record that does not parse used to deny a
    # production write while allowing a push to master and a rewrite of the gate in the
    # same state, because those branches returned earlier than the check did.
    corrupt = run_record.corrupt_records()
    if corrupt:
        return 2, ("Denied: a run record exists but does not parse, so I cannot tell "
                   "whether a run owns this action. Fix or delete %s."
                   % ", ".join(str(p) for p in corrupt))

    rec = owning_run(payload)
    # A record that parses but carries no work item is corrupt in the way that matters
    # here: it is truthy, so every gated class takes the marker branch, and the marker
    # it looks for is named after None, which nothing will ever have written. Measured
    # allowing a DELETE against a production host with a live build record.
    if rec and rec.get("item") is None:
        return 2, ("Denied: a live run record carries no work item, so I cannot tell "
                   "which approval would answer for it. Fix or delete the record in %s."
                   % run_record.RUNS_DIR)

    # A record that reached build or report with no worktree recorded matched this call
    # only because tree() fell back to the repository, which is the main checkout. That
    # is Jon's tree once runs work in their own, so the call may well be his, and
    # answering it with this run's approvals is the failure. This is the only guard on
    # that state: run_record.set_phase does not refuse the phase change, so a record
    # arrives here in this state whenever a run forgot to record its tree.
    #
    # Everything that matches the record is denied, reads included, and that is the
    # point: the run cannot spend an approval it may not own, and it cannot dig itself
    # out either, since the set_worktree call the message asks for is itself a tool
    # call this branch denies. So the message names the way out that does not go
    # through the gate, which is the two typed words.
    #
    # In the spec phase the record is standing in the main checkout on purpose, while it
    # reads and drafts, and it only counts as claiming that tree once it can grant
    # something. A plain read there is no reason to deny it, and denying it was half of
    # the 2026-10-19 deadlock: the run could not even read to find its way out. So a spec
    # record denies only a call that writes a file or classifies as a gated class, which
    # is the call that could spend an approval. Build and report still deny everything.
    # Every open record this session owns. find_for answers nothing when a session owns a
    # stale record and a fresh one and the call stands in neither tree, and the fences on
    # the gate's own code and the store writers sat behind a matched record, so a leftover
    # switched them off for the run beside it. They hold whenever the session owns any.
    mine = run_record.session_records(session) if session and session != "none" else []
    fenced = rec or (mine[0] if mine else {})
    # A session recorded as a desk holds no run, so none of the fences keyed on `fenced` apply
    # to it, and it is the one session that talks to stations. Nothing it can run may write a
    # marker, which is what lets a station take its relayed "granted" as a signal to retry.
    desk = (not fenced) and session not in (None, "", "none") and bool(
        run_record.desk_session_concern(session))

    if rec and run_record.needs_a_worktree(rec) and _claims_this_call(rec, tool, tool_input, cwd):
        return 2, ("Denied: AB#%s is at phase %r with no worktree recorded, so this "
                   "call matched it only by falling back to %s, the main checkout, and "
                   "I cannot tell whether the call is the run's or Jon's. Everything "
                   "under that path is denied until the record says which tree the run "
                   "owns. Type pause and then release %s to clear it, and have the run "
                   "record its worktree with run_record.set_worktree next time it cuts "
                   "one." % (rec.get("item"), rec.get("phase"), rec.get("repo"),
                             rec.get("item")))

    if tool in WRITE_TOOLS:
        target = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        if target and action_class.under_marker_store(target, cwd):
            return 2, ("Denied: that path resolves inside the marker store. "
                       "Approvals are not writable by the loop.")
        if target and (fenced or desk):
            if action_class.under_desk_tooling(target, cwd):
                return 2, ("Denied: that path resolves inside %sthe desk's own "
                           "code, which holds the wrappers the desk runs. Neither a run nor "
                           "the desk builds it."
                           % ("%s, " % action_class.DESK_TOOLING_WHERE
                              if action_class.DESK_TOOLING_WHERE else ""))
            if action_class.under_tooling_dir(target, cwd):
                return 2, ("Denied: that path resolves inside %s, the repository checkout "
                           "or its installed copy. A run cannot change its own gate."
                           % action_class.WORK_TOOLING_LABEL)
            if action_class.is_settings_file(target, cwd):
                return 2, ("Denied: that path resolves to the settings file that installs "
                           "the gate (settings.json). A run cannot change its own gate.")
            if action_class.is_site_file(target, cwd):
                return 2, ("Denied: that path resolves inside a Python site directory, or is a "
                           ".pth, sitecustomize.py or usercustomize.py file, which loads inside "
                           "every gate hook. A run cannot change its own gate.")
            other = someone_elses_tree(target, cwd, fenced, session) if fenced else None
            if other:
                return 2, ("Denied: that path is inside AB#%s's worktree at %s. Stay in "
                           "your own tree." % (other.get("item"),
                                               run_record.tree(other)))
        return 0, ""

    if tool in ("Bash", "PowerShell"):
        command = str(tool_input.get("command", "") or "")
        if fenced:
            try:
                reason = _reaches_the_stores_internals(command, cwd, fenced)
            except (OSError, ValueError, RuntimeError) as exc:
                reason = "a path in that command cannot be resolved (%s)" % str(exc)[:60]
            if reason:
                return 2, ("Denied: %s. A run cannot reach the code that writes the "
                           "approval, declaration and binding files." % reason)
            if repoints_a_remote(command):
                return 2, ("Denied: that command changes where a git remote points. The "
                           "branch policies a run is held to are measured against its "
                           "origin, so a run does not repoint one; Jon does that himself.")
        if desk:
            reason = _desk_reaches_the_markers(command, cwd)
            if reason:
                return 2, ("Denied: %s. The desk cannot write an approval marker; only Jon's "
                           "typed word does." % reason)
        if marker_store_write(command, cwd):
            return 2, ("Denied: that command names a path inside the run record or the "
                       "marker store. Neither is writable by the loop, since a gate that "
                       "reads what the loop writes is a gate the loop can open. Reading "
                       "one of those files is fine; this is not a read.")
        for target in write_targets(command, cwd, desk=desk):
            if action_class.under_marker_store(target, cwd):
                return 2, ("Denied: that command writes into the run record or the marker "
                           "store. Neither is writable by the loop, since a gate that "
                           "reads what the loop writes is a gate the loop can open.")
            if (fenced or desk) and protected_target(target, cwd):
                return 2, ("Denied: that command writes to the work tooling directory, the "
                           "settings file that installs the gate, or a Python site directory. "
                           "A run cannot change its own gate.")
            other = someone_elses_tree(target, cwd, fenced, session)
            if other:
                return 2, ("Denied: that command writes inside AB#%s's worktree at %s. "
                           "Stay in your own tree." % (other.get("item"),
                                                       run_record.tree(other)))

    # cwd is passed so a script named by a relative path can be read. Without it the
    # gate saw only the command line, and a deploy script holding the production host
    # inside itself classified as nothing at all.
    # With no run behind the call nothing is gated for it, so it pays for no catalog lookup.
    klass, preprod = action_class.classify_detail(
        tool, tool_input, cwd,
        run_record.bound_concern((rec or {}).get("item")) if rec else None,
        lookups=bool(rec), worktree=(rec or {}).get("worktree"))
    if klass is None:
        return 0, ""

    # Checked before any class, because this is not about permission. An interactive
    # sign-in does not fail, it waits, and a run that reached one while Jon was away
    # would sit there until something else timed out with nothing reported. Only a run
    # is stopped: Jon typing az login himself is the fix rather than the problem.
    if rec:
        waiting = action_class.needs_a_person(tool, tool_input)
        if waiting:
            return 2, ("Denied: %s. Stop, post the blocked ping naming what expired, "
                       "and wait. Do not retry, do not work around it, and do not run "
                       "it with a device code either; that waits too." % waiting)

    if klass == "salesforce-write":
        return 2, ("Denied: the Salesforce CLI is read only here, by construction rather "
                   "than by permission. There is no approval word for this one. Reads run "
                   "normally, so use sf data query, sf sobject describe, sf data export or "
                   "sf org display. If a write is genuinely needed, Jon runs it himself.")

    if not rec and run_record.owns_only_finished(session):
        return 2, ("Denied: this run has finished; start a new one. A session whose run is "
                   "over does not get the freedom of a session with no run at all.")

    # No record matched but this session owns unfinished ones: it has more than one, and the
    # call stands in none of their trees, so there is no telling whose it is. That is not Jon
    # at the keyboard either, so a gated call is refused until it runs from inside one.
    # Stale ones count, the same as they do for the session match in owning_run.
    if not rec and mine:
        return 2, ("Denied: this session owns more than one run; run it from inside that "
                   "run's worktree.")

    if klass == "default-branch-push":
        if not rec:
            # Nobody is working unattended, so this is Jon pushing his own branch.
            return 0, ""
        code, message = _push_decision(str(tool_input.get("command", "") or ""), rec, cwd)
        if code:
            return code, message
        # The push is allowed, but it does not answer for the rest of the call. It outranks
        # azure-mutate and prod-write, so a git line in a deploy script used to stand in for
        # the deploy and the whole call ran with no word. Classify again without it and
        # carry on with whatever else the call does.
        klass, preprod = action_class.classify_detail(
            tool, tool_input, cwd, run_record.bound_concern(rec.get("item")),
            lookups=True, worktree=rec.get("worktree"), skip=("default-branch-push",))
        if klass is None:
            return 0, ""

    if item is None:
        item = rec.get("item")
    if item is None:
        # No run means no loop is acting unattended; this is Jon at the keyboard.
        return 0, ""

    if klass == "preprod-write":
        # No word for this one: the catalog closure shows no report-facing reader, or the
        # run's concern declares the schema pre-production. The record keeps what went
        # through so the desk and the report can show it. A failed write of that note
        # must not turn an allowed call into a denial.
        try:
            run_record.add_preprod_write(item, preprod)
        except Exception:
            pass
        return 0, ""

    if has_marker(item, klass, session):
        return 0, ""

    try:
        run_record.set_pending(item, klass, tool_input.get("command", tool))
    except Exception:
        pass

    return 2, ("Denied: %s on AB#%s needs approval. Type the single word approve "
               "to grant it, along with everything else this run said it would need, "
               "for this session, or type approve %s in the desk.%s"
               % (klass, item, item, _readers_note(preprod)))


def _writing_the_live_store_is_deliberate():
    """Say, for this process, that it means to write the live state store.

    This hook writes the live store on every denial, through set_pending, which is
    what the typed word later reads to know which class was waiting. It is started with an
    environment it does not choose, so it says so itself rather than anything guessing
    from the outside which process this is.

    Called from main and never at import. Setting it at import handed the opt-in to
    whatever imported this module, which is how a probe that was not pytest wrote real
    approval markers into the live store twice while every fence reported nothing to
    stop.
    """
    # Assigned, never defaulted. setdefault deferred to whatever the parent process
    # happened to carry, so an inherited WORK_STATE_REAL of 0 made this hook refuse its
    # own writes and fail with no output at all, which reads as the word having been
    # typed and granted nothing.
    os.environ["WORK_STATE_REAL"] = "1"


# Well inside the 45 second hook timeout in settings.json. A hook the harness kills on its
# timeout is an error rather than a denial, which lets the call run, so the gate stops
# itself first and refuses.
DECIDE_BUDGET = 30


def decide_within(payload, budget=DECIDE_BUDGET):
    """decide, refused when it raises or when it has not answered inside the budget.

    decide runs on a worker thread so the wait can end on time. A thread cannot be
    stopped, so the caller exits the process once this returns.
    """
    import threading
    box = {}

    def work():
        try:
            box["answer"] = decide(payload)
        except Exception as err:
            box["error"] = err

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    worker.join(budget)
    if "answer" in box:
        return box["answer"]
    if "error" in box:
        err = box["error"]
        if isinstance(err, siteconfig.SiteConfigError):
            return 2, "Denied: " + siteconfig.repair_message(err)
        return 2, ("Denied: the gate could not decide this call (%s: %s), so it is "
                   "refused. Fix the gate or run the command yourself."
                   % (type(err).__name__, err))
    return 2, ("Denied: the gate could not decide this call within %s seconds, so it is "
               "refused rather than left to the hook timeout. Shorten the command or run "
               "it yourself." % budget)


def main():
    _writing_the_live_store_is_deliberate()
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        sys.exit(0)
    # Anything that goes wrong past this point denies. decide used to raise on a
    # tool_input whose command was a list rather than a string, and an exception here
    # exits 1, which the harness reads as a hook that failed rather than a call that
    # was refused, so the tool ran. Failing closed is the only safe direction, and that
    # includes running out of time.
    code, message = decide_within(payload)
    if code == 2:
        print(message, file=sys.stderr)
    # The worker is a daemon thread, so one still running past its budget does not hold
    # the process open.
    sys.exit(code)


if __name__ == "__main__":
    main()
