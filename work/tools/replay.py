"""Replay a corpus of real commands through two copies of the gate and say what changed.

The acceptance rule for a change to the gate is a replay, not another review. This takes
the corpus corpus_from_transcripts.py wrote and two source trees, an old one and a new
one, classifies every command under each tree in its own child processes, and prints how
many decisions got tighter and how many got looser, with the commands that changed.

Four things are compared for each command: the class the classifier gives it, and the
PreToolUse decision in three sessions, one with no run, one inside a live build-phase run
and one recorded as a desk. A decision that was allowed and is now denied is tighter, and
one that was denied and is now allowed is looser. A changed class and a changed denial
message with the same decision are counted on their own.

Neither tree touches the real state store. Each child builds its three sessions in a
temporary store and rebinds the run record folders, the marker folder, the readers cache
and the policy cache to it before the first command. The store's own fence stays where it
is, so a write that still reached the real folder would be refused, not made.

A tree that has a siteconfig module can be pinned, so it answers as another install would:
--new-pin FILE names a JSON file of the form {"home": "...", "site": {...}}, and the word
hobby in its place pins an empty site, which is an install with no site file. A tree with
no siteconfig module carries its values as literals and is run as it is.

    replay.py corpus.jsonl --old <tree> --new <tree> --new-pin work/tests/site_fixture.json
    replay.py corpus.jsonl --old <tree> --new <tree> --new-pin hobby --home <home>

When the change being proved moves something on disk, the new tree has to be asked about
the commands as they would be typed after the move. --new-corpus FILE gives the new tree a
second corpus, line for line the same calls as the first with their paths rewritten, and
each command is then compared with its own rewritten self.

The report file holds commands as they were typed, so --report is refused inside a git
checkout, the same as the corpus is.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CONTEXTS = ("none", "run", "desk")
RUN_ITEM = "94999"
SESSIONS = {"none": "replay-session-with-no-run", "run": "replay-session-in-a-run",
            "desk": "replay-session-at-a-desk"}
DESK_CONCERN = "replay-concern"
BUDGET_SECONDS = 60
SHOWN = 400


def work_folder(tree):
    """The work folder of a tree, given either the folder itself or the checkout above it."""
    tree = Path(tree).resolve()
    if (tree / "action_class.py").is_file():
        return tree
    if (tree / "work" / "action_class.py").is_file():
        return tree / "work"
    raise SystemExit("%s holds no action_class.py, directly or under work" % (tree,))


def inside_a_checkout(path):
    resolved = Path(path).resolve()
    for folder in [resolved] + list(resolved.parents):
        if (folder / ".git").exists():
            return folder
    return None


def read_corpus(path, limit=None):
    calls = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            if row.get("tool") in ("Bash", "PowerShell") and isinstance(row.get("command"), str):
                calls.append({"tool": row["tool"], "command": row["command"],
                              "cwd": str(row.get("cwd") or "")})
            if limit and len(calls) >= limit:
                break
    return calls


# The child. Everything below this line up to main runs inside one tree.

def _pin_the_tree(tree, pin):
    """Pin the tree's siteconfig, when it has one and a pin was given. Returns a note."""
    if not (tree / "siteconfig.py").is_file():
        return "no siteconfig module, run with its own literals"
    import siteconfig
    if pin is None:
        return "siteconfig left unpinned, reading the real home"
    siteconfig.pin(site=pin.get("site"), home=pin.get("home"))
    return "siteconfig pinned to home %s with %s" % (
        pin.get("home"), "an empty site" if pin.get("site") == {} else "a site of %d section(s)"
        % len(pin.get("site") or {}))


def _fixed_lookup(verdict):
    """A stand-in for readers.lookup that answers every object the same way."""
    def lookup(host, schema, object_name, cache_dir=None, now=None, deadline=None):
        return {"count": 0, "names": [], "severity": verdict, "dark": verdict != "none",
                "reason": "replay stand-in", "verdict": verdict, "ran": True}
    return lookup


def _rebind(modules, store, lookups):
    """Point every writer at a temporary store, and settle how catalog lookups answer."""
    action_class, run_record, gate, readers, policy = modules
    if readers is not None:
        readers.DEFAULT_CACHE_DIR = store / "caches"
        if lookups == "real":
            real = readers.lookup

            def lookup(host, schema, object_name, cache_dir=None, now=None, deadline=None):
                # The classifier names the real store as the cache folder. The answer is the
                # same; only where it is remembered moves.
                return real(host, schema, object_name, cache_dir=store / "caches", now=now,
                            deadline=deadline)
            readers.lookup = lookup
        else:
            readers.lookup = _fixed_lookup(lookups)
    if policy is not None:
        policy.CACHE_PATH = store / "caches" / "policy-cache.json"


def _use_store(run_record, gate, folder):
    run_record.RECORD_DIR = folder
    run_record.RUNS_DIR = folder / "runs"
    run_record.FINISHED_DIR = folder / "finished"
    run_record.MARKER_DIR = folder / "markers"
    gate.MARKER_DIR = folder / "markers"


def _build_sessions(run_record, gate, store, run_repo=None, run_worktree=None):
    """One store folder per session kind, and the run record text to put back after each call.

    The run's record names an empty repository and worktree made in the store, unless the
    caller names real ones, which is how a rule about a run's own worktree gets asked.
    """
    folders = {name: store / name for name in CONTEXTS}
    for folder in folders.values():
        (folder / "runs").mkdir(parents=True)
        (folder / "markers").mkdir()
    # The desk first: once the run's record exists, this process counts as a run.
    _use_store(run_record, gate, folders["desk"])
    run_record.record_desk_session(SESSIONS["desk"], DESK_CONCERN)
    _use_store(run_record, gate, folders["run"])
    repo = Path(run_repo) if run_repo else store / "repo"
    worktree = Path(run_worktree) if run_worktree else store / "worktree"
    if not run_repo:
        repo.mkdir()
    if not run_worktree:
        worktree.mkdir()
    run_record.start(RUN_ITEM, "Replay", "fix", str(repo), session=SESSIONS["run"],
                     remote="https://replay.invalid/Replay/_git/Replay",
                     default_branch="master", protected_branches=["master"],
                     worktree=str(worktree))
    run_record.set_phase(RUN_ITEM, "build")
    record = run_record.record_path(RUN_ITEM)
    return folders, record, record.read_text(encoding="utf-8")


def child(args):
    tree = Path(args.tree)
    os.environ.pop("WORK_STATE_REAL", None)
    sys.path.insert(0, str(tree))
    pin = json.loads(Path(args.pin).read_text(encoding="utf-8")) if args.pin else None
    note = _pin_the_tree(tree, pin)
    import action_class
    import run_record
    from hooks import gate_production as gate
    try:
        import readers
    except ImportError:
        readers = None
    try:
        import policy
    except Exception:
        policy = None
    store = Path(args.store)
    _rebind((action_class, run_record, gate, readers, policy), store, args.lookups)
    folders, record, record_text = _build_sessions(run_record, gate, store, args.run_repo,
                                                   args.run_worktree)
    shown = str(store)

    def tidy(message):
        return str(message or "").replace(shown, "<store>").replace(
            shown.replace("\\", "/"), "<store>")

    with open(args.shard, "r", encoding="utf-8") as source, \
            open(args.results, "w", encoding="utf-8", newline="\n") as out:
        out.write(json.dumps({"note": note}) + "\n")
        for line in source:
            call = json.loads(line)
            tool_input = {"command": call["command"]}
            row = {"i": call["i"]}
            started = time.perf_counter()
            try:
                row["class"] = action_class.classify_detail(
                    call["tool"], tool_input, call["cwd"], None, lookups=False)[0]
            except Exception as err:
                row["class"] = "error: %s: %s" % (type(err).__name__, err)
            for name in CONTEXTS:
                _use_store(run_record, gate, folders[name])
                payload = {"tool_name": call["tool"], "tool_input": tool_input,
                           "session_id": SESSIONS[name], "cwd": call["cwd"],
                           "hook_event_name": "PreToolUse"}
                try:
                    code, message = gate.decide_within(payload, BUDGET_SECONDS)
                except Exception as err:
                    code, message = "error", "%s: %s" % (type(err).__name__, err)
                row[name] = [code, tidy(message)]
                if name == "run":
                    # A denial writes what is pending onto the record, so it is put back.
                    try:
                        record.write_text(record_text, encoding="utf-8")
                    except OSError:
                        pass
            row["seconds"] = round(time.perf_counter() - started, 3)
            out.write(json.dumps(row) + "\n")
            out.flush()
    return 0


# The parent.

def _start_children(label, tree, pin_file, shards, scratch, lookups, run_repo=None,
                    run_worktree=None):
    procs = []
    for number, shard in enumerate(shards):
        store = scratch / ("%s-store-%d" % (label, number))
        store.mkdir()
        results = scratch / ("%s-results-%d.jsonl" % (label, number))
        argv = [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--child",
                "--tree", str(tree), "--shard", str(shard), "--results", str(results),
                "--store", str(store), "--lookups", lookups]
        if pin_file:
            argv += ["--pin", str(pin_file)]
        if run_repo:
            argv += ["--run-repo", str(run_repo)]
        if run_worktree:
            argv += ["--run-worktree", str(run_worktree)]
        env = dict(os.environ)
        for name in ("PYTHONPATH", "WORK_STATE_REAL", "PYTEST_CURRENT_TEST",
                     "JEBSKILLS_SITE_PIN", "WORK_READERS_REPO"):
            env.pop(name, None)
        log = open(scratch / ("%s-log-%d.txt" % (label, number)), "w", encoding="utf-8")
        procs.append((subprocess.Popen(argv, env=env, stdout=log, stderr=subprocess.STDOUT),
                      results, log))
    return procs


def _collect(label, procs, scratch):
    rows, notes = {}, set()
    for number, (proc, results, log) in enumerate(procs):
        code = proc.wait()
        log.close()
        if results.is_file():
            with open(results, "r", encoding="utf-8") as handle:
                for line in handle:
                    row = json.loads(line)
                    if "note" in row:
                        notes.add(row["note"])
                    else:
                        rows[row["i"]] = row
        if code != 0:
            tail = (scratch / ("%s-log-%d.txt" % (label, number))).read_text(
                encoding="utf-8", errors="replace")[-2000:]
            raise SystemExit("the %s tree's child %d exited %d:\n%s" % (label, number, code, tail))
    return rows, sorted(notes)


def _pin_file(named, home, scratch, label):
    """The pin file a tree is started with: the one named, one written for hobby, or None."""
    if not named:
        return None
    if named.lower() != "hobby":
        return Path(named).resolve()
    path = scratch / ("%s-hobby-pin.json" % label)
    path.write_text(json.dumps({"home": str(home), "site": {}}), encoding="utf-8")
    return path


def compare(calls, old, new, new_calls=None):
    """What differs between the two trees, as lists of findings.

    new_calls is the corpus the new tree was given when it is not the same one. A finding
    then carries the command as the new tree saw it as well, under new_command.
    """
    found = {"tighter": [], "looser": [], "class": [], "message": [], "missing": []}
    for index, call in enumerate(calls):
        before, after = old.get(index), new.get(index)
        seen = {"i": index, "command": call["command"], "cwd": call["cwd"]}
        if new_calls is not None and (new_calls[index]["command"] != call["command"]
                                      or new_calls[index]["cwd"] != call["cwd"]):
            seen["new_command"] = new_calls[index]["command"]
            seen["new_cwd"] = new_calls[index]["cwd"]
        if before is None or after is None:
            found["missing"].append(seen)
            continue
        if before["class"] != after["class"]:
            found["class"].append(dict(seen, old=before["class"], new=after["class"]))
        for name in CONTEXTS:
            was, now = before[name], after[name]
            if was[0] == now[0]:
                if was[1] != now[1]:
                    found["message"].append(dict(seen, context=name, old=was[1], new=now[1]))
                continue
            kind = "tighter" if (was[0] == 0 and now[0] != 0) else (
                "looser" if (was[0] != 0 and now[0] == 0) else "tighter")
            found[kind].append(dict(seen, context=name, old=was, new=now,
                                    old_class=before["class"], new_class=after["class"]))
    return found


def _short(text):
    text = " ".join(str(text).split())
    return text if len(text) <= SHOWN else text[:SHOWN] + " ..."


def _spread(rows):
    """What one tree answered, in counts, so a clean comparison can be seen to have had
    something to compare: how many commands earned each class, and how many each session
    denied."""
    classes, denied = {}, {name: 0 for name in CONTEXTS}
    for row in rows.values():
        key = row["class"] or "no class"
        classes[key] = classes.get(key, 0) + 1
        for name in CONTEXTS:
            if row[name][0] != 0:
                denied[name] += 1
    named = ", ".join("%s %d" % pair for pair in sorted(classes.items(), key=lambda p: -p[1]))
    return "classes: %s; denied: %s" % (
        named, ", ".join("%s session %d" % (name, denied[name]) for name in CONTEXTS))


def report(calls, found, notes, seconds, rows):
    lines = ["%d command(s) replayed in %.0f s" % (len(calls), seconds)]
    for label, note in notes:
        lines.append("  %s tree: %s" % (label, note))
    for label in ("old", "new"):
        lines.append("  %s tree answered, %s" % (label, _spread(rows[label])))
    lines.append("decisions tighter: %d" % len(found["tighter"]))
    lines.append("decisions looser:  %d" % len(found["looser"]))
    lines.append("classes changed:   %d" % len(found["class"]))
    lines.append("same decision, different message: %d" % len(found["message"]))
    if found["missing"]:
        lines.append("commands one tree gave no answer for: %d" % len(found["missing"]))
    # The same findings in counts, by what changed into what, ahead of the commands.
    moves = {}
    for item in found["class"]:
        key = "class %s -> %s" % (item["old"], item["new"])
        moves[key] = moves.get(key, 0) + 1
    for kind in ("tighter", "looser"):
        for item in found[kind]:
            key = "%s in the %s session, class %s -> %s" % (
                kind, item["context"], item["old_class"], item["new_class"])
            moves[key] = moves.get(key, 0) + 1
    for key in sorted(moves):
        lines.append("  %d x %s" % (moves[key], key))
    for kind in ("tighter", "looser"):
        for item in found[kind]:
            lines.append("")
            lines.append("%s in the %s session, command %d: %s"
                         % (kind.upper(), item["context"], item["i"], _short(item["command"])))
            lines.append("  cwd %s" % item["cwd"])
            if "new_command" in item:
                lines.append("  as the new tree was given it, in %s: %s"
                             % (item["new_cwd"], _short(item["new_command"])))
            lines.append("  old: %s %s (class %s)" % (item["old"][0], _short(item["old"][1]),
                                                     item["old_class"]))
            lines.append("  new: %s %s (class %s)" % (item["new"][0], _short(item["new"][1]),
                                                     item["new_class"]))
    for item in found["class"]:
        lines.append("")
        lines.append("CLASS %s -> %s, command %d: %s"
                     % (item["old"], item["new"], item["i"], _short(item["command"])))
    for item in found["message"][:40]:
        lines.append("")
        lines.append("MESSAGE in the %s session, command %d: %s"
                     % (item["context"], item["i"], _short(item["command"])))
        lines.append("  old: %s" % _short(item["old"]))
        lines.append("  new: %s" % _short(item["new"]))
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="replay.py",
        description="Replay a corpus of commands through two trees of the gate and print "
                    "what got tighter and what got looser.")
    parser.add_argument("corpus", nargs="?", help="the JSON lines corpus_from_transcripts.py wrote")
    parser.add_argument("--old", help="the baseline tree, a checkout or its work folder")
    parser.add_argument("--new", help="the changed tree, a checkout or its work folder")
    parser.add_argument("--old-pin", help="a pin file for the old tree, or the word hobby")
    parser.add_argument("--new-pin", help="a pin file for the new tree, or the word hobby")
    parser.add_argument("--home", help="the home folder a hobby pin uses, default the real one")
    parser.add_argument("--jobs", type=int, default=4, help="child processes per tree, default 4")
    parser.add_argument("--limit", type=int, default=None, help="replay only the first N commands")
    parser.add_argument("--lookups", choices=("real", "none", "unmeasured"), default="real",
                        help="how a catalog lookup answers: the real catalog script, or every "
                             "object given the one verdict; default real")
    parser.add_argument("--new-corpus",
                        help="a second corpus for the new tree, the same calls line for line "
                             "with their paths rewritten; default the one corpus for both")
    for side in ("old", "new"):
        parser.add_argument("--%s-run-repo" % side,
                            help="the repository the %s tree's run record names, default an "
                                 "empty folder in the temporary store" % side)
        parser.add_argument("--%s-run-worktree" % side,
                            help="the worktree the %s tree's run record names, default an "
                                 "empty folder in the temporary store" % side)
    parser.add_argument("--report", help="write every finding as JSON here; never in a checkout")
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    for hidden in ("--tree", "--shard", "--results", "--store", "--pin", "--run-repo",
                   "--run-worktree"):
        parser.add_argument(hidden, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        return child(args)
    if not (args.corpus and args.old and args.new):
        parser.error("the corpus, --old and --new are all needed")
    if args.report and inside_a_checkout(args.report) is not None:
        print("refusing to write the report to %s: it is inside the git checkout at %s, and "
              "the report holds commands as they were typed." %
              (args.report, inside_a_checkout(args.report)), file=sys.stderr)
        return 2

    calls = read_corpus(args.corpus, args.limit)
    if not calls:
        raise SystemExit("the corpus at %s holds no shell command" % (args.corpus,))
    new_calls = read_corpus(args.new_corpus, args.limit) if args.new_corpus else None
    if new_calls is not None and len(new_calls) != len(calls):
        raise SystemExit("the two corpora have to hold the same calls line for line, and one "
                         "holds %d and the other %d" % (len(calls), len(new_calls)))
    corpora = {"old": calls, "new": calls if new_calls is None else new_calls}
    trees = {"old": work_folder(args.old), "new": work_folder(args.new)}
    home = Path(args.home) if args.home else Path.home()
    jobs = max(1, min(args.jobs, len(calls)))
    scratch = Path(tempfile.mkdtemp(prefix="work-replay-"))
    started = time.perf_counter()
    try:
        shards = {}
        for label, given in corpora.items():
            shards[label] = []
            for number in range(jobs):
                shard = scratch / ("%s-shard-%d.jsonl" % (label, number))
                with open(shard, "w", encoding="utf-8", newline="\n") as handle:
                    for index in range(number, len(given), jobs):
                        handle.write(json.dumps(dict(given[index], i=index)) + "\n")
                shards[label].append(shard)
        pins = {"old": _pin_file(args.old_pin, home, scratch, "old"),
                "new": _pin_file(args.new_pin, home, scratch, "new")}
        runs = {"old": (args.old_run_repo, args.old_run_worktree),
                "new": (args.new_run_repo, args.new_run_worktree)}
        running = {label: _start_children(label, trees[label], pins[label], shards[label],
                                          scratch, args.lookups, *runs[label])
                   for label in ("old", "new")}
        rows, notes = {}, []
        for label in ("old", "new"):
            rows[label], said = _collect(label, running[label], scratch)
            notes.extend((label, note) for note in said)
        for label in ("old", "new"):
            if runs[label][1]:
                notes.append((label, "its run works in %s" % (runs[label][1],)))
        if new_calls is not None:
            moved = sum(1 for was, now in zip(calls, new_calls) if was != now)
            notes.append(("new", "given its own corpus, in which %d of the %d calls differ"
                          % (moved, len(calls))))
        found = compare(calls, rows["old"], rows["new"], new_calls)
        print(report(calls, found, notes, time.perf_counter() - started, rows))
        if args.report:
            Path(args.report).parent.mkdir(parents=True, exist_ok=True)
            Path(args.report).write_text(json.dumps(
                {"commands": len(calls), "old": str(trees["old"]), "new": str(trees["new"]),
                 "notes": notes, "answered": {label: _spread(rows[label])
                                              for label in ("old", "new")},
                 "found": found}, indent=1), encoding="utf-8")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    changed = found["tighter"] or found["looser"] or found["class"] or found["missing"]
    return 1 if changed else 0


if __name__ == "__main__":
    sys.exit(main())
