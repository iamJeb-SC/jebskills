"""The page a station shows Jon before a production write, so he approves what he read.

A station sends its gate message as an ask dict and the desk renders it to one self
contained HTML file under the concern's approvals folder, then shows it on the canvas.
The page has no script and no external resource, so it opens the same anywhere and reads
in light and dark. Any key the station left out renders as "not stated" rather than
failing, because a half filled page that says so is better than no page at the gate.
"""

import datetime as dt
import html
import re
import unicodedata
from pathlib import Path

import closeout
import dispatch
import threads

# The same shim dispatch calls, and None on a machine with no canvas.
SHIM = dispatch.SHIM
NOT_STATED = "not stated"
LABEL_MAX = 80
NODE_SUFFIX = ".node.json"

_CSS = (
    ":root{color-scheme:light dark;--bg:#fff;--fg:#1b1b1b;--mut:#5a5a5a;--box:#f3f3f3;"
    "--line:#c8c8c8}"
    "@media (prefers-color-scheme:dark){:root{--bg:#171717;--fg:#e8e8e8;--mut:#a5a5a5;"
    "--box:#242424;--line:#444}}"
    "body{background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif;"
    "margin:0;padding:1rem 1.25rem;max-width:60rem}"
    "h1{font-size:1.1rem;margin:0 0 .3rem}h2{font-size:1rem;margin:1.5rem 0 .4rem;"
    "border-bottom:1px solid var(--line)}"
    "pre{background:var(--box);border:1px solid var(--line);padding:.6rem;"
    "overflow-x:auto;white-space:pre-wrap;margin:.4rem 0}"
    "p{margin:.3rem 0}.mut{color:var(--mut)}"
)


# The classes no typed word can grant. The gate reads no marker for a push to the default
# branch or a Salesforce write, so an approval page for one would promise something that
# cannot happen, and the desk answered "granted" to two such asks on 2026-10-22.
NO_WORD_CLASSES = ("default-branch-push", "salesforce-write")


_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2212\ufe58\ufe63\uff0d"), "-")
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)


class _Odd:
    """A class entry that is not text: an int, an object whose str() happens to be a class."""

    def __init__(self, value):
        self.kind = type(value).__name__


def _flatten(value):
    """Every scalar inside nested lists, tuples, sets and dict keys and values.

    Text and bytes come out as text. Anything else comes out as an _Odd, so an object whose
    str() is a class word is refused rather than read.
    """
    if value is None:
        return
    if isinstance(value, dict):
        for key, inner in value.items():
            yield from _flatten(key)
            yield from _flatten(inner)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for inner in value:
            yield from _flatten(inner)
    elif isinstance(value, bytes):
        yield value.decode("utf-8", "replace")
    elif isinstance(value, str):
        yield value
    else:
        yield _Odd(value)


def _normalise(text):
    text = unicodedata.normalize("NFKC", str(text)).translate(_INVISIBLE).translate(_DASHES)
    return text.lower().replace("_", "-")


def _parse_classes(ask):
    """(names, odd): every class word an ask names, normalised, and the entries that are not text.

    Read from classes, class and Classes in any case. Unicode is folded (NFKC), the look-alike
    hyphens and minus signs become a hyphen, zero-width characters are dropped, nested lists and
    tuples are flattened and each entry is split on commas, semicolons and whitespace.
    """
    names, odd = [], []
    for key, value in ask.items():
        if str(key).strip().lower() not in ("classes", "class"):
            continue
        for entry in _flatten(value):
            if isinstance(entry, _Odd):
                odd.append(entry.kind)
                continue
            for word in re.split(r"[,;\s]+", _normalise(entry)):
                if word:
                    names.append(word)
    return names, odd


def _class_names(ask):
    return _parse_classes(ask)[0]


def _allowed_classes():
    """The classes the gate produces, from action_class, or the same list if it cannot be read."""
    try:
        import action_class
        return tuple(action_class.CLASSES)
    except Exception:
        return ("azure-mutate", "prod-write", "preprod-write", "workspace-publish",
                "default-branch-push", "grant", "outbound-message", "mcp-write",
                "salesforce-write")


def _refused_class(ask):
    """The class with no word the ask names, anywhere in the text of its classes, or ''."""
    joined = " ".join(_class_names(ask))
    for klass in NO_WORD_CLASSES:
        if klass in joined or klass.replace("-", " ") in joined:
            return klass
    return ""


def _esc(value):
    return html.escape(str(value), quote=True)


def _text(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return NOT_STATED
    return str(value)


def _items(value):
    """A list of strings; a non-empty string is a one item list."""
    if isinstance(value, str):
        return [value] if value.strip() else []
    if not isinstance(value, (list, tuple)) or not value:
        return []
    return [str(v) for v in value]


def _para(value):
    return "<p>%s</p>" % _esc(_text(value))


def _block(value):
    """Free text in a pre with pre-wrap, so a multi line definition keeps its lines."""
    return "<pre>%s</pre>" % _esc(_text(value))


def _pre_list(value):
    items = _items(value)
    if not items:
        return _para(None)
    return "".join("<pre>%s</pre>" % _esc(i) for i in items)


def _object_line(obj):
    if not isinstance(obj, dict):
        return NOT_STATED
    parts = [_text(obj.get("host")), _text(obj.get("schema")), _text(obj.get("name"))]
    return "host %s, schema %s, object %s" % tuple(parts)


def _is_self(name, obj):
    obj = obj if isinstance(obj, dict) else {}
    bare = str(obj.get("name") or "").strip().lower()
    schema = str(obj.get("schema") or "").strip().lower()
    got = name.strip().lower()
    return bool(bare) and got in (bare, "%s.%s" % (schema, bare))


def _readers_html(readers, obj=None):
    if not isinstance(readers, dict) or not readers.get("verdict"):
        return _para(None)
    verdict = readers.get("verdict")
    if verdict == "none":
        return _para("no report facing reader in the catalog closure")
    if verdict == "unmeasured":
        return _para("closure could not be measured, treated as production")
    names = _items(readers.get("names"))
    out = "<p>%s report facing reader(s).</p>" % _esc(_text(readers.get("count")))
    if names:
        shown = [("%s (the object itself is report facing)" % n) if _is_self(n, obj)
                 else n for n in names]
        out += "<pre>%s</pre>" % _esc("\n".join(shown))
    return out


def render(ask):
    """The approval page for one ask, as a self contained HTML string."""
    ask = ask if isinstance(ask, dict) else {}
    ident = ask.get("item") or ask.get("key")
    ident = str(ident) if ident and str(ident).strip() else None
    classes = _class_names(ask)
    top = "Station %s asks for %s" % (_text(ask.get("station")),
                                      ", ".join(classes) if classes else NOT_STATED)
    if ident:
        top += " on item %s. Type approve %s in the desk to allow it." % (ident, ident)
    else:
        top += "."
    obj = ask.get("object")
    changing = ("<p>%s</p><p>Before:</p>%s<p>After:</p>%s"
                % (_esc(_object_line(obj)), _block(ask.get("before")),
                   _block(ask.get("after"))))
    sections = [
        ("What is being changed", changing),
        ("Readers", _readers_html(ask.get("readers"), obj)),
        ("The deliverable it serves", _para(ask.get("deliverable"))),
        ("The exact commands", _pre_list(ask.get("commands"))),
        ("What is not touched", _pre_list(ask.get("untouched"))),
        ("If I decline", _block(ask.get("on_decline"))),
        ("How to undo", _block(ask.get("undo"))),
    ]
    body = "".join("<h2>%s</h2>%s" % (_esc(h), b) for h, b in sections)
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>Approval %s</title><style>%s</style></head><body><h1>%s</h1>"
            "<p class=\"mut\">Concern: %s</p>%s</body></html>"
            % (_esc(ident or NOT_STATED), _CSS, _esc(top), _esc(_text(ask.get("concern"))),
               body))


def _label(value):
    """The item or key as it starts a page's file name."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(value))[:LABEL_MAX]


def write(ask):
    """Save the page under the concern's approvals folder and return its path.

    The name carries the item or key (capped at 80 characters) and the time to the
    second. A name already taken gets -2, -3 and so on, and the file is created
    exclusively, so a second ask in the same second never overwrites the first.
    """
    ask = ask if isinstance(ask, dict) else {}
    names, odd = _parse_classes(ask)
    klass = _refused_class(ask)
    if klass:
        raise ValueError(
            "%s is refused: no approval word exists for it and the gate reads no marker, so "
            "typing approve grants nothing. Relay that to the station and put the push or the "
            "Salesforce write to Jon to run himself." % klass)
    if odd:
        raise ValueError(
            "a class was given as a %s, not as text, so it cannot be read as a class word."
            % odd[0])
    if not names:
        raise ValueError(
            "the ask named no class, so there is nothing to approve. Send the classes the gate "
            "denied, as a list of words such as prod-write or azure-mutate.")
    allowed = _allowed_classes()
    for name in names:
        if name not in allowed:
            raise ValueError(
                "%r is not a class the gate produces (%s), so it cannot be approved."
                % (name, ", ".join(allowed)))
    label = _label(ask.get("item") or ask.get("key") or "ask")
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = threads.root() / "approvals"
    folder.mkdir(parents=True, exist_ok=True)
    page = render(ask)
    n = 1
    while True:
        suffix = "" if n == 1 else "-%d" % n
        path = folder / ("%s-%s%s.html" % (label, stamp, suffix))
        try:
            with open(path, "x", encoding="utf-8", newline="") as fh:
                fh.write(page)
            return str(path)
        except FileExistsError:
            n += 1


def show_line(path):
    """The nodeterm shim line that shows the page on the canvas, or None with no canvas.

    The path goes in with forward slashes and passes the same quoting check canvas_line
    uses, so a character that would expand inside the double quotes is refused. On a
    machine with no canvas shim there is no line to run and the answer is None, after the
    same check, and the desk prints the path as it does in a session with no canvas
    control.
    """
    posix = Path(path).as_posix()
    posix = dispatch._safe_in_a_name("an approval page path", posix)
    if not SHIM:
        return None
    return 'sh "%s" show-web --file "%s"' % (SHIM, posix)


def _node_file(page):
    """Where the node a page was shown in is kept: beside the page, as <name>.node.json."""
    page = Path(page)
    return page.with_name(page.stem + NODE_SUFFIX)


def record_shown(page, reply, at=None):
    """Keep the web node a show-web reply names beside the page it showed, and return it.

    None, and nothing written, when the reply names no web node.
    """
    node = closeout.parse_shown(reply)
    if node is None:
        return None
    path = _node_file(page)
    with threads.locked(path):
        closeout._save(path, [{"node": node, "opened": closeout._now(at), "closed": None}])
    return node


def _node_files(item):
    """The node files of every page shown for one item, matched on the whole label."""
    folder = threads.root() / "approvals"
    if not folder.is_dir():
        return []
    name = re.compile(re.escape(_label(item)) + r"-\d{8}-\d{6}(?:-\d+)?" + re.escape(NODE_SUFFIX))
    return sorted(p for p in folder.iterdir() if name.fullmatch(p.name))


def close_lines(item):
    """One close line per approval page of this item still shown on the canvas.

    The desk runs these after it sends granted or declined for the item. Empty with no
    canvas, or when no page for the item recorded a node.
    """
    if not SHIM:
        return []
    lines = []
    for path in _node_files(item):
        try:
            rows = closeout._load(path)
        except ValueError:
            continue
        for row in rows:
            if not row.get("closed") and closeout._node(row.get("node")):
                lines.append(closeout.close_line(row["node"]))
    return lines


def mark_closed(item, reply, at=None):
    """Mark closed each page node of this item that a close reply says closed."""
    nodes = closeout.parse_closed(reply)
    marked = []
    for path in _node_files(item):
        try:
            marked += closeout._mark(path, nodes, "closed", at)
        except ValueError:
            continue
    return marked
