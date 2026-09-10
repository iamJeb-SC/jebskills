# /desk Implementation Plan

For agentic workers: use `superpowers:subagent-driven-development` or `superpowers:executing-plans` to run this task by task. Steps use checkbox syntax inside fenced blocks so the repository prose lint leaves them alone.

Goal: build `/desk`, a foreman skill that plans work, hands out prompts, checks returned work against data, and prints an open and a close screen, without ever building anything itself.

Architecture: a Python package under `_Tooling/desk/` mirroring `_Tooling/work/`, plus a `SKILL.md` symlinked into the skills directory. Five small modules with one responsibility each, read only against the run store and two existing feeds, writing only under `_Runs/`. Three edits land outside the package, being one field on the `/work` run record and two in the journal tooling.

Tech stack: Python 3, pytest, the existing `_Tooling/work/run_record.py` for run store paths and staleness, `_Journal/scripts/reconcile.py` for work item state, and `_SqlCatalog/_scripts/Find-ImpactedObjects.ps1` for impact.

Spec: `_Tooling/desk/DESIGN.md`. Read it before task 1.

## Global constraints

Every task inherits these. Exact values, copied from the spec.

```
Repo root            C:\Git\PowerBI
Package              C:\Git\PowerBI\_Tooling\desk
Tests                C:\Git\PowerBI\_Tooling\desk\tests
Run store live       C:\Users\jon.eberly\.claude\state\work\runs
Run store archive    C:\Users\jon.eberly\.claude\state\work\finished
Staleness threshold  run_record.STALE_HOURS, currently 4
Desk output root     C:\Git\PowerBI\_Runs
Seen state           C:\Git\PowerBI\_Runs\.state\seen.json
Day file             _Runs/<YYYY>/<MM>/<YYYY-MM-DD>.md
Thread file          _Runs/threads/<item or slug>.md
Session name format  <item>_<M-D>_<title>, item part dropped when there is none
Work item authority  py -X utf8 _Journal/scripts/reconcile.py --emit json
Board enrichment     _Tooling/board/out/board_data.json, Axis Code area path only
Impact tool          _SqlCatalog/_scripts/Find-ImpactedObjects.ps1 -OutCsv, count rows
Alert sources        cust.vw_BatchHealth, cust.vw_Reconciliation, cust.RestatementLog
```

The desk writes only under `_Runs/` and its scratchpad. It never edits code, SQL, PBIP, report docs or deploy scripts. It never runs an unbounded scan or aggregate against `prddb09` or `sdproddw`, and it prefers `_SqlCatalog/` to any query. Salesforce is read only, SOQL never Apex, one statement beginning with SELECT, always a LIMIT unless it is an aggregate, alias `scprod` named on every call.

Prose written into any repository file other than a `SKILL.md`, a file under `commands/` or a file under `scripts/` is linted by `~/.claude/scripts/ai_tone.py` on write. No em dashes, no bold, no bullet or numbered lists in prose, no hard wrapping inside a paragraph, and no mention of an assistant or of generation. Content inside a fenced block is exempt.

---

### Task 1: Package scaffolding and the thread store

Files to create: `_Tooling/desk/threads.py`, `_Tooling/desk/tests/__init__.py`, `_Tooling/desk/tests/test_threads.py`, `_Tooling/desk/.gitignore` holding `__pycache__/` and `.pytest_cache/`.

Consumes nothing. Produces `threads.repo_root()`, `threads.thread_path(key)`, `threads.day_path(date)`, `threads.read_thread(key)`, `threads.append_ruling(key, text, inputs)`, `threads.append_trap(key, text)`, `threads.append_screen(date, text)`, `threads.adopt(slug, item)`.

There is deliberately no `__init__.py` at the package root. `_Tooling/work/tests` already relies on pytest inserting the first directory without one onto `sys.path`, which is how `import run_record` resolves there, and the desk mirrors it so `import threads` resolves the same way. Module names across the two directories must stay distinct, and today they are.

A thread file is markdown with four fixed headings, `## Rulings`, `## Traps`, `## Waiting on me` and `## Blocked on a person`. The fourth arrived in task 8, when the open screen turned out to have no way to tell a ruling I owe from a person I have to chase. A ruling carries the text, then the numbers it was made on as `name = value, measured YYYY-MM-DD`, one per line inside a fenced block so the lint leaves them alone. `read_thread` returns `{"rulings": [...], "traps": [...], "waiting": [...], "blocked": [...], "closed": bool}` where a trap is a bare string, a waiting or blocked entry is `{"text": str, "dated": str}` and a ruling is `{"text": str, "inputs": [{"name": str, "value": str, "measured": str}], "dated": str}`.

```
- [ ] Step 1: write the failing test

# _Tooling/desk/tests/test_threads.py
import datetime as dt
import threads

def test_append_and_read_ruling(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_ruling(
        "94266",
        "An extension counts as a purchase for counting but not for dating.",
        [{"name": "timeToSecond", "value": "301", "measured": "2026-09-08"}],
    )
    got = threads.read_thread("94266")
    assert len(got["rulings"]) == 1
    assert got["rulings"][0]["inputs"][0]["value"] == "301"

def test_adopt_renames_slug_to_item(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_trap("scone-alerting", "la-SCONE holds its own connection secret.")
    threads.adopt("scone-alerting", "94050")
    assert threads.thread_path("94050").exists()
    assert not threads.thread_path("scone-alerting").exists()
    assert "la-SCONE" in threads.read_thread("94050")["traps"][0]

def test_day_file_appends_in_order(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    d = dt.date(2026, 9, 9)
    threads.append_screen(d, "OPEN SCREEN")
    threads.append_screen(d, "CLOSE SCREEN")
    text = threads.day_path(d).read_text(encoding="utf-8")
    assert text.index("OPEN SCREEN") < text.index("CLOSE SCREEN")

- [ ] Step 2: run it and confirm it fails

py -X utf8 -m pytest _Tooling/desk/tests/test_threads.py -v
Expected: collection error, no module named threads

- [ ] Step 3: write threads.py

Write every file with io.open(..., encoding="utf-8", newline="\n") and never
Set-Content or Out-File, because PowerShell 5.1 adds a byte order mark.
REPO is a module level pathlib.Path defaulting to the repo root so a test can
monkeypatch it. day_path creates parents. append_screen writes a dated H2 the
first time it touches a day file and appends a fenced block per screen.
adopt reads the slug file, writes it under the item key, deletes the slug file,
and raises if the item file already exists.

- [ ] Step 4: run the tests and confirm they pass

py -X utf8 -m pytest _Tooling/desk/tests/test_threads.py -v
Expected: 3 passed

- [ ] Step 5: commit

git add _Tooling/desk
git commit -m "Desk: thread and day file store."
```

---

### Task 2: The seen state, which is the only derived thing written down

Files to create: `_Tooling/desk/seen.py`, `_Tooling/desk/tests/test_seen.py`.

Consumes `threads.repo_root()`. Produces `seen.load()`, `seen.save(state)`, `seen.transitions(prev, cur)`, `seen.marker(item, prev, cur)`.

This exists because nothing else stores a prior work item state. The close screen's before and after column and the open screen's new and changed markers have no other source. `state` is `{"items": {"94391": "Active"}, "screens": {"94266": "2026-09-08T17:02:00"}}`. `transitions` returns a list of `{"item", "before", "after"}` for anything whose state differs, and treats an item absent from `prev` as a new arrival with `before` of `new`. `marker` returns `+` for an item absent from `prev`, `!` for one whose state changed, and a single space otherwise.

```
- [ ] Step 1: write the failing test

# _Tooling/desk/tests/test_seen.py
import seen

def test_transitions_reports_before_and_after():
    prev = {"items": {"94391": "Active", "94266": "New"}}
    cur = {"94391": "UAT", "94266": "New"}
    got = seen.transitions(prev, cur)
    assert got == [{"item": "94391", "before": "Active", "after": "UAT"}]

def test_unseen_item_is_new_not_changed():
    prev = {"items": {}}
    cur = {"94262": "New"}
    assert seen.transitions(prev, cur) == [
        {"item": "94262", "before": "new", "after": "New"}
    ]
    assert seen.marker("94262", prev, cur) == "+"

def test_marker_distinguishes_changed_from_unchanged():
    prev = {"items": {"94391": "Active", "94266": "New"}}
    cur = {"94391": "UAT", "94266": "New"}
    assert seen.marker("94391", prev, cur) == "!"
    assert seen.marker("94266", prev, cur) == " "

def test_roundtrip_survives_a_missing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(seen, "REPO", tmp_path)
    assert seen.load() == {"items": {}, "screens": {}}
    seen.save({"items": {"1": "Active"}, "screens": {}})
    assert seen.load()["items"]["1"] == "Active"

- [ ] Step 2: run it and confirm it fails

py -X utf8 -m pytest _Tooling/desk/tests/test_seen.py -v
Expected: FAIL, no module named seen

- [ ] Step 3: write seen.py

load returns the empty shape rather than raising when the file is absent or
unparseable, because a corrupt cut point must degrade to everything reading as
new rather than stopping the open. save writes the parent directory first and
uses json.dump with indent=2 and a trailing newline.

- [ ] Step 4: run the tests and confirm they pass

py -X utf8 -m pytest _Tooling/desk/tests/test_seen.py -v
Expected: 4 passed

- [ ] Step 5: commit

git add _Tooling/desk/seen.py _Tooling/desk/tests/test_seen.py
git commit -m "Desk: seen state for before and after and delta markers."
```

---

### Task 3: The run store, reading both directories

Files to create: `_Tooling/desk/store.py`, `_Tooling/desk/tests/test_store.py`.

Consumes `run_record.RUNS_DIR`, `run_record.FINISHED_DIR` and `run_record.STALE_HOURS` from `_Tooling/work/run_record.py`. Produces `store.all_records()`, `store.returned_since(ts)`, `store.stuck()`, `store.hands()`.

The correction this task exists to carry: a run that dies never reaches `finished/` on its own. The session end sweep sets its phase to `orphaned` and leaves the file in `runs/`, and nothing automatic promotes it. One record measured on 2026-09-09 sat there four days. So the desk lists both directories and `stuck()` returns anything in `runs/` whose phase is `orphaned`, or whose heartbeat is older than `STALE_HOURS`, or whose phase is `build` with a null verdict.

`hands()` flattens the `hands` list added to the run record in task 9 across every record, live and finished, dropping items already marked done, and returns `{"item", "where", "task", "blocks", "check", "precondition", "since"}` per row. That is every field `add_hands` writes, plus the item the row came from, minus `done`, which is the filter rather than a column. `precondition` is carried even though nothing renders it until task 9, because a field the screen cannot see is a field task 9 would have to re-plumb.

```
- [ ] Step 1: write the failing test

# _Tooling/desk/tests/test_store.py
import json, datetime as dt
import store

def _rec(tmp, where, name, **fields):
    d = tmp / where
    d.mkdir(parents=True, exist_ok=True)
    base = {"item": "1", "phase": "done", "heartbeat": dt.datetime.now().isoformat()}
    base.update(fields)
    (d / name).write_text(json.dumps(base), encoding="utf-8")
    return d / name

def test_orphan_left_in_runs_is_reported_stuck(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    _rec(tmp_path, "runs", "94316.json", item="94316", phase="orphaned")
    assert [r["item"] for r in store.stuck()] == ["94316"]

def test_stale_heartbeat_is_stuck_even_when_phase_is_build(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    old = (dt.datetime.now() - dt.timedelta(hours=9)).isoformat()
    _rec(tmp_path, "runs", "94275.json", item="94275", phase="build", heartbeat=old)
    assert [r["item"] for r in store.stuck()] == ["94275"]

def test_finished_only_is_not_the_whole_picture(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    _rec(tmp_path, "finished", "finished-94391-20260908-220327.json", item="94391")
    _rec(tmp_path, "runs", "94316.json", item="94316", phase="orphaned")
    assert sorted(r["item"] for r in store.all_records()) == ["94316", "94391"]

def test_hands_drops_items_already_done(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    _rec(tmp_path, "finished", "finished-94391-1.json", item="94391", hands=[
        {"where": "Desktop", "task": "verify 1,207", "blocks": True,
         "check": "card reads 1207", "done": False, "since": "2026-09-08"},
        {"where": "Service", "task": "confirm gateway", "blocks": False,
         "check": "refresh green", "done": True, "since": "2026-09-08"},
    ])
    rows = store.hands()
    assert [r["where"] for r in rows] == ["Desktop"]

- [ ] Step 2: run it and confirm it fails

py -X utf8 -m pytest _Tooling/desk/tests/test_store.py -v
Expected: FAIL, no module named store

- [ ] Step 3: write store.py

Import RUNS_DIR, FINISHED_DIR and STALE_HOURS from the repo copy at
_Tooling/work by inserting that directory on sys.path, never from the installed
copy at C:\Users\jon.eberly\.claude\hooks\work. The installed copy is a snapshot
taken by install_hooks.py and it will not carry the hands field task 9 adds until
that installer is re-run, so reading it would give the desk a stale module.
Rebind the three names at module level so a test can patch them. Treat a record
with no hands key as an empty list, because eleven finished records already exist
without it.
A record that fails to parse is skipped and its filename is returned on a
"unreadable" key rather than raising, because one bad file must not blind the
open. returned_since compares file mtime, not the record's own timestamps,
since a record's heartbeat can be older than its archive time by days.

- [ ] Step 4: run the tests and confirm they pass

py -X utf8 -m pytest _Tooling/desk/tests/test_store.py -v
Expected: 4 passed

- [ ] Step 5: commit

git add _Tooling/desk/store.py _Tooling/desk/tests/test_store.py
git commit -m "Desk: read both run store directories and surface stuck runs."
```

---

### Task 4: The work item feeds

Files to create: `_Tooling/desk/feeds.py`, `_Tooling/desk/tests/test_feeds.py`.

Consumes nothing from earlier tasks. Produces `feeds.reconcile()`, `feeds.board()`, `feeds.items()`.

`reconcile()` shells `py -X utf8 _Journal/scripts/reconcile.py --emit json` and parses stdout. It is the authority, because it queries with no project filter and therefore sees Business Intelligence and legacy Platform Engineering. `board()` reads `_Tooling/board/out/board_data.json` and returns a map from item id to `{"epic", "sprint", "changed"}`. `items()` merges them, and an item the board cannot resolve keeps a blank epic rather than being dropped. Measured 2026-09-09, the board holds 778 open and 1,998 closed items and every one resolves to Axis Code, so this is not a hypothetical gap.

```
- [ ] Step 1: write the failing test

# _Tooling/desk/tests/test_feeds.py
import json
import feeds

def test_board_enriches_but_never_drops(monkeypatch):
    monkeypatch.setattr(feeds, "reconcile", lambda: {"items": [
        {"id": "94266", "title": "latency bases", "state": "Active",
         "project": "Axis Code"},
        {"id": "91690", "title": "old bug", "state": "Resolved",
         "project": "Business Intelligence"},
    ]})
    monkeypatch.setattr(feeds, "board", lambda: {
        "94266": {"epic": "94244", "sprint": "S12", "changed": "2026-09-08"}})
    got = {i["id"]: i for i in feeds.items()}
    assert got["94266"]["epic"] == "94244"
    assert got["91690"]["epic"] == ""
    assert got["91690"]["project"] == "Business Intelligence"

def test_board_missing_file_is_not_fatal(tmp_path, monkeypatch):
    monkeypatch.setattr(feeds, "BOARD_JSON", tmp_path / "absent.json")
    assert feeds.board() == {}

def test_reconcile_parses_only_the_json_object(monkeypatch):
    payload = json.dumps({"items": [{"id": "1", "state": "New"}]})
    monkeypatch.setattr(feeds, "_run", lambda cmd: "warning line\n" + payload)
    assert feeds.reconcile()["items"][0]["id"] == "1"

- [ ] Step 2: run it and confirm it fails

py -X utf8 -m pytest _Tooling/desk/tests/test_feeds.py -v
Expected: FAIL, no module named feeds

- [ ] Step 3: write feeds.py

Before writing the merge, run the real command once and read its actual shape:
py -X utf8 _Journal/scripts/reconcile.py --emit json
Match the field names it really emits rather than the ones assumed here, and
if they differ, change the test to the real names and say so in the commit.
_run isolates the subprocess so a test can stub it. reconcile() finds the first
{ in stdout and parses from there, because the script may print a warning line
ahead of its payload. board() returns {} when the file is absent rather than
raising, since the desk must open on a machine where the scheduled task has
never run.

- [ ] Step 4: run the tests and confirm they pass

py -X utf8 -m pytest _Tooling/desk/tests/test_feeds.py -v
Expected: 3 passed

- [ ] Step 5: commit

git add _Tooling/desk/feeds.py _Tooling/desk/tests/test_feeds.py
git commit -m "Desk: work item state from reconcile, enriched by the board feed."
```

---

### Task 5: The screens

Files to create: `_Tooling/desk/screen.py`, `_Tooling/desk/tests/test_screen.py`.

Consumes `seen.marker`, `seen.transitions`, `store.hands`, `store.stuck`, `feeds.items`. Produces `screen.rule(title)`, `screen.bar(days, cap=10)`, `screen.render_open(model)`, `screen.render_close(model)`.

`model` is a plain dict assembled by the skill, not by this module, so the renderer stays testable without touching disk. Two things the assembling code must do, pinned here because Task 2's review found both the hard way. Every row `seen.transitions` returns is safe to pass to `seen.marker`, departures included, so the screen never has to filter before it renders. And the screen replaces `state["items"]` outright rather than merging `cur` into it, because a merge reports the same departed item every day forever while a replace reports it once. `rule` returns `-- TITLE ` padded with hyphens to 74 characters. `bar` returns `days` hashes then hyphens to `cap`, saturating rather than overflowing. The alert section always states its coverage, because an empty alert list on a day spent on BOP triage means the sweep did not cover today's work rather than that nothing is wrong.

```
- [ ] Step 1: write the failing test

# _Tooling/desk/tests/test_screen.py
import screen

def test_rule_is_fixed_width():
    line = screen.rule("THREADS")
    assert line.startswith("-- THREADS ")
    assert len(line) == 74

def test_bar_saturates_rather_than_overflowing():
    assert screen.bar(4) == "####------"
    assert screen.bar(30) == "##########"
    assert screen.bar(0) == "----------"

def test_empty_alerts_state_their_coverage():
    out = screen.render_open({"alerts": [], "alert_scope": "cust schema only",
                              "threads": [], "hands": [], "decisions": [],
                              "outside": [], "today": [], "window": "1M"})
    assert "cust schema only" in out
    assert "no alerts" not in out.lower().replace("covered", "")

def test_close_shows_before_and_after():
    out = screen.render_close({"alerts": [], "alert_scope": "cust schema only",
                               "threads": [], "hands": [], "decisions": [],
                               "outside": [], "today": [], "window": "1M",
                               "changes": [], "undocketed": [],
                               "ado": [{"item": "94391", "title": "flag",
                                        "before": "Active", "after": "UAT",
                                        "why": "db half proven"}]})
    assert "Active -> UAT" in out

- [ ] Step 2: run it and confirm it fails

py -X utf8 -m pytest _Tooling/desk/tests/test_screen.py -v
Expected: FAIL, no module named screen

- [ ] Step 3: write screen.py

Column widths are constants at the top of the module so a wider terminal does
not need a code change scattered through the renderer. Every row starts with
the one character delta marker column. Thread age runs from thread open, not
from today's dispatch. Render a section header even when its list is empty,
followed by one line saying what it covered and found nothing.

- [ ] Step 4: run the tests and confirm they pass

py -X utf8 -m pytest _Tooling/desk/tests/test_screen.py -v
Expected: 4 passed

- [ ] Step 5: commit

git add _Tooling/desk/screen.py _Tooling/desk/tests/test_screen.py
git commit -m "Desk: open and close screen renderers."
```

---

### Task 6: Dispatch

Files to create: `_Tooling/desk/dispatch.py`, `_Tooling/desk/tests/test_dispatch.py`.

Consumes `threads.read_thread`, `threads.thread_path`. Produces `dispatch.launch_line(item, date, title, mechanical=None, deploys=False, published=False)`, `dispatch.assemble(item, task_text, owned, forbidden, traps)`, `dispatch.check_conflict(owned, live_threads)`, `dispatch.save_prompt(key, date, text)`.

The tier rule is asymmetric on purpose. `launch_line` emits `--model opus --effort high` unless `mechanical` carries a stated reason, and drops to `--model sonnet --effort high` when it does. `deploys` or `published` being true overrides `mechanical` and holds the ceiling, because a run that reaches a database or moves a figure already published is exactly where a missed defect costs a rework cycle. Both flags were verified against the installed CLI on 2026-09-09, where `--effort` takes one of low, medium, high, xhigh or max.

Three blocks go into every brief and the desk generates all three rather than the author remembering them: the house constraints, the file ownership set, and the thread's trap register. `check_conflict` refuses a dispatch whose declared files intersect a live thread's, which is the wave planning that held on the epic when the exclusive token scheme did not.

```
- [ ] Step 1: write the failing test

# _Tooling/desk/tests/test_dispatch.py
import datetime as dt
import pytest
import dispatch

def test_launch_line_naming():
    d = dt.date(2026, 9, 9)
    assert dispatch.launch_line("94266", d, "latency bases") == \
        'claude -n "94266_9-9_latency bases" --model opus --effort high'

def test_launch_line_drops_the_item_when_there_is_none():
    d = dt.date(2026, 9, 9)
    assert dispatch.launch_line(None, d, "scone alerting rules") == \
        'claude -n "9-9_scone alerting rules" --model opus --effort high'

def test_tier_defaults_to_the_ceiling_without_an_explicit_reason():
    d = dt.date(2026, 9, 9)
    assert "--model opus --effort high" in dispatch.launch_line("1", d, "x")
    assert "--model sonnet" in dispatch.launch_line(
        "1", d, "x", mechanical="brief names every file, interface and number")

def test_a_run_that_deploys_cannot_be_dropped_below_the_ceiling():
    d = dt.date(2026, 9, 9)
    line = dispatch.launch_line("1", d, "x", deploys=True,
                                mechanical="looks simple")
    assert "--model opus" in line

def test_every_brief_carries_the_three_blocks():
    text = dispatch.assemble("94266", "Build both latency bases.",
                             owned=["sql/11_cohort_latency.sql"],
                             forbidden=["model.tmdl"],
                             traps=["usp_PurchaseEventLoad is defined twice."])
    assert "prddb09" in text
    assert "SOQL" in text
    assert "sql/11_cohort_latency.sql" in text
    assert "model.tmdl" in text
    assert "defined twice" in text

def test_conflicting_file_ownership_refuses_dispatch():
    with pytest.raises(dispatch.Conflict) as e:
        dispatch.check_conflict(["sql/11_cohort_latency.sql"],
                                {"94391": ["sql/11_cohort_latency.sql"]})
    assert "94391" in str(e.value)

- [ ] Step 2: run it and confirm it fails

py -X utf8 -m pytest _Tooling/desk/tests/test_dispatch.py -v
Expected: FAIL, no module named dispatch

- [ ] Step 3: write dispatch.py

The house constraints block is a module level string constant, so there is one
place to change it. It carries: no unbounded scan or aggregate on prddb09 or
sdproddw; no write to production outside an approved change; Salesforce read
only, SOQL never Apex, one statement beginning with SELECT, always a LIMIT
unless an aggregate, alias scprod named on every call; write temp files only to
your own subdirectory under the scratchpad; and the reminder that a parse only
pre-check is not a dry run. save_prompt writes under the thread folder so what
was dispatched is on disk rather than only in scrollback.

- [ ] Step 4: run the tests and confirm they pass

py -X utf8 -m pytest _Tooling/desk/tests/test_dispatch.py -v
Expected: 4 passed

- [ ] Step 5: commit

git add _Tooling/desk/dispatch.py _Tooling/desk/tests/test_dispatch.py
git commit -m "Desk: brief assembly, launch line and file ownership conflict check."
```

---

### Task 7: Impact

Files to create: `_Tooling/desk/impact.py`, `_Tooling/desk/tests/test_impact.py`.

Consumes nothing. Produces `impact.readers(object_name, target)` returning `{"count": int, "severity": str, "dark": bool}`.

The script prints several different counts to the console and returns no single structured value, so this wrapper calls it with `-OutCsv` into the scratchpad and counts rows. A zero from a closure that touched a dark model reads `unmeasured` rather than `none`, because the catalog's own README records that 159 of 418 datasets return no query text and unread is not no.

```
- [ ] Step 1: write the failing test

# _Tooling/desk/tests/test_impact.py
import impact

def test_zero_readers_with_a_dark_model_is_unmeasured(monkeypatch):
    monkeypatch.setattr(impact, "_run_script", lambda o, t, csv: (0, True))
    assert impact.readers("cust.PurchaseEvent")["severity"] == "unmeasured"

def test_zero_readers_with_no_dark_model_is_none(monkeypatch):
    monkeypatch.setattr(impact, "_run_script", lambda o, t, csv: (0, False))
    got = impact.readers("cust.PurchaseEvent")
    assert got["severity"] == "none" and got["count"] == 0

def test_many_readers_is_major(monkeypatch):
    monkeypatch.setattr(impact, "_run_script", lambda o, t, csv: (6, False))
    assert impact.readers("dbo.PremiumFct")["severity"] == "MAJOR"

- [ ] Step 2: run it and confirm it fails

py -X utf8 -m pytest _Tooling/desk/tests/test_impact.py -v
Expected: FAIL, no module named impact

- [ ] Step 3: write impact.py

Before writing the severity bands, run the real script once against a known
object and read what -OutCsv actually emits:
powershell -File _SqlCatalog/_scripts/Find-ImpactedObjects.ps1 -Table cust.PurchaseEvent -OutCsv <scratch>/out.csv
Set the bands off what it returns. Start at none for 0, LOW for 1 to 2,
MEDIUM for 3 to 5 and MAJOR for 6 or more, and record in the module docstring
that these are a first cut rather than a measured threshold.

- [ ] Step 4: run the tests and confirm they pass

py -X utf8 -m pytest _Tooling/desk/tests/test_impact.py -v
Expected: 3 passed

- [ ] Step 5: commit

git add _Tooling/desk/impact.py _Tooling/desk/tests/test_impact.py
git commit -m "Desk: measured impact from the catalog closure, dark models read unmeasured."
```

---

### Task 8: The skill text

Files to create: `_Tooling/desk/SKILL.md`.

Consumes every module above. Produces the skill itself, which the lint skips because it is named `SKILL.md`.

Sections, in this order. Intake, covering the four invocations, being bare, an item, free text, and `check`, `close` and `done <item>`. The ownership rule, stating plainly that the desk owns `_Runs/` and its scratchpad and nothing else, and that a one line correction to any other file goes to a worker. The reading budget, stating that the desk reads `_Runs/`, run record JSON, the two feeds and Azure DevOps item fields, and that everything else comes from a subagent whose brief answers a named question list and carries the measured number and the query that produced it. The open sequence. Dispatch. Return and falsification, including the rule that the falsifier fires only when a run deployed, moved a published number, or returned with no measurement, and the ruling register check. The close sequence. The leak sweep. Then the handoff to `/journal` and `/wrapup`.

Five things the skill must do that no module can enforce, written here because each was found the hard way. It filters the dispatching thread's own key out of `live_threads` before calling `dispatch.check_conflict`, because that function has no way to exclude it and a second wave on a live thread would otherwise collide with itself. It writes the stated `mechanical` reason into the thread when it dispatches at the cheaper tier, since the launch line records the tier and nothing records why, and the why is what you want to read back when a cheap run misses something. It carries the model and effort floor into the brief text as well as the launch line, because the spec binds that floor to every subagent a launched session dispatches and the house constraints block does not say so. It flips a hands item's `done` when I release it by name and holds the run's UAT state move while any blocking item is open, because `run_record` writes the field and nothing in `/work` ever clears it or reads it at the stop gate. And it resolves a worker's declared files to the repo root before calling `dispatch.check_conflict`, because a run works inside a worktree under `C:\Git\.worktrees` and reports absolute paths from there, which the conflict check refuses outright as being outside the repo. The skill knows its worktrees from `git worktree list` and the module deliberately does not, so the mapping belongs here. Every brief must also tell the worker to declare its files relative to the repo root. It fills the `why` on every LEAKS row, since `screen.py` deliberately derives nothing there and `store.stuck` knows which of its three conditions fired, so a row assembled without it shows a blank reason. It replaces `state["items"]` outright rather than merging today's over yesterday's, because a merge reports the same departed item every day forever. And it carries a `feeds.UNAVAILABLE` row through to the screen rather than filtering it, telling the two shapes apart: a reconcile failure returns that row alone and means there is no answer rather than no work, while a board failure sits beside every real row and means only that the epic and changed columns are blank.

Two things must be stated in the skill and not left to the modules. The desk never types the bare word `release`, because the prompt hook fires in every session and matches every record whose `repo` is this checkout, so one word finishes every paused and orphaned record at once. And the desk never reads a diff, a SQL file, a PBIP or a BRD with its own eyes.

```
- [ ] Step 1: write SKILL.md with the frontmatter

---
name: desk
description: Use when Jon types /desk. A foreman that plans work, hands out prompts for fresh /work sessions, checks returned work against data, and prints an open and close screen. It never builds.
---

- [ ] Step 2: write the sections above, each with the exact command a step runs

- [ ] Step 3: verify no section instructs the desk to edit anything outside _Runs/

grep -n "Edit\|Write" _Tooling/desk/SKILL.md
Expected: every hit is inside _Runs/ or the scratchpad

- [ ] Step 4: commit

git add _Tooling/desk/SKILL.md
git commit -m "Desk: skill text."
```

---

### Task 9: Hands items on the /work run record

Files to modify: `_Tooling/work/run_record.py`, `_Tooling/work/SKILL.md`. Test: `_Tooling/work/tests/test_run_record.py`.

Consumes nothing. Produces `run_record.add_hands(item, where, task, blocks, check, precondition=None)` and a `hands` list on the record, defaulting to an empty list in `start()`.

A session is the worst place to remember that someone has to open Desktop, verify a number, republish, or click Manage Permissions, and today that knowledge dies when the session ends. `blocks` defaults to True, so a hands item holds its run out of UAT until released by name.

```
- [ ] Step 1: write the failing test, appended to the existing work test file

def test_add_hands_appends_and_defaults_to_blocking(tmp_path, monkeypatch):
    monkeypatch.setattr(run_record, "RUNS_DIR", tmp_path)
    run_record.start(item="94391", project="Axis Code", profile="build",
                     repo=str(tmp_path), session="s1", pid=1)
    run_record.add_hands("94391", "Desktop",
                         "open RPM and CV, verify internal/test = 1,207",
                         check="card reads 1207")
    rec = run_record.load("94391")
    assert rec["hands"][0]["blocks"] is True
    assert rec["hands"][0]["done"] is False
    assert rec["hands"][0]["where"] == "Desktop"

- [ ] Step 2: run it and confirm it fails

py -X utf8 -m pytest _Tooling/work/tests/test_run_record.py -k hands -v
Expected: FAIL, module has no attribute add_hands

- [ ] Step 3: add the field and the function

start() gains hands=[] in its initial record. add_hands appends
{"where","task","blocks","check","precondition","done","since"} with since set
to today. A record loaded from before this change and carrying no hands key
returns [] rather than raising, because eleven finished records already exist
without it.

- [ ] Step 4: run the whole work suite, not just the new test

py -X utf8 -m pytest _Tooling/work/tests -v
Expected: every existing test still passes

- [ ] Step 5: add one line to the Report section of _Tooling/work/SKILL.md

Before posting the completion comment, call run_record.add_hands for every
thing that needs Jon at a keyboard, naming the place, the task, whether it
blocks UAT, and the check that proves it done.

- [ ] Step 6: re-run the hook installer so the installed copy carries the new field

py -X utf8 _Tooling/work/install/install_hooks.py
Expected: it reports the files it copied to C:\Users\jon.eberly\.claude\hooks\work

- [ ] Step 7: commit

git add _Tooling/work/run_record.py _Tooling/work/SKILL.md _Tooling/work/tests/test_run_record.py
git commit -m "Work: carry hands-on items out of the session on the run record."
```

---

### Task 10: The journal commit path

Files to modify: `_Journal/scripts/reconcile.py`, `_Journal/commands/wrapup.md`.

Consumes nothing. Produces `_Runs/` riding the journal commit.

`git_commit_journal()` hardcodes its file list to the day file and the journal ledger, so markdown alone will not carry `_Runs/`. Left as is, step 4 of `/wrapup` would sweep untracked `_Runs` files into the project commit under whatever work item is in play, which bundles desk logs with unrelated feature work. `_Runs/` belongs on the journal side because it is a dated record carrying no work item number. The two commit rule holds and its journal side widens.

```
- [ ] Step 1: read the current file list and confirm the shape

grep -n "LEDGER\|day_file_path" _Journal/scripts/reconcile.py

- [ ] Step 2: write the failing test

Add to the journal test suite, or if none exists, a new
_Journal/scripts/tests/test_commit_paths.py:

def test_journal_commit_includes_runs_root():
    paths = reconcile.journal_commit_paths(dt.date(2026, 9, 9))
    assert any(str(p).endswith("_Runs") for p in paths)

- [ ] Step 3: run it and confirm it fails

py -X utf8 -m pytest _Journal/scripts/tests/test_commit_paths.py -v
Expected: FAIL

- [ ] Step 4: extract the hardcoded list into journal_commit_paths and add _Runs

Stage _Runs as a directory pathspec so new thread files are picked up without
another edit. Never git add -A.

- [ ] Step 5: say so at step 5 of wrapup.md

The journal commit now stages the day file, the journal ledger and _Runs.

- [ ] Step 6: run the test and a dry run of wrapup's staging

py -X utf8 -m pytest _Journal/scripts/tests/test_commit_paths.py -v
git status --short _Runs
Expected: test passes, and _Runs shows as untracked rather than staged into the project commit

- [ ] Step 7: commit

git add _Journal/scripts/reconcile.py _Journal/commands/wrapup.md _Journal/scripts/tests/test_commit_paths.py
git commit -m "Journal: carry _Runs on the journal commit."
```

---

### Task 11: Install and the first real open

Files to create: `_Tooling/desk/install.py`.

Consumes everything. Produces the symlink at the skills directory and one measured open.

```
- [ ] Step 1: write install.py

Mirror _Tooling/work/install/install_hooks.py in style. It creates a directory
symlink from C:\Users\jon.eberly\.claude\skills\desk to C:\Git\PowerBI\_Tooling\desk,
matching how the work skill is already linked. The target is the main checkout
rather than this worktree, so steps 3 and 4 below only work once the branch is
merged: write and commit the installer here, and run the first real open after
the merge. It installs no hook, because the design cut the gate. It refuses rather than overwrites if the target exists and
is not already that link.

- [ ] Step 2: run the whole desk suite

py -X utf8 -m pytest _Tooling/desk/tests -v
Expected: every test passes

- [ ] Step 3: install and open for real

py -X utf8 _Tooling/desk/install.py
Then in a fresh session: /desk

- [ ] Step 4: check the three things a real open must get right

The threads section lists anything sitting in the run store, including
orphaned records rather than only finished ones. The alert section states its
coverage rather than printing an empty clean result. The day file exists at
_Runs/<YYYY>/<MM>/<date>.md and carries the screen verbatim.

- [ ] Step 5: check the byte order mark on every file the run wrote

py -X utf8 -c "import pathlib,sys; [print(p) for p in pathlib.Path('_Runs').rglob('*.md') if p.read_bytes()[:3]==b'\xef\xbb\xbf']"
Expected: no output

- [ ] Step 6: commit

git add _Tooling/desk/install.py
git commit -m "Desk: installer and first measured open."
```

---

### Task 12: Raise the two work items this found

No files. Two defects were measured in `/work` on 2026-09-09 while designing this, and neither is the desk's to fix.

`verdict` is null on all eleven finished run records, so the falsify phase records nothing structured, and a fresh falsification has nothing to compare against.

One finished record carries `worktree: null` while its own baseline shows it worked in `C:\Git\.worktrees\PowerBI-ab-94275`. `tree()` falls back to `repo` when the worktree is null, so a live run in that state matches calls made in the main checkout, which is the ownership key the whole gate rests on.

A third thing is a hazard rather than a defect and belongs in the same item or its own. The prompt hook fires in every session with no matcher and its ownership test matches a record on either its worktree or its `repo`, so the bare word `release` typed anywhere in this checkout finishes every paused and orphaned record at once.

```
- [ ] Step 1: put the three to Jon and ask whether they are one item or three

- [ ] Step 2: raise what he says, under the tooling area, with no AB# on the commit

- [ ] Step 3: post nothing to any item assigned to anyone else
```

### Task 13: The model and effort floor inside /work

Files to modify: `_Tooling/work/SKILL.md`.

Consumes nothing. Produces a stated floor for every subagent `/work` dispatches.

The desk sets the tier for the session it hands me, but a `/work` run then dispatches its own recon, builder and falsifier agents, and today nothing says what those run on. A cheap falsifier is the worst place in the system to save money, because its whole job is catching what everything else missed. The same asymmetry applies: default to the ceiling and drop below it only for a stated reason.

```
- [ ] Step 1: read what the Recon, Build and Falsify sections currently say about models

grep -n -i "model\|haiku\|sonnet\|opus\|effort" _Tooling/work/SKILL.md

- [ ] Step 2: add the floor to the Recon, Build and Falsify sections

Every subagent dispatch names its model and effort explicitly, because an
omitted model silently inherits the session's. The default is opus at high
effort. Drop to sonnet only when the brief for that subagent names every file,
every interface and every number it needs, and its work is transcription plus
testing. Never drop below the default for a falsifier, for any agent that
measures a number, or for any agent whose work reaches a database or moves a
figure already published, and run a falsifier attacking a published number at
xhigh.

- [ ] Step 3: confirm the words landed and that nothing else in the file contradicts them

grep -n -i "model\|effort" _Tooling/work/SKILL.md
Expected: no remaining dispatch instruction that omits a model

- [ ] Step 4: commit

git add _Tooling/work/SKILL.md
git commit -m "Work: state the model and effort floor for every subagent a run dispatches."
```

---

## Self review

Spec coverage. Every section of `DESIGN.md` has a task: the thread store and day file in task 1, the seen exception in task 2, the run store correction in task 3, the two feeds in task 4, both screens in task 5, dispatch and the three blocks in task 6, impact in task 7, the skill text and both stated prohibitions in task 8, the hands field in task 9, the commit path in task 10, install in task 11, the two found defects in task 12, and the subagent tier floor in task 13. The falsifier dispatch rule, the ruling register check, the contradiction check between runs returned in one wave, the overrule path and the leak sweep are all skill behaviour rather than module behaviour, and are covered by task 8.

Placeholders. None. Every step carries the command it runs and the output it expects. Three steps deliberately measure a real thing before writing code rather than assuming its shape, being the reconcile payload in task 4, the impact CSV in task 7, and the commit path list in task 10, and each says so explicitly.

Type consistency. `store.hands()` returns every key `run_record.add_hands` writes except done, which is the filter rather than a column, plus the item the row came from. `seen.marker` and `seen.transitions` take the same `prev` shape that `seen.load` returns. `screen.render_open` and `render_close` take one model dict and the close adds three keys to the open's, being changes, ado and undocketed.

Known gap, stated rather than hidden. The alert sweep reads three `cust` schema objects belonging to one epic, so it covers nothing on a day spent on BOP, YREG or Certlocity. The screen says what it covered, which is the honest version, and widening it to other schemas is not in this plan.
