# Desk board design (draft, 2026-11-03)

The desk board is a read-only live view of every desk concern, shown as a web node on the nodeterm canvas. Today a desk prints its status block once at resume and once at close, so between those moments nothing shows what landed, what is stuck, or what is waiting on me. The board fixes that by rebuilding each concern's status model from the files every desk already writes, and drawing it in one page with a collapsible row per desk. It writes nothing anywhere except its own cache folder, and it carries copy buttons that put exact desk words on the clipboard for me to paste into a desk pane, so every action still happens as a typed word in the desk.

## Shape

A standard-library Python server, `_Tooling/desk/board.py serve`, binds 127.0.0.1 on a fixed port and serves three things: the page, a JSON endpoint holding every concern's model, and read-only copies of approval pages from each concern's `approvals/` folder. The page polls the JSON endpoint every 10 seconds from its own origin, so it needs no reload, no CORS and no file access of its own. The server refuses any request whose Host header is not `localhost:<port>` or `127.0.0.1:<port>`, which closes the DNS rebinding route into a loopback server.

One launch line opens two nodes: a terminal node running the server with `open-terminal --cmd`, and a web node with `show-web --url http://localhost:<port>/`. The server dies with its terminal node. The page has no file watcher and nodeterm has no reload verb for a web node, so the page's own timer is the only refresh. A page loaded by `show-web --html` runs under a CSP that blocks fetch, which is why the page is served by URL rather than written to a file.

## The model per concern

`board.build(concern)` returns the same model `screen.render_status` reads, so the expanded view can be drawn from the model as HTML and also shown as the exact render_status text. The resume assembles this model by hand today and no function builds it. The board's builder is written so the resume could call it later, but changing the resume is not part of this work.

The thread readers in `threads` resolve the concern through the session's active marker, and a server has no session, so `threads.root()` would raise. The builder needs a public way to read a named concern without `threads.use`, which writes a per-session file into `C:/Git/desk/.active/`. The change is a keyword `concern=None` on `list_threads`, `read_thread`, `prompt_folder`, `concern` and `preproduction`, defaulting to the active concern exactly as now. Assigning `threads._ACTIVE` from outside worked in recon but is a private global and is not the route.

Field sources, all offline from files unless the cost column says otherwise:

| Field | Source | Cost |
|---|---|---|
| threads | `list_threads(concern=)` open rows, `read_thread` for blocked and waiting | 1 to 43 ms each |
| title and state | ADO `read_item(n, check_owner=False)` for a numeric key, the slug and no state for a slug key, cached in the board's own folder under `%LOCALAPPDATA%/deskboard/` and refreshed by a background thread every 5 minutes, never inside the 10 second pass | about 2.7 s per item, so roughly 35 s per refresh for today's 13 open threads |
| out | newest `dispatch.DISPATCHED` heading in the thread's prompt folder | file read |
| back | mtime of the newest finished record from `run_record.record_files(item)` | file stat |
| status | live record phase and heartbeat, or the record verdict, or not dispatched | from the store pass |
| returned | `store.returned_since(ts, keys)` where ts is the concern's newest `seen.json` screen | shared pass |
| stuck | `store.stuck(keys)` with the why filled from the rules in SKILL.md | shared pass |
| hands | `store.hands(keys)` | shared pass |
| decisions | `read_thread()["waiting"]`, `preprod_store.live(concern)`, `hands_check.decision_rows` | small |
| swept | not shown, because `store.sweep_dead` writes | none |
| marker | not shown, because it needs an ADO state diff | none |

RETURNED is "new since this desk last looked", which goes empty right after a resume and then fills as runs land. That is the signal the desk has not processed yet. The page also lists runs landed in the last 24 hours below it, dimmed, so a resume does not blank the view.

A naive pass measured 1.4 to 3.1 seconds across six concerns, and `store.hands` alone took about 0.9 s because it parses all 103 finished records once per concern. The board parses the store once per pass and filters per concern, and caches each record by path and mtime, so a quiet pass rereads nothing. It also skips the rebuild entirely when no watched folder's mtime changed.

## Liveness

The gate's `desk-sessions.json` maps a session id to a concern and has no pid, timestamp or pruning, so on its own it lists four dead desks today. The harness registry under `C:/Users/jon.eberly/.claude/sessions/<pid>.json` carries pid, sessionId, procStart, status (idle or busy) and updatedAt. A desk is live when its session id appears in a registry file whose pid is running and whose process creation time equals procStart; recon found procStart equal to the Win32 creation FILETIME to the millisecond on all three live pids, and found a bare pid check true for a recycled pid now owned by postgres. The registry format is undocumented, so the reader treats any missing field as unknown rather than dead.

nodeterm's `agent-status.json` joins a session id to a node id and gives context percent and last update. It is also undocumented and is read the same defensive way. The shim's `list` gives the IDLE, WORKING and NEEDS YOU labels but only from inside a node and only for that node's project; whether a plain terminal node running the server can call it is unproven, and the first station proves it or drops it.

## Per desk row

Collapsed, a row shows the concern, live or dead, busy or idle, the age of the last turn, context percent, and counts of open threads, unseen returns, stuck runs, blocking hands, decisions and pending approvals. Rows sort live first, then by anything stuck, pending or blocking. A concern with no live desk still shows, collapsed at the bottom, because a concern with stuck runs and no desk is the one that gets forgotten.

Expanded, a row shows the threads, returned, stuck, hands and decisions sections as HTML tables with full titles, item numbers linked to ADO and each thread's current ADO state with the age of that read, the stations for that concern, any pending approval pages linked to the server's read-only copy, and a toggle that shows the render_status text exactly as the desk would print it.

## Copy buttons

Each button copies one exact desk word: `/desk <concern>` on the row, `/desk check` on the row, `/desk <item>` on a thread, `/desk done <item>` on a hands row, and `approve <item>` and `decline <item>` on a pending approval, placed beside the link to that approval page so the page is one click from the word. The station proved the route on 2026-11-03: in nodeterm's webview `navigator.clipboard.writeText` is refused without a click and never settles with one, while a selected text field with `document.execCommand('copy')` inside the click put the word on the clipboard. So the page runs execCommand first, and tries the clipboard API second with a 1.5 second timer that reports a hang as a failure.

## The read-only guarantee

The board imports no writer: not `threads.use`, `open_thread`, `close_thread`, any `append_` function, `adopt`, `seen.save`, `store.sweep_dead`, `approval.write`, `dispatch.save_prompt`, `bind_key`, or any `run_record` writer. A test asserts that by reading the module source. A second test runs a full build over a fixture desk root and run store and asserts every file's bytes and mtime are unchanged. The acceptance run leaves the server up for an hour against the real folders and compares a hash listing of `C:/Git/desk` and the run store before and after, excluding changes made by live desks during that hour, which the station tells apart by mtime against the server's own start.

The first acceptance run found that the az CLI behind the ADO token wrote a command log and appended a telemetry log under `~/.azure` on every refresh, which a source-reading test cannot see because the writes are a child process's. The server now runs az with `AZURE_CORE_COLLECT_TELEMETRY=no` and `AZURE_LOGGING_ENABLE_LOG_FILE=no` and reuses the token for 30 minutes, so the only write left outside the cache folder is az rewriting its own session file `~/.azure/az.sess`, which the second run measured at about once an hour with unchanged bytes. The second run also found the shim's `mktemp` file landing in the shared temp folder, so the shim now runs with its temp folder pointed at the cache folder, and found a poll stalled behind a rebuild under memory pressure, so a request that arrives during a rebuild now gets the last finished board. The same run found raw control bytes from client text reaching the server's terminal, and `/api/board` starving under a few hundred concurrent requests; log lines are now escaped, a request times out after 15 seconds, and the signature and JSON body are reused for a second rather than rebuilt per request.

## Non-goals

No button that writes. No sweep. No terminal plugin pane. No change to how a desk resumes, checks or closes. No notification into nodeterm. No ADO reads beyond each open thread's title and state, and no ADO writes at all.

## Traps for the station

The gate denies a script created and run in the same command, so create it in one call and run it in the next. It denies any non-read command that names a path under `C:/Users/jon.eberly/.claude/state/work` in its arguments, so the board resolves the store through imports and never takes a state path as an argument. It denies an inline `-c` program that spawns a subprocess. `ado_read` raises SystemExit rather than an exception on a refused item or an HTTP error, so the title fetch catches BaseException. The desk suite runs as `py -X utf8 -m pytest _Tooling/desk/tests -q`, flat `test_<module>.py` files with plain functions, and `threads.DESK_ROOT` is bound at import, so tests patch it directly as `test_threads.py` does. `_Tooling/desk/SKILL.md` carries an uncommitted change in the main tree from before this work, which the station leaves alone.

## Decisions settled 2026-11-03

I settled these at the gate. The board is read-only with copy buttons, and the page itself writes nothing. It lives in a nodeterm web node fed by a localhost server, and the server runs in a canvas terminal node opened by one launch line rather than a scheduled task. The expanded view is HTML tables built from the model plus a toggle for the exact render_status text. A pending approval gets copy buttons for both approve and decline beside its page link. Each desk row carries its stations, its pending approval pages and each thread's ADO state. All six concerns show, with dead desks collapsed at the bottom. The build runs from a tooling desk, not the foundations desk.

## Done means

The board shows all six concerns and picks up a landed run within 10 seconds. The two read-only tests pass in the desk suite and the whole desk suite stays green. The hour-long acceptance run shows no byte changed in `C:/Git/desk` or the run store that the server made. The clipboard route and the shim list route are each proven working or replaced by their stated fallback, with the result written into the handback.
