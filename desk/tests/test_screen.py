import pathlib
import sys

import screen


def test_rule_is_fixed_width():
    line = screen.rule("THREADS")
    assert line.startswith("-- THREADS ")
    assert len(line) == 74


def test_bar_saturates_rather_than_overflowing():
    assert screen.bar(4) == "####------"
    assert screen.bar(30) == "##########"
    assert screen.bar(0) == "----------"


def test_empty_alerts_state_their_coverage():
    out = screen.render_open({"alerts": [], "alert_scope": "cust schema only",
                              "threads": [], "hands": [], "decisions": [],
                              "outside": [], "today": [], "window": "1M"})
    assert "cust schema only" in out
    assert "no alerts" not in out.lower().replace("covered", "")


def test_close_shows_before_and_after():
    out = screen.render_close({"alerts": [], "alert_scope": "cust schema only",
                               "threads": [], "hands": [], "decisions": [],
                               "outside": [], "today": [], "window": "1M",
                               "changes": [], "undocketed": [],
                               "ado": [{"item": "94391", "title": "flag",
                                        "before": "Active", "after": "UAT",
                                        "why": "db half proven"}]})
    assert "Active -> UAT" in out


def _open_model(**over):
    model = {"when": "2026-09-09 08:42", "window": "1M", "alert_scope": "cust schema only",
             "alerts": [], "threads": [], "stuck": [], "hands": [], "decisions": [],
             "outside": [], "today": []}
    model.update(over)
    return model


def _close_model(**over):
    model = _open_model()
    model.update({"changes": [], "ado": [], "undocketed": []})
    model.update(over)
    return model


def test_every_section_prints_a_header_even_when_it_has_nothing():
    out = screen.render_open(_open_model())
    for title in ("OVERNIGHT", "THREADS", "LEAKS", "YOUR HANDS", "DECISIONS", "OUTSIDE",
                  "TODAY"):
        assert "-- %s " % title in out


def test_an_unreadable_record_does_not_take_the_hands_section_down():
    """store.hands returns a heterogeneous list and one row may carry only unreadable."""
    out = screen.render_open(_open_model(hands=[
        {"unreadable": "the record for AB#94316"},
        {"item": "94391", "where": "Desktop", "task": "verify internal/test = 1,207",
         "blocks": True, "age": "1d"},
    ]))
    assert "the record for AB#94316" in out
    assert "verify internal/test = 1,207" in out


def test_a_reconcile_failure_says_there_is_no_answer_rather_than_no_work():
    """The one unavailable row alone means the feed did not answer at all."""
    out = screen.render_open(_open_model(
        threads=[{"unavailable": "az login expired"}]))
    assert "az login expired" in out
    assert screen.NO_ANSWER in out


def test_a_board_failure_leaves_the_real_rows_and_only_blanks_the_enrichment():
    """The unavailable row sits alongside real rows, so the rows still print."""
    out = screen.render_open(_open_model(threads=[
        {"unavailable": "the board feed could not be read"},
        {"item": "94266", "title": "latency bases", "age": 1, "out": "09:14 Mon",
         "back": "--", "status": "running 23h"},
    ]))
    assert "the board feed could not be read" in out
    assert "latency bases" in out
    assert screen.NO_ANSWER not in out


def test_all_four_marker_glyphs_render_on_one_screen():
    out = screen.render_open(_open_model(threads=[
        {"marker": " ", "item": "94266", "title": "latency bases", "age": 1},
        {"marker": "!", "item": "94368", "title": "RFM spec", "age": 2},
        {"marker": "+", "item": "94262", "title": "retire copies", "age": 0},
        {"marker": "-", "item": "94260", "title": "extension dating", "age": 6},
    ]))
    rows = [line for line in out.splitlines() if "9426" in line or "94368" in line]
    assert [line[0] for line in rows] == [" ", "!", "+", "-"]


def test_a_value_too_long_for_its_column_keeps_the_row_aligned():
    long_title = "a thread title far longer than the column it has to sit in"
    out = screen.render_open(_open_model(threads=[
        {"item": "94266", "title": long_title, "age": 1, "out": "09:14 Mon",
         "back": "--", "status": "running 23h"},
        {"item": "94368", "title": "RFM spec", "age": 2, "out": "09:16 Mon",
         "back": "22:10", "status": "FAIL 1 ref"},
    ]))
    rows = [line for line in out.splitlines() if line.strip().startswith(("94266", "94368"))]
    assert len(rows) == 2
    assert long_title not in out
    assert rows[0].index("age") == rows[1].index("age")
    assert rows[0].index("out") == rows[1].index("out")


def test_thread_age_runs_from_the_thread_opening_not_from_todays_dispatch():
    out = screen.render_open(_open_model(threads=[
        {"item": "94266", "title": "latency bases", "age": 5, "out": "09:14 Mon",
         "back": "--", "status": "running 2h"}]))
    assert "age 5d" in out
    assert "age 0d" not in out


def test_close_carries_the_opens_sections_and_the_three_it_adds():
    out = screen.render_close({
        "when": "2026-09-09 17:30", "window": "1M", "alert_scope": "cust schema only",
        "alerts": [], "threads": [], "stuck": [], "hands": [], "decisions": [],
        "outside": [], "today": [], "changes": [], "ado": [], "undocketed": []})
    for title in ("OVERNIGHT", "THREADS", "LEAKS", "YOUR HANDS", "DECISIONS", "OUTSIDE",
                  "TODAY", "CHANGES", "ADO", "UNDOCKETED"):
        assert "-- %s " % title in out


def test_the_header_counts_threads_and_blocked_off_the_rows():
    out = screen.render_open(_open_model(window="1M", threads=[
        {"item": "94266", "title": "latency bases", "age": 1},
        {"item": "94368", "title": "RFM spec", "age": 2, "blocked": True},
        {"item": "94262", "title": "retire copies", "age": 0},
    ]))
    head = out.splitlines()[0]
    assert "window 1M" in head
    assert "3 threads" in head
    assert "1 blocked" in head


def test_rule_never_runs_past_its_width():
    line = screen.rule("A SECTION TITLE LONGER THAN THE RULE IT IS SUPPOSED TO SIT INSIDE OF")
    assert len(line) == 74


def test_a_crashed_run_reaches_the_screen_in_its_own_section():
    """store.stuck is the only place an orphaned run exists, so it gets a section."""
    out = screen.render_open(_open_model(stuck=[
        {"item": "94316", "phase": "orphaned", "verdict": None,
         "heartbeat": "2026-09-05T22:03:27", "why": "session died, nothing promotes it"},
        {"item": "94402", "phase": "build", "verdict": None,
         "heartbeat": "2026-09-09T07:10:02"},
        {"unreadable": "the record for AB#94411"},
    ]))
    assert "-- LEAKS " in out
    assert "94316" in out and "orphaned" in out
    assert "could not read the record for AB#94411" in out
    assert screen.NO_ANSWER not in out


def test_an_empty_leaks_section_says_both_directories_were_listed():
    out = screen.render_open(_open_model())
    assert screen.EMPTY[screen.LEAKS] in out


def test_a_value_exactly_as_wide_as_its_column_still_leaves_a_gap():
    """A cell that fills its width must not run into the column after it."""
    exact = "x" * screen.W_THREAD_TITLE
    out = screen.render_open(_open_model(threads=[
        {"item": "94266", "title": exact, "age": 1, "out": "09:14 Mon"}]))
    row = [line for line in out.splitlines() if line.strip().startswith("94266")][0]
    assert exact not in row
    assert " age 1d" in row


def test_a_long_header_left_half_never_runs_into_the_right_half():
    out = screen.render_open(_open_model(
        when="2026-09-09 08:42, not on the large window so the brief count is cut"))
    head = out.splitlines()[0]
    assert "cut" + " " * screen.HEADER_GAP + "window 1M" in head


def test_an_absent_key_never_reads_as_a_swept_and_clean_section():
    """A model half way through assembly must not print six all clears."""
    model = _open_model()
    del model["hands"]
    out = screen.render_open(model)
    assert screen.EMPTY[screen.HANDS] not in out
    assert screen.ABSENT % "hands" in out


def test_an_absent_alerts_key_still_states_the_sweep_scope():
    model = _open_model()
    del model["alerts"]
    out = screen.render_open(model)
    assert "cust schema only" in out
    assert screen.ABSENT % "alerts" in out


def test_a_bare_string_row_in_any_section_does_not_take_the_screen_down():
    out = screen.render_open(_open_model(
        threads=["94266 latency bases, shape unknown"],
        outside=["Tom, chasing the role assignments"],
        today=["dispatch 94269 Salesforce ingest"]))
    assert "-- THREADS " in out
    assert "dispatch 94269 Salesforce ingest" in out


def test_a_line_break_or_a_tab_in_a_value_cannot_split_a_row():
    out = screen.render_open(_open_model(threads=[
        {"item": "94266", "title": "latency\nbases", "age": 1, "out": "09:14\tMon",
         "status": "running 23h"},
        {"item": "94368", "title": "RFM spec", "age": 2, "out": "09:16 Mon",
         "status": "FAIL 1 ref"}]))
    rows = [line for line in out.splitlines() if line.strip().startswith(("94266", "94368"))]
    assert len(rows) == 2
    assert "\t" not in out
    assert rows[0].index("age") == rows[1].index("age")


def test_an_unknown_decision_age_does_not_draw_the_bar_of_a_fresh_one():
    out = screen.render_open(_open_model(decisions=[
        {"what": "extension dating ruling", "days": None, "note": "blocks 94260"},
        {"what": "cohort window", "days": 0, "note": "raised this morning"}]))
    unknown = [line for line in out.splitlines() if "extension dating" in line][0]
    fresh = [line for line in out.splitlines() if "cohort window" in line][0]
    assert "??????????" in unknown
    assert "----------" in fresh
    assert screen.NONE_SHOWN in unknown


def test_a_hands_age_is_derived_from_since_against_the_models_own_date():
    out = screen.render_open(_open_model(when="2026-09-09 08:42", hands=[
        {"item": "94391", "where": "Desktop", "task": "verify internal/test = 1,207",
         "blocks": True, "check": "card reads 1207", "since": "2026-09-02"}]))
    row = [line for line in out.splitlines() if "Desktop" in line][0]
    assert row.rstrip().endswith("7d")


def test_a_hands_row_with_no_since_falls_back_to_an_age_it_carries():
    out = screen.render_open(_open_model(hands=[
        {"item": "94391", "where": "Desktop", "task": "verify the card", "blocks": True,
         "age": "1d"}]))
    row = [line for line in out.splitlines() if "Desktop" in line][0]
    assert row.rstrip().endswith("1d")


def test_the_alert_coverage_line_does_not_claim_the_returned_run_rows():
    out = screen.render_open(_open_model(alerts=[
        {"kind": "BACK", "text": "94368 RFM spec returned 22:10, falsified FAIL"}]))
    coverage = [line for line in out.splitlines() if "swept" in line][0]
    assert "cust schema only" in coverage
    assert "run store" in coverage


def test_an_age_of_nan_or_infinity_reads_as_missing_rather_than_raising():
    assert screen._age(float("nan")) == screen.NONE_SHOWN
    assert screen._age(float("inf")) == screen.NONE_SHOWN
    assert screen.bar(float("nan")) == "?" * 10


def test_the_duplicated_sentinels_still_match_the_modules_that_write_them():
    """Final review item 5: screen spells UNAVAILABLE and UNREADABLE out again rather
    than importing feeds and store, so a rename on either side would leave an unreadable
    run record rendering as a data row with every column blank and no filename, which is
    the crashed run visibility the LEAKS section exists for, lost with no error."""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    import feeds
    import seen
    import store
    assert screen.UNAVAILABLE == feeds.UNAVAILABLE
    assert screen.UNREADABLE == store.UNREADABLE
    assert screen.NEW == seen.NEW


def test_an_arrival_does_not_print_new_to_New():
    """Final review item 7: seen.NEW is lowercase so it cannot be read as the Azure
    Boards state New, and the row printed it raw as new -> New, which is that confusion
    back again."""
    out = screen.render_close(_close_model(ado=[
        {"item": "94500", "title": "RFM window", "before": screen.NEW, "after": "New",
         "why": "opened this morning"}]))
    row = [line for line in out.splitlines() if "94500" in line][0]
    assert "first seen -> New" in row
    assert "new -> New" not in row


def test_a_real_before_state_is_not_translated():
    out = screen.render_close(_close_model(ado=[
        {"item": "94501", "title": "renewal view", "before": "Active",
         "after": "Resolved", "why": "db half proven"}]))
    row = [line for line in out.splitlines() if "94501" in line][0]
    assert "Active -> Resolved" in row


def test_an_outside_row_with_no_date_does_not_claim_nobody_was_asked():
    """Final review item 4: a blank asked column used to print not asked, which is a
    confident claim about a person outside the team made out of a missing clause."""
    out = screen.render_open(_open_model(outside=[
        {"who": "Tom and Jesse", "what": "12 role assignments", "waiting": "the cutover"}]))
    row = [line for line in out.splitlines() if "Tom and Jesse" in line][0]
    assert screen.UNDATED in row
    assert screen.NOT_ASKED not in row


def test_an_outside_row_prints_not_asked_only_when_the_caller_says_so():
    out = screen.render_open(_open_model(outside=[
        {"who": "Norma", "what": "a UAT reviewer", "asked": screen.NOT_ASKED,
         "waiting": "ten stories"}]))
    row = [line for line in out.splitlines() if "Norma" in line][0]
    assert screen.NOT_ASKED in row
    assert screen.UNDATED not in row
