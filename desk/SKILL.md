---
name: desk
description: Use when Jon types /desk. A foreman that plans work, hands out prompts for fresh /work sessions, checks returned work against data, and prints an open and close screen. It never builds.
---

# /desk

The desk is a foreman. It plans work, saves a prompt for each run and hands out the one launch line Jon pastes into a fresh terminal to start it, checks what comes back against data, and prints what actually changed. It never builds. It holds one chat session for a whole day, so its own context is the scarce resource and most of the rules below exist to protect it.

Everything the desk computes comes from seven modules in `_Tooling/desk`: `threads`, `seen`, `store`, `feeds`, `screen`, `dispatch`, `impact`. Never reimplement what one of them already does.

Run them with the desk's directory on the path. That directory alone does not reach `_Tooling/work`, so import `store` before `run_record`, `ado_read` or `ado_write`: importing `store` is what puts the work directory on the path, and `/desk <number>` calls `ado_read` as its first act. Anything that writes a run record also needs `WORK_STATE_REAL=1` in its environment; nothing that only reads does.

```
$env:PYTHONPATH = "C:\Git\PowerBI\_Tooling\desk"
py -X utf8 -c "import json, feeds; print(json.dumps(feeds.items(), indent=2))"
py -X utf8 -c "import store, ado_read; print(ado_read.read_item(94266)['fields']['System.Title'])"
```

The desk's scratchpad is the directory named in the system prompt. Model JSON, agent returns and working notes go there. Nothing the desk computes goes into the repo except through the functions below.

## Intake

Four invocations, plus one release.

`/desk` with no argument opens the day. Run the open sequence and stop on a proposed first move.

`/desk <number>` opens or resumes a thread on a work item and dispatches it. Read the item first with `ado_read.read_item(n)`, which refuses an item assigned to anyone but Jon and raises before anything else happens. Add `ado_read.parent_chain(n)` for the epic and feature, and `ado_read.comments(n)` for the discussion. The thread key is the bare number as a string. Then call `threads.open_thread(key)`, which creates the thread file if it is not there and returns the date the thread opened. It is idempotent, so resuming an existing thread costs nothing and does not restamp it.

`/desk <a few words>` means no work item exists yet. The thread lives under a slug, which is a lowercase hyphenated cut of those words and one path segment only. Call `threads.open_thread(slug)` here too, and do it before dispatching rather than after: `dispatch.save_prompt` writes only the prompt folder, so a slug that was dispatched and never opened has no thread file, is invisible to `threads.list_threads()`, and cannot be adopted. When the item is later raised, rename and relink in one call: `threads.adopt(slug, item)`, which moves the thread file and the prompt folder together and raises rather than merging if the item already holds either.

A thread whose work is finished is closed by name with `threads.close_thread(key)`, which stamps the date and is idempotent. Close it and it stops appearing on the screen; a thread file persists forever otherwise, so without this the morning open enumerates every thread the desk has ever opened. There is no reopen. A thread closed by mistake is reopened by deleting its `Closed` line from the file by hand.

`/desk check` re-reads what has come back since the last screen. Run the return sequence alone: `store.returned_since(ts)` and `store.stuck()`, falsify what qualifies, and report. Do not reprint a whole screen, and never touch `state["items"]`, which only a screen replaces.

Do move the `screens` stamps forward for the threads the check reported on. A check that reads and does not stamp leaves `ts` where the open left it, so the next check re-reports and re-falsifies everything this one already cleared, which is real spend on an answer the desk already has. Its command merges `screens` and nothing else, rather than step 7's, which replaces `items` and would raise on a cut file that carries none.

```
py -X utf8 -c "import json, sys, seen; state = seen.load(); state.setdefault('screens', {}).update(json.load(open(sys.argv[1], encoding='utf-8'))); seen.save(state)" <scratchpad>\check-screens.json
```

`/desk close` prints the close screen, writes it to the day file, sweeps for leaks, and hands off.

`/desk done <item>` releases one hands item by name. See "Releasing a hands item".

## What the desk may touch

The desk owns `_Runs/` and its own scratchpad, and nothing else. The line is ownership, not file size and not file type. A one line correction to a BRD is still a number a worker will build against, so it goes to a worker with the exact text to write. Code, SQL, PBIP, semantic models, report companion docs, deploy scripts and anything reaching a database or the Power BI service are a worker's.

Workers never write to `_Runs/`. A worker that wants a change to a shared document writes the text into its own scratchpad and hands it back, and the desk merges it between waves.

Every write into `_Runs/` goes through `threads.open_thread`, `threads.close_thread`, `threads.append_ruling`, `threads.append_trap`, `threads.append_decision`, `threads.append_blocked`, `threads.append_screen`, `threads.adopt`, `dispatch.save_prompt` or `seen.save`. Those are the only writers, and there is one for every section a screen reads. They lock and write atomically; nothing else in `_Runs/` is edited by hand.

The desk writes nothing outside `_Runs/` and its scratchpad. Releasing a hands item looks like an exception and is not one: it goes through `run_record.release_hands`, which is `/work`'s own function and owns the rules about which file it may write.

## Reading budget

The desk reads `_Runs/`, run record JSON, the two feeds, and Azure DevOps item fields and comments. That is the whole list.

The desk never reads a diff, a SQL file, a PBIP or a BRD with its own eyes. Every other fact comes from a subagent. It may read a bare path list, meaning `git status --porcelain`, `git log --oneline` or `git worktree list`, because those are names rather than contents; it never runs `git diff` to read one.

Every brief answers a named question list and carries the measured number and the query that produced it. There is no word cap on what an agent returns, because a falsifier verdict truncated to fit a cap is the exact failure the falsification gate exists to prevent. The cap is on shape: a named question list, the number, the query, and no narration of method and no file dumps.

The count of briefs is the budget rather than their length. A wide recon brief measures about 2,400 tokens, so thirty of them is 72,000. Plan for roughly fifteen a day, with falsifier returns budgeted separately because they are deliberately uncapped. Read the window off the session and put it on the screen as `model["window"]`; if the session is not on the large window, say so on the open screen and cut the brief count.

Every agent gets its own scratchpad subdirectory at `<scratchpad>/<item>/<agent-label>/`. Two sessions have already collided over a shared root and one overwrote the other's query file.

`dispatch.assemble` writes that instruction, and the whole of `dispatch.HOUSE` with it, into a `/work` prompt. It does nothing at all for a subagent the desk dispatches with the Agent tool, which is most of the agents in this file: the alert sweep, the recovery brief, the falsifiers, the impact and catalog readers. Paste `dispatch.HOUSE` into every one of those briefs and name that agent's own scratchpad folder in it. The alert sweep reads three production objects, so a brief that carries nothing but a question is a brief with no production constraint behind it.

```
py -X utf8 -c "import dispatch; print(dispatch.HOUSE.replace('@item-folder@', 'a folder named 94266'))"
```

## Two things the desk never does

The desk never types the bare word that releases a run record. `gate_prompt.py` fires on every session with no matcher, and its ownership test matches a record on either its worktree or its `repo`, which for every run in this repository is the main checkout the desk sits in. So that one word finishes every paused and orphaned record at once, with no way to say which. Release is always by naming the item.

The desk never builds, and never reads a diff, a SQL file, a PBIP or a BRD itself. Both are held by this text and by Jon watching, not by a hook.

## The morning open

The open is where a red thing gets caught, because catching it at close costs a whole day of it being red.

Step 1, re-verify what is in Jon's hands. Take the rows from `store.hands()`, not from yesterday's day file: the day file carries no check column, does not exist on the first day or after a weekend, and is a screen rather than a source. Each row carries `item`, `where`, `task`, `blocks`, `check`, `precondition` and `since`. Dispatch one subagent per row whose `check` is not empty, with that check as its named question, and take the answer back as the row's status. Do not verify one yourself. Also read yesterday's day file for context, with `threads.day_path(date)`, which gives the day file for a `datetime.date` and makes its parents; read it for what was proposed and decided, never for the hands list.

Step 2, list the run store. `store.returned_since(ts)` for what came back, and `store.stuck()` for what did not. `ts` is the newest value in `seen.load()["screens"]`; when that map is empty or absent, pass the start of today. `returned_since` judges on the archive file's mtime, never on the record's own heartbeat, and takes a datetime, an ISO string or POSIX seconds.

Then dispatch a falsifier for every returned run that qualifies under the rule in "Return and falsification", meaning it deployed, it moved a published number, or it came back with no measurement. The open is the screen that catches a red thing, and a run that landed at 22:10 has been unchecked all night. Put each verdict on the OVERNIGHT section as a row with `kind` of `BACK`. A run that returned and does not qualify is reported as returned and not falsified.

Step 3, read the two feeds. `feeds.items()` returns one row per assigned open work item, carrying `id`, `title`, `state`, `project` and `sprint` from reconcile plus `epic`, `changed` and `sprint` from the board.

A `feeds.UNAVAILABLE` row goes on `model["threads"]`, where `screen._split` prints it as a note above the thread rows. Never put it on `model["alerts"]`: that section states the cust sweep's coverage on every row it prints, and a feed failure sitting there reads as something the sweep found.

Tell the two shapes apart by the row's own text, not by whether it is alone in the list. Reconcile can answer with every bucket empty while the board is torn, and that is one real row that is not alone and is not a reconcile failure.

- The text begins `the board feed could not be read`: a board failure. Every item is there and only the epic and changed columns are blank. Carry on normally.
- Any other text is reconcile's own reason, and that is a reconcile failure. The authority did not answer, so there is no answer rather than no work. Do not build `cur`, do not call `seen.transitions`, and do not write `state["items"]`, because an empty `cur` would report every open item as departed today and every one of them as new tomorrow. Print the note and say the item state is unknown this morning.

Step 4, compute the deltas. `prev = seen.load()`, which is the nested `{"items": {...}, "screens": {...}}` shape. `cur` is the flat map `{row["id"]: row["state"]}` built from the rows that carry a non-empty `id`; the unavailable row carries none, so it drops out of `cur` and stays on the screen. Then `seen.transitions(prev, cur)` for the moved rows and `seen.marker(item, prev, cur)` for each row's delta glyph. Every row `transitions` returns is safe to pass to `marker`, departures included, so never filter before rendering.

Step 5, sweep the alerts. Dispatch one subagent to read `cust.vw_BatchHealth` for status and blocking failures, `cust.vw_Reconciliation` for the per check results, and `cust.RestatementLog` for drift, all as keyed reads and never as scans. Drift is never a standing row; it appears only when a number already published has moved. Put what the sweep actually covered into `model["alert_scope"]`, because all three objects are `cust` schema and on a day spent on BOP triage, YREG or Certlocity the sweep has nothing to read and a clean result there would be an all clear over work nobody looked at. A run that came back goes on the same section as a row with `kind` of `BACK`; the renderer's coverage line already says those did not come from the sweep.

Step 6, build the model and render. Build it exactly as "Building the model" below sets out, which is the one place those rules live because the close builds the same model. Write it as JSON to `<scratchpad>\open-model.json` and render from that file, so the model is on disk if the session dies mid screen.

```
py -X utf8 -c "import json, sys, screen; print(screen.render_open(json.load(open(sys.argv[1], encoding='utf-8'))))" <scratchpad>\open-model.json
```

Step 7, write the screen and the cut point. Save the rendered screen to `<scratchpad>\open-screen.txt` and append it to the day file.

```
py -X utf8 -c "import datetime as dt, sys, threads; threads.append_screen(dt.date.today(), open(sys.argv[1], encoding='utf-8').read())" <scratchpad>\open-screen.txt
```

Then write the cut file to `<scratchpad>\cut.json`, carrying `{"items": <today's cur>, "screens": {<thread key>: <this screen's ISO time>, ...}}`, and save the cut point from it. **Replace `state["items"]` outright with today's `cur` rather than merging today's over yesterday's.** A merge keeps every departed item in the map forever and reports the same closed item every morning; a replace reports it once.

The `screens` map is merged rather than replaced, because a thread not screened today keeps the stamp it had. Write it on every screen and never skip it. It maps a thread key to this screen's own time as an ISO string, `datetime.now().isoformat(timespec="seconds")`, one entry for every thread on the screen. Nothing else writes it, so a desk that renders the screen and does not save this leaves `ts` permanently at the start of today: `/desk check` at four o'clock then re-reports every run that came back that morning, and the close re-falsifies runs the open already cleared. Both maps are string to string and `seen.save` refuses anything else.

The cut file is the desk's own, so read it defensively on the merge side and strictly on the replace side. A missing `screens` key is a screen that touched no thread and must not raise; a missing `items` key is the replace having nothing to replace with, and that must.

```
py -X utf8 -c "import json, sys, seen; cur = json.load(open(sys.argv[1], encoding='utf-8')); state = seen.load(); state['items'] = cur['items']; state.setdefault('screens', {}).update(cur.get('screens', {})); seen.save(state)" <scratchpad>\cut.json
```

Step 8, stop on a proposed first move. The `TODAY` section carries it. Do not dispatch anything on the open without being told to.

## Building the model

Both screens build the same model out of what steps 1 to 5 gathered, so the rules live here once rather than inside a step the close is told to skip. The close adds three more sections of its own, which are in "The close".

`render_open` reads `alerts`, `alert_scope`, `threads`, `stuck`, `hands`, `decisions`, `outside`, `today`, `window` and `when`. `render_close` reads those and `changes`, `ado` and `undocketed`. A key the model does not carry prints as absent rather than as empty, which is deliberate: assemble every key, and give a key an empty list when the section genuinely read clean.

Row fields, by section. `alerts`: `marker`, `kind`, `text`. `threads`: `marker`, `item`, `title`, `age`, `out`, `back`, `status`, `blocked`. `stuck`: `item`, `phase`, `verdict`, `heartbeat` or `started`, `why`. `hands`: `where`, `task`, `item`, `blocks`, `since`. `decisions`: `what`, `days`, `note`. `outside`: `who`, `what`, `asked`, `waiting`. `today`: `text`.

`when` is the screen's own stamp, `datetime.now().strftime("%Y-%m-%d %H:%M")`. The renderer reads a date off its first ten characters to age the hands rows, so it must lead with the ISO date.

`window` is the session's context window, printed in the header because the brief budget depends on it. Take it from what the session says about itself: the environment block or system prompt that names the model and its remaining tokens is the only thing that knows, and a window at or above a million reads `1M`. When nothing states it, put `unknown` in `window` and plan the day at the small window, cutting the brief count. Assuming the large one is the expensive mistake, because the session that runs out is the one holding a whole day of state.

The THREADS rows come from `threads.list_threads()`, which is the only thing that knows what threads exist. It returns one `{"key", "opened", "closed"}` per thread. Drop every row carrying a `closed` date; what is left is the open set. Then, per row:

- `item` is the key, and `title` is the `feeds.items()` title for a numeric key or the slug itself for a slug key. The item column is declared seven wide and `screen._cell` reserves one of those as gap, so six characters is what a value gets: a work item number fits and a slug does not, so put a six character cut of the slug there and let the full slug be the `title`, which has sixteen on the same arithmetic. Measured against the real renderer: a slug in the item column uncut prints as `sco...` and names nothing, and so does a seven character cut, because seven is already over the line.
- `age` is the days from `opened` to today. An `opened` of None is a thread this module did not stamp, so print its age as unknown rather than as today.
- `out` is `MM-DD HH:MM`, the date of the file holding the newest `dispatch.DISPATCHED` heading in `threads.prompt_folder(key)` and the time on that heading. The column is sixteen wide including its `out ` label, so `MM-DD HH:MM` prints whole while a full ISO date cuts to `out 2026-09-...`, losing the time, which is the one thing the column exists to carry. A thread never dispatched carries no `out`, and `screen._thread_section` then runs the status on from the age column instead of leaving two empty labels.
- `back` is the modification time of that item's newest archived record, as `HH:MM` when it came back today and `MM-DD` when it came back earlier. That column is twelve wide including its `back ` label, which leaves six characters for the value once the gap column is taken off, so both five character forms above print whole while the eleven character `MM-DD HH:MM` cuts to `back 09-...`. `run_record.record_files(item)` returns the live record first and then the archives newest first, so the time is the mtime of the first archive in that list. `store.returned_since` sorts on the same mtime but does not return it, so do not try to read one off a record.
- `status` is the phase and heartbeat for a live record, the falsifier verdict for one that came back, and `not dispatched` for a thread with no prompt folder.
- `blocked` is true when `threads.read_thread(key)["blocked"]` is not empty or the thread holds an open hands item whose `blocks` is true. The header counts these.

DECISIONS and OUTSIDE are two queues and come from two different sections of the thread file. `threads.read_thread(key)["waiting"]` is a ruling Jon owes, whose clock is his own, and it fills `decisions`. `threads.read_thread(key)["blocked"]` is somebody outside the team who has to be chased, and it fills `outside`. Write to the first with `threads.append_decision(key, text)` and to the second with `threads.append_blocked(key, text)`. Never merge the two: the difference between a decision that is his to make and a role assignment asked for nine days ago is the whole content of both rows. Both writers stamp the entry with today, so each row comes back as `{"text", "dated"}` and `dated` is the date to age it from. A `dated` of None is a line written before those writers dated anything, or one somebody added by hand, and it is not a date to invent: leave the decision row's `days` empty so it ages as unknown, and leave the outside row's `asked` empty so it prints `screen.UNDATED`. Put `screen.NOT_ASKED` in `asked` only when the line itself says nobody has been asked, because that column is a claim about a person outside the team and the screen will not make it for you.

Both sections need an age that a bare bullet does not carry, and the entry's own `dated` stamp is where it comes from rather than a clause hidden in the text. A decision's `days` is today minus its `dated`, and a blocked row's `asked` is its `dated` printed. So write the line as plain text, `<what>` for a decision and `<who>, <what>` for a blocked one, and let the writer put the date on. An entry whose `dated` is None leaves `days` and `asked` empty, and the renderer draws question marks and `screen.UNDATED`, which is what it does not know rather than a number it made up. The one thing that never comes off a date is nobody having been asked yet, which is the row worth seeing: say it by putting `screen.NOT_ASKED` in `asked` outright.

Fill the `why` on every LEAKS row yourself. `screen.py` derives nothing there and `store.stuck` emits no reason, so a row assembled without it prints a blank. Re-derive it in `stuck`'s own order and use its own words:

- `phase` is `orphaned`: the session end sweep set this and nothing automatic promotes it, so it sits here until it is released by name.
- the heartbeat is older than `store.STALE_HOURS` hours, or is missing, unparseable, or in the future: the session stopped writing without reaching the sweep, which is what a hard kill leaves behind, and a record that cannot show a heartbeat younger than the threshold is stale by the same test rather than by a different one.
- `phase` is `build` with a null `verdict`: parked at build with nothing measured, so it is work that stopped rather than work in progress.

A record that would not parse comes back on the `unreadable` key with no item, no phase and no heartbeat. Pass it through untouched; `screen._split` prints it as the note it is, and it needs no `why`.

## Dispatch

Step 1, resolve the thread, open it and read it. `threads.open_thread(key)` first, so the thread file exists before anything is dispatched against it. Then `threads.read_thread(key)`, which returns `{"rulings", "traps", "waiting", "blocked", "closed"}`, where each ruling carries `text`, `dated` and an `inputs` list of `{"name", "value", "measured"}`, each waiting and blocked entry carries `text` and `dated`, and a trap is a bare string. A `closed` date means the thread was closed; say so and ask before dispatching against it.

Step 2, write the task text as one line naming what to build, the interfaces, and what done means. Everything longer belongs in the deliverable list inside it.

Step 3, decide the owned and forbidden file sets, both as lists of paths **relative to the repo root**.

Step 4, resolve every declared path to the repo root before the conflict check. `dispatch.check_conflict` refuses an absolute path outside `threads.repo_root()` outright, and a run works inside a worktree under `C:\Git\.worktrees` and reports its paths from there. The skill knows the worktrees and the module deliberately does not, so the mapping belongs here:

```
git -C C:\Git\PowerBI worktree list
```

Strip the matching worktree prefix off any absolute path a returning run declared, and pass the remainder. Then tell the worker, in the task text, to declare its files relative to the repo root in its report, so the next wave does not have to guess.

Step 5, check the conflict. Build `live_threads` as `{thread key: that thread's declared files}`. Nothing stores that map, so it is rebuilt from the prompts on disk, and the rule is literal because every loose reading of it passes a genuine collision.

A thread is live for this purpose when `threads.list_threads()` shows it with no `closed` date. That is deliberately wide: a thread whose work is finished and which nobody closed still holds its files, which is what `threads.close_thread` is for.

For each live thread, take **every** dated file in `threads.prompt_folder(key)`, and **every** block inside each one, a block starting at a line that begins with `dispatch.DISPATCHED`. Not today's file: `save_prompt` writes one file per day, so a thread dispatched Monday and still running Wednesday has its declared set in Monday's file and would contribute nothing to a Wednesday-only read, which is the ordinary case rather than the edge. Not the newest block either: `save_prompt` appends, so two waves in one day sit in one file, and both are out, so the thread's set is the **union** across every block.

Inside a block, the owned set is the fence **immediately after the line equal to `dispatch.OWNED_MARKER`** and nothing else. Read both strings off the module rather than typing them here, so that rewording either one moves this rule with it instead of leaving the parse quietly matching nothing:

```
py -X utf8 -c "import dispatch; print(repr(dispatch.OWNED_MARKER)); print(repr(dispatch.DISPATCHED))"
```

A saved prompt carries four fences: the wrapper `save_prompt` puts around the whole brief, the owned set, the forbidden set under `## Files this run must not touch`, and the trap register. Taking the first fence gives the wrapper, and taking the one under the forbidden heading reads a thread's forbidden files as its owned ones, which refuses a dispatch that should clear. A block with no marker line owns nothing: `dispatch.assemble` writes prose and no fence at all when a run declared no files, so a naive parse that reaches for the next fence there lands on the forbidden set. `tests/test_dispatch.py` pins this whole rule against a real assembled and saved brief, so an edit on either side fails there rather than here.

**Delete the dispatching thread's own key from that map before the call.** `check_conflict` has no way to exclude it, so a second wave on a live thread collides with itself and refuses to dispatch.

```
py -X utf8 -c "import json, sys, dispatch; a = json.load(open(sys.argv[1], encoding='utf-8')); live = {k: v for k, v in a['live'].items() if k != a['key']}; dispatch.check_conflict(a['owned'], live); print('clear')" <scratchpad>\wave.json
```

`dispatch.Conflict` names every live thread that owns a declared file. Wave the dispatch behind that thread, or narrow the ownership set. Never dispatch past a raised Conflict.

Step 6, assemble the brief. `dispatch.assemble(item, task_text, owned, forbidden, traps)`, where `traps` is the list of trap texts from `read_thread`. All three lists are required; an empty list is allowed and says so in the brief. It writes the house constraints, the ownership set and the trap register so an author cannot forget one.

**Pass the thread key as `item`, whether it is a work item number or a slug, and pass the same value to `launch_line` in step 7.** Both calls accept `None` for a thread with no work item, and taking that reading loses the key: the session comes up named `9-9_latency bases` and the agent's scratchpad folder takes its name from that launch name, so nothing links a running session, its scratchpad or its report back to `_Runs/threads/<key>`, which is what every other part of the desk is keyed on. Passing the slug names the session `scone-alerting_9-9_alerting rules` and the folder `scone-alerting`, matching a numbered thread exactly. Reserve `None` for a dispatch that has no thread at all, which the desk does not make.

Carry the model and effort floor into the task text as well as the launch line. The house constraints block does not say it, and the floor binds every subagent the launched session dispatches, not only the session itself. Write it in the task text: the model follows the role, so recon runs at sonnet with medium effort and at haiku when its whole brief is a lookup against `_SqlCatalog`, the repo or a named file, builders run at opus with high effort, and falsifiers run at opus with high effort and never below. Whatever the role, anything that judges a verdict, measures something, reconciles two figures that disagree, deploys, or moves a published number holds opus, and a falsifier attacking a published number runs at xhigh.

Step 7, save the prompt, then build the launch line from it. Take one time for the dispatch, `at = datetime.datetime.now()`, and use it for both calls. `dispatch.save_prompt(key, date, prompt_text, at=at)` returns the absolute path of the file it landed in, appending rather than replacing when a second wave goes out the same day, and refuses a second dispatch on the same thread inside the same minute, because the two would share one heading; wait for the minute to turn and save again. Then `dispatch.launch_line(item, date, title, mechanical=None, deploys=False, published=False, brief=path, at=at)`, with the same `item` step 6 was given, a `date` that is a `datetime.date`, a short `title`, and the path `save_prompt` returned. The line carries `/work <key>` and a pointer to the block headed `## Dispatched HH:MM` in that file, with the line number that heading sits on, and it refuses to print unless the file exists and holds that heading exactly once. The line number is not decoration: measured on 2026-09-20 against a thread file holding three 42,000 character waves, a session that read the file from the top got back 55 of its 149 lines, capped with no error and no truncation notice, and those 55 lines were the first wave rather than the one the line named. `mechanical` takes the stated reason the work is mechanical, never a flag; a boolean raises, and a blank reason holds the ceiling. The tier is the desk's decision from the brief it just wrote, not Jon's at the terminal.

Step 8, when the tier dropped, write the stated reason into the thread. The launch line records the tier and nothing records why, and the why is what you want to read back when a cheap run misses something.

```
py -X utf8 -c "import threads; threads.append_ruling('94266', 'dispatched at the mechanical tier because the brief names every file, every interface and every number and the run is transcription plus testing')"
```

One line, non-empty, and it is refused before the file is touched if it would not read back exactly as written.

Step 9, print the launch line and nothing else for Jon to paste. One fenced block holding the line from step 7. Jon pastes that one line into a fresh terminal, Git Bash or PowerShell alike, and the session starts in `/work` and reads the brief from the saved file as its first act. Do not print the brief for pasting and do not tell Jon to type `/work` first; the brief lives in the file the line names.

The reason is measured, on 2026-09-19 against Claude Code 2.1.278 with throwaway sessions driven through a pseudo console. A brief pasted as one block with `/work` as its first line fired 0 of 2, because the input box collapses a long paste into a `[Pasted text #1 +N lines]` placeholder and will not run a command from a placeholder that does not itself start with a slash. `/work` on the launch line with the brief pasted afterwards fired 3 of 3, but the brief never arrived as a message, because the session was already running `/work`. The whole brief as the launch argument started at 10,410 characters and failed at 42,566 with `The filename or extension is too long`, the Windows command line limit. Typing `/work <key>` and pasting the brief onto the same line fired 2 of 2, 42,574 characters among them, and it stays the fallback when the saved file cannot be read. The launch line naming the saved file fired 3 of 3, a 42,566 character brief among them, and every one of those sessions read the file first. A session that does not start in `/work` writes no run record and edits the main checkout, and the desk's whole return path goes dead with it: `store.returned_since` sees nothing, no falsifier is dispatched, and the leak sweep reports a prompt that was never pasted while the run is in fact finished.

For the fallback, the brief inside the saved block opens with its `# Dispatch` heading and carries no `/work` line, so the text between the wrapper fences is exactly what goes onto the input line after a typed `/work <key> `. Copy the inside of the fence, never the fence itself.

## Return and falsification

The desk learns what a run did by listing both directories of the run store, at open, at close, and on `/desk check`. Nothing polls. Never delete a node or a session to signal anything, because that can kill a build.

Both directories, not one. `store.all_records()` reads live records first and then the archive, `store.returned_since(ts)` reads what came back, and `store.stuck()` is what makes a crashed run visible: a run that dies never reaches the archive on its own and nothing automatic promotes it. `all_records`, `stuck` and `hands` all return a heterogeneous list where a record that would not parse carries only an `unreadable` key and has no `item`, and `hands` emits the same row for a record whose hands field is not a list, so read every field through a guard and never subscript a row.

Neither the run record nor the completion comment is believed. Both are a worker's account of itself.

The falsifier fires on three conditions and not otherwise, because a run that answered a question changed nothing to falsify:

- the run deployed;
- the run moved a number already published;
- the run came back with no measurement at all, meaning `verdict` is null or the verdict carries no `measurements` entry.

Dispatch it with the Agent tool at `subagent_type: "falsifier"`, opus at high effort, and xhigh when the number under attack is already published. Give it a concrete list of things to disprove against data, never "review this". Keep the verdict and the number and nothing else. A falsification that finds nothing is a failed falsification and gets rerun with a sharper brief.

Before a returned run is accepted, compare its change table and its baselines against every other run returned in the same wave. Two runs measuring one baseline to different values, or two naming the same object, holds both rather than merging either.

Check every returned run against the ruling register. `threads.read_thread(key)["rulings"]` carries each ruling's `inputs` with their values and measured dates. A returned run that moves one of those inputs raises a stale ruling alert and stops rather than proceeding, because a ruling taken on a number that has since moved is the near miss this register exists to catch.

Record the traps before the run is accepted, because `dispatch.assemble` takes the register from `threads.read_thread(key)["traps"]` and a trap nobody wrote is a trap the next run on that thread walks into. The source is the returning run's own report and the falsifier's return, and the test is cost rather than outcome: anything that cost the run time and would cost the next one the same is a trap, whether the run succeeded or not. That covers a tool or a call that failed in a way the error did not explain, a source that turned out to be stale or to be the wrong one of two with similar names, a shape the data has that the task assumed it did not, and a fix that looked right and was measured wrong. A run's result is not a trap, and neither is a finding that only tells the next run what this one already answered. Write one line per trap with `threads.append_trap(key, text)`, naming the object and what it did, and write nothing when the run hit nothing, because an empty register printing as empty is honest and a padded one trains the next author to skip the block.

```
py -X utf8 -c "import threads; threads.append_trap('94266', 'cust.vw_AnnualRenewalSnapshotStatus still carries snapshotAgeDays and the report stopped reading it, so a join on that column looks live and measures nothing')"
```

A verdict Jon overrules is written back as a ruling, with the measurement it disputes and the condition that would make the refutation real again, and every later falsifier brief in that thread carries it as a known false positive.

```
py -X utf8 -c "import threads; threads.append_ruling('94266', 'overruled the latency refutation: the check reads extension-dated rows and the ruling is on real-only', inputs=[{'name': 'median latency, real only', 'value': '301 days', 'measured': '2026-09-08'}])"
```

## The close

The close prints the open's sections with three more on the end, writes the whole screen to the day file, sweeps for leaks, and hands off.

Run steps 1 to 5 of the open sequence, which are the five that gather, then build the model exactly as "Building the model" sets out, with the three extra sections below added to it. Do not run open steps 6, 7 and 8: 6 renders the open screen, 7 writes it to the day file and saves the cut point, and 8 proposes the first move, so running them here would put a second open screen in the day file and save the cut point twice, moving the `screens` stamps forward before the close has read them. The close renders and saves once, at the end of this section.

`changes`, one row per object that landed, with fields `run`, `object`, `where`, `action` and `impact`. `run`, `object`, `where` and `action` come off the returned run's own report and are a worker's claims about itself, which is why the fifth column is measured rather than reported. The Impact column is never free text and never eyeballed. Call `impact.readers(object_name, target)`, where target defaults to `sdproddw` and the object name is schema qualified. It returns `{"count", "severity", "dark", "reason"}` and severity is `none`, `LOW`, `MEDIUM`, `MAJOR` or `unmeasured`. Print the severity and the count. The two zeros are not the same answer: `none` is the dependency graph's own claim that nothing reads the object, and `unmeasured` is a closure with rows in it but no report-facing row, which is the query text corpus being silent rather than empty. Never print a confident zero the module reported as unmeasured.

`ado`, one row per work item that moved, with fields `marker`, `item`, `title`, `before`, `after` and `why`. `seen.transitions` gives only `item`, `before` and `after`, so two fields have to be sourced. `title` comes from the `feeds.items()` row with the same `id` for an item still in the set; a departed item has left the feed by definition, so read its title with `ado_read.read_item(n)["fields"]["System.Title"]`, and where that call fails print the thread's own name for it rather than a blank. `why` is the desk's own clause naming what moved it, taken from the run that returned for that item or from the ruling that unblocked it, and left empty when nothing in today's work explains the move, because an invented reason on this row is worse than an honest gap. A departure carries `seen.DEPARTED` as its after, which reads `Closed or removed`, wide on purpose because the reconcile filter cannot tell a close from a removal.

`undocketed`, one row per finding with no work item behind it, with fields `found_by`, `finding` and `belongs`. This is the category that evaporates overnight. Raise one through `ado_write.create_item(project, wit_type, title, description)` on one word from Jon, and never without it.

Check the change table against the `_SqlCatalog` capture diff for the day, which is a free record of what actually landed in sdproddw. Send that to a subagent and take back the object list; anything that landed and matches no thread becomes an unclaimed alert on the screen.

Render and write:

```
py -X utf8 -c "import json, sys, screen; print(screen.render_close(json.load(open(sys.argv[1], encoding='utf-8'))))" <scratchpad>\close-model.json
```

Then `threads.append_screen(date, text)` and the same cut point save as the open, with `state["items"]` replaced outright.

The day file is written incrementally rather than only at close, so if the session runs out of window the newest state is already on disk and `/desk` reopens against it.

## The leak sweep

A standing section on both screens with its own heading and its own coverage line, never a row on the alert channel. A run that crashed never reaches the archive on its own, and a leak carried on a general channel goes missing the first time someone forgets to add it.

Four things to sweep:

- `store.stuck()`, for runs orphaned, stale, or parked at build with no verdict. Fill the `why` as set out in "Building the model".
- worktrees not removed. `git -C C:\Git\PowerBI worktree list` against the open threads; a tree with no live run behind it is a leak, and one holding uncommitted changes is unsaved work rather than tidying.
- a prompt dispatched with no run record after fifteen minutes, meaning it was never pasted. Compare the `dispatch.DISPATCHED` headings in `threads.prompt_folder(key)`, which carry the time, against `store.all_records()`.
- any commit or modified path mapping to no open thread or to two. `git -C C:\Git\PowerBI status --porcelain` and `git -C C:\Git\PowerBI log --oneline` give the names; never open a diff to decide it.

A run in build with no verdict gets a recovery brief rather than being listed and left. Dispatch a subagent to inventory what is on disk against what is referenced and what is deployed, and to report inert against broken.

## Releasing a hands item

`/work` writes hands items onto its run record with `run_record.add_hands(item, where, task, blocks=True, check=None, precondition=None)`. `store.hands()` flattens every outstanding one across both directories, one row carrying `item`, `where`, `task`, `blocks`, `check`, `precondition` and `since`, dropping anything already marked `done`.

Nothing in `/work` ever clears `done` and nothing reads it at the stop gate, so both halves are the desk's:

**Hold the run's UAT state move while any hands item on that run is open and carries `blocks`.** Do not call `ado_write.set_state(item, "UAT")` for such a run, and say on the screen which hands item is holding it.

**Flip `done` when Jon releases one by name.** Never on the bare release word, which finishes every paused and orphaned record in this repository at once. On `/desk done <item>`, find that item's open hands rows with `store.hands()`, then call `run_record.release_hands(item, task)`, which is the only public way to flip one and the only thing that knows which file to write. It writes the record back to the path it was found at, so an archived record stays archived rather than reading as live again and gating every push in its repository. `run_record.record_files(item)` is what it searches, live record first and then archives newest first.

It refuses rather than reporting a quiet success: no record, no hands on the record, no entry carrying that task, or more than one entry carrying it each raise and name what was found. So when the item carries several hands rows, print them and let Jon name the task; do not guess one. An entry already done does not raise, and comes back with `already_done` true, which is what to say rather than saying it just cleared.

The write needs `WORK_STATE_REAL=1` in the environment. Print the returned dict, which carries the item, the file written, whether that file is an archive, `already_done`, and the entry itself.

```
$env:WORK_STATE_REAL = "1"
py -X utf8 -c "import json, sys, store; from store import run_record; print(json.dumps(run_record.release_hands(sys.argv[1], sys.argv[2]), indent=2))" 94391 "open RPM and CV, verify internal/test = 1,207"
```

A hands item may also name a `precondition`. Dispatch the precondition and show the row as blocked until it clears, so Jon is never handed a Desktop open that a TMDL sweep would have failed.

## Handoff

After the close screen is written, hand off in this order.

`/journal` for the day's decisions. The journal gets one line pointing at the desk day file at `_Runs/<YYYY>/<MM>/<YYYY-MM-DD>.md`.

`/wrapup` for commits and Azure DevOps. `_Runs/` rides the journal commit rather than becoming a third one, because it is the same class of thing: a dated record of the day carrying no work item number. Left out of that list, the project commit would sweep untracked `_Runs/` files in under whatever work item is in play.

Post running commentary as it happens rather than saving it for the end, one sentence at the moment the thinking happens, through the ado-note skill, and only on an item Jon owns.
