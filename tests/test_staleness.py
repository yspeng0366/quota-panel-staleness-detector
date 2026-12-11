import sys
import unittest
from pathlib import Path

# Ensure the repository root is on sys.path regardless of where tests are run.
repo_root = Path(__file__).resolve().parents[1]
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from src.staleness import (
    check_panel,
    detect_frozen,
    summarize,
    config_from_dict,
)


def panel(now, age=60, inp=1000, out=200, rows=10):
    return {"as_of_ts": now - age, "input_tokens": inp,
            "output_tokens": out, "rows": rows}


def source(now, age=60, inp=1000, out=200, count=10):
    return {"as_of_ts": now - age, "input_tokens": inp,
            "output_tokens": out, "count": count}


class TestConfig(unittest.TestCase):
    def test_defaults(self):
        cfg = config_from_dict({})
        self.assertEqual(cfg["max_age_seconds"], 7200)
        self.assertEqual(cfg["tolerance_tokens"], 0)

    def test_custom_valid(self):
        cfg = config_from_dict({"max_age_seconds": 300, "tolerance_tokens": 5})
        self.assertEqual(cfg["max_age_seconds"], 300)
        self.assertEqual(cfg["tolerance_tokens"], 5)

    def test_extra_keys_ignored(self):
        cfg = config_from_dict({"max_age_seconds": 60, "bogus": 1})
        self.assertNotIn("bogus", cfg)

    def test_bad_max_age(self):
        for bad in (0, -5, 1.5, True, "x"):
            with self.assertRaises(ValueError):
                config_from_dict({"max_age_seconds": bad})

    def test_bad_tolerance(self):
        for bad in (-1, 1.5, True, "x"):
            with self.assertRaises(ValueError):
                config_from_dict({"tolerance_tokens": bad})


class TestCheckPanelOk(unittest.TestCase):
    def setUp(self):
        self.now = 1_000_000.0

    def test_fresh_matching_is_ok(self):
        r = check_panel(panel(self.now), source(self.now), self.now)
        self.assertEqual(r["verdict"], "ok")
        self.assertEqual(r["issues"], [])
        self.assertEqual(r["input_diff"], 0)
        self.assertEqual(r["output_diff"], 0)

    def test_age_within_limit_is_ok(self):
        r = check_panel(panel(self.now, age=7199), source(self.now),
                        self.now)
        self.assertEqual(r["verdict"], "ok")

    def test_tolerance_absorbs_small_diff(self):
        p = panel(self.now, inp=1003)
        r = check_panel(p, source(self.now), self.now,
                        {"tolerance_tokens": 5})
        self.assertEqual(r["verdict"], "ok")
        self.assertEqual(r["input_diff"], 3)


class TestCheckPanelStale(unittest.TestCase):
    def setUp(self):
        self.now = 1_000_000.0

    def test_old_panel_is_stale(self):
        r = check_panel(panel(self.now, age=7201), source(self.now),
                        self.now)
        self.assertEqual(r["verdict"], "stale")
        self.assertIn("stale", r["issues"])
        self.assertEqual(r["panel_age_seconds"], 7201)

    def test_exactly_max_age_is_not_stale(self):
        # age == max_age_seconds is still fresh (strict > comparison)
        r = check_panel(panel(self.now, age=7200), source(self.now),
                        self.now)
        self.assertEqual(r["verdict"], "ok")

    def test_custom_max_age(self):
        r = check_panel(panel(self.now, age=301), source(self.now),
                        self.now, {"max_age_seconds": 300})
        self.assertEqual(r["verdict"], "stale")


class TestCheckPanelEmpty(unittest.TestCase):
    def setUp(self):
        self.now = 1_000_000.0

    def test_zero_rows_with_source_rows_is_empty(self):
        p = panel(self.now, inp=0, out=0, rows=0)
        r = check_panel(p, source(self.now), self.now)
        self.assertEqual(r["verdict"], "empty")
        self.assertIn("empty", r["issues"])

    def test_zero_rows_zero_source_is_ok(self):
        p = panel(self.now, inp=0, out=0, rows=0)
        r = check_panel(p, source(self.now, inp=0, out=0, count=0),
                        self.now)
        self.assertEqual(r["verdict"], "ok")

    def test_empty_beats_stale(self):
        p = panel(self.now, age=9000, inp=0, out=0, rows=0)
        r = check_panel(p, source(self.now), self.now)
        self.assertEqual(r["verdict"], "empty")
        self.assertIn("stale", r["issues"])
        self.assertIn("empty", r["issues"])


class TestCheckPanelMismatch(unittest.TestCase):
    def setUp(self):
        self.now = 1_000_000.0

    def test_counter_diff_is_mismatch(self):
        p = panel(self.now, inp=900)
        r = check_panel(p, source(self.now), self.now)
        self.assertEqual(r["verdict"], "mismatch")
        self.assertEqual(r["input_diff"], -100)

    def test_output_diff_is_mismatch(self):
        p = panel(self.now, out=250)
        r = check_panel(p, source(self.now), self.now)
        self.assertEqual(r["output_diff"], 50)
        self.assertIn("mismatch", r["issues"])

    def test_newer_source_skips_mismatch(self):
        # source newer than panel: panel simply hasn't caught up; no
        # mismatch is reported, only staleness if old enough.
        p = panel(self.now, age=60, inp=900)
        s = source(self.now, age=10, inp=1000)
        r = check_panel(p, s, self.now)
        self.assertNotIn("mismatch", r["issues"])
        self.assertEqual(r["input_diff"], 0)

    def test_mismatch_beats_stale(self):
        # source snapshot taken at the same time as the panel, so the
        # mismatch comparison applies even though the panel is old.
        p = panel(self.now, age=9000, inp=900)
        r = check_panel(p, source(self.now, age=9000), self.now)
        self.assertEqual(r["verdict"], "mismatch")
        self.assertIn("stale", r["issues"])


class TestDetectFrozen(unittest.TestCase):
    def setUp(self):
        self.now = 1_000_000.0

    def test_frozen_when_source_moves_panel_does_not(self):
        prev_p = panel(self.now, age=3600, inp=1000, out=200, rows=10)
        curr_p = panel(self.now, age=60, inp=1000, out=200, rows=10)
        prev_s = source(self.now, age=3600, inp=1000, out=200, count=10)
        curr_s = source(self.now, age=60, inp=1500, out=300, count=14)
        r = detect_frozen(prev_p, curr_p, prev_s, curr_s, self.now)
        self.assertEqual(r["verdict"], "frozen")
        self.assertIn("frozen", r["issues"])

    def test_ok_when_both_move(self):
        prev_p = panel(self.now, age=3600, inp=1000, out=200, rows=10)
        curr_p = panel(self.now, age=60, inp=1500, out=300, rows=14)
        prev_s = source(self.now, age=3600, inp=1000, out=200, count=10)
        curr_s = source(self.now, age=60, inp=1500, out=300, count=14)
        r = detect_frozen(prev_p, curr_p, prev_s, curr_s, self.now)
        self.assertEqual(r["verdict"], "ok")

    def test_ok_when_nothing_moves(self):
        prev_p = panel(self.now, age=3600)
        curr_p = panel(self.now, age=60)
        prev_s = source(self.now, age=3600)
        curr_s = source(self.now, age=60)
        r = detect_frozen(prev_p, curr_p, prev_s, curr_s, self.now)
        self.assertEqual(r["verdict"], "ok")

    def test_row_count_move_counts_as_panel_moved(self):
        prev_p = panel(self.now, age=3600, rows=10)
        curr_p = panel(self.now, age=60, rows=11)
        prev_s = source(self.now, age=3600)
        curr_s = source(self.now, age=60, inp=1500, count=14)
        r = detect_frozen(prev_p, curr_p, prev_s, curr_s, self.now)
        self.assertEqual(r["verdict"], "ok")

    def test_reversed_panel_order_rejected(self):
        prev_p = panel(self.now, age=60)
        curr_p = panel(self.now, age=3600)
        with self.assertRaises(ValueError):
            detect_frozen(prev_p, curr_p, source(self.now),
                          source(self.now), self.now)

    def test_reversed_source_order_rejected(self):
        with self.assertRaises(ValueError):
            detect_frozen(panel(self.now), panel(self.now),
                          source(self.now, age=60),
                          source(self.now, age=3600), self.now)

    def test_panel_age_reported(self):
        r = detect_frozen(panel(self.now, age=3600), panel(self.now, age=60),
                          source(self.now, age=3600),
                          source(self.now, age=60), self.now)
        self.assertEqual(r["panel_age_seconds"], 60)


class TestValidation(unittest.TestCase):
    def setUp(self):
        self.now = 1_000_000.0

    def test_missing_field(self):
        p = {"as_of_ts": self.now, "input_tokens": 1, "output_tokens": 1}
        with self.assertRaises(ValueError):
            check_panel(p, source(self.now), self.now)

    def test_future_timestamp(self):
        p = panel(self.now, age=-60)
        with self.assertRaises(ValueError):
            check_panel(p, source(self.now), self.now)

    def test_negative_counter(self):
        p = panel(self.now, inp=-1)
        with self.assertRaises(ValueError):
            check_panel(p, source(self.now), self.now)

    def test_bool_counter_rejected(self):
        p = panel(self.now, inp=True)
        with self.assertRaises(ValueError):
            check_panel(p, source(self.now), self.now)

    def test_nan_rejected(self):
        p = panel(self.now)
        p["input_tokens"] = float("nan")
        with self.assertRaises(ValueError):
            check_panel(p, source(self.now), self.now)


class TestSummarize(unittest.TestCase):
    def test_ok_summary(self):
        self.assertEqual(
            summarize({"verdict": "ok", "issues": []}),
            "ok: panel fresh, counters match")

    def test_frozen_summary(self):
        self.assertEqual(
            summarize({"verdict": "frozen", "issues": ["frozen"]}),
            "frozen: frozen")

    def test_multi_issue_summary(self):
        s = summarize({"verdict": "empty",
                       "issues": ["stale", "empty"]})
        self.assertIn("empty", s)
        self.assertIn("stale", s)


if __name__ == "__main__":
    unittest.main()
