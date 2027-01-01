"""Deterministic accounting, timing and sample checks. No quote files required."""
from collections import defaultdict
import unittest

import monthly_study as study
import monthly_trend as trend
import monthly_v71 as v71


class MeasurementTests(unittest.TestCase):
    def test_calendar_marks_do_not_count_a_midmonth_touch(self):
        marks = {"2026-01-02": 1.60, "2026-01-30": 1.25, "2026-02-27": 1.875}
        m, dd = study.monthly(marks)
        self.assertEqual(m, {"2026-01": .25, "2026-02": .5})
        self.assertAlmostEqual(dd, 1.25/1.60-1)
        self.assertEqual(study.describe(m, dd)["rolling50"][1], [1, 2])

    def test_first_day_drawdown_and_rebased_period(self):
        _, data = study.summarize({"2017-12-29": .75, "2018-01-02": .6, "2018-01-31": .75})
        self.assertAlmostEqual(data["drawdown"], -.4)
        self.assertAlmostEqual(data["periods"]["2018"]["drawdown"], -.2)
        self.assertAlmostEqual(data["periods"]["2018"]["cagr"], 0)

    def test_rolling_windows_containing_the_same_jump_overlap(self):
        curve = {f"d{i:02}": (1 if i < 21 else 1.5) for i in range(1, 26)}
        result = study.rolling21(curve, "d00")
        self.assertEqual((result["windows"], result["hits"]), (5, 5))
        self.assertEqual(result["non_overlapping"], [("d00", "d21")])

    def test_paired_removal_drops_same_month(self):
        left, right = {"a": .2, "b": -.3}, {"a": .25, "b": .1}
        result = study.contribution(left, right)
        self.assertAlmostEqual(result["relative"][1], 1.25/1.2-1)

    def test_reject_bad_data(self):
        with self.assertRaises(ValueError):
            study.monthly({"b": 1., "a": .9})
        with self.assertRaises(ValueError):
            study.check_days(["2010-04-01", "2026-11-30"])


class CashTests(unittest.TestCase):
    def setUp(self):
        self.tape = {"a": (100, 103, 99, 102), "b": (110, 115, 105, 112),
                     "c": (120, 125, 115, 124), "d": (125, 128, 120, 126)}
        self.orders = {"a": v71.Entry("TQQQ", "breakout", True, 100.)}
        self.market = {"TQQQ": self.tape}, self.orders, defaultdict(set)

    def test_winning_half_can_be_restored_only_once_at_the_following_open(self):
        ledger = []
        c, count = v71.replay("abcd", self.market, add=True, cost_scale=0, add_log=ledger)
        self.assertEqual(count, 1)
        self.assertEqual(ledger, [("c", "TQQQ", .15)])
        self.assertAlmostEqual(c["b"], .75+.00125*(110+112))
        self.assertAlmostEqual(c["c"], .75+.00125*(110-120+248))

    def test_an_unfilled_pick_blocks_additions(self):
        self.orders["c"] = v71.Entry("SOXL", "breakout", True, None)
        _, count = v71.replay("abc", self.market, add=True)
        self.assertEqual(count, 0)

    def test_gap_through_stop_executes_at_open_before_addition(self):
        self.tape["c"] = (80, 120, 70, 119)
        c, n = v71.replay("abc", self.market, add=True, cost_scale=0)
        self.assertEqual(n, 0)
        self.assertAlmostEqual(c["c"], .75+.00125*(110+80))

    def test_stop_cannot_use_later_intraday_high(self):
        self.tape["b"] = (110, 200, 101, 190)
        c, _ = v71.replay("ab", self.market, cost_scale=0)
        self.assertAlmostEqual(c["b"], .75+.00125*(110+190))

    def test_size_change_only_for_weak_tqqq_breakout(self):
        for name, kind, weak in [("TQQQ", "bounce", True), ("SOXL", "breakout", False),
                                 ("SOXL", "breakout", True), ("X", "large", True)]:
            entry = v71.Entry(name, kind, weak, 10.)
            self.assertEqual(entry.weight("base"), entry.weight("tq50"))
        self.assertEqual(self.orders["a"].weight("tq50"), .5)

    def test_cash_limit_and_cost_on_both_sides(self):
        self.tape["b"] = (100, 103, 90, 102)
        c, _ = v71.replay("ab", self.market, "full")
        self.assertAlmostEqual(c["b"], .9995**2)


class TrendTests(unittest.TestCase):
    def test_point_in_time_membership(self):
        spans = [("", "2016"), ("2026", "")]
        self.assertTrue(trend.member(spans, "2015"))
        self.assertFalse(trend.member(spans, "2016"))
        self.assertTrue(trend.member(spans, "2026"))

    def test_entry_add_and_exit_are_all_next_open(self):
        tape = {"X": {"b": (100, 110), "c": (120, 115), "d": (90, 200)}}
        levels = {"X": {"b": (110, 100, .02, True), "c": (115, 120, .02, False)}}
        c, counts = trend.simulate("abcd", "z", tape, levels, {"a": "X"}, set(), trend.Rule(.5, 1), 0.)
        self.assertEqual(c["a"], 1)
        self.assertAlmostEqual(c["b"], 1.05)
        self.assertAlmostEqual(c["d"], 1.10*90/120)
        self.assertEqual(counts["adds"], 1)

    def test_brake_keeps_twenty_sessions_in_cash(self):
        tape = {"X": {i: (100, 80) for i in range(1, 23)}}
        levels = {"X": {i: (80, 70, .02, False) for i in range(1, 23)}}
        signals = {i: "X" for i in range(23)}
        c, counts = trend.simulate(range(1, 23), 0, tape, levels, signals, set(), trend.Rule(1, brake=True), 0.)
        self.assertEqual(counts["entries"], 2)
        self.assertTrue(all(c[i] == 1. for i in range(2, 22)))
        self.assertAlmostEqual(c[22], .8)


if __name__ == "__main__":
    unittest.main()
