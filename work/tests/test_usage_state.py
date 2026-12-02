"""Tests for the per-session usage state the status line writes and the guard reads."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from hooks import usage_state

SESSION = "4f1d2c3b-0000-4000-8000-000000000001"


def payload(session=SESSION, input_tokens=100_000, created=20_000, read=30_000,
            size=1_000_000, percent=15, five_hour=12, weekly=40):
    return {
        "session_id": session,
        "context_window": {
            "total_input_tokens": input_tokens + created + read,
            "context_window_size": size,
            "used_percentage": percent,
            "current_usage": {"input_tokens": input_tokens, "output_tokens": 900,
                              "cache_creation_input_tokens": created,
                              "cache_read_input_tokens": read},
        },
        "rate_limits": {"five_hour": {"used_percentage": five_hour, "resets_at": 1},
                        "seven_day": {"used_percentage": weekly, "resets_at": 2}},
    }


class UsageStateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.real = usage_state.CACHE_DIR
        usage_state.CACHE_DIR = self.tmp / "usage"

    def tearDown(self):
        usage_state.CACHE_DIR = self.real
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestContextTokens(unittest.TestCase):
    def test_sums_input_and_both_cache_counts(self):
        cw = payload()["context_window"]
        self.assertEqual(usage_state.context_tokens(cw), 150_000)

    def test_output_tokens_are_not_context(self):
        cw = payload(input_tokens=0, created=0, read=10)["context_window"]
        cw["current_usage"]["output_tokens"] = 999_999
        self.assertEqual(usage_state.context_tokens(cw), 10)

    def test_falls_back_to_percent_of_window_before_first_response(self):
        cw = {"current_usage": None, "used_percentage": 20,
              "context_window_size": 1_000_000, "total_input_tokens": 0}
        self.assertEqual(usage_state.context_tokens(cw), 200_000)

    def test_ignores_a_running_total_it_cannot_trust(self):
        cw = {"total_input_tokens": 5_000_000, "context_window_size": 200_000}
        self.assertIsNone(usage_state.context_tokens(cw))

    def test_nothing_usable_is_none(self):
        self.assertIsNone(usage_state.context_tokens({}))
        self.assertIsNone(usage_state.context_tokens(None))
        self.assertIsNone(usage_state.context_tokens({"current_usage": {"input_tokens": True}}))


class TestWriteAndRead(UsageStateCase):
    def test_round_trip_carries_every_field(self):
        path = usage_state.write(payload(), now=1000.0)
        self.assertEqual(path, usage_state.CACHE_DIR / ("%s.json" % SESSION))
        state = usage_state.read(SESSION)
        self.assertEqual(state["context_tokens"], 150_000)
        self.assertEqual(state["context_window_size"], 1_000_000)
        self.assertEqual(state["context_percent"], 15)
        self.assertEqual(state["five_hour_percent"], 12)
        self.assertEqual(state["weekly_percent"], 40)
        self.assertEqual(state["five_hour_resets_at"], 1)
        self.assertEqual(state["weekly_resets_at"], 2)
        self.assertEqual(state["updated"], 1000.0)
        self.assertIn("updated_at", state)

    def test_percent_is_computed_when_the_payload_omits_it(self):
        p = payload()
        del p["context_window"]["used_percentage"]
        usage_state.write(p)
        self.assertEqual(usage_state.read(SESSION)["context_percent"], 15.0)

    def test_missing_rate_limits_are_none_not_an_error(self):
        p = payload()
        del p["rate_limits"]
        usage_state.write(p)
        state = usage_state.read(SESSION)
        self.assertIsNone(state["weekly_percent"])
        self.assertIsNone(state["five_hour_percent"])

    def test_no_session_writes_nothing(self):
        self.assertIsNone(usage_state.write(payload(session=None)))
        self.assertFalse(usage_state.CACHE_DIR.exists())

    def test_session_that_is_a_path_is_refused(self):
        for bad in ("..\\..\\evil", "../x", "a/b", "", "c:\\x"):
            self.assertIsNone(usage_state.write(payload(session=bad)), bad)
            self.assertIsNone(usage_state.read(bad), bad)
        self.assertFalse(usage_state.CACHE_DIR.exists())

    def test_rewrite_replaces_and_leaves_no_staging_file(self):
        usage_state.write(payload(input_tokens=1), now=1.0)
        usage_state.write(payload(input_tokens=2), now=2.0)
        self.assertEqual(usage_state.read(SESSION)["updated"], 2.0)
        self.assertEqual([p.name for p in usage_state.CACHE_DIR.iterdir()],
                         ["%s.json" % SESSION])

    def test_missing_file_reads_none(self):
        self.assertIsNone(usage_state.read(SESSION))

    def test_corrupt_file_reads_none(self):
        usage_state.CACHE_DIR.mkdir(parents=True)
        path = usage_state.state_path(SESSION)
        path.write_text("{not json", encoding="utf-8")
        self.assertIsNone(usage_state.read(SESSION))
        path.write_text(json.dumps([1, 2]), encoding="utf-8")
        self.assertIsNone(usage_state.read(SESSION))

    def test_failed_write_returns_none_and_cleans_up(self):
        # A directory where the file should go makes the swap fail.
        usage_state.state_path(SESSION).mkdir(parents=True)
        self.assertIsNone(usage_state.write(payload()))
        leftovers = [p.name for p in usage_state.CACHE_DIR.iterdir() if p.suffix == ".tmp"]
        self.assertEqual(leftovers, [])

    def test_guard_marks_live_in_their_own_file(self):
        usage_state.write(payload())
        self.assertTrue(usage_state.write_guard(SESSION, {"context_step": 150_000}))
        usage_state.write(payload(input_tokens=5))
        self.assertEqual(usage_state.read_guard(SESSION), {"context_step": 150_000})


if __name__ == "__main__":
    unittest.main()
