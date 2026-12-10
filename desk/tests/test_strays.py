import datetime as dt
import json
import time

import pytest

import strays

UTC = dt.timezone.utc
HOST_PID = 21180
HOST_CREATED = dt.datetime(2026, 11, 9, 17, 24, 12, tzinfo=UTC)
HOST_START_LINE = "2026-11-09T17:24:16.030Z starting pid=%d endpoint=\\\\.\\pipe\\nodeterm-session-host-b26e" % HOST_PID
MB = 1024 * 1024
GB = 1024 * MB


def at(text):
    return dt.datetime.fromisoformat(text).replace(tzinfo=UTC)


def stamp(when):
    return when.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (when.microsecond // 1000)


def proc(pid, ppid, name, created, mb=50, cmd="", busy=False):
    # busy is the CPU sample the real read takes; a fixture process is idle unless it says not.
    return {"pid": pid, "ppid": ppid, "name": name, "created": created,
            "working_set": None if mb is None else int(mb * MB), "cmdline": cmd, "busy": busy}


def base_procs():
    return [proc(4, 0, "System", None, None, None),
            proc(900, 4, "explorer.exe", at("2026-11-01T08:00:00"), 120, "explorer.exe"),
            proc(HOST_PID, 900, "nodeterm-session-host.exe", HOST_CREATED, 80, "nodeterm-session-host.exe")]


class Canvas:
    """A session host with nodes, building the process list and the host log together."""

    def __init__(self):
        self.procs = base_procs()
        self.log = ["2026-11-09T17:24:15.000Z listening pid=%d endpoint=x" % HOST_PID, HOST_START_LINE]
        # The node of the session running the check is always on the canvas it reads.
        self.nodes = ["term-self-00000000 [terminal] the caller \u2014 WORKING"]

    def node(self, node, shell_pid, session_pid, created, cmd, mb=400, attach=True, attach_delay=0.03,
             on_canvas=True, ended_at=None):
        self.procs.append(proc(shell_pid, HOST_PID, "powershell.exe", created, 60,
                               "C:\\WINDOWS\\System32\\WindowsPowerShell\\v1.0\\powershell.EXE"))
        self.procs.append(proc(shell_pid + 1, shell_pid, "conhost.exe", created, 7, "conhost.exe 0x4"))
        if session_pid is not None:
            self.procs.append(proc(session_pid, shell_pid, "claude.exe", created + dt.timedelta(seconds=2), mb, cmd))
        if attach:
            self.log.append("%s attach (cold) name=nt-%s pid=%d" % (
                stamp(created + dt.timedelta(seconds=attach_delay)), node, shell_pid))
        if ended_at is not None:
            self.log.append("%s session ended name=nt-%s exitCode=1" % (stamp(ended_at), node))
        if on_canvas:
            self.nodes.append("%s [terminal] %s \u2014 IDLE" % (node, node))
        return self

    def canvas_text(self):
        return "\n".join(self.nodes) + ("\n" if self.nodes else "")

    def decide(self, own_pid=999999, records=None, memory=None, workspace=None, canvas=None, log=None,
               processes=None, own_node=None, own_session_pid=None, msys=None,
               session_files=None, now=None):
        return strays.decide(
            processes if processes is not None else (self.procs, None),
            canvas if canvas is not None else (self.canvas_text(), None),
            log if log is not None else (sorted(self.log), None),
            records if records is not None else ([], None),
            memory if memory is not None else ({"free": 4 * GB, "total": 16 * GB}, None),
            workspace if workspace is not None else (["PowerBI"], None),
            own_pid, own_node, own_session_pid, msys=msys, session_files=session_files, now=now)


def work_cmd(item, thread="C:/Git/desk/foundations/threads/x/2026-11-18.md"):
    return ('"C:\\Users\\jon.eberly\\.local\\bin\\claude.exe" "/work %s brief: the block headed ## Dispatched 10:02, '
            'starting at line 3, in %s" --permission-mode auto --session-id 11111111-2222-3333-4444-%012d'
            % (item, thread, int(item)))


def desk_cmd(sid):
    return '"C:\\Users\\jon.eberly\\.local\\bin\\claude.exe" --permission-mode auto --session-id %s' % sid


def paste_pids(result):
    if not result["paste"]:
        return []
    assert result["paste"].startswith("taskkill //F //T //PID ")
    return [int(part) for part in result["paste"][len("taskkill //F //T "):].replace("//PID ", "").split()]


def test_the_2026_11_18_shape_puts_seven_strays_on_the_line_and_never_the_live_one():
    c = Canvas()
    base = at("2026-11-17T09:00:00")
    # The desk on the canvas, and this check running inside it.
    c.node("term-desk-00000001", 40216, 8364, base, desk_cmd("524dc214-bd57-4aa6-b7fc-34dd74726d62"))
    c.procs += [proc(70000, 8364, "bash.exe", base + dt.timedelta(hours=5), 10, "bash"),
                proc(70001, 70000, "python.exe", base + dt.timedelta(hours=5), 30, "py strays.py check")]
    # One station still on the canvas.
    c.node("term-stat-00000002", 15368, 9852, base + dt.timedelta(minutes=5), work_cmd(95498))
    # Eight sessions whose nodes left the canvas; the one for 95111 has a live run record.
    off = []
    for i in range(8):
        shell = 50000 + i * 10
        item = 95100 + i * 11
        c.node("term-gone-%04d" % i, shell, shell + 5, base + dt.timedelta(minutes=10 + i),
               work_cmd(item), on_canvas=False)
        off.append((shell, item))
    live_shell = off[1][0]
    records = ([{"item": "95111", "session": "x", "pid": 123, "phase": "build"}], None)
    result = c.decide(own_pid=70001, records=records)
    sessions = [p for p in c.procs if p["name"] == "claude.exe"]
    assert len(sessions) == 10
    assert result["counts"]["own"] == 1
    assert result["counts"]["on_canvas"] == 1
    assert result["counts"]["strays"] == 8
    assert result["counts"]["strays_live"] == 1
    pids = paste_pids(result)
    assert len(pids) == 7
    assert live_shell not in pids
    assert set(pids) == {shell for shell, _ in off} - {live_shell}
    assert 40216 not in pids and 15368 not in pids
    assert result["paste"].startswith("taskkill //F //T //PID ")
    live_row = [r for r in result["strays"] if r["shell_pid"] == live_shell][0]
    assert live_row["live"] is True and "95111" in live_row["live_record"]
    assert result["exit"] == 0


def test_a_session_whose_project_tab_is_closed_is_a_stray():
    c = Canvas()
    c.node("term-here-00000001", 40216, 8364, at("2026-11-18T09:00:00"), desk_cmd("a" * 8 + "-bbbb-cccc-dddd-" + "e" * 12))
    c.node("term-othr-00000002", 30000, 30005, at("2026-11-15T09:00:00"), desk_cmd("b" * 8 + "-bbbb-cccc-dddd-" + "e" * 12),
           on_canvas=False)
    result = c.decide(workspace=(["PowerBI"], None))
    assert [r["shell_pid"] for r in result["strays"]] == [30000]
    assert result["strays"][0]["what"].startswith("session bbbbbbbb")
    assert paste_pids(result) == [30000]


def test_another_open_project_tab_keeps_off_canvas_sessions_off_the_line():
    c = Canvas()
    c.node("term-othr-00000002", 30000, 30005, at("2026-11-15T09:00:00"), work_cmd(95000), on_canvas=False)
    c.node("term-here-00000001", 40216, 8364, at("2026-11-18T09:00:00"), work_cmd(95001))
    result = c.decide(workspace=(["PowerBI", "Cornerstone"], None))
    assert result["strays"] == []
    assert [r["shell_pid"] for r in result["off_screen"]] == [30000]
    assert result["paste"] is None
    assert "1 maybe on another project tab" in result["summary"]


def test_an_unreadable_workspace_keeps_off_canvas_sessions_off_the_line():
    c = Canvas()
    c.node("term-here-00000001", 40216, 8364, at("2026-11-18T09:00:00"), work_cmd(95001))
    c.node("term-othr-00000002", 30000, 30005, at("2026-11-15T09:00:00"), work_cmd(95000), on_canvas=False)
    result = c.decide(workspace=(None, "FileNotFoundError: workspace.json"))
    assert [r["shell_pid"] for r in result["off_screen"]] == [30000]
    assert result["paste"] is None
    assert any(x["part"] == "open projects" for x in result["could_not_check"])


def test_a_node_closed_properly_is_not_a_stray():
    c = Canvas()
    c.node("term-here-00000001", 40216, 8364, at("2026-11-18T09:00:00"), work_cmd(95001))
    created = at("2026-11-18T10:00:00")
    c.log.append("%s attach (cold) name=nt-term-shut-00000003 pid=31000" % stamp(created))
    c.log.append("%s session ended name=nt-term-shut-00000003 exitCode=1" % stamp(created + dt.timedelta(hours=1)))
    result = c.decide()
    assert result["strays"] == [] and result["unknown"] == []
    assert result["paste"] is None
    assert result["sessions_checked"] is True
    assert result["summary"].startswith("strays check: 0 strays (0 live, 0 could not check)")


def test_a_session_ended_line_with_the_process_still_running_is_a_stray():
    c = Canvas()
    created = at("2026-11-18T10:00:00")
    c.node("term-dead-00000004", 32000, 32005, created, work_cmd(95002), ended_at=created + dt.timedelta(hours=1),
           on_canvas=False)
    result = c.decide()
    assert [r["shell_pid"] for r in result["strays"]] == [32000]
    assert "session ended" in result["strays"][0]["why"]
    assert paste_pids(result) == [32000]


def test_a_reused_shell_pid_does_not_match_the_old_attach_line():
    c = Canvas()
    # Node A was attached to pid 33000 at 08:00 and is on the canvas; its shell is gone and an
    # unrelated shell now holds 33000, created at 15:00 with no attach line of its own.
    c.log.append("%s attach (cold) name=nt-term-aaaa-00000005 pid=33000" % stamp(at("2026-11-18T08:00:00")))
    c.nodes.append("term-aaaa-00000005 [terminal] A \u2014 IDLE")
    c.node("term-bbbb-00000006", 33000, 33005, at("2026-11-18T15:00:00"), work_cmd(95003), attach=False,
           on_canvas=False)
    result = c.decide()
    assert result["counts"]["on_canvas"] == 0
    assert [r["shell_pid"] for r in result["unknown"]] == [33000]
    assert result["paste"] is None


def test_a_shell_created_seconds_before_its_attach_line_matches():
    c = Canvas()
    c.node("term-late-00000007", 34000, 34005, at("2026-11-18T12:00:00"), work_cmd(95004), attach_delay=4.5)
    c.node("term-near-00000008", 35000, 35005, at("2026-11-18T12:05:00"), work_cmd(95005), attach_delay=-1.5)
    result = c.decide()
    assert result["counts"]["on_canvas"] == 2
    assert result["strays"] == [] and result["unknown"] == []


def test_r5_d2_an_attach_line_written_before_the_shell_existed_does_not_match():
    c = Canvas()
    c.node("term-prev-00000009", 35100, 35105, at("2026-11-18T12:05:00"), work_cmd(95005), attach_delay=-6)
    result = c.decide()
    assert result["counts"]["on_canvas"] == 0 and [r["shell_pid"] for r in result["unknown"]] == [35100]


def test_an_attach_line_outside_the_window_does_not_match():
    c = Canvas()
    c.node("term-far-00000009", 36000, 36005, at("2026-11-18T12:00:00"), work_cmd(95006), attach_delay=11)
    result = c.decide()
    assert result["counts"]["on_canvas"] == 0
    assert [r["shell_pid"] for r in result["unknown"]] == [36000]


def test_a_host_shell_with_no_attach_line_is_node_unknown_and_off_the_line():
    c = Canvas()
    c.node("term-here-00000001", 40216, 8364, at("2026-11-18T09:00:00"), work_cmd(95001))
    c.node("term-none-00000010", 37000, 37005, at("2026-11-18T11:00:00"), work_cmd(95007), attach=False,
           on_canvas=False)
    result = c.decide()
    assert result["strays"] == []
    assert [r["shell_pid"] for r in result["unknown"]] == [37000]
    assert result["unknown"][0]["node"] is None
    assert result["paste"] is None
    assert result["counts"]["strays"] == 0 and result["counts"]["unknown"] == 1
    lines = strays.render(result)
    assert any(line.startswith("stray, node unknown: shell 37000") for line in lines)


def test_an_attach_line_before_the_running_hosts_start_is_ignored():
    c = Canvas()
    # The host was created at 17:24:12 and wrote its starting line at 17:24:16; an attach line
    # stamped 17:24:14 belongs to the host before it, however close it sits to the shell.
    created = at("2026-11-09T17:24:13")
    c.procs.append(proc(38000, HOST_PID, "powershell.exe", created, 60, "powershell.EXE"))
    c.procs.append(proc(38005, 38000, "claude.exe", created, 300, work_cmd(95008)))
    c.log.append("%s attach (cold) name=nt-term-prev-00000011 pid=38000" % stamp(at("2026-11-09T17:24:14")))
    c.nodes.append("term-prev-00000011 [terminal] prev \u2014 IDLE")
    result = c.decide()
    assert result["counts"]["on_canvas"] == 0
    assert [r["shell_pid"] for r in result["unknown"]] == [38000]


def test_no_starting_line_for_the_running_host_is_could_not_check():
    c = Canvas()
    c.node("term-gone-00000012", 39000, 39005, at("2026-11-18T09:00:00"), work_cmd(95009), on_canvas=False)
    c.log.remove(HOST_START_LINE)
    c.nodes.append("term-xxxx-00009999 [terminal] other \u2014 IDLE")
    result = c.decide()
    assert any("no starting line names the running host pid" in x["reason"] for x in result["could_not_check"])
    assert result["strays"] == [] and result["paste"] is None
    assert not result["summary"].startswith("strays check: 0 strays")


def test_the_callers_own_tree_is_never_a_stray():
    c = Canvas()
    c.node("term-mine-00000013", 41000, 41005, at("2026-11-18T09:00:00"), work_cmd(95010), on_canvas=False)
    c.node("term-here-00000001", 40216, 8364, at("2026-11-18T09:00:00"), work_cmd(95001))
    c.procs += [proc(41100, 41005, "bash.exe", at("2026-11-18T12:00:00"), 10, "bash"),
                proc(41101, 41100, "py.exe", at("2026-11-18T12:00:01"), 10, "py"),
                proc(41102, 41101, "python.exe", at("2026-11-18T12:00:01"), 30, "python strays.py")]
    result = c.decide(own_pid=41102)
    assert result["strays"] == [] and result["unknown"] == []
    assert result["counts"]["own"] == 1
    assert result["paste"] is None


def test_a_parentless_big_grep_is_listed_and_a_small_fsmonitor_is_not():
    c = Canvas()
    c.node("term-here-00000001", 40216, 8364, at("2026-11-18T09:00:00"), work_cmd(95001))
    c.procs += [proc(42000, 777, "grep.exe", at("2026-11-12T09:00:00"), 707, "grep -rn foo C:/Git"),
                proc(42100, 778, "git.exe", at("2026-11-12T09:00:00"), 5, "git fsmonitor--daemon run"),
                proc(42200, 900, "grep.exe", at("2026-11-12T09:00:00"), 300, "grep with a parent"),
                proc(42300, 779, "rg.exe", at("2026-11-12T09:00:00"), 20, "rg small")]
    result = c.decide(msys=({42000: (500, 1)}, None))
    assert [r["pid"] for r in result["orphans"]] == [42000]
    assert paste_pids(result) == [42000]
    assert result["orphans"][0]["cmdline"] == "grep -rn foo C:/Git"
    line = [l for l in strays.render(result) if l.startswith("orphan:")][0]
    assert "pid 42000 grep.exe, 707 MB" in line


def test_a_parent_pid_held_by_a_newer_process_counts_as_gone():
    c = Canvas()
    c.procs += [proc(43000, 900, "node.exe", at("2026-10-01T09:00:00"), 250, "node server.js")]
    result = c.decide()
    assert [r["pid"] for r in result["orphans"]] == [43000]


def test_a_parent_this_login_cannot_read_is_unsure_and_off_the_line():
    c = Canvas()
    c.procs += [proc(44000, 4, "python.exe", at("2026-11-12T09:00:00"), 400, "python capture.py")]
    result = c.decide()
    assert result["orphans"] == []
    assert [r["pid"] for r in result["orphans_unsure"]] == [44000]
    assert result["paste"] is None


def test_an_orphan_command_line_is_cut_at_120_characters():
    c = Canvas()
    c.procs += [proc(45000, 1, "bash.exe", at("2026-11-12T09:00:00"), 200, "x" * 300)]
    result = c.decide(msys=({45000: (501, 1)}, None))
    assert len(result["orphans"][0]["cmdline"]) == 120


def test_an_empty_canvas_read_is_could_not_check_and_never_clean(monkeypatch):
    monkeypatch.delenv("NODETERM_NODE_ID", raising=False)
    c = Canvas()
    c.node("term-gone-00000014", 46000, 46005, at("2026-11-18T09:00:00"), work_cmd(95011), on_canvas=False)
    result = c.decide(canvas=("", None))
    assert any(x["part"] == "canvas" and "NODETERM_NODE_ID unset" in x["reason"] for x in result["could_not_check"])
    assert result["sessions_checked"] is False
    assert result["strays"] == [] and result["paste"] is None
    assert "0 strays" not in result["summary"]
    assert "sessions not checked" in result["summary"]
    assert strays.render(result)[0].startswith("could not check canvas: ")


def test_a_failed_canvas_read_is_could_not_check():
    c = Canvas()
    c.node("term-gone-00000014", 46000, 46005, at("2026-11-18T09:00:00"), work_cmd(95011), on_canvas=False)
    result = c.decide(canvas=(None, "OSError: the shim's list exited 1: unreachable"))
    assert result["sessions_checked"] is False and result["paste"] is None


def test_an_unreadable_log_is_could_not_check_and_never_clean():
    c = Canvas()
    c.node("term-gone-00000015", 47000, 47005, at("2026-11-18T09:00:00"), work_cmd(95012), on_canvas=False)
    result = c.decide(log=(None, "FileNotFoundError: session-host.log"))
    assert any(x["part"] == "host log" for x in result["could_not_check"])
    assert result["sessions_checked"] is False and result["paste"] is None
    assert "0 strays" not in result["summary"]
    result = c.decide(log=(["garbage", ""], None))
    assert any(x["part"] == "host log" for x in result["could_not_check"])
    assert result["sessions_checked"] is False and result["paste"] is None


def test_a_timed_out_process_read_is_could_not_check_and_exit_2():
    c = Canvas()
    result = c.decide(processes=(None, "timed out after 15 s"))
    assert result["exit"] == 2
    assert result["could_not_check"][0] == {"part": "processes", "reason": "timed out after 15 s"}
    assert result["paste"] is None and result["orphans_checked"] is False
    assert "nothing checked" in result["summary"]
    result = c.decide(processes=([], None))
    assert result["exit"] == 2


def test_a_failed_run_record_read_keeps_strays_off_the_line_but_not_orphans():
    c = Canvas()
    c.node("term-gone-00000016", 48000, 48005, at("2026-11-18T09:00:00"), work_cmd(95013), on_canvas=False)
    c.procs += [proc(48500, 1, "grep.exe", at("2026-11-12T09:00:00"), 700, "grep")]
    result = c.decide(records=(None, "ValueError: 1 run record file(s) do not parse: 95013.json"),
                      msys=({48500: (502, 1)}, None))
    assert result["strays"][0]["live"] is None
    assert paste_pids(result) == [48500]
    assert any("open run record: could not check" in line for line in strays.render(result))


def test_a_live_record_matches_by_session_pid_and_by_session_id():
    c = Canvas()
    c.node("term-gone-00000017", 49000, 49005, at("2026-11-18T09:00:00"), desk_cmd("c" * 8 + "-bbbb-cccc-dddd-" + "e" * 12),
           on_canvas=False)
    c.node("term-gone-00000018", 49100, 49105, at("2026-11-18T09:00:00"), desk_cmd("d" * 8 + "-bbbb-cccc-dddd-" + "e" * 12),
           on_canvas=False)
    records = ([{"item": "1", "pid": 49005, "phase": "build"},
                {"item": "2", "session": "DDDDDDDD-bbbb-cccc-dddd-eeeeeeeeeeee", "phase": "spec"}], None)
    result = c.decide(records=records)
    assert all(r["live"] is True for r in result["strays"])
    assert result["paste"] is None


def test_the_console_probe_is_not_a_session_but_a_command_shell_holding_one_is():
    c = Canvas()
    probe = ('powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference = \'Stop\';'
             '$ntUtf8 = New-Object System.Text.UTF8Encoding $false;'
             '$ntIn = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), $ntUtf8);"')
    c.procs += [proc(50500, HOST_PID, "powershell.exe", at("2026-11-18T14:46:27"), 60, probe),
                proc(50501, 50500, "conhost.exe", at("2026-11-18T14:46:27"), 7, "conhost"),
                proc(50600, HOST_PID, "powershell.exe", at("2026-11-18T14:50:00"), 60, "powershell.exe -c x"),
                proc(50605, 50600, "claude.exe", at("2026-11-18T14:50:02"), 300, work_cmd(95014)),
                proc(50700, HOST_PID, "OpenConsole.exe", at("2026-11-18T14:50:00"), 10, "OpenConsole.exe")]
    result = c.decide()
    assert result["counts"]["shells"] == 1
    assert [r["shell_pid"] for r in result["unknown"]] == [50600]


def test_a_shell_with_no_session_child_is_still_checked():
    c = Canvas()
    c.node("term-bare-00000019", 51000, None, at("2026-11-18T09:00:00"), None, on_canvas=False)
    result = c.decide()
    assert result["strays"][0]["what"] == "no session process"
    assert result["strays"][0]["session_pid"] is None
    assert paste_pids(result) == [51000]


def test_no_session_host_is_could_not_check_for_sessions_only():
    result = strays.decide(([proc(4, 0, "System", None, None, None)], None), ("", None), ([], None),
                           ([], None), ({"free": 4 * GB, "total": 16 * GB}, None), (["PowerBI"], None), 1)
    assert result["could_not_check"][0]["part"] == "sessions"
    assert result["exit"] == 0 and result["orphans_checked"] is True


def test_free_memory_above_and_below_the_mark():
    c = Canvas()
    high = c.decide(memory=({"free": int(2.5 * GB), "total": 16 * GB}, None))
    low = c.decide(memory=({"free": int(0.6 * GB), "total": 16 * GB}, None))
    assert high["memory"]["low"] is False and low["memory"]["low"] is True
    assert "memory: 2.5 GB free of 16.0 GB" in strays.render(high)
    assert "memory: 0.6 GB free of 16.0 GB, low" in strays.render(low)
    assert low["summary"].endswith("0.6 GB free, low")
    failed = c.decide(memory=(None, "OSError: no"))
    assert failed["summary"].endswith("memory not checked")


def test_describe_takes_the_work_brief_before_the_session_id():
    info = strays.describe(work_cmd(95498, "C:/Git/desk/foundations/threads/x/2026-11-18.md"))
    assert info["key"] == "95498"
    assert info["what"] == "/work 95498 thread C:/Git/desk/foundations/threads/x/2026-11-18.md"
    assert info["session_id"] == "11111111-2222-3333-4444-000000095498"
    assert strays.describe(desk_cmd("524dc214-bd57-4aa6-b7fc-34dd74726d62"))["what"] == \
        "session 524dc214-bd57-4aa6-b7fc-34dd74726d62"
    assert strays.describe(None)["what"] == "command line unreadable"


def test_parse_canvas_reads_the_shim_rows():
    text = ("term-mwmakl7o-20d8af8e [terminal] Desk foundation \u2014 IDLE\n"
            "term-mwmaome6-8f844464 [terminal] Work 95498 dispatched block \u2014 IDLE\n"
            "Run with no verb to list the current nodes\n")
    assert [r["id"] for r in strays.parse_canvas(text)] == ["term-mwmakl7o-20d8af8e", "term-mwmaome6-8f844464"]


def test_parse_log_line_kinds():
    assert strays.parse_log_line("2026-11-18T15:44:17.847Z attach (cold) name=nt-term-a-b pid=40216")["pid"] == 40216
    assert strays.parse_log_line("2026-11-18T15:44:17.029Z session ended name=nt-term-a-b exitCode=1")["kind"] == "ended"
    assert strays.parse_log_line("2026-11-18T15:44:17.029Z attach (warm) name=nt-term-a-b subscribers=1") is None
    assert strays.parse_log_line(HOST_START_LINE)["pid"] == HOST_PID


def test_the_shim_path_matches_dispatch():
    import dispatch
    assert strays.SHIM == dispatch.SHIM


def test_read_workspace_lists_open_tabs(tmp_path):
    path = tmp_path / "workspace.json"
    path.write_text(json.dumps({"activeProjectId": "p2", "entries": [
        {"id": "p1", "name": "Cornerstone", "closed": True}, {"id": "p2", "name": "PowerBI"},
        {"id": "p3", "name": "Sven", "closed": False}]}), encoding="utf-8")
    assert strays.read_workspace(path)["open"] == ["PowerBI", "Sven"]
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        strays.read_workspace(path)


def test_read_records_refuses_a_corrupt_record(monkeypatch):
    import store
    monkeypatch.setattr(store.run_record, "corrupt_records", lambda: [type("P", (), {"name": "95013.json"})()])
    with pytest.raises(ValueError, match="95013.json"):
        strays.read_records()


def test_main_prints_json_and_lines(monkeypatch, capsys):
    c = Canvas()
    c.node("term-gone-00000020", 52000, 52005, at("2026-11-18T09:00:00"), work_cmd(95015), on_canvas=False)
    reads = ((c.procs, None), (c.canvas_text() or "term-xxxx-00000000 [terminal] x \u2014 IDLE\n", None),
             (sorted(c.log), None), ([], None), ({"free": 4 * GB, "total": 16 * GB}, None), (["PowerBI"], None))
    monkeypatch.setattr(strays, "gather", lambda: reads)
    monkeypatch.setenv("NODETERM_NODE_ID", "term-self-00000000")
    code, hung = strays.main(["check", "--json"])
    doc = json.loads(capsys.readouterr().out)
    assert code == 0 and hung is False
    assert doc["paste"] == "taskkill //F //T //PID 52000"
    code, hung = strays.main(["check"])
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == "taskkill //F //T //PID 52000"
    assert out[0].startswith("stray: shell 52000, session 52005, 400 MB")


# The falsifier's findings of 2026-11-18, one test each.

def test_a_session_whose_shell_is_gone_is_listed_outside_the_host_and_off_the_line():
    c = Canvas()
    c.procs.append(proc(61005, 61000, "claude.exe", at("2026-11-17T09:00:02"), 450, work_cmd(95002)))
    c.log.append("2026-11-17T09:00:00.030Z attach (cold) name=nt-term-gone-00000002 pid=61000")
    c.log.append("2026-11-17T12:00:00.000Z session ended name=nt-term-gone-00000002 exitCode=1")
    result = c.decide()
    assert [r["pid"] for r in result["outside"]] == [61005]
    assert result["paste"] is None
    assert "1 outside the host" in result["summary"]
    assert any(line.startswith("stray, outside the host: session 61005 claude.exe, no shell, 450 MB")
               for line in strays.render(result))


def test_a_shell_left_by_a_previous_host_is_listed_outside_the_host():
    c = Canvas()
    c.procs += [proc(62000, 11111, "powershell.exe", at("2026-11-08T09:00:00"), 60, "powershell.EXE"),
                proc(62005, 62000, "claude.exe", at("2026-11-08T09:00:02"), 420, work_cmd(95003))]
    result = c.decide()
    assert [(r["pid"], r["shell_pid"]) for r in result["outside"]] == [(62005, 62000)]
    assert result["paste"] is None


def test_a_session_under_a_living_terminal_is_not_outside():
    c = Canvas()
    c.procs += [proc(63000, 900, "powershell.exe", at("2026-11-18T08:00:00"), 60, "powershell.EXE"),
                proc(63005, 63000, "claude.exe", at("2026-11-18T08:00:02"), 420, work_cmd(95004))]
    assert c.decide()["outside"] == []


def test_zero_open_project_tabs_is_unproven_and_off_the_line():
    c = Canvas()
    c.node("term-othr-00000002", 30000, 30005, at("2026-11-15T09:00:00"), work_cmd(95000), on_canvas=False)
    result = c.decide(workspace=([], None))
    assert result["strays"] == [] and [r["shell_pid"] for r in result["off_screen"]] == [30000]
    assert result["paste"] is None
    assert any(x["part"] == "open projects" for x in result["could_not_check"])


def test_a_session_directly_under_the_host_is_matched_by_its_own_pid():
    c = Canvas()
    created = at("2026-11-18T09:00:00")
    c.procs += [proc(64000, HOST_PID, "claude.exe", created, 400, desk_cmd("2184" + "a" * 4 + "-bbbb-cccc-dddd-" + "e" * 12)),
                proc(64010, 64000, "node.exe", created + dt.timedelta(seconds=5), 80, "node mcp-server.js")]
    c.log.append("%s attach (cold) name=nt-term-dirc-00000021 pid=64000" % stamp(created))
    result = c.decide(records=([{"item": "95498x", "pid": 64000, "session": "other", "phase": "build"}], None))
    row = result["strays"][0]
    assert row["session_pid"] == 64000 and row["live"] is True
    assert result["paste"] is None


def test_the_callers_node_is_own_when_the_pid_walk_breaks():
    c = Canvas()
    # bash -c leaves py.exe under a bash whose parent has exited, so the walk from the
    # check's own pid never reaches the caller's shell.
    c.node("term-self-00000000", 40216, 8364, at("2026-11-18T09:00:00"), work_cmd(95001), on_canvas=False)
    c.procs += [proc(70000, 9024, "bash.exe", at("2026-11-18T12:00:00"), 10, "bash"),
                proc(70001, 70000, "py.exe", at("2026-11-18T12:00:00"), 10, "py"),
                proc(70002, 70001, "python.exe", at("2026-11-18T12:00:00"), 30, "python strays.py")]
    c.nodes = ["term-xxxx-00000001 [terminal] other \u2014 IDLE"]
    without = c.decide(own_pid=70002)
    assert 40216 in paste_pids(without)
    c.nodes.append("term-self-00000000 [terminal] the caller \u2014 WORKING")
    result = c.decide(own_pid=70002, own_node="term-self-00000000")
    assert result["counts"]["own"] == 1
    assert result["paste"] is None


def test_a_canvas_without_the_callers_node_is_could_not_check():
    c = Canvas()
    c.node("term-here-00000001", 40216, 8364, at("2026-11-18T09:00:00"), work_cmd(95001))
    c.node("term-othr-00000002", 30000, 30005, at("2026-11-15T09:00:00"), work_cmd(95000), on_canvas=False)
    result = c.decide(own_node="term-mine-00009999")
    assert any(x["part"] == "canvas" and "own node" in x["reason"] for x in result["could_not_check"])
    assert result["sessions_checked"] is False and result["paste"] is None


def test_record_keys_survive_a_space_after_ab_and_trailing_punctuation():
    c = Canvas()
    cmd = '"claude.exe" "/work 95498, brief in C:/Git/desk/x.md"'
    c.node("term-gone-00000022", 65000, 65005, at("2026-11-18T09:00:00"), cmd, on_canvas=False)
    result = c.decide(records=([{"item": "AB# 95498", "phase": "build"}], None))
    assert result["strays"][0]["live"] is True and result["paste"] is None


def test_read_records_keeps_paused_and_orphaned_records(monkeypatch):
    import store
    store.run_record.RECORD_DIR.mkdir(parents=True, exist_ok=True)
    recs = [{"item": "1", "phase": "paused"}, {"item": "2", "phase": "orphaned"}, {"item": "3", "phase": "done"},
            {"item": "4", "phase": "build"}]
    monkeypatch.setattr(store.run_record, "corrupt_records", lambda: [])
    monkeypatch.setattr(store.run_record, "load_all", lambda: recs)
    assert [r["item"] for r in strays.read_records()] == ["1", "2", "4"]


def test_gather_shares_one_deadline_across_hung_reads(monkeypatch):
    monkeypatch.setattr(strays, "READ_TIMEOUT", 0.5)
    started = time.monotonic()
    reads = strays.gather([lambda: time.sleep(5)] * 3 + [lambda: 1, lambda: 1 / 0, lambda: "ok"])
    assert time.monotonic() - started < 1.5
    assert [err.startswith("timed out") for _, err in reads[:3]] == [True, True, True]
    assert reads[3] == (1, None) and reads[4][1].startswith("ZeroDivisionError") and reads[5] == ("ok", None)


def test_read_log_drops_a_byte_order_mark(tmp_path):
    path = tmp_path / "session-host.log"
    path.write_bytes(b"\xef\xbb\xbf" + HOST_START_LINE.encode("utf-8") + b"\r\n")
    assert strays.parse_log_line(strays.read_log(path)[0])["pid"] == HOST_PID


# The desk falsifier's findings on dfa17d41, one test each, named for the finding.

SID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def _gone_node(c, cmd, shell=66000, node="term-gone-00000066"):
    c.node(node, shell, shell + 5, at("2026-11-18T09:00:00"), cmd, on_canvas=False)
    return shell


@pytest.mark.parametrize("switch", ["--resume %s" % SID, "-r %s" % SID, "--resume=%s" % SID, '--resume "%s"' % SID])
def test_critical1_a_resumed_session_is_named_by_its_record(switch):
    c = Canvas()
    shell = _gone_node(c, '"claude.exe" %s --permission-mode auto' % switch)
    result = c.decide(records=([{"item": "9", "phase": "build", "pid": 1, "session": SID.upper()}], None))
    assert result["strays"][0]["live"] is True
    assert result["paste"] is None or shell not in paste_pids(result)


def test_critical1_a_session_with_no_id_is_could_not_check_while_any_record_is_open():
    c = Canvas()
    _gone_node(c, '"claude.exe" --continue --permission-mode auto')
    result = c.decide(records=([{"item": "9", "phase": "paused", "pid": 1, "session": "z"}], None))
    row = result["strays"][0]
    assert row["live"] is None and result["paste"] is None
    assert result["counts"]["strays_unidentified"] == 1
    assert "has no single session id on its command line and in a readable session file" in strays.render(result)[0]
    # With no open record at all, nothing can name it, so it is proven.
    assert paste_pids(c.decide(records=([], None))) == [66000]


def _restarted_own_node(c):
    own = "term-self-00000000"
    t0 = at("2026-11-18T09:00:00")
    # The scene's own node row is already on the canvas. The old shell attached, the node was
    # restarted in place (ended, then a new cold attach), and the old shell survived.
    c.node("old", 67000, 67005, t0, work_cmd(95020), attach=False, on_canvas=False)
    c.log.append("%s attach (cold) name=nt-%s pid=67000" % (stamp(t0), own))
    c.log.append("%s session ended name=nt-%s exitCode=1" % (stamp(t0 + dt.timedelta(hours=1)), own))
    t1 = t0 + dt.timedelta(hours=1, seconds=1)
    c.node("new", 68000, 68005, t1, work_cmd(95021), attach=False, on_canvas=False)
    c.log.append("%s attach (cold) name=nt-%s pid=68000" % (stamp(t1), own))
    return own


def test_critical2_an_own_node_restarted_in_place_leaves_the_old_shell_unproven_by_node():
    c = Canvas()
    own = _restarted_own_node(c)
    result = c.decide(own_pid=999999, own_node=own)
    assert result["counts"]["own"] == 1
    assert [r["shell_pid"] for r in result["superseded"]] == [67000]
    assert result["paste"] is None


def test_critical2_an_own_node_restarted_in_place_leaves_the_old_shell_unproven_by_pid_walk():
    c = Canvas()
    own = _restarted_own_node(c)
    result = c.decide(own_pid=68005, own_node=own)
    assert result["counts"]["own"] == 1
    assert [r["shell_pid"] for r in result["superseded"]] == [67000]
    assert result["paste"] is None


def test_critical3_two_cold_attaches_for_one_node_supersede_the_old_shell():
    c = Canvas()
    t0 = at("2026-11-18T09:00:00")
    c.node("term-twin-00000069", 69000, 69005, t0, work_cmd(95022))
    t1 = t0 + dt.timedelta(minutes=5)
    c.node("term-twin-00000069", 69100, 69105, t1, work_cmd(95023), on_canvas=False)
    result = c.decide()
    assert result["counts"]["on_canvas"] == 1
    assert [r["shell_pid"] for r in result["superseded"]] == [69000]
    assert "names shell 69100" in result["superseded"][0]["why"]
    assert result["paste"] is None


def test_critical4_a_session_under_a_parentless_bash_is_outside_the_host():
    c = Canvas()
    c.procs += [proc(70500, 4321, "bash.exe", at("2026-11-18T09:00:00"), 30, "bash"),
                proc(70505, 70500, "claude.exe", at("2026-11-18T09:00:02"), 400, work_cmd(95024))]
    result = c.decide(msys=({70500: (503, 1)}, None))
    assert [(r["pid"], r["shell_pid"], r["unsure"]) for r in result["outside"]] == [(70505, 70500, False)]
    assert result["paste"] is None


def test_critical4_an_agent_node_under_a_parentless_powershell_is_outside_the_host():
    c = Canvas()
    c.procs += [proc(70600, 4321, "powershell.exe", at("2026-11-18T09:00:00"), 30, "powershell"),
                proc(70605, 70600, "node.exe", at("2026-11-18T09:00:02"), 400,
                     "node C:/Users/x/AppData/Roaming/npm/node_modules/@openai/codex/bin/codex.js")]
    result = c.decide()
    assert [(r["pid"], r["unsure"]) for r in result["outside"]] == [(70605, False)]


def test_critical4_an_agent_node_with_its_parent_gone_is_outside_and_never_an_orphan():
    c = Canvas()
    c.procs += [proc(70700, 4321, "node.exe", at("2026-11-18T09:00:00"), 400,
                     "node C:/npm/node_modules/@google/gemini-cli/dist/index.js")]
    result = c.decide()
    assert [r["pid"] for r in result["outside"]] == [70700]
    assert result["orphans"] == [] and result["paste"] is None


def test_critical4_a_plain_node_under_ownerless_shells_is_unsure_and_not_a_session():
    c = Canvas()
    c.procs += [proc(70800, 4321, "cmd.exe", at("2026-11-18T09:00:00"), 30, "cmd"),
                proc(70805, 70800, "node.exe", at("2026-11-18T09:00:02"), 300, "node server.js")]
    result = c.decide()
    assert [(r["pid"], r["unsure"]) for r in result["outside"]] == [(70805, True)]
    assert "1 outside the host (1 unsure)" in result["summary"]
    assert result["paste"] is None


def test_critical4_a_plain_node_with_its_parent_gone_is_an_orphan_and_not_a_session():
    c = Canvas()
    c.procs += [proc(70900, 4321, "node.exe", at("2026-11-18T09:00:00"), 300, "node server.js"),
                proc(70950, 4322, "node.exe", at("2026-11-18T09:00:00"), 20, "node small.js")]
    result = c.decide()
    assert result["outside"] == []
    assert [r["pid"] for r in result["orphans"]] == [70900]


def test_critical4_a_session_under_a_living_non_shell_owner_is_not_outside():
    c = Canvas()
    c.procs += [proc(71000, 900, "mintty.exe", at("2026-11-18T09:00:00"), 30, "mintty"),
                proc(71001, 71000, "bash.exe", at("2026-11-18T09:00:00"), 30, "bash"),
                proc(71005, 71001, "claude.exe", at("2026-11-18T09:00:02"), 400, work_cmd(95025)),
                proc(71010, 71005, "node.exe", at("2026-11-18T09:00:05"), 120, "node mcp-server.js")]
    assert c.decide()["outside"] == []


def test_major1_the_own_shell_is_found_from_the_session_pid_when_the_walk_breaks():
    c = Canvas()
    c.node("term-self-00000000", 40216, 8364, at("2026-11-18T09:00:00"), work_cmd(95001), attach=False)
    # MSYS bash under a nested bash -c: the walk from the check stops at a gone parent pid.
    c.procs += [proc(72000, 33976, "bash.exe", at("2026-11-18T12:00:00"), 10, "bash"),
                proc(72001, 72000, "py.exe", at("2026-11-18T12:00:00"), 10, "py"),
                proc(72002, 72001, "python.exe", at("2026-11-18T12:00:00"), 30, "python strays.py")]
    broken = c.decide(own_pid=72002, own_node="term-self-00000000")
    assert [r["shell_pid"] for r in broken["unknown"]] == [40216]
    result = c.decide(own_pid=72002, own_node="term-self-00000000", own_session_pid=8364)
    assert result["counts"]["own"] == 1 and result["unknown"] == []


def test_major1_a_session_pid_newer_than_the_check_is_not_trusted():
    c = Canvas()
    c.node("term-gone-00000073", 73000, 73005, at("2026-11-18T13:00:00"), work_cmd(95026), on_canvas=False)
    c.procs.append(proc(73100, 900, "python.exe", at("2026-11-18T12:00:00"), 30, "python strays.py"))
    result = c.decide(own_pid=73100, own_session_pid=73005)
    assert [r["shell_pid"] for r in result["strays"]] == [73000]


def test_minor_seven_fraction_digits_keep_the_ended_line():
    line = "2026-11-18T09:00:00.1234567Z session ended name=nt-term-a-b exitCode=1"
    ev = strays.parse_log_line(line)
    assert ev["kind"] == "ended" and ev["time"].microsecond == 123456
    c = Canvas()
    t0 = at("2026-11-18T09:00:00")
    c.node("term-gone-00000074", 74000, 74005, t0, work_cmd(95027), on_canvas=False)
    c.log.append("2026-11-18T10:00:00.1234567Z session ended name=nt-term-gone-00000074 exitCode=1")
    result = c.decide()
    assert [r["shell_pid"] for r in result["strays"]] == [74000]


def test_minor_a_no_exit_command_session_shell_is_checked_and_only_the_real_probe_skipped():
    c = Canvas()
    c.procs.append(proc(75000, HOST_PID, "powershell.exe", at("2026-11-18T09:00:00"), 30,
                        "powershell.exe -NoExit -Command claude"))
    c.log.append("%s attach (cold) name=nt-term-gone-00000075 pid=75000" % stamp(at("2026-11-18T09:00:00")))
    result = c.decide()
    assert [r["shell_pid"] for r in result["strays"]] == [75000]
    assert result["strays"][0]["what"] == "no session process"


def test_minor_bracketed_rows_that_are_not_node_rows_do_not_count_as_nodes():
    text = ("open-node [--kind <k>] opens a node\nterm-a1 [error] endpoint stale\n"
            "term-mwmakl7o-20d8af8e [error] endpoint stale\n")
    assert strays.parse_canvas(text) == []
    c = Canvas()
    _gone_node(c, work_cmd(95028))
    result = c.decide(canvas=(text, None))
    assert result["sessions_checked"] is False and result["paste"] is None


def test_minor_decide_reads_its_identity_from_arguments_not_the_environment(monkeypatch):
    monkeypatch.delenv("NODETERM_NODE_ID", raising=False)
    c = Canvas()
    result = c.decide(canvas=("", None), own_node="term-self-00000000")
    reason = [x["reason"] for x in result["could_not_check"] if x["part"] == "canvas"][0]
    assert "unset" not in reason
    monkeypatch.setenv("NODETERM_NODE_ID", "term-self-00000000")
    result = c.decide(canvas=("", None))
    reason = [x["reason"] for x in result["could_not_check"] if x["part"] == "canvas"][0]
    assert "NODETERM_NODE_ID unset" in reason


def test_minor_the_skill_closes_a_node_with_the_node_flag(monkeypatch):
    import re
    from pathlib import Path
    import closeout
    desk = Path(strays.__file__).parent
    said = (desk / "SKILL.md").read_text(encoding="utf-8")
    # SKILL.md and every reference file a trigger line in it names, in the order named.
    named = dict.fromkeys(re.findall(r"`reference/([A-Za-z0-9_-]+\.md)`", said))
    text = "\n\n".join([said] + [(desk / "reference" / name).read_text(encoding="utf-8")
                                  for name in named])
    # The close line is built in closeout now, and the skill only names the call.
    assert "closeout.py close-line <key> --listing" in text
    assert "close <node id>" not in text
    monkeypatch.setattr(closeout, "SHIM", "C:/shim/nodeterm.sh")
    assert closeout.close_line("term-a-00000001").endswith(" close --node term-a-00000001")


def test_minor_the_unused_bounded_helper_is_gone():
    assert not hasattr(strays, "bounded")


def test_minor_json_lists_every_classified_shell_with_its_class():
    c = Canvas()
    c.node("term-here-00000001", 40216, 8364, at("2026-11-18T09:00:00"), work_cmd(95001))
    c.node("term-gone-00000076", 76000, 76005, at("2026-11-18T09:00:00"), work_cmd(95029), on_canvas=False)
    c.node("term-none-00000077", 77000, 77005, at("2026-11-18T09:00:00"), work_cmd(95030), attach=False,
           on_canvas=False)
    c.procs += [proc(78000, 8364, "python.exe", at("2026-11-18T12:00:00"), 30, "python strays.py")]
    doc = json.loads(strays.render_json(c.decide(own_pid=78000)))
    classes = {row["shell_pid"]: (row["class"], row["node"]) for row in doc["shells"]}
    assert classes == {40216: ("own", "term-here-00000001"), 76000: ("strays", "term-gone-00000076"),
                       77000: ("unknown", None)}
    assert all(row["reason"] for row in doc["shells"])


def test_minor_the_canvas_child_is_stopped_when_the_read_runs_past_its_limit(monkeypatch, tmp_path):
    script = tmp_path / "slow_list.sh"
    script.write_text("sleep 4\n", encoding="utf-8")
    monkeypatch.setattr(strays, "SHIM", str(script))
    monkeypatch.setattr(strays, "READ_TIMEOUT", 2)
    with pytest.raises(TimeoutError):
        strays.read_canvas()
    child = strays._CANVAS_CHILD["proc"]
    assert child.wait(timeout=5) is not None


def test_minor_main_stops_a_canvas_child_still_running_at_the_deadline():
    import subprocess
    child = subprocess.Popen(["sh", "-c", "sleep 4"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    strays._CANVAS_CHILD["proc"] = child
    strays.stop_canvas_child()
    assert child.wait(timeout=5) is not None


# Findings of the builder's falsifier, round 1 of the fix round, one test each.

GIT_GREP = '"C:\\Program Files\\Git\\usr\\bin\\grep.exe" -c b'


def test_r1_d1_a_live_git_bash_grep_with_a_gone_windows_parent_is_not_an_orphan():
    c = Canvas()
    c.procs += [proc(80000, 900, "bash.exe", at("2026-11-18T12:00:00"), 10, "bash"),
                proc(80100, 27596, "grep.exe", at("2026-11-18T12:00:01"), 134, GIT_GREP)]
    msys = ({80000: (1893, 1), 80100: (1900, 1893)}, None)
    result = c.decide(msys=msys)
    assert result["orphans"] == [] and result["orphans_unsure"] == [] and result["paste"] is None


def test_r1_d1_a_git_bash_grep_whose_msys_parent_is_gone_is_an_orphan():
    c = Canvas()
    c.procs.append(proc(80100, 27596, "grep.exe", at("2026-11-12T12:00:01"), 707, GIT_GREP))
    result = c.decide(msys=({80100: (1900, 1)}, None))
    assert [r["pid"] for r in result["orphans"]] == [80100]
    assert paste_pids(result) == [80100]


def test_r1_d1_a_git_bash_grep_is_unsure_when_ps_could_not_be_read():
    c = Canvas()
    c.procs.append(proc(80100, 27596, "grep.exe", at("2026-11-12T12:00:01"), 707, GIT_GREP))
    result = c.decide(msys=(None, "OSError: ps -W exited 1"))
    assert [r["pid"] for r in result["orphans_unsure"]] == [80100]
    assert result["paste"] is None
    assert any(x["part"] == "Git Bash parents" for x in result["could_not_check"])


def test_r1_d1_the_callers_own_grep_under_its_msys_bash_is_own():
    c = Canvas()
    c.node("term-self-00000000", 40216, 8364, at("2026-11-18T09:00:00"), work_cmd(95001))
    c.procs += [proc(80200, 8364, "bash.exe", at("2026-11-18T12:00:00"), 10, "bash"),
                proc(80201, 99999, "python.exe", at("2026-11-18T12:00:01"), 30, "python strays.py"),
                proc(80202, 99998, "grep.exe", at("2026-11-18T12:00:01"), 150, GIT_GREP)]
    msys = ({80200: (10, 1), 80202: (12, 10)}, None)
    result = c.decide(own_pid=80201, own_session_pid=8364, msys=msys)
    assert result["orphans"] == [] and result["paste"] is None


def test_r1_d2_an_outside_session_whose_parent_pid_a_service_now_holds_is_unsure():
    c = Canvas()
    c.procs += [proc(81000, 4, "svchost.exe", None, None, None),
                proc(81001, 81000, "claude.exe", at("2026-11-17T09:00:00"), 350, work_cmd(90000))]
    result = c.decide()
    assert [(r["pid"], r["unsure"]) for r in result["outside"]] == [(81001, True)]
    assert result["paste"] is None


def test_r1_d2_a_shell_from_an_old_host_whose_pid_a_service_holds_is_unsure():
    c = Canvas()
    c.procs += [proc(81100, 4, "WmiPrvSE.exe", None, None, None),
                proc(81101, 81100, "powershell.exe", at("2026-11-08T09:00:00"), 30, "powershell"),
                proc(81102, 81101, "claude.exe", at("2026-11-08T09:00:02"), 350, work_cmd(90001))]
    result = c.decide()
    assert [(r["pid"], r["shell_pid"], r["unsure"]) for r in result["outside"]] == [(81102, 81101, True)]


def test_r1_d3_every_agent_cli_the_canvas_launches_is_a_session():
    for name, cmd in (("opencode.exe", "opencode"), ("grok.exe", "grok"), ("copilot.exe", "copilot"),
                      ("cursor-agent.exe", "cursor-agent"), ("antigravity.exe", "antigravity")):
        c = Canvas()
        c.procs += [proc(82000, 99999, "powershell.exe", at("2026-11-18T09:00:00"), 30, "powershell"),
                    proc(82001, 82000, name, at("2026-11-18T09:00:02"), 250, cmd)]
        result = c.decide()
        assert [(r["pid"], r["unsure"]) for r in result["outside"]] == [(82001, False)], name


def test_r1_d3_a_grok_node_with_its_parent_gone_is_outside_and_not_an_orphan():
    c = Canvas()
    c.procs.append(proc(82100, 99998, "node.exe", at("2026-11-18T09:00:00"), 260,
                        r'"node.exe" C:\Users\x\AppData\Roaming\npm\node_modules\@vibe-kit\grok-cli\dist\index.js'))
    result = c.decide()
    assert [r["pid"] for r in result["outside"]] == [82100]
    assert result["orphans"] == [] and result["paste"] is None


def test_r1_d3_any_process_directly_under_ownerless_shells_is_unsure():
    c = Canvas()
    c.procs += [proc(82200, 99999, "pwsh.exe", at("2026-11-18T09:00:00"), 30, "pwsh"),
                proc(82201, 82200, "some-new-agent.exe", at("2026-11-18T09:00:02"), 250, "some-new-agent")]
    result = c.decide()
    assert [(r["pid"], r["unsure"]) for r in result["outside"]] == [(82201, True)]


def test_r1_d3_a_parentless_node_with_an_unreadable_command_line_is_an_unsure_orphan():
    c = Canvas()
    c.procs.append(proc(82300, 99998, "node.exe", at("2026-11-18T09:00:00"), 260, None))
    result = c.decide()
    assert [r["pid"] for r in result["orphans_unsure"]] == [82300] and result["paste"] is None


def _filetime_ticks(when):
    return int((when - dt.datetime(1601, 1, 1, tzinfo=UTC)) / dt.timedelta(microseconds=1)) * 10


def test_r1_d4_a_work_key_alone_does_not_rule_out_a_record_named_by_session_id():
    c = Canvas()
    shell = 83000
    c.node("term-gone-00000083", shell, shell + 5, at("2026-11-18T09:00:00"), '"claude.exe" "/work 95498 brief"',
           on_canvas=False)
    recs = ([{"item": "95727", "phase": "build", "pid": None, "session": "9f9f9f9f-0000-1111-2222-333333333333"}], None)
    result = c.decide(records=recs)
    assert result["strays"][0]["live"] is None and result["paste"] is None
    created = at("2026-11-18T09:00:02")
    files = ({shell + 5: ("9f9f9f9f-0000-1111-2222-333333333333", _filetime_ticks(created))}, None)
    assert c.decide(records=recs, session_files=files)["strays"][0]["live"] is True
    other = ({shell + 5: ("11111111-0000-1111-2222-333333333333", _filetime_ticks(created))}, None)
    result = c.decide(records=recs, session_files=other)
    assert result["strays"][0]["live"] is False and paste_pids(result) == [shell]


def test_r1_d4_a_session_file_for_a_reused_pid_is_not_believed():
    c = Canvas()
    c.node("term-gone-00000083", 83000, 83005, at("2026-11-18T09:00:00"), '"claude.exe" --continue', on_canvas=False)
    recs = ([{"item": "1", "phase": "build", "session": "9f9f9f9f-0000-1111-2222-333333333333"}], None)
    stale = ({83005: ("11111111-0000-1111-2222-333333333333", _filetime_ticks(at("2026-11-10T09:00:00")))}, None)
    assert c.decide(records=recs, session_files=stale)["strays"][0]["live"] is None


@pytest.mark.parametrize("row", ["term-live-00000084 [gpt5-agent] station",
                                 "  - term-live-00000084 [claude] station",
                                 "\x1b[32mterm-live-00000084 [terminal] station\x1b[0m",
                                 "term-live-00000084 [error] endpoint stale"])
def test_r1_d5_any_node_id_in_the_canvas_text_counts_as_present(row):
    c = Canvas()
    c.node("term-live-00000084", 84000, 84005, at("2026-11-18T09:00:00"), work_cmd(95031), on_canvas=False)
    c.nodes.append(row)
    result = c.decide()
    assert result["counts"]["on_canvas"] == 1 and result["paste"] is None


def test_r1_d6_an_ended_line_for_a_node_still_on_the_canvas_is_unproven():
    c = Canvas()
    t0 = at("2026-11-18T09:00:00")
    c.node("term-live-00000085", 85000, 85005, t0, work_cmd(95032), ended_at=t0 + dt.timedelta(seconds=1))
    result = c.decide()
    assert [r["shell_pid"] for r in result["unproven"]] == [85000]
    assert result["strays"] == [] and result["paste"] is None
    assert "1 unproven" in result["summary"]


def test_r1_d7_every_session_under_a_shell_is_checked_against_the_records():
    c = Canvas()
    c.node("term-gone-00000086", 86000, 86005, at("2026-11-18T09:00:00"), work_cmd(95100), on_canvas=False)
    c.procs.append(proc(86006, 86000, "claude.exe", at("2026-11-18T09:01:00"), 300, desk_cmd(SID)))
    result = c.decide(records=([{"item": "95200", "phase": "build", "pid": 86006}], None))
    assert result["strays"][0]["live"] is True and result["paste"] is None


def test_r1_d8_a_shell_under_the_hosts_console_is_classified():
    c = Canvas()
    t0 = at("2026-11-18T09:00:00")
    c.procs += [proc(87000, HOST_PID, "OpenConsole.exe", t0, 10, "OpenConsole.exe"),
                proc(87001, 87000, "powershell.exe", t0, 60, "powershell.EXE"),
                proc(87002, 87001, "claude.exe", t0 + dt.timedelta(seconds=2), 300, work_cmd(95033))]
    c.log.append("%s attach (cold) name=nt-term-gone-00000087 pid=87001" % stamp(t0))
    result = c.decide()
    assert [r["shell_pid"] for r in result["strays"]] == [87001]


def test_r1_d9_a_far_future_ended_line_neither_crashes_nor_counts():
    c = Canvas()
    t0 = at("2026-11-18T09:00:00")
    c.node("term-gone-00000088", 88000, 88005, t0, work_cmd(95034))
    c.log.append("9999-12-31T23:59:59Z session ended name=nt-term-gone-00000088 exitCode=1")
    result = c.decide()
    strays.render(result)
    later = c.decide(now=at("2026-11-18T18:00:00"))
    assert later["counts"]["on_canvas"] == 1
    assert any("more than a day ahead" in x["reason"] for x in later["could_not_check"])


def test_r1_minor_workspace_with_a_bom_and_a_non_object_entry(tmp_path):
    path = tmp_path / "workspace.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"entries": [{"name": "A"}, "project-B"]}).encode("utf-8"))
    assert strays.read_workspace(path)["open"] == ["A", "project-B"]


def test_r1_minor_the_record_label_does_not_double_the_prefix():
    assert strays._record_label({"item": "AB#95900.", "phase": "build"}) == "AB#95900 phase build"


def test_r1_minor_the_canvas_childs_own_children_are_stopped_with_it(monkeypatch, tmp_path):
    import run_record
    marker = tmp_path / "winpid"
    script = tmp_path / "slow_list.sh"
    script.write_text('sleep 30 &\ncat /proc/$!/winpid > "%s"\nwait\n' % marker.as_posix(), encoding="utf-8")
    monkeypatch.setattr(strays, "SHIM", str(script))
    monkeypatch.setattr(strays, "READ_TIMEOUT", 3)
    with pytest.raises(TimeoutError):
        strays.read_canvas()
    grandchild = int(marker.read_text().strip())
    deadline = time.monotonic() + 5
    while run_record.pid_alive(grandchild) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not run_record.pid_alive(grandchild)


# Findings of the builder's falsifier, round 2 of the fix round, one test each.

PS_W_WITH_STATUS = (
    "      PID    PPID    PGID     WINPID   TTY         UID    STIME COMMAND\n"
    "I    1427    1425    1425      11400  pty0     1164304 12:53:11 /usr/bin/bash\n"
    "S    1429    1427    1425      11412  pty0     1164304 12:53:12 /usr/bin/grep\n"
    "     1425       1    1425      11390  pty0     1164304 12:53:10 /usr/bin/bash\n"
    "  4194308       0       0          4  ?              0   Nov  9 System\n")


def test_r2_d1_ps_rows_led_by_a_status_letter_are_read():
    rows = strays.parse_ps_w(PS_W_WITH_STATUS)
    assert rows == {11400: (1427, 1425, 1425), 11412: (1429, 1427, 1425), 11390: (1425, 1, 1425)}


def test_r2_d1_a_stopped_grep_under_a_live_bash_is_not_an_orphan():
    c = Canvas()
    c.procs += [proc(11390, 900, "bash.exe", at("2026-11-18T12:00:00"), 10, "bash"),
                proc(11400, 2300, "bash.exe", at("2026-11-18T12:00:01"), 10, "bash"),
                proc(11412, 2364, "grep.exe", at("2026-11-18T12:00:02"), 134, GIT_GREP)]
    result = c.decide(msys=(strays.parse_ps_w(PS_W_WITH_STATUS), None))
    assert result["orphans"] == [] and result["paste"] is None


def test_r2_d2_a_git_bash_grep_missing_from_a_good_ps_read_is_unsure():
    c = Canvas()
    c.procs.append(proc(8101, 8099, "grep.exe", at("2026-11-18T12:00:02"), 300, GIT_GREP))
    result = c.decide(msys=({7102: (100, 1), 8100: (101, 100)}, None))
    assert result["orphans"] == [] and [r["pid"] for r in result["orphans_unsure"]] == [8101]
    assert result["paste"] is None


def test_r2_d3_a_session_under_an_ownerless_console_is_outside_the_host():
    c = Canvas()
    c.procs += [proc(9000, 6666, "OpenConsole.exe", at("2026-11-18T09:00:00"), 10, "OpenConsole.exe"),
                proc(9001, 9000, "powershell.exe", at("2026-11-18T09:00:00"), 30, "powershell"),
                proc(9002, 9001, "claude.exe", at("2026-11-18T09:00:02"), 300, work_cmd(95000))]
    result = c.decide()
    assert [(r["pid"], r["shell_pid"], r["unsure"]) for r in result["outside"]] == [(9002, 9001, False)]


def test_r2_d4_a_record_naming_the_session_file_id_matches_when_the_command_line_id_differs():
    c = Canvas()
    created = at("2026-11-18T09:00:02")
    c.node("term-gone-00000072", 7200, 7201, at("2026-11-18T09:00:00"),
           desk_cmd("22222222-2222-2222-2222-222222222222"), on_canvas=False)
    files = ({7201: ("33333333-3333-3333-3333-333333333333", _filetime_ticks(created))}, None)
    recs = ([{"item": "95111", "phase": "build", "session": "33333333-3333-3333-3333-333333333333", "pid": 4242}], None)
    assert c.decide(records=recs, session_files=files)["strays"][0]["live"] is True
    other = ([{"item": "95111", "phase": "build", "session": "44444444-4444-4444-4444-444444444444"}], None)
    result = c.decide(records=other, session_files=files)
    assert result["strays"][0]["live"] is None and result["paste"] is None


def test_r2_d4_a_switch_quoted_inside_the_prompt_is_not_an_id():
    cmd = ('"C:\\Users\\x\\claude.exe" "please run claude --resume 55555555-5555-5555-5555-555555555555 later" '
           '--permission-mode auto')
    assert strays.describe(cmd)["session_id"] is None
    assert strays.describe('"claude.exe" -r "55555555-5555-5555-5555-555555555555"')["session_id"] == \
        "55555555-5555-5555-5555-555555555555"
    assert strays.describe('"claude.exe" --session-id=55555555-5555-5555-5555-555555555555')["session_id"] == \
        "55555555-5555-5555-5555-555555555555"


def test_r2_d4_the_work_brief_is_read_only_from_an_argument_that_starts_with_it():
    assert strays.describe('"claude.exe" "Read the notes, then type /work 95498 when ready"')["key"] is None
    assert strays.describe('"claude.exe" "/work 95498 brief: x in C:/Git/desk/t.md"')["key"] == "95498"


def test_r2_d4_split_command_line_follows_windows_rules():
    assert strays.split_command_line(r'a "b c" d\\"e f" g\"h "i""j"') == ["a", "b c", 'd\\e f', 'g"h', 'i"j']


def test_r2_d5_a_stray_whose_tree_would_reach_an_older_process_is_unproven():
    c = Canvas()
    t0 = at("2026-11-18T12:00:00")
    c.node("term-gone-00000093", 9300, 9305, t0, work_cmd(95040), on_canvas=False)
    # A live session's grep: its MSYS parent bash 9150 is alive, and its stale Windows parent
    # pid now names the stray shell, which was created later.
    c.procs += [proc(9150, 900, "bash.exe", at("2026-11-18T09:59:00"), 10, "bash"),
                proc(9200, 9300, "grep.exe", at("2026-11-18T10:00:00"), 300, GIT_GREP)]
    result = c.decide(msys=({9150: (76, 1), 9200: (77, 76)}, None))
    assert result["strays"] == [] and [r["shell_pid"] for r in result["unproven"]] == [9300]
    assert "older than the pid it names" in result["unproven"][0]["why"]
    assert result["paste"] is None
    doc = json.loads(strays.render_json(result))
    assert [s["class"] for s in doc["shells"] if s["shell_pid"] == 9300] == ["unproven"]


def test_r2_d5_an_orphan_whose_tree_would_reach_an_older_process_is_unsure():
    c = Canvas()
    c.procs += [proc(9400, 9399, "python.exe", at("2026-11-18T12:00:00"), 300, "python job.py"),
                proc(9401, 9400, "node.exe", at("2026-11-18T10:00:00"), 50, "node live.js")]
    result = c.decide()
    assert result["orphans"] == [] and [r["pid"] for r in result["orphans_unsure"]] == [9400]


def test_r2_d6_a_copilot_language_server_is_not_an_agent_session():
    c = Canvas()
    c.procs.append(proc(9100, 9099, "node.exe", at("2026-11-18T09:00:00"), 600,
                        '"node.exe" C:/Users/x/.vscode/extensions/github.copilot-chat-0.30/dist/language-server.js'))
    result = c.decide()
    assert result["outside"] == [] and [r["pid"] for r in result["orphans"]] == [9100]


def test_r2_minor_a_missing_or_broken_session_folder_fails_the_read(tmp_path):
    with pytest.raises(OSError):
        strays.read_session_files(tmp_path / "absent")
    folder = tmp_path / "sessions"
    folder.mkdir()
    (folder / "1.json").write_text(json.dumps({"pid": 1, "sessionId": "AAAAAAAA-0000-1111-2222-333333333333", "procStart": "5"}), encoding="utf-8")
    assert strays.read_session_files(folder) == {1: ("aaaaaaaa-0000-1111-2222-333333333333", 5)}
    (folder / "2.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="2.json"):
        strays.read_session_files(folder)


# Findings of the builder's falsifier, round 3 of the fix round, one test each.

def test_r3_d1_a_parentless_process_that_is_working_is_unsure():
    c = Canvas()
    c.procs.append(proc(90000, 29012, "node.exe", at("2026-11-18T18:43:52"), 139,
                        '"node.exe" C:/Users/x/.claude/plugins/cache/episodic-memory/1.6.0/dist/sync-cli.js',
                        busy=True))
    result = c.decide()
    assert result["orphans"] == [] and result["paste"] is None
    assert "still working" in result["orphans_unsure"][0]["why"]


def test_r3_d1_a_parentless_process_with_a_live_child_is_unsure():
    c = Canvas()
    c.procs += [proc(90100, 29013, "sh.exe", at("2026-11-18T18:00:00"), 120, "sh -c 'sleep 45; echo done'"),
                proc(90101, 90100, "sleep.exe", at("2026-11-18T18:00:01"), 5, "sleep 45")]
    result = c.decide(msys=({90100: (300, 1, 300), 90101: (301, 300, 300)}, None))
    assert result["orphans"] == [] and "live child" in result["orphans_unsure"][0]["why"]


def test_r3_d1_a_parentless_grep_sharing_a_process_group_with_a_live_process_is_unsure():
    c = Canvas()
    c.procs += [proc(90200, 29014, "grep.exe", at("2026-11-18T18:00:00"), 134, GIT_GREP),
                proc(90201, 29015, "sleep.exe", at("2026-11-18T18:00:00"), 5, "sleep 40")]
    result = c.decide(msys=({90200: (1066, 1, 1063), 90201: (1121, 1065, 1063)}, None))
    assert result["orphans"] == [] and "process group" in result["orphans_unsure"][0]["why"]


def test_r3_d1_an_idle_childless_parentless_grep_alone_in_its_group_is_an_orphan():
    c = Canvas()
    c.procs.append(proc(90300, 29016, "grep.exe", at("2026-11-12T18:00:00"), 707, GIT_GREP))
    result = c.decide(msys=({90300: (1066, 1, 1066)}, None))
    assert paste_pids(result) == [90300]


def test_r3_d1_a_process_whose_cpu_was_not_sampled_is_unsure():
    c = Canvas()
    c.procs.append(proc(90400, 29017, "python.exe", at("2026-11-12T18:00:00"), 300, "python job.py", busy=None))
    result = c.decide()
    assert result["orphans"] == [] and "could not be sampled" in result["orphans_unsure"][0]["why"]


def test_r3_d1_the_real_process_read_samples_cpu():
    rows = strays.read_processes()
    assert any(row.get("busy") is not None for row in rows)


def test_r3_d3_two_ids_on_one_command_line_leave_the_session_unidentified():
    a, b = "aaaaaaaa-0000-0000-0000-000000000001", "bbbbbbbb-0000-0000-0000-000000000002"
    assert strays.describe('"claude.exe" --resume %s --fork-session --session-id %s' % (a, b))["session_ids"] == [a, b]
    c = Canvas()
    c.node("term-gone-00000091", 91000, 91005, at("2026-11-18T09:00:00"),
           '"claude.exe" --resume %s --fork-session --session-id %s' % (a, b), on_canvas=False)
    result = c.decide(records=([{"item": "1", "phase": "build", "session": b}], None))
    assert result["strays"][0]["live"] is True
    result = c.decide(records=([{"item": "1", "phase": "build", "session": "cccccccc-0000-0000-0000-000000000003"}],
                               None))
    assert result["strays"][0]["live"] is None and result["paste"] is None


def test_r3_d4_a_failed_session_file_read_leaves_sessions_unidentified_while_a_record_is_open():
    c = Canvas()
    c.node("term-gone-00000092", 92000, 92005, at("2026-11-18T09:00:00"), desk_cmd(SID), on_canvas=False)
    recs = ([{"item": "1", "phase": "build", "session": "bbbbbbbb-0000-0000-0000-000000000002"}], None)
    result = c.decide(records=recs, session_files=(None, "ValueError: 1 session file(s) do not parse"))
    assert result["strays"][0]["live"] is None and result["paste"] is None
    assert paste_pids(c.decide(records=recs)) == [92000]


def test_r3_d5_an_empty_or_null_session_id_in_a_session_file_is_left_out(tmp_path):
    folder = tmp_path / "sessions"
    folder.mkdir()
    for pid, sid in ((1, ""), (2, None), (3, "none")):
        (folder / ("%d.json" % pid)).write_text(json.dumps({"pid": pid, "sessionId": sid, "procStart": "5"}),
                                                encoding="utf-8")
    assert strays.read_session_files(folder) == {}


def test_r3_d6_an_unreadable_node_under_a_stray_shell_leaves_it_unidentified():
    c = Canvas()
    c.node("term-gone-00000093", 93000, 93005, at("2026-11-18T09:00:00"), desk_cmd(SID), on_canvas=False)
    c.procs.append(proc(93006, 93000, "node.exe", at("2026-11-18T09:01:00"), 200, None))
    recs = ([{"item": "1", "phase": "build", "session": "bbbbbbbb-0000-0000-0000-000000000002"}], None)
    result = c.decide(records=recs)
    assert result["strays"][0]["live"] is None and result["paste"] is None


def test_r3_d7_a_session_under_a_parentless_wrapper_is_outside_and_unsure():
    for wrapper in ("py.exe", "winpty.exe"):
        c = Canvas()
        c.procs += [proc(94000, 999, wrapper, at("2026-11-18T09:00:00"), 10, wrapper),
                    proc(94010, 94000, "claude.exe", at("2026-11-18T09:00:01"), 400, work_cmd(95041))]
        result = c.decide()
        assert [(r["pid"], r["unsure"]) for r in result["outside"]] == [(94010, True)], wrapper


def test_r3_d8_a_node_id_quoted_in_another_nodes_title_does_not_vouch_for_it():
    c = Canvas()
    c.node("term-gone-00000094", 95000, 95005, at("2026-11-18T09:00:00"), work_cmd(95042), on_canvas=False)
    c.nodes.append("term-desk-00000095 [terminal] Desk, waiting on term-gone-00000094 handback")
    result = c.decide()
    assert [r["shell_pid"] for r in result["strays"]] == [95000]
    ids, _ = strays._canvas_ids("term-desk-00000095 [terminal] Desk, waiting on term-gone-00000094\n"
                                "  - term-tree-00000096 [claude] child row mentioning term-gone-00000097\n")
    assert ids == {"term-desk-00000095", "term-tree-00000096"}


def test_r3_d9_a_claude_pid_under_another_node_is_not_taken_as_own():
    c = Canvas()
    c.node("term-gone-00000098", 96000, 96005, at("2026-11-18T09:00:00"), work_cmd(95043), on_canvas=False)
    result = c.decide(own_pid=999999, own_node="term-self-00000000", own_session_pid=96005)
    assert [r["shell_pid"] for r in result["strays"]] == [96000]
    assert any(x["part"] == "own session" for x in result["could_not_check"])


def test_r3_minor_outside_rows_name_a_non_agent_a_process():
    c = Canvas()
    c.procs += [proc(97000, 99999, "bash.exe", at("2026-11-18T09:00:00"), 10, "bash"),
                proc(97001, 97000, "sleep.exe", at("2026-11-18T09:00:01"), 5, "sleep 40")]
    lines = strays.render(c.decide(msys=({97000: (400, 1, 400), 97001: (401, 400, 400)}, None)))
    assert any(line.startswith("stray, outside the host, unsure: process 97001 sleep.exe") for line in lines)


def test_r3_minor_an_unlisted_git_bash_process_says_ps_did_not_list_it():
    c = Canvas()
    c.procs.append(proc(97100, 29018, "bash.exe", at("2026-11-12T09:00:00"), 120, "bash"))
    result = c.decide(msys=({1: (2, 1, 2)}, None))
    assert "ps -W did not list it" in result["orphans_unsure"][0]["why"]
    assert any("ps -W did not list it" in line for line in strays.render(result))


def test_r3_minor_a_session_behind_a_conhost_is_labelled_with_the_session():
    c = Canvas()
    t0 = at("2026-11-18T09:00:00")
    c.procs += [proc(97200, HOST_PID, "powershell.exe", t0, 30, "powershell.EXE"),
                proc(97201, 97200, "conhost.exe", t0, 7, "conhost"),
                proc(97202, 97201, "claude.exe", t0 + dt.timedelta(seconds=2), 300, work_cmd(95044))]
    c.log.append("%s attach (cold) name=nt-term-gone-00000099 pid=97200" % stamp(t0))
    row = c.decide()["strays"][0]
    assert row["session_pid"] == 97202 and row["what"].startswith("/work 95044")


def test_r3_minor_a_shell_under_a_host_with_no_starting_line_is_printed():
    c = Canvas()
    c.procs += [proc(97300, 900, "nodeterm-session-host.exe", at("2026-11-18T08:00:00"), 50, "host"),
                proc(97301, 97300, "powershell.exe", at("2026-11-18T08:05:00"), 30, "powershell.EXE")]
    result = c.decide()
    assert [r["shell_pid"] for r in result["not_checked"]] == [97301]
    assert any(line.startswith("not checked: shell 97301") for line in strays.render(result))


def test_r3_minor_a_probe_look_alike_with_an_attach_line_is_checked():
    c = Canvas()
    t0 = at("2026-11-18T09:00:00")
    probe = 'powershell.exe -NoProfile -NonInteractive -Command "$ntUtf8 = 1; $ntIn = 2"'
    c.procs.append(proc(97400, HOST_PID, "powershell.exe", t0, 120, probe))
    c.log.append("%s attach (cold) name=nt-term-gone-00000100 pid=97400" % stamp(t0))
    assert [r["shell_pid"] for r in c.decide()["strays"]] == [97400]


# Findings of the builder's falsifier, round 4 of the fix round, one test each.

def test_r4_d1_a_job_whose_msys_parent_execd_into_a_newer_winpid_is_not_an_orphan():
    c = Canvas()
    c.procs += [proc(27164, 900, "sleep.exe", at("2026-11-18T14:06:01"), 5, "sleep 38"),
                proc(11796, 34516, "bash.exe", at("2026-11-18T14:06:00"), 114, "bash")]
    result = c.decide(msys=({11796: (934, 930, 934), 27164: (930, 927, 927)}, None))
    assert result["orphans"] == [] and result["paste"] is None


def test_r4_d1_a_live_msys_parent_missing_from_the_snapshot_is_unsure():
    c = Canvas()
    c.procs.append(proc(5000, 4000, "bash.exe", at("2026-11-18T14:06:00"), 150, "bash"))
    result = c.decide(msys=({5000: (50, 40, 50), 6001: (40, 1, 40)}, None))
    assert result["orphans"] == [] and [r["pid"] for r in result["orphans_unsure"]] == [5000]


def test_r4_d2_the_cpu_sample_catches_short_bursts_on_a_timer():
    import subprocess
    import sys as _sys
    code = ("import time\nend = time.time() + 6\n"
            "while time.time() < end:\n    t = time.perf_counter()\n"
            "    while time.perf_counter() - t < 0.001: pass\n    time.sleep(0.5)\n")
    child = subprocess.Popen([_sys.executable, "-c", code])
    try:
        time.sleep(0.5)
        rows = {row["pid"]: row for row in strays.read_processes()}
        assert rows[child.pid]["busy"] is True
    finally:
        child.wait(timeout=10)


def test_r4_d3_a_note_row_quoting_a_dead_node_does_not_vouch_for_it():
    c = Canvas()
    c.node("term-gone-00000101", 98000, 98005, at("2026-11-18T09:00:00"), work_cmd(95045), on_canvas=False)
    c.nodes += ["note-mwmz0001-abcdef01 [note] handoff from term-gone-00000101",
                "web-mwmhfrx4-a5d3247b [web] 95498 report term-gone-00000101"]
    result = c.decide()
    assert [r["shell_pid"] for r in result["strays"]] == [98000]


def test_r4_d4_a_run_node_on_the_canvas_is_on_the_canvas_and_one_off_it_is_unproven():
    c = Canvas()
    t0 = at("2026-11-18T09:00:00")
    c.procs += [proc(98100, HOST_PID, "cmd.exe", t0, 30, "cmd /c npm test"),
                proc(98101, 98100, "node.exe", t0 + dt.timedelta(seconds=1), 200, "node jest.js")]
    c.log.append("%s attach (cold) name=nt-run-mv9zzzz1-31ea5bac pid=98100" % stamp(t0))
    c.nodes.append("run-mv9zzzz1-31ea5bac [run] npm test")
    result = c.decide(records=([{"item": "1", "phase": "build", "session": SID}], None))
    assert result["counts"]["on_canvas"] == 1 and result["paste"] is None
    c.nodes.pop()
    result = c.decide()
    assert [r["shell_pid"] for r in result["unproven"]] == [98100] and result["paste"] is None


def test_r4_d5_a_lone_surrogate_in_a_command_line_does_not_crash_the_output(monkeypatch, capsys):
    import io
    c = Canvas()
    c.procs.append(proc(98200, 29019, "python.exe", at("2026-11-12T09:00:00"), 300, "python -X tag\ud800tag job.py"))
    reads = ((c.procs, None), (c.canvas_text(), None), (sorted(c.log), None), ([], None),
             ({"free": 4 * GB, "total": 16 * GB}, None), (["PowerBI"], None), ({}, None), ({}, None))
    monkeypatch.setattr(strays, "gather", lambda: reads)
    monkeypatch.setenv("NODETERM_NODE_ID", "term-self-00000000")
    buffer = io.BytesIO()
    monkeypatch.setattr(strays.sys, "stdout", io.TextIOWrapper(buffer, encoding="utf-8"))
    code, _ = strays.main(["check"])
    strays.sys.stdout.flush()
    text = buffer.getvalue().decode("utf-8")
    assert code == 0 and "\\ud800" in text and "taskkill //F //T //PID 98200" in text


def test_r4_d6_an_orphan_with_a_trimmed_working_set_is_sized_by_private_bytes():
    c = Canvas()
    row = proc(98300, 29020, "python.exe", at("2026-11-12T09:00:00"), 0, "python holder.py")
    row["private"] = 307 * MB
    c.procs.append(row)
    result = c.decide()
    assert [(r["pid"], r["working_set_mb"]) for r in result["orphans"]] == [(98300, 307)]


def test_r4_d7_a_child_that_is_not_a_session_is_not_labelled_as_one():
    c = Canvas()
    t0 = at("2026-11-18T09:00:00")
    c.procs += [proc(98400, HOST_PID, "powershell.exe", t0, 30, "powershell.EXE"),
                proc(98401, 98400, "node.exe", t0 + dt.timedelta(seconds=1), 200, "node jest.js")]
    c.log.append("%s attach (cold) name=nt-term-gone-00000102 pid=98400" % stamp(t0))
    row = c.decide()["strays"][0]
    assert row["session_pid"] is None and row["what"] == "no session process"


def test_r4_d8_the_paste_line_comes_with_each_pids_start_time():
    c = Canvas()
    c.node("term-gone-00000103", 98500, 98505, at("2026-11-18T09:00:00"), work_cmd(95046), on_canvas=False)
    lines = strays.render(c.decide())
    assert lines[-1] == "taskkill //F //T //PID 98500"
    assert lines[-2].startswith("taskkill line pids and start times, true only as of this check: 98500 2026-11-18")


def test_r4_d9_a_missing_run_record_store_fails_the_read():
    import store
    rr = store.run_record
    assert not rr.RECORD_DIR.exists()
    with pytest.raises(OSError, match="no run record store"):
        strays.read_records()


def test_r4_d10_more_tool_names_and_an_unsized_candidate_is_reported():
    c = Canvas()
    c.procs += [proc(98600, 29021, "pythonw.exe", at("2026-11-12T09:00:00"), 300, "pythonw job.py"),
                proc(98601, 29022, "bun.exe", at("2026-11-12T09:00:00"), 300, "bun run x"),
                proc(98602, 29023, "deno.exe", at("2026-11-12T09:00:00"), 300, "deno run x"),
                proc(98603, 29024, "python.exe", at("2026-11-12T09:00:00"), None, "python unsized.py")]
    result = c.decide()
    assert [r["pid"] for r in result["orphans"]] == [98600, 98601, 98602]
    assert any(x["part"] == "orphans" and "could not be sized" in x["reason"] for x in result["could_not_check"])


# Findings of the builder's falsifier, round 5 of the fix round, one test each.

def test_r5_d1_a_session_under_two_launchers_above_a_gone_parent_is_outside_and_unsure():
    c = Canvas()
    c.procs += [proc(99000, 9996, "py.exe", at("2026-11-18T09:00:00"), 9, "py launcher.py"),
                proc(99001, 99000, "python.exe", at("2026-11-18T09:00:00"), 30, "python launcher.py"),
                proc(99002, 99001, "claude.exe", at("2026-11-18T09:00:01"), 500, work_cmd(95050))]
    result = c.decide()
    assert [(r["pid"], r["unsure"]) for r in result["outside"]] == [(99002, True)]


def test_r5_d1_a_session_under_a_wrapper_under_an_ownerless_shell_names_the_session():
    c = Canvas()
    c.procs += [proc(99100, 9995, "powershell.exe", at("2026-11-18T09:00:00"), 30, "powershell"),
                proc(99101, 99100, "winpty.exe", at("2026-11-18T09:00:00"), 20, "winpty claude"),
                proc(99102, 99101, "claude.exe", at("2026-11-18T09:00:01"), 500, work_cmd(95051))]
    result = c.decide()
    assert 99102 in [r["pid"] for r in result["outside"]]


def test_r5_d1_a_session_launched_from_explorer_is_owned():
    c = Canvas()
    c.procs += [proc(99200, 900, "powershell.exe", at("2026-11-18T09:00:00"), 30, "powershell"),
                proc(99201, 99200, "claude.exe", at("2026-11-18T09:00:01"), 500, work_cmd(95052))]
    for p in c.procs:
        if p["pid"] == 900:
            p["ppid"] = 77777
    assert c.decide()["outside"] == []


def test_r5_d2_an_ended_line_from_before_the_shell_existed_is_not_proof():
    c = Canvas()
    t0 = at("2026-11-18T09:00:00")
    probe = 'powershell.exe -NoProfile -NonInteractive -Command "$ntUtf8 = 1; $ntIn = 2"'
    c.procs += [proc(99300, HOST_PID, "powershell.exe", t0, 76, probe),
                proc(99301, 99300, "conhost.exe", t0, 7, "conhost")]
    c.log += ["%s attach (cold) name=nt-term-shortlvd-eeeeeeee pid=99300" % stamp(t0 - dt.timedelta(seconds=6)),
              "%s session ended name=nt-term-shortlvd-eeeeeeee exitCode=1" % stamp(t0 - dt.timedelta(seconds=3))]
    result = c.decide()
    assert result["strays"] == [] and result["paste"] is None


def test_r5_d3_an_orphan_is_unproven_when_ps_could_not_be_read():
    c = Canvas()
    c.procs.append(proc(99400, 9990, "python.exe", at("2026-11-12T09:00:00"), 200, "python job.py"))
    result = c.decide(msys=(None, "timed out after 15 s"))
    assert result["orphans"] == [] and "process group is unknown" in result["orphans_unsure"][0]["why"]


def test_r5_d4_a_record_naming_any_pid_under_the_shell_holds_it():
    c = Canvas()
    t0 = at("2026-11-18T09:00:00")
    c.procs += [proc(99500, HOST_PID, "powershell.exe", t0, 30, "powershell.EXE"),
                proc(99501, 99500, "bun.exe", t0 + dt.timedelta(seconds=1), 300,
                     "bun x @anthropic-ai/claude-code --session-id 44444444-4444-4444-4444-444444444444")]
    c.log.append("%s attach (cold) name=nt-term-gone-00000104 pid=99500" % stamp(t0))
    recs = ([{"item": "95000", "phase": "build", "pid": 99501, "session": "44444444-4444-4444-4444-444444444444"}],
            None)
    result = c.decide(records=recs)
    assert result["strays"][0]["live"] is True and result["paste"] is None


def test_r5_d4_an_unrecognised_runtime_under_a_stray_shell_leaves_it_unidentified():
    c = Canvas()
    t0 = at("2026-11-18T09:00:00")
    c.procs += [proc(99600, HOST_PID, "powershell.exe", t0, 30, "powershell.EXE"),
                proc(99601, 99600, "node.exe", t0 + dt.timedelta(seconds=1), 300, "node C:/tools/agent/cli.js")]
    c.log.append("%s attach (cold) name=nt-term-gone-00000105 pid=99600" % stamp(t0))
    recs = ([{"item": "95000", "phase": "build", "session": "44444444-4444-4444-4444-444444444444"}], None)
    result = c.decide(records=recs)
    assert result["strays"][0]["live"] is None and result["paste"] is None


def test_r5_d4_a_sessions_own_mcp_runtime_does_not_block_identification():
    c = Canvas()
    t0 = at("2026-11-18T09:00:00")
    c.node("term-gone-00000106", 99700, 99705, t0, desk_cmd(SID), on_canvas=False)
    c.procs.append(proc(99706, 99705, "node.exe", t0 + dt.timedelta(seconds=5), 80, "node mcp-server.js"))
    recs = ([{"item": "1", "phase": "build", "session": "bbbbbbbb-0000-0000-0000-000000000002"}], None)
    assert paste_pids(c.decide(records=recs)) == [99700]


def test_r5_d5_a_small_parentless_launcher_holding_a_big_child_is_listed():
    c = Canvas()
    c.procs += [proc(99800, 11364, "py.exe", at("2026-11-18T09:00:00"), 9, "py holder.py"),
                proc(99801, 99800, "python.exe", at("2026-11-18T09:00:00"), 160, "python holder.py")]
    result = c.decide()
    assert [r["pid"] for r in result["orphans_unsure"]] == [99800]
    assert result["orphans_unsure"][0]["working_set_mb"] == 160


def test_r5_d6_a_wrapped_title_line_naming_a_node_does_not_vouch_for_it():
    ids, _ = strays._canvas_ids("note-mwqaaaaa-dddddddd [note] closed nodes:\n"
                                "  was the old desk term-strayone-bbbbbbbb\n"
                                "  - term-treerow-cccccccc [claude] child\n")
    assert ids == {"note-mwqaaaaa-dddddddd", "term-treerow-cccccccc"}


def test_r5_d7_an_unproven_orphan_is_labelled_unproven():
    c = Canvas()
    c.procs += [proc(99900, 2168, "python.exe", at("2026-11-18T09:00:00"), 163, "python a.py"),
                proc(99901, 99900, "python.exe", at("2026-11-18T09:00:01"), 20, "python b.py")]
    lines = strays.render(c.decide())
    assert any(line.startswith("orphan, unproven: pid 99900") for line in lines)


def test_r5_d8_a_session_file_holding_an_array_is_named_as_not_parsing(tmp_path):
    folder = tmp_path / "sessions"
    folder.mkdir()
    (folder / "7.json").write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ValueError, match="7.json"):
        strays.read_session_files(folder)


# Findings of the builder's falsifier, round 6 of the fix round, the ones fixed before parking.

def test_r6_d1_a_node_attached_after_workspace_json_was_written_is_not_proven():
    c = Canvas()
    c.node("term-gone-00000107", 99950, 99955, at("2026-11-18T20:19:09"), work_cmd(95053), on_canvas=False)
    ws = ({"open": ["PowerBI"], "written": at("2026-11-18T19:12:44")}, None)
    result = c.decide(workspace=ws)
    assert result["strays"] == [] and [r["shell_pid"] for r in result["off_screen"]] == [99950]
    assert result["paste"] is None
    fresh = ({"open": ["PowerBI"], "written": at("2026-11-18T20:30:00")}, None)
    assert paste_pids(c.decide(workspace=fresh)) == [99950]


def test_r6_d1_read_workspace_returns_its_write_time(tmp_path):
    path = tmp_path / "workspace.json"
    path.write_text(json.dumps({"entries": [{"name": "PowerBI"}]}), encoding="utf-8")
    got = strays.read_workspace(path)
    assert got["open"] == ["PowerBI"] and got["written"].tzinfo is not None


def test_r6_d3_a_claude_pid_other_than_the_session_this_check_runs_under_is_not_believed():
    c = Canvas()
    c.node("term-self-00000000", 40216, 8364, at("2026-11-18T09:00:00"), work_cmd(95001))
    c.procs.append(proc(78100, 8364, "python.exe", at("2026-11-18T12:00:00"), 30, "python strays.py"))
    c.procs += [proc(99960, 8888, "powershell.exe", at("2026-11-18T09:00:00"), 30, "powershell"),
                proc(99961, 99960, "claude.exe", at("2026-11-18T09:00:01"), 300, work_cmd(95054))]
    result = c.decide(own_pid=78100, own_node="term-self-00000000", own_session_pid=99961)
    assert [r["pid"] for r in result["outside"]] == [99961]
    assert any(x["part"] == "own session" for x in result["could_not_check"])


def test_r6_d4_an_older_shell_of_the_own_node_is_unproven_when_this_session_runs_elsewhere():
    c = Canvas()
    t0 = at("2026-11-18T09:00:00")
    c.node("old", 99970, 99971, t0, work_cmd(95055), attach=False, on_canvas=False)
    c.log.append("%s attach (cold) name=nt-term-self-00000000 pid=99970" % stamp(t0))
    c.node("cur", 99980, 99981, t0 + dt.timedelta(hours=1), work_cmd(95056), attach=False, on_canvas=False)
    c.procs.append(proc(99982, 99981, "python.exe", at("2026-11-18T12:00:00"), 30, "python strays.py"))
    result = c.decide(own_pid=99982, own_node="term-self-00000000")
    assert result["counts"]["own"] == 1
    assert [r["shell_pid"] for r in result["unproven"]] == [99970] and result["paste"] is None


def test_r6_d5_an_unreadable_bun_or_deno_is_not_proven():
    c = Canvas()
    c.procs += [proc(99990, 7777, "bun.exe", at("2026-11-12T09:00:00"), 300, None),
                proc(99991, 7778, "deno.exe", at("2026-11-12T09:00:00"), 300, None)]
    result = c.decide()
    assert result["orphans"] == [] and sorted(r["pid"] for r in result["orphans_unsure"]) == [99990, 99991]


def test_r6_d6_ps_rows_missing_from_the_snapshot_still_count_as_group_mates_and_children():
    c = Canvas()
    c.procs.append(proc(99995, 7779, "grep.exe", at("2026-11-12T09:00:00"), 300, GIT_GREP))
    result = c.decide(msys=({99995: (100, 1, 100), 45000: (101, 1, 100)}, None))
    assert result["orphans"] == [] and "process group" in result["orphans_unsure"][0]["why"]
    result = c.decide(msys=({99995: (100, 1, 100), 46000: (102, 100, 102)}, None))
    assert result["orphans"] == [] and "ps -W lists a live child" in result["orphans_unsure"][0]["why"]
