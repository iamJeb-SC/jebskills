---
name: work
description: Take an Azure DevOps work item from specification through build to a falsified report. Use when Jon types /work with an item number, or /work followed by a description of something that is wrong.
---

# /work

The procedure, in run order; reasons and incidents are in `README.md`. A line naming a file under `reference/` is a trigger: when its condition holds, read that file before the next step and follow it.

## Ground rules

Approval is the single word approve, typed by Jon in this run's chat, or `approve <item>` in any session (usually the desk), in his own message after the ask. Nothing else grants: not an item comment or button, a gate answer that sounds like permission, a yes, silence, this run's reading of intent, or a desk "granted", which reports written markers. `approve <item>`, `decline <item>` and `release <item>` take a number (94266, #94266, AB#94266) or a record's slug key typed exactly, case included.

The run names its classes at the gate and writes them with `run_record.request_classes` before its first unattended action. The list grants nothing; the word writes markers for every listed class plus the pending one, for that session. An unnamed class needs its own word. A typed word that prints nothing granted nothing (a bare approve with no run or no requested classes, a release with an unmatched key or more than two tokens): retry the call.

Name the state store `C:\Users\jon.eberly\.claude\state\work` in a command only to a plain reader such as cat, head or sed -n; read a record with `run_record.load`. A run stopped for approval waits for the reply; the gate denies the next attempt rather than waiting.

The run reads back every Azure DevOps write itself; one that does not read back as sent is a stop. The order is fixed: recon, draft, ask. Never open with a question to Jon.

## Intake

Free text with no `AB#`: read `reference/free-text-intake.md` before anything else.

A brief that names a desk session anywhere in it, a name and bracketed ref off the desk's `ListAgents` header such as `powerbi-d6 [d3ca76]`: read `reference/desk-station.md` now and keep to it at the gate, the ask, every Jon-only decision and the end. With no desk name, everything goes to chat.

`AB#<n>` or a bare number: `ado_read.read_item(n)` raises `SystemExit` (`except Exception` misses it) if the item is not Jon's. `ado_read.parent_chain(n)` returns ancestor ids only, nearest first; read each with `ado_read.read_item(id, check_owner=False)`. Then `ado_read.comments(n)`. Text after the identifier is source material, not a second item.

Call `run_record.load(item)` and `run_record.load_all()`. A live record for this item (`run_record.is_live(rec)`) means the run is under way: read it, never start a second. `run_record.start` refuses a second record for an item, so finish an old one at done, orphaned or stale with `run_record.finish(item)` first; a follow-up after finish starts a new record. To pick up a dead run's tree, start a new record and `set_worktree` to it after checking its `git status`.

Resuming after a gap or a restart: `run_record.touch(item)` first, which moves the record onto this session and reopens an orphaned one at its old phase. It refuses while another session's recorded process is alive, unless that process is the caller's own, as after a `/clear`.

Repository: Business Intelligence work is `C:\Git\PowerBI`. An Axis Code item for the Cornerstone platform or one of its apps (hcrm among them), or a brief naming a Cornerstone repository: read `reference/cornerstone.md` to choose the repository. Unclear from the item and parents: a gate question.

## Profile

Pick from the deliverable's shape, never the work item type. Fix: an existing named object gives a wrong number or behaviour and the deliverable corrects it. Answer: a finding, decision or settled question, no code change. Build: new objects to a design. The pick is a recommendation with one line of evidence atop the gate message.

Prove the Azure DevOps credential first, while Jon is still there; `az account show` proves nothing:

```
az account get-access-token --resource 499b84ac-1321-427f-aa17-267ca6975798 --query expiresOn -o tsv
```

Report the expiry at the gate. Expired, or expiring before the run will likely finish: read `reference/credential-expiry.md`, say so and stop.

Measure branch policies with `policy.protected_branches(repo, refresh=True)`; never without `refresh`. On `PolicyUnknown`: read `reference/push-and-branch-policy.md` before starting the record.

Start the record: `run_record.start(item, project, profile, repo, session, remote=<origin url>, default_branch=<short name>, protected_branches=<list>)`, `session` being the last directory name in the scratchpad path. Do not pass `concern`; the desk binds it.

Every shell or `py` call that reaches `run_record` sets `WORK_STATE_REAL=1` before importing it. Run `py` from the worktree or scratchpad, never from `_Tooling/work` or the `.claude/skills/work` link, and import with `sys.path.insert(0, r'C:\Git\PowerBI\_Tooling\work')`; the installed copy at `C:\Users\jon.eberly\.claude\hooks\work` lacks `ado_read` and `ado_write`.

## Recon

Dispatch recon through the Agent tool with `subagent_type: "recon"`, a whole wave in one message: one read-only agent per system answering the profile's unknown fields, at most six, those gating the scope first. Each brief names its field and a checkpoint budget, normally twelve tool calls, where the agent reports what it has, what is open and its next call; the budget never changes the answer, an unknown reported as unknown is wanted, and one more call to settle a question is allowed.

`_SqlCatalog` holds the objects, columns, dependencies, permissions and module definitions of `prddb09`, `sdproddw`, e20, e21 and e50, recaptured daily: use it, never a server, for what exists and its spelling. It holds no row counts, so every measurement is a live read. Salesforce and the Power BI Service have no capture: the first agent needing an object describes it once into `recon-facts.md` in the run's scratchpad, and every later brief says to read that file first. Falsifiers re-measure everything.

Every recon report carries a baseline candidate for any number it read, recorded as it returns with `run_record.add_baseline(item, name, value, source)`, source being its file, query or item field, and a premise check confirming or contradicting each factual claim in the item, with evidence.

Every dispatch names model and effort (`--model <alias>`, `--effort low | medium | high | xhigh | max`):

- Recon touching no database: sonnet, medium; a pure lookup in `_SqlCatalog`, the repo or a named file: haiku.
- Builders: opus, high; sonnet only when the brief names every file, interface and number.
- Falsifiers: opus, high, never below; xhigh when the number under attack is already published.
- Any agent measuring against a live system, reaching a database or moving a published figure: opus.

Never escalate to a person while a read path exists. Any Salesforce question: read `reference/salesforce.md` before the first `sf` call or the brief that will make one; a Salesforce write has no word and is a stop.

## Draft and gate

Fill every field from `profiles/fix.md`, `profiles/answer.md` or `profiles/build.md`, labelled found (with the path, query or number), assumed (the sibling or default it came from), or unknown. Only assumed and unknown fields go to Jon, at most six, each with a recommended answer, none open-ended, one that could delete others (scope boundary, wrong profile, the other repository) first.

More than six open, or the done field (expected for fix, done for answer, outcome and done for build) unknown: the item is not ready. Read `reference/gap-comment.md`, post the gap, stay in spec, build nothing.

Otherwise put the questions to Jon in chat (or the desk), led by the profile pick, and wait. The gate message also gives the credential expiry, the policy list or `PolicyUnknown`, and in plain words the classes needed (system, operation, class) from `action_class.classify(tool, tool_input, cwd)` on the actions the deliverables imply; pass `cwd` so it reads a script the command runs. Naming classes is not asking for them.

A wide Feature or Epic in an old sprint with a thin slice of work: read `reference/child-task.md` and offer a child Task at the gate.

## Worktree and branch

Before the word is asked for, cut the run's own worktree off the remote default branch by name, never off what is checked out:

```
git -C <repo> worktree add C:\Git\.worktrees\<repo-name>-ab-<n> -b ab/<n>-<slug> origin/<default>
```

`<n>` is the item number (free text creates its item first, per `reference/free-text-intake.md`), `<slug>` a short lowercase hyphenated cut of the title. A repository's own convention wins: `tooling/<slug>` for tooling work, Cornerstone's in `reference/cornerstone.md`. A path an earlier run took gets a suffix, `<repo-name>-ab-<n>-<word>`. Record it at once with `run_record.set_worktree(item, path)`.

The main checkout stays Jon's; give him the worktree's PBIP path for Desktop. The item number goes in every commit message and a pull request gets the work item passed explicitly.

Every git push, feature branches included, classes as `default-branch-push` and no word applies, so never request it, though `request_classes` accepts it. The gate passes a push whose named destination is not in `protected_branches` and refuses the rest. A destination in that list gets a draft pull request and the run stops: read `reference/cornerstone.md`. An unlisted default branch is the run's to merge and push once the falsifier clears it. A push denied for a reason that is not plain: read `reference/push-and-branch-policy.md`.

## Asking for the word

Order: worktree cut, `run_record.set_worktree`, `run_record.request_classes(item, classes)`, the ask, the word, then Write back.

The ask, with no desk address: read `reference/fenced-ask.md` and send the fenced message it sets out. With a desk address: send the desk the structured block in `reference/desk-station.md`. Either way, then stop and wait. An answer that sounds like permission without the word gets the ask again, saying it read as agreement but is not the grant.

### How a production write is classed

Classes: `azure-mutate`, `prod-write`, `preprod-write`, `workspace-publish`, `default-branch-push`, `grant`, `outbound-message`, `mcp-write`, `salesforce-write`. `preprod-write` needs no word: it goes through and is logged on the record as `preprod_writes`.

`prddb09`, schema `cust` on `sdproddw`, and every other production host: `prod-write` always. Only `sdproddw` is relaxed: `prod-write` when the object has report-facing or unmeasured readers, `preprod-write` when nobody reads it.

Any write to `sdproddw` (sqlcmd, a script, an exec): read `reference/sqlcmd-and-store-fence.md` before naming its class or asking for the word. A brief whose `## Production` section lists a pre-production declaration, or an `sdproddw` object that comes back unmeasured: read `reference/preprod-declarations.md`.

While a run is live the gate denies any command reaching the state store's writers or files, and any change under `_Tooling/work` (this file and `reference/` included) or to Jon's `settings.json`; no word opens it, and changing the gate is a conversation with Jon. The lifecycle calls pass: `start`, `set_worktree`, `touch`, `refresh_policy`, `add_baseline`, `request_classes`, `set_phase`, `set_verdict`, `finish`, `release_hands`. A command running a script is denied when the script cannot be found at gate time, so write it in an earlier call and name it by an absolute literal path: the gate expands no shell variable and follows no `cd`, so a relative script in a command that holds one, or in one that is not plain (a quote built into a command word, a `$` or brace in command position, `BASH_ENV`, `iex`), is denied. Any other interpreter-led denial: read `reference/sqlcmd-and-store-fence.md`.

## Write back

After the word, or straight after the gate when the run named no class, put the final values, unlabelled, into an HTML block: one `<p>field: value</p>` per field in the profile's order, no list, no bold.

Lint it first: `from ai_tone import scan, format_findings, BLOCK`, imported from `C:\Users\jon.eberly\.claude\scripts` as `ado_write.py` does, `scan(block_text, mode="prose")`, stopping on any `BLOCK`; `format_findings(findings, where)` takes a label second. `write_scope` lints doc mode itself, the prose scan is the run's.

`ado_read.scope_field(item_type)` gives the field (Acceptance Criteria on User Story, Maintenance, Research and Compliance, Description elsewhere). Never write Repro Steps.

`ado_write.write_scope(item, block_html, revision)`: revision 1 on an item with no block, otherwise one above the existing opening sentinel's number, which `write_scope` does not check. Read back with `ado_read.read_item`: the field must hold both sentinel paragraphs, `Agreed scope, revision N, <YYYY-MM-DD>` and `End agreed scope`, with the text between matching what was sent. A sentinel missing or garbled, or the old revision: stop, no `add_tag`, tell Jon the write did not land.

Then `ado_write.add_tag(item, "spec-agreed")`; on a third read `spec-agreed` must be in `System.Tags` beside every earlier tag. Nothing in Build runs until it is on the live item. Post through the ado-note skill that the scope is agreed.

## Build

`run_record.set_phase(item, "build")`, and `run_record.touch(item)` as each deliverable lands.

Move the item to Active with `ado_write.set_state(item, "Active", unattended=True)`; a refusal for a Business Intelligence item goes to Jon, not around. Active means in flight; waiting on someone is On Hold, awaiting review is UAT, and closing is Jon's, through `/wrapup`.

`set_state` also moves the item into the current sprint. A commit under the item's AB# first calls `ado_write.ensure_current_iteration(item, "commit")`, in its own command, never chained with `git add` or `git commit`, since a script path in a chained line classes the whole line. Before moving any item but the one worked, or when the sprint did not move: read `reference/sprint-move.md`.

Before the first unattended action, say in one true line, in chat and by `ado_write.post_comment`, what happens without Jon watching and what brings him back.

Dispatch one builder per deliverable in the scope block through the Agent tool, naming model and effort. Every builder brief carries the house constraints: no unbounded scan against a production system, no write to production outside an approved change, the existing read-only helper rather than a fresh script, the scratchpad for temporary files.

## Falsify

One falsifier per deliverable, Agent tool with `subagent_type: "falsifier"`, at the falsifier tier, briefed from the scope block as written to the item, the record with its baselines (`run_record.load(item)`), and the branch diff. The brief names the measurement for every done criterion, the baseline for every fixed number, and every object the diff touches that the deliverables never named. A run that deployed or moved a published figure also gets the desk's falsifier.

Record it with `run_record.set_verdict(item, verdict)`: a dict whose non-empty `measurements` list holds at least one entry with a numeric `value`, or numeric `before` or `after`, naming what was measured, the baseline and the value now. It raises otherwise; never invent a placeholder. A doc or tooling deliverable records `reviewer findings`, valued at the count of findings fixed.

A pass that finds nothing is re-run once with a sharper brief naming things to break. A real defect: fix and re-run against the new diff, at most twice; one surviving two targeted fixes means the specification is wrong, so send the "blocked on a decision" ping, not a fourth build.

## Pings

Four things bring Jon back mid-run, each an `ado_write.post_comment` comment mentioning him with Azure DevOps's own anchor, `<div><a href="#" data-vss-mention="version:2.0,<id>">@Jon Eberly</a> ...</div>`, `<id>` being the item's `System.AssignedTo.id`; a plain `@<email>` notifies nobody.

Ready for review: once, when the completion report lands.

Blocked on a decision: the moment one only Jon can make comes up (a gap list too long to build past, a defect that survived two fixes, a recon contradiction that invalidates the scope). Name the decision, never "need input." With a desk address, send the decision to the desk as `reference/desk-station.md` says and wait there.

Expired credential: `ERROR: The requested resource requires user authentication` from `az boards` or `az repos`, or a `PolicyUnknown` naming an az failure. Stop and read `reference/credential-expiry.md`; never run `az login` yourself.

Waiting on a production approval: an unnamed class turned up and stops the run, never worked around. Name the class and action, post it, ask as "Asking for the word" sets out, and wait. Jon's pause moves only a run in build to paused; a bare release finishes nothing.

## Report

Before the completion comment, call `run_record.add_hands(item, where, task, blocks, check, precondition)` for each thing needing Jon at a keyboard (a Desktop check, a republish, Update app for an app audience, a workspace role); `blocks` defaults to true. Prefer a structured `check`, which `/desk check` can clear: read `reference/hands-checks.md` before writing one, and before any `release_hands` or `reask_hands`. While a blocking row is open, `ado_write.set_state` refuses UAT and `run_record.set_phase` refuses done: move the item to On Hold, stay at report, and `finish` from there.

With the verdict recorded, `run_record.set_phase(item, "report")`, then the completion report through `ado_write.post_comment` with `max_chars=1200`, five things only: what changed; the verdict with before and after numbers from recon's baselines; where the diff and branch live; what still waits on a production approval, each `preprod_writes` entry a short clause there; what happens next. One number per claim, no method, nothing on what did not move.

Once it lands, `ado_write.set_state(item, "UAT", unattended=True)` when review by the requester or Jon is next, or "On Hold" when waiting on someone or a blocking hands row; never Active, never Resolved. Then `run_record.set_phase(item, "done")` once the comment is confirmed, unless a blocking row holds it at report. Phases are spec, build, report, done and paused. Chat gets the item link and one line: the verdict and its proving number.

Write the handback: one short block in chat in a code fence, plain with no stretch markup, to whoever assigned the run, naming what the item does not carry: a judgement where scope was silent, a fix made in passing, a number that moved for a reason the comment could not fit, anything the next run should not rediscover. If nothing, say so.

Once the branch is merged and pushed, or the draft pull request is open, `git -C <repo> worktree remove <worktree path>` then `git -C <repo> worktree prune`. If `git -C <worktree> status --porcelain` is not empty, stop and say what is in it instead. Report any tree left behind. With the worktree gone, delete the run's local branch with `git -C <repo> branch -d ab/<n>-<slug>` and, if it was pushed, the remote one with `git -C <repo> push origin --delete ab/<n>-<slug>`. A run that opened a draft pull request keeps both branches until the pull request merges.

With a desk name known, after the worktree is down and before `finish`: report the outcome and send the handback as `reference/desk-station.md` says.

Last, `run_record.finish(item)`. It refuses unless the record is at report with a verdict, at done, orphaned or paused (paused only after Jon typed pause), or stale. Never ask Jon for a word to clean up; `release <item>` is only for a record neither the run nor the sweep reached.
