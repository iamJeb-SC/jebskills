# Start here: /desk and /work in plain words

Two skills. `/work` is a worker: it takes one ticket, builds it in its own copy of the repo, checks its own work, and reports. `/desk` is a foreman for one area of my work: it hands tickets to workers, answers their questions, checks what they bring back against real data, and keeps a log. I talk to the desk. I almost never talk to a worker.

## The areas

A desk works one area at a time, which the tooling calls a concern. There are five, each a folder under `C:\Git\desk`: `rpm` (Repeat Purchase and Customer Value), `paidmedia`, `scone`, `cornerstone` (its workers run in `C:\Git\Cornerstone-Platform`) and `tooling` (the desk and work skills themselves). The folder holds that area's open threads, its status log, and the name of the repo its workers run in. Several desks can be open at once, one per area.

## A day with one desk

I open a node on the canvas and type `/desk rpm`. That one word tells the desk which area it is, and it stays that area for the rest of the session. The desk prints a status: open threads, what came back overnight, what is stuck, and what is waiting on me.

I type `/desk 94266`. The desk writes a brief for that ticket, saves it, and opens a worker node next to itself. The worker starts in `/work`, reads the brief, and gets on with it. I go and do something else.

When the worker reaches a production write, a page appears beside the desk: what object, who reads it, the exact commands, what happens if I say no, how to undo. I type `approve 94266` in the desk, or `decline 94266`. I never type in the worker's pane.

When the worker finishes, it messages the desk. The desk reads the handback and, if the run deployed anything or moved a published number, sends a fresh checker to disprove it against data. The status log records what actually changed. At the end I type `/desk close`.

```mermaid
sequenceDiagram
    participant J as Me
    participant D as Desk (/desk rpm)
    participant W as Worker (/work 94266)
    participant G as Gate
    J->>D: /desk 94266
    D->>W: opens node, hands brief
    W->>G: production write
    G-->>W: needs a word
    W->>D: structured ask
    D->>J: approval page, one chat line
    J->>D: approve 94266
    D->>W: granted 94266
    W->>G: retries, allowed
    W->>D: handback
    D->>J: status line
```

## Everything I type

| I type | Where | What happens |
|---|---|---|
| `/desk rpm` | a new node | This session becomes the rpm desk and prints a status. Once per session. |
| `/desk 94266` | the desk | Opens or resumes that ticket and hands it to a worker. |
| `/desk a few words` | the desk | Same, for work with no ticket yet. |
| `/desk check` | the desk | One line per thread on what has come back since last time, and one line per hands item that cleared itself because its check passed, was re-asked after 14 days open, or was dropped 14 days after that. A row that blocks UAT is re-asked but never dropped; it waits for `/desk done`. A check that could not look, any run record in the store that would not read, and any key with no record gets its own line rather than a pass. A key may be written as `AB#94266`. A date other than today is refused unless it is a dry run. |
| `/desk close` | the desk | Final status, commits the desk state, hands off to `/journal` and `/wrapup`. |
| `/desk done <item>` | the desk | Releases one item that was in my hands, by its ticket number; when that ticket carries more than one, the desk lists them and I name the task. |
| `approve 94266` | the desk | Lets that ticket's worker make the production writes it asked for. |
| `decline 94266` | the desk | Refuses them and clears the ask. |
| `pause 94266` | the desk or the worker | Pauses that run until I type `release 94266`. |
| `preprod sdproddw ads until 2026-12-31 Meta Ads load` | the desk | Declares a schema nobody reads yet as pre-production for a while, so writes to it need no word. |
| `preprod drop sdproddw ads` | the desk | Takes that declaration back. |
| `/work 94266` | a plain terminal | A single ticket with no desk. The worker asks me its questions in chat and I type `approve` there. |

## What I never do

I never paste a brief, never type in a worker's pane, never run `/rename`, never pick a model. The desk opens the worker, the worker reports back by message, and the names sort themselves out. If I open a desk in a plain terminal instead of the canvas it can still plan and check, but it has to hand me a launch line to paste, because only a canvas node can open another node.

## What production means now

The gate used to stop every write on a production host. Now it asks who reads the object. A write on sdproddw to a table or view that no report reads, in the catalog or in the PBIP files, is pre-production and goes through with no word. Anything a report reads, anything in `cust`, anything on prddb09, anything the gate cannot measure, and anything it cannot parse still stops for `approve`. A brand new table has no readers but also no measurement, so the first time I build a new schema I declare it once with `preprod`, and from then on its loads run unattended until the date I set or until a report starts reading it.

## Where things live

Code and the full documentation are in this repo under `_Tooling/desk` and `_Tooling/work`; `README.md` in each is the long version of this page. Desk state (threads, status logs) is in `C:\Git\desk`, its own private repo. The gate's own records (approvals, declarations, which session is which desk) are under `~/.claude/state/work`, where no worker can write.

## The honest limit

The gate catches every command line route to a production write or to its own records, and eight rounds of adversarial testing on 2026-10-20 closed every route found. A worker that writes its own program can still, in principle, forge a record. That is why every worker gets an adversarial pass of its own and why the desk sends a checker after anything that deployed.
