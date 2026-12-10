import datetime as dt
import json

import pytest

import approval
import closeout
import desksite
import threads

FAKE_SHIM = "C:/shim/nodeterm.sh"

# Replies copied from saved desk replies and session logs on 2026-12-10, node ids kept.
OPENED = ("opened 1 claude session(s): term-mxf2hm0c-233b9a66\n"
          "queued; awaiting launch delivery\n"
          "context-linked to you: term-mxf2hm0c-233b9a66\n")
OPENED_ARMED = ("opened 1 claude session(s): term-mxdmj017-12773a70\n"
                "queued; awaiting launch delivery\n"
                "context-linked to you: term-mxdmj017-12773a70\n"
                "waiting for term-mxdmfat9-d1a0e337 before running (and linked to read them)\n"
                "waits for a reported success from: term-mxdmfat9-d1a0e337 "
                "(until 2026-12-08T18:48:45.533Z)\n")
SHOWN = ("request id: cli-b4c71416aa8a4fc9da678417 (pass --request-id "
         "cli-b4c71416aa8a4fc9da678417 if you retry)\nshowing web web-mxf2p6rc-44f222b5\n")
CLOSED = "closed term-mxf3tuuz-d54cc7ca\n"
LISTING = (
    "term-desk-00000001 [terminal] the desk \u2014 BUSY\n"
    "term-mxf2hm0c-233b9a66 [terminal] Work item 96028 dispatch \u2014 IDLE \u2014 "
    "REPORTED SUCCESS (96028: done)\n"
    "term-mxf77yij-28e0d608 [terminal] Plan-path-refs work brief \u2014 BUSY\n")


@pytest.fixture(autouse=True)
def concern(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "DESK_ROOT", tmp_path / "desk")
    monkeypatch.setattr(threads, "_ACTIVE", None)
    monkeypatch.setattr(closeout, "SHIM", FAKE_SHIM)
    monkeypatch.setattr(approval, "SHIM", FAKE_SHIM)
    monkeypatch.setattr(closeout.store, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(closeout.store, "FINISHED_DIR", tmp_path / "finished")
    # The host log is a file in the test's folder, never nodeterm's real one.
    log = tmp_path / "session-host.log"
    log.write_text("", encoding="utf-8")
    monkeypatch.setattr(closeout, "_log_lines", lambda path=None: log.read_text(
        encoding="utf-8").splitlines())
    repo = tmp_path / "checkout"
    repo.mkdir()
    threads.open_concern("testdesk", repo)
    return tmp_path


# Stations open at OPEN_AT and their runs archive at ARCHIVED, an hour later.
OPEN_AT = dt.datetime(2026, 12, 10, 9, 0, 0)


def _run(tmp_path, key, live, stamp="20261210-100000-000001"):
    folder = tmp_path / ("runs" if live else "finished")
    folder.mkdir(exist_ok=True)
    name = "%s.json" % key if live else "finished-%s-%s.json" % (key, stamp)
    (folder / name).write_text(json.dumps({"item": key, "phase": "done"}), encoding="utf-8")


def test_the_real_replies_parse_to_their_node_ids():
    assert closeout.parse_opened(OPENED) == "term-mxf2hm0c-233b9a66"
    assert closeout.parse_opened(OPENED_ARMED) == "term-mxdmj017-12773a70"
    assert closeout.parse_opened("replayed: " + OPENED) == "term-mxf2hm0c-233b9a66"
    assert closeout.parse_shown(SHOWN) == "web-mxf2p6rc-44f222b5"
    assert closeout.parse_closed(CLOSED + "closed web-mwlaw9a9-32d243b9\n") == {
        "term-mxf3tuuz-d54cc7ca", "web-mwlaw9a9-32d243b9"}


def test_an_open_into_a_group_parses_to_its_node_id():
    """Regression: the --group reply puts the project and a bracketed id after session(s)."""
    reply = ('opened 1 claude session(s) in "Cornerstone" (term-mwatl3j0-cd8a5257)\n'
             "context-linked to you: term-mwatl3j0-cd8a5257\n")
    assert closeout.parse_opened(reply) == "term-mwatl3j0-cd8a5257"
    assert closeout.parse_opened("replayed: " + reply) == "term-mwatl3j0-cd8a5257"
    assert closeout.parse_opened(reply.replace("\n", "\r\n")) == "term-mwatl3j0-cd8a5257"
    assert closeout.parse_opened('opened 2 claude session(s) in "C" (term-a-1)') is None


def test_a_reply_that_names_no_single_node_parses_to_none():
    assert closeout.parse_opened("") is None
    assert closeout.parse_opened(None) is None
    assert closeout.parse_opened("request-in-flight") is None
    assert closeout.parse_opened("opened 2 claude session(s): term-a-1,term-b-2") is None
    assert closeout.parse_opened(CANVAS_TEXT) is None
    assert closeout.parse_shown(OPENED) is None
    assert closeout.parse_closed("refused: no node term-gone-00000001") == set()


CANVAS_TEXT = "Canvas control is not available in this session (not a nodeterm agent node)."


def test_record_keeps_the_node_under_the_thread_once():
    threads.open_thread("96028")
    assert closeout.record("96028", OPENED, at=OPEN_AT) == "term-mxf2hm0c-233b9a66"
    assert closeout.record("96028", "replayed: " + OPENED) == "term-mxf2hm0c-233b9a66"
    rows = closeout.stations("96028")
    assert [r["node"] for r in rows] == ["term-mxf2hm0c-233b9a66"]
    assert (threads.prompt_folder("96028") / "stations.json").is_file()
    assert closeout.open_nodes("96028") == ["term-mxf2hm0c-233b9a66"]


def test_record_writes_nothing_for_a_reply_with_no_node():
    assert closeout.record("96028", "request-outcome-unknown") is None
    assert not (threads.prompt_folder("96028") / "stations.json").exists()
    assert closeout.stations("96028") == []


def test_the_record_moves_with_an_adopted_thread():
    threads.open_thread("some-slug")
    closeout.record("some-slug", OPENED)
    threads.adopt("some-slug", "96100")
    assert closeout.open_nodes("96100") == ["term-mxf2hm0c-233b9a66"]


def test_close_line_closes_one_node_and_refuses_a_bad_id(monkeypatch):
    assert closeout.close_line("term-mxf2hm0c-233b9a66") == (
        'sh "%s" close --node term-mxf2hm0c-233b9a66' % FAKE_SHIM)
    with pytest.raises(ValueError):
        closeout.close_line("term-a,term-b")
    with pytest.raises(ValueError):
        closeout.close_line("x; rm -rf /")
    monkeypatch.setattr(closeout, "SHIM", None)
    assert closeout.close_line("term-mxf2hm0c-233b9a66") is None


# The separator nodeterm puts between a row's fields, a space, U+2014 and a space.
D = " " + chr(0x2014) + " "


LINE_96028 = 'sh "%s" close --node term-mxf2hm0c-233b9a66' % FAKE_SHIM


def test_thread_close_line_for_a_finished_thread(concern):
    closeout.record("96028", OPENED, at=OPEN_AT)
    _run(concern, "96028", live=False)
    assert closeout.thread_close_line("96028", LISTING) == LINE_96028


def test_thread_close_line_is_none_with_no_id_no_canvas_or_a_live_run(concern, monkeypatch):
    assert closeout.thread_close_line("96028", LISTING) is None
    closeout.record("96028", OPENED, at=OPEN_AT)
    _run(concern, "96028", live=False)
    _run(concern, "96028", live=True)
    assert closeout.thread_close_line("96028", LISTING) is None
    (concern / "runs" / "96028.json").unlink()
    monkeypatch.setattr(closeout, "SHIM", None)
    assert closeout.thread_close_line("96028", LISTING) is None


def test_a_station_with_no_run_record_yet_stays_open(concern):
    """Regression: a station just opened has no record at all and was put on a close line."""
    closeout.record("96028", OPENED, at=OPEN_AT)
    assert closeout.thread_close_line("96028", LISTING) is None
    assert closeout.sweep(["96028"], LISTING) == []


def test_a_redispatched_station_is_not_closed_on_the_first_attempts_archive(concern):
    """Regression: attempt 1 archived, then term-a-2 opened; term-a-2 got a close line."""
    _run(concern, "96028", live=False, stamp="20261210-080000-000001")
    closeout.record("96028", OPENED, at=OPEN_AT)
    assert closeout.thread_close_line("96028", LISTING) is None
    assert closeout.sweep(["96028"], LISTING) == []
    _run(concern, "96028", live=False)
    assert closeout.thread_close_line("96028", LISTING) == LINE_96028


def test_a_station_whose_row_has_not_reported_stays_open(concern):
    """Regression: the node whose return is not yet recorded stays open."""
    closeout.record("plan-path", "opened 1 claude session(s): term-mxf77yij-28e0d608\n",
                    at=OPEN_AT)
    _run(concern, "plan-path", live=False)
    assert closeout.thread_close_line("plan-path", LISTING) is None


def test_reported_reads_only_the_status_field():
    """Regression: a substring match let a title or a note pass as a report."""
    real = "Work item 96028 dispatch" + D + "IDLE" + D + "REPORTED SUCCESS (96028: done)"
    assert closeout.reported(real)
    assert closeout.reported("t" + D + "IDLE" + D + "REPORTED FAILURE (x: broke)")
    assert closeout.reported("t" + D + "IDLE" + D + "REPORTED SUCCESS")
    assert not closeout.reported("REPORTED SUCCESS parser fix" + D + "WORKING")
    assert not closeout.reported("w" + D + "NOT REPORTED SUCCESS yet; REPORTED FAILURE expected")
    assert not closeout.reported("w  REPORTED SUCCESS: done")
    assert not closeout.reported("Plan" + D + "BUSY")
    assert not closeout.reported("")


def test_closed_marks_only_what_the_reply_says_closed(concern):
    closeout.record("96028", OPENED, at=OPEN_AT)
    assert closeout.closed("96028", "denied by user") == []
    assert closeout.open_nodes("96028") == ["term-mxf2hm0c-233b9a66"]
    assert closeout.closed("96028", "closed term-mxf2hm0c-233b9a66\n") == ["term-mxf2hm0c-233b9a66"]
    assert closeout.open_nodes("96028") == []
    row = closeout.stations("96028")[0]
    assert row["how"] == "closed" and row["closed"]
    _run(concern, "96028", live=False)
    assert closeout.thread_close_line("96028", LISTING) is None


def test_sweep_closes_finished_stations_one_per_line_and_skips_the_rest(concern):
    closeout.record("96028", OPENED, at=OPEN_AT)
    closeout.record("plan-path", "opened 1 claude session(s): term-mxf77yij-28e0d608\n", at=OPEN_AT)
    closeout.record("gone", "opened 1 claude session(s): term-mxf3tuuz-d54cc7ca\n", at=OPEN_AT)
    closeout.record("live", "opened 1 claude session(s): term-mxf5o0hn-d58bb728\n", at=OPEN_AT)
    for key in ("96028", "plan-path", "gone"):
        _run(concern, key, live=False)
    _run(concern, "live", live=True)
    (concern / "session-host.log").write_text(
        "2026-12-09T17:29:36.889Z session ended name=nt-term-mxf3tuuz-d54cc7ca exitCode=1\n",
        encoding="utf-8")
    listing = LISTING + ("term-mxf5o0hn-d58bb728 [terminal] live" + D + "IDLE" + D + ""
                         "REPORTED SUCCESS (x)\n")
    out = closeout.sweep(["96028", "plan-path", "gone", "live", "never"], listing)
    assert out == [{"key": "96028", "node": "term-mxf2hm0c-233b9a66", "line": LINE_96028}]
    # Missing from the listing and ended in the host log: marked gone, never on a line.
    assert closeout.open_nodes("gone") == []
    assert closeout.stations("gone")[0]["how"] == "gone"
    # The busy station with no report and the one with a live record stay open.
    assert closeout.open_nodes("plan-path") == ["term-mxf77yij-28e0d608"]
    assert closeout.open_nodes("live") == ["term-mxf5o0hn-d58bb728"]


def test_a_partial_listing_never_marks_a_node_gone_on_absence_alone(concern):
    """Regression: a node missing from a partial listing was marked gone for good."""
    closeout.record("96028", OPENED, at=OPEN_AT)
    _run(concern, "96028", live=False)
    partial = "term-desk-00000001 [terminal] the desk" + D + "BUSY\n"
    assert closeout.sweep(["96028"], partial) == []
    assert closeout.open_nodes("96028") == ["term-mxf2hm0c-233b9a66"]
    assert closeout.sweep(["96028"], LISTING)[0]["node"] == "term-mxf2hm0c-233b9a66"


def test_sweep_skips_a_station_already_closed(concern):
    closeout.record("96028", OPENED, at=OPEN_AT)
    _run(concern, "96028", live=False)
    closeout.closed("96028", "closed term-mxf2hm0c-233b9a66")
    assert closeout.sweep(["96028"], LISTING) == []


@pytest.mark.parametrize("content", ["{not json", '{"a": 1}', "[1, 2]"])
def test_one_bad_stations_file_skips_its_key_and_the_sweep_carries_on(concern, content):
    """Regression: one unreadable stations.json raised and stopped the sweep for every key."""
    closeout.record("96028", OPENED, at=OPEN_AT)
    _run(concern, "96028", live=False)
    bad = threads.prompt_folder("broken") / "stations.json"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text(content, encoding="utf-8")
    out = closeout.sweep(["broken", "96028"], LISTING)
    assert out[0]["key"] == "broken" and "warning" in out[0]
    assert out[1:] == [{"key": "96028", "node": "term-mxf2hm0c-233b9a66", "line": LINE_96028}]


def test_a_stations_file_with_a_bom_reads(concern):
    """Regression: a BOM-prefixed stations.json raised as not JSON."""
    path = threads.prompt_folder("96028") / "stations.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('﻿[{"node": "term-mxf2hm0c-233b9a66", "opened": "2026-12-10T09:00:00",'
                    ' "closed": null}]', encoding="utf-8")
    assert closeout.open_nodes("96028") == ["term-mxf2hm0c-233b9a66"]


def test_sweep_refuses_an_empty_listing_rather_than_marking_everything_gone(concern):
    closeout.record("96028", OPENED, at=OPEN_AT)
    with pytest.raises(ValueError, match="no node rows"):
        closeout.sweep(["96028"], "")
    assert closeout.open_nodes("96028") == ["term-mxf2hm0c-233b9a66"]


def test_sweep_does_nothing_with_no_canvas(concern, monkeypatch):
    closeout.record("96028", OPENED, at=OPEN_AT)
    _run(concern, "96028", live=False)
    monkeypatch.setattr(closeout, "SHIM", None)
    assert closeout.sweep(["96028"], "") == []
    assert closeout.open_nodes("96028") == ["term-mxf2hm0c-233b9a66"]


def test_the_ended_check_waits_for_the_line_to_land(concern, monkeypatch):
    """Regression: the host log was read once, before the ended line had landed."""
    reads = []

    def late(path=None):
        reads.append(1)
        return ["x session ended name=nt-term-a-00000001 exitCode=1"] if len(reads) > 2 else []

    monkeypatch.setattr(closeout, "_log_lines", late)
    monkeypatch.setattr(closeout.time, "sleep", lambda s: None)
    assert closeout._ended("term-a-00000001", wait=3.0)
    assert len(reads) == 3
    clock = iter(range(0, 100))
    monkeypatch.setattr(closeout.time, "monotonic", lambda: next(clock) * 0.25)
    monkeypatch.setattr(closeout, "_log_lines", lambda path=None: [])
    assert not closeout._ended("term-a-00000001", wait=3.0)


def test_sweep_reads_a_tree_prefixed_row():
    rows = closeout.listing_rows("  \u2514\u2500 term-mxf2hm0c-233b9a66 [terminal] t \u2014 IDLE")
    assert list(rows) == ["term-mxf2hm0c-233b9a66"]


ASK = {"item": "94999", "concern": "testdesk", "classes": ["prod-write"]}


def test_an_approval_page_keeps_its_node_and_closes_it(concern):
    page = approval.write(ASK)
    assert approval.record_shown(page, SHOWN) == "web-mxf2p6rc-44f222b5"
    assert (concern / "desk" / "testdesk" / "approvals").is_dir()
    assert approval._node_file(page).name.endswith(".node.json")
    assert approval.close_lines("94999") == [
        'sh "%s" close --node web-mxf2p6rc-44f222b5' % FAKE_SHIM]
    assert approval.mark_closed("94999", "closed web-mxf2p6rc-44f222b5\n") == [
        "web-mxf2p6rc-44f222b5"]
    assert approval.close_lines("94999") == []


def test_approval_close_lines_keep_items_apart_and_need_a_canvas(concern, monkeypatch):
    page = approval.write(ASK)
    approval.record_shown(page, SHOWN)
    other = approval.write(dict(ASK, item="94999-pmweight"))
    approval.record_shown(other, "showing web web-other-00000001\n")
    assert approval.close_lines("94999") == [
        'sh "%s" close --node web-mxf2p6rc-44f222b5' % FAKE_SHIM]
    assert approval.close_lines("95000") == []
    assert approval.record_shown(page, "no node here") is None
    monkeypatch.setattr(approval, "SHIM", None)
    assert approval.close_lines("94999") == []


def test_the_board_still_reads_only_the_pages(concern):
    page = approval.write(ASK)
    approval.record_shown(page, SHOWN)
    folder = concern / "desk" / "testdesk" / "approvals"
    assert sorted(p.name for p in folder.glob("*.html")) == [page.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]]


def _home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setattr(desksite.siteconfig, "home", lambda: home)
    return home


def test_handoff_finds_a_command_file_or_a_skill(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    assert closeout.installed("journal") is None
    (home / ".claude" / "commands").mkdir(parents=True)
    (home / ".claude" / "commands" / "journal.md").write_text("x", encoding="utf-8")
    (home / ".claude" / "skills" / "wrapup").mkdir(parents=True)
    (home / ".claude" / "skills" / "wrapup" / "SKILL.md").write_text("x", encoding="utf-8")
    assert closeout.installed("journal") == "command"
    assert closeout.installed("wrapup") == "skill"
    assert closeout.handoff_lines() == ["run /journal (installed as a command)",
                                        "run /wrapup (installed as a skill)"]


def test_handoff_skips_and_says_so_when_neither_is_there(tmp_path, monkeypatch):
    home = _home(tmp_path, monkeypatch)
    (home / ".claude" / "skills" / "journal").mkdir(parents=True)
    assert closeout.handoff_lines() == [
        "skip /journal: installed as neither a skill nor a command",
        "skip /wrapup: installed as neither a skill nor a command"]


def test_the_cli_records_and_prints_the_close_line(concern, capsys):
    reply = concern / "canvas-96028-1403.reply.txt"
    reply.write_text(OPENED, encoding="utf-8")
    listing = concern / "list.txt"
    listing.write_text(LISTING, encoding="utf-8")
    assert closeout.main(["record", "96028", str(reply)]) == 0
    assert capsys.readouterr().out.strip() == "term-mxf2hm0c-233b9a66"
    _run(concern, "96028", live=False, stamp="20991231-235959-000001")
    assert closeout.main(["close-line", "96028", "--listing", str(listing)]) == 0
    assert capsys.readouterr().out.strip() == LINE_96028
    listing.write_text("", encoding="utf-8")
    assert closeout.main(["sweep", "--keys", "96028", "--listing", str(listing)]) == 2
    assert "no node rows" in capsys.readouterr().err


def test_the_cli_sweep_names_the_key_on_each_line(concern, capsys):
    """Regression: with --keys a,b the desk could not tell which key a line belonged to."""
    closeout.record("96028", OPENED, at=OPEN_AT)
    _run(concern, "96028", live=False)
    bad = threads.prompt_folder("broken") / "stations.json"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text("{not json", encoding="utf-8")
    listing = concern / "list.txt"
    listing.write_text(LISTING, encoding="utf-8")
    assert closeout.main(["sweep", "--keys", "broken,96028", "--listing", str(listing)]) == 0
    got = capsys.readouterr()
    assert got.out == "96028\t%s\n" % LINE_96028
    assert got.err.startswith("skipped broken: ")


def test_a_missing_reply_file_is_a_clean_refusal(concern, capsys):
    """Regression: a reply file that was never saved gave a raw traceback."""
    missing = str(concern / "never-saved.reply.txt")
    for argv in (["record", "96028", missing], ["closed", "96028", missing],
                 ["page-closed", "94999", missing]):
        assert closeout.main(argv) == 2
        assert "cannot read the reply file" in capsys.readouterr().err
