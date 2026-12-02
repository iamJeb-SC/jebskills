Read this when the run must ask Jon for the word and no desk address is known, or the desk has exited.

The ask is its own message, fenced above and below by a line of forty equals signs, a fence used for nothing else. Between the fences, in order and nothing else:

1. One line naming the classes and the systems they touch.
2. A fenced pipe-delimited table, header `item | location | action | impact`, one row per object the commands touch and no other: real name (view, procedure, table, branch, report, pipeline); location fully qualified (server, database and schema for SQL, repository and branch for git, workspace for Power BI, factory for ADF); verb (create, alter, drop, execute, backfill, push, publish); what changes for whom and whether it can be undone, as "Revenue BI refresh reads the new column; revert by redeploying the old view".
3. A summary of at most six sentences, two equal halves, approve and not: what the run does, the infrastructure each touches by name (server, database, schema, branch, workspace, pipeline, org), what moves and stops, the cost of waiting, the risk of proceeding. Not approving is a real option: what stays untouched, what the run hands back, what Jon must do himself.
4. The exact commands in a fenced block, so Jon can run them himself.
5. A last line: typing approve grants the named classes for this session, and nothing else will.

Write it plain, outside stretch markup, so it reads whole in a terminal. Then stop and wait; the stop gate blocks the turn end once while the build has no verdict, so end it again.
