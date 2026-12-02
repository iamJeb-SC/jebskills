Read this when the item is not ready: more than six fields are open, or the done field (expected for fix, done for answer, outcome and done for build) is unknown.

Post the gap with `ado_write.post_comment(item, text, max_chars=1200)`, which refuses a longer one, then stay in spec and build nothing. The comment is an ask of at most 1200 characters. It opens with a clause saying the item cannot be built as written and why. Then up to three sentences, one per blocker, naming the blocking object, not the measuring. Then the asks, each to whoever can answer: what Product must supply, which decision is Jon's, what another team must unblock.

No file path, line number, constraint or trigger name, commit hash or document section unless the ask needs it; evidence waits for pushback. A gap only Jon can close is also the "blocked on a decision" ping in SKILL.md's Pings section, and an item waiting on someone else's answer moves to On Hold.
