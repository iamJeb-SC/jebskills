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


def _model(**over):
    model = {"concern": "scone", "when": "2026-10-19 08:42", "threads": [],
             "returned": [], "stuck": [], "swept": [], "hands": [], "decisions": []}
    model.update(over)
    return model


def _final(**over):
    model = _model(changes=[])
    model.update(over)
    return model


def test_every_section_prints_a_header_even_when_it_has_nothing():
    out = screen.render_status(_model())
    for title in ("THREADS", "RETURNED", "STUCK", "SWEPT", "YOUR HANDS", "DECISIONS"):
        assert "-- %s " % title in out
    assert "-- CHANGES " not in out


def test_the_final_block_adds_the_changes_section():
    out = screen.render_status(_final(changes=[
        {"run": "94391", "object": "cust.PurchaseEvent", "where": "sdproddw",
         "action": "+ isInternalTest column", "impact": "unmeasured, 0 readers"}]),
        final=True)
    assert "-- CHANGES " in out
    assert "unmeasured, 0 readers" in out


def test_the_header_names_the_concern_and_counts_threads_and_blocked_off_the_rows():
    out = screen.render_status(_model(threads=[
        {"item": "94266", "title": "latency bases", "age": 1},
        {"item": "94368", "title": "RFM spec", "age": 2, "blocked": True},
        {"item": "94262", "title": "retire copies", "age": 0},
    ]))
    head = out.splitlines()[0]
    assert head.startswith("DESK STATUS scone")
    assert "3 threads" in head
    assert "1 blocked" in head


def test_a_long_header_left_half_never_runs_into_the_right_half():
    out = screen.render_status(_model(
        when="2026-10-19 08:42, with a long note on the end so the halves meet"))
    head = out.splitlines()[0]
    assert "meet" + " " * screen.HEADER_GAP + "0 threads" in head


def test_an_unreadable_record_does_not_take_the_hands_section_down():
    """store.hands returns a heterogeneous list and one row may carry only unreadable."""
    out = screen.render_status(_model(hands=[
        {"unreadable": "the record for AB#94316"},
        {"item": "94391", "where": "Desktop", "task": "verify internal/test = 1,207",
         "blocks": True, "age": "1d"},
    ]))
    assert "the record for AB#94316" in out
    assert "verify internal/test = 1,207" in out


def test_a_section_holding_only_unreadable_notes_says_it_has_no_answer():
    out = screen.render_status(_model(hands=[{"unreadable": "the record for AB#94316"}]))
    assert screen.NO_ANSWER in out


def test_all_four_marker_glyphs_render_on_one_block():
    out = screen.render_status(_model(threads=[
        {"marker": " ", "item": "94266", "title": "latency bases", "age": 1},
        {"marker": "!", "item": "94368", "title": "RFM spec", "age": 2},
        {"marker": "+", "item": "94262", "title": "retire copies", "age": 0},
        {"marker": "-", "item": "94260", "title": "extension dating", "age": 6},
    ]))
    rows = [line for line in out.splitlines() if "9426" in line or "94368" in line]
    assert [line[0] for line in rows] == [" ", "!", "+", "-"]


def test_a_value_too_long_for_its_column_keeps_the_row_aligned():
    long_title = "a thread title far longer than the column it has to sit in"
    out = screen.render_status(_model(threads=[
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
    out = screen.render_status(_model(threads=[
        {"item": "94266", "title": "latency bases", "age": 5, "out": "09:14 Mon",
         "back": "--", "status": "running 2h"}]))
    assert "age 5d" in out
    assert "age 0d" not in out


def test_rule_never_runs_past_its_width():
    line = screen.rule("A SECTION TITLE LONGER THAN THE RULE IT IS SUPPOSED TO SIT INSIDE OF")
    assert len(line) == 74


def test_a_returned_run_prints_its_landing_and_verdict():
    out = screen.render_status(_model(returned=[
        {"item": "94368", "landed": "10-19 22:10", "phase": "done", "verdict": "FAIL 1 ref"},
        {"item": "94369", "landed": "10-19 22:40", "phase": "done"}]))
    row = [line for line in out.splitlines() if "94368" in line][0]
    assert "FAIL 1 ref" in row
    other = [line for line in out.splitlines() if "94369" in line][0]
    assert other.rstrip().endswith("no measurement")


def test_a_crashed_run_reaches_the_block_in_its_own_section():
    """store.stuck is the only place an orphaned run exists, so it gets a section."""
    out = screen.render_status(_model(stuck=[
        {"item": "94316", "phase": "orphaned", "verdict": None,
         "heartbeat": "2026-09-05T22:03:27", "why": "session died, nothing promotes it"},
        {"item": "94402", "phase": "build", "verdict": None,
         "heartbeat": "2026-09-09T07:10:02"},
        {"unreadable": "the record for AB#94411"},
    ]))
    assert "-- STUCK " in out
    assert "94316" in out and "orphaned" in out
    assert "could not read the record for AB#94411" in out
    assert screen.NO_ANSWER not in out


def test_an_empty_stuck_section_says_the_live_directory_was_listed():
    out = screen.render_status(_model())
    assert screen.EMPTY[screen.STUCK] in out


def test_the_swept_lines_print_as_plain_sentences():
    out = screen.render_status(_model(swept=[
        "AB#94271: record cleared, its session is gone",
        "sweep did not run: claude agents exited 1"]))
    assert "AB#94271: record cleared, its session is gone" in out
    assert "sweep did not run: claude agents exited 1" in out


def test_a_value_exactly_as_wide_as_its_column_still_leaves_a_gap():
    """A cell that fills its width must not run into the column after it."""
    exact = "x" * screen.W_THREAD_TITLE
    out = screen.render_status(_model(threads=[
        {"item": "94266", "title": exact, "age": 1, "out": "09:14 Mon"}]))
    row = [line for line in out.splitlines() if line.strip().startswith("94266")][0]
    assert exact not in row
    assert " age 1d" in row


def test_an_absent_key_never_reads_as_a_swept_and_clean_section():
    """A model half way through assembly must not print six all clears."""
    model = _model()
    del model["hands"]
    out = screen.render_status(model)
    assert screen.EMPTY[screen.HANDS] not in out
    assert screen.ABSENT % "hands" in out


def test_a_bare_string_row_in_any_section_does_not_take_the_block_down():
    out = screen.render_status(_model(
        threads=["94266 latency bases, shape unknown"],
        swept=["AB#94271: record cleared"]))
    assert "-- THREADS " in out
    assert "AB#94271: record cleared" in out


def test_a_line_break_or_a_tab_in_a_value_cannot_split_a_row():
    out = screen.render_status(_model(threads=[
        {"item": "94266", "title": "latency\nbases", "age": 1, "out": "09:14\tMon",
         "status": "running 23h"},
        {"item": "94368", "title": "RFM spec", "age": 2, "out": "09:16 Mon",
         "status": "FAIL 1 ref"}]))
    rows = [line for line in out.splitlines() if line.strip().startswith(("94266", "94368"))]
    assert len(rows) == 2
    assert "\t" not in out
    assert rows[0].index("age") == rows[1].index("age")


def test_an_unknown_decision_age_does_not_draw_the_bar_of_a_fresh_one():
    out = screen.render_status(_model(decisions=[
        {"what": "extension dating ruling", "days": None, "note": "blocks 94260"},
        {"what": "cohort window", "days": 0, "note": "raised this morning"}]))
    unknown = [line for line in out.splitlines() if "extension dating" in line][0]
    fresh = [line for line in out.splitlines() if "cohort window" in line][0]
    assert "??????????" in unknown
    assert "----------" in fresh
    assert screen.NONE_SHOWN in unknown


def test_a_hands_age_is_derived_from_since_against_the_models_own_date():
    out = screen.render_status(_model(when="2026-09-09 08:42", hands=[
        {"item": "94391", "where": "Desktop", "task": "verify internal/test = 1,207",
         "blocks": True, "check": "card reads 1207", "since": "2026-09-02"}]))
    row = [line for line in out.splitlines() if "Desktop" in line][0]
    assert row.rstrip().endswith("7d")


def test_a_hands_row_with_no_since_falls_back_to_an_age_it_carries():
    out = screen.render_status(_model(hands=[
        {"item": "94391", "where": "Desktop", "task": "verify the card", "blocks": True,
         "age": "1d"}]))
    row = [line for line in out.splitlines() if "Desktop" in line][0]
    assert row.rstrip().endswith("1d")


def test_an_age_of_nan_or_infinity_reads_as_missing_rather_than_raising():
    assert screen._age(float("nan")) == screen.NONE_SHOWN
    assert screen._age(float("inf")) == screen.NONE_SHOWN
    assert screen.bar(float("nan")) == "?" * 10


def test_the_duplicated_sentinel_still_matches_the_module_that_writes_it():
    """screen spells UNREADABLE out again rather than importing store, so a rename there
    would leave an unreadable run record rendering as a data row with every column blank
    and no filename, the crashed run visibility the STUCK section exists for, lost with
    no error."""
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
    import store
    assert screen.UNREADABLE == store.UNREADABLE


def test_a_verdict_dict_prints_the_first_measurement_and_the_count_of_the_rest():
    out = screen.render_status(_model(returned=[
        {"item": "94370", "landed": "10-19 22:10", "phase": "done", "verdict": {
            "measurements": [{"name": "rows", "before": 100, "after": 98},
                             {"name": "x", "value": 1}, {"name": "y", "value": 2}]}},
        {"item": "94371", "landed": "10-19 22:10", "phase": "done", "verdict": {
            "measurements": [{"name": "medians", "value": 301}]}},
        {"item": "94372", "landed": "10-19 22:10", "phase": "done", "verdict": None},
        {"item": "94373", "landed": "10-19 22:10", "phase": "done",
         "verdict": {"measurements": []}}]))
    rows = {}
    for line in out.splitlines():
        for item in ("94370", "94371", "94372", "94373"):
            if item in line:
                rows[item] = line
    assert "rows before 100 after 98 +2" in rows["94370"]
    assert rows["94371"].rstrip().endswith("medians 301")
    assert "no measurement" in rows["94372"]
    assert "no measurement" in rows["94373"]


def test_a_decision_row_accepts_text_and_dated():
    out = screen.render_status(_model(decisions=[
        {"text": "pick the cut point", "dated": "2026-10-14"},
        {"what": "keep the bar", "days": 2}]))
    row = [line for line in out.splitlines() if "pick the cut point" in line][0]
    assert "5d" in row
    other = [line for line in out.splitlines() if "keep the bar" in line][0]
    assert "2d" in other


def test_a_reasked_hands_row_reads_in_decisions_with_its_drop_date():
    import hands_check
    rows = hands_check.decision_rows([
        {"item": "94391", "task": "verify", "since": "2026-09-20",
         "reasked": "2026-10-07", "blocks": False}])
    out = screen.render_status(_model(when="2026-10-19 08:42", decisions=rows))
    row = [line for line in out.splitlines() if "keep or drop" in line][0]
    assert "AB#94391 keep or drop: verify" in row
    assert "12d" in row
    assert row.rstrip().endswith("drops on 2026-10-21")


def test_a_reasked_blocking_row_reads_in_decisions_with_no_drop_date():
    import hands_check
    rows = hands_check.decision_rows([
        {"item": "94391", "task": "verify", "since": "2026-09-20",
         "reasked": "2026-10-07", "blocks": True}])
    out = screen.render_status(_model(when="2026-10-19 08:42", decisions=rows))
    row = [line for line in out.splitlines() if "keep or drop" in line][0]
    assert row.rstrip().endswith("holds UAT, will not drop; release by name")
    assert "drops on" not in row
