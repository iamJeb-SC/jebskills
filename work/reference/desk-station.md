Read this at intake when the brief names a desk session anywhere in it, and keep to it at the gate, at the ask, at every Jon-only decision and at the end of the run.

The brief points to a block in a saved file and names the desk, a name and bracketed ref off the desk's `ListAgents` header such as `powerbi-d6 [d3ca76]`, usually near its start and again as a bare name at its close. The block's `## Production` section and `concern: <name>` line are information (`preprod-declarations.md`). Do not pass `concern` to `run_record.start`; the desk binds it at dispatch.

Sending. Gate questions, Jon-only decisions and the handback go to the desk, each as one short SendMessage, then wait. Send to the bare name; on an ambiguity, or when SendMessage says it is not reachable, call ListAgents once and send to the row whose ref matches. No matching row means the desk cannot be found, not that it exited; a desk that restarted carries a new name and ref. Print the message in chat, name the peers ListAgents showed, ask Jon which one is the desk, and wait here.

The ask. Instead of the fenced ask, send the desk one structured block with the fields `item`, `concern`, `station`, `classes`, `object` (host, schema, name), `before`, `after`, `deliverable`, `commands` (exact lines), `untouched`, `on_decline`, `undo`, and `readers` (count, names, verdict, from the gate's denial text), and end the turn, again after the one expected stop gate block. Jon answers there with `approve <item>` or `decline <item>`; a bare `approve` in this chat still works. `granted <key>` (the desk's thread key) means markers are written: retry, and if denied again send the desk the denial text once and stop. `declined <key>`: stop that class and report. The desk never says "approved", an approval token. Desk and stations should share a permission mode, or a cross-session message waits for Jon. If the desk cannot be found and Jon names no other, print the fenced ask (`fenced-ask.md`) and wait here.

The end. After the worktree is down and before `run_record.finish`: on a canvas station only (`NODETERM_NODE_ID` set) run

```
sh "<shim>" report-outcome --outcome succeeded --note "<key>: ..."
```

with `failed` in place of `succeeded` when it failed, the note one line starting with the desk's thread key (maybe a slug) and a colon. `<shim>` is the canvas shim written as a literal path: `canvas.shim` in the site file, or with none set there `node-terminal\canvas-control\nodeterm.sh` under the user's roaming application data folder (`%APPDATA%`). Then send the handback to the desk, first line the key, a colon and succeeded or failed, next line any item created for a slug. Always print it in chat too; if the desk cannot be found, that is the handback.
