"""Collect the shell commands real sessions ran, as a corpus for replay.py.

The acceptance rule for a change to the gate is a replay of real commands, not another
review, and the commands are in the session transcripts under the user's .claude/projects
folder. This reads them, takes every Bash and PowerShell tool call, and writes one JSON
line per distinct call to the output path given on the command line:

    {"tool": "Bash", "command": "...", "cwd": "...", "at": "2026-12-01T...", "session": "..."}

A call is distinct on its tool, its command and its working directory. The most recent
LIMIT distinct calls are kept, newest first, 5,000 unless --limit says otherwise.

The corpus holds whatever was typed on this machine, host names and paths included, so it
must not land in a repository. The output path is refused when it sits inside any git
checkout, which is any folder with a .git entry in it or above it.

Read only against the transcripts. This is a tool and not a test, so it reads the real home
folder, which no test does.
"""

import argparse
import json
import sys
from pathlib import Path

SHELL_TOOLS = ("Bash", "PowerShell")
LIMIT = 5000


def inside_a_checkout(path):
    """The folder holding a .git entry that this path sits in, or None."""
    resolved = Path(path).resolve()
    for folder in [resolved] + list(resolved.parents):
        if (folder / ".git").exists():
            return folder
    return None


def transcripts(root):
    """Every transcript under the projects folder, newest first by modified time."""
    found = []
    for path in Path(root).rglob("*.jsonl"):
        try:
            found.append((path.stat().st_mtime, path))
        except OSError:
            continue
    return [path for _, path in sorted(found, reverse=True)]


def calls_in(path):
    """The shell tool calls one transcript holds, as dicts, in the order they were made."""
    cwd = None
    try:
        handle = open(path, "r", encoding="utf-8", errors="replace")
    except OSError:
        return
    with handle:
        for line in handle:
            if '"tool_use"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            # A line that carries no working directory takes the last one its transcript gave.
            if isinstance(row.get("cwd"), str) and row["cwd"]:
                cwd = row["cwd"]
            message = row.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                if block.get("name") not in SHELL_TOOLS:
                    continue
                tool_input = block.get("input")
                command = tool_input.get("command") if isinstance(tool_input, dict) else None
                if not isinstance(command, str) or not command.strip() or not cwd:
                    continue
                yield {"tool": block["name"], "command": command, "cwd": cwd,
                       "at": str(row.get("timestamp") or ""),
                       "session": str(row.get("sessionId") or row.get("session_id") or "")}


def collect(root, limit=LIMIT):
    """The most recent distinct calls under root, newest first, and how many files were read.

    Transcripts are read newest first and the reading stops at a file boundary once enough
    distinct calls are in hand, so a store of many gigabytes is not read to the end for a
    corpus of a few thousand.
    """
    kept = {}
    read = 0
    for path in transcripts(root):
        for call in calls_in(path):
            key = (call["tool"], call["command"], call["cwd"])
            earlier = kept.get(key)
            if earlier is None or call["at"] > earlier["at"]:
                kept[key] = call
        read += 1
        if len(kept) >= limit:
            break
    newest = sorted(kept.values(), key=lambda call: call["at"], reverse=True)
    return newest[:limit], read


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="corpus_from_transcripts.py",
        description="Write the distinct shell commands from the session transcripts as "
                    "JSON lines, for replay.py.")
    parser.add_argument("output", help="where to write the corpus; never inside a git checkout")
    parser.add_argument("--projects", default=None,
                        help="the transcripts folder, default .claude/projects under the home folder")
    parser.add_argument("--limit", type=int, default=LIMIT,
                        help="how many of the most recent distinct calls to keep, default %d" % LIMIT)
    args = parser.parse_args(argv)

    output = Path(args.output)
    checkout = inside_a_checkout(output)
    if checkout is not None:
        print("refusing to write the corpus to %s: it is inside the git checkout at %s, and "
              "the corpus holds commands as they were typed, host names included. Give a path "
              "outside any repository." % (output, checkout), file=sys.stderr)
        return 2
    root = Path(args.projects) if args.projects else Path.home() / ".claude" / "projects"
    if not root.is_dir():
        print("there is no transcripts folder at %s" % (root,), file=sys.stderr)
        return 2
    calls, read = collect(root, max(1, args.limit))
    output.parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w", encoding="utf-8", newline="\n") as handle:
        for call in calls:
            handle.write(json.dumps(call, ensure_ascii=False) + "\n")
    print("wrote %d distinct call(s) from %d transcript(s) to %s" % (len(calls), read, output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
