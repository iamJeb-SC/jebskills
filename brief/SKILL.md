---
name: brief
description: Use when the user types /brief with a work item number or a few words. Drafts a note that explains a piece of work to someone with no technical background, such as a business analyst who relays tickets or a manager, so they can talk it through with the business face to face without coming back with questions. Drafts in chat; only on the user's word, creates a "Reply to requester" task for that person under the work item, or posts the note as a comment.
---

# /brief

A brief is a short note that teaches its reader what a piece of work is about, so they can carry the conversation with the business themselves. It is written to that reader, never to the requester, so it cannot be pasted onto a ticket as a reply. Reasons are in `README.md` beside this file.

`<tooling>` is `install.tooling_root` from `~/.claude/hooks/work/site.json`, written as a literal absolute path in every command. `<org>` is `tracker.org` from the same file. A site reference, when present, is `~/.claude/hooks/work/site/reference/brief.md`: read it at step 1, because it says where this site keeps background on its systems and defines the terms that come up.

## Steps

1. Gather. With an item number and a tracker (`tracker.kind` in the site file is not `none`), read the item and its comments:

```
az boards work-item show --id <item> --org <org> -o json
az devops invoke --org <org> --area wit --resource comments --route-parameters "project=<System.TeamProject>" workItemId=<item> --api-version 7.1-preview -o json
```

Decode the output as UTF-8 with errors replaced, since some descriptions arrive in a Windows code page. A mention in a comment comes back as `@<GUID>`; the comment's `mentions` array confirms it, and `ado_read.identity` or the item's people fields give the name. A comment that misstates where the work stands goes on the open list. Read the parent when the item alone does not say what the work is for. Read the site reference and whatever the user points at. Find the facts yourself, and treat the user's own decisions recorded in this session or in its memory as a source the user gave: what was asked, who asked and what they use it for, what is actually going on, what the options are, what has already been said to the requester.

2. Pick the kind from the item and the user's words, and say the pick in one line: question (the requester has to decide or tell us something), closing (the work is done), or update (where a piece of work stands, usually for a manager).

3. Draft it in the shape below, then check it by writing two lists to `brief-<item>-check.txt` in the scratchpad. These lists are the check itself, so write them out in full rather than checking in your head.

Terms: every system, tool, form, form field, report page or card, acronym, internal project name, person's role and piece of jargon in the draft, each with the plain definition the draft gives it, quoted. Any term with no definition in the draft gets one or is replaced with plain words. A term defined in an earlier brief still gets defined here, because each brief stands alone.

Claims: every fact the draft states (numbers, dates, durations, causes, what was asked, what was said and to whom, what the requester will or will not lose), each with its source: the item, a named comment and its date, a document path, a query, or the user. A claim with no source comes out of the draft and goes on the open list. A claim on the open list never also appears in the draft as fact. Figures that should add up are added up.

Then read it once as someone who has never heard of any of it and is about to hold the conversation, list each question the requester is likely to ask that the note leaves unanswered, and answer it in the note or put it on the open list.

4. Show the draft in chat, plain, inside one fenced block with nothing else in it. Under the block, in one message, give the open list: anything you could not confirm from a source and any question only the user can answer, each with your best guess. Write the draft alone, without that list, to a file in the session's scratchpad named `brief-<item>.txt`, as UTF-8 with one blank line between paragraphs, and rewrite it after each change the user asks for.

5. Post only when the user says to, in words that name posting or creating the task. Who it goes to is the user's call, by name or email address; a name alone is turned into an address from the item, the site reference or memory, and asked for when none of them has it. Never ping or assign anyone during testing or on your own judgment.

A question or a closing goes up as a task named "Reply to requester" under the item, assigned to the reader, with the note as its description. No comment is posted as well, so the note lives in one place, and the reader closes the task once the requester has been answered. Run the dry run first and look at what it prints, then create it:

```
py -X utf8 <tooling>/brief/post_brief.py --id <item> --file <scratchpad>/brief-<item>.txt --reply-task <email> --dry-run
py -X utf8 <tooling>/brief/post_brief.py --id <item> --file <scratchpad>/brief-<item>.txt --reply-task <email>
```

An update owes nobody a reply, so it goes up as a comment: the same two commands with `--mention <email>` in place of `--reply-task <email>`. Use that for a question or a closing too when the user asks for a comment.

The item's own state is left alone. The script refuses an item the user does not own, a second reply task while one is still open, a note that fails the tone lint and a note holding chat markup. When a reply task is already open, tell the user its number and let them decide. With no tracker there is nowhere to post: say so and stop at the draft. Tell the user in one line that it went up, with the task number when there is one.

## The shape

Plain paragraphs, no headings, no bullets, no bold. Each paragraph opens with a sentence that says what it is for. Aim for 300 to 500 words; a part with little to say gets one sentence, and a part with nothing to say is left out. When it runs long, cut background before definitions or follow-up answers.

Question. First, what they asked for, in business terms: who the requester is, what they use this for, and what they noticed, in their own words where those help. Second, what is going on: the general pattern first ("some reports were built with a fixed date window, and every one of them eventually fills up"), then this case. Third, enough background on how the business uses it and how the technology underneath works to follow the second paragraph and the conversation, and no more. Fourth, what we need to learn from them: the decision in terms of outcomes, each option with what they gain and what they give up, and which one we would pick and why. If the requester has already been asked on the ticket, say when and what was asked, without saying who the comment was addressed to. Fifth, what they are likely to ask, each as "if they ask whether X, the answer is Y, because Z". Last, what happens after each answer: what we do and roughly how long it takes.

Closing. What they asked for, what was wrong in plain terms, what changed, what they will notice and when, what they are likely to ask with the answers, and anything worth confirming with them.

Update. Written to the reader as the person who will be asked about it. Where it stands in one sentence, what it is for in business terms, what is done and what is left, what is in the way and whose decision it waits on, when it is expected to finish or that no date is set, and what the reader is likely to be asked about it with the answers.

## Rules

Every fact has a source. Each claim traces to the item, its comments, a document, a query result or the user. Never expand an acronym, name a cause, give a date or a time estimate, or say what someone said, decided or was told from a guess or from memory. A comment on the item is not proof the requester saw it: say where it was posted and leave out whether they read it. A term you cannot define from a source is either left out, described by what it does ("the second view the report reads"), or listed under the draft for the user to answer.

Written to the reader about the requester, for the question and closing kinds; an update is written to the reader about the work. The reader is "you" and the requester is "they" or is named as the item names them, with their team. Frame what the requester will hear around the reader's conversation ("when you talk to them, the thing to find out is...", "you can tell them the claim is off the list now"), so no sentence reads right pasted onto the ticket. Our pick is given as advice to the reader ("if they have no preference, steer them toward the first, because..."), and a status fact as something the reader can pass on ("you can tell them nothing has been built yet"). No greeting, no sign-off. The ask is described as something to find out ("we need to know whether they would accept..."), never written as a question to read aloud. Our reasoning stays in ("we would pick the rolling window because..."), which is what makes it a briefing and not a reply.

For a reader who starts from zero. Every term a person outside technology would not know is either replaced with plain words or defined in a clause the first time it appears, acronyms included. Ordinary office words need no definition. A report or project name counts as a term: say in a few words what it is for. The requester's team is named only when a source names it. Numbers carry their unit and what they mean to the business. A comparison to something everyday is fine once, when it truly fits.

Never talks down, and never about the reader. No "simply", "just", "obviously", "as you may know", "don't worry", "in layman's terms". The reader is whoever the user later mentions, and the draft does not depend on who that is: it never names the reader, never describes what they know or do not know, and would read the same to a new analyst, a manager or a colleague from another team.

Role-neutral. The skill knows nothing about any one field; the site reference and the item carry the specifics. Explain the field's ideas as plainly as any other.

Voice. The user's own, first person, plain, specific, past tense for what already happened. Nothing says how it was written. The house tone rules apply, and the post script lints the note before anything leaves the machine.
