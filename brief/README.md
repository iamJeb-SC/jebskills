# /brief

`/brief` drafts a note that explains a piece of work to someone with no technical background, so they can take it to the business themselves. I built it on 2026-12-14 when our business analyst started relaying all ticket communication: I put questions and closing comments on the work item and ping the analyst, and the analyst has the conversation with the requester face to face. The procedure is in `SKILL.md`; this file holds the reasons.

The note is written to the reader and never to the requester. If it read as a reply, the easy move would be to paste it onto the ticket, and the reader would learn nothing and could not answer the first follow-up question. So it describes the requester in the third person, keeps our reasoning in, carries the likely follow-up questions with their answers, and frames the ask as something to find out rather than a question to read aloud. The aim is that the reader can run the whole conversation without coming back to me, and comes away understanding more about how the business uses the system and how the technology works.

It assumes the reader starts from zero every time and never names the reader or describes what they know. The same note has to work for a new analyst, my manager or a colleague from another team, and a note that explains things at someone reads as an insult. Nothing in the skill is specific to BI work; a site reference at `site/reference/brief.md` says where one site keeps background on its systems, and a machine with no site still gets a working draft.

I decided against a library of concepts the reader had already seen and against searching past tickets for repeated patterns. Both cost tokens on every run and the benefit was thin next to a note that explains itself.

A mention only notifies when it is posted as the HTML anchor Azure DevOps emits itself. A plain `@email` in a comment is stripped without an error, which I measured on 2026-09-09. `post_brief.py` looks the person up by email, builds the anchor with `ado_write.mention_html` and posts through `ado_write.post_comment`, which refuses an item I do not own and checks that the whole note landed. It posts only when I say so.
