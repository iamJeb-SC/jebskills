---
description: Post a one-sentence running-commentary comment to an Azure DevOps work item in Jon's voice
---

# /ado-note - drop a one-line update on a work item

For the running commentary an item should carry while work is in flight, rather than the
end-of-session sweep that `/wrapup` does.

`$ARGUMENTS` - an `AB#<number>` or bare work item id, and optionally the thought to post.
If no id is given, infer it from what this session has been working on and say which one
you picked. If no text is given, write the sentence yourself from the current state of
the work.

## When to fire this without being asked

Post at the moment the thinking happens, not afterwards:

- Picking the item up and forming a first read of the cause
- Landing on a root cause, or replacing an earlier one
- Choosing an approach, or abandoning one
- Hitting a blocker or a dependency on somebody else
- Finishing a step that produced a number
- Deploying or verifying something

One sentence each time. If two triggers fire close together, post once and cover both.
If nothing happened worth reading, post nothing.

## Voice

See the "Written deliverables: no AI voice" section of `~/.claude/CLAUDE.md`. That is the
single source for the rules and the helper lints against the same list.

The short version: first person, past or present tense, name the actual database object
or report, say what it implies. No preamble, no ticket restatement, no bullets, no bold,
no em dashes, no closing offer. Never mention Claude, AI or automation.

Good: `The double count is coming from the audit trigger splitting one save across two
timestamps, so collapsing on the save key should clear it downstream.`

Bad: `Just wanted to provide a quick update. After delving into the issue, I identified
that the root cause appears to be related to the audit trigger.`

## Steps

1. Resolve the work item id. Never assume the project from the number; the helper reads
   `System.TeamProject` off the item, because items moved projects in July 2026.
2. Write the sentence.
3. Post it. The helper is `ado_note.py` in the `scripts` folder under the user's `.claude`
   folder. The command must carry that file's literal absolute path, written with forward
   slashes, because a command gate on some machines refuses a path that holds a variable
   or a tilde. So find the home folder first if you do not already know it, for example
   with `echo "$USERPROFILE"`, and then type the full path into the command yourself:

```
py -X utf8 "<home folder>/.claude/scripts/ado_note.py" --id <N> --text "<sentence>"
```

Add `--dry-run` first if the sentence is worth showing Jon before it lands.

4. The helper refuses to post when anyone but Jon is the assignee, because a comment
   notifies the owner. If it refuses for that reason, show Jon the draft and stop.
5. Report in one line in chat that the comment went up, with the item number.

On a machine with no tracker configured this command does nothing useful: the helper says
so in one line and exits without posting, and that line is the whole result to report.

If `az` is not logged in, say so and stop rather than retrying. A 401 that persists after
a fresh `az login` usually needs `az logout` first, because a cached DevOps token gets
replayed until it expires.
