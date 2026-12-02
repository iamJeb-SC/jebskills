import io
import json
import os

import pytest

import seen
import threads


def _desk(tmp_path, monkeypatch):
    """A throwaway desk root with one open concern, active for the length of the test."""
    monkeypatch.setattr(threads, "DESK_ROOT", tmp_path / "desk")
    monkeypatch.setattr(threads, "_ACTIVE", None)
    return threads.open_concern("testing", tmp_path)



def test_transitions_reports_before_and_after():
    prev = {"items": {"94391": "Active", "94266": "New"}}
    cur = {"94391": "UAT", "94266": "New"}
    got = seen.transitions(prev, cur)
    assert got == [{"item": "94391", "before": "Active", "after": "UAT"}]


def test_unseen_item_is_new_not_changed():
    prev = {"items": {}}
    cur = {"94262": "New"}
    assert seen.transitions(prev, cur) == [
        {"item": "94262", "before": "new", "after": "New"}
    ]
    assert seen.marker("94262", prev, cur) == "+"


def test_marker_distinguishes_changed_from_unchanged():
    prev = {"items": {"94391": "Active", "94266": "New"}}
    cur = {"94391": "UAT", "94266": "New"}
    assert seen.marker("94391", prev, cur) == "!"
    assert seen.marker("94266", prev, cur) == " "


def test_roundtrip_survives_a_missing_file(tmp_path, monkeypatch):
    _desk(tmp_path, monkeypatch)
    assert seen.load() == {"items": {}, "screens": {}}
    seen.save({"items": {"1": "Active"}, "screens": {}})
    assert seen.load()["items"]["1"] == "Active"


def test_transitions_keeps_the_order_the_current_set_was_given_in():
    prev = {"items": {"3": "Active"}}
    cur = {"2": "New", "3": "UAT", "1": "New"}
    assert [row["item"] for row in seen.transitions(prev, cur)] == ["2", "3", "1"]


def test_nothing_changed_is_an_empty_list():
    prev = {"items": {"1": "Active", "2": "New"}, "screens": {}}
    cur = {"1": "Active", "2": "New"}
    assert seen.transitions(prev, cur) == []
    assert seen.marker("1", prev, cur) == " "


def test_load_degrades_to_the_empty_shape_on_invalid_json(tmp_path, monkeypatch):
    """A corrupt cut point reads as everything new rather than stopping the open."""
    _desk(tmp_path, monkeypatch)
    path = seen.state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write('{"items": {"1": "Active",\n')
    assert seen.load() == {"items": {}, "screens": {}}


def test_load_degrades_on_undecodable_bytes(tmp_path, monkeypatch):
    _desk(tmp_path, monkeypatch)
    path = seen.state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'{"items": {"1": "\xff\xfe"}, "screens": {}}')
    assert seen.load() == {"items": {}, "screens": {}}


def test_load_degrades_on_valid_json_of_the_wrong_shape(tmp_path, monkeypatch):
    """Valid JSON that is not this shape is as unusable as a torn file, and degrades."""
    _desk(tmp_path, monkeypatch)
    path = seen.state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    wrong = [
        '["94391", "Active"]',
        '"Active"',
        'null',
        '12',
        '{"items": {"1": "Active"}}',
        '{"items": [], "screens": {}}',
        '{"items": {"1": {"state": "Active"}}, "screens": {}}',
        '{"items": {"1": null}, "screens": {}}',
        '{"items": {}, "screens": {}, "notes": {}}',
    ]
    for text in wrong:
        with io.open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        assert seen.load() == {"items": {}, "screens": {}}, text


def test_load_returns_a_fresh_object_every_call(tmp_path, monkeypatch):
    """Mutating what load handed back must not change the file or the next load."""
    _desk(tmp_path, monkeypatch)
    seen.save({"items": {"1": "Active"}, "screens": {"1": "2026-09-08T17:02:00"}})
    first = seen.load()
    first["items"]["1"] = "Closed"
    first["items"]["9999"] = "New"
    del first["screens"]["1"]
    second = seen.load()
    assert second == {"items": {"1": "Active"}, "screens": {"1": "2026-09-08T17:02:00"}}
    assert second is not first
    assert second["items"] is not first["items"]


def test_save_does_not_keep_the_callers_object(tmp_path, monkeypatch):
    """What was saved is what was passed at the time, not what the caller did next."""
    _desk(tmp_path, monkeypatch)
    state = {"items": {"1": "Active"}, "screens": {}}
    seen.save(state)
    state["items"]["1"] = "Closed"
    state["items"]["2"] = "New"
    assert seen.load() == {"items": {"1": "Active"}, "screens": {}}


def test_an_item_that_left_the_current_set_is_reported_as_closed():
    """reconcile filters closed items out, so a departure is the only trace of a close."""
    prev = {"items": {"94391": "Active", "94266": "New"}}
    cur = {"94391": "UAT"}
    assert seen.transitions(prev, cur) == [
        {"item": "94391", "before": "Active", "after": "UAT"},
        {"item": "94266", "before": "New", "after": "Closed or removed"},
    ]


def test_the_three_row_shapes_come_back_in_a_pinned_order():
    """A change, an arrival and a departure in one call: cur order, then departures."""
    prev = {"items": {"94266": "New", "94391": "Active"}, "screens": {}}
    cur = {"94391": "UAT", "94262": "New"}
    assert seen.transitions(prev, cur) == [
        {"item": "94391", "before": "Active", "after": "UAT"},
        {"item": "94262", "before": "new", "after": "New"},
        {"item": "94266", "before": "New", "after": "Closed or removed"},
    ]


def test_a_departure_is_the_literal_wording_the_design_fixed():
    """Wide on purpose: the reconcile filter cannot tell a close from a removal."""
    got = seen.transitions({"items": {"1": "Active"}}, {})
    assert got == [{"item": "1", "before": "Active", "after": "Closed or removed"}]
    assert got[0]["after"] == seen.DEPARTED


def test_an_item_seen_and_still_absent_is_reported_every_screen():
    """Nothing here clears the seen state, so the caller decides when a departure stops."""
    prev = {"items": {"1": "Active"}, "screens": {}}
    assert seen.transitions(prev, {}) == seen.transitions(prev, {})


def test_marker_reports_a_departure_with_a_dash():
    prev = {"items": {"94266": "New"}}
    cur = {"94391": "UAT"}
    assert seen.marker("94266", prev, cur) == "-"


def test_marker_refuses_an_item_in_neither_map():
    """Not a departure and not an arrival; any glyph here would invent a state."""
    prev = {"items": {"94266": "New"}}
    cur = {"94391": "UAT"}
    with pytest.raises(ValueError):
        seen.marker("00000", prev, cur)


def test_every_row_transitions_returns_has_a_marker():
    """The invariant round 2 broke: a caller walking the rows used to hit an exception."""
    prev = {"items": {"94266": "New", "94391": "Active", "94050": "Active"}, "screens": {}}
    cur = {"94391": "UAT", "94262": "New", "94050": "Active"}
    rows = seen.transitions(prev, cur)
    assert len(rows) == 3
    assert [seen.marker(row["item"], prev, cur) for row in rows] == ["!", "+", "-"]
    assert seen.marker("94050", prev, cur) == " "


def test_the_nested_state_is_refused_where_a_flat_current_set_belongs():
    """The likeliest caller slip: prev is nested, cur is flat, and they do not swap."""
    state = {"items": {"94391": "Active"}, "screens": {}}
    with pytest.raises(ValueError):
        seen.transitions(state, state)
    with pytest.raises(ValueError):
        seen.marker("94391", state, state)
    with pytest.raises(ValueError):
        seen.transitions({"94391": "Active"}, {"94391": "UAT"})


def test_transitions_refuses_a_state_that_is_not_a_string():
    prev = {"items": {"1": 5}}
    with pytest.raises(ValueError):
        seen.transitions(prev, {"1": "New"})
    with pytest.raises(ValueError):
        seen.transitions({"items": {}}, {"1": 5})
    with pytest.raises(ValueError):
        seen.transitions({"items": {}}, {1: "New"})


def test_save_refuses_what_would_not_read_back(tmp_path, monkeypatch):
    """Anything json would rewrite on the way through is refused, not quietly changed."""
    _desk(tmp_path, monkeypatch)
    bad = [
        None,
        "state",
        [("1", "Active")],
        {"items": {"1": "Active"}},
        {"items": {}, "screens": {}, "notes": {}},
        {"items": [], "screens": {}},
        {"items": {94391: "Active"}, "screens": {}},
        {"items": {"1": None}, "screens": {}},
        {"items": {"1": 5}, "screens": {}},
        {"items": {"1": ["Active"]}, "screens": {}},
        {"items": {}, "screens": {"1": 20260908}},
    ]
    for state in bad:
        with pytest.raises(ValueError):
            seen.save(state)
        assert not seen.state_path().exists(), state


def test_a_refused_save_leaves_the_last_good_file_intact(tmp_path, monkeypatch):
    _desk(tmp_path, monkeypatch)
    seen.save({"items": {"1": "Active"}, "screens": {}})
    with pytest.raises(ValueError):
        seen.save({"items": {94391: "Active"}, "screens": {}})
    assert seen.load() == {"items": {"1": "Active"}, "screens": {}}


def test_saved_file_is_utf8_with_lf_and_no_byte_order_mark(tmp_path, monkeypatch):
    _desk(tmp_path, monkeypatch)
    seen.save({"items": {"1": "Prêt à facturer"}, "screens": {}})
    raw = seen.state_path().read_bytes()
    assert raw[:3] != b"\xef\xbb\xbf"
    assert b"\r\n" not in raw
    assert raw.endswith(b"\n")
    assert json.loads(raw.decode("utf-8"))["items"]["1"] == "Prêt à facturer"
    assert seen.load()["items"]["1"] == "Prêt à facturer"


def test_the_state_file_sits_in_the_active_concern_folder(tmp_path, monkeypatch):
    root = _desk(tmp_path, monkeypatch)
    assert seen.state_path() == root / "seen.json"
    seen.save({"items": {}, "screens": {}})
    assert seen.state_path().exists()


def test_state_path_before_use_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "DESK_ROOT", tmp_path / "desk")
    monkeypatch.setattr(threads, "_ACTIVE", None)
    with pytest.raises(RuntimeError):
        seen.state_path()


def test_an_unencodable_value_does_not_destroy_the_last_good_file(tmp_path, monkeypatch):
    """The reviewer's reproduction: this used to raise and leave seen.json at zero bytes."""
    _desk(tmp_path, monkeypatch)
    seen.save({"items": {"1": "Active"}, "screens": {}})
    before = seen.state_path().read_bytes()
    assert before
    with pytest.raises(ValueError):
        seen.save({"items": {"1": "Act\ud800ive"}, "screens": {}})
    assert seen.state_path().read_bytes() == before
    assert seen.load() == {"items": {"1": "Active"}, "screens": {}}


def test_a_write_that_fails_part_way_through_leaves_the_file_byte_identical(
        tmp_path, monkeypatch):
    """A full disk at the moment of the replace loses neither the old file nor the temp."""
    _desk(tmp_path, monkeypatch)
    seen.save({"items": {"1": "Active"}, "screens": {}})
    path = seen.state_path()
    before = path.read_bytes()

    def boom(src, dst):
        raise OSError("the volume filled up")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        seen.save({"items": {"1": "UAT"}, "screens": {}})
    monkeypatch.undo()
    assert path.read_bytes() == before
    assert sorted(child.name for child in path.parent.iterdir()
                  if child.name not in ("concern.json", "threads")) == ["seen.json"]


def test_two_concerns_keep_separate_cut_points(tmp_path, monkeypatch):
    _desk(tmp_path, monkeypatch)
    seen.save({"items": {"1": "Active"}, "screens": {}})
    threads.open_concern("other", tmp_path)
    assert seen.load() == {"items": {}, "screens": {}}
    threads.use("testing")
    assert seen.load()["items"]["1"] == "Active"


def test_a_written_state_leaves_no_temp_file_behind(tmp_path, monkeypatch):
    _desk(tmp_path, monkeypatch)
    for state in ({"items": {"1": "Active"}, "screens": {}},
                  {"items": {"1": "UAT"}, "screens": {}}):
        seen.save(state)
    path = seen.state_path()
    assert sorted(child.name for child in path.parent.iterdir()
                  if child.name not in ("concern.json", "threads")) == ["seen.json"]


def test_an_unencodable_value_creates_no_file_at_all(tmp_path, monkeypatch):
    """Refused before the temp file exists, so nothing is created and deleted for it."""
    _desk(tmp_path, monkeypatch)
    with pytest.raises(ValueError):
        seen.save({"items": {"1": "Act\ud800ive"}, "screens": {}})
    assert not seen.state_path().exists()
