# /desk

If this is the first time, read `START-HERE.md` beside this file first: it is the short plain-words version with a picture of the flow and every word I type.

A foreman for one concern. It plans work, saves a prompt per run and opens that run as a `/work` station on the nodeterm canvas, handing you a launch line to paste only when canvas control is not available, checks what comes back against data, and keeps a status log of what actually changed. It never builds anything itself.

`/work` builds one item in its own worktree. `/desk` decides what to build, in what order, and whether what came back is true.

Several desks run at once, one per concern. A concern is a folder under `C:\Git\desk` with its own threads, its own status log and the checkout its stations run in. Each desk is a node in that concern's canvas group. Before any dispatch it reads its own address off the header line of `ListAgents`, a name with a bracketed ref such as `powerbi-d6 [d3ca76]`, and the station prompts carry that address so a station can message its own desk and no other. The ref is unique even when two sessions share a derived name, so no particular name is needed to dispatch. `/rename desk-<concern>` is still worth typing as the first input, for a clearer label in the resume picker. A desk in a plain terminal has no canvas control, so it can only hand me the launch line to paste. The desk stays open while its stations run, because a station's message to a desk that has exited is lost and lands in the station's own chat instead. Whether the ref survives `claude --resume` is unmeasured, so a resumed desk reads its header again before it dispatches.

## The commands

| You type | It does |
|---|---|
| `/desk` or `/desk <concern>` | Resumes the concern. Prints a status: open threads, what came back, what is stuck, what the sweep cleared, what is in your hands, and what is waiting on you. |
| `/desk 94266` | Opens or resumes a thread on that work item and dispatches it. Refuses an item assigned to anyone but you. |
| `/desk a few words` | Same, for work with no item yet. Lives under a slug until you raise one, then `adopt` renames and relinks it. |
| `/desk check` | Re-reads what has come back since the last cut point. One line per thread, no status block. Also runs the hands pass: a row with a structured check that passes clears itself, and a row open too long is re-asked or, when it does not block, dropped, one line each. |
| `/desk close` | Closes the concern, not the day. Writes a final status with the change table, commits `C:\Git\desk`, and hands off to `/journal` and `/wrapup`. |
| `/desk done 94391` | Releases one hands item by name. |
| `/desk preprod <host> <schema> until <date> <note>` | Prints the line I type, `preprod <host> <schema> until <YYYY-MM-DD> <note>`, then lists the live declarations once the hook has replied. Refuses a schema in `production.refused_schemas` and a host that is not in `production.preprod_hosts`. |
| `/desk preprod drop <host> <schema>` | Prints the line `preprod drop <host> <schema>` for me to type, which retracts the declaration. |
| `approve 94266` | Typed in the desk, grants the production classes the live run on that item asked for. `decline 94266` refuses them. |

If the argument is not a concern and the session label does not start with `desk-`, the desk asks which concern. `open <name> <repo>` creates a new concern.

## What it actually does for you

Every status carries the same sections: threads, returned runs, stuck runs, the lines the dead-session sweep returned, your hands, and decisions, and the close adds the change table. The resume does no alert sweep, no feed read and no work item state diff.

A hands row no longer has to wait for me to remember it. When `/work` writes the row's check as a structured check, a path that should exist, text a file should carry, or a commit that should have reached a ref, `/desk check` runs it through `hands_check.py` in an isolated child with a 10 second limit and clears the row when it passes. A check that could not look, a path off a local fixed or removable drive, a stat that failed for a reason other than not found, a file past the read cap, in UTF-16 or otherwise not UTF-8, is an error and leaves the row alone rather than passing. Paths are opened in the long form, so a file past 259 characters is still found. The pass hands each write every field it read off the row, and the writer refuses an entry that does not match, so a task added while the pass runs is never the one it clears, re-asks or drops. A writing pass runs only as today; any other date needs `--dry-run`. A free text check is never run, because running one meant an agent and a tenant read, measured at 51,000 tokens and four minutes for one row, so that row still clears when I name it with `/desk done`. Any row open 14 days is re-asked and shows under decisions as keep or drop, and one that does not block and is still open 14 days after that is dropped: marked done with a note saying why, never deleted. A blocking row, which is any row whose `blocks` is not exactly false, is never dropped; it sits in decisions as "holds UAT, will not drop; release by name" until I release it.

`strays.py` was written for `/desk check` because a finished station does not exit until its node is closed, and on 2026-11-17 and 2026-11-18 sessions whose nodes had left the canvas, plus a grep orphaned six days earlier, held about 2 GB between them while the machine sat under 1 GB free. It reads every process through the Windows API with no PowerShell, joins each shell under `nodeterm-session-host.exe` to its node through the host's log, and lists each session whose node is off the canvas, each parentless tool process of 100 MB or more, and free memory. It never ends anything. When a proven stray has no open run record it prints one `taskkill` line for me to paste, built from the shell pids so the whole tree goes. A shell the log cannot tie to a node, an older shell of a node that has since been attached again, a node that may sit on another open project tab, a session an open run record names, a session outside the running host's tree, and the session running the check never go on that line, and neither does a parentless process that is still working, holds a live child or shares a Git Bash process group with one. A read that failed prints could not check rather than a clean result. The check is parked as of 2026-11-18: `/desk check` does not run it, and its taskkill line must not be pasted until the open findings on the desk-check-strays thread are closed.

Dispatch writes the prompt, saves it to disk, and runs one canvas line that opens a station under the desk with `/work`, the thread key and a pointer to the saved prompt as its first message. The station starts in `/work`, reads its brief off disk, sends gate questions and its handback to the desk address with `SendMessage`, and reports its outcome at the end. When the session has no canvas control, the desk prints the launch line instead, carrying the same pointer, and you paste it into a fresh terminal. Pasting the brief itself does not work, because a long paste collapses to a placeholder and the input box will not run a command from one. It picks the model and effort itself, so you never choose a tier, and nodeterm titles the station from its own work, so the desk never renames a station; `/rename` is typed once, by me, into the desk itself.

A station's message lands in the desk's context. A gate question is answered from the thread's rulings when one covers it and otherwise comes to me in one line with a recommended answer. A handback starts the return for that thread at once. A production ask arrives as a structured message and the desk turns it into an approval page, described below. I type `approve 94266` in the desk, the hook writes the markers for that item's live run wherever it is running, and the desk tells the station it was granted, once the hook's own note shows in its chat, or declined. `decline 94266` clears the run's pending class and grants nothing. The desk never types in a station pane.

Every brief carries four blocks, generated and not remembered: the house constraints (the site's house rules where it has any, and the generic scratchpad rules), a Production block, the file ownership set, and the thread's trap register. It also carries a `concern: <name>` line that is information only, because the desk binds the thread to its concern in the gate's state store at dispatch and the gate reads the binding.

## The approval page

When a station asks for a production class, the desk writes one self contained HTML page and shows it beside the desk, or prints its path when there is no canvas control. It is saved in `C:\Git\desk\<concern>\approvals\` and holds, in this order, what is being changed, the readers, the deliverable it serves, the exact commands, what is not touched, what happens if I decline, and how to undo. Chat keeps one line and the word.

## What production means

Only a host listed in `production.preprod_hosts` is classed by who reads the object. Every schema listed for it in `production.always` and every other production host is `prod-write` always. On such a host a write is `prod-write` when the catalog closure shows a report facing reader or could not be measured, and a write to an object nobody reads is `preprod-write`, which needs no word and is recorded on the run record as `preprod_writes` for the completion report to list. I can declare a schema on such a host, named bare, pre-production until a date by typing a `preprod` word in the desk, which refuses a schema in `production.refused_schemas` and only lifts an unmeasured closure into `preprod-write`, and readers always win. A view, procedure or function that is itself report facing in the catalog counts as readers even with an empty closure, and a view or function with an empty closure is read against the PBIP report corpus like a table. A script or `-i` file over the read cap, a UTF-16 file that does not decode, or any sqlcmd directive line (`:r`, `:connect`, `:setvar`, `:out`, `!!`) fails closed to `prod-write`. A database switch by any flag, connection string key or `SQLCMDDBNAME` variable away from that host's own database is `prod-write`. A procedure reference the catalog marks unresolved or caller dependent is production. While a run is live the gate also denies an interpreter led command that names the binding or declaration writers or the store files, or whose working directory is the tooling folder, including a script file or a heredoc body it runs. The typed `/desk <concern>` records the session's concern in the gate's own state, `desk-sessions.json` beside the markers, through the prompt hook, and only for an existing concern folder and a session with no unfinished run. `/desk <item>` typed in that session binds the item to the concern the same way, and the dispatch binding is a second stamped write of the same fact. The `.active` marker stays the desk's own memory of its concern and is no longer what the gate trusts. A binding or declaration counts only when the gate's own record of desk sessions names the writer with that concern, and a retract needs a session the same way a declare does. The gate also scans heredoc bodies and piped producers, denies a script that does not exist at gate time, and treats `git mv` and `git apply` as writes. Pause is my typed word and writes a pause marker, so a run cannot pause itself or finish a paused record without it, and `finish` needs the report phase and a recorded verdict. A session whose only record is finished is denied every gated class until it starts a new run, while reads and plain commands pass. The item's binding is dropped at finish, and a declaration's date horizon is one calendar year. A binding and a declaration carry the session that wrote them, and the gate honours one only when that session has no unfinished run, paused included, so a run writing either for itself is ignored even if it reaches the file. The gate also reads the script a `py` or `powershell -File` command runs, the way it reads `sqlcmd -i`, and denies one naming the binding or declaration writers or the store files. A run's own lifecycle calls pass as documented. Bindings and declarations written before 2026-10-20 carry no stamp and are ignored until re-written. An exec of a schema qualified procedure is classed by the objects the catalog shows that procedure referencing, one level. A procedure with no catalog edges is unmeasured and no declaration lifts it, and a procedure that references another procedure, carries dynamic SQL, or has a reference the catalog could not resolve is production. A declaration refuses a past date, a date more than a year out, and any date not written with hyphens. The gate stops every command line route to the approval markers and the declaration store, but a program a run writes can still reach that store, which is the ceiling the approval markers have always had and why every deployed run gets a falsifier. The classes are `azure-mutate`, `prod-write`, `preprod-write`, `workspace-publish`, `default-branch-push`, `grant`, `outbound-message`, `mcp-write` and `salesforce-write`.

It refuses to dispatch a brief whose declared files collide with a live thread's, naming the thread that already owns the file.

It never believes a run's own report. A returned run that deployed or moved a published number gets a fresh agent whose only job is to disprove it. A null verdict alone does not, and a doc or tooling deliverable gets none.

Every ruling records the numbers it was made on, so a later run that moves one of those numbers raises a stale ruling alert instead of proceeding.

The change table's impact column runs the catalog closure offline and reports readers with a severity. A zero from an unread dataset reads `unmeasured`, never `none`.

## What it does not do

It does not build, deploy, publish, or edit anything outside `C:\Git\desk`, so a one-line fix to a BRD goes to a worker. It does not read diffs, SQL files, PBIP, or BRDs with its own eyes, and everything else comes from a subagent. It does not poll: it learns a run finished when a station messages it, or when I resume, check or close. It does not start a run outside the canvas, so with no canvas control you paste the launch line. It does not reopen a closed thread, which means deleting the `Closed` line by hand.

## Where things live

```
C:\Git\desk\<concern>\concern.json     the concern, the repo its stations run in, when it opened
C:\Git\desk\<concern>\threads\94266.md rulings, traps, decisions, blocked-on-a-person
C:\Git\desk\<concern>\threads\94266\   the prompts dispatched on that thread
C:\Git\desk\<concern>\seen.json        the cut point, the only derived thing written down
C:\Git\desk\<concern>\status.md        every status block the desk printed, newest last
C:\Git\desk\<concern>\approvals\       one approval page per production ask
```

`C:\Git\desk` is its own git repository, committed at the close of each concern and pushed when it has an `origin`. It is not part of this repository, so the journal commit carries none of it.

## Expectations, honestly

A new concern is thin. There is no cut point and no thread files, so the returned section lists whatever the archive holds since the start of the day, and its value is cumulative.

The modules are well tested and the skill text is not proven. Each module was attacked by a fresh agent trying to break it. The skill itself has been walked and never executed end to end in its per-concern shape. For the first day or two, let it read, plan and print, and do the Azure DevOps state moves and comments yourself until you have watched it once.

## Running the tests

The desk and the work gate each have a suite in this repository, and they must be run separately. The top README lists every suite.

```
py -X utf8 -m pytest <repo>/desk/tests -q -p no:cacheprovider
py -X utf8 -m pytest <repo>/work/tests -q -p no:cacheprovider
```

## The other documents

`DESIGN.md` is the spec, and why each thing is the way it is. `PLAN.md` is how it was built, task by task. `Build-Record.md` is what was decided during the build, what was left unfixed and why. `SKILL.md` is the agent-facing instructions, and you do not need to read it.
