"""Data alignment, execution timing and account denominators. No external data."""
import unittest

import breakout
import watching_study as study


def candles(prices, width=1):
    return {m: (m, x, x, x, x, 100) for m, x in zip(range(0, 390, width), prices)}


class EntryTests(unittest.TestCase):
    def test_opening_range_is_fixed_before_the_trigger_and_pays_the_gap(self):
        bars = candles([100]*14+[102, 104])
        signals = breakout.entries(bars, 1, 100, 3)
        self.assertEqual(signals["range15"], (15, 104))
        self.assertEqual(signals["early"], (15, 104))
        del bars[5]
        self.assertNotIn("range15", breakout.entries(bars, 1, 100, 3))

    def test_wait_for_closed_candle_and_pay_the_next_open(self):
        bars = candles([100]*4+[102])
        self.assertNotIn("hold5", breakout.entries(bars, 1, 99, 1))
        bars[5] = (5, 104, 105, 103, 105, 10)
        first = breakout.entries(bars, 1, 99, 1)
        self.assertEqual(first["hold5"], (5, 104))
        self.assertEqual(first["early"], (4, 102))
        bars.update({i: (i, 110, 120, 80, 90, 300) for i in range(6, 120)})
        self.assertEqual(breakout.entries(bars, 1, 99, 1)["hold5"], first["hold5"])
        del bars[1]
        self.assertNotIn("hold5", breakout.entries(bars, 1, 99, 1))

    def test_reclaim_must_follow_immediately_and_cannot_enter_at_cutoff(self):
        bars = candles([100, 98, 103, 105], 5)
        self.assertEqual(breakout.entries(bars, 5, 100, 3)["reclaim"], (15, 105))
        bars.pop(10)
        self.assertNotIn("reclaim", breakout.entries(bars, 5, 100, 3))
        bars = candles([100]*23+[104, 105], 5)
        self.assertNotIn("hold5", breakout.entries(bars, 5, 100, 3))
        self.assertEqual(breakout.entries(bars, 5, 100, 3)["early"], (115, 104))
        self.assertNotIn("intraday", study.evaluate(bars, 5, 100, 3, 106, .001))

    def test_first_hit_is_not_a_retroactive_profit_target(self):
        bars = {0:(0, 100, 115, 99, 101, 100)}
        result = study.evaluate(bars, 1, 100, 2, 98, .001)
        self.assertNotIn("delay", result)
        self.assertEqual(result["take2"], result["early"])
        bars[1] = (1, 101, 115, 99, 105, 100)
        self.assertGreaterEqual(study.evaluate(bars, 1, 100, 2, 98, .001)["take2"][0]*.25, .02)


class StudyTests(unittest.TestCase):
    def test_use_actual_adjacent_exchange_sessions_and_daily_units(self):
        days = ["2021-02-25", "2021-02-26", "2021-03-01", "2021-03-02"]
        prices = list(zip(days, [11, 10, 10, 11], [12, 10.5, 11, 12], [10, 9.5, 9, 9], [11, 10, 10, 11], [1]*4))
        source = [(days[2], 0, 150, 160, 149, 151, 100)]
        row, = study.replay(source, prices, days, .001, 1)
        self.assertAlmostEqual(row[1]["early"][0], 165/157.5-1-.001)
        self.assertFalse(list(study.replay(source, prices[:-1], days, .001, 1)))
        self.assertFalse(list(study.replay([(days[2], 2, *source[0][2:])], prices, days, .001, 1)))
        self.assertIsNone(study.units(1.4, 1))

    def test_duplicate_and_after_hours_prints_excluded(self):
        rows = [("2026-12-24", i, 2, 2, 1, 2, 50) for i in (0, 1, 1, 209, 210)]
        (_, bars), = study.sessions(rows)
        self.assertEqual(list(bars), [0, 209])

    def test_flats_do_not_disappear_and_goal_is_account_return(self):
        days = [("2025-01-01", {}), ("2025-01-02", {"early": (.08, .25)}), ("2025-01-03", {"early": (-.12, .25)})]
        metrics = study.summary(days, "early")
        self.assertEqual([metrics[k] for k in ("days","trades","won","plus2","minus2","drawdown")], [3, 2, 50, 1, 1, -3])
        self.assertEqual(metrics["accountMean"], -.3333)
        self.assertEqual(study.summary(days, "early", allocation=.125)["plus2"], 0)
        self.assertIsNone(study.summary(days, "hold5")["fundMean"])

    def test_blocks_include_months_without_fills(self):
        days = [(f"2025-{i:02d}-01", {}) for i in range(1, 13)]
        self.assertIsNone(study.delta_interval(days[:-1], "hold5"))
        self.assertEqual(study.delta_interval(days, "hold5"), [0, 0])
