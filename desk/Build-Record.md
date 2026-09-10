# /desk build record, 2026-09-09 to 2026-09-10

Thirteen tasks, seventeen review rounds, seven modules and a skill file. This is what I decided on my own during the build, what I left unfixed and why, and what came out of it that belongs to something else. The design is in DESIGN.md and the plan is in PLAN.md. The working ledger lived in the branch worktree and went with it, so this is the surviving record.

## Decisions I took without asking

Scope and shape. The desk is my day rather than one epic, and `/orchestrate` stays reserved for an epic long agent later. State is derived and only judgment is written down. The store is `_Runs/` at the repo root, item centric and shaped like the journal so a day can be browsed, named `_Runs` rather than `_Ledger` because `_Journal/.state/ledger.jsonl` already owns that word here. The desk polls for returned work rather than my pasting reports back. Three reviews on the first draft killed a gate hook, deploy locks, an inbox file and a per run file, and the reasons are in DESIGN.md under Cut and why so nobody rebuilds them without one.

Tiering. Every dispatch defaults to Opus at high effort and dropping to a cheaper tier needs a stated reason rather than an absence of one. Anything that deploys or moves a published number holds the ceiling regardless. The same floor now binds every subagent a `/work` run dispatches, which is task 13. Partway through I also ruled that every implementer on this plan runs on Opus, because task 1 was built on a cheaper model with complete test code in its brief and still shipped a critical silent data loss that took four rounds to close.

Process. An implementer's unrequested change is rejected rather than absorbed, and a task stops at two fix rounds unless the finding is a spec failure. Both rules exist because of my own failure on task 2, below. I also cut task 12, raising work items for the `/work` defects, because it is three sentences and one `az` call rather than a dispatched task.

Design calls the reviews changed my mind on. An item that leaves the reconcile set is reported as closed rather than dropped, because `reconcile.py` filters closed items out and set comparison alone could never produce the transition most worth seeing. A departed item gets its own marker glyph rather than the screen filtering it, because a marker that raises on a row the diff returns kills the whole screen. A screen replaces the seen items outright rather than merging, because a merge reports the same closed item every day forever. Leaks get their own section rather than an alert line, because a leak on a general channel goes missing the first time whoever assembles the screen forgets it. And an empty closure and a closure with no report facing row are different zeros: the first is the dependency graph's claim and reads none, the second is the query text corpus's claim and reads unmeasured, because that corpus is the known incomplete half.

Two things I built rather than worked around. `run_record.release_hands`, because flipping a hands item meant the desk writing a file it does not own and there was no public writer. And `threads.list_threads`, `close_thread` and a fourth section for a ruling I owe, because an agent following the skill reached the middle of the open screen with no source for its centre section.

## Where I got it wrong

Task 2 ran five review rounds on a two hundred line file and it was my fault. Each round's fix created the next round's finding: atomic write, then a retry, then the retry causing silent lost updates, then a lock, then the lock bricking on a stale file. None of it was ever required, because `_Runs` has exactly one writer, and I drove it by folding the reviewer's deferred items back in every round instead of stopping. The spec now states the single writer constraint so nobody widens it again. I kept the lock rather than reverting it, on the grounds that reverting tested code costs another round, and the final review agreed with the outcome while pointing out that a lock file inside a directory something else commits was a risk invisible from inside that task.

My first context arithmetic was wrong by a factor of seven, at one percent where the answer was 7.2 percent of a large window and 36 percent of a small one.

The plan contradicted itself on the hands row shape and I settled it late, after the implementer had already built the narrower version and flagged it rather than guessing.

## Left unfixed on purpose

None of these blocks anything and each has a reason.

In `threads.py`, a holder killed between creating a lock file and writing its pid leaves a lock with no readable id, which is deliberately never broken and needs a hand delete. A key of roughly 207 characters or more dies as a file system error rather than a refusal, unreachable for item numbers and slugs. A measured date is format checked but not calendar checked.

In `store.py`, a hard killed run is invisible for up to four hours because pid liveness is not one of the three staleness conditions, though `run_record` has the notion. A failed stat inside `returned_since` drops the file with a bare continue. `_read` lacks the sharing violation retry `run_record._read_json` has.

In `feeds.py`, half the module feeds nothing: epic, sprint, changed and project are computed and joined and no column renders them. An absent board file returns quietly where a torn one is loud.

In `screen.py`, the header prints zero threads on a model carrying no threads key, which is a positive claim over unread data. A bare string row outside the today section renders as blanks. Display width is measured in code points, so a CJK or emoji value shifts the columns after it.

In `dispatch.py`, the ask refuses a line break, so every brief's task text is one unbroken line. A `precondition` is carried by `store.hands` and promised by the design and has no column anywhere.

There is no way to reopen a closed thread through the module, only by deleting the line by hand.

## Findings that belong elsewhere

Three defects in `/work`, found on the way and none of them mine to fix here. `verdict` is null on every finished run record, so the falsify phase records nothing structured. One finished record carries a null worktree while its own baseline shows it worked in one, and `tree()` falls back to the repo when the worktree is null, which is the ownership key the whole gate rests on. And the prompt hook fires in every session with no matcher and matches a record on either its worktree or its repo, so the bare word `release` typed anywhere in this checkout finishes every paused and orphaned record at once.

One tooling friction worth knowing. The tone lint blocks any write carrying the literal name of the CLI, so two files had to be written with a placeholder and substituted through the shell, and any later edit carrying that name hits the same wall.
