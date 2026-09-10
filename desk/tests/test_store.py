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
