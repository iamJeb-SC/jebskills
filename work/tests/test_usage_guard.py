"""Tests for the hook that warns on a large context or a nearly spent weekly limit."""

import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hooks import usage_guard, usage_state

SESSION = "4f1d2c3b-0000-4000-8000-000000000002"
NOW = 1_800_000_000.0
WEEK_ONE = NOW + 3 * 86400
WEEK_TWO = WEEK_ONE + 7 * 86400


class GuardCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.real = usage_state.CACHE_DIR
        usage_state.CACHE_DIR = self.tmp / "usage"

    def tearDown(self):
        usage_state.CACHE_DIR = self.real
        shutil.rmtree(self.tmp, ignore_errors=True)

    def record(self, tokens=None, weekly=None, resets=WEEK_ONE, age=5.0, session=SESSION):
        cw = {"context_window_size": 1_000_000}
        if tokens is not None:
            cw["current_usage"] = {"input_tokens": tokens, "output_tokens": 0,
                                   "cache_creation_input_tokens": 0,
                                   "cache_read_input_tokens": 0}
        rl = {}
        if weekly is not None:
            rl["seven_day"] = {"used_percentage": weekly}
            if resets is not None:
                rl["seven_day"]["resets_at"] = resets
        usage_state.write({"session_id": session, "context_window": cw,
                           "rate_limits": rl}, now=NOW - age)

    def prompt(self, session=SESSION, now=NOW, **extra):
        payload = {"session_id": session, "prompt": "carry on",
                   "hook_event_name": "UserPromptSubmit"}
        payload.update(extra)
        return usage_guard.decide(payload, now=now)

    def tool(self, session=SESSION, **extra):
        payload = {"session_id": session, "hook_event_name": "PostToolUse",
                   "tool_name": "Bash", "tool_input": {"command": "ls"},
                   "tool_response": {}, "tool_use_id": "toolu_1"}
        payload.update(extra)
        return usage_guard.decide(payload, now=NOW)


class TestContext(GuardCase):
    def test_below_threshold_is_silent(self):
        self.record(tokens=149_999)
        self.assertIsNone(self.prompt())
        self.assertIsNone(self.tool())

    def test_at_threshold_fires_for_both_audiences(self):
        self.record(tokens=150_000)
        out = self.prompt()
        self.assertIn("150K", out["systemMessage"])
        self.assertIn("/compact", out["systemMessage"])
        spec = out["hookSpecificOutput"]
        self.assertEqual(spec["hookEventName"], "UserPromptSubmit")
        self.assertIn("150,000", spec["additionalContext"])
        self.assertIn("/clear", spec["additionalContext"])
        self.assertNotIn("decision", out)

    def test_repeats_only_on_each_new_25k_step(self):
        fired = []
        for tokens in (150_000, 160_000, 174_999, 175_000, 199_999, 200_000, 201_000):
            self.record(tokens=tokens)
            fired.append(self.prompt() is not None)
        self.assertEqual(fired, [True, False, False, True, False, True, False])

    def test_a_jump_across_several_steps_fires_once(self):
        self.record(tokens=150_000)
        self.assertIsNotNone(self.prompt())
        self.record(tokens=260_000)
        self.assertIn("260K", self.prompt()["systemMessage"])
        self.record(tokens=270_000)
        self.assertIsNone(self.prompt())
        self.record(tokens=275_000)
        self.assertIsNotNone(self.prompt())

    def test_marks_are_per_session(self):
        other = "4f1d2c3b-0000-4000-8000-000000000003"
        self.record(tokens=160_000)
        self.record(tokens=160_000, session=other)
        self.assertIsNotNone(self.prompt())
        self.assertIsNotNone(self.prompt(session=other))

    def test_last_seen_context_is_kept_in_the_marks(self):
        self.record(tokens=162_345)
        self.prompt()
        self.assertEqual(usage_state.read_guard(SESSION)["last_seen"], 162_345)


class TestCompaction(GuardCase):
    def test_a_drop_that_stays_above_150k_does_not_arm_again(self):
        # Three repeat warnings in 1,057 replayed turns came from drops that were not
        # compactions: a model switch from 171K to 135K, and 314K down to 283K. Only a
        # fall under 150,000 arms it again, so the ladder carries on from the last step.
        self.record(tokens=314_000)
        self.assertIsNotNone(self.prompt())
        self.record(tokens=283_000)
        self.assertIsNone(self.prompt())
        self.assertEqual(usage_state.read_guard(SESSION)["context_step"], 300_000)
        self.record(tokens=290_000)
        self.assertIsNone(self.prompt())
        self.record(tokens=325_000)
        self.assertIsNotNone(self.prompt())

    def test_a_drop_under_150k_arms_again(self):
        self.record(tokens=171_000)
        self.assertIsNotNone(self.prompt())
        self.record(tokens=135_000)
        self.assertIsNone(self.prompt())
        self.record(tokens=152_000)
        out = self.prompt()
        self.assertIsNotNone(out)
        self.assertIn("152K", out["systemMessage"])

    def test_compact_below_the_threshold_starts_the_ladder_at_150k(self):
        self.record(tokens=180_000)
        self.assertIsNotNone(self.prompt())
        self.record(tokens=40_000)
        self.assertIsNone(self.prompt())
        self.assertEqual(usage_state.read_guard(SESSION)["context_step"], 0)
        self.record(tokens=155_000)
        self.assertIsNotNone(self.prompt())
        self.record(tokens=174_000)
        self.assertIsNone(self.prompt())

    def test_two_calls_landing_together_warn_once(self):
        # Two tool results inside a few milliseconds both read the marks before either
        # wrote them, and both warned in 15 of 20 staged trials. A saved mark is what
        # the losing call cannot see, so this test keeps the save from landing at all.
        self.record(tokens=160_000)
        with mock.patch.object(usage_state, "write_guard", return_value=True):
            first = self.tool()
            second = self.tool()
        self.assertIsNotNone(first)
        self.assertIsNone(second)

    def test_the_claim_comes_back_when_the_mark_cannot_be_saved(self):
        self.record(tokens=160_000)
        with mock.patch.object(usage_state, "write_guard", return_value=False):
            self.assertIsNone(self.prompt())
        self.assertIsNotNone(self.prompt())

    def test_each_arming_claims_its_own_150k_step(self):
        self.record(tokens=160_000)
        self.assertIsNotNone(self.prompt())
        self.record(tokens=40_000)
        self.assertIsNone(self.prompt())
        self.record(tokens=151_000)
        self.assertIsNotNone(self.prompt())

    def test_growth_inside_a_step_does_not_re_arm(self):
        self.record(tokens=176_000)
        self.assertIsNotNone(self.tool())
        for tokens in (177_000, 180_000, 199_000):
            self.record(tokens=tokens)
            self.assertIsNone(self.tool())


class TestPostToolUse(GuardCase):
    def test_tool_call_fires_labelled_as_post_tool_use(self):
        self.record(tokens=210_000)
        out = self.tool()
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "PostToolUse")
        self.assertIn("210,000", out["hookSpecificOutput"]["additionalContext"])

    def test_tool_calls_share_the_step_with_prompts(self):
        self.record(tokens=160_000)
        self.assertIsNotNone(self.tool())
        self.assertIsNone(self.tool())
        self.assertIsNone(self.prompt())

    def test_one_prompt_run_warns_mid_turn(self):
        # The three /work sessions that never warned did all their work inside one
        # prompt, so every step past the first has to come from a tool call.
        self.record(tokens=20_000)
        self.assertIsNone(self.prompt())
        fired = []
        for tokens in (90_000, 151_000, 208_000, 301_000, 366_000):
            self.record(tokens=tokens)
            fired.append(self.tool() is not None)
        self.assertEqual(fired, [False, True, True, True, True])

    def test_subagent_payload_stays_silent_and_spends_nothing(self):
        self.record(tokens=300_000, weekly=95)
        self.assertIsNone(self.tool(agent_id="a1b2c3", agent_type="recon"))
        self.assertIsNone(usage_state.read_guard(SESSION))
        self.assertIsNotNone(self.tool())

    def test_unknown_event_gets_only_the_user_message(self):
        self.record(tokens=160_000)
        out = usage_guard.decide({"session_id": SESSION, "hook_event_name": "Notification"},
                                 now=NOW)
        self.assertIn("systemMessage", out)
        self.assertNotIn("hookSpecificOutput", out)

    def test_missing_event_name_is_treated_as_a_prompt(self):
        self.record(tokens=160_000)
        out = usage_guard.decide({"session_id": SESSION}, now=NOW)
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")


class TestAgeAndBroken(GuardCase):
    def test_old_state_still_counts_for_context(self):
        self.record(tokens=300_000, age=6 * 3600)
        self.assertIsNotNone(self.prompt())

    def test_missing_file_is_silent(self):
        self.assertIsNone(self.prompt())
        self.assertIsNone(self.tool())

    def test_corrupt_file_is_silent(self):
        usage_state.CACHE_DIR.mkdir(parents=True)
        usage_state.state_path(SESSION).write_text("{\"context_tokens\": 9", encoding="utf-8")
        self.assertIsNone(self.prompt())

    def test_no_session_is_silent(self):
        self.record(tokens=300_000)
        self.assertIsNone(usage_guard.decide({"prompt": "x"}, now=NOW))
        self.assertIsNone(usage_guard.decide("not a payload", now=NOW))

    def test_corrupt_guard_file_still_answers(self):
        self.record(tokens=160_000)
        usage_state.guard_path(SESSION).write_text("garbage", encoding="utf-8")
        self.assertIsNotNone(self.prompt())
        self.assertIsNone(self.prompt())

    def test_unsaved_mark_shows_nothing_rather_than_nagging(self):
        self.record(tokens=160_000)
        with mock.patch.object(usage_state, "write_guard", return_value=False):
            self.assertIsNone(self.prompt())
            self.assertIsNone(self.prompt())


class TestWeekly(GuardCase):
    def test_below_ninety_is_silent(self):
        self.record(tokens=1_000, weekly=89.9)
        self.assertIsNone(self.prompt())

    def test_fires_once_per_window(self):
        self.record(tokens=1_000, weekly=90)
        out = self.prompt()
        self.assertIn("90 percent", out["systemMessage"])
        self.assertIn("90 percent", out["hookSpecificOutput"]["additionalContext"])
        self.record(tokens=1_000, weekly=97)
        self.assertIsNone(self.prompt())
        self.assertIsNone(self.tool())

    def test_re_arms_when_the_window_resets(self):
        # Measured: 91, then 20 after the reset, then 92 stayed silent.
        self.record(weekly=91, resets=WEEK_ONE)
        self.assertIsNotNone(self.prompt())
        self.record(weekly=20, resets=WEEK_TWO)
        self.assertIsNone(self.prompt())
        self.record(weekly=92, resets=WEEK_TWO)
        self.assertIsNotNone(self.prompt())
        self.record(weekly=95, resets=WEEK_TWO)
        self.assertIsNone(self.prompt())

    def test_a_few_seconds_of_wobble_is_the_same_window(self):
        self.record(weekly=91, resets=WEEK_ONE)
        self.assertIsNotNone(self.prompt())
        self.record(weekly=92, resets=WEEK_ONE + 5)
        self.assertIsNone(self.prompt())

    def test_figure_past_its_reset_is_ignored_whatever_the_file_age(self):
        self.record(weekly=99, resets=NOW - 1, age=1)
        self.assertIsNone(self.prompt())
        self.record(weekly=99, resets=NOW + 60, age=3 * 86400)
        self.assertIsNotNone(self.prompt())

    def test_missing_resets_at_still_warns_once(self):
        self.record(weekly=93, resets=None)
        self.assertIsNotNone(self.prompt())
        self.assertIsNone(self.prompt())
        self.record(weekly=93, resets=WEEK_ONE)
        self.assertIsNotNone(self.prompt())

    def test_another_session_is_warned_on_its_own(self):
        other = "4f1d2c3b-0000-4000-8000-000000000004"
        self.record(weekly=92)
        self.record(weekly=92, session=other)
        self.assertIsNotNone(self.prompt())
        self.assertIsNotNone(self.prompt(session=other))

    def test_both_warnings_share_one_output(self):
        self.record(tokens=151_000, weekly=91)
        out = self.prompt()
        self.assertIn("151K", out["systemMessage"])
        self.assertIn("91 percent", out["systemMessage"])


class TestMain(GuardCase):
    def run_main(self, stdin_text):
        out = io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(stdin_text)), \
                mock.patch.object(sys, "stdout", out):
            with self.assertRaises(SystemExit) as exit_info:
                usage_guard.main()
        return exit_info.exception.code, out.getvalue()

    def test_prints_hook_json_and_exits_zero(self):
        self.record(tokens=150_000)
        code, text = self.run_main(json.dumps({"session_id": SESSION,
                                               "hook_event_name": "PostToolUse"}))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(text)["hookSpecificOutput"]["hookEventName"],
                         "PostToolUse")

    def test_garbage_stdin_is_silent_and_exits_zero(self):
        self.assertEqual(self.run_main("not json at all"), (0, ""))

    def test_an_exception_inside_is_swallowed(self):
        with mock.patch.object(usage_guard, "decide", side_effect=RuntimeError("boom")):
            self.assertEqual(self.run_main(json.dumps({"session_id": SESSION})), (0, ""))


if __name__ == "__main__":
    unittest.main()
