"""Synthetic, offline checks for the exploratory daily study."""
import unittest

import backtest
import luk_study as study


class SignalTests(unittest.TestCase):
    def test_first_touch_requires_rising_average_and_reclaim(self):
        # The peak and any future lows are outside the interval being tested.
        bars = [(i, 10, 12, low, 11, 1) for i, low in enumerate([8, 11, 11, 10.04, 5])]
        ema = [9, 9.2, 9.7, 10, 12]
        self.assertTrue(study.first_touch(bars, ema, 0, 3))
        self.assertFalse(study.first_touch(bars, [10]*5, 0, 3))
        bars[3] = (3, 9, 12, 9, 10, 1)
        self.assertFalse(study.first_touch(bars, ema, 0, 3))
        bars[3] = (3, 10, 12, 10, 11, 1)
        bars[1] = (1, 10, 12, 9, 11, 1)
        self.assertFalse(study.first_touch(bars, ema, 0, 3))

    def test_weak_bounce_requires_falling_resistance_and_recent_bottom(self):
        closes = [10]*126 + [5, 5.1, 5.3, 5.6, 6]
        bars = [(i, c+.1, c+.5, c-.1, c, 1) for i, c in enumerate(closes)]
        nine = [6.6]*130 + [6.5]
        args = (bars, closes, nine, [7]*131, [8]*131, 130)
        self.assertTrue(study.weak_bounce(*args))
        nine[130] = 6.7
        self.assertFalse(study.weak_bounce(*args))
        nine[130] = 6.5
        closes[129] = 5  # The most recent tied bottom was just yesterday.
        self.assertFalse(study.weak_bounce(*args))

    def test_narrow_first_uses_signal_day_and_preserves_original(self):
        orders = {0: [(-90, "A"), (-50, "B"), (-30, "C")]}
        prices = {n: {0: (10, 10, low)} for n, low in zip("ABC", [8, 9, 9])}
        narrow = study.by_stop_width([0, 1], prices, orders)
        self.assertEqual([n for _, n in narrow[0]], ["B", "C", "A"])
        self.assertEqual(orders[0][0][1], "A")

    def test_qqq_trend_uses_signal_close_only(self):
        prices = {i: (0, 0, 0, c) for i, c in enumerate([100, 99, 101, 1])}
        self.assertEqual(study.above_ema50(prices), {0, 2})

    def test_forward_returns_use_same_dates_and_skip_incomplete_windows(self):
        days = [f"2026-11-0{i}" for i in range(1, 8)]
        weak = {days[0]: ["A", "B"], days[1]: ["A"], days[2]: ["C"]}
        def prices(end):
            # Entries on days 1 and 2 have an adjustment factor of 0.5.
            return {d: (100, 130, 60, 100, end.get(i, 50)) for i, d in enumerate(days)}

        stocks = {"A": prices({5: 55, 6: 45}), "B": prices({5: 65})}
        qqq = prices({5: 52, 6: 51})
        result = study.bounce_summary(days, weak, stocks, qqq, {days[0]})
        self.assertEqual(result["all"]["signals"], 3)
        self.assertEqual(result["all"]["dates"], 2)
        self.assertAlmostEqual(result["all"]["mean"], .05)  # average of +20% and -10%
        self.assertAlmostEqual(result["all"]["qqq_mean"], .03)
        self.assertEqual(result["all"]["declining_share"], .5)
        self.assertAlmostEqual(result["qqq_at_or_above_50"]["mean"], .20)
        self.assertAlmostEqual(result["qqq_below_50"]["mean"], -.1)


class RiskTests(unittest.TestCase):
    def run_trade(self, bars, risk=.003):
        values = [(9, 10, 8, 9, 9, 8, 1)] + bars
        days = list(range(len(values)))
        orders = {d: [] for d in days}
        orders[0] = [(-30, "A")]
        returns = []
        curve, trades = backtest.replay(days, {"A": dict(enumerate(values))}, orders,
                                        {}, .001, breakout=True, risk_budget=risk,
                                        account_returns=returns)
        self.assertEqual(len(trades), 1)
        self.assertAlmostEqual(returns[0], curve[-1]-1)
        return returns[0]

    def test_known_trigger_includes_costs_and_cannot_raise_original_cap(self):
        bars = [(10, 11, 7, 10, 10, 9, 1)]
        self.assertAlmostEqual(self.run_trade(bars), -.003)
        self.assertAlmostEqual(self.run_trade(bars, risk=1), self.run_trade(bars, risk=None))

    def test_opening_gaps_can_exceed_budget_on_entry_or_exit(self):
        self.assertLess(self.run_trade([(12, 13, 7, 10, 10, 9, 1)]), -.003)
        self.assertLess(self.run_trade([(10, 11, 9, 10, 10, 9, 1),
                                        (6, 7, 5, 7, 7, 9, 1)]), -.003)

    def test_invalid_budget_or_unknown_entry_rejected(self):
        for risk, trigger in [(0, True), (1.1, True), (.003, False)]:
            with self.assertRaises(ValueError):
                backtest.replay([], {}, {}, {}, 0, breakout=trigger, risk_budget=risk)


if __name__ == "__main__":
    unittest.main()
