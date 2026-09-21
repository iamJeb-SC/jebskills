# /desk design, 2026-09-09

## What this is

`/desk` is a foreman. It plans work, saves a prompt per run and hands out the launch line I paste into a fresh session, checks what comes back against data, and tells me at close what actually changed. It never builds. It holds one chat session for a whole day so I can also use it for high level questions, which makes its own context the scarce resource, and most rules below exist to protect it.

`/orchestrate` is a separate thing for later, taking one epic and owning it for weeks. The desk is my day. The seed for both is `Analytics Team/Repeat Purchase Measurement & Customer Value Reporting/docs/Epic-94244-Orchestration.md`, which I wrote by hand and which this is meant to replace with something repeatable.

This is the small version. An earlier draft carried a gate hook, deploy locks, an inbox file and a per run file, and three separate reviews on 2026-09-09 killed all four. What they cost is listed under "Cut and why" so nobody rebuilds them without a reason.

## Invocation

`/desk` with no argument opens the day and prints the open screen. `/desk 94266` or `/desk <a few words>` opens or resumes a thread and dispatches it. `/desk check` re-reads what has come back since the last screen. `/desk close` prints the close screen and hands off.

A number resolves through `ado_read.read_item`, which refuses an item assigned to anyone but me. Free text means no work item exists yet, and the thread lives under a slug until one is raised, at which point the file is renamed and relinked.

## The two roles

`/work` builds one item in its own worktree. `/desk` decides what to build, in what order, and whether what came back is true. `/work`'s phases do not change. One field is added to its run record, and that is the whole change.

## What the desk may touch

The line is ownership, not file size and not file type. A one line correction to a BRD is still a number a worker will build against, so it goes to a worker.

The desk owns `_Runs/` and its own scratchpad, and nothing else. Workers do not write there. A worker that wants a change to a shared document writes the text into its own scratchpad and hands it back, and the desk merges between waves. That convention already exists in the epic ledger and it held.

Everything else is a worker's: code, SQL, PBIP, semantic models, report companion docs, deploy scripts, and anything reaching a database or the Power BI service.

This is held by skill text and by me watching, not by a hook. A hook was designed and cut. The `/work` gate is allow by default and keys on run ownership by worktree containment, and a call made in the main checkout matches no run and is allowed unconditionally, measured in `gate_production.py` at the `if target and rec:` branch. So a desk gate would be a second policy engine rather than a reuse, it would deny me the ordinary doc edits I ask this same session for all day, and there is no recorded incident of a foreman building. The rule earns its place in the text; the enforcement does not earn its cost yet.

## Reading budget

The desk reads `_Runs/`, run record JSON, the board feed, and Azure DevOps item fields and comments. It reads nothing else with its own eyes. No diffs, no SQL files, no PBIP, no BRD, no transcripts.

Every other fact comes from a subagent. There is no word cap on what one returns, because a falsifier verdict truncated to fit a cap is the exact failure the falsification gate exists to prevent. The cap is on shape instead. Every brief answers a named question list, carries the measured number and the query that produced it, and never narrates method or dumps a file.

The arithmetic matters and the first draft got it wrong. A wide recon brief measured 2,400 tokens on 2026-09-09. Thirty of those is 72,000 tokens, which is 7.2 percent of a one million window and 36 percent of a two hundred thousand one. So the count of briefs is the budget, not their length, and the desk plans for roughly fifteen a day with falsifier returns budgeted separately because they are deliberately uncapped. If the session is not running on the large window, the desk says so on the open screen and cuts the brief count.

Every agent gets its own scratchpad subdirectory at `<scratchpad>/<item>/<agent-label>/`. Two sessions have already collided over a shared root and one overwrote the other's query file. This is a brief convention, not an enforced one.

## Derived state, durable judgment

Anything a machine can recompute is never written down. Open threads, run phases, verdicts, worktrees and work item states all come from the run records plus the feeds below. A ledger that hand maintains those goes stale and then lies, which the seed document proved by carrying a "Live work item state, read 2026-09-04" section that was wrong five days later.

The authority for my own work item state is `_Journal/scripts/reconcile.py --emit json`, which issues a project agnostic query with no area or project filter and already buckets my assigned items and computes unreflected commits and dirty trees. The desk calls it rather than writing a query.

`_Tooling/board/out/board_data.json` is enrichment on top of that, not the source. It is real and current, rebuilt by the enabled `PBI Board Refresh` scheduled task at 08:40 and 12:30 Monday to Friday, and it carries epic and sprint which reconcile does not. But it is scoped to the `Axis Code\Platform Engineering` area path: measured 2026-09-09, all 778 open and 1,998 closed items resolve to Axis Code and Business Intelligence never appears. So it cannot see the Resolved bugs left behind in Business Intelligence by the 2026-07-25 move, nor genuinely active items in the legacy Platform Engineering project, which are the two buckets the project instructions call landmines. An item that reconcile returns and the board feed cannot resolve is shown with its epic blank rather than dropped.

What gets written is what cannot be rederived: rulings and the reason, the numbers a ruling was made on, traps a run discovered, conflict domains, and what is blocked on a person outside the team.

There is one named exception, and it exists because two screen features have no other source. Nothing anywhere stores a prior work item state: reconcile selects state at query time with no `StateChangeDate` and no history, the board feed is a stateless overwrite whose `board.previous.html` is a rollback copy rather than a diff, and `_Journal/.state/last-reconcile.json` holds counts rather than per item state. So the close screen's `Active -> UAT` column and the open screen's new and changed markers both need a cut point. `_Runs/.state/seen.json` holds item to last seen state and thread to last screen time, is written at every screen, and is the only derived thing the desk persists. It is stated here rather than assumed to already work.

One consequence of that has to be handled rather than discovered. `reconcile.py` excludes Closed, Removed, Done and Completed from what it returns, so an item closed today drops out of the current set entirely. Comparing the two sets alone would therefore never produce the `Active -> Closed` row, which is the transition most worth seeing on a close screen. So an item present in the seen state and absent from the current set is reported as having closed, with its last seen state as the before and `Closed or removed` as the after, rather than being dropped silently. That reads slightly wide, because the reconcile filter cannot tell a close from a removal, and saying so is better than printing nothing.

## Where things live

`_Runs/` sits at the repo root beside `_Journal/`, `_Tooling/` and `_SqlCatalog/`, and takes the journal's shape so a day can be browsed.

```
_Runs/2026/09/2026-09-09.md        the day, open and close screens verbatim
_Runs/threads/94266.md             rulings, traps, and blocked-on-a-person
_Runs/threads/scone-alerting.md    an itemless thread, held by slug
_Runs/.state/seen.json             last seen item states and screen times
```

The name is `_Runs` rather than `_Ledger` because `_Journal/.state/ledger.jsonl` already owns that word in this repo and two things called the ledger is how a wrong file gets edited.

`_Runs` has exactly one writer, the desk, one session at a time. Workers never write there. That is a constraint rather than an observation, and it is written down here because not having written it down cost three rounds of review on Task 2 chasing contention that cannot occur. Writes are atomic so a crash cannot leave a half written file, and there is a lock so that two desks cannot silently lose each other's entries, but neither is licence to treat the store as a concurrent one. Anything that wants to be a second writer needs a design change rather than a wider retry.

Machine state stays outside the repo where it already is, in `~/.claude/state/work/runs` and `finished`. Per run JSON churn is not history.

The journal gets one line per day pointing at the desk day file. `_Runs/` rides the journal commit rather than becoming a third one, because it is the same class of thing: a dated record of the day that carries no work item number. That is more than a markdown edit. `git_commit_journal()` in `_Journal/scripts/reconcile.py` hardcodes its file list to the day file and the journal ledger, so the list has to gain `_Runs/`, and `wrapup.md` has to say so at step 5. Left alone, step 4 would sweep untracked `_Runs` files into the project commit under whatever work item is in play, which bundles desk logs with unrelated feature work. The two commit rule in `CLAUDE.md` still holds and its journal side simply widens.

## The morning open

The open is where a red thing gets caught, because catching it at close costs a whole day of it being red. A reconciliation check failed five nights running and the published report painted a red banner on every page for four days before anyone read it.

The open reads yesterday's day file and re-verifies each hands item against the check that item recorded, lists what came back overnight from the run store, dispatches a falsifier for anything that returned after yesterday's screen and qualifies under the rule below, reads the two feeds for work item state, and runs the alert sweep. Then it prints one screen and stops on a proposed first move.

```
DESK OPEN  2026-09-09 08:42              window 1M   3 threads   1 blocked

-- OVERNIGHT -------------------------------------------------------------
RED    CrosswalkContactHasOpenRow failing 5 nights, banner red on all pages
SLOW   usp_RunAll 216s -> 495s over 4 nights, still climbing
BACK   94368 RFM spec returned 22:10, falsified FAIL, 1 refutation

-- THREADS ---------------------------------------------------------------
   94266  latency bases    age 1d   out 09:14 Mon   back  --     running 23h
 ! 94368  RFM spec         age 2d   out 09:16 Mon   back 22:10   FAIL 1 ref
 + 94262  retire copies    age 0d   not dispatched

-- YOUR HANDS ------------------------------------------------------------
where     task                                           for     blocks  age
Desktop   open RPM and CV, verify internal/test = 1,207  94391   UAT     1d
Service   Manage Permissions, kill org-wide link x3      94262   UAT     6d

-- DECISIONS -------------------------------------------------------------
extension dating ruling       ####------  4d   blocks 94260

-- OUTSIDE ---------------------------------------------------------------
who           what                         asked        waiting
Tom, Jesse    12 Azure role assignments     2026-08-31   9d
Greg          3 metric definitions          not asked     --

-- TODAY -----------------------------------------------------------------
dispatch 94269 Salesforce ingest, no conflict, weeks long
hold 94260 until the extension ruling lands
```

The first column is a delta marker, `+` for new since the last screen, `!` for changed, `-` for an item that has left the set, and blank for unchanged.

Two rules go with it. Every row the diff returns can carry a marker, including a departure, because a screen iterates the diff and a marker that raises on one row kills the whole screen. And a screen replaces the seen items outright rather than merging today's over yesterday's, so a departed item is reported once and then stops. Merging is the more natural thing to write, since the screen timestamps have to survive the same save, and it would report the same closed item every day forever. Thread age runs from when the thread opened, not from today's dispatch, because `running 7h` reads the same whether the thread started this morning or last Thursday.

Decisions and outside are two queues on purpose. A ruling is mine to make and its clock is my own. A role assignment from Tom and Jesse is a person I have to chase, and the difference between "asked nine days ago" and "asked nobody yet" is the whole content of that row.

Alerts come from three places that already exist and cost keyed reads rather than scans: `cust.vw_BatchHealth` for status and blocking failures, `cust.vw_Reconciliation` for the per check results, and `cust.RestatementLog` for drift, which holds 650 rows. All three were confirmed present in the catalog on 2026-09-09 rather than assumed. Drift is never a standing section. It appears only when a number I have already published moves.

Leaks are the opposite, a standing section on both screens with its own heading and its own coverage sentence, rather than a line on the alert channel. A run that crashed never reaches the archive on its own, and making that visible is the whole reason the desk reads the live run directory at all. A leak carried on a general channel is a leak that goes missing the first time whoever assembles the screen forgets to add it, and the screen would then print a page of honest sounding empty sections over a crashed run.

All three are `cust` schema objects and that schema belongs to one epic. On a day spent on BOP triage, YREG or Certlocity the sweep has nothing to read, so the section must say what it covered rather than printing a clean result. An empty alert section that reads as "nothing is wrong" when it means "this check does not cover today's work" is the same failure as a guard that cannot fire.

## Dispatch

The desk writes a prompt, saves it under the thread, and prints one launch line for a fresh terminal. The line carries `/work`, the thread key, the saved file and the line its block starts on, so the session comes up inside `/work` and reads the brief itself. Measured on 2026-09-19 and 09-20: a brief pasted as a block fired 0 of 2, because a long paste collapses to a placeholder the input box will not run a command from, while the launch line fired 9 of 9 including a 136,841 character thread file.

```
claude -n "94266_9-9_latency bases"
```

The launch line also carries the model and the effort, so the tier is a decision the desk makes from the brief it just wrote rather than one I make at the terminal. Both flags were verified on 2026-09-09: `--model` takes an alias, and `--effort` takes one of low, medium, high, xhigh or max.

```
claude -n "94266_9-9_latency bases" --model opus --effort high "/work 94266 brief: the block headed ## Dispatched 13:41, starting at line 101, in C:/Git/PowerBI/_Runs/threads/94266/2026-09-09.md. Read that block whole from that line and run it as the task."
```

The line number is part of the pointer because the heading alone was not enough. Measured on 2026-09-20 against a thread file holding three 42,000 character waves, a session that read from the top got 55 of 149 lines back, capped with no error and no truncation notice, and those lines were the first wave rather than the one the line named.

The rule is deliberately asymmetric. The default is Opus at high effort, and dropping below it needs a positive reason rather than an absence of one, being that the brief names every file, every interface and every number and the run is transcription plus testing. Anything that judges a verdict, measures something, reconciles two figures that disagree, deploys, or moves a number I have published stays at the ceiling. A falsifier attacking a published number goes to xhigh. The cheaper tier is not the saving it looks like, because a weaker model takes two to three times the turns on multi step work, so it often costs more in both context and wall clock while also being the one that misses something. A missed defect costs a whole rework cycle, and that asymmetry is the whole argument.

The same floor binds every subagent `/work` dispatches, not only the session I launch. A cheap falsifier is the worst place in the system to save money, because its entire job is catching what everything else missed.

The name is `<item>_<M-D>_<title>`. With no work item the item part drops and the title runs longer. Verified 2026-09-09 against the installed CLI, version 2.1.266, where `-n, --name` sets the display name at startup and there is no way to set it from inside a running skill, so the launch line is how it gets set and I never type `/rename`.

Every brief carries three blocks the desk generates rather than the author remembering. The house constraints, being no unbounded scan or aggregate on prddb09, no write to production outside an approved change, Salesforce read only with SOQL and never Apex and always a LIMIT unless an aggregate, the scratchpad rather than the repo, and its own scratchpad subdirectory. The file ownership set, being what this run owns, what it must not touch, and the instruction to hand exact lines back instead. And the thread's trap register, because a trap one run discovered is what kills the next one.

The desk holds the file to thread map and refuses to dispatch a brief whose declared files intersect a live thread's. That is wave planning, and it is what actually held on the epic when the exclusive token scheme did not.

## Return and falsification

The desk learns what a run did by listing both directories of the run store, at open, at close, and when I type check. Nothing polls, because a poller would spend context all day. I never delete a node or a session to signal anything, since that can kill a build.

Both directories, not just one, and this is the correction that matters most. `~/.claude/state/work/finished` carries the item and a timestamp in each filename and is the obvious inbox, but a run that dies never reaches it on its own. The session end sweep sets a dead run's phase to `orphaned` and leaves the file in `runs/`, and nothing automatic ever promotes it. Measured 2026-09-09, one record sat orphaned in place for four days and reached `finished/` only when a human released it. So the desk lists `runs/` as well and surfaces anything whose phase is `orphaned` or whose heartbeat is older than the four hour staleness threshold. A run that crashed is otherwise invisible to me for as long as I fail to notice it myself.

Neither the run record nor the completion comment is believed. Both are a worker's account of itself. A returned run gets a fresh falsifier subagent with a concrete list of things to disprove against data, and the desk keeps the verdict and the number and nothing else. A falsification that finds nothing is a failed falsification and gets rerun with a sharper brief.

The falsifier is not automatic on every return, because a run that answered a question changed nothing to falsify. It fires when the run deployed, when it moved a number I have published, or when it came back with no measurement at all.

Before a returned run is accepted, its change table and its baselines are compared against every other run returned in the same wave. Two runs measuring one baseline to different values, or two naming the same object, holds both rather than merging either.

A returned run is also checked against the ruling register. Every ruling in `thread.md` records the numbers it was made on, with their values and dates, and a returned run that moves one of those inputs raises a stale ruling alert instead of proceeding. The seed's near miss was this exact shape: a ruling taken on an estimate, and a baseline conversation sequenced around a figure that then moved.

A verdict I overrule is written to `thread.md` as a ruling, with the measurement it disputes and the condition that would make the refutation real again, and every later falsifier brief in that thread carries it as a known false positive. Without this the desk can only rerun a falsifier that found nothing, and has no way to say the check is what is wrong.

## The close

The close prints the open's sections with two added, writes the whole screen to the day file, sweeps for leaks, and hands off.

```
-- CHANGES ---------------------------------------------------------------
run    object                     where      action                    impact
94391  cust.PurchaseEvent         sdproddw   + isInternalTest column   unmeasured, 0 readers
94266  sql/11_cohort_latency.sql  repo       + real-only latency views MAJOR, 2 cards, BRD 6.1

-- ADO -------------------------------------------------------------------
94391  internal/test flag      Active -> UAT     db half proven, report half open
94266  count-based metrics     New    -> Active  dispatched, both bases building

-- UNDOCKETED ------------------------------------------------------------
found by  finding                                      belongs under
94266     drop dead cust.PurchaseEvent.productFamily   Feature 94254
94391     index or persist the suppression list        Feature 94254
```

The Impact column is never free text and never eyeballed. A worker runs `_SqlCatalog/_scripts/Find-ImpactedObjects.ps1` for the object with `-OutCsv` and counts the rows, rather than reading its console output, which prints several different counts and returns no single structured value. The script was read in full on 2026-09-09 and touches nothing but local catalog CSVs, so it runs offline and covers both `prddb09` and `sdproddw`. A reader is a row the script marks report facing, not a row of the CSV, measured 2026-09-10: `cust.PurchaseEvent` returns 26 rows and zero readers, so counting rows would have scored this very example at 26. Two different zeros come back and they mean opposite things. An empty closure, which the script signals by writing no CSV at all and exiting zero, is the dependency graph's own claim that nothing reads the object, and that reads `none`. A closure with rows in it but no report facing row is the query text corpus's claim, and that corpus is the incomplete half, so it reads `unmeasured`. The measured basis is that 159 of 409 datasets return no query text at all, recorded in `AB#92316 BOP Appt Structure Change Reports/02-Downstream-Report-Inventory.md`, and unread is not no. A confident zero over an unread dataset is worse than no answer, because it tells me nobody reads an object I am about to change. The `2026-08-10_Manual_Snapshot` corpus is not a source for this: it was checked on 2026-09-09 and holds zero rows for the `cust` schema, having been captured for the YREG and BOP appointment work and frozen 2026-08-15.

Undocketed findings are the category that evaporates overnight. The seed carried three findings and four report defects with no work item for days. The desk raises them through `ado_write.create_item` on one word from me.

The change table is also checked against the `_SqlCatalog` capture diff for the day, which is a free record of what actually landed in sdproddw. Anything that landed and matches no thread becomes an unclaimed alert.

## Close-out sequence

Print the screen, write it to the day file, then sweep for leaks: runs stuck in build with no verdict, worktrees not removed, prompts dispatched with no run record after fifteen minutes, which means I never pasted it, and any commit or modified path mapping to no open thread or to two. A run in build with no verdict gets a recovery brief that inventories what is on disk against what is referenced and what is deployed, and reports inert against broken, rather than being listed as an orphan and left.

Then hand off: `/journal` for the day's decisions, `/wrapup` for commits and Azure DevOps.

The day file is written incrementally rather than only at close, so if the session runs out of window the newest state is already on disk and `/desk` reopens against it.

## The one change to /work

`/work` carries hands items out of the session and into its run record. A session is the worst place to remember that someone has to open Desktop, verify a number, republish, or click Manage Permissions, and today that knowledge dies when the session ends. Each hands item names the place, the task, the run, whether it blocks UAT, and the check that proves it done. A hands item blocks its run reaching UAT by default, and I release it by naming the item, as `/desk done 94391`.

Naming the item is required and the bare word is forbidden, which corrects the first draft. `gate_prompt.py` fires on every session with no matcher, and its ownership test matches a record on either its worktree or its `repo`, which for every run in this repository is the main checkout the desk sits in. So the word `release` typed at the desk matches every record tied to this repository and finishes all of them at once. It refuses a run that is actively building, so it cannot corrupt a live build, but it sweeps every paused or orphaned record into `finished` on one ambiguous word with no way to say which. That is a hazard today, before any of this is built, and it is worth knowing separately from this design.

A hands item may also name a precondition. The desk dispatches the precondition and shows the row as blocked until it clears, so I am never handed a Desktop open that a TMDL sweep would have failed.

## Two /work defects found on the way

Neither is the desk's to fix and both want their own item.

`verdict` is null on all eleven finished run records, so `/work`'s falsify phase is recording nothing structured. The desk is designed not to trust a verdict anyway, but a null one means there is nothing to compare a fresh falsification against.

One finished record carries `worktree: null` while its own baseline shows it worked in `C:\Git\.worktrees\PowerBI-ab-94275`. `tree()` falls back to `repo` when the worktree is null, so a live run in that state would match calls made in the main checkout, which is the ownership key the whole gate rests on.

## Cut and why

A PreToolUse gate stopping the desk building. The `/work` gate is allow by default and a main checkout call matches no run, so this is a second policy engine rather than a reuse, and it would deny the ordinary doc edits this session exists to make. Skill text instead.

Deploy locks. `STALE_HOURS` is 4 and only a manual `run_record.touch` advances the heartbeat, so a build spending four hours between landed deliverables goes stale while still running and a second run would take its object believing the lock released. There is no automatic heartbeat to build on. Wave planning by file ownership is what held on the epic; the lock waits for a real collision and for a liveness signal that works.

An `inbox.jsonl` and a SessionEnd hook to write it. The `finished` directory already is the inbox, and SessionEnd is silent on a crash or a closed window, so the file would be lossy where the directory is not.

A per run markdown file. It would be a third copy of the completion comment and the run record, and having a worker write its own change table contradicts the rule that a worker's account of itself is not believed. The change table is assembled by the desk from a measured impact closure.

## Not building

No poller and no daemon. No `/orchestrate` yet, and no epic ledger automation, which stays hand written until the desk has run for a while and shown what it needs.
