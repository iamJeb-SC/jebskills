import datetime as dt

import pytest

import dispatch
import threads


AT = dt.datetime(2026, 9, 9, 13, 41)


@pytest.fixture
def launch(tmp_path, monkeypatch):
    """launch_line with a real saved brief behind it, since the line has to point at one."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = dispatch.save_prompt("94266", dt.date(2026, 9, 9), "Build both bases.", at=AT)

    def line(*args, **kwargs):
        return dispatch.launch_line(*args, brief=path, at=AT, **kwargs)
    line.path = path
    return line


def test_launch_line_naming(launch):
    d = dt.date(2026, 9, 9)
    assert launch("94266", d, "latency bases") == (
        'claude -n "94266_9-9_latency bases" --model opus --effort high '
        '"/work 94266 brief: the block headed ## Dispatched 13:41, starting at line 3, '
        'in %s. Read that block whole from that line and run it as the task."'
        % launch.path.as_posix())


def test_launch_line_drops_the_item_when_there_is_none(launch):
    d = dt.date(2026, 9, 9)
    assert launch(None, d, "scone alerting rules") == (
        'claude -n "9-9_scone alerting rules" --model opus --effort high '
        '"/work brief: the block headed ## Dispatched 13:41, starting at line 3, in %s. '
        'Read that block whole from that line and run it as the task."'
        % launch.path.as_posix())


def test_tier_defaults_to_the_ceiling_without_an_explicit_reason(launch):
    d = dt.date(2026, 9, 9)
    assert "--model opus --effort high" in launch("1", d, "x")
    assert "--model sonnet" in launch(
        "1", d, "x", mechanical="brief names every file, interface and number")


def test_a_run_that_deploys_cannot_be_dropped_below_the_ceiling(launch):
    d = dt.date(2026, 9, 9)
    line = launch("1", d, "x", deploys=True, mechanical="looks simple")
    assert "--model opus" in line


def test_every_brief_carries_the_three_blocks():
    text = dispatch.assemble("94266", "Build both latency bases.",
                             owned=["sql/11_cohort_latency.sql"],
                             forbidden=["model.tmdl"],
                             traps=["usp_PurchaseEventLoad is defined twice."])
    assert "prddb09" in text
    assert "SOQL" in text
    assert "sql/11_cohort_latency.sql" in text
    assert "model.tmdl" in text
    assert "defined twice" in text


def test_conflicting_file_ownership_refuses_dispatch():
    with pytest.raises(dispatch.Conflict) as e:
        dispatch.check_conflict(["sql/11_cohort_latency.sql"],
                                {"94391": ["sql/11_cohort_latency.sql"]})
    assert "94391" in str(e.value)


# The asymmetry is the whole point of the tier rule, so each way it can be quietly
# lost gets its own test rather than being read off the two above.

@pytest.mark.parametrize("reason", ["", "   ", "\t"])
def test_an_empty_mechanical_reason_is_not_a_stated_reason(reason, launch):
    """An absence of a reason is not a reason, and a blank string is an absence."""
    line = launch("1", dt.date(2026, 9, 9), "x", mechanical=reason)
    assert "--model opus --effort high" in line


def test_mechanical_is_a_reason_and_never_a_boolean(launch):
    """mechanical=True carries no reason, and truthiness would drop the tier anyway."""
    with pytest.raises(ValueError):
        launch("1", dt.date(2026, 9, 9), "x", mechanical=True)


def test_a_published_number_holds_the_ceiling_against_a_real_reason(launch):
    line = launch(
        "94266", dt.date(2026, 9, 9), "restate repeat rate", published=True,
        mechanical="the brief names every file, interface and number")
    assert "--model opus --effort high" in line


def test_the_ceiling_is_held_when_both_overrides_are_set(launch):
    line = launch(
        "94266", dt.date(2026, 9, 9), "cutover", deploys=True, published=True,
        mechanical="transcription only")
    assert "--model opus --effort high" in line


def test_a_title_that_would_break_the_quoting_is_refused(launch):
    """A quote in the title ends the -n argument early and renames the session."""
    with pytest.raises(ValueError):
        launch("1", dt.date(2026, 9, 9), 'latency "bases"')


def test_a_title_carrying_history_expansion_is_refused(launch):
    """The line is pasted into an interactive bash, where ! expands against history."""
    with pytest.raises(ValueError):
        launch("1", dt.date(2026, 9, 9), "fix it now!")


def test_a_title_with_a_line_break_is_refused(launch):
    with pytest.raises(ValueError):
        launch("1", dt.date(2026, 9, 9), "latency\nbases")


def test_an_empty_title_is_refused(launch):
    with pytest.raises(ValueError):
        launch("1", dt.date(2026, 9, 9), "   ")


def test_an_empty_item_is_refused_rather_than_read_as_no_item(launch):
    """None means no work item. An empty string means a variable that came back empty."""
    with pytest.raises(ValueError):
        launch("", dt.date(2026, 9, 9), "latency bases")


def test_a_date_that_is_not_a_date_is_refused(launch):
    with pytest.raises(ValueError):
        launch("1", "2026-09-09", "latency bases")


# Conflict checking.

def test_a_conflict_survives_case_and_separator_differences():
    """Windows compares file names case insensitively and takes either separator."""
    with pytest.raises(dispatch.Conflict) as e:
        dispatch.check_conflict([r"SQL\11_Cohort_Latency.SQL"],
                                {"94391": ["sql/11_cohort_latency.sql"]})
    assert "94391" in str(e.value)


def test_a_conflict_survives_a_dot_segment():
    with pytest.raises(dispatch.Conflict):
        dispatch.check_conflict(["./sql/a.sql"], {"94391": ["sql/b/../a.sql"]})


def test_a_clear_dispatch_returns_rather_than_raising():
    assert dispatch.check_conflict(
        ["sql/11_cohort_latency.sql"], {"94391": ["model.tmdl"]}) is None


def test_no_live_threads_is_no_conflict():
    assert dispatch.check_conflict(["sql/a.sql"], {}) is None


def test_the_conflict_names_every_thread_that_owns_a_declared_file():
    with pytest.raises(dispatch.Conflict) as e:
        dispatch.check_conflict(["sql/a.sql", "model.tmdl"],
                                {"94391": ["sql/a.sql"], "94266": ["model.tmdl"]})
    message = str(e.value)
    assert "94391" in message and "94266" in message


def test_an_empty_declared_file_is_refused():
    """A blank path matches nothing, so the check would pass by saying nothing."""
    with pytest.raises(ValueError):
        dispatch.check_conflict(["  "], {"94391": ["sql/a.sql"]})


def test_a_bare_string_of_files_is_refused_rather_than_read_as_characters():
    with pytest.raises(ValueError):
        dispatch.check_conflict("sql/a.sql", {"94391": ["sql/a.sql"]})


# Assembly.

def test_a_thread_with_no_traps_still_carries_the_trap_block():
    text = dispatch.assemble("94266", "Build both latency bases.",
                             owned=["sql/11_cohort_latency.sql"],
                             forbidden=[], traps=[])
    assert "Traps" in text
    assert "no traps" in text.lower()
    assert "must not touch" in text.lower()


def test_the_brief_says_to_hand_lines_back_rather_than_editing_them():
    text = dispatch.assemble("94266", "x", owned=["a.sql"], forbidden=["b.tmdl"],
                             traps=[])
    assert "hand" in text.lower()


def test_the_brief_opens_with_its_heading_and_carries_no_work_line():
    """/work rides the launch line. A /work line in a pasted block was measured never to
    fire, so leaving one in the brief only invites that paste again."""
    text = dispatch.assemble("94266", "x", owned=["a.sql"], forbidden=[], traps=[])
    assert text.splitlines()[0] == "# Dispatch 94266"
    assert not any(line.lstrip().startswith("/work") for line in text.splitlines())


def test_a_slug_thread_invokes_work_with_its_slug_on_the_launch_line(tmp_path,
                                                                    monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    brief = dispatch.assemble("scone-alerting", "x", owned=["a.md"], forbidden=[],
                              traps=[])
    path = dispatch.save_prompt("scone-alerting", dt.date(2026, 9, 9), brief, at=AT)
    line = dispatch.launch_line("scone-alerting", dt.date(2026, 9, 9), "alerting rules",
                                brief=path, at=AT)
    assert '"/work scone-alerting brief: ' in line


def test_an_itemless_brief_opens_with_the_bare_heading():
    text = dispatch.assemble(None, "Draft the alerting rules.", owned=["a.md"],
                             forbidden=[], traps=[])
    assert text.splitlines()[0] == "# Dispatch"


def test_the_launch_line_is_one_line_carrying_work_first_in_its_prompt(launch):
    line = launch("94266", dt.date(2026, 9, 9), "latency bases")
    assert "\n" not in line and "\r" not in line
    prompt = line.split('" ', 1)[1].split('"', 1)[1]
    assert prompt.startswith("/work 94266 brief: ")


def test_the_launch_line_names_a_block_that_holds_the_whole_brief(tmp_path, monkeypatch):
    """The session reads the block the line names, so that block has to be the brief
    exactly, with the brief starting at its heading and not at a /work line."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    brief = dispatch.assemble("94266", "Build the views.", owned=["a.sql"],
                              forbidden=["b.tmdl"], traps=["```fenced``` trap"])
    early = dt.datetime(2026, 9, 9, 9, 5)
    dispatch.save_prompt("94266", dt.date(2026, 9, 9), "An earlier wave.", at=early)
    path = dispatch.save_prompt("94266", dt.date(2026, 9, 9), brief, at=AT)
    line = dispatch.launch_line("94266", dt.date(2026, 9, 9), "views", brief=path, at=AT)
    start = path.read_text(encoding="utf-8").splitlines().index("## Dispatched 13:41") + 1
    assert "## Dispatched 13:41, starting at line %d, in %s." % (
        start, path.as_posix()) in line
    assert start > 1
    lines = path.read_text(encoding="utf-8").splitlines()
    block = _blocks_in(lines[lines.index("## Dispatched 13:41"):])[0]
    body = [row for row in block if row.strip()]
    fence = body[0]
    assert set(fence) == {"`"} and len(fence) >= 4
    assert body[-1] == fence
    inner = "\n".join(block[block.index(fence) + 1:len(block) - 1 - block[::-1].index(fence)])
    assert inner.strip() == brief.strip()
    assert inner.lstrip().startswith("# Dispatch 94266")


def test_a_launch_line_without_a_saved_brief_is_refused():
    """A line with no /work on it starts an ordinary session that writes no record."""
    with pytest.raises(TypeError):
        dispatch.launch_line("1", dt.date(2026, 9, 9), "x")


def test_a_brief_that_does_not_exist_is_refused(tmp_path):
    with pytest.raises(ValueError):
        dispatch.launch_line("1", dt.date(2026, 9, 9), "x",
                             brief=tmp_path / "missing.md", at=AT)


def test_a_relative_brief_path_is_refused(launch):
    with pytest.raises(ValueError):
        dispatch.launch_line("1", dt.date(2026, 9, 9), "x",
                             brief="_Runs/threads/94266/2026-09-09.md", at=AT)


def test_a_brief_without_the_named_heading_is_refused(launch):
    with pytest.raises(ValueError):
        dispatch.launch_line("1", dt.date(2026, 9, 9), "x", brief=launch.path,
                             at=dt.datetime(2026, 9, 9, 8, 0))


def test_a_brief_holding_the_heading_twice_is_refused(tmp_path):
    path = tmp_path / "2026-09-09.md"
    path.write_text("## Dispatched 13:41\n\nx\n\n## Dispatched 13:41\n\ny\n",
                    encoding="utf-8")
    with pytest.raises(ValueError):
        dispatch.launch_line("1", dt.date(2026, 9, 9), "x", brief=path, at=AT)


def test_a_brief_path_that_would_break_the_quoting_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path / "a$b")
    path = dispatch.save_prompt("94266", dt.date(2026, 9, 9), "x", at=AT)
    with pytest.raises(ValueError):
        dispatch.launch_line("1", dt.date(2026, 9, 9), "x", brief=path, at=AT)


def test_a_dispatch_time_that_is_only_a_date_is_refused(launch):
    with pytest.raises(ValueError):
        dispatch.launch_line("1", dt.date(2026, 9, 9), "x", brief=launch.path,
                             at=dt.date(2026, 9, 9))


def test_an_itemless_brief_drops_the_item_rather_than_printing_none():
    text = dispatch.assemble(None, "Draft the alerting rules.", owned=["a.md"],
                             forbidden=[], traps=[])
    assert "None" not in text


def test_a_brief_with_no_task_is_refused():
    with pytest.raises(ValueError):
        dispatch.assemble("94266", "   ", owned=["a.sql"], forbidden=[], traps=[])


def test_the_house_constraints_carry_every_clause_they_are_meant_to():
    text = dispatch.assemble("94266", "x", owned=["a.sql"], forbidden=[], traps=[])
    for clause in ["prddb09", "sdproddw", "SOQL", "Apex", "SELECT", "LIMIT",
                   "scprod", "scratchpad", "dry run"]:
        assert clause in text, clause


def test_a_trap_carrying_a_fence_still_reads_back():
    fence = "```"
    text = dispatch.assemble("94266", "x", owned=["a.sql"], forbidden=[],
                             traps=[fence + " in a trap is still a trap"])
    assert fence + " in a trap is still a trap" in text


# Saving.

def test_the_prompt_is_saved_under_the_thread_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    path = dispatch.save_prompt("94266", dt.date(2026, 9, 9), "Build both bases.")
    assert path.parent == tmp_path / "_Runs" / "threads" / "94266"
    assert "Build both bases." in path.read_text(encoding="utf-8")


def test_a_prompt_the_lint_would_reject_is_saved_verbatim(tmp_path, monkeypatch):
    """The saved prompt is a record of what was dispatched, not authored prose."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    text = "Measure the gap — both bases — against 301."
    path = dispatch.save_prompt("94266", dt.date(2026, 9, 9), text)
    assert text in path.read_text(encoding="utf-8")


def test_a_prompt_carrying_a_fence_is_not_cut_short_by_the_wrapper(tmp_path,
                                                                   monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    text = dispatch.assemble("94266", "x", owned=["a.sql"], forbidden=[], traps=[])
    path = dispatch.save_prompt("94266", dt.date(2026, 9, 9), text)
    on_disk = path.read_text(encoding="utf-8")
    assert text in on_disk
    assert on_disk.count("a.sql") == 1


def test_two_prompts_in_one_day_both_survive(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    d = dt.date(2026, 9, 9)
    first = dispatch.save_prompt("94266", d, "First dispatch.",
                                 at=dt.datetime(2026, 9, 9, 9, 5))
    second = dispatch.save_prompt("94266", d, "Second dispatch.", at=AT)
    assert first == second
    on_disk = second.read_text(encoding="utf-8")
    assert "First dispatch." in on_disk and "Second dispatch." in on_disk


def test_two_prompts_in_one_minute_are_refused_rather_than_sharing_a_heading(
        tmp_path, monkeypatch):
    """The launch line names a block by its heading, so two under one heading would
    leave the session to pick either brief."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    d = dt.date(2026, 9, 9)
    path = dispatch.save_prompt("94266", d, "First dispatch.", at=AT)
    with pytest.raises(ValueError):
        dispatch.save_prompt("94266", d, "Second dispatch.", at=AT)
    assert "Second dispatch." not in path.read_text(encoding="utf-8")


def test_an_empty_prompt_is_refused_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    with pytest.raises(ValueError):
        dispatch.save_prompt("94266", dt.date(2026, 9, 9), "   ")
    assert not (tmp_path / "_Runs" / "threads" / "94266").exists()


def test_a_key_that_walks_out_of_the_thread_store_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(threads, "REPO", tmp_path)
    with pytest.raises(ValueError):
        dispatch.save_prompt("../escaped", dt.date(2026, 9, 9), "x")


# Containment, absolute paths, and the one path the house block names.

def test_a_folder_another_thread_holds_collides_with_a_file_inside_it():
    """A wave author declaring a folder is ordinary, and it owns what is under it."""
    with pytest.raises(dispatch.Conflict) as e:
        dispatch.check_conflict(["docs/Findings.md"], {"94391": ["docs"]})
    assert "94391" in str(e.value)
    assert "docs/Findings.md" in str(e.value)


def test_a_folder_this_run_declares_collides_with_a_file_another_thread_holds():
    with pytest.raises(dispatch.Conflict) as e:
        dispatch.check_conflict(["docs"], {"94391": ["docs/Findings.md"]})
    assert "94391" in str(e.value)


def test_containment_reads_the_separator_rather_than_the_prefix():
    """docs2 is not inside docs, and a bare string prefix test would say it was."""
    assert dispatch.check_conflict(["docs2/Findings.md"], {"94391": ["docs"]}) is None


def test_a_nested_file_collides_with_the_folder_above_it():
    with pytest.raises(dispatch.Conflict):
        dispatch.check_conflict(["sql/cohort/11.sql"], {"94391": ["sql"]})


def test_an_absolute_path_matches_the_repo_relative_form():
    """The house rules ask agents for absolute paths, so that is the form that arrives."""
    absolute = str(threads.repo_root() / "sql" / "11_cohort_latency.sql")
    with pytest.raises(dispatch.Conflict) as e:
        dispatch.check_conflict([absolute], {"94391": ["sql/11_cohort_latency.sql"]})
    assert "94391" in str(e.value)


def test_a_repo_relative_path_matches_the_absolute_form_a_thread_holds():
    absolute = str(threads.repo_root() / "sql" / "11_cohort_latency.sql")
    with pytest.raises(dispatch.Conflict):
        dispatch.check_conflict(["sql/11_cohort_latency.sql"], {"94391": [absolute]})


def test_an_absolute_path_outside_the_repo_is_refused_rather_than_missed():
    with pytest.raises(ValueError):
        dispatch.check_conflict([r"D:\somewhere\else\a.sql"], {"94391": ["sql/a.sql"]})


def test_a_worktree_path_is_refused_rather_than_compared_against_another_tree():
    outside = str(threads.repo_root().parent / "PowerBI-other" / "sql" / "a.sql")
    with pytest.raises(ValueError):
        dispatch.check_conflict([outside], {"94391": ["sql/a.sql"]})


def test_a_path_that_climbs_above_the_repo_root_is_refused():
    with pytest.raises(ValueError):
        dispatch.check_conflict(["../elsewhere/a.sql"], {"94391": ["sql/a.sql"]})


def test_the_repo_root_itself_is_refused_rather_than_owning_everything():
    with pytest.raises(ValueError):
        dispatch.check_conflict(["."], {"94391": ["sql/a.sql"]})


def test_a_leading_slash_is_read_as_repo_relative():
    with pytest.raises(dispatch.Conflict):
        dispatch.check_conflict(["/sql/a.sql"], {"94391": ["sql/a.sql"]})


def test_the_scratchpad_clause_names_the_item_rather_than_a_template():
    text = dispatch.assemble("94266", "x", owned=["a.sql"], forbidden=[], traps=[])
    assert "a folder named 94266" in text
    for placeholder in ["<scratchpad>", "<item>", "<agent-label>", "@item-folder@"]:
        assert placeholder not in text, placeholder


def test_an_itemless_brief_says_where_to_get_the_folder_name():
    text = dispatch.assemble(None, "x", owned=["a.sql"], forbidden=[], traps=[])
    assert "@item-folder@" not in text
    assert "launch line" in text


def test_the_house_block_still_carries_the_marker_it_substitutes():
    """An edit that drops the marker would ship a template, so it fails here instead."""
    assert "@item-folder@" in dispatch.HOUSE


def test_the_saved_prompt_lands_beside_the_thread_file(tmp_path, monkeypatch):
    """Same key, so a thread renamed by adopt and its prompts are found together."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    threads.append_trap("94266", "usp_PurchaseEventLoad is defined twice.")
    path = dispatch.save_prompt("94266", dt.date(2026, 9, 9), "x")
    assert path.parent.parent == threads.thread_path("94266").parent


def _blocks_in(lines):
    """One list of lines per dispatched block, split on a line starting with DISPATCHED.

    The split is part of the rule rather than decoration, and leaving it out was a real
    hole in the first version of this helper. Scanning a whole file for the marker agrees
    with the stated rule on every file this module writes today, so the test passed while
    testing something narrower than the skill says, and DISPATCHED was load bearing only
    in an assertion beside it rather than in the rebuild itself.
    """
    blocks = []
    current = None
    for line in lines:
        if line.startswith(dispatch.DISPATCHED):
            current = []
            blocks.append(current)
            continue
        if current is not None:
            current.append(line)
    return blocks


def _owned_in(lines):
    """The fence immediately after OWNED_MARKER in one block, or nothing without one."""
    for index, line in enumerate(lines):
        if line.strip() != dispatch.OWNED_MARKER:
            continue
        cursor = index + 1
        while cursor < len(lines) and not lines[cursor].strip():
            cursor += 1
        if cursor >= len(lines) or not lines[cursor].lstrip().startswith("```"):
            return []
        fence = lines[cursor].strip()
        cursor += 1
        found = []
        while cursor < len(lines) and lines[cursor].strip() != fence:
            if lines[cursor].strip():
                found.append(lines[cursor].strip())
            cursor += 1
        return found
    return []


def owned_from_prompts(key):
    """The wave plan's own rebuild, written exactly as SKILL.md states it.

    Nothing stores which thread has which files out, so the desk recovers it from the
    saved prompts: every dated file in the thread's prompt folder, every dispatched
    block in each file, and the fence immediately after OWNED_MARKER inside that block.
    This lives in the tests because the real caller is skill text, which no test can
    execute, and the dependency it puts on two strings in dispatch.py is otherwise
    untested from either side.
    """
    found = []
    folder = threads.prompt_folder(key)
    if not folder.is_dir():
        return found
    for path in sorted(folder.glob("*.md")):
        for block in _blocks_in(path.read_text(encoding="utf-8").splitlines()):
            found.extend(_owned_in(block))
    return found


def test_a_saved_brief_parses_back_to_the_owned_set_the_skill_reads(tmp_path, monkeypatch):
    """Round 5: the wave plan rests on two strings in this module and nothing tested
    them from either side. Reword either one and the parse returns an empty owned set,
    check_conflict clears a dispatch that should have been waved, and two runs edit one
    file with nothing anywhere saying so."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    brief = dispatch.assemble(
        "94266", "Build the real-only latency views.",
        owned=["sql/11_cohort_latency.sql", "docs/Findings.md"],
        forbidden=["docs/BRD.md"],
        traps=["The view is stale until Desktop is reopened."])
    dispatch.save_prompt("94266", dt.date(2026, 9, 8), brief)
    assert owned_from_prompts("94266") == [
        "sql/11_cohort_latency.sql", "docs/Findings.md"]
    with pytest.raises(dispatch.Conflict):
        dispatch.check_conflict(
            ["sql/11_cohort_latency.sql"], {"94266": owned_from_prompts("94266")})


def test_the_rebuild_takes_every_day_and_every_block_and_never_the_forbidden_fence(
        tmp_path, monkeypatch):
    """The three ways a loose reading of the same rule passes a real collision: reading
    only today's file, reading only the newest block, and reaching for the next fence in
    a brief that declared no files, which is the forbidden set."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    monday = dispatch.assemble("94266", "x", owned=["sql/monday.sql"], forbidden=[],
                               traps=[])
    wednesday_first = dispatch.assemble("94266", "x", owned=["sql/wed_one.sql"],
                                        forbidden=[], traps=[])
    wednesday_second = dispatch.assemble("94266", "x", owned=["sql/wed_two.sql"],
                                         forbidden=[], traps=[])
    dispatch.save_prompt("94266", dt.date(2026, 9, 7), monday)
    dispatch.save_prompt("94266", dt.date(2026, 9, 9), wednesday_first,
                         at=dt.datetime(2026, 9, 9, 9, 5))
    dispatch.save_prompt("94266", dt.date(2026, 9, 9), wednesday_second, at=AT)
    assert owned_from_prompts("94266") == [
        "sql/monday.sql", "sql/wed_one.sql", "sql/wed_two.sql"]

    declares_nothing = dispatch.assemble("94391", "x", owned=[],
                                         forbidden=["sql/somebody_elses.sql"], traps=[])
    assert dispatch.OWNED_MARKER not in declares_nothing
    dispatch.save_prompt("94391", dt.date(2026, 9, 9), declares_nothing)
    assert owned_from_prompts("94391") == []


def test_the_two_strings_the_wave_plan_reads_are_still_what_is_written(
        tmp_path, monkeypatch):
    """Both constants have to reach the file, not merely exist. An emit that stopped
    using one would leave the constant intact and the parse empty."""
    monkeypatch.setattr(threads, "REPO", tmp_path)
    brief = dispatch.assemble("94266", "x", owned=["a.sql"], forbidden=[], traps=[])
    assert dispatch.OWNED_MARKER in brief
    path = dispatch.save_prompt("94266", dt.date(2026, 9, 9), brief)
    text = path.read_text(encoding="utf-8")
    assert dispatch.DISPATCHED + " " in text
    assert dispatch.OWNED_MARKER in text
