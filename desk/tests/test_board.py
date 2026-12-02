import ast
import datetime as dt
import http.client
import json
import os
import threading
import time
from pathlib import Path

import pytest

import board
import dispatch
import screen
import store
import threads
from store import run_record

BOARD_SOURCE = Path(board.__file__).read_text(encoding="utf-8")

# A declaration may run at most a year, so the fixture dates one a month out.
UNTIL = (dt.date.today() + dt.timedelta(days=30)).isoformat()

# Every writer the design names, by the module that owns it.
THREAD_WRITERS = {"use", "open_thread", "close_thread", "adopt", "bind_key", "open_concern",
                  "write_text_atomic", "append_status", "declare_preproduction",
                  "retract_preproduction", "locked"}
RUN_RECORD_WRITERS = {"start", "finish", "set_phase", "set_worktree", "add_baseline",
                      "set_verdict", "touch", "bind_concern", "bind_by", "add_hands",
                      "release_hands", "reask_hands", "request_classes", "set_pending",
                      "clear_pending", "record_desk_session", "sweep", "sweep_dead",
                      "add_preprod_write", "refresh_policy", "_write", "_write_at",
                      "_drop_binding"}
QUALIFIED = {("seen", "save"), ("store", "sweep_dead"), ("approval", "write"),
             ("dispatch", "save_prompt"), ("hands_check", "check"),
             ("preprod_store", "declare"), ("preprod_store", "retract")}
BARE = {"open_thread", "close_thread", "adopt", "bind_key", "sweep_dead", "save_prompt",
        "write_text_atomic", "release_hands", "reask_hands", "set_verdict", "set_phase",
        "bind_concern", "add_baseline", "set_worktree"}
FORBIDDEN_MODULES = {"ado_write", "approval"}


def _chain(node):
    """The dotted names an attribute chain is built from, outermost last."""
    names = []
    while isinstance(node, ast.Attribute):
        names.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        names.append(node.id)
    return list(reversed(names))


def test_board_imports_and_references_no_writer():
    tree = ast.parse(BOARD_SOURCE)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in FORBIDDEN_MODULES:
                    found.append("import %s" % alias.name)
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] in FORBIDDEN_MODULES:
                found.append("from %s import" % node.module)
            for alias in node.names:
                if (alias.name in BARE or alias.name in THREAD_WRITERS
                        or alias.name in RUN_RECORD_WRITERS
                        or alias.name.startswith("append_")):
                    found.append("from %s import %s" % (node.module, alias.name))
        elif isinstance(node, ast.Attribute):
            chain = _chain(node)
            if len(chain) < 2:
                continue
            owner, attr = chain[-2], chain[-1]
            if attr.startswith("append_"):
                found.append(".".join(chain))
            if owner == "threads" and attr in THREAD_WRITERS:
                found.append(".".join(chain))
            if "run_record" in chain[:-1] and attr in RUN_RECORD_WRITERS:
                found.append(".".join(chain))
            if (owner, attr) in QUALIFIED:
                found.append(".".join(chain))
        elif isinstance(node, ast.Name):
            if node.id in BARE or node.id.startswith("append_"):
                found.append(node.id)
    assert found == []
    # A plain text pass as well, so a writer named inside a string or a getattr is caught.
    for word in ("threads.use(", "seen.save", "store.sweep_dead", "approval.write",
                 "dispatch.save_prompt", "bind_key", "open_thread", "close_thread",
                 "threads.adopt", "run_record.start", "run_record.finish", "ado_write"):
        assert word not in BOARD_SOURCE, word


# ---------------------------------------------------------------- the fixture world

TODAY = dt.date.today().isoformat()
NOW = dt.datetime.now().replace(microsecond=0)


def _record(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body, indent=2), encoding="utf-8")


def _world(tmp_path, monkeypatch):
    """A desk root with two concerns, a run store, a registry and nodeterm's status file."""
    monkeypatch.setattr(threads, "DESK_ROOT", tmp_path / "desk")
    monkeypatch.setattr(threads, "_ACTIVE", None)
    runs, finished = tmp_path / "store" / "runs", tmp_path / "store" / "finished"
    monkeypatch.setattr(store, "RUNS_DIR", runs)
    monkeypatch.setattr(store, "FINISHED_DIR", finished)
    monkeypatch.setattr(run_record, "RUNS_DIR", runs)
    monkeypatch.setattr(run_record, "FINISHED_DIR", finished)
    monkeypatch.setattr(board, "REGISTRY_DIR", tmp_path / "registry")
    monkeypatch.setattr(board, "AGENT_STATUS", tmp_path / "nodeterm" / "agent-status.json")
    monkeypatch.setattr(board, "CACHE_DIR", tmp_path / "cache")
    board._RECORD_CACHE.clear()
    board._TEXT_CACHE.clear()

    threads.open_concern("alpha", tmp_path)
    threads.open_thread("94001")
    threads.append_decision("94001", "Pick the cut point.")
    threads.append_blocked("94001", "Waiting on the DBA.")
    threads.open_thread("alpha-slug-thread")
    threads.open_thread("94009")
    threads.close_thread("94009")
    threads.declare_preproduction("sdproddw", "staging", UNTIL, "sandbox")
    dispatch.save_prompt("94001", dt.date.today(), "Build the thing.",
                         at=NOW.replace(hour=9, minute=15))
    approvals = threads.root() / "approvals"
    approvals.mkdir()
    (approvals / "94001-20261103-101010.html").write_text("<p>ask one</p>", encoding="utf-8")
    (approvals / "94001-20261102-090000.html").write_text("<p>older ask</p>", encoding="utf-8")
    threads.open_concern("beta", tmp_path)
    threads.open_thread("94002")
    for path in (tmp_path / "desk" / ".active").glob("*"):
        path.unlink()
    monkeypatch.setattr(threads, "_ACTIVE", None)

    old = (NOW - dt.timedelta(days=1)).isoformat()
    _record(runs / "94001.json", {
        "item": "94001", "phase": "build", "verdict": None, "session": "sess-station",
        "heartbeat": NOW.isoformat(), "started": NOW.isoformat(),
        "pending": {"item": "94001", "class": "prod-write", "command": "x"},
        "hands": [{"where": "Desktop", "task": "read the card", "blocks": True,
                   "since": TODAY},
                  {"where": "Service", "task": "click Update app", "blocks": False,
                   "since": "2026-10-01", "reasked": "2026-10-15"}]})
    _record(runs / "94002.json", {"item": "94002", "phase": "orphaned", "verdict": None,
                                  "heartbeat": old, "started": old})
    (runs / "torn.json").write_text("{not json", encoding="utf-8")
    _record(finished / "finished-94001-20261102-101010-000001.json", {
        "item": "94001", "phase": "done", "hands": [],
        "verdict": {"measurements": [{"name": "rows", "before": 1, "after": 2}]}})
    _record(finished / "finished-94002-20261101-101010-000001.json", {
        "item": "94002", "phase": "done", "hands": [], "verdict": None})

    creation = board._creation_filetime(os.getpid())
    _record(tmp_path / "registry" / ("%d.json" % os.getpid()), {
        "pid": os.getpid(), "sessionId": "sess-alpha-desk",
        "procStart": str(creation) if creation else None, "status": "busy",
        "updatedAt": int(NOW.timestamp() * 1000), "name": "powerbi-a1"})
    _record(tmp_path / "registry" / "1.json", {"sessionId": "sess-beta-desk"})
    _record(run_record._desk_sessions_path(), {"sessions": {
        "sess-alpha-desk": "alpha", "sess-beta-desk": "beta", "sess-gone": "beta"}})
    _record(tmp_path / "nodeterm" / "agent-status.json", {
        "v": 1, "nodes": {"term-a": {"sessionId": "sess-alpha-desk", "updatedAt": 1},
                          "term-s": {"sessionId": "sess-station", "updatedAt": 1}},
        "inbox": {"nodes": {"term-a": {"contextPercent": 41.5}}}})
    return tmp_path


def _snapshot(root):
    found = {}
    for path in sorted(Path(root).rglob("*")):
        if path.is_file():
            found[str(path)] = (path.read_bytes(), path.stat().st_mtime_ns)
    return found


class _Served:
    """A real board server on a free port, for the page, the JSON and the Host check."""

    def __init__(self, tmp_path):
        ado = board.AdoCache(folder=tmp_path / "cache")
        self.board = board.Board(ado=ado, shim_reader=None)
        self.server = board.BoardServer(("127.0.0.1", 0), self.board)
        self.port = self.server.server_port
        self.board.port = self.port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def get(self, path, host=None, method="GET"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.putrequest(method, path, skip_host=True)
        conn.putheader("Host", host or ("localhost:%d" % self.port))
        conn.endheaders()
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp.status, body, resp

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def test_full_build_changes_no_byte_and_no_mtime(tmp_path, monkeypatch):
    root = _world(tmp_path, monkeypatch)
    before = _snapshot(root)
    for name in threads.concerns():
        model = board.build(name)
        text = screen.render_status(model, final=False)
        assert text.startswith("DESK STATUS %s" % name)
    data = board.build_board(ado=board.AdoCache(folder=tmp_path / "cache"))
    json.dumps(data, default=str)
    served = _Served(tmp_path)
    try:
        status, page, _ = served.get("/")
        assert status == 200 and b"Desk board" in page
        status, body, _ = served.get("/api/board")
        assert status == 200
        got = json.loads(body)
        assert sorted(c["concern"] for c in got["concerns"]) == ["alpha", "beta"]
        alpha = next(c for c in got["concerns"] if c["concern"] == "alpha")
        page_url = next(a["url"] for a in alpha["approvals"] if a["pending"])
        status, body, _ = served.get(page_url)
        assert status == 200 and body == b"<p>ask one</p>"
    finally:
        served.close()
    assert _snapshot(root) == before
    assert threads._ACTIVE is None


def test_model_carries_every_section_the_desk_renders(tmp_path, monkeypatch):
    _world(tmp_path, monkeypatch)
    model = board.build("alpha")
    assert set(model) == {"concern", "when", "threads", "returned", "stuck", "swept",
                          "hands", "decisions"}
    keys = [row["key"] for row in model["threads"]]
    assert keys == ["94001", "alpha-slug-thread"]
    first = model["threads"][0]
    assert first["out"].endswith(" 09:15") and first["blocked"] is True
    assert first["status"].startswith("build, heartbeat")
    assert model["threads"][1]["item"] == "alpha-" and model["threads"][1]["status"] == (
        "not dispatched")
    assert [r["item"] for r in model["stuck"]] == ["94001"]
    texts = [d.get("text") or d.get("what") for d in model["decisions"]]
    assert "Pick the cut point." in texts
    assert any(("staging pre-production until %s" % UNTIL) in t for t in texts)
    assert any(t.startswith("AB#94001 keep or drop") for t in texts)
    assert model["swept"] == [board.SWEPT_LINE]


def test_store_pass_filters_match_the_store_module(tmp_path, monkeypatch):
    _world(tmp_path, monkeypatch)
    sp = board.store_pass()
    for keys in (None, ["94001"], ["94002"], ["94001", "94002"]):
        assert board._stuck(sp, keys) == store.stuck(keys)
        assert board._hands(sp, keys) == store.hands(keys)
    cut = NOW - dt.timedelta(days=30)
    assert board._returned(sp, cut, ["94001", "94002"]) == store.returned_since(
        cut, ["94001", "94002"])


def test_liveness_rows_and_sort(tmp_path, monkeypatch):
    _world(tmp_path, monkeypatch)
    data = board.build_board(ado=board.AdoCache(folder=tmp_path / "cache"))
    names = [c["concern"] for c in data["concerns"]]
    alpha = next(c for c in data["concerns"] if c["concern"] == "alpha")
    beta = next(c for c in data["concerns"] if c["concern"] == "beta")
    if os.name == "nt":
        assert alpha["desk"]["state"] == "live"
        assert names == ["alpha", "beta"]
    assert alpha["desk"]["context"] == 41.5 and alpha["desk"]["node"] == "term-a"
    assert {s["state"] for s in beta["desk"]["sessions"]} == {"unknown", "gone"}
    assert beta["desk"]["state"] == "unknown"
    assert alpha["counts"]["pending"] == 1
    assert [a["pending"] for a in alpha["approvals"]] == [True, False]
    assert alpha["stations"][0]["node"] == "term-s"


def test_rebuild_is_skipped_when_nothing_moved(tmp_path, monkeypatch):
    _world(tmp_path, monkeypatch)
    live = board.Board(ado=board.AdoCache(folder=tmp_path / "cache"), shim_reader=None)
    monkeypatch.setattr(board, "_minute", lambda: "fixed")
    monkeypatch.setattr(board, "SIGNATURE_REUSE_SECONDS", 0)
    live.payload()
    live.payload()
    assert live.builds == 1
    _record(store.FINISHED_DIR / "finished-94001-20261103-111111-000001.json",
            {"item": "94001", "phase": "done", "verdict": None})
    live.payload()
    assert live.builds == 2


def test_host_header_is_checked_and_only_get_is_answered(tmp_path, monkeypatch):
    _world(tmp_path, monkeypatch)
    served = _Served(tmp_path)
    try:
        port = served.port
        assert served.get("/", host="127.0.0.1:%d" % port)[0] == 200
        assert served.get("/", host="evil.example:%d" % port)[0] == 403
        assert served.get("/api/board", host="localhost")[0] == 403
        assert served.get("/api/board", host="localhost:%d" % (port + 1))[0] == 403
        for method in ("POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"):
            assert served.get("/api/board", method=method)[0] == 405
        assert served.get("/approvals/alpha/..%2Fconcern.json")[0] == 404
        assert served.get("/approvals/gamma/94001-20261103-101010.html")[0] == 404
    finally:
        served.close()


def test_ado_refresh_survives_system_exit(tmp_path, monkeypatch):
    import ado_read
    cache = board.AdoCache(folder=tmp_path / "cache")

    def refuse():
        raise SystemExit("could not get a token")
    monkeypatch.setattr(ado_read, "token", refuse)
    got, errors = cache.refresh(["94001", "slug"])
    assert got == {} and set(errors) == {"94001"}
    assert "could not get a token" in cache.snapshot()["last"]["error"]
    assert (tmp_path / "cache" / board.ADO_CACHE_NAME).is_file()


def test_signature_is_reused_inside_a_second(tmp_path, monkeypatch):
    _world(tmp_path, monkeypatch)
    live = board.Board(ado=board.AdoCache(folder=tmp_path / "cache"), shim_reader=None)
    calls = []
    real = board.signature
    monkeypatch.setattr(board, "signature", lambda extra=(): calls.append(1) or real(extra))
    first = live.payload_bytes()
    assert live.payload_bytes() is first
    assert len(calls) == 1 and live.builds == 1


def test_payload_names_the_bound_port_and_absolute_targets_are_refused(tmp_path, monkeypatch):
    _world(tmp_path, monkeypatch)
    served = _Served(tmp_path)
    try:
        status, body, _ = served.get("/api/board")
        assert status == 200 and json.loads(body)["port"] == served.port
        assert served.get("http://evil.example/api/board")[0] == 400
        assert board.Handler.timeout == board.REQUEST_TIMEOUT_SECONDS
    finally:
        served.close()


def test_log_lines_carry_no_raw_control_bytes(tmp_path, monkeypatch, capsys):
    _world(tmp_path, monkeypatch)
    served = _Served(tmp_path)
    try:
        served.get("/api/copy-report?route=%1B%5D52%3Bc%3Bx%07%0D%0AFAKE&word=w")
        served.get("/%1B[2J", host="evil.example")
    finally:
        served.close()
    err = capsys.readouterr().err
    assert "copy route=" in err
    assert not any(ch in err for ch in ("\x1b", "\x07", "\r"))
    assert "\nFAKE" not in err


def test_ado_token_is_reused_and_az_runs_quiet(tmp_path, monkeypatch):
    import ado_read
    cache = board.AdoCache(folder=tmp_path / "cache")
    for name in board.AZ_QUIET_ENV:
        monkeypatch.delenv(name, raising=False)
    calls = []

    def token():
        calls.append(dict((k, os.environ.get(k)) for k in board.AZ_QUIET_ENV))
        return "tok"
    monkeypatch.setattr(ado_read, "token", token)
    monkeypatch.setattr(ado_read, "request", lambda url, tok: {"value": []})
    cache.refresh(["94001"])
    cache.refresh(["94001"])
    assert calls == [board.AZ_QUIET_ENV]

    def refuse(url, tok):
        raise SystemExit("HTTP 401")
    monkeypatch.setattr(ado_read, "request", refuse)
    cache.refresh(["94001"])
    cache.refresh(["94001"])
    assert len(calls) == 2


def test_a_request_during_a_rebuild_gets_the_last_board(tmp_path, monkeypatch):
    _world(tmp_path, monkeypatch)
    live = board.Board(ado=board.AdoCache(folder=tmp_path / "cache"), shim_reader=None)
    first = live.payload()
    live.build_lock.acquire()
    try:
        assert live.payload() is first
    finally:
        live.build_lock.release()
    assert live.builds == 1


def test_shim_runs_with_its_temp_folder_in_the_cache(tmp_path, monkeypatch):
    seen = {}

    class Done:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(args, **kwargs):
        seen.update(kwargs.get("env") or {})
        return Done()
    monkeypatch.setenv("NODETERM_CANVAS_CONTROL", "1")
    monkeypatch.setattr(board, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(board, "_shim_path", lambda: Path(board.__file__))
    monkeypatch.setattr(board.subprocess, "run", fake_run)
    board.read_shim_list()
    assert seen.get("TMPDIR") == str(tmp_path / "cache")


# ---------------------------------------------------------------- serve on a held port

def _free_port():
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_probe_on_a_free_port_finds_nothing():
    assert board.probe(_free_port()) is None


def test_second_serve_on_a_running_board_says_so_and_exits_zero(tmp_path, monkeypatch, capsys):
    _world(tmp_path, monkeypatch)
    served = _Served(tmp_path)
    try:
        assert board.probe(served.port) == "board"
        rc = board.main(["serve", "--port", str(served.port), "--no-ado"])
        out, err = capsys.readouterr()
        assert rc == 0
        assert out == "desk board already running at http://localhost:%d/\n" % served.port
        assert "Traceback" not in err
        # The first board still answers, so the second start left it alone.
        assert served.get("/")[0] == 200
    finally:
        served.close()


def test_serve_on_a_port_held_by_another_http_server_exits_one(tmp_path, monkeypatch, capsys):
    import http.server as hs
    monkeypatch.setattr(board, "CACHE_DIR", tmp_path / "cache")

    class Other(hs.BaseHTTPRequestHandler):
        server_version = "other"

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    other = hs.HTTPServer(("127.0.0.1", 0), Other)
    port = other.server_port
    thread = threading.Thread(target=other.serve_forever, daemon=True)
    thread.start()
    try:
        assert board.probe(port) == "other"
        rc = board.main(["serve", "--port", str(port), "--no-ado"])
        out, err = capsys.readouterr()
        assert rc == 1 and out == ""
        assert err.count("\n") == 1 and "not the desk board" in err
    finally:
        other.shutdown()
        other.server_close()


def test_serve_on_a_port_held_by_a_silent_socket_exits_one(tmp_path, monkeypatch, capsys):
    import socket
    monkeypatch.setattr(board, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(board, "PROBE_TIMEOUT_SECONDS", 1)
    # One holder that listens and never answers, one that is bound and never listens.
    for listen in (True, False):
        holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        holder.bind(("127.0.0.1", 0))
        if listen:
            holder.listen(1)
        port = holder.getsockname()[1]
        try:
            rc = board.serve(port, ado_thread=False)
            out, err = capsys.readouterr()
            assert rc == 1 and out == "", listen
            assert err.count("\n") == 1 and "not the desk board" in err, listen
        finally:
            holder.close()


def test_detach_starts_serve_in_a_new_console_holding_no_handle_of_ours(monkeypatch, capsys):
    seen = {}

    class Running:
        def poll(self):
            return None

    def fake_popen(args, **kwargs):
        seen["args"], seen["kwargs"] = args, kwargs
        return Running()
    monkeypatch.setattr(board.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(board, "probe", lambda port, timeout=None: "board")
    assert board.main(["serve", "--port", "47999", "--detach", "--no-ado"]) == 0
    args, kwargs = seen["args"], seen["kwargs"]
    assert args[args.index("--port") + 1] == "47999"
    assert args[args.index("--title") + 1] == board.SERVER_TITLE
    assert "--detach" not in args and "--no-ado" in args
    # No std handle is passed and none is inherited, so a pipe reading the caller closes
    # when the caller exits rather than when the server stops.
    assert kwargs["close_fds"] is True
    assert not {"stdin", "stdout", "stderr"} & set(kwargs)
    assert kwargs["creationflags"] & board.subprocess.CREATE_NEW_CONSOLE
    assert kwargs["startupinfo"].wShowWindow == board._SW_SHOWMINNOACTIVE
    assert "47999" in capsys.readouterr().out


# ---------------------------------------------------------------- launch races and impostors

LAUNCHER = Path(board.__file__).resolve().parent / "launch-board.cmd"


def _record_servers(monkeypatch):
    """Every BoardServer serve() builds, so a test can stop the one that won."""
    made = []

    class Recorded(board.BoardServer):
        serving = False

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)

        def serve_forever(self, *args, **kwargs):
            self.serving = True
            super().serve_forever(*args, **kwargs)
    monkeypatch.setattr(board, "BoardServer", Recorded)
    return made


def _stop_serving(made):
    for server in made:
        if server.serving:
            server.shutdown()
            server.serving = False


class _ThreadChild:
    """Stands in for the detached server process: the real serve() on a real socket, run
    on a thread, with poll() answering as Popen's does."""

    def __init__(self, args):
        self.code = None
        self.port = int(args[args.index("--port") + 1])
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        self.code = board.serve(self.port, ado_thread=False)

    def poll(self):
        return self.code


def _thread_children(monkeypatch):
    children = []

    def fake_popen(args, **kwargs):
        child = _ThreadChild(args)
        children.append(child)
        return child
    monkeypatch.setattr(board.subprocess, "Popen", fake_popen)
    return children


def test_two_detached_starts_racing_a_cold_port_leave_one_board(tmp_path, monkeypatch, capsys):
    _world(tmp_path, monkeypatch)
    made = _record_servers(monkeypatch)
    children = _thread_children(monkeypatch)
    try:
        for _ in range(5):
            port = _free_port()
            results = []
            gate = threading.Barrier(2)

            def start():
                gate.wait()
                results.append(board.detach(port, ado_thread=False, wait=15))
            starts = [threading.Thread(target=start, daemon=True) for _ in range(2)]
            for thread in starts:
                thread.start()
            for thread in starts:
                thread.join(40)
            assert not any(thread.is_alive() for thread in starts), "a start hung past its bound"
            assert results == [0, 0]
            # The start that lost the bind sees the winner's board and exits 0; the winner serves.
            mine = [c for c in children if c.port == port]
            settle = time.monotonic() + 10
            while sum(c.code is None for c in mine) > 1 and time.monotonic() < settle:
                time.sleep(0.05)
            assert sorted(str(c.code) for c in mine) == ["0", "None"]
            serving = [s for s in made if s.serving and s.server_port == port]
            assert len(serving) == 1
            assert board.probe(port) == "board"
            _stop_serving(made)
            for child in mine:
                child.thread.join(10)
            assert all(c.code == 0 for c in mine)
            assert board._port_taken(port) is False
        out, err = capsys.readouterr()
        assert "Traceback" not in err
    finally:
        _stop_serving(made)


def _hold(kind):
    """A socket holding a fresh port the way kind names, listening and silent unless the name
    says bound. Returns the socket and its port."""
    import socket
    family = socket.AF_INET6 if kind.startswith(("any6", "loop6")) else socket.AF_INET
    address = {"any4": "0.0.0.0", "loop4": "127.0.0.1", "any6": "::", "loop6": "::1"}[
        kind.split("-")[0]]
    holder = socket.socket(family, socket.SOCK_STREAM)
    if "exclusive" in kind:
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    if family == socket.AF_INET6 and address == "::":
        holder.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0 if "dual" in kind else 1)
    holder.bind((address, 0))
    if "bound" not in kind:
        holder.listen(5)
    return holder, holder.getsockname()[1]


@pytest.mark.skipif(os.name != "nt", reason="the overlapping bind is a Windows behaviour")
@pytest.mark.parametrize("kind", ["any4", "any4-bound", "any4-exclusive", "any4-exclusive-bound",
                                  "loop4-exclusive", "any6", "any6-dual", "loop6"])
def test_a_port_held_on_an_overlapping_address_is_refused_and_nothing_starts(
        kind, tmp_path, monkeypatch, capsys):
    _world(tmp_path, monkeypatch)
    monkeypatch.setattr(board, "PROBE_TIMEOUT_SECONDS", 1)
    made = _record_servers(monkeypatch)
    children = _thread_children(monkeypatch)
    holder, port = _hold(kind)
    try:
        # Run on a thread, since a serve that wrongly bound beside the holder would never return.
        child = _ThreadChild(["--port", str(port)])
        child.thread.join(15)
        assert child.code == 1, "serve did not refuse a %s holder" % kind
        out, err = capsys.readouterr()
        assert out == "" and err == board._TAKEN_LINE % port
        assert board.probe(port) != "board"
        assert board.main(["probe", "--port", str(port)]) in (1, 3)
        # The launcher reaches serve --detach whenever probe finds nothing on 127.0.0.1.
        assert board.detach(port, ado_thread=False, wait=10) == 1
        out, err = capsys.readouterr()
        # The stand-in child's own line lands here too; a real one goes to its own console.
        assert out == "" and set(err.splitlines(keepends=True)) == {board._TAKEN_LINE % port}
        assert all(c.code == 1 for c in children)
        assert not any(s.serving for s in made)
    finally:
        _stop_serving(made)
        holder.close()


def _impostor(status, body, server="deskboard"):
    import http.server as hs

    class Impostor(hs.BaseHTTPRequestHandler):
        server_version = server
        sys_version = ""

        def do_GET(self):
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    other = hs.HTTPServer(("127.0.0.1", 0), Impostor)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    return other


@pytest.mark.parametrize("status, body, server", [
    (404, b"not found\n", "deskboard"),
    (500, board.IDENTITY, "deskboard"),
    (200, b"<!doctype html><title>Desk Board</title>", "deskboard"),
    (200, board.IDENTITY + b"x", "deskboard"),
    (200, board.IDENTITY, "deskboard-not"),
])
def test_a_holder_with_the_board_header_but_not_the_board_is_refused(
        status, body, server, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(board, "CACHE_DIR", tmp_path / "cache")
    other = _impostor(status, body, server)
    port = other.server_port
    try:
        assert board.probe(port) == "other"
        assert board.main(["probe", "--port", str(port)]) == 1
        assert board.serve(port, ado_thread=False) == 1
        out, err = capsys.readouterr()
        assert out == "" and err == board._TAKEN_LINE % port
    finally:
        other.shutdown()
        other.server_close()


def test_the_board_serves_its_identity_behind_the_host_check(tmp_path, monkeypatch):
    _world(tmp_path, monkeypatch)
    served = _Served(tmp_path)
    try:
        status, body, resp = served.get(board.IDENTITY_PATH)
        assert status == 200 and body == board.IDENTITY
        assert resp.getheader("Server").split()[0] == "deskboard"
        assert served.get(board.IDENTITY_PATH, host="evil.example:%d" % served.port)[0] == 403
        assert board.probe(served.port) == "board"
        assert board.main(["probe", "--port", str(served.port)]) == 0
        assert board.main(["probe", "--port", str(_free_port())]) == 3
    finally:
        served.close()


def _run_launcher(port):
    import subprocess
    env = dict(os.environ, DESKBOARD_PORT=str(port), DESKBOARD_NO_OPEN="1")
    done = subprocess.run(["cmd", "/c", str(LAUNCHER)], env=env, capture_output=True,
                          text=True, timeout=60, stdin=subprocess.DEVNULL)
    return done.returncode, done.stdout + done.stderr


@pytest.mark.skipif(os.name != "nt", reason="launch-board.cmd is a Windows script")
def test_launcher_reuses_the_board_and_refuses_an_impostor_with_one_line(tmp_path, monkeypatch):
    # Neither case reaches serve --detach, so no console is started.
    _world(tmp_path, monkeypatch)
    served = _Served(tmp_path)
    try:
        code, text = _run_launcher(served.port)
        assert code == 0
        assert text.splitlines()[0] == ("Desk board already answering on %d, reusing it."
                                        % served.port)
    finally:
        served.close()
    other = _impostor(200, b"<html>not the board</html>")
    try:
        code, text = _run_launcher(other.server_port)
        assert code == 1
        assert text.strip().splitlines() == [
            "Port %d is answered by something that is not the desk board, so nothing was "
            "started or opened." % other.server_port]
    finally:
        other.shutdown()
        other.server_close()


def test_launcher_and_probe_agree_on_the_exit_codes():
    text = LAUNCHER.read_text(encoding="utf-8")
    assert '"%BOARD_PY%" probe --port %PORT%' in text and "curl" not in text.lower()
    assert board.PROBE_EXIT == {"board": 0, "other": 1, None: 3}
    for code in board.PROBE_EXIT.values():
        assert '"%%FOUND%%"=="%d"' % code in text
    assert "if defined DESKBOARD_NO_OPEN" in text
