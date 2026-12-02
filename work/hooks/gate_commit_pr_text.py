"""PreToolUse hook on Bash. Checks the text of a git commit or a pull request before the
command runs.

The message is read out of the command the way the shell would hand it over: the -m values,
a here-document, a file named with -F, a $(cat file), and for az repos pr the title, the
description and the merge commit message. Every repository gets the general rules: no
co-author or generated-with line, nothing the tone lint blocks, and one paragraph to a
line. A pull request command is also refused a reviewer, a vote and a policy override,
which are Jon's.

A stricter set applies only to the repositories the site names: a 72 character subject
that starts with an imperative verb and carries the work item token once at the start, a
short body, a pull request description of a sentence or two, and a pull request that
targets master and is not stacked on another branch. A repository is strict when the
folder is one of commit_text.strict_clones or sits under one, when its origin ends in
/_git/ and the folder name of one of those clones, or when a pull request command names
it with --repository, by that folder name or by one of commit_text.strict_repo_ids. The
ids are listed in the same order as the clones, so a command that names an id is checked
against the clone in the same place. A machine with no site file names none, and only the
general rules run there.

A site file that is there and damaged must not stop a commit. The general rules still run,
no repository is strict, and one line on stderr says so. The same holds when siteconfig
cannot be imported at all. The tone lint is looked for in the scripts folder siteconfig
names, and without it a short list of patterns kept here stands in.

Started with --commit-msg-file and a path it checks a message file instead of a command,
which is how a commit-msg hook calls it.
"""

import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

# A check that dies stops every commit on the machine, so nothing about the site is allowed
# to raise here. strict_site says once what went wrong.
try:
    import siteconfig  # noqa: E402
    _SITE_PROBLEM = None
except Exception as _exc:  # noqa: BLE001
    siteconfig = None
    _SITE_PROBLEM = "siteconfig.py could not be imported: %s" % (_exc,)

HEREDOC = re.compile(r"(<<-?\s*(['\"]?)([\w.-]+)\2)([^\n]*)\n(.*?)\n[ \t]*\3[ \t]*(?=\n|$)", re.S)
CAT_HEREDOC = re.compile(r"\$\(\s*cat\s+(__HEREDOC_\d+__)\s*\)")
CAT_FILE = re.compile(r"\$\(\s*(?:cat\s+|<\s*)(?:'([^']*)'|\"([^\"]*)\"|([^\s)'\"]+))\s*\)")
PLACEHOLDER = "__HEREDOC_%d__"
FILE_PLACEHOLDER = "__CATFILE_%d__"
AB = re.compile(r"AB#\d+")
AB_START = re.compile(r"^AB#\d+:? (?=\S)")
TASK = re.compile(r"\btask\s*#?\s*\d{4,6}\b", re.I)
PREFIX = re.compile(r"^(?:fixup|squash|amend)! ")
FIRST_WORD = re.compile(r"^([A-Z][a-z]+)\b")
NUMBER_TOKEN = re.compile(r"^\d[\d,.:/-]*(?:%|[A-Za-z]{1,3})?$")
ATTRIBUTION = re.compile(r"co-?authored?-by|generated[- ](?:with|by)|signed-off-by|\bAI[- ](?:generated|assisted|written|authored|assistants?)\b"
                         r"|\b(?:with|by) the assistant\b|(?<![\\/.~])\bClaude\b(?!\.(?:local\.)?md)", re.I)
FILE_NAMES = re.compile(r"\bCLAUDE(?:\.local)?\.md\b|~?/?\.claude(?=/|\b)", re.I)
SECTION = re.compile(r"^\W*(?:summary|test plan|tests?|testing|verification|verified|changes|what changed|why|notes?|checklist|context)\W*$", re.I | re.M)
TABLE = re.compile(r"^\s*\|.*\|\s*$", re.M)
FENCE = re.compile(r"^\s*(?:```|~~~)", re.M)
RULE = re.compile(r"^\s*(?:-{3,}|_{3,}|\*{3,})\s*$", re.M)
GIT_SUBJECTS = ("Merge branch", "Merge remote-tracking branch", "Merge pull request", "Merged PR", 'Revert "')
ED_OK = {"Seed", "Feed", "Embed", "Speed", "Shed", "Need", "Exceed", "Proceed", "Succeed", "Bleed", "Shred", "Wed", "Bed"}
ING_OK = {"Bring", "Ring", "Sing", "String", "Spring", "Swing", "Ping", "Sting", "Wring", "Cling", "Fling", "Sling"}
S_OK = {"Focus", "Alias", "Bias", "Canvas", "Atlas"}
NOT_VERBS = {"The", "This", "That", "These", "Those", "A", "An", "It", "Some", "Initial", "Misc", "Minor", "Small", "New", "More", "Various", "Wip"}
FALLBACK = [(r"\u2014|\u2015", "em dash"), (r"^\s*[-*+]\s+\S", "bullet list"), (r"^\s*\d+[.)]\s+\S", "numbered list"),
            (r"^\s*#{1,6}\s+\S", "heading"), (r"^\s*>", "blockquote bar"), (r"\*\*[^*\n]+\*\*", "bold emphasis"),
            (r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", "emoji")]
GIT_GLOBAL_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env"}
COMMIT_UNRECOVERABLE = {"--reuse-message", "--reedit-message", "--fixup", "--squash", "--template"}
COMMIT_VALUE = {"--message", "--file", "--author", "--date", "--cleanup", "--trailer", "--pathspec-from-file"}
REVIEWER_FLAGS = ("--reviewers", "--optional-reviewers", "--required-reviewers")
SHELLS = {"bash", "sh", "zsh", "dash", "bash.exe", "sh.exe"}
INLINE = "write the title and description inline so they can be checked"

_SITE_WARNED = False


def _site_note(why):
    """Say once on stderr that the site could not be read, so no repository is strict."""
    global _SITE_WARNED
    if not _SITE_WARNED:
        _SITE_WARNED = True
        print("Note: the site file could not be read, so no repository got the stricter rules and only the general rules ran: %s"
              % " ".join(str(why).split()), file=sys.stderr)


def strict_site():
    """The clones and the repository ids the stricter rules apply to, as (clones, ids).

    Both are empty with no site file, which is the hobby install. A site file that is there
    and damaged gives none either, with one line on stderr, because the general rules must
    still run and a commit must not be refused for a file that has nothing to do with it.
    The ids come back in lower case, which is how they are compared.
    """
    if siteconfig is None:
        _site_note(_SITE_PROBLEM)
        return (), ()
    try:
        clones = siteconfig.get("commit_text.strict_clones", [])
        ids = siteconfig.get("commit_text.strict_repo_ids", [])
    except Exception as exc:  # noqa: BLE001
        _site_note(exc)
        return (), ()
    for key, value in (("strict_clones", clones), ("strict_repo_ids", ids)):
        if value is not None and not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
            _site_note("commit_text.%s must be a list of strings" % key)
            return (), ()
    return (tuple(c.strip() for c in clones or [] if c.strip()),
            tuple(i.strip().lower() for i in ids or [] if i.strip()))


def clone_name(clone):
    """The folder name of a strict clone, which is the name its repository goes by."""
    return os.path.basename(clone.replace("\\", "/").rstrip("/"))


def tone_dir():
    """The scripts folder the tone lint is installed in, or None when nobody can say."""
    try:
        return str(siteconfig.scripts_dir())
    except Exception:  # noqa: BLE001
        return None


def tone(text):
    text = FILE_NAMES.sub("the project file", text)
    try:
        folder = tone_dir()
        if folder is None:
            raise ImportError("the scripts folder is not known")
        sys.path.insert(0, folder)
        from ai_tone import scan, BLOCK
        findings = scan(text, mode="prose")
        return [f"{label} at line {ln}: {excerpt}" for sev, ln, label, excerpt in findings if sev == BLOCK]
    except Exception:
        return [f"{label}: {m.group(0)[:60]}" for pat, label in FALLBACK for m in [re.search(pat, text, re.M)] if m]


def sentences(text):
    return [s for s in re.split(r"(?<=[.!?])\s+", text.replace("\n", " ").strip()) if re.search("[A-Za-z]", s)]


def word_count(text):
    return len(text.split())


def number_count(text):
    return sum(1 for tok in text.split() if NUMBER_TOKEN.match(tok.strip("\"'()[]{}<>,.;:!?")))


def imperative(word):
    if word in NOT_VERBS:
        return False
    if word.endswith("ed"):
        return word in ED_OK
    if word.endswith("ing"):
        return word in ING_OK
    if word.endswith("s") and not word.endswith("ss"):
        return word in S_OK
    return True


def attribution_reasons(text):
    found = ATTRIBUTION.search(text)
    return [f"the text carries a co-author, generated-with or tooling mention ({found.group(0)}); remove it"] if found else []


def subject_reasons(subject, kind, strict):
    out = attribution_reasons(subject) + tone(subject)
    if not strict:
        return out
    if len(subject) > 72:
        out.append(f"the {kind} is {len(subject)} characters and the limit is 72")
    text = PREFIX.sub("", subject)
    hits = AB.findall(text)
    if len(hits) > 1 or (hits and not AB_START.match(text)):
        out.append(f"the work item token belongs once at the start of the {kind}, as AB#95173 Add the thing")
    if TASK.search(text):
        out.append(f"the {kind} names a bare task number; write it as AB#<id> at the start or leave it out")
    rest = AB_START.sub("", text)
    first = FIRST_WORD.match(rest)
    if not first or not imperative(first.group(1)):
        shown = rest.split()[0][:30] if rest.split() else "nothing"
        out.append(f"the {kind} must start with a capitalised imperative verb such as Add or Fix, not {shown}")
    return out


def wrapped(body):
    run = 0
    for line in body.split("\n"):
        run = run + 1 if line.strip() else 0
        if run > 1:
            return True
    return False


def body_reasons(body, strict):
    if not body.strip():
        return []
    out = attribution_reasons(body) + tone(body)
    if wrapped(body):
        out.append("a body paragraph spans more than one line; one paragraph is one line")
    if not strict:
        return out
    sents = sentences(body)
    if len(sents) > 4:
        out.append(f"the body has {len(sents)} sentences and the limit is four")
    if word_count(body) > 90:
        out.append(f"the body has {word_count(body)} words and the limit is 90")
    long = [s for s in sents if word_count(s) > 25]
    if long:
        out.append(f"a sentence runs {word_count(long[0])} words and the limit is 25: {long[0][:60]}")
    if AB.search(body) or TASK.search(body):
        out.append("the work item token belongs only at the start of the subject, not in the body")
    return out


def commit_reasons(message, strict=True, file_mode=False):
    lines = message.strip("\n").split("\n")
    subject = lines[0].rstrip()
    body = "\n".join(lines[1:]).strip("\n")
    out = [] if file_mode and subject.startswith(GIT_SUBJECTS) else subject_reasons(subject, "subject", strict)
    return out + body_reasons(body, strict)


def description_reasons(text, strict):
    if not text.strip():
        return [], []
    out = attribution_reasons(text) + tone(text)
    if not strict:
        return out, []
    if word_count(text) > 150:
        out.append(f"the description has {word_count(text)} words; the team writes a sentence or two, with 150 as the hard limit")
    if len(text) > 1000:
        out.append(f"the description is {len(text)} characters and the limit is 1000")
    if number_count(text) > 3:
        out.append(f"the description carries {number_count(text)} numbers and the limit is three; keep the evidence for the review thread")
    for pat, label in ((FENCE, "a fenced code block"), (TABLE, "a table"), (SECTION, "a Summary or Test plan style section"), (RULE, "a footer rule")):
        if pat.search(text):
            out.append(f"the description holds {label}, which the team does not write")
    if AB.search(text) or TASK.search(text):
        out.append("the work item token belongs in the title only, not the description")
    warns = []
    if len(sentences(text)) > 2:
        warns.append(f"the description has {len(sentences(text))} sentences; the team writes one or two")
    return out, warns


def read_file(path, cwd):
    try:
        with open(os.path.join(cwd, os.path.expanduser(path)), encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def recover(value, bodies, files, cwd):
    if value.startswith("@"):
        return read_file(value[1:].strip("'\""), cwd)
    if "$" in value:
        return None
    for k, path in enumerate(files):
        if FILE_PLACEHOLDER % k in value:
            text = read_file(path, cwd)
            if text is None:
                return None
            value = value.replace(FILE_PLACEHOLDER % k, text)
    for k, body in enumerate(bodies):
        value = value.replace(PLACEHOLDER % k, body)
    return value


def prepare(command):
    bodies, files = [], []

    def swap(match):
        bodies.append(match.group(5))
        return " %s %s" % (PLACEHOLDER % (len(bodies) - 1), match.group(4))

    def swap_file(match):
        files.append(next(g for g in match.groups() if g is not None))
        return FILE_PLACEHOLDER % (len(files) - 1)

    text = CAT_FILE.sub(swap_file, CAT_HEREDOC.sub(r"\1", HEREDOC.sub(swap, command)))
    out, quote, i = [], "", 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and quote != "'" and i + 1 < len(text):
            out.append(" " if text[i + 1] == "\n" else text[i:i + 2])
            i += 2
            continue
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "\n":
            ch = ";"
        out.append(ch)
        i += 1
    return "".join(out), bodies, files


def tokens(text):
    lex = shlex.shlex(text, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    return list(lex)


def segments(toks):
    seg, skip = [], False
    for tok in toks:
        if skip:
            skip = False
            continue
        if tok and all(c in ";&|()<>" for c in tok):
            if "<" in tok or ">" in tok:
                skip = True
                continue
            if seg:
                yield seg
            seg = []
            continue
        seg.append(tok)
    if seg:
        yield seg


def program(seg):
    i, wrapper = 0, False
    while i < len(seg):
        tok = seg[i]
        if tok in ("env", "command"):
            wrapper = True
        elif wrapper and tok == "-u":
            i += 1
        elif not (re.match(r"^[A-Za-z_]\w*=", tok) or (wrapper and tok.startswith("-"))):
            break
        i += 1
    return seg[i:]


def shell_script(seg):
    for k, tok in enumerate(seg[1:-1], 1):
        if re.match(r"^-[A-Za-z]*c[A-Za-z]*$", tok):
            return seg[k + 1]
    return None


def git_subcommand(args, cwd):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] == "-C" and i + 1 < len(args):
            cwd = os.path.join(cwd, args[i + 1])
        i += 2 if args[i] in GIT_GLOBAL_VALUE else 1
    return (args[i], args[i + 1:], cwd) if i < len(args) else ("", [], cwd)


def parse_commit(args):
    msgs, file, noverify, lost, extra, i = [], None, False, False, [], 0
    while i < len(args):
        tok = args[i]
        i += 1
        if tok == "--":
            break
        if not tok.startswith("-"):
            extra.append(tok)
        if tok.startswith("--"):
            name, eq, val = tok.partition("=")
            lost = lost or name in COMMIT_UNRECOVERABLE
            noverify = noverify or name == "--no-verify"
            if name in COMMIT_VALUE or name in COMMIT_UNRECOVERABLE:
                if not eq:
                    val, i = (args[i] if i < len(args) else ""), i + 1
                if name in ("--message", "--trailer"):
                    msgs.append(val)
                elif name == "--file":
                    file = val
            continue
        if tok.startswith("-") and len(tok) > 1:
            for j, ch in enumerate(tok[1:]):
                if ch == "u":
                    break
                lost = lost or ch in "Cct"
                noverify = noverify or ch == "n"
                if ch in "mFCct":
                    val = tok[j + 2:]
                    if not val:
                        val, i = (args[i] if i < len(args) else ""), i + 1
                    if ch == "m":
                        msgs.append(val)
                    elif ch == "F":
                        file = val
                    break
    return msgs, file, noverify, lost, extra


def fed_body(bodies, extra):
    fed = [bodies[int(m.group(1))] for t in extra for m in [re.fullmatch(r"__HEREDOC_(\d+)__", t)] if m]
    if fed:
        return fed[0]
    return bodies[0] if len(bodies) == 1 else None


def check_commit(args, bodies, files, cwd, strict):
    msgs, file, noverify, lost, extra = parse_commit(args)
    out = ["the commit passes --no-verify, which skips the commit-msg hook; drop it"] if noverify else []
    if lost:
        return out
    message = recover("\n\n".join(msgs), bodies, files, cwd) if msgs else None
    if file == "-":
        message = fed_body(bodies, extra)
    elif file is not None:
        message = read_file(file, cwd)
    return out + (commit_reasons(message, strict) if message else [])


def parse_az(args):
    positional, opts, current = [], {}, None
    for tok in args:
        if re.match(r"^-{1,2}[A-Za-z]", tok):
            name, eq, val = tok.partition("=")
            current = name
            opts.setdefault(name, [])
            if eq:
                opts[name].append(val)
                current = None
        elif current is not None:
            opts[current].append(tok)
        else:
            positional.append(tok)
    return positional, opts


def opt(opts, *names):
    for name in names:
        if name in opts:
            return opts[name]
    return None


def git(cwd, *args):
    done = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=5)
    return done.stdout.strip() if done.returncode == 0 else None


def strict_clone(cwd):
    """The strict clone a folder belongs to, as the site names it, or None.

    The folder is one of the clones or sits under one, or its origin ends in /_git/ and a
    clone's folder name. With no clone named nothing can match, so git is not asked.
    """
    clones, _ = strict_site()
    if not clones:
        return None
    norm = os.path.normcase(os.path.abspath(cwd)).replace("\\", "/")
    for clone in clones:
        base = os.path.normcase(clone).replace("\\", "/").rstrip("/")
        if norm == base or norm.startswith(base + "/"):
            return clone
    try:
        url = git(cwd, "config", "--get", "remote.origin.url") or ""
    except (OSError, subprocess.SubprocessError):
        return None
    for clone in clones:
        name = clone_name(clone)
        if name and re.search(r"/_git/%s/?$" % re.escape(name), url, re.I):
            return clone
    return None


def is_strict(cwd):
    return strict_clone(cwd) is not None


def short(branch):
    return re.sub(r"^refs/heads/", "", branch or "")


def stale_note(gitdir, now=None):
    stamp = git(gitdir, "log", "-1", "--format=%ct", "origin/master")
    hours = ((now or time.time()) - int(stamp)) / 3600 if stamp and stamp.isdigit() else 0
    return f" The last commit on origin/master is {hours:.0f} hours old, so the local refs may be behind." if hours > 24 else ""


def stacked_on(gitdir, source):
    refs = (git(gitdir, "for-each-ref", "--format=%(refname:short)", "refs/remotes/origin") or "").split()
    others = [r for r in refs if r not in ("origin/HEAD", "origin/master", "origin/" + source)]
    src = "origin/" + source if "origin/" + source in refs else source
    own = git(gitdir, "rev-list", "origin/master.." + src)
    if own is None:
        return [], f"could not list the commits of {src}, so the stacking check was skipped"
    own = set(own.split())
    if not own:
        return [], ""
    exclusive = set((git(gitdir, "rev-list", src, "^origin/master", *["^" + r for r in others]) or "").split())
    shared = sorted(own - exclusive)
    if not shared:
        return [], ""
    holders = (git(gitdir, "for-each-ref", "--contains", shared[0], "--format=%(refname:short)", "refs/remotes/origin") or "").split()
    return [h for h in holders if h in others and git(gitdir, "merge-base", "--is-ancestor", src, h) is None], ""


def named_strict(opts):
    """Whether --repository names a strict repository, and the clone that goes with it.

    The repository is named by one of the site's ids or by a strict clone's folder name.
    An id goes with the clone in the same place in the site's list, or with the first
    clone when the list is shorter. The clone is None when the site names ids and no clone.
    """
    clones, ids = strict_site()
    repo = (opt(opts, "--repository", "-r") or [""])[0]
    if repo.lower() in ids:
        place = ids.index(repo.lower())
        return True, (clones[place] if place < len(clones) else (clones[0] if clones else None))
    for clone in clones:
        name = clone_name(clone)
        if name and re.search(r"(?:^|/)%s/?$" % re.escape(name), repo, re.I):
            return True, clone
    return False, None


def branch_reasons(opts, cwd):
    out, warns = [], []
    here = strict_clone(cwd)
    clone = here or named_strict(opts)[1] or (strict_site()[0] or (None,))[0]
    gitdir = cwd if here or clone is None else clone
    target = short((opt(opts, "--target-branch", "-t") or ["master"])[0])
    if target != "master":
        whose = f"every {clone_name(clone)} pull request" if clone else "every pull request to this repository"
        out.append(f"the target branch is {target}; {whose} targets master")
    source = short((opt(opts, "--source-branch", "-s") or [git(gitdir, "rev-parse", "--abbrev-ref", "HEAD") or ""])[0])
    if not source or source == "HEAD":
        return out, ["could not tell the source branch, so the stacking check was skipped"]
    holders, note = stacked_on(gitdir, source)
    if note:
        warns.append(note)
    elif holders:
        out.append(f"{source} is stacked on {', '.join(holders)}: its commits are already on that branch. Run git fetch origin first; "
                   f"if it is still stacked, rebase onto origin/master or wait for that pull request to merge.{stale_note(gitdir)}")
    return out, warns


def mechanics_reasons(sub, positional, opts, cwd, strict):
    if sub == "set-vote" or (sub == "reviewer" and positional[1:2] == ["add"]):
        return [f"az repos pr {sub} {' '.join(positional[1:2])} is never run by an agent; reviewers and votes are Jon's"], []
    if sub not in ("create", "update"):
        return [], []
    out = []
    if any(flag in opts for flag in REVIEWER_FLAGS):
        out.append("no agent adds a reviewer to a pull request; drop the reviewers flag and leave that to Jon")
    if "--auto-complete" in opts and [v.lower() for v in opts["--auto-complete"]] != ["false"]:
        missing = [f for f in ("--squash", "--delete-source-branch", "--transition-work-items")
                   if [v.lower() for v in opts.get(f, [])] != ["true"]]
        if missing:
            out.append("--auto-complete replaces the completion options, so pass "
                       + ", ".join(f"{f} true" for f in missing) + " in the same call")
    for flag in ("--bypass-policy",):
        if flag in opts and [v.lower() for v in opts[flag]] != ["false"]:
            out.append(f"{flag} is not allowed; the pull request completes when Jon completes it")
    if sub != "create" or not strict:
        return out, []
    try:
        found, warns = branch_reasons(opts, cwd)
        return out + found, warns
    except (OSError, subprocess.SubprocessError) as err:
        return out, [f"git was not available for the branch checks ({type(err).__name__}), so they were skipped"]


def check_az(args, bodies, files, cwd):
    positional, opts = parse_az(args)
    sub = positional[0] if positional else ""
    strict = named_strict(opts)[0] or is_strict(cwd)
    out, warns = mechanics_reasons(sub, positional, opts, cwd, strict)
    if sub not in ("create", "update"):
        return out, warns
    title = recover((opt(opts, "--title") or [""])[0], bodies, files, cwd)
    description = recover("\n".join(opt(opts, "--description", "-d") or []), bodies, files, cwd)
    merge = recover((opt(opts, "--merge-commit-message") or [""])[0], bodies, files, cwd)
    if None in (title, description, merge):
        return out + [INLINE], warns
    if title:
        out += subject_reasons(title, "title", strict)
    reasons, soft = description_reasons(description, strict)
    if merge:
        reasons += commit_reasons(merge, strict)
    return out + reasons, warns + soft


def check_text(command, cwd, bodies, files, depth):
    try:
        text, found_bodies, found_files = prepare(command)
        toks = tokens(text)
    except ValueError:
        return [], ["could not parse the command text, so the commit and pull request text rules were skipped"]
    bodies, files = bodies + found_bodies, files + found_files
    reasons, warns = [], []
    for seg in segments(toks):
        seg = program(seg)
        if not seg:
            continue
        name = os.path.basename(seg[0]).lower()
        if name in ("git", "git.exe"):
            sub, rest, here = git_subcommand(seg[1:], cwd)
            if sub == "commit":
                reasons += check_commit(rest, bodies, files, here, is_strict(here))
        elif seg[:3] == ["az", "repos", "pr"]:
            found, soft = check_az(seg[3:], bodies, files, cwd)
            reasons += found
            warns += soft
        elif name in SHELLS and depth < 2 and shell_script(seg) is not None:
            found, soft = check_text(shell_script(seg), cwd, bodies, files, depth + 1)
            reasons += found
            warns += soft
    return reasons, warns


def clean_message_file(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    text = text.split("# ------------------------ >8 ------------------------")[0]
    return "\n".join(line for line in text.split("\n") if not line.startswith("#"))


def report(reasons, warns):
    for reason in reasons:
        print("Denied: " + reason, file=sys.stderr)
    for warn in warns:
        print("Note: " + warn, file=sys.stderr)


def main(argv):
    if len(argv) == 2 and argv[0] == "--commit-msg-file":
        reasons = commit_reasons(clean_message_file(argv[1]), is_strict(os.getcwd()), file_mode=True)
        report(reasons, [])
        return 1 if reasons else 0
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    command = (payload.get("tool_input") or {}).get("command")
    if payload.get("tool_name") != "Bash" or not isinstance(command, str):
        return 0
    if not re.search(r"\bcommit\b|\baz\b", command):
        return 0
    reasons, warns = check_text(command, payload.get("cwd") or os.getcwd(), [], [], 0)
    report(reasons, warns)
    return 2 if reasons else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
