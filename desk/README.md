# /desk

A foreman. It plans work, saves a prompt per run and hands you the one launch line that starts it in a fresh terminal, checks what comes back against data, and prints what actually changed. **It never builds anything itself.**

`/work` builds one item in its own worktree. `/desk` decides what to build, in what order, and whether what came back is true.

## The five commands

| You type | It does |
|---|---|
| `/desk` | Opens the day. Prints the open screen and stops on a proposed first move. |
| `/desk 94266` | Opens or resumes a thread on that work item and dispatches it. Refuses an item assigned to anyone but you. |
| `/desk a few words` | Same, for work with no item yet. Lives under a slug until you raise one, then `adopt` renames and relinks it. |
| `/desk check` | Re-reads what has come back since the last screen. No full screen, just the returns. |
| `/desk close` | Prints the close screen, sweeps for leaks, hands off to `/journal` and `/wrapup`. |

Plus `/desk done 94391` to release a hands-on item by name.

## What it actually does for you

**Two screens.** An open screen in the morning and a close screen at the end. Sections: overnight alerts, threads, leaks, your hands, decisions, outside, and on the close also changes, ADO state moves and undocketed findings. Every row carries a marker: `+` new, `!` changed, `-` gone, blank unchanged.

**Dispatch.** It writes the prompt, saves it to disk, and prints one launch line carrying `/work`, the thread key and a pointer to the saved prompt. You open a terminal and paste that line; the session starts in `/work` and reads its brief off disk. Pasting the brief itself does not work, because a long paste collapses to a placeholder and the input box will not run a command from one. It picks the model and effort itself and puts them in the launch line, so you never run `/rename` and never choose a tier.

**Three blocks in every brief, generated not remembered.** The house constraints (no unbounded scans on prddb09, Salesforce read-only, scratchpad rules), the file ownership set, and the thread's trap register.

**Wave planning.** It refuses to dispatch a brief whose declared files collide with a live thread's, naming the thread that already owns the file.

**Adversarial return.** It never believes a run's own report. A returned run that deployed, moved a published number, or came back with no measurement gets a fresh agent whose only job is to disprove it.

**A ruling register.** Every ruling records the numbers it was made on. A later run that moves one of those numbers raises a stale ruling alert instead of proceeding.

**Impact, measured.** The change table's impact column runs the catalog closure offline and reports readers with a severity. A zero from an unread dataset reads `unmeasured`, never `none`.

## What it does not do

- It does not build, deploy, publish, or edit anything outside `_Runs/`. A one-line fix to a BRD goes to a worker.
- It does not read diffs, SQL files, PBIP, or BRDs with its own eyes. Everything else comes from a subagent.
- It does not poll. It learns a run finished when you open, close, or type `check`.
- It does not dispatch the `/work` sessions for you. You paste the launch line.
- It does not reopen a closed thread. Delete the `Closed` line by hand.

## Where things live

```
_Runs/2026/09/2026-09-10.md     the day, both screens verbatim
_Runs/threads/94266.md          rulings, traps, decisions, blocked-on-a-person
_Runs/threads/94266/            the prompts dispatched on that thread
_Runs/.state/seen.json          the cut point, the only derived thing written down
```

`_Runs` rides the **journal** commit, not the project commit. It carries no work item number.

## Expectations, honestly

**Day one is thin.** There is no cut point, no thread files, no history. Markers and the before-and-after column are blank until day two. Its value is cumulative.

**The alert sweep covers one epic.** It reads three `cust` schema objects. On a day spent on BOP, YREG or Certlocity it has nothing to read, and the screen says what it covered rather than printing a clean result.

**The modules are well tested; the skill text is not proven.** 247 tests, each module attacked by a fresh agent trying to break it. The skill itself has been walked three times and never executed end to end. For the first day or two, let it read, plan and print, and do the Azure DevOps state moves and comments yourself until you have watched it once.

**One writer.** `_Runs` is the desk's, one session at a time. Two desks at once is not a supported thing.

## Running the tests

Three suites, and they must be run separately.

```
py -X utf8 -m pytest _Tooling/desk/tests -q
py -X utf8 -m pytest _Tooling/work/tests -q
py -X utf8 -m pytest _Journal/scripts/tests -q
```

## The other documents

- `DESIGN.md` — the spec, and why each thing is the way it is
- `PLAN.md` — how it was built, task by task
- `Build-Record.md` — what was decided during the build, what was left unfixed and why
- `SKILL.md` — the agent-facing instructions. You do not need to read this.
