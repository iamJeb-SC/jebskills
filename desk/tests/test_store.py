import json, datetime as dt, os
import store

def _rec(tmp, where, name, **fields):
    d = tmp / where
    d.mkdir(parents=True, exist_ok=True)
    base = {"item": "1", "phase": "done", "heartbeat": dt.datetime.now().isoformat()}
    base.update(fields)
    (d / name).write_text(json.dumps(base), encoding="utf-8")
    return d / name

def test_orphan_left_in_runs_is_reported_stuck(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    _rec(tmp_path, "runs", "94316.json", item="94316", phase="orphaned")
    assert [r["item"] for r in store.stuck()] == ["94316"]

def test_stale_heartbeat_is_stuck_even_when_phase_is_build(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    old = (dt.datetime.now() - dt.timedelta(hours=9)).isoformat()
    _rec(tmp_path, "runs", "94275.json", item="94275", phase="build", heartbeat=old)
    assert [r["item"] for r in store.stuck()] == ["94275"]

def test_finished_only_is_not_the_whole_picture(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    _rec(tmp_path, "finished", "finished-94391-20260908-220327.json", item="94391")
    _rec(tmp_path, "runs", "94316.json", item="94316", phase="orphaned")
    assert sorted(r["item"] for r in store.all_records()) == ["94316", "94391"]

def test_hands_drops_items_already_done(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    _rec(tmp_path, "finished", "finished-94391-1.json", item="94391", hands=[
        {"where": "Desktop", "task": "verify 1,207", "blocks": True,
         "check": "card reads 1207", "done": False, "since": "2026-09-08"},
        {"where": "Service", "task": "confirm gateway", "blocks": False,
         "check": "refresh green", "done": True, "since": "2026-09-08"},
    ])
    rows = store.hands()
    assert [r["where"] for r in rows] == ["Desktop"]

def test_a_run_returns_on_its_archive_time_not_its_heartbeat(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    stopped = dt.datetime.now() - dt.timedelta(days=4)
    path = _rec(tmp_path, "finished", "finished-94275-1.json", item="94275",
                heartbeat=stopped.isoformat(), started=stopped.isoformat())
    landed = (dt.datetime.now() - dt.timedelta(minutes=5)).timestamp()
    os.utime(path, (landed, landed))
    since = dt.datetime.now() - dt.timedelta(hours=12)
    assert [r["item"] for r in store.returned_since(since)] == ["94275"]

def test_a_torn_file_comes_back_named_rather_than_vanishing(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    _rec(tmp_path, "runs", "94316.json", item="94316", phase="build", verdict=None)
    (tmp_path / "runs" / "94439.json").write_text('{"item": "944', encoding="utf-8")
    rows = store.all_records()
    assert [r.get("item") for r in rows] == ["94316", None]
    assert [r.get("unreadable") for r in rows] == [None, "94439.json"]
    assert [r.get("item") or r.get("unreadable") for r in store.stuck()] == [
        "94316", "94439.json"
    ]


# --- sweep_dead. ---

import subprocess
import types


def _fake_run(stdout="", returncode=0, raises=None):
    def run(cmd, **kwargs):
        assert cmd == ["claude", "agents", "--json", "--all"]
        assert kwargs.get("shell") is False and kwargs.get("timeout") == 20
        if raises:
            raise raises
        return types.SimpleNamespace(stdout=stdout, stderr="", returncode=returncode)
    return run

def test_sweep_dead_passes_every_session_id_through(monkeypatch):
    sample = json.dumps([
        {"pid": 1, "kind": "interactive", "sessionId": "aaa", "name": "powerbi-50"},
        {"id": "bg-1", "state": "running"},
        {"pid": 2, "sessionId": "bbb"},
    ])
    monkeypatch.setattr(store.subprocess, "run", _fake_run(sample))
    seen = []
    monkeypatch.setattr(store.run_record, "sweep_dead",
                        lambda ids: seen.append(set(ids)) or [("94271", "orphaned")])
    assert store.sweep_dead() == ["AB#94271: orphaned"]
    assert seen == [{"aaa", "bg-1", "bbb"}]

def test_sweep_dead_does_not_sweep_when_the_command_fails(monkeypatch):
    called = []
    monkeypatch.setattr(store.run_record, "sweep_dead", lambda ids: called.append(ids) or [])
    for fake in (_fake_run(returncode=1),
                 _fake_run(stdout="not json"),
                 _fake_run(stdout="{}"),
                 _fake_run(raises=subprocess.TimeoutExpired("claude", 20)),
                 _fake_run(raises=FileNotFoundError("claude"))):
        monkeypatch.setattr(store.subprocess, "run", fake)
        out = store.sweep_dead()
        assert len(out) == 1 and out[0].startswith("sweep did not run")
    assert called == []


def test_sweep_dead_ignores_finished_sessions_and_decodes_as_utf8(monkeypatch):
    sample = json.dumps([
        {"sessionId": "live-1", "state": "running"},
        {"sessionId": "gone-1", "state": "completed"},
        {"id": "gone-2", "state": "done"},
        {"id": "gone-3", "state": "failed"},
        {"id": "gone-4", "state": "exited"},
    ])
    kwargs_seen = {}

    def run(cmd, **kwargs):
        kwargs_seen.update(kwargs)
        return types.SimpleNamespace(stdout=sample, stderr="", returncode=0)
    monkeypatch.setattr(store.subprocess, "run", run)
    seen = []
    monkeypatch.setattr(store.run_record, "sweep_dead",
                        lambda ids: seen.append(set(ids)) or [])
    store.sweep_dead()
    assert seen == [{"live-1"}]
    assert kwargs_seen["encoding"] == "utf-8" and kwargs_seen["errors"] == "replace"


def test_sweep_dead_with_no_live_session_does_not_call_the_sweep(monkeypatch):
    called = []
    monkeypatch.setattr(store.run_record, "sweep_dead", lambda ids: called.append(ids) or [])
    for stdout in ("[]", json.dumps([{"sessionId": "x", "state": "completed"}])):
        monkeypatch.setattr(store.subprocess, "run", _fake_run(stdout))
        assert store.sweep_dead() == [
            "sweep did not run: the listing named no live session"]
    assert called == []


def test_sweep_dead_with_none_stdout_did_not_run(monkeypatch):
    monkeypatch.setattr(store.subprocess, "run", _fake_run(stdout=None))
    out = store.sweep_dead()
    assert len(out) == 1 and out[0].startswith("sweep did not run")


def _two_items(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    hand = [{"where": "Desktop", "task": "t", "blocks": True, "done": False,
             "since": "2026-09-08"}]
    _rec(tmp_path, "finished", "finished-1.json", item="94001", hands=hand)
    _rec(tmp_path, "finished", "finished-2.json", item="94002", hands=hand)
    _rec(tmp_path, "runs", "94001.json", item="94001", phase="orphaned")
    _rec(tmp_path, "runs", "94002.json", item="94002", phase="orphaned")


def test_the_key_filter_applies_to_returned_stuck_and_hands(tmp_path, monkeypatch):
    _two_items(tmp_path, monkeypatch)
    long_ago = dt.datetime.now() - dt.timedelta(days=1)
    assert sorted(r["item"] for r in store.returned_since(long_ago)) == ["94001", "94002"]
    assert [r["item"] for r in store.returned_since(long_ago, keys={"94002"})] == ["94002"]
    assert [r["item"] for r in store.stuck(keys={"94001"})] == ["94001"]
    assert len(store.stuck()) == 2
    assert [r["item"] for r in store.hands(keys={"94002"})] == ["94002"]
    assert len(store.hands()) == 2
    assert store.stuck(keys=set()) == []


def test_returned_rows_carry_the_landed_minute(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    path = _rec(tmp_path, "finished", "finished-94275-1.json", item="94275")
    stamp = dt.datetime(2026, 10, 19, 22, 10, 31).timestamp()
    os.utime(path, (stamp, stamp))
    rows = store.returned_since(dt.datetime(2026, 10, 19, 0, 0))
    assert rows[0]["landed"] == "2026-10-19T22:10"


def test_hands_rows_carry_the_reasked_stamp(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    _rec(tmp_path, "finished", "finished-94391-1.json", item="94391", hands=[
        {"where": "Desktop", "task": "verify 1,207", "blocks": True, "done": False,
         "since": "2026-09-20", "reasked": "2026-10-04"},
        {"where": "Service", "task": "confirm gateway", "blocks": False, "done": False,
         "since": "2026-10-20"},
    ])
    rows = store.hands()
    assert [r["reasked"] for r in rows] == ["2026-10-04", None]


def test_the_key_filter_strips_the_record_item_as_the_writers_do(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    _rec(tmp_path, "finished", "finished-95700-1.json", item=" 95700 ", hands=[
        {"where": "Service", "task": "click Update app", "blocks": True, "done": False,
         "since": "2026-10-15"}])
    assert [r["item"] for r in store.hands(keys={"95700"})] == [" 95700 "]
    assert [r["item"] for r in store.hands(keys={" 95700"})] == [" 95700 "]


# --- returned_since dates a landing by the archive stamp, not the file's mtime. ---

def _archive(tmp, item, stamp, written, **fields):
    """An archive named the way finish() names it, its mtime set to its last write.

    finish() moves the record with os.replace, which keeps the mtime of the last write
    before the move, so the name and the mtime can disagree by hours.
    """
    name = "finished-%s-%s.json" % (item, stamp.strftime("%Y%m%d-%H%M%S-%f"))
    path = _rec(tmp, "finished", name, item=item, **fields)
    os.utime(path, (written.timestamp(), written.timestamp()))
    return path


def test_a_run_archived_after_the_cut_point_returns_even_if_written_before_it(
        tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    cut = dt.datetime(2026, 11, 3, 10, 0, 0)
    # The run set phase done at 09:50, the desk saved its cut point at 10:00, and the
    # record was moved into the archive at 10:05.
    _archive(tmp_path, "94271", cut + dt.timedelta(minutes=5),
             written=cut - dt.timedelta(minutes=10))
    rows = store.returned_since(cut)
    assert [r["item"] for r in rows] == ["94271"]
    assert rows[0]["landed"] == "2026-11-03T10:05"


def test_a_run_archived_before_the_cut_point_is_not_returned_twice(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    first_cut = dt.datetime(2026, 11, 3, 9, 0, 0)
    archived = dt.datetime(2026, 11, 3, 9, 30, 0)
    second_cut = dt.datetime(2026, 11, 3, 10, 0, 0)
    path = _archive(tmp_path, "94271", archived, written=archived - dt.timedelta(minutes=1))
    assert [r["item"] for r in store.returned_since(first_cut)] == ["94271"]
    # A hands release rewrites the archive in place after the second cut point, which
    # moves the mtime forward but is not the run coming back again.
    later = (second_cut + dt.timedelta(minutes=20)).timestamp()
    os.utime(path, (later, later))
    assert store.returned_since(second_cut) == []


def test_a_key_that_prefixes_another_key_does_not_borrow_its_return(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    cut = dt.datetime(2026, 11, 3, 10, 0, 0)
    _archive(tmp_path, "94271-pmweight", cut + dt.timedelta(minutes=5),
             written=cut - dt.timedelta(minutes=10))
    assert store.returned_since(cut, keys={"94271"}) == []
    rows = store.returned_since(cut, keys={"94271-pmweight"})
    assert [r["item"] for r in rows] == ["94271-pmweight"]
    assert rows[0]["landed"] == "2026-11-03T10:05"


def test_a_name_with_no_readable_stamp_falls_back_to_the_mtime(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    cut = dt.datetime(2026, 11, 3, 10, 0, 0)
    after = (cut + dt.timedelta(minutes=3)).timestamp()
    for name, item in (("finished-94001-hand-renamed.json", "94001"),
                       ("finished-94002-20261303-100500-000000.json", "94002")):
        path = _rec(tmp_path, "finished", name, item=item)
        os.utime(path, (after, after))
    rows = store.returned_since(cut)
    assert sorted(r["item"] for r in rows) == ["94001", "94002"]
    assert {r["landed"] for r in rows} == {"2026-11-03T10:03"}


def test_the_board_dates_returns_the_way_the_store_does(tmp_path, monkeypatch):
    import board
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    cut = dt.datetime(2026, 11, 3, 10, 0, 0)
    _archive(tmp_path, "94271", cut + dt.timedelta(minutes=5),
             written=cut - dt.timedelta(minutes=10))
    _archive(tmp_path, "94272", cut - dt.timedelta(minutes=30),
             written=cut + dt.timedelta(minutes=20))
    sp = board.store_pass()
    assert board._returned(sp, cut, None) == store.returned_since(cut)
    assert [r["item"] for r in board._returned(sp, cut, None)] == ["94271"]


def test_an_mtime_that_cannot_be_read_as_a_time_skips_the_row_rather_than_raising(
        tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    cut = dt.datetime(2026, 11, 3, 10, 0, 0)
    _archive(tmp_path, "94700", cut + dt.timedelta(minutes=5),
             written=cut - dt.timedelta(minutes=10))
    bad = _rec(tmp_path, "finished", "finished-94701-old.json", item="94701")
    real_stat = type(bad).stat

    def stat(self, *args, **kwargs):
        st = real_stat(self, *args, **kwargs)
        if self.name == bad.name:
            return os.stat_result(st[:8] + (-1e20,) + st[9:])
        return st
    monkeypatch.setattr(type(bad), "stat", stat)
    assert [r["item"] for r in store.returned_since(cut)] == ["94700"]


def test_a_stamped_archive_gone_before_the_read_does_not_come_back_as_a_row(
        tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    cut = dt.datetime(2026, 11, 3, 10, 0, 0)
    path = _archive(tmp_path, "95000", cut + dt.timedelta(minutes=5), written=cut)
    listed = [path]
    path.unlink()
    monkeypatch.setattr(store, "_record_files", lambda directory: list(listed))
    assert store.returned_since(cut) == []


def test_the_board_back_column_reads_seconds_stamps_and_ignores_name_case(
        tmp_path, monkeypatch):
    import board
    monkeypatch.setattr(store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(store, "FINISHED_DIR", tmp_path / "finished")
    _rec(tmp_path, "finished", "finished-94600-20261103-100500.json", item="94600")
    _rec(tmp_path, "finished", "finished-94601-20261103-095800-000000.json", item="94601")
    _rec(tmp_path, "finished", "FINISHED-94601-20261103-105000-000000.json", item="94601")
    sp = board.store_pass()
    assert board._newest_archive(sp, "94600")["name"] == "finished-94600-20261103-100500.json"
    assert board._newest_archive(sp, "94601")["name"] == (
        "FINISHED-94601-20261103-105000-000000.json")
