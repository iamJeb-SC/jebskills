import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

import ado_write
import run_record


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Every test here runs with the HTTP layer refusing, so a test that forgets to stub a
    call fails rather than reaching Azure DevOps. A test that wants an answer patches
    request or token over this, which it then restores to the refusal."""
    def refuse(*args, **kwargs):
        raise AssertionError("a test reached Azure DevOps over HTTP")
    monkeypatch.setattr(ado_write.ado_read, "request", refuse)
    monkeypatch.setattr(ado_write.ado_read, "token", refuse)

BLOCK = "<p>object: usp_XXYYSS</p>"


class TestSplice(unittest.TestCase):
    def test_appends_when_no_block_present(self):
        out = ado_write.splice_block("<p>Jon's prose.</p>", BLOCK, 1, "2026-09-02")
        self.assertIn("Jon's prose.", out)
        self.assertIn("Agreed scope, revision 1, 2026-09-02", out)
        self.assertIn("End agreed scope", out)

    def test_replaces_only_between_sentinels(self):
        first = ado_write.splice_block("<p>Jon's prose.</p>", BLOCK, 1, "2026-09-02")
        second = ado_write.splice_block(first, "<p>object: usp_OTHER</p>", 2, "2026-09-03")
        self.assertIn("Jon's prose.", second)
        self.assertIn("usp_OTHER", second)
        self.assertNotIn("usp_XXYYSS", second)
        self.assertEqual(second.count("End agreed scope"), 1)

    def test_preserves_content_after_the_block(self):
        existing = ado_write.splice_block("<p>Before.</p>", BLOCK, 1, "2026-09-02")
        existing = existing + "<p>After.</p>"
        out = ado_write.splice_block(existing, "<p>new</p>", 2, "2026-09-03")
        self.assertIn("Before.", out)
        self.assertIn("After.", out)

    def test_empty_existing_field(self):
        out = ado_write.splice_block("", BLOCK, 1, "2026-09-02")
        self.assertTrue(out.startswith("<p>Agreed scope"))


class TestTags(unittest.TestCase):
    def test_appends_to_existing(self):
        self.assertEqual(ado_write.merge_tags("Revenue; Claims", "spec-agreed"),
                         "Revenue; Claims; spec-agreed")

    def test_no_duplicate(self):
        self.assertEqual(ado_write.merge_tags("Revenue; spec-agreed", "spec-agreed"),
                         "Revenue; spec-agreed")

    def test_case_insensitive_duplicate(self):
        self.assertEqual(ado_write.merge_tags("Spec-Agreed", "spec-agreed"), "Spec-Agreed")

    def test_empty_existing(self):
        self.assertEqual(ado_write.merge_tags("", "spec-agreed"), "spec-agreed")

    def test_none_existing(self):
        self.assertEqual(ado_write.merge_tags(None, "spec-agreed"), "spec-agreed")


class TestSplitTag(unittest.TestCase):
    def test_removes_the_only_tag(self):
        self.assertEqual(ado_write.split_tag("spec-agreed", "spec-agreed"), "")

    def test_removes_one_of_three(self):
        self.assertEqual(ado_write.split_tag("Revenue; spec-agreed; Claims", "spec-agreed"),
                         "Revenue; Claims")

    def test_leaves_a_missing_tag_unchanged(self):
        self.assertEqual(ado_write.split_tag("Revenue; Claims", "spec-agreed"),
                         "Revenue; Claims")

    def test_case_insensitive_removal(self):
        self.assertEqual(ado_write.split_tag("Spec-Agreed", "spec-agreed"), "")

    def test_empty_existing(self):
        self.assertEqual(ado_write.split_tag("", "spec-agreed"), "")

    def test_none_existing(self):
        self.assertEqual(ado_write.split_tag(None, "spec-agreed"), "")


class TestWriteScopeLint(unittest.TestCase):
    def test_refuses_a_block_that_reads_as_machine_written(self):
        with self.assertRaises(SystemExit):
            ado_write.write_scope(94268, "<p>object: usp_XXYYSS, worth a delve</p>", 1)

    def test_an_ordinary_block_passes_the_lint(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                return_value={"type": "Bug", "fields": {}}), \
             mock.patch.object(ado_write, "_patch") as patched:
            field = ado_write.write_scope(94268, BLOCK, 1)
        self.assertEqual(field, "System.Description")
        patched.assert_called_once()


class TestAssertStateValid(unittest.TestCase):
    USER_STORY_STATES = ["New", "On Hold", "Active", "Resolved", "QA", "UAT",
                         "Closed", "Removed"]
    TASK_STATES = ["New", "Active", "In Review", "Closed", "Removed"]
    BUG_STATES = ["New", "Active", "Resolved", "Closed"]

    def test_user_story_accepts_active(self):
        ado_write.assert_state_valid("User Story", "Active", self.USER_STORY_STATES)

    def test_task_rejects_qa(self):
        with self.assertRaises(SystemExit):
            ado_write.assert_state_valid("Task", "QA", self.TASK_STATES)

    def test_bug_rejects_removed(self):
        with self.assertRaises(SystemExit):
            ado_write.assert_state_valid("Bug", "Removed", self.BUG_STATES)

    def test_message_names_the_valid_states(self):
        with self.assertRaises(SystemExit) as ctx:
            ado_write.assert_state_valid("Task", "QA", self.TASK_STATES)
        for state in self.TASK_STATES:
            self.assertIn(state, str(ctx.exception))


class TestSetState(unittest.TestCase):
    def setUp(self):
        # The sprint op has its own tests below; here it is stubbed to None so these
        # keep testing the state guards alone.
        patcher = mock.patch.object(ado_write, "iteration_op", return_value=None)
        self.sprint_op = patcher.start()
        self.addCleanup(patcher.stop)

    def test_refuses_unattended_move_in_business_intelligence(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                return_value={"project": "Business Intelligence",
                                             "type": "User Story", "fields": {}}), \
             mock.patch.object(ado_write, "_valid_states") as valid_states, \
             mock.patch.object(ado_write, "_patch") as patched:
            with self.assertRaises(SystemExit) as ctx:
                ado_write.set_state(94268, "Active", unattended=True)
        valid_states.assert_not_called()
        patched.assert_not_called()
        self.assertIn("Jon", str(ctx.exception))

    def test_attended_move_in_business_intelligence_is_not_refused_by_the_hook_guard(self):
        # unattended defaults to False, so the Business Intelligence guard never
        # trips here; the call proceeds to the state check and the patch, both
        # mocked so this stays network free
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[
                                    {"project": "Business Intelligence",
                                     "type": "User Story", "fields": {}},
                                    {"project": "Business Intelligence",
                                     "type": "User Story",
                                     "fields": {"System.State": "Active"}}]), \
             mock.patch.object(ado_write, "_valid_states", return_value=["Active"]), \
             mock.patch.object(ado_write, "_patch") as patched:
            result = ado_write.set_state(94268, "Active")
        patched.assert_called_once()
        self.assertEqual(result, "Active")

    def test_raises_when_the_state_does_not_land(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[
                                    {"project": "Axis Code", "type": "Task", "fields": {}},
                                    {"project": "Axis Code", "type": "Task",
                                     "fields": {"System.State": "New"}}]), \
             mock.patch.object(ado_write, "_valid_states",
                               return_value=["New", "Active"]), \
             mock.patch.object(ado_write, "_patch"):
            with self.assertRaises(SystemExit):
                ado_write.set_state(94268, "Active")

    def test_axis_code_unattended_move_is_not_refused(self):
        # Axis Code carries no work item state-change hook, so an unattended
        # move there is allowed through to the patch.
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[
                                    {"project": "Axis Code", "type": "Task", "fields": {}},
                                    {"project": "Axis Code", "type": "Task",
                                     "fields": {"System.State": "Active"}}]), \
             mock.patch.object(ado_write, "_valid_states",
                               return_value=["New", "Active"]), \
             mock.patch.object(ado_write, "_patch") as patched:
            result = ado_write.set_state(94268, "Active", unattended=True)
        patched.assert_called_once()
        self.assertEqual(result, "Active")

    def test_a_refused_unattended_move_computes_no_sprint_op(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                return_value={"project": "Business Intelligence",
                                             "type": "Bug", "fields": {}}), \
             mock.patch.object(ado_write, "_patch"):
            with self.assertRaises(SystemExit):
                ado_write.set_state(94268, "Closed", unattended=True)
        self.sprint_op.assert_not_called()


CURRENT = "Axis Code\\2026\\Umbreon"
PAST = "Axis Code\\2026\\Raichu"
SPRINT_OP = {"op": "replace", "path": "/fields/System.IterationPath", "value": CURRENT}


def _item(state, path=None, project="Axis Code", drop_path=False):
    fields = {"System.State": state}
    if not drop_path:
        fields["System.IterationPath"] = path
    return {"project": project, "type": "Task", "fields": fields}


def _state_op(state):
    return {"op": "replace", "path": "/fields/System.State", "value": state}


class SprintBase(unittest.TestCase):
    def setUp(self):
        ado_write._current_iteration_cache.clear()
        self.addCleanup(ado_write._current_iteration_cache.clear)
        patcher = mock.patch.object(ado_write.ado_read, "token", return_value="t")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _request(self, *paths):
        paths = paths or (CURRENT,)
        return mock.patch.object(ado_write.ado_read, "request",
                                 return_value={"value": [{"path": p} for p in paths]})

    def _no_sprint(self):
        return mock.patch.object(ado_write.ado_read, "request", return_value={"value": []})


class TestSetStateSprint(SprintBase):
    def _valid(self):
        return mock.patch.object(ado_write, "_valid_states",
                                 return_value=["New", "Active", "Closed", "Removed"])

    def test_one_patch_carries_the_sprint_op_then_the_state_op(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[_item("Active", PAST),
                                             _item("Closed", CURRENT)]) as read, \
             self._valid(), self._request(), \
             mock.patch.object(ado_write, "_patch") as patched:
            self.assertEqual(ado_write.set_state(94572, "Closed"), "Closed")
        patched.assert_called_once_with(94572, [SPRINT_OP, _state_op("Closed")])
        self.assertEqual(read.call_count, 2)

    def test_already_current_sends_the_state_op_alone(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[_item("Active", CURRENT),
                                             _item("Closed", CURRENT)]), \
             self._valid(), self._request(), \
             mock.patch.object(ado_write, "_patch") as patched:
            ado_write.set_state(94572, "Closed")
        patched.assert_called_once_with(94572, [_state_op("Closed")])

    def test_a_removed_item_keeps_its_sprint(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[_item("Removed", PAST),
                                             _item("Active", PAST)]), \
             self._valid(), self._request() as req, \
             mock.patch.object(ado_write, "_patch") as patched:
            ado_write.set_state(94572, "Active")
        patched.assert_called_once_with(94572, [_state_op("Active")])
        req.assert_not_called()

    def test_no_current_sprint_lets_the_state_move_proceed_alone(self):
        # The weekend gap between two sprints: the team reports none current.
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[_item("Active", PAST),
                                             _item("Closed", PAST)]), \
             self._valid(), self._no_sprint(), \
             mock.patch.object(ado_write, "_patch") as patched:
            self.assertEqual(ado_write.set_state(94572, "Closed"), "Closed")
        patched.assert_called_once_with(94572, [_state_op("Closed")])

    def test_an_unmapped_project_moves_its_state_alone(self):
        bi = "Business Intelligence\\Gengar"
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[_item("Resolved", bi, "Business Intelligence"),
                                             _item("Closed", bi, "Business Intelligence")]), \
             self._valid(), self._request() as req, \
             mock.patch.object(ado_write, "_patch") as patched:
            ado_write.set_state(94268, "Closed")
        patched.assert_called_once_with(94268, [_state_op("Closed")])
        req.assert_not_called()

    def test_a_sprint_that_did_not_land_after_the_combined_patch_raises(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[_item("Active", PAST),
                                             _item("Closed", PAST)]), \
             self._valid(), self._request(), \
             mock.patch.object(ado_write, "_patch") as patched:
            with self.assertRaises(SystemExit) as ctx:
                ado_write.set_state(94572, "Closed")
        patched.assert_called_once()
        self.assertIn("sprint move did not land", str(ctx.exception))

    def test_a_state_that_did_not_land_after_the_combined_patch_raises(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[_item("Active", PAST),
                                             _item("Active", CURRENT)]), \
             self._valid(), self._request(), \
             mock.patch.object(ado_write, "_patch"):
            with self.assertRaises(SystemExit) as ctx:
                ado_write.set_state(94572, "Closed")
        self.assertIn("state did not land", str(ctx.exception))

    def test_a_refused_patch_was_one_request_so_no_sprint_write_is_left_behind(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                return_value=_item("Active", PAST)) as read, \
             self._valid(), self._request(), \
             mock.patch.object(ado_write, "_patch",
                               side_effect=SystemExit("400 transition refused")) as patched:
            with self.assertRaises(SystemExit):
                ado_write.set_state(94572, "Closed")
        patched.assert_called_once_with(94572, [SPRINT_OP, _state_op("Closed")])
        self.assertEqual(read.call_count, 1)

    def test_an_invalid_state_moves_no_sprint(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                return_value=_item("Active", PAST)), \
             mock.patch.object(ado_write, "_valid_states", return_value=["Active"]), \
             self._request(), mock.patch.object(ado_write, "_patch") as patched:
            with self.assertRaises(SystemExit):
                ado_write.set_state(94572, "Bogus")
        patched.assert_not_called()


class TestCurrentIteration(SprintBase):
    def test_reads_the_mapped_team_once_per_day(self):
        with self._request() as req:
            self.assertEqual(ado_write.current_iteration("Axis Code"), CURRENT)
            self.assertEqual(ado_write.current_iteration("Axis Code"), CURRENT)
        req.assert_called_once()
        url = req.call_args.args[0]
        self.assertIn("Axis%20Code/Platform%20Engineering/_apis/work/teamsettings/"
                      "iterations?$timeframe=current", url)

    def test_the_cache_is_keyed_by_date_so_a_new_day_reads_again(self):
        answers = iter([{"value": [{"path": PAST}]}, {"value": [{"path": CURRENT}]}])
        with mock.patch.object(ado_write, "_today",
                               side_effect=["2026-10-11", "2026-10-11", "2026-10-12"]), \
             mock.patch.object(ado_write.ado_read, "request",
                               side_effect=lambda *a, **k: next(answers)) as req:
            self.assertEqual(ado_write.current_iteration("Axis Code"), PAST)
            self.assertEqual(ado_write.current_iteration("Axis Code"), PAST)
            self.assertEqual(ado_write.current_iteration("Axis Code"), CURRENT)
        self.assertEqual(req.call_count, 2)

    def test_each_project_gets_its_own_path(self):
        def request(url, tok, **k):
            if "Other%20Proj" in url:
                return {"value": [{"path": "Other Proj\\S1"}]}
            return {"value": [{"path": CURRENT}]}
        with mock.patch.dict(ado_write.PROJECT_TEAM, {"Other Proj": "Team B"}), \
             mock.patch.object(ado_write.ado_read, "request", side_effect=request) as req:
            got = [ado_write.current_iteration(p)
                   for p in ("Axis Code", "Other Proj", "Axis Code", "Other Proj")]
        self.assertEqual(got, [CURRENT, "Other Proj\\S1", CURRENT, "Other Proj\\S1"])
        self.assertEqual(req.call_count, 2)

    def test_an_unmapped_project_raises_and_names_it(self):
        with mock.patch.object(ado_write.ado_read, "request") as req:
            with self.assertRaises(SystemExit) as ctx:
                ado_write.current_iteration("Business Intelligence")
        req.assert_not_called()
        self.assertIn("Business Intelligence", str(ctx.exception))

    def test_no_current_sprint_returns_none_and_is_cached_for_the_day(self):
        with self._no_sprint() as req:
            self.assertIsNone(ado_write.current_iteration("Axis Code"))
            self.assertIsNone(ado_write.current_iteration("Axis Code"))
        req.assert_called_once()

    def test_more_than_one_current_sprint_raises(self):
        with self._request(PAST, CURRENT):
            with self.assertRaises(SystemExit) as ctx:
                ado_write.current_iteration("Axis Code")
        self.assertIn("found 2", str(ctx.exception))


class TestIterationOp(SprintBase):
    def test_returns_the_single_replace_op(self):
        with self._request():
            self.assertEqual(ado_write.iteration_op(94572, _item("Active", PAST)), SPRINT_OP)

    def test_an_already_read_item_is_not_read_again(self):
        with mock.patch.object(ado_write.ado_read, "read_item") as read, self._request():
            ado_write.iteration_op(94572, _item("Active", PAST))
        read.assert_not_called()

    def test_reads_the_item_when_none_is_given(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                return_value=_item("Active", PAST)) as read, self._request():
            self.assertEqual(ado_write.iteration_op(94572), SPRINT_OP)
        read.assert_called_once_with(94572)

    def test_a_case_only_difference_needs_no_move(self):
        with self._request():
            self.assertIsNone(ado_write.iteration_op(1, _item("Active", CURRENT.lower())))

    def test_the_project_root_is_moved(self):
        with self._request():
            self.assertEqual(ado_write.iteration_op(1, _item("Active", "Axis Code")), SPRINT_OP)

    def test_a_missing_iteration_field_is_moved(self):
        with self._request():
            self.assertEqual(ado_write.iteration_op(1, _item("Active", drop_path=True)),
                             SPRINT_OP)

    def test_closed_and_removed_need_no_move(self):
        with self._request() as req:
            for state in ("Closed", "Removed"):
                self.assertIsNone(ado_write.iteration_op(1, _item(state, PAST)))
        req.assert_not_called()

    def test_no_current_sprint_needs_no_move(self):
        with self._no_sprint():
            self.assertIsNone(ado_write.iteration_op(1, _item("Active", PAST)))


class TestEnsureCurrentIteration(SprintBase):
    def test_already_current_writes_nothing(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                return_value=_item("Active", CURRENT)), \
             self._request(), \
             mock.patch.object(ado_write, "_patch") as patched:
            self.assertIsNone(ado_write.ensure_current_iteration(94572, "commit"))
        patched.assert_not_called()

    def test_closed_writes_nothing(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                return_value=_item("Closed", PAST)), \
             self._request() as req, \
             mock.patch.object(ado_write, "_patch") as patched:
            self.assertIsNone(ado_write.ensure_current_iteration(94572, "commit"))
        patched.assert_not_called()
        req.assert_not_called()

    def test_removed_writes_nothing(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                return_value=_item("Removed", PAST)), \
             self._request() as req, \
             mock.patch.object(ado_write, "_patch") as patched:
            self.assertIsNone(ado_write.ensure_current_iteration(94572, "commit"))
        patched.assert_not_called()
        req.assert_not_called()

    def test_closed_in_an_unmapped_project_writes_nothing_and_does_not_raise(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                return_value=_item("Closed", "Business Intelligence\\Gengar",
                                                   project="Business Intelligence")), \
             mock.patch.object(ado_write, "_patch") as patched:
            self.assertIsNone(ado_write.ensure_current_iteration(94572, "commit"))
        patched.assert_not_called()

    def test_no_current_sprint_writes_nothing(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                return_value=_item("Active", PAST)), \
             self._no_sprint(), \
             mock.patch.object(ado_write, "_patch") as patched:
            self.assertIsNone(ado_write.ensure_current_iteration(94572, "commit"))
        patched.assert_not_called()

    def test_past_sprint_patches_the_path_and_reads_back(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[_item("Active", PAST),
                                             _item("Active", CURRENT)]) as read, \
             self._request(), \
             mock.patch.object(ado_write, "_patch") as patched:
            result = ado_write.ensure_current_iteration(94572, "commit")
        patched.assert_called_once_with(94572, [SPRINT_OP])
        self.assertEqual(read.call_count, 2)
        self.assertEqual(result, {"before": PAST, "after": CURRENT, "reason": "commit"})

    def test_an_already_read_item_is_read_only_for_the_read_back(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                return_value=_item("Active", CURRENT)) as read, \
             self._request(), \
             mock.patch.object(ado_write, "_patch") as patched:
            out = ado_write.ensure_current_iteration(94572, "commit",
                                                     raw=_item("Active", PAST))
        patched.assert_called_once_with(94572, [SPRINT_OP])
        read.assert_called_once_with(94572)
        self.assertEqual(out["before"], PAST)

    def test_a_missing_iteration_field_reports_an_empty_before(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[_item("Active", drop_path=True),
                                             _item("Active", CURRENT)]), \
             self._request(), \
             mock.patch.object(ado_write, "_patch"):
            out = ado_write.ensure_current_iteration(1, "commit")
        self.assertEqual(out["before"], "")

    def test_a_readback_that_did_not_land_raises(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[_item("Active", PAST),
                                             _item("Active", PAST)]), \
             self._request(), \
             mock.patch.object(ado_write, "_patch"):
            with self.assertRaises(SystemExit) as ctx:
                ado_write.ensure_current_iteration(94572, "commit")
        self.assertIn("did not land", str(ctx.exception))

    def test_an_open_item_in_an_unmapped_project_is_skipped_not_refused(self):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                return_value=_item("Resolved", "Business Intelligence\\Gengar",
                                                   project="Business Intelligence")), \
             self._request() as req, \
             mock.patch.object(ado_write, "_patch") as patched:
            out = ado_write.ensure_current_iteration(94572, "state move to Closed")
        self.assertIsNone(out)
        patched.assert_not_called()
        req.assert_not_called()



class TestBlockingHandsHoldUat(unittest.TestCase):
    """A hands row with done false and blocks not exactly false keeps the item out of
    UAT; the run moves it to On Hold instead. Read from a temporary store only."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        root = self.tmp / "state"
        for name, value in (("RECORD_DIR", root), ("RUNS_DIR", root / "runs"),
                            ("FINISHED_DIR", root / "finished"),
                            ("MARKER_DIR", root / "markers")):
            patcher = mock.patch.object(run_record, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = mock.patch.object(ado_write, "iteration_op", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)
        # The HTTP layer itself, so nothing here can reach Azure DevOps whatever else
        # is or is not stubbed.
        for name in ("request", "token"):
            patcher = mock.patch.object(ado_write.ado_read, name,
                                        side_effect=AssertionError("network reached"))
            patcher.start()
            self.addCleanup(patcher.stop)
        run_record.start(94268, "Axis Code", "fix", None, "sess-1")

    def move(self, state, landed=None):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[
                                    {"project": "Axis Code", "type": "Task", "fields": {}},
                                    {"project": "Axis Code", "type": "Task",
                                     "fields": {"System.State": landed or state}}]) as read,              mock.patch.object(ado_write, "_valid_states",
                               return_value=["Active", "UAT", "On Hold"]),              mock.patch.object(ado_write, "_patch") as patched:
            try:
                return ado_write.set_state(94268, state, unattended=True), patched, read
            except SystemExit as exc:
                return exc, patched, read

    def test_uat_is_refused_while_a_blocking_row_is_open(self):
        run_record.add_hands(94268, "Desktop", "check the total")
        result, patched, read = self.move("UAT")
        self.assertIsInstance(result, SystemExit)
        self.assertIn("On Hold", str(result))
        self.assertIn("check the total", str(result))
        patched.assert_not_called()
        read.assert_not_called()

    def test_on_hold_and_active_still_move_with_a_blocking_row_open(self):
        run_record.add_hands(94268, "Desktop", "check the total")
        for state in ("On Hold", "Active"):
            result, patched, _ = self.move(state)
            self.assertEqual(result, state)
            patched.assert_called_once()

    def test_uat_moves_once_the_row_is_released_or_when_it_never_blocked(self):
        run_record.add_hands(94268, "Desktop", "check the total")
        run_record.add_hands(94268, "Service", "click Update app", blocks=False)
        run_record.release_hands(94268, "check the total")
        result, patched, _ = self.move("UAT")
        self.assertEqual(result, "UAT")
        patched.assert_called_once()

    def test_a_slug_keyed_archive_of_the_item_holds_uat(self):
        run_record.start("94268-pmweight", "Axis Code", "fix", None, "sess-2")
        run_record.add_hands("94268-pmweight", "Service", "Click Update app")
        run_record.set_verdict("94268-pmweight", {"measurements": [{"value": 1}]})
        run_record.set_phase("94268-pmweight", "report")
        run_record.finish("94268-pmweight")
        result, patched, _ = self.move("UAT")
        self.assertIsInstance(result, SystemExit)
        self.assertIn("Click Update app", str(result))
        patched.assert_not_called()

    def test_uat_moves_for_an_item_with_no_record(self):
        result, patched, _ = self.move("UAT")
        self.assertEqual(result, "UAT")
        with mock.patch.object(ado_write.ado_read, "read_item",
                                side_effect=[
                                    {"project": "Axis Code", "type": "Task", "fields": {}},
                                    {"project": "Axis Code", "type": "Task",
                                     "fields": {"System.State": "UAT"}}]),              mock.patch.object(ado_write, "_valid_states", return_value=["UAT"]),              mock.patch.object(ado_write, "_patch"):
            self.assertEqual(ado_write.set_state(95000, "UAT"), "UAT")


class TestCommentCap(unittest.TestCase):
    """post_comment takes an optional cap counted on what a reader sees, tags stripped
    and entities decoded, and refuses before anything is read or posted."""

    MENTION = '<div><a href="#" data-vss-mention="version:2.0,abc-123">@Jon Eberly</a> '

    def post(self, text, **kwargs):
        with mock.patch.object(ado_write.ado_read, "read_item",
                                return_value={"project": "Axis Code"}) as read,              mock.patch.object(ado_write.ado_read, "token", return_value="t"),              mock.patch.object(ado_write.ado_read, "request",
                               return_value={"text": text}) as request:
            try:
                ado_write.post_comment(94268, text, **kwargs)
                return None, read, request
            except SystemExit as exc:
                return exc, read, request

    def test_a_comment_over_the_cap_is_refused_before_anything_is_read(self):
        text = "The view now reads the new column. " * 40
        result, read, request = self.post(text, max_chars=1200)
        self.assertIsInstance(result, SystemExit)
        self.assertIn("1200", str(result))
        self.assertIn(str(len(text.strip())), str(result))
        read.assert_not_called()
        request.assert_not_called()

    def test_tags_and_entities_do_not_count_against_the_cap(self):
        body = "Total &amp; count moved from 412 to 0. " * 10
        text = self.MENTION + body + "</div>"
        visible = len(("@Jon Eberly " + body.replace("&amp;", "&")).strip())
        self.assertGreater(len(text), visible + 50)
        result, _, request = self.post(text, max_chars=visible)
        self.assertIsNone(result)
        request.assert_called_once()
        result, _, request = self.post(text, max_chars=visible - 1)
        self.assertIsInstance(result, SystemExit)
        request.assert_not_called()

    def test_no_cap_is_applied_unless_one_is_passed(self):
        result, _, request = self.post("The view now reads the new column. " * 60)
        self.assertIsNone(result)
        request.assert_called_once()

    def test_the_visible_length_helper(self):
        self.assertEqual(ado_write.visible_length("<p>a &lt;b&gt; &amp; c</p>"), 9)
        self.assertEqual(ado_write.visible_length("  <br/>plain  "), 5)

    def test_r11_tag_shaped_prose_counts_in_full(self):
        self.assertEqual(ado_write.visible_length("a <b and c> d"), 13)
        self.assertEqual(ado_write.visible_length("x<y and z>w"), 11)
        self.assertEqual(ado_write.visible_length("<limit of 1200> now"), 19)
        text = "<limit " + "The view now reads the new column. " * 35 + " x>"
        result, read, request = self.post(text, max_chars=1200)
        self.assertIsInstance(result, SystemExit)
        request.assert_not_called()
        for markup, seen in (("<p>a</p>", 1), ("<br/>a", 1), ("<div class='x'>a</div>", 1),
                             ("<span>a</span><b>b</b><i>c</i>", 3),
                             ("<ul><li>a</li></ul>", 1), ("<table><tr><td>a</td></tr></table>", 1),
                             ("<strong>a</strong><em>b</em>", 2)):
            self.assertEqual(ado_write.visible_length(markup), seen, markup)

    def test_only_real_tags_are_stripped(self):
        """Any <...> span used to be dropped, so a comparison written in prose hid most of
        a comment from the cap."""
        self.assertEqual(ado_write.visible_length("a < b and c > d"), 15)
        self.assertEqual(ado_write.visible_length("<style>p { color: red }</style>ok"), 2)
        self.assertEqual(ado_write.visible_length("<!-- note -->ok<script>x()</script>"), 2)
        self.assertEqual(ado_write.visible_length('<a href="#" data-x="1">@Jon Eberly</a>'), 11)

    def test_prose_angle_brackets_cannot_hide_text_from_the_cap(self):
        text = "a < b " + "The view now reads the new column. " * 35 + " > c"
        self.assertGreater(len(text), 1200)
        result, read, request = self.post(text, max_chars=1200)
        self.assertIsInstance(result, SystemExit)
        request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
