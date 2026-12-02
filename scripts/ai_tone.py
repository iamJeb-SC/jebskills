"""Shared AI-tone rules.

One ban list, two consumers: the PostToolUse lint hook that watches file writes and
the ADO comment poster. Keeping the rules in one module means a phrase added here is
enforced on both paths at once.

Severity BLOCK means the text is wrong and must be rewritten. Severity WARN means the
phrase is usually a tell but has legitimate technical uses, so it is surfaced for a
judgement call rather than rejected outright.

Most rules read the text alone and apply everywhere. A stricter set for comments and
short documents applies only inside the repositories the site file names in
tone.strict_repos. A machine with no site file names none, so there only the general
rules run.
"""

import os
import re
import sys

BLOCK = "BLOCK"
WARN = "WARN"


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


# A lint that dies stops every file write on the machine, so nothing about the site is
# allowed to raise here. With no site config beside the script the general rules run and
# no repository is strict. A site config that is there and cannot be imported is treated
# the same way, and _site_unreadable says so once.
try:
    _siteconfig = _load_siteconfig()
    _SITE_PROBLEM = None
except Exception as exc:  # noqa: BLE001
    _siteconfig = None
    _SITE_PROBLEM = "siteconfig.py could not be imported: %s" % (exc,)

# Punctuation and typography that never belongs in written work here.
TYPOGRAPHY = [
    (BLOCK, "—", "em dash"),
    (BLOCK, "―", "horizontal bar"),
    (BLOCK, "– ", "en dash used as punctuation (ranges like 2026-2027 are fine)"),
]

EMOJI = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF⬀-⯿️]"
)

# Any hint that the text was machine written. Two lists rather than one, because a
# tool's name and a claim of authorship are different things once the file is code.
#
# TOOL_NAMES is the product name on its own. In prose it is always an authorship claim
# and blocks. In code it often is not: the desk skill generates a terminal launch line
# and its tests assert on it, so both files legitimately need the word and had to be
# written with a placeholder and substituted through the shell. There it warns, which
# still puts the line in front of a reader without stopping the write.
TOOL_NAMES = [
    # Not preceded by a path separator or a dot, so a literal filesystem path
    # such as the user's own dot-directory is not read as an authorship claim.
    r"(?<![\\/.])\bClaude\b",
    r"\bAnthropic\b",
    r"\bChatGPT\b",
    r"\bCopilot\b",
    r"\bLLM\b",
]

# AUTHORSHIP is a claim that something was machine written. It blocks everywhere,
# code included, because a comment or a trailer saying so is exactly what the rule
# exists to keep out of anything that outlives the session.
AUTHORSHIP = [
    r"\bAI[- ](?:assisted|generated|written|authored)\b",
    r"\bgenerated (?:with|by) \w",
    r"Co-Authored-By",
    r"\bas an AI\b",
]

ATTRIBUTION = TOOL_NAMES + AUTHORSHIP

# Phrases that read as machine written. High confidence, so they block.
SLOP_BLOCK = [
    r"\bdelve[sd]?\b",
    r"\btapestry\b",
    r"\b(?:a|is a|stands as a) testament\b",
    r"in today's (?:fast[- ]paced|digital|modern)",
    r"\bever[- ]evolving\b",
    r"\bever[- ]changing landscape\b",
    r"navigat\w+ the (?:complexit|landscape|challeng)",
    r"\bit(?:'s| is) (?:important|worth) (?:to note|noting)\b",
    r"\bneedless to say\b",
    r"\bat the end of the day\b",
    r"\bin the realm of\b",
    r"\bunlock(?:ing)? the (?:power|potential)\b",
    r"\bharness(?:ing)? the power\b",
    r"\bgame[- ]?chang(?:er|ing)\b",
    r"\brevolutioni[sz]\w+",
    r"\bcutting[- ]edge\b",
    r"\bstate[- ]of[- ]the[- ]art\b",
    r"\bbest[- ]in[- ]class\b",
    r"\bseamless(?:ly)?\b",
    r"\bsupercharg\w+",
    r"\belevate your\b",
    r"\b(?:let's |lets )?div(?:e|ing) (?:in|into|deep)\b",
    r"\bI hope this helps\b",
    r"\bfeel free to\b",
    r"\blet me know if\b",
    r"\brest assured\b",
    r"\blook no further\b",
    r"\bthe key takeaway\b",
    r"\bin conclusion\b",
    r"\bto summari[sz]e\b",
    r"\bthat (?:being|said) said\b",
    r"\bwhen it comes to\b",
    r"\bnot (?:just|only) [^.\n]{2,50}? but(?: also)? \w",
    r"\bisn't (?:just|only) [^.\n]{2,50}?,? it(?:'s| is) \w",
    r"\bmyriad\b",
    r"\bplethora\b",
    r"\bsynerg\w+",
    r"\bholistic\b",
    r"\bparamount\b",
    r"\bI'd be happy to\b",
    r"\bgreat question\b",
    r"\bcertainly[,!]",
    r"\byou're absolutely right\b",
]

# Softer tells. Surfaced, not rejected, because each has a real technical use.
SLOP_WARN = [
    r"\bleverag\w+",
    r"\butili[sz]\w+",
    r"\bfacilitat\w+",
    r"\bstreamlin\w+",
    r"\brobust\b",
    r"\bcrucial\b",
    r"\bpivotal\b",
    r"\bvital\b",
    r"\bcomprehensive\b",
    r"\bFurthermore\b",
    r"\bMoreover\b",
    r"^\s*Additionally,",
    r"^\s*Overall,",
    r"^\s*In summary",
    r"\bsignificantly\b",
    r"\bnotably\b",
]

# Structure. Narrative prose gets no scaffolding at all; a report companion doc keeps
# its ten mandated section headings but still may not lean on bullets or bold leads.
STRUCT_PROSE = [
    (BLOCK, r"^\s*[-*+]\s+\S", "bullet list in narrative prose"),
    (BLOCK, r"^\s*\d+[.)]\s+\S", "numbered list in narrative prose"),
    (BLOCK, r"^\s*#{1,6}\s+\S", "heading in narrative prose"),
    (BLOCK, r"^\s*>", "blockquote bar"),
    (BLOCK, r"\*\*[^*\n]+\*\*", "bold emphasis"),
]

STRUCT_DOC = [
    (BLOCK, r"^\s*[-*+]\s+\*\*", "bullet led by a bold phrase"),
    (BLOCK, r"^\s*>", "blockquote bar"),
    (BLOCK, r"^\s*#{4,6}\s+\S", "heading nested four or more levels deep"),
]

# A journal day file is a structured log, not narrative prose and not a report doc.
# Its bullet skeleton is generated by the journal tooling itself (journal_current.py,
# session_end.py, reconcile.py), so policing it here would only fight the format. The
# vocabulary rules above still apply in full to the prose inside each entry.
STRUCT_JOURNAL = [
    (BLOCK, r"^\s*>", "blockquote bar"),
    (BLOCK, r"^\s*#{4,6}\s+\S", "heading nested four or more levels deep"),
]

# Fenced code, inline code, URLs and HTML tags are exempt. Real code legitimately
# contains banned words and dashes.
FENCE = re.compile(r"^\s*(```|~~~)")

# Skeleton lines the journal and standup tooling writes for itself. They are structure,
# not authored text, so no rule should ever fire on them.
GENERATED_SKELETON = re.compile(
    r"""^\s*(?:
          -\s\*\*\d{1,2}:\d{2}(?:-\d{1,2}:\d{2})?\*\*\s*\|   # timeline entry header
        | \*\*(?:Yesterday|Today|Blockers):\*\*              # standup skeleton
        | \*\*ADO\s-\ssprint                                 # standup ADO block header
        | <!--                                               # session markers and hints
        | -\s_files:_                                        # session stub detail
        | -\s_Notes:_
    )""",
    re.VERBOSE,
)


def _strip_exempt(text):
    """Blank out code and links so the scan only reads prose. Line count is kept."""
    out = []
    in_fence = False
    for line in text.split("\n"):
        if FENCE.match(line):
            in_fence = not in_fence
            out.append("")
            continue
        if in_fence:
            out.append("")
            continue
        if GENERATED_SKELETON.match(line):
            out.append("")
            continue
        line = re.sub(r"`[^`\n]*`", " ", line)
        line = re.sub(r"https?://\S+", " ", line)
        line = re.sub(r"<[^>\n]{1,40}>", " ", line)
        out.append(line)
    return "\n".join(out)


# Lines that are legitimately short and must not count as a hard wrap.
_NOT_WRAPPED = re.compile(r"^\s*(?:[-*+|>#]|\d+[.)]|---\s*$|\w[\w ]{0,30}:\s*$)")


def find_hard_wraps(lines, lo=45, hi=95, run=3):
    """Spot paragraphs that were wrapped at a column instead of left as one line.

    The signature is a run of consecutive lines that all stop inside the same narrow
    band and mostly end mid-sentence, on a letter or a digit. A paragraph written as
    one long line never matches, because it is longer than the band. Table rows,
    bullets, headings and label lines are excluded outright.
    """
    hits = []
    start = None
    for i, line in enumerate(lines + [""]):
        text = line.rstrip()
        candidate = (
            lo <= len(text) <= hi
            and text.strip() != ""
            and not _NOT_WRAPPED.match(text)
        )
        if candidate:
            if start is None:
                start = i
            continue
        if start is not None:
            block = [l.rstrip() for l in lines[start:i]]
            midsentence = sum(1 for l in block if l and l[-1].isalnum())
            if len(block) >= run and midsentence >= 2:
                hits.append((start, len(block)))
            start = None
    return hits


def scan(text, mode="prose"):
    """Return a list of (severity, line_number, label, excerpt).

    mode is one of: prose (ADO comments, commit messages, email),
    doc (report companion markdown that must keep its standard headings),
    journal (day files and their entry bodies, whose bullet skeleton is tool-generated),
    code (scripts and queries, where only attribution and typography are checked).
    """
    findings = []
    clean = _strip_exempt(text)
    lines = clean.split("\n")

    def add(sev, idx, label):
        excerpt = lines[idx].strip()[:110]
        findings.append((sev, idx + 1, label, excerpt))

    for sev, needle, label in TYPOGRAPHY:
        for i, line in enumerate(lines):
            if needle in line:
                add(sev, i, label)

    for i, line in enumerate(lines):
        if EMOJI.search(line):
            add(BLOCK, i, "emoji")

    for pat in AUTHORSHIP:
        rx = re.compile(pat, re.IGNORECASE)
        for i, line in enumerate(lines):
            if rx.search(line):
                add(BLOCK, i, "claim that the text was machine written")

    name_sev = WARN if mode == "code" else BLOCK
    for pat in TOOL_NAMES:
        rx = re.compile(pat, re.IGNORECASE)
        for i, line in enumerate(lines):
            if rx.search(line):
                add(name_sev, i, "reference to AI tooling")

    if mode == "code":
        return findings

    for pat in SLOP_BLOCK:
        rx = re.compile(pat, re.IGNORECASE | re.MULTILINE)
        for i, line in enumerate(lines):
            m = rx.search(line)
            if m:
                add(BLOCK, i, 'AI cliche "%s"' % m.group(0).strip())

    for pat in SLOP_WARN:
        rx = re.compile(pat, re.IGNORECASE | re.MULTILINE)
        for i, line in enumerate(lines):
            m = rx.search(line)
            if m:
                add(WARN, i, 'soft tell "%s"' % m.group(0).strip())

    for start, length in find_hard_wraps(lines):
        add(
            BLOCK,
            start,
            "paragraph hard-wrapped at a column across %d lines; write it as one line"
            % length,
        )

    rules = {"prose": STRUCT_PROSE, "journal": STRUCT_JOURNAL}.get(mode, STRUCT_DOC)
    for sev, pat, label in rules:
        rx = re.compile(pat, re.MULTILINE)
        for i, line in enumerate(lines):
            if rx.search(line):
                add(sev, i, label)

    return _dedupe(findings)


def _dedupe(findings):
    """Collapse repeats so one bad line is reported once per distinct problem."""
    seen = set()
    out = []
    for f in findings:
        key = (f[0], f[1], f[2])
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return sorted(out, key=lambda f: (f[0], f[1]))


def format_findings(findings, where):
    """Render findings as a short report for the agent to act on."""
    blocks = [f for f in findings if f[0] == BLOCK]
    warns = [f for f in findings if f[0] == WARN]
    out = []
    if blocks:
        out.append("AI-tone violations in %s that must be rewritten:" % where)
        for _, ln, label, excerpt in blocks[:25]:
            out.append("  line %d  %s  |  %s" % (ln, label, excerpt))
        if len(blocks) > 25:
            out.append("  ... and %d more" % (len(blocks) - 25))
    if warns:
        out.append("Soft tells in %s, rewrite unless the word is the precise technical term:" % where)
        for _, ln, label, excerpt in warns[:15]:
            out.append("  line %d  %s  |  %s" % (ln, label, excerpt))
        if len(warns) > 15:
            out.append("  ... and %d more" % (len(warns) - 15))
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Path-aware rules. Everything above reads the text alone; the rules below also
# need the file's extension, its location, and sometimes the file on disk.
# They were added for a repository whose team keeps comments out of code and
# ADRs short, and every one of them is additive: scan() is untouched. Which
# repositories they apply to is the site's to say, in tone.strict_repos, and a
# repository named there is called a strict repo below.
# ---------------------------------------------------------------------------

# A strict repo is detected from its path segment: the checkout itself, or a worktree
# named <name>-<digits> or <name>-ab-<anything>. A folder that merely shares the name,
# such as a docs folder inside some other repository, carries no .git, which
# is_strict_repo checks when the folder exists on disk.
STRICT_SEGMENT_TAIL = r"(?:-\d+|-ab-[^\\/]+)?[\\/]"

STRICT_TOP_LEVEL = {"apps", "packages", "docs", "scripts", ".claude", ".vscode", ".github", ".local", "node_modules"}

_SITE_WARNED = False
_SEGMENTS = {}


def _site_unreadable(why):
    """No strict repos, said once per process on stderr, for a site that cannot be read."""
    global _SITE_WARNED
    if not _SITE_WARNED:
        _SITE_WARNED = True
        sys.stderr.write(
            "ai_tone: the site file could not be read, so no repository got the strict "
            "rules and only the general rules ran: %s\n" % " ".join(str(why).split())
        )
    return ()


def strict_repos():
    """The folder names of the repositories the strict rules apply to, from the site file.

    Empty with no site file, which is the hobby install. A site file that is there and
    damaged also gives none, with one line on stderr, because the general rules must
    still run and a lint that raised here would stop every write on the machine.
    """
    if _siteconfig is None:
        return _site_unreadable(_SITE_PROBLEM) if _SITE_PROBLEM else ()
    try:
        names = _siteconfig.get("tone.strict_repos", [])
    except Exception as exc:  # noqa: BLE001
        return _site_unreadable(exc)
    if names is None:
        return ()
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        return _site_unreadable("tone.strict_repos must be a list of folder names")
    return tuple(n.strip() for n in names if n.strip())


def _strict_segment(names):
    """The pattern that finds a strict repo's folder in a path, or None with no names."""
    if not names:
        return None
    rx = _SEGMENTS.get(names)
    if rx is None:
        rx = _SEGMENTS[names] = re.compile(
            r"[\\/](?:%s)%s" % ("|".join(re.escape(n) for n in names), STRICT_SEGMENT_TAIL),
            re.IGNORECASE,
        )
    return rx

WORK_ITEM_REF = re.compile(
    r"(?<![\w#])(?:AB#|(?:task|bug|story|work\s+item)\s*#?\s*)(\d{5,6})\b",
    re.IGNORECASE,
)

# Single-line comments a compiler, linter, formatter, or test runner reads. They are
# not documentation, so no comment rule counts them.
DIRECTIVE_COMMENT = re.compile(
    r"""^\s*(?:///?|/\*\*?|\#|--|<!--|\{/\*)\s*(?:
          @ts-(?:expect-error|ignore|check|nocheck)\b
        | @(?:type|typedef|satisfies|import|template|jsx\w*|vitest-environment|jest-environment
            |deprecated|internal|license|preserve|__PURE__)\b
        | \#__PURE__
        | eslint-\w | prettier-\w | biome-\w | oxlint-\w
        | noqa\b | type:\s*ignore\b | pyright:\s | pylint:\s | mypy:\s | flake8:\s | fmt:\s
        | shellcheck\s | region\b | endregion\b
        | use\s+(?:client|server|strict|prisma-next)\b
        | <reference\s
        | sourceMappingURL=
        | !
    )""",
    re.VERBOSE | re.IGNORECASE,
)

# JSDoc blocks the compiler reads when they sit on one line, such as /** @type {X} */.
JSDOC_DIRECTIVE = re.compile(
    r"^/\*\*\s*@(?:type|typedef|satisfies|import|template|jsx\w*|ts-(?:expect-error|ignore|check|nocheck)"
    r"|vitest-environment|jest-environment|deprecated|internal|license|preserve|__PURE__)\b[^\n]*\*/\s*$"
)

JS_FAMILY = {".ts", ".tsx", ".js", ".mjs", ".cjs", ".json", ".bim", ".tmdl", ".prisma"}
SQL_FAMILY = {".sql"}
HASH_FAMILY = {".py", ".sh", ".yml", ".yaml", ".ps1", ".psm1"}
XML_FAMILY = {".xml", ".html", ".htm", ".svg", ".md", ".markdown"}

# ADR body sections, per docs/decisions/README.md: the four MADR-minimal sections, plus
# Confirmation, which the README allows for a large or contested decision.
ADR_HEADINGS = {"decision", "context", "alternatives", "consequences", "confirmation"}
ADR_WORD_CAP = 500
HOWTO_WORD_CAP = 600
INTEGRATION_TEST_LINE_CAP = 200
COMMENT_LINES_PER_100 = 5

# Helper names an integration test must not declare for itself. The live list is read
# from apps/hcrm/test/helpers at lint time; this is the fallback when that folder is
# not reachable from the path being linted.
INTEGRATION_HELPER_NAMES = {
    "RolledBack",
    "findSqlState",
    "isCheckViolation",
    "skipIfTableMissing",
    "wireMessage",
    "withOwnerTeardown",
    "unreachableNppes",
    "isOwnerTeardownConfigured",
    "makeTestQueryClient",
    "memoryAdapter",
    "nppesRegistry",
    "renderWithTRPC",
    "trpcMockError",
}


def is_strict_repo(path):
    """True when the path is inside a strict repo's checkout or one of its worktrees.

    A matching segment whose folder exists on disk must hold a .git entry (a directory
    for the checkout, a file for a worktree). A folder that does not exist cannot be
    checked, so the segment after it must be one of the repo's top-level folders.
    """
    root = strict_repo_root(path)
    if root is None:
        return False
    if os.path.isdir(root):
        return os.path.exists(os.path.join(root, ".git"))
    rest = _path_parts(path[len(root):])
    return bool(rest) and rest[0] in STRICT_TOP_LEVEL


def strict_repo_root(path):
    """The checkout root the path sits under, or None outside every strict repo."""
    rx = _strict_segment(strict_repos())
    m = rx.search(path or "") if rx else None
    if not m:
        return None
    return path[: m.end() - 1]


def _path_parts(path):
    return [p for p in re.split(r"[\\/]+", (path or "").lower()) if p]


def _under(parts, *segments):
    """True when the segments appear consecutively somewhere in the path."""
    n = len(segments)
    for i in range(len(parts) - n + 1):
        if tuple(parts[i : i + n]) == segments:
            return True
    return False


def extract_comments(text, ext):
    """Find every comment in the text for the language the extension implies.

    Returns a list of (start_offset, end_offset, kind, body) where kind is one of
    line, block, jsdoc. String literals are walked over so a URL or a sentence inside
    one is never read as a comment. The tokenizer is deliberately small: it does not
    know regex literals or template substitutions, which is enough for a lint.
    """
    ext = (ext or "").lower()
    if ext == ".tmdl":
        # A /// line is the object's description property, which the model carries;
        # only // is a comment.
        return _tokenize(text, line=("//",), block=(("/*", "*/"),), quotes="'\"`", not_line=("///",))
    if ext in JS_FAMILY:
        return _tokenize(text, line=("//",), block=(("/*", "*/"),), quotes="'\"`")
    if ext in SQL_FAMILY:
        return _tokenize(text, line=("--",), block=(("/*", "*/"),), quotes="'\"")
    if ext in (".ps1", ".psm1"):
        return _tokenize(text, line=("#",), block=(("<#", "#>"),), quotes="'\"")
    if ext in HASH_FAMILY:
        return _tokenize(text, line=("#",), block=(), quotes="'\"", triple=ext == ".py")
    if ext in XML_FAMILY:
        return _tokenize(text, line=(), block=(("<!--", "-->"),), quotes="")
    return []


def _tokenize(text, line, block, quotes, triple=False, not_line=()):
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if not_line and text.startswith(not_line, i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if triple and text.startswith(('"""', "'''"), i):
            q = text[i : i + 3]
            j = text.find(q, i + 3)
            i = n if j < 0 else j + 3
            continue
        if ch in quotes:
            j = i + 1
            while j < n and text[j] != ch:
                if text[j] == "\\":
                    j += 1
                elif text[j] == "\n" and ch != "`":
                    break
                j += 1
            i = j + 1
            continue
        matched = False
        for opener, closer in block:
            if text.startswith(opener, i):
                j = text.find(closer, i + len(opener))
                end = n if j < 0 else j + len(closer)
                body = text[i:end]
                kind = "jsdoc" if opener == "/*" and body.startswith("/**") and not body.startswith("/**/") else "block"
                out.append((i, end, kind, body))
                i = end
                matched = True
                break
        if matched:
            continue
        for opener in line:
            if text.startswith(opener, i):
                # https:// in JSX text or an unquoted value is a URL, not a comment.
                if opener == "//" and i > 0 and text[i - 1] == ":":
                    i += len(opener)
                    matched = True
                    break
                j = text.find("\n", i)
                end = n if j < 0 else j
                out.append((i, end, "line", text[i:end]))
                i = end
                matched = True
                break
        if matched:
            continue
        i += 1
    return out


def _line_of(text, offset):
    return text.count("\n", 0, offset)


def _line_text(text, idx):
    lines = text.split("\n")
    return lines[idx].strip()[:110] if idx < len(lines) else ""


def _is_directive(body):
    return bool(DIRECTIVE_COMMENT.match(body.strip()))


def _is_test_path(parts):
    name = parts[-1] if parts else ""
    return bool(re.search(r"\.(?:test|spec)\.tsx?$", name))


def _helper_names(path):
    root = strict_repo_root(path)
    names = set(INTEGRATION_HELPER_NAMES)
    if not root:
        return names
    import glob
    import os

    folder = os.path.join(root, "apps", "hcrm", "test", "helpers")
    rx = re.compile(r"^export\s+(?:async\s+)?(?:function|const|let|class)\s+(\w+)", re.MULTILINE)
    for f in glob.glob(os.path.join(folder, "*.ts")) + glob.glob(os.path.join(folder, "*.tsx")):
        try:
            with open(f, "r", encoding="utf-8") as fh:
                names.update(rx.findall(fh.read()))
        except OSError:
            continue
    return names


def scan_code(text, path, tool="Write", old_text=None):
    """Comment rules that need the file's language and location.

    Returns the same (severity, line_number, label, excerpt) tuples as scan(). The
    density, length and helper rules read the whole file, so they run only on a Write;
    an Edit hands over a fragment that cannot answer them. On an Edit, a comment the
    fragment carries over unchanged from old_text is not a new comment and is skipped.
    """
    import os

    findings = []
    parts = _path_parts(path)
    ext = os.path.splitext(parts[-1])[1] if parts else ""
    in_repo = is_strict_repo(path)
    comments = extract_comments(text, ext)
    lines = text.split("\n")

    def add(sev, idx, label):
        findings.append((sev, idx + 1, label, _line_text(text, idx)))

    # On an Edit, a comment is carried over only up to the number of times old_text
    # held it; a second copy of an existing JSDoc is a new comment.
    carried = {}
    for start, end, kind, body in comments:
        key = body.strip()
        if old_text and key:
            carried[key] = carried.get(key, 0) + 1
            if carried[key] <= old_text.count(key):
                continue
        first = _line_of(text, start)
        if kind == "jsdoc" and ext in (".ts", ".tsx"):
            if "\n" not in body.strip() and JSDOC_DIRECTIVE.match(body.strip()):
                pass
            elif in_repo and _is_test_path(parts):
                add(BLOCK, first, "JSDoc block in a test file; the test name and its assertions carry the meaning (docs/standards/comments.md)")
            elif in_repo and _under(parts, "packages", "ui-next"):
                pass
            elif in_repo:
                add(BLOCK, first, "JSDoc block; the default is no comment, JSDoc included (this repository's CLAUDE.md, docs/standards/comments.md)")
            else:
                add(WARN, first, "JSDoc block; check it carries something the signature cannot")
        if _is_directive(body) or not in_repo:
            continue
        for m in WORK_ITEM_REF.finditer(body):
            idx = first + body.count("\n", 0, m.start())
            add(BLOCK, idx, "work item id %s in a comment; history and ticket ids belong in the commit message, not the source (docs/standards/comments.md)" % m.group(1))

    if tool != "Write" or not in_repo:
        return _dedupe(findings)

    if ext in (".ts", ".tsx", ".sql", ".prisma"):
        comment_lines = set()
        code_lines = 0
        masked = list(text)
        for start, end, kind, body in comments:
            if _is_directive(body):
                continue
            for j in range(start, end):
                if masked[j] != "\n":
                    masked[j] = " "
            comment_lines.update(range(_line_of(text, start), _line_of(text, max(start, end - 1)) + 1))
        for ln in "".join(masked).split("\n"):
            if ln.strip():
                code_lines += 1
        if code_lines and len(comment_lines) * 100 > COMMENT_LINES_PER_100 * code_lines and len(comment_lines) >= 2:
            add(
                WARN,
                min(comment_lines),
                "%d comment lines against %d code lines, above %d per 100; the team's default is no comment"
                % (len(comment_lines), code_lines, COMMENT_LINES_PER_100),
            )

    if _under(parts, "apps", "hcrm", "test", "integration"):
        total = len([l for l in lines if l.strip()])
        if total > INTEGRATION_TEST_LINE_CAP:
            add(WARN, 0, "integration test is %d non-blank lines, above the %d the team's tests run to; split it or move setup to apps/hcrm/test/helpers" % (total, INTEGRATION_TEST_LINE_CAP))
        names = _helper_names(path)
        rx = re.compile(r"^\s*(?:export\s+)?(?:async\s+)?(?:function|const|let|var|class)\s+(\w+)\b", re.MULTILINE)
        for i, ln in enumerate(lines):
            m = rx.match(ln)
            if m and m.group(1) in names:
                add(WARN, i, "helper %s declared inside the test; it belongs in apps/hcrm/test/helpers" % m.group(1))

    return _dedupe(findings)


FRONT_MATTER = re.compile(r"\A---\s*\n.*?\n---\s*\n", re.DOTALL)


def body_words(text):
    """Word count of a markdown file after the front matter, headings and HTML comments go."""
    body = FRONT_MATTER.sub("", text, count=1)
    body = re.sub(r"<!--.*?-->", " ", body, flags=re.DOTALL)
    body = "\n".join(l for l in body.split("\n") if not re.match(r"^\s*#{1,6}\s", l))
    return len(body.split())


def doc_kind(path):
    """adr, howto, or None, for a markdown file in a strict repo."""
    if not is_strict_repo(path):
        return None
    parts = _path_parts(path)
    if not parts or not parts[-1].endswith((".md", ".markdown")):
        return None
    if _under(parts, "docs", "archive"):
        return None
    if _under(parts, "docs", "decisions"):
        return "adr"
    if _under(parts, "docs", "how-to"):
        return "howto"
    return None


def scan_doc(text, path, added_words=None, added_text="", old_text=""):
    """Length and heading caps for a strict repo's ADRs and how-to guides.

    On a Write, added_words is None and every finding that fires is a BLOCK. On an
    Edit the hook passes the whole file from disk plus the words the edit added; an
    over-cap file the edit did not grow is a WARN, because blocking a shrinking edit
    would stop the only fix. A heading the edit inserted (present in added_text and
    absent from old_text) blocks; a pre-existing one, or one the edit only carried
    over, warns.
    """
    findings = []
    kind = doc_kind(path)
    if not kind:
        return findings
    cap = ADR_WORD_CAP if kind == "adr" else HOWTO_WORD_CAP
    words = body_words(text)
    if words > cap:
        sev = BLOCK if added_words is None or added_words > 0 else WARN
        if kind == "adr":
            label = "%d body words, above the %d cap for an ADR; team ADRs run about 400 to 450 words (docs/decisions/README.md: keep it short)" % (words, cap)
        else:
            label = "%d body words, above the %d cap for a how-to guide" % (words, cap)
        findings.append((sev, 1, label, ""))

    def heading_count(haystack, heading_line):
        return len(re.findall(r"^%s\s*$" % re.escape(heading_line), haystack or "", re.MULTILINE))

    def inserted(heading_line):
        if added_words is None:
            return True
        return heading_count(added_text, heading_line) > heading_count(old_text, heading_line)

    if kind == "adr":
        seen = {}
        for i, line in enumerate(text.split("\n")):
            m = re.match(r"^##\s+(.+?)\s*$", line)
            if not m:
                continue
            title = m.group(1).strip().rstrip(".:").lower()
            seen.setdefault(title, []).append(m.group(0))
            if title not in ADR_HEADINGS:
                sev = BLOCK if inserted(m.group(0)) else WARN
                findings.append((sev, i + 1, "ADR heading outside Decision, Context, Alternatives, Consequences and Confirmation (docs/decisions/README.md)", line.strip()[:110]))
        for t, heads in sorted(seen.items()):
            if len(heads) > 1 and t in ADR_HEADINGS:
                sev = BLOCK if inserted(heads[0]) else WARN
                findings.append((sev, 1, "ADR section %s appears more than once" % t, ""))
    return _dedupe(findings)


# Languages where the typography and attribution rules read only the comments, since a
# string literal or JSX text is product copy and a placeholder cell may hold a dash.
COMMENT_ONLY_PROSE = {".ts", ".tsx", ".js", ".mjs", ".cjs"}
ATTRIBUTION_LABELS = {"claim that the text was machine written", "reference to AI tooling"}

# Phrases that are product copy in packages/advisor when they sit in a string or JSX
# text. In a comment they are still an authorship claim.
PRODUCT_COPY = re.compile(r"\bAI[- ](?:assisted|generated|written|authored)\b|\bAI assistant\b", re.IGNORECASE)


def without_product_copy(text, ext):
    """The text with product-copy phrases outside comments blanked, length kept."""
    spans = [(s, e) for s, e, _k, _b in extract_comments(text, ext)]
    out = list(text)
    for m in PRODUCT_COPY.finditer(text):
        if any(s <= m.start() < e for s, e in spans):
            continue
        for j in range(m.start(), m.end()):
            out[j] = " "
    return "".join(out)


def comments_only(text, ext):
    """The text with everything outside a comment blanked, line structure kept."""
    masked = list(text)
    keep = [False] * len(text)
    for start, end, _kind, _body in extract_comments(text, ext):
        for j in range(start, end):
            keep[j] = True
    for j, ch in enumerate(masked):
        if not keep[j] and ch != "\n":
            masked[j] = " "
    return "".join(masked)


def scan_path(text, path, mode, tool="Write", old_text=None, disk_text=None):
    """scan() plus the path-aware rules, which is what the hook and the CLI run.

    tool is Write or Edit. For an Edit, text is the inserted fragment, old_text the
    text it replaced, and disk_text the whole file after the edit when the caller
    read it; the doc caps need the whole file, the code rules read the fragment.
    """
    import os

    ext = os.path.splitext((path or "").lower())[1]
    if mode == "code" and ext in COMMENT_ONLY_PROSE and is_strict_repo(path):
        # Typography reads the comments only, since strings and JSX text are product
        # copy; an authorship claim or a tool name is caught wherever it sits.
        findings = list(scan(comments_only(text, ext), mode=mode))
        findings.extend(f for f in scan(without_product_copy(text, ext), mode=mode) if f[2] in ATTRIBUTION_LABELS)
    else:
        findings = list(scan(text, mode=mode))
    if mode == "code":
        findings.extend(scan_code(text, path, tool=tool, old_text=old_text if tool == "Edit" else None))
    elif mode in ("doc", "prose") and doc_kind(path):
        if tool == "Write":
            findings.extend(scan_doc(text, path))
        elif disk_text is not None:
            added = len(text.split()) - len((old_text or "").split())
            findings.extend(scan_doc(disk_text, path, added_words=added, added_text=text, old_text=old_text or ""))
    return _dedupe(findings)


def _cli(argv):
    """Lint one or more files from the command line.

    The PostToolUse hook covers Write and Edit, but a file written through a
    heredoc, sed or a script never reaches it. This is the manual path for those,
    and it is what CLAUDE.md points at. Mode is picked the same way the hook picks
    it, so a file linted here gets the same verdict it would have got on a Write.
    Exit code is 1 when anything BLOCK-severity is found, 0 otherwise, so it can
    gate a shell pipeline.
    """
    import argparse
    import os
    import sys

    ap = argparse.ArgumentParser(
        prog="ai_tone.py",
        description="Lint a written file for AI tone against the house rules.",
    )
    ap.add_argument("paths", nargs="+", help="files to lint")
    ap.add_argument(
        "--mode",
        choices=["prose", "doc", "journal", "code"],
        help="override the mode; default is picked from the file name and path",
    )
    ap.add_argument(
        "--quiet",
        action="store_true",
        help="print nothing, use the exit code only",
    )
    args = ap.parse_args(argv)

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        from ai_tone_hook import pick_mode
    except Exception:
        pick_mode = lambda _p: "doc"  # noqa: E731

    worst = 0
    for path in args.paths:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                text = fh.read()
        except OSError as exc:
            print("could not read %s: %s" % (path, exc))
            worst = 2
            continue

        # An explicit mode wins. Otherwise the hook's own rules decide, and a file
        # the hook would skip is linted as a doc here rather than skipped, because
        # asking for a lint by name is an explicit request to check this file.
        mode = args.mode or pick_mode(path) or "doc"
        findings = scan_path(text, path, mode)
        if not findings:
            if not args.quiet:
                print("%s: clean (%s)" % (os.path.basename(path), mode))
            continue

        if not args.quiet:
            print(format_findings(findings, "%s (%s)" % (os.path.basename(path), mode)))
        if any(f[0] == BLOCK for f in findings):
            worst = max(worst, 1)
    return worst


if __name__ == "__main__":
    import sys as _sys

    _sys.exit(_cli(_sys.argv[1:]))
