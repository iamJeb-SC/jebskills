"""Post a brief, a note that explains a piece of work to a reader with no technical
background, on a work item: as a "Reply to requester" task under it when the reader owes
the requester a reply, or as a comment, with real mentions when asked for.

Usage:
  py -X utf8 post_brief.py --id 94050 --file note.txt --dry-run
  py -X utf8 post_brief.py --id 94050 --file note.txt --reply-task someone@example.com
  py -X utf8 post_brief.py --id 94050 --file note.txt --mention someone@example.com

The note is a UTF-8 plain text file, paragraphs separated by one blank line. It is linted
as prose before anything is sent anywhere, and a note holding {{ or }} is refused, since
that is chat markup that leaked into the file. Each paragraph is escaped and put in a div.
Each --mention is looked up as a tracker identity and its anchor goes at the start of the
first paragraph, because a plain @mailbox in a comment is stripped by Azure DevOps and
notifies nobody.

--reply-task creates the task under the item, assigned to that mailbox, with the note as its
description and no comment, so the note lives in one place. It is refused while the item
already has an open task of that name. It cannot be combined with --mention.

The item is read before any mention is looked up, so an item assigned to anyone but the
tracker owner is refused first. --dry-run prints who it found and the HTML it
would post, and posts or creates nothing. A machine with no tracker gets one line and a non-zero exit.

The work modules are found the way ado_note.py finds siteconfig: the work folder beside
this script's folder, which is the checkout's own work folder whether the script is run
from the checkout or through the brief link under the skills folder, and failing that the
work folder under install.tooling_root in the installed site file.
"""

import argparse
import html
import json
import os
import re
import sys


def _work_folders():
    """The folders that may hold ado_read.py, nearest first."""
    here = os.path.dirname(os.path.abspath(__file__))
    real = os.path.dirname(os.path.realpath(__file__))
    found = []
    for base in (real, here):
        found.append(os.path.normpath(os.path.join(base, os.pardir, "work")))
    site = os.path.join(os.path.expanduser("~"), ".claude", "hooks", "work", "site.json")
    try:
        with open(site, "r", encoding="utf-8-sig") as fh:
            root = (json.load(fh).get("install") or {}).get("tooling_root")
    except (OSError, ValueError, AttributeError):
        root = None
    if root:
        found.append(os.path.normpath(os.path.join(root, "work")))
    return found


def load_work():
    """ado_read and ado_write, from the first work folder that holds them.

    A process that has already imported them, a test, keeps the ones it has.
    """
    if "ado_read" in sys.modules and "ado_write" in sys.modules:
        return sys.modules["ado_read"], sys.modules["ado_write"]
    for folder in _work_folders():
        if os.path.isfile(os.path.join(folder, "ado_read.py")):
            if folder not in sys.path:
                sys.path.insert(0, folder)
            import ado_read
            import ado_write

            return ado_read, ado_write
    raise SystemExit("refusing to post: the work modules were not found beside this script "
                     "or under the installed tooling root")


NO_TRACKER = "no tracker is configured on this machine, so there is nowhere to post a brief"
REPLY_TASK_TITLE = "Reply to requester"
_DONE = ("closed", "removed")
_PARAGRAPH_GAP = re.compile(r"\n[ \t]*\n")


def read_note(path):
    """The note's paragraphs, each stripped, with empty ones left out."""
    with open(path, "r", encoding="utf-8-sig") as fh:
        text = fh.read().replace("\r\n", "\n")
    return text, [part.strip() for part in _PARAGRAPH_GAP.split(text) if part.strip()]


def refuse_markup(text):
    if "{{" in text or "}}" in text:
        raise SystemExit("refusing to post: the note holds {{ or }}, which is chat markup "
                         "and not part of the note; take it out and run again")


def build_html(paragraphs, anchors):
    """One div per paragraph, escaped, with the anchors at the start of the first."""
    divs = ["<div>%s</div>" % html.escape(part, quote=False) for part in paragraphs]
    if anchors and divs:
        divs[0] = "<div>%s %s" % (" ".join(anchors), divs[0][len("<div>"):])
    # A blank div between paragraphs is how the ADO editor itself spaces them; bare
    # adjacent divs render as one block of text.
    return "<div><br></div>".join(divs)


def refuse_second_task(ado_read, raw):
    """Raise when the item already has an open reply task, naming it."""
    for child in ado_read.children(raw):
        if (child["title"].strip().lower() == REPLY_TASK_TITLE.lower()
                and str(child["state"]).lower() not in _DONE):
            raise SystemExit("refusing to create: #%s already has an open reply task, #%s [%s]"
                             % (raw["id"], child["id"], child["state"]))


def main(argv=None):
    ap = argparse.ArgumentParser(prog="post_brief.py")
    ap.add_argument("--id", required=True, type=int)
    ap.add_argument("--file", required=True)
    where = ap.add_mutually_exclusive_group()
    where.add_argument("--mention", action="append", default=[], metavar="EMAIL")
    where.add_argument("--reply-task", metavar="EMAIL")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    ado_read, ado_write = load_work()
    try:
        ado_read.require_tracker("post_brief")
    except ado_read.NoTracker:
        raise SystemExit(NO_TRACKER)

    reader = None
    if args.reply_task is not None:
        reader = args.reply_task.strip()
        if not reader:
            raise SystemExit("refusing to create: --reply-task needs an email address")

    text, paragraphs = read_note(args.file)
    if not paragraphs:
        raise SystemExit("refusing to post: the note is empty")
    refuse_markup(text)
    ado_write.refuse_unless_plain(text, "prose", "post", "the note")

    # Before any mention is looked up: an item someone else owns is refused here.
    raw = ado_read.read_item(args.id)
    fields = raw.get("fields", {})

    if reader:
        refuse_second_task(ado_read, raw)
        found = ado_read.identity(reader)
        body = build_html(paragraphs, [])
        print("#%d  %s  [%s / %s]" % (args.id, fields.get("System.Title", ""),
                                      raw.get("project"), fields.get("System.State", "")))
        print("task \"%s\" under #%d, assigned to %s (%s)"
              % (REPLY_TASK_TITLE, args.id, found["name"], reader))
        if args.dry_run:
            print(body)
            print("dry run, nothing created")
            return 0
        made = ado_write.create_child_task(raw, REPLY_TASK_TITLE, body, reader)
        print("created task #%s, %d visible characters"
              % (made["id"], ado_write.visible_length(made["fields"]["System.Description"])))
        return 0

    mentions = []
    for email in dict.fromkeys(m.strip() for m in args.mention if m.strip()):
        found = ado_read.identity(email)
        mentions.append((email, found))
    anchors = [ado_write.mention_html(found["id"], found["name"]) for _email, found in mentions]
    body = build_html(paragraphs, anchors)

    print("#%d  %s  [%s / %s]" % (args.id, fields.get("System.Title", ""), raw.get("project"),
                                  fields.get("System.State", "")))
    for email, found in mentions:
        print("mention %s -> %s %s" % (email, found["name"], found["id"]))
    if args.dry_run:
        print(body)
        print("dry run, nothing posted")
        return 0

    landed = ado_write.post_comment(args.id, body) or {}
    print("posted comment %s, %d visible characters"
          % (landed.get("id"), ado_write.visible_length(landed.get("text", ""))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
