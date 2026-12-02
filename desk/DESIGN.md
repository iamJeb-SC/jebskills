# /desk design, 2026-09-09

## What this is

`/desk` is a foreman. It plans work, saves a prompt per run and opens it as a station on the nodeterm canvas, falling back to a launch line I paste into a fresh session when canvas control is not available, checks what comes back against data, and tells me at close what actually changed. It never builds. One desk runs per concern, each as its own session addressed by the name and ref `ListAgents` prints for it, and its context is the scarce resource, so most rules below exist to protect it.

A command that takes one epic and owns it for weeks is a separate thing for later. The desk is one concern's foreman. The seed for both is `Analytics Team/Repeat Purchase Measurement & Customer Value Reporting/docs/Epic-94244-Orchestration.md`, which I wrote by hand and which this is meant to replace with something repeatable.

This is the small version. An earlier draft carried a gate hook, deploy locks, an inbox file and a per run file, and three separate reviews on 2026-09-09 killed all four. What they cost is listed under "Cut and why" so nobody rebuilds them without a reason.

## Invocation

`/desk` with no argument, or `/desk <concern>`, resumes the concern and prints its status. `/desk 94266` or `/desk <a few words>` opens or resumes a thread and dispatches it. `/desk check` re-reads what has come back since the last cut point and runs the hands pass, which clears a row whose structured check passes and re-asks or drops a row left open too long. `/desk done <item>` releases one hands row by name. `/desk close` closes the concern and hands off. The concern comes from the argument, else from a session label of the form `desk-<concern>`, else I am asked.

A number resolves through `ado_read.read_item`, which refuses an item assigned to anyone but me. Free text means no work item exists yet, and the thread lives under a slug until one is raised, at which point the file is renamed and relinked.

## The two roles

`/work` builds one item in its own worktree. `/desk` decides what to build, in what order, and whether what came back is true. `/work`'s phases do not change. One field is added to its run record, and that is the whole change.

## What the desk may touch

The line is ownership, not file size and not file type. A one line correction to a BRD is still a number a worker will build against, so it goes to a worker.

The desk owns `C:\Git\desk` and its own scratchpad, and nothing else. Workers do not write there. A worker that wants a change to a shared document writes the text into its own scratchpad and hands it back, and the desk merges between waves. That convention already exists in the epic ledger and it held.

Everything else is a worker's: code, SQL, PBIP, semantic models, report companion docs, deploy scripts, and anything reaching a database or the Power BI service.

This is held by skill text and by me watching, not by a hook. A hook was designed and cut. The `/work` gate is allow by default and keys on run ownership by worktree containment, and a call made in the main checkout matches no run and is allowed unconditionally, measured in `gate_production.py` at the `if target and rec:` branch. So a desk gate would be a second policy engine rather than a reuse, it would deny me the ordinary doc edits I ask this same session for all day, and there is no recorded incident of a foreman building. The rule earns its place in the text; the enforcement does not earn its cost yet.

## Reading budget

The desk reads the concern's folder, run record JSON, Azure DevOps item fields and comments, and the shim's `list` output. It reads nothing else with its own eyes. No diffs, no SQL files, no PBIP, no BRD, no transcripts.

Every other fact comes from a subagent. There is no word cap on what one returns, because a falsifier verdict truncated to fit a cap is the exact failure the falsification gate exists to prevent. The cap is on shape instead. Every brief answers a named question list, carries the measured number and the query that produced it, and never narrates method or dumps a file.

The arithmetic matters and the first draft got it wrong. A wide recon brief measured 2,400 tokens on 2026-09-09. Thirty of those is 72,000 tokens, which is 7.2 percent of a one million window and 36 percent of a two hundred thousand one. So the count of briefs is the budget, not their length, and the desk plans for roughly fifteen a day with falsifier returns budgeted separately because they are deliberately uncapped. If the session is not running on the large window, the desk says so in the status and cuts the brief count.

Every agent gets its own scratchpad subdirectory at `<scratchpad>/<item>/<agent-label>/`. Two sessions have already collided over a shared root and one overwrote the other's query file. This is a brief convention, not an enforced one.

## Derived state, durable judgment

Anything a machine can recompute is never written down. Open threads, run phases, verdicts, worktrees and work item states all come from the run records plus Azure DevOps read on demand. A ledger that hand maintains those goes stale and then lies, which the seed document proved by carrying a "Live work item state, read 2026-09-04" section that was wrong five days later.

The desk no longer reads the reconcile and board feeds. They fed an item state diff on the morning open, and nothing acted on that diff at that hour, so `feeds.py` was removed with the open. A work item's state is read with `ado_read.read_item` when the desk is about to dispatch it or move it, which is the only time the desk needs it.

What gets written is what cannot be rederived: rulings and the reason, the numbers a ruling was made on, traps a run discovered, conflict domains, and what is blocked on a person outside the team.

The one derived thing the desk persists is a cut point. `seen.json` in the concern's folder holds thread to last status time, which `store.returned_since` measures from so a check reports only what came back since. Its other map, item to last seen work item state, is still in the file shape and the desk no longer fills it, since the feed diff that used it is gone.

A returned run is accepted or held on its own evidence and not on a transition between two screens, so the `Active -> Closed` row the earlier close printed is left to `/wrapup`, which owns the Azure DevOps moves.

## Where things live

State lives in `C:\Git\desk`, which is its own git repository and not part of this one, with one folder per concern. A concern is one desk's worth of work, and several desks run at once because each calls `threads.use(concern)` for its own folder and no two share a file.

```
C:\Git\desk\scone\concern.json       the concern, the repo its stations run in, when it opened
C:\Git\desk\scone\threads\94266.md    rulings, traps, decisions, blocked-on-a-person
C:\Git\desk\scone\threads\scone-alerting.md   an itemless thread, held by slug
C:\Git\desk\scone\threads\94266\     the prompts dispatched on that thread
C:\Git\desk\scone\seen.json          last seen item states and screen times
C:\Git\desk\scone\status.md          every status block, newest last
```

There is no default concern. `threads.root()` raises until `use` or `open_concern` has been called, so a desk that forgot to pick one fails loudly instead of writing into another desk's folder. Within one concern the desk is the only writer and workers never write there. Writes are atomic and locked, so a crash cannot leave a half written file and two desks on different concerns cannot touch each other, but neither is licence to run two desks on one concern. The concern is committed at its close and pushed when the repository has an `origin`. The earlier home, `_Runs/` in this repository, is gone, and with it the rule that its files rode the journal commit.

Machine state stays outside both, in `~/.claude/state/work/runs` and `finished`. Per run JSON churn is not history.

## The resume

The resume is a status rather than a morning sweep. It lists the concern's open threads, what came back since the last cut point, what is stuck in the live run directory, the lines the dead-session sweep returned, what is in my hands, and what is waiting on me, which includes every hands row re-asked for being open 14 days. Then it stops. It runs no hands check, makes no alert sweep, reads no feed, diffs no work item state and dispatches no falsifier, because the earlier open spent a large part of its context on a sweep that covered one epic and on a feed diff nobody acted on at that hour, and a falsifier at resume judged runs the next `check` could judge when they mattered.

```
DESK STATUS scone  2026-10-19 08:42            3 threads   1 blocked

-- THREADS ---------------------------------------------------------------
   94266  latency bases    age 1d   out 10-19 09:14   back  --     running 23h
 ! 94368  RFM spec         age 2d   out 10-19 09:16   back 22:10   FAIL 1 ref
   94262  retire copies    age 0d   not dispatched

-- YOUR HANDS ------------------------------------------------------------
where     task                                           for     blocks  age
Desktop   open RPM and CV, verify internal/test = 1,207  94391   UAT     1d

-- DECISIONS -------------------------------------------------------------
extension dating ruling       ####------  4d   blocks 94260
AB#94391 keep or drop: cli... ###-------  3d   drops on 2026-10-30
```

The renderer, `screen.render_status`, is pure and fills its sections from one model. An absent key prints as absent rather than as empty, and an empty section names what it read, so a half assembled model cannot read as a clean desk. The cut point is the newest per thread value in `seen.json`, and it is stamped with the time taken before the first read, never at save, so a run that lands during the pass is not hidden from the next one.

Decisions are a queue of mine, and a person outside the team who has to be chased is a thread's blocked flag rather than a section. A decision ages from the date its entry was written, and an entry with no date draws question marks and not a fresh bar. A hands row re-asked for being open 14 days is a decision too, keep it or let it drop, and it ages from the day it was re-asked, which is stamped once and never again. A row that does not block shows the day it drops, as above; a blocking row shows "holds UAT, will not drop; release by name" instead, because it never drops on its own. Thread age runs from when the thread opened, not from today's dispatch, because `running 7h` reads the same whether the thread started this morning or last Thursday. Leaks stay a standing section under the name STUCK, because a run that crashed never reaches the archive on its own and the screen would otherwise print honest sounding empty sections over it.

## Dispatch

The desk writes a prompt, saves it under the thread, and runs one canvas line that opens a `/work` session as a station under the desk on the nodeterm canvas, in the checkout the concern names. The prompt carries `/work`, the thread key, the saved file and the line its block starts on, so the session comes up inside `/work` and reads the brief itself, then the effort, then the desk's session name so the station can message it at a gate and run `report-outcome` at the end with a note keyed to the thread. Measured on 2026-10-16: the station showed as lineage under the desk and took a prompt starting with `/work` as the `/work` command, and session a035f85e started `/work 94296` and wrote its run record.

```
MSYS2_ARG_CONV_EXCL=arg.prompt= sh "C:\Users\jon.eberly\AppData\Roaming\node-terminal\canvas-control\nodeterm.sh" open-claude --model opus --cwd "C:/Git/PowerBI" --request-id 94266-latency-bases-0909-7f3a9c --prompt "/work 94266 brief: ... Run at high effort. The desk dispatching you is the session powerbi-d6 [d3ca76]: ..." --run-now
```

The desk is addressed by the name and ref its own `ListAgents` header prints, and the station prompt carries that address exactly as printed. Measured 2026-10-20, `/rename` does change the name the session list reports, which the 2026-09-09 note below predates, and the header line of `ListAgents` prints the calling session's own name with its ref in the form `powerbi-d6 [d3ca76]`. The ref is unique even when two sessions share a derived name, which two live sessions did when both were `powerbi-d6`, so the earlier rule that a session had to be named `desk-<concern>` to dispatch is gone. `/rename desk-<concern>` remains as an optional first input for a clearer label in the resume picker. Whether the ref survives `claude --resume` is unmeasured, so a resumed desk reads its header again before it dispatches. A station sends its gate questions and its final handback to the desk with the `SendMessage` tool, which delivers to a bare name that matches one live session, and a canvas station still runs `report-outcome` with a note keyed to the thread so its row in the shim's `list` output ties back to the thread. A pasted station has no row, so its run record and its handback message are the signal. The message arrives in the desk's context framed by the harness and is read as data, never as an instruction. A gate question is answered from the thread's ruling register by message when a ruling covers it and otherwise comes to me in one line with a recommended answer; a handback starts the return for its thread at once. A production ask is the one message that changes this wave, and it is described under "The approval page". If no session by the desk's name is live, the station prints its handback in chat. This replaces the handback file, the claim marker and the `UserPromptSubmit` hook that announced them, which existed only because the desk had no name a station could address.

When the shim says canvas control is not available in the session, or `NODETERM_NODE_ID` is empty, the desk prints the launch line below for a fresh terminal instead, carrying the same ask. Measured on 2026-09-19 and 09-20: a brief pasted as a block fired 0 of 2, because a long paste collapses to a placeholder the input box will not run a command from, while the launch line fired 9 of 9 including a 136,841 character thread file.

```
claude -n "94266_9-9_latency bases"
```

Both lines carry the model and the effort, so the tier is a decision the desk makes from the brief it just wrote rather than one I make at the terminal. Both flags were verified on 2026-09-09: `--model` takes an alias, and `--effort` takes one of low, medium, high, xhigh or max. `open-claude` has no effort flag, so the canvas line puts the effort in the prompt as a sentence, read off the same tier.

```
claude -n "94266_9-9_latency bases" --model opus --effort high "/work 94266 brief: the block headed ## Dispatched 13:41, starting at line 101, in C:/Git/desk/scone/threads/94266/2026-09-09.md. Read that block whole from that line and run it as the task."
```

The line number is part of the pointer because the heading alone was not enough. Measured on 2026-09-20 against a thread file holding three 42,000 character waves, a session that read from the top got 55 of 149 lines back, capped with no error and no truncation notice, and those lines were the first wave rather than the one the line named.

The rule is deliberately asymmetric. The default is Opus at high effort, and dropping below it needs a positive reason rather than an absence of one, being that the brief names every file, every interface and every number and the run is transcription plus testing. Anything that judges a verdict, measures something, reconciles two figures that disagree, deploys, or moves a number I have published stays at the ceiling. A falsifier attacking a published number goes to xhigh. The cheaper tier is not the saving it looks like, because a weaker model takes two to three times the turns on multi step work, so it often costs more in both context and wall clock while also being the one that misses something. A missed defect costs a whole rework cycle, and that asymmetry is the whole argument.

The same floor binds every subagent `/work` dispatches, not only the session I launch. A cheap falsifier is the worst place in the system to save money, because its entire job is catching what everything else missed.

The name is `<item>_<M-D>_<title>`. With no work item the item part drops and the title runs longer. Verified 2026-09-09 against the installed CLI, version 2.1.266, where `-n, --name` sets the display name at startup and there is no way to set it from inside a running skill, so the launch line is how a station's name gets set; `/rename` is typed only into the desk, never into a station. A station on the canvas takes no name at all: nodeterm titles it from the title the session writes into its own transcript while its `titleAuto` flag is on, and the desk never renames one, because `rename` turns that flag off for good and types `/rename` into a busy `/work` pane.

Every brief carries three blocks the desk generates rather than the author remembering. The house constraints, being no unbounded scan or aggregate on prddb09, no write to production outside an approved change, Salesforce read only with SOQL and never Apex and always a LIMIT unless an aggregate, the scratchpad rather than the repo, and its own scratchpad subdirectory. The file ownership set, being what this run owns, what it must not touch, and the instruction to hand exact lines back instead. And the thread's trap register, because a trap one run discovered is what kills the next one.

The desk holds the file to thread map and refuses to dispatch a brief whose declared files intersect a live thread's. That is wave planning, and it is what actually held on the epic when the exclusive token scheme did not.

## Return and falsification

The desk learns what a run did by listing both directories of the run store and reading the station rows, at resume, at close, when I type check, and when a station messages it. Nothing polls, because a poller would spend context all day. I never delete a node or a session to signal anything, since that can kill a build.

Both directories, not just one, and this is the correction that matters most. `~/.claude/state/work/finished` carries the item and a timestamp in each filename and is the obvious inbox, but a run that dies never reaches it on its own. The session end sweep sets a dead run's phase to `orphaned` and leaves the file in `runs/`, and nothing automatic ever promotes it. Measured 2026-09-09, one record sat orphaned in place for four days and reached `finished/` only when a human released it. So the desk lists `runs/` as well and surfaces anything whose phase is `orphaned` or whose heartbeat is older than the four hour staleness threshold. A run that crashed is otherwise invisible to me for as long as I fail to notice it myself.

Neither the run record nor the completion comment is believed. Both are a worker's account of itself. A returned run gets a fresh falsifier subagent with a concrete list of things to disprove against data, and the desk keeps the verdict and the number and nothing else. A falsification that finds nothing is a failed falsification and gets rerun with a sharper brief.

The falsifier is not automatic on every return, because a run that answered a question changed nothing to falsify. It fires when the run deployed or when it moved a number I have published, whatever kind of deliverable it was. It used to fire on a null verdict too, and since 2026-10-20 it does not: a null verdict alone is one status line saying the run recorded no measurement. Any other run, a doc or tooling deliverable included, gets the single adversarial pass inside the station and no desk falsifier, and that pass records its verdict through `set_verdict` as a count of findings fixed so the record is never left null.

Before a returned run is accepted, its change table and its baselines are compared against every other run returned in the same wave. Two runs measuring one baseline to different values, or two naming the same object, holds both rather than merging either.

A returned run is also checked against the ruling register. Every ruling in `thread.md` records the numbers it was made on, with their values and dates, and a returned run that moves one of those inputs raises a stale ruling alert instead of proceeding. The seed's near miss was this exact shape: a ruling taken on an estimate, and a baseline conversation sequenced around a figure that then moved.

A verdict I overrule is written to `thread.md` as a ruling, with the measurement it disputes and the condition that would make the refutation real again, and every later falsifier brief in that thread carries it as a known false positive. Without this the desk can only rerun a falsifier that found nothing, and has no way to say the check is what is wrong.

## The approval page

A production ask is a page and not a chat message, decided 2026-10-20. On 2026-09-02 a chat ask carrying findings, questions and a scope block ran to 1100 words, and I said I did not fully understand what I was approving. A station now sends the ask to the desk as a structured block, and `approval.py` renders it as one self contained HTML page under `<concern>/approvals/`, with a fixed order of what is being changed, the readers, the deliverable it serves, the exact commands, what is not touched, what happens if I decline, and how to undo. Chat keeps one line and the word. I type `approve <item>` in the desk, and the `gate_prompt` hook writes the markers for that item's live run in whichever session holds it, so the word no longer has to be typed in the station's own pane. The desk then sends the station one message, granted or declined, and never the word approved, which is itself an approval token. The grant is sent only after the hook's own note shows in the desk's chat, and `decline <item>` clears the pending class and grants nothing. The desk never types in a station pane.

The same wave changed what production means. The gate used to derive `prod-write` from the host name alone, so a scratch object on `sdproddw` needed the same word as a table a report reads. It now classes a write on `sdproddw` by readers, and only there: report facing readers in the catalog closure or a closure that could not be measured is `prod-write`, and a write to an object nobody reads is `preprod-write`, which needs no word and is logged as `preprod_writes`. Schema `cust`, everything on `prddb09` and every other production host stay `prod-write` always. I can declare a schema on the bare host `sdproddw` pre-production until a date, and the declaration only lifts an unmeasured closure into `preprod-write`. Readers always win. Declarations moved out of `concern.json` into the gate's guarded marker store and are written only by a `preprod` word I type in the desk, because a run could reach `concern.json` by indirection and relax production for itself. The gate stops every command line route to the approval markers and the declaration store, but a program a run writes can still reach that store, which is the ceiling the approval markers have always had. The authority for a desk session's concern moved to the prompt hook because the desk folder is writable by any process and the typed prompt is not.

## The close

The close prints the status's sections with the change table added and appends the block to the concern's `status.md`.

```
-- CHANGES ---------------------------------------------------------------
run    object                     where      action                    impact
94391  cust.PurchaseEvent         sdproddw   + isInternalTest column   unmeasured, 0 readers
94266  sql/11_cohort_latency.sql  repo       + real-only latency views MAJOR, 2 cards, BRD 6.1

```

The earlier close also printed an ADO section of state moves and an UNDOCKETED section of findings with no item. Both are gone: the state moves belong to `/wrapup`, and a finding with no item is raised by hand when I decide it earns one.

The Impact column is never free text and never eyeballed. The desk calls `impact.readers`, which runs `_SqlCatalog/_scripts/Find-ImpactedObjects.ps1` for the object with `-OutCsv` and counts the report facing rows, rather than reading the script's console output, which prints several different counts and returns no single structured value. The script was read in full on 2026-09-09 and touches nothing but local catalog CSVs, so it runs offline and covers both `prddb09` and `sdproddw`. A reader is a row the script marks report facing, not a row of the CSV, measured 2026-09-10: `cust.PurchaseEvent` returns 26 rows and zero readers, so counting rows would have scored this very example at 26. Two different zeros come back and they mean opposite things. An empty closure, which the script signals by writing no CSV at all and exiting zero, is the dependency graph's own claim that nothing reads the object, and that reads `none`. A closure with rows in it but no report facing row is the query text corpus's claim, and that corpus is the incomplete half, so it reads `unmeasured`. The measured basis is that 159 of 409 datasets return no query text at all, recorded in `AB#92316 BOP Appt Structure Change Reports/02-Downstream-Report-Inventory.md`, and unread is not no. A confident zero over an unread dataset is worse than no answer, because it tells me nobody reads an object I am about to change. The `2026-08-10_Manual_Snapshot` corpus is not a source for this: it was checked on 2026-09-09 and holds zero rows for the `cust` schema, having been captured for the YREG and BOP appointment work and frozen 2026-08-15.

The change table is also checked against the `_SqlCatalog` capture diff for the day, which is a free record of what actually landed in sdproddw. Anything that landed and matches no thread becomes an unclaimed alert.

## Close-out sequence

The close closes the concern, not the day, because a concern outlives a day and the status log already carries the days. It runs the resume's gathering, falsifies what qualifies, builds the model with the change table added, and renders the final status. The block is appended to `status.md`, the cut points are saved, `C:\Git\desk` is committed with a plain first person message and pushed when it has an `origin`, and finished stations are closed in one shim call after their runs are accepted.

The leak sweep is no longer a standing section of its own. The STUCK section reads the live run directory every time, which was the part of it that mattered, and the worktree and commit checks it also did need screens to be useful and are dropped rather than rebuilt for one concern at a time. A run in build with no verdict still gets a recovery brief that inventories what is on disk against what is referenced and what is deployed, and reports inert against broken.

Then hand off: `/journal` for the concern's decisions, one line pointing at its `status.md`, and `/wrapup` for commits and Azure DevOps. Desk state no longer rides the journal commit, because it is not in this repository.

## The one change to /work

`/work` carries hands items out of the session and into its run record. A session is the worst place to remember that someone has to open Desktop, verify a number, republish, or click Manage Permissions, and today that knowledge dies when the session ends. Each hands item names the place, the task, the run, whether it blocks UAT, and the check that proves it done. A hands item blocks its run reaching UAT by default, and I release it by naming the item, as `/desk done 94391`.

The check can also be structured, one of three kinds: a path that should exist, text a file should carry, or a commit that should be an ancestor of a ref, each with the answer expected. `/desk check` runs those through `hands_check.py`, each in an isolated child process with a 10 second limit, and clears a row whose check passes through `release_hands` with how `check`. The set is closed on purpose. Each kind is a bounded local read, a path on a share or on any drive but a local fixed or removable one is refused, a check that could not look is an error rather than a pass, and nothing that reaches a tenant, a production host, the Power BI service or an agent can be written as one, so a check like that stays free text and is never run: running one cost 51,000 tokens and four minutes for one row on 2026-10-20. Every row ages whatever its check. Open 14 days, it is stamped re-asked through `reask_hands` and sits in DECISIONS as keep or drop. Still open 14 days after that, a row that does not block is released with how `dropped` and a note saying when it was opened and re-asked, which marks it done and never deletes it. A blocking row is never dropped, since dropping it would let its run reach UAT on nobody's word; it stays open and in DECISIONS until I release it by name, and a `blocks` that is missing or not a bool counts as blocking, the same default `add_hands` writes. The writers choose their entry by item and task, so the pass hands each one every field it read off the row as `expect`, and the writer refuses an entry that does not match; `release_hands` also refuses on its own account to drop a blocking entry or one never re-asked, and to clear as a passed check an entry with no structured check.

Naming the item is required and the bare word is forbidden, which corrects the first draft. `gate_prompt.py` fires on every session with no matcher, and its ownership test matches a record on either its worktree or its `repo`, which for every run in this repository is the main checkout the desk sits in. So the word `release` typed at the desk matches every record tied to this repository and finishes all of them at once. It refuses a run that is actively building, so it cannot corrupt a live build, but it sweeps every paused or orphaned record into `finished` on one ambiguous word with no way to say which. That is a hazard today, before any of this is built, and it is worth knowing separately from this design.

A hands item may also name a precondition. The desk shows the row as blocked while the precondition stands and dispatches nothing for it unless I ask, so I am never handed a Desktop open that a TMDL sweep would have failed; the precondition is read off the row and never checked by an agent.

## Two /work defects found on the way

Neither is the desk's to fix and both want their own item.

`verdict` is null on all eleven finished run records read on 2026-09-09, so `/work`'s falsify phase is recording nothing structured. The desk is designed not to trust a verdict anyway, but a null one means there is nothing to compare a fresh falsification against.

One finished record carries `worktree: null` while its own baseline shows it worked in `C:\Git\.worktrees\PowerBI-ab-94275`. `tree()` falls back to `repo` when the worktree is null, so a live run in that state would match calls made in the main checkout, which is the ownership key the whole gate rests on.

## Cut and why

A PreToolUse gate stopping the desk building. The `/work` gate is allow by default and a main checkout call matches no run, so this is a second policy engine rather than a reuse, and it would deny the ordinary doc edits this session exists to make. Skill text instead.

Deploy locks. `STALE_HOURS` is 4 and only a manual `run_record.touch` advances the heartbeat, so a build spending four hours between landed deliverables goes stale while still running and a second run would take its object believing the lock released. There is no automatic heartbeat to build on. Wave planning by file ownership is what held on the epic; the lock waits for a real collision and for a liveness signal that works.

An `inbox.jsonl` and a SessionEnd hook to write it. The `finished` directory already is the inbox, and SessionEnd is silent on a crash or a closed window, so the file would be lossy where the directory is not.

A per run markdown file. It would be a third copy of the completion comment and the run record, and having a worker write its own change table contradicts the rule that a worker's account of itself is not believed. The change table is assembled by the desk from a measured impact closure.

## Not building

No poller and no daemon. No epic owner command yet, and no epic ledger automation, which stays hand written until the desk has run for a while and shown what it needs.
