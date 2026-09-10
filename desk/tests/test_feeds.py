import json
import subprocess

import pytest
import feeds

# The real reconcile payload measured on 2026-09-09: work items live under "ado", in
# four buckets, and every id is an int. The brief sketched a flat top level "items" list
# with string ids and neither is what the script emits.
def _ado(sprint_items=(), stragglers=(), resolved=(), backlog=(), **extra):
    ado = {"available": True, "org": "https://sevencorners.visualstudio.com/",
           "current_sprint": "Raichu", "sprint_items": list(sprint_items),
           "stragglers": list(stragglers), "resolved": list(resolved),
           "backlog": list(backlog), "backlog_count": len(backlog)}
    ado.update(extra)
    return {"date": "2026-09-08", "commits": [], "ado": ado}


def test_board_enriches_but_never_drops(monkeypatch):
    monkeypatch.setattr(feeds, "reconcile", lambda: _ado(
        sprint_items=[{"id": 94266, "title": "latency bases", "state": "Active",
                       "project": "Axis Code", "sprint": "Raichu"}],
        resolved=[{"id": 91690, "title": "old bug", "state": "Resolved",
                   "project": "Business Intelligence", "sprint": "Quilava"}]))
    monkeypatch.setattr(feeds, "board", lambda: {
        "94266": {"epic": "94244", "sprint": "Raichu", "changed": "2026-09-08"}})
    got = {i["id"]: i for i in feeds.items()}
    assert got["94266"]["epic"] == "94244"
    assert got["91690"]["epic"] == ""
    assert got["91690"]["project"] == "Business Intelligence"
    assert got["91690"]["changed"] == ""


def test_board_missing_file_is_not_fatal(tmp_path, monkeypatch):
    monkeypatch.setattr(feeds, "BOARD_JSON", tmp_path / "absent.json")
    assert feeds.board() == {}


def test_reconcile_parses_only_the_json_object(monkeypatch):
    payload = json.dumps(_ado(sprint_items=[{"id": 1, "state": "New"}]))
    monkeypatch.setattr(feeds, "_run", lambda cmd: "warning line\n" + payload + "\n")
    assert feeds.reconcile()["ado"]["sprint_items"][0]["id"] == 1


def test_int_ids_from_both_feeds_come_back_as_strings(tmp_path, monkeypatch):
    # seen.py keys its cut point by the item number as a string and raises on anything
    # else, while both feeds emit ints, so the join and the output are normalised here.
    path = tmp_path / "board_data.json"
    path.write_text(json.dumps({"items": [
        {"id": 94266, "e": 94244, "sp": "Raichu", "ch": "2026-09-09T12:35:42.47Z"}]}),
        encoding="utf-8")
    monkeypatch.setattr(feeds, "BOARD_JSON", path)
    assert feeds.board()["94266"]["epic"] == "94244"
    monkeypatch.setattr(feeds, "reconcile", lambda: _ado(
        sprint_items=[{"id": 94266, "title": "t", "state": "Active",
                       "project": "Axis Code", "sprint": "Raichu"}]))
    assert [i["id"] for i in feeds.items()] == ["94266"]


def test_board_row_with_no_epic_or_sprint_reads_blank(tmp_path, monkeypatch):
    # Measured 2026-09-09: 1,446 of 2,776 board rows carry e = null and 660 carry
    # sp = null, so null is the ordinary case rather than the corrupt one.
    path = tmp_path / "board_data.json"
    path.write_text(json.dumps({"items": [
        {"id": 82713, "e": None, "sp": None, "ch": None}]}), encoding="utf-8")
    monkeypatch.setattr(feeds, "BOARD_JSON", path)
    assert feeds.board()["82713"] == {"epic": "", "sprint": "", "changed": ""}


def test_open_row_wins_over_the_closed_copy(tmp_path, monkeypatch):
    # 49 ids sit in both board lists. AB#82713 is one: its open row changed 2026-08-18
    # and its closed row carries a closed date of 2022-12-13.
    path = tmp_path / "board_data.json"
    path.write_text(json.dumps({
        "items": [{"id": 82713, "e": 1, "sp": "Boston", "ch": "2026-08-18T14:12:57.73Z"}],
        "closed": [{"id": 82713, "e": 1, "sp": "Boston", "cd": "2022-12-13T16:55:17.717Z"}],
    }), encoding="utf-8")
    monkeypatch.setattr(feeds, "BOARD_JSON", path)
    assert feeds.board()["82713"]["changed"] == "2026-08-18T14:12:57.73Z"


def test_closed_only_row_falls_back_to_its_closed_date(tmp_path, monkeypatch):
    # A closed row carries no ChangedDate at all, only cd, so the alternative to the
    # closed date is a blank changed for all 1,998 of them.
    path = tmp_path / "board_data.json"
    path.write_text(json.dumps({
        "closed": [{"id": 94283, "e": 90297, "sp": "Raichu",
                    "cd": "2026-09-09T11:35:47.277Z"}]}), encoding="utf-8")
    monkeypatch.setattr(feeds, "BOARD_JSON", path)
    assert feeds.board()["94283"]["changed"] == "2026-09-09T11:35:47.277Z"


def test_an_item_in_two_buckets_is_listed_once(monkeypatch):
    # AB#94439 was in both sprint_items and resolved on 2026-09-09, and reconcile's own
    # total of 121 counts it once.
    row = {"id": 94439, "title": "taxonomy rules", "state": "Resolved",
           "project": "Axis Code", "sprint": "Raichu"}
    monkeypatch.setattr(feeds, "reconcile",
                        lambda: _ado(sprint_items=[row], resolved=[dict(row)]))
    monkeypatch.setattr(feeds, "board", lambda: {})
    assert [i["id"] for i in feeds.items()] == ["94439"]


def test_unavailable_ado_is_named_rather_than_read_as_no_work(monkeypatch):
    monkeypatch.setattr(feeds, "reconcile", lambda: {
        "date": "2026-09-08",
        "ado": {"available": False, "reason": "az not logged in (run: az login)"}})
    monkeypatch.setattr(feeds, "board", lambda: {})
    rows = feeds.items()
    assert len(rows) == 1
    assert "az not logged in" in rows[0][feeds.UNAVAILABLE]


def test_a_board_file_that_does_not_parse_is_named_not_swallowed(tmp_path, monkeypatch):
    path = tmp_path / "board_data.json"
    path.write_text("{ torn", encoding="utf-8")
    monkeypatch.setattr(feeds, "BOARD_JSON", path)
    with pytest.raises(ValueError) as caught:
        feeds.board()
    assert "board_data.json" in str(caught.value)


def test_reconcile_output_with_no_json_object_raises(monkeypatch):
    monkeypatch.setattr(feeds, "_run", lambda cmd: "az not logged in\n")
    with pytest.raises(ValueError):
        feeds.reconcile()


def test_a_torn_board_file_costs_the_enrichment_and_not_the_work(tmp_path, monkeypatch):
    # build_board.py:592 writes the 841 KB file with a plain open(OUT_FILE, "w"), so a
    # desk opening during the 08:40 or 12:30 refresh reads a half written file. Letting
    # that raise out of items() lost every work item to a failure in the half that only
    # decorates them.
    path = tmp_path / "board_data.json"
    path.write_text("{ torn", encoding="utf-8")
    monkeypatch.setattr(feeds, "BOARD_JSON", path)
    monkeypatch.setattr(feeds, "reconcile", lambda: _ado(
        sprint_items=[{"id": 94266, "title": "latency bases", "state": "Active",
                       "project": "Axis Code", "sprint": "Raichu"}]))
    rows = feeds.items()
    work = [r for r in rows if feeds.UNAVAILABLE not in r]
    named = [r for r in rows if feeds.UNAVAILABLE in r]
    assert [r["id"] for r in work] == ["94266"]
    assert work[0]["epic"] == "" and work[0]["changed"] == ""
    assert len(named) == 1
    assert "board" in named[0][feeds.UNAVAILABLE]
    assert "board_data.json" in named[0][feeds.UNAVAILABLE]


@pytest.mark.parametrize("ado", [
    {"available": True},
    {"available": True, "sprint_items": None, "stragglers": None,
     "resolved": None, "backlog": None},
    {"available": True, "sprintitems": [], "straggler": [], "resolve": [], "backlogs": []},
])
def test_an_available_payload_with_no_buckets_is_refused(monkeypatch, ado):
    # An empty list reads on screen as no work, which is exactly the reading the
    # unavailable branch already refuses, so a payload claiming available while carrying
    # none of its four buckets cannot come back as nothing.
    monkeypatch.setattr(feeds, "reconcile", lambda: {"date": "2026-09-08", "ado": ado})
    monkeypatch.setattr(feeds, "board", lambda: {})
    with pytest.raises(ValueError) as caught:
        feeds.items()
    assert "sprint_items" in str(caught.value)


def test_a_morning_with_no_assigned_work_is_still_four_empty_buckets(monkeypatch):
    monkeypatch.setattr(feeds, "reconcile", lambda: _ado())
    monkeypatch.setattr(feeds, "board", lambda: {})
    assert feeds.items() == []


@pytest.mark.parametrize("body", [
    "{}",
    '{"error": "the Azure DevOps token is dead or expired"}',
    '{"rows": [], "done": []}',
])
def test_a_board_file_carrying_neither_list_is_refused(tmp_path, monkeypatch, body):
    # Returning an empty map here would read identically to the absent file, and every
    # epic on the screen would go blank with nothing said about why.
    path = tmp_path / "board_data.json"
    path.write_text(body, encoding="utf-8")
    monkeypatch.setattr(feeds, "BOARD_JSON", path)
    with pytest.raises(ValueError) as caught:
        feeds.board()
    assert "board_data.json" in str(caught.value)


def test_a_hung_subprocess_is_bounded_and_named(monkeypatch):
    """Final review item 6: _run had no timeout where impact._shell has one, so a hung
    az held the morning open with nothing to interrupt it."""
    seen = {}

    def fake(cmd, **kw):
        seen.update(kw)
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    monkeypatch.setattr(feeds.subprocess, "run", fake)
    with pytest.raises(RuntimeError) as err:
        feeds._run(["anything"])
    assert seen["timeout"] == feeds.TIMEOUT_SECONDS
    assert "did not finish inside %ds" % (feeds.TIMEOUT_SECONDS,) in str(err.value)
