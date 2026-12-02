---
name: desk-board
description: Use when Jon types /desk-board. Opens the read-only desk board as a nodeterm web node beside this pane and reports the node id. Nothing else.
disable-model-invocation: true
---

# /desk-board

Run this one command with the Bash tool and nothing else. `<tooling>` stands for the tooling folder: read `install.tooling_root` from `~/.claude/hooks/work/site.json` once and write the literal absolute path in the command, because the gate refuses a command whose path holds a variable.

```
cmd //c "<tooling>/desk/launch-board.cmd" web
```

The launcher reuses the board server on 127.0.0.1:47821 when one answers, starts one in its own minimized console titled "Desk board server" when nothing does, and opens the page with nodeterm's show-web. It returns within about twenty seconds. Do not run it in the background, do not wrap it, and do not retry it, because a second run opens a second web node.

Then reply with one line. When the output holds a line `showing web <id>`, the reply is `Desk board open as <id>.` When it does not, the reply is the launcher's last line of output, unchanged. The launcher falls back to the default browser when this terminal has no canvas control or show-web fails, and says so on a line of its own; pass that line on as the reply.

Make no other tool call beyond the one read of that file. Read no desk state, run no desk module, and write nothing. The board itself is read-only, and this command only opens it.
