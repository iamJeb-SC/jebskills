# Porting the desk

This code was copied out of my Power BI repository without being made generic. That was a deliberate choice. It took thirteen tasks and seventeen review rounds to get right, and a rewrite for portability would be a second version nobody has reviewed. So what follows is the honest list instead: every place the code assumes my machine, my repository and my employer, what it costs you, and whether you have to fix it before anything runs.

Read it in order. The first two sections were hard stops and are now handled in the code, so a fresh clone runs its tests and opens a screen without any edit. Read them anyway, because both carry limits worth knowing before you move the package or point it at a real run store. Everything after them degrades rather than fails.

## What the layout change cost, and what it costs now

In the repository this came from, the package sat at `_Tooling/desk`, two levels under the checkout root. Here it sits at `desk/`, one level under. The modules used to compute the repository root as three directories above their own file, so in this repository that expression resolved to the parent of the checkout rather than the checkout itself, and the desk wrote `_Runs/` outside the clone with no warning.

That is fixed. `threads.find_repo_root` looks for a `.git` marker within `threads.NEAR` levels above the package and returns the directory holding it, which covers both `<repo>/desk` and `<repo>/_Tooling/desk`. `threads.REPO` and `impact.REPO` both come from it, computed independently so that rebinding one never moves the other. `store._WORK_DIR` at `store.py` line 49 still counts two levels and still needs `work/` to sit beside `desk/`, which it does here. `seen.REPO` at `seen.py` line 60 is `None` by design and falls through to `threads.repo_root()`, so it moves with `threads.REPO` and needs nothing of its own.

The search is bounded on purpose. An unbounded walk upward was measured and was worse than the old count: a copy of the package left a few directories deep inside a real checkout found that checkout's `.git` and wrote into its live thread store, where the old count had written junk nobody read. So a marker found further up than `NEAR` raises a `RuntimeError` naming the package location and the checkout it landed inside, and a marker found nowhere at all falls back to the old three-level count. Put the package at the root of its own checkout and none of this applies.

You can still override the root yourself, and every module was written to accept exactly this:

```python
import threads, seen, impact
from pathlib import Path
root = Path(r"C:\your\project\checkout")
threads.REPO = root
seen.REPO = root
impact.REPO = root
impact.SCRIPT = root / "_SqlCatalog" / "_scripts" / "Find-ImpactedObjects.ps1"
impact.CATALOG = root / "_SqlCatalog"
```

Rebinding is supported rather than tolerated. Every function reads the bare module level name at call time instead of closing over a value taken at import, which is what the test suite does 63 times over. Note that `impact.SCRIPT` and `impact.CATALOG` are computed off `REPO` at import time, so rebinding `impact.REPO` alone does not move them.

Required. Do this before the first call, or accept that the desk's state lands somewhere you did not choose.

## The sibling `work` package

`store.py` lines 49 to 51 put `../work` on `sys.path` and line 53 imports `run_record` from it. Lines 60 to 66 then check that the module which arrived actually came from that directory and raise `ImportError` if it did not, because there is an installed copy of the same module elsewhere on my machine and reading the stale one would show up as a silently empty column rather than as an error.

That package is not in this repository. It is `/work`, the skill that builds one work item in its own git worktree, and it owns three modules the desk reads: `run_record` for the run store, `ado_read` for reading a work item, and `ado_write` for state moves and raising new items.

Without it, `import store` raises `ModuleNotFoundError: No module named 'run_record'` at import time. That is not a degradation, it is a hard stop for four things. The leaks section loses `store.stuck()`, which is the only thing that makes a crashed run visible, because a run that dies never files itself as finished. The hands section loses `store.hands()`, so nothing tracks the manual steps a run handed back to a person. `/desk <number>` cannot run at all, since reading the item through `ado_read` is its first act and it is what refuses an item assigned to someone else. And releasing a hands item through `run_record.release_hands` is gone.

Everything else in the desk keeps working. `threads`, `seen`, `screen`, `dispatch` and `impact` do not import `store` and never touch it.

A stand-in now ships at `work/run_record.py`, which is why the suite collects and why `import store` succeeds in a clone of this repository. It is deliberately thin. `store.py` binds `RUNS_DIR`, `FINISHED_DIR` and `STALE_HOURS` at import and calls nothing, so those three constants are all it needs, and with no real store on disk the leaks and hands sections read empty rather than failing. `SKILL.md` is the second reader and it does call functions, `add_hands`, `release_hands`, `record_files` and `touch`, so the stand-in defines those four to raise `NotImplementedError` naming the missing skill. A silent no-op there would tell the desk a hand-back was recorded when nothing recorded it.

Replace the stand-in with the real module if you have `/work`, or point `RECORD_DIR` in it at whatever run store you do have. The provenance check on `store.py` line 61 compares against `Path(__file__).parent.parent / "work"`, so a replacement has to sit at that same path or you have to rebind `store._WORK_DIR` before importing.

The skill text also mentions `WORK_STATE_REAL=1`, an environment variable that arms record writes. Reads need nothing. Anything that writes a run record needs it set, and that is a guard belonging to `/work` rather than to the desk.

## The reconcile script

`feeds.py` lines 74 and 75 point at `_Journal/scripts/reconcile.py`, three levels up and then into a journal directory that does not exist here. `feeds.reconcile()` at line 142 runs it as a subprocess with `--emit json` and parses the payload out of stdout.

That script is the authority on which work items are open and assigned to you. It queries Azure DevOps with a WIQL that carries no project filter at all, which is why it survives work items being moved between projects, and it fills four buckets, `sprint_items`, `stragglers`, `resolved` and `backlog`.

Without it, `feeds.items()` raises a `RuntimeError` naming the failure. That behaviour is on purpose and is worth understanding before you replace it. An empty item list and a feed that could not answer look identical on the way out, and reading a failure as an empty list would report every open item as departed today and every one of them as new again tomorrow, which corrupts the cut point in `seen.json` rather than just printing a blank screen. So the module refuses to answer rather than answering with nothing.

Required. The thread section of both screens is built on it, and so is every marker on it. If you write your own, `feeds.items()` needs a JSON object on stdout carrying an `ado` key holding `available`, an optional `reason`, and at least one of those four bucket names as a list of row objects with `id`, `title`, `state`, `project` and `sprint`. `feeds._run` at line 96 is the one seam the whole suite stubs, so you can point it anywhere.

There is a five minute ceiling on that subprocess, `TIMEOUT_SECONDS` at line 94, and the comment there says why: the script shells out to a CLI, and a dead authentication token looks exactly like a hung network from inside the desk, which held a morning open with nothing to interrupt it.

## The board feed

`feeds.py` line 70 reads `_Tooling/board/out/board_data.json`, written by a scheduled task twice a day on weekday mornings and gitignored, so it is absent in a fresh clone by design.

Optional, and it says so in code. `feeds.board()` at line 218 returns an empty map on `FileNotFoundError` rather than raising, precisely because a machine that has never run that scheduled task is an ordinary machine and the desk has to open on it. What you lose is enrichment and nothing else: the epic each item sits under, the date it last changed, and a sprint value where the reconcile row has none. A file that exists but will not parse does raise, because the build writes it whole and a torn one is a fault to go and look at rather than a missing feature.

## The impact script and the SQL catalog

`impact.py` line 110 points at `_SqlCatalog/_scripts/Find-ImpactedObjects.ps1` and line 115 at the catalog directory beside it. The catalog is a set of CSV files captured on a schedule, one directory per SQL Server instance, holding `objects.csv`, `tables.csv` and `dependencies.csv`. Line 317 runs the script through `powershell` with `-NonInteractive -NoProfile`. Nothing here opens a database connection; the whole closure runs against the captured CSVs offline.

This is what fills the Impact column on the close screen's change table, answering how many objects read a thing that changed and how many of those are report facing.

Optional, and the degradation is the most careful thing in the module. `impact.readers()` at line 408 catches its own `Unavailable` and returns a dict with severity `unmeasured` and a reason string naming what went wrong, so it never raises at a caller. Every failure lands there: a missing script at line 305, a target outside the five known instance names at line 310, a missing catalog, a CSV without the four columns it needs, a script that exits non-zero, a run that outlasts the five minute ceiling. Without the catalog, the Impact column reads `unmeasured` on every row, with the reason attached, and the rest of the close screen is unaffected.

The distinction the module protects is worth keeping if you rewrite it. A zero is only reported as `none` when the dependency graph itself was genuinely empty. Every other zero comes back `unmeasured`, because a confident zero that was never measured is the failure mode that matters here.

`TARGETS` at line 127 names five SQL Server instances and `DEFAULT_TARGET` at line 132 names one of them. Both are mine. They are checked here so an unknown target is refused by name rather than arriving as a PowerShell parameter binding error.

Optional to the module, but not to its tests. 24 of the 247 tests reach `_run_script`, which checks the script exists and reads the catalog CSVs before the stubbed shell is called, so they need both on disk at the resolved paths and they fail here without them. The section on what the tests prove has the numbers.

## The three alert objects

No module reads these. `SKILL.md` around line 101 tells the agent to dispatch a subagent to read `cust.vw_BatchHealth` for status and blocking failures, `cust.vw_Reconciliation` for per check results, and `cust.RestatementLog` for drift, all as keyed reads and never as scans. They are three views and tables in a `cust` schema on a warehouse of mine.

Optional. Without them the alert section of the screen prints its coverage line and no rows. That coverage line is the point of the section's design: the objects cover one epic, so on a day spent on anything else the sweep has nothing to read, and a clean result printed over work nobody looked at would be a lie. The renderer states what was covered on every screen, full or empty, which is exactly the behaviour you want when the sweep does not apply to you at all.

## Azure DevOps and the CLI

The desk never calls Azure DevOps itself. It reaches it twice at one remove, through the reconcile script for the item list and through `ado_read` and `ado_write` in the sibling `work` package for reading an item, moving its state and raising a new one. Both authenticate through a signed in CLI session rather than a token in a file.

Required if you want work item state at all. If your tracker is not Azure DevOps, the desk still runs on slug threads, which is the mode it already supports for work that has no item raised yet: `threads.open_thread("some-slug")` and `dispatch.launch_line(None, ...)` both take a thread with no number. What you lose is the ADO section of the close screen, the state moves and the refusal to open an item assigned to somebody else.

## Windows

Several things here are Windows specific, and most of them are documented in place with the reason.

The installer creates a junction rather than a symbolic link. `install.py` line 65 shells out to `cmd /c mklink /J`. The docstring at lines 7 to 14 explains that a directory symbolic link needs Developer Mode or an elevated process, and where neither holds `os.symlink` fails with WinError 1314. A junction to a local volume needs no privilege at all. On Linux or macOS this is a two line change to `os.symlink`, and `link_target()` at line 34 already reads both kinds through `os.readlink`.

The installer's two paths are hardcoded at lines 31 and 32, `SOURCE` at my checkout and `LINK` at my skills directory. Change both, or ignore them entirely and call `install.install(source, link)` with your own, which is how every one of its tests drives it.

Thread keys are lowercased on the way in, at `thread_path()` around line 226, and the docstring at lines 75 to 79 is explicit that this is the honest answer on the only platform the code runs on, since Windows compares paths case insensitively and a case sensitive story would have meant read, write and adopt each guessing at a different file. On a case sensitive filesystem the behaviour is still correct, just stricter than it needs to be.

Reserved device names are refused. `_RESERVED` at line 143 and the check at line 231 stop a thread key like `con` from writing to the console instead of to a file. Harmless elsewhere.

Process liveness, used to decide whether a stale lock file belongs to a process that is still running, goes through `kernel32.OpenProcess` at `threads.py` lines 410 to 440. The reason is in the docstring: on Windows, CPython implements `os.kill` as OpenProcess plus TerminateProcess with the signal number as the exit code, so the harmless sounding `os.kill(pid, 0)` probe would kill the process it asked about. There is already a POSIX branch below it using `os.kill`, selected on `os.name`, so this one is portable as written.

The atomic replace retries. `_replace` around line 321 retries briefly while Windows refuses a rename another handle is open on. On POSIX the retry never fires and costs nothing.

`impact.py` line 317 invokes `powershell`. On another platform that would be `pwsh`, assuming you have a script for it to run at all.

Python 3.12 or later, because `tests/test_install.py` line 27 calls `Path.is_junction()`, added in 3.12.

## The house constraints

`dispatch.HOUSE` at `dispatch.py` lines 90 to 127 is a block of text written into every prompt the desk hands out. It names two production SQL Server instances by name, forbids unbounded scans and aggregates against them, names one 19 million row table by name, makes Salesforce read only with a named org alias, and sets the scratchpad rule. It exists so an author cannot forget it: `assemble()` writes it, the file ownership set and the thread's trap register into every brief, and the whole block is one module level constant so there is one place to change it.

Required to rewrite, and it is the single most valuable thing to spend an hour on. Everything in it is a real incident that already happened once. Replace the contents with your own shop's rules and keep the mechanism, which is that the constraints go into every brief by code rather than by whoever wrote it remembering them.

One marker inside it, `@item-folder@` at line 82, is substituted per run by `_house_for()` at line 136, and that function raises if the marker has gone. An edit that drops it fails there rather than shipping an unfilled template to a worker.

## The launch line

`dispatch.launch_line()` at line 344 returns a string starting with the name of the agent CLI I run, with two flags on it:

```
claude -n "94266_9-10_pre-invoicing slicer" --model opus --effort high
```

`CEILING` and `MECHANICAL` at lines 53 and 54 hold the two flag strings, written out in full rather than assembled from parts so a typo shows up as a wrong string rather than as a run that starts on a model nobody chose. The module docstring at lines 19 to 21 records that both flags were verified against a specific CLI version, that `--effort` takes one of five named values, and that `-n` sets the session display name at startup with no way to set it from inside a running session, which is why the name has to ride the launch line.

Change all three constants for a different tool. The tier rule around them is worth keeping whatever you launch: the ceiling is the default and dropping below it takes a stated reason rather than a truthy flag, and a run that deploys or moves a published number holds the ceiling whatever reason is given.

## Sibling skills

`SKILL.md` hands off at the end to `/journal` for the day's decisions and `/wrapup` for commits and work item state, and it dispatches its briefs at `/work`. None of the three is in this repository and none of them is imported by any module, so their absence breaks no code. What you lose is the close sequence's last two steps and the assumption that the prompt blocks it prints will be pasted into a session that knows what to do with them. The prompts themselves are self contained: they carry the task, the house constraints, the owned and forbidden file sets and the trap register, so a session with no `/work` skill at all can still act on one.

## What the tests prove, and what they do not

The suite is 247 tests, and in the tree it came from all 247 pass in about five seconds. Each module was attacked by a fresh agent whose only job was to break it. That is a real result and it is also a narrow one.

Every network and subprocess call is stubbed. Counted across the suite, `threads.REPO` is rebound 63 times, `impact._shell` 28, `seen.REPO` 15, `feeds.BOARD_JSON` 8, `feeds.reconcile` 7, `store.RUNS_DIR` and `store.FINISHED_DIR` 6 each, and `feeds._run` and `impact._run_script` take the rest. Nothing in the suite calls Azure DevOps, opens a database connection or touches the real `_Runs`. `test_install` creates junctions, and it creates them under `tmp_path`.

So a green suite proves the modules: the parsing, the markers, the degradation paths, the locking, the refusals. It proves nothing about your environment. Almost every dependency named above can be absent, misconfigured or pointed at the wrong instance with the whole suite still passing. The first real check is running `feeds.items()` and seeing rows come back.

One claim in that paragraph needs a correction, and copying the tree here is what exposed it. `test_impact` stubs the subprocess but not the filesystem underneath it. `_run_script` checks `SCRIPT.exists()` at `impact.py` line 304 and then reads the real catalog CSVs through `_catalog_schemas` at line 204, both before the stubbed shell is reached, so 24 of those tests quietly depend on the impact script and a real catalog capture being on disk at the resolved paths. In the source repository both are there and nobody noticed. Here neither is, and all 24 fail with severity `unmeasured` where they expected a measured answer. The module is behaving correctly; the tests were reading a real machine.

The skill text is in a weaker position again. It has been walked three times and never executed end to end. Let it read, plan and print for a day or two before you let it move any state.

## Test count from this repository

Measured here on 2026-09-10, from the repository root:

```
py -X utf8 -m pytest desk/tests -q
216 passed, 25 failed, 1 error in 5.10s
```

Against 247 passed in the tree it came from. Nothing has been skipped, stubbed or marked expected to fail to make that look better, because the gap is the porting guide's evidence rather than a defect to hide.

The 25 failures and the error have three causes, all of them named above. Six tests in `test_store.py` cannot be collected at all, because `store.py` imports `run_record` from a sibling `work` directory that does not exist here. One test in `test_screen.py` imports `store` for the same reason. And 24 in `test_impact.py` fail on the missing impact script and catalog, as described in the section above.

Supply the two missing dependencies and the count comes back. Nothing in the failures is a fault in the modules, and every one of them is a dependency this document told you about before you ran anything.

One more thing to expect, and it is not a porting problem. `test_threads.py::test_concurrent_appends_lose_nothing` runs four threads appending forty entries each to one file while a watcher polls it every two milliseconds, and it is sensitive to what else the machine is doing. Alone it takes about one and a half seconds. Run two copies of it at once, which is what happened while these numbers were being taken, and one of them starves, blows the ten second lock budget and fails, taking the whole suite from five seconds to six minutes. It behaves the same way in the tree it came from, measured both places on 2026-09-10. Do not run the suite twice in parallel and it will not bother you.
