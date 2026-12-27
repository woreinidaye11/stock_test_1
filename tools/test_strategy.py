"""Deterministic observation windows and execution checks. No network access."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import backtest
import market
import screener
import strategy


def clock(at):
    return market.market_clock(datetime.fromisoformat(at).replace(tzinfo=timezone.utc).timestamp())


def sample():
    return {"AAA": {"2026-12-21": (9, 7, True),
                    "2026-12-22": (9, 7, True),
                    "2026-12-23": (9, 7, False),
                    "2026-12-24": (10.004, 8, True)},
            "BBB": {"2026-12-23": (8, 6, True)}}


def rows(data, stamp):
    return [dict(symbol=name, asOf=stamp, _recent=bars, outer={"price": 999})
            for name, bars in data.items()]


class ObservationTests(unittest.TestCase):
    def test_close_to_next_session_across_holiday(self):
        c = clock("2026-12-24T19:00")
        raw = rows(sample(), c["close"])
        result = strategy.evaluate(raw, c)
        plan = result["plan"]
        self.assertEqual(plan["target"], "2026-12-28")
        self.assertEqual(plan["counts"], [1, 1, 1])
        self.assertEqual(plan["count"], 3)
        self.assertEqual(plan["candidates"], {"AAA": dict(high=10.004, low=8, state="next")})
        self.assertNotIn("_recent", raw[0])
        self.assertEqual(result["review"]["day"], "2026-12-23")

    def test_unconfirmed_close_cannot_arm_a_plan(self):
        c = clock("2026-12-24T19:00")
        data = rows(sample(), c["close"])
        data[0]["asOf"] -= 60
        result = strategy.evaluate(data, c)
        self.assertEqual(result["incomplete"], 1)
        self.assertEqual(result["plan"]["count"], 2)
        self.assertFalse(result["plan"]["candidates"])

    def test_partial_bar_never_counts_as_another_rebound(self):
        c = clock("2026-12-28T16:30")
        for high, low, state in ((10, 9, "waiting"), (10.004, 9, "hit"), (11, 8, "both")):
            data = sample()
            data["AAA"][c["day"]] = (high, low, True)
            result = strategy.evaluate(rows(data, c["close"]-500), c)
            self.assertIsNone(result["review"])
            self.assertEqual(result["plan"]["count"], 3)
            self.assertEqual(result["plan"]["candidates"]["AAA"]["state"], state)

    def test_expiry_and_missing_target_day(self):
        c = clock("2026-12-28T22:00")
        for value, expected in ((None, "unknown"), ((10, 9, False), "expired")):
            data = sample()
            if value:
                data["AAA"][c["day"]] = value
            result = strategy.evaluate(rows(data, c["close"]), c)
            self.assertEqual(result["review"]["candidates"]["AAA"]["state"], expected)
            self.assertEqual(result["plan"]["target"], "2026-12-29")
            self.assertFalse(result["plan"]["candidates"])

    def test_watch_uses_fresh_regular_prices_and_never_mutates_scan(self):
        with tempfile.TemporaryDirectory() as root:
            screen = screener.Screener(Path(root)/"s.json")
            c = clock("2026-12-24T19:00")
            screen.latest = dict(strategy=strategy.evaluate(rows(sample(), c["close"]), c))
            info = dict(symbol="AAA", day="2026-12-28", regularRange=[11, 9], asOf=0)
            c = clock("2026-12-28T16:30")
            now = info["asOf"] = c["close"]-1000
            self.assertEqual(screen.focus(info, c, now)["state"], "hit")
            self.assertEqual(screen.focus(info, c, now+121)["state"], "unknown")
            self.assertIsNone(screen.focus(info, clock("2026-12-28T22:00"), now))
            self.assertEqual(screen.latest["strategy"]["plan"]["candidates"]["AAA"]["state"], "next")


class ReplayTests(unittest.TestCase):
    def replay(self, bars, count=3, fee=0):
        # open, high, low, close, adjusted close, EMA10, volume
        values = [(9, 10, 8, 9, 9, 8, 1)] + bars
        dates = list(range(len(values)))
        signals = {day: [] for day in dates}
        signals[0] = [(-30, "AAA")]
        return backtest.replay(dates, {"AAA": dict(enumerate(values))}, signals,
                               dict.fromkeys(dates, count), fee, clustered=True, breakout=True)

    def test_breadth_and_one_session_validity(self):
        first = (9, 9.9, 9, 9, 9, 8, 1)
        second = (10, 12, 10, 12, 12, 9, 1)
        self.assertEqual(self.replay([second], 2)[0], [1, 1])
        self.assertEqual(self.replay([first, second])[0], [1, 1, 1])

    def test_open_gap_and_costs(self):
        curve, trades = self.replay([(12, 13, 11, 12, 12, 10, 1), (6, 9, 5, 7, 7, 9, 1)], fee=.001)
        net = 6*.999/(12*1.001)
        self.assertAlmostEqual(trades[0], net-1)
        self.assertAlmostEqual(curve[-1], .8+.2*net)

    def test_both_levels_and_next_open_ema_exit(self):
        self.assertAlmostEqual(self.replay([(9, 12, 7, 11, 11, 8, 1)])[1][0], -.2)
        bars = [(9, 11, 8.5, 9, 9, 9.5, 1), (11, 12, 7, 8, 8, 9, 1)]
        self.assertAlmostEqual(self.replay(bars)[1][0], .1)


if __name__ == "__main__":
    unittest.main()
