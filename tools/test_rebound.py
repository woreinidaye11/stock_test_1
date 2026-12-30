"""The research panel on reclaimed closes. Made-up bars, no network access."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

import daily_review
import market
import parallel
import rebound as rb

DAY = "2026-12-30"
START = parallel.session(DAY)[0]
PLAN = rb.bracket(100, 98.5, prior="2026-12-29", streak=True, change=-.02)
# Under the last close in the first quarter of an hour, back over it and the average price in the second.
RECLAIM = [(99.9, 100, 99.4, 99.5), (99.5, 99.6, 99.2, 99.3), (99.3, 99.5, 99.25, 99.4),
           (99.4, 99.8, 99.4, 99.7), (99.7, 100.1, 99.7, 100), (100, 100.6, 99.95, 100.5)]
WAIT, TEST = (100.5, 100.7, 100.3, 100.6), (100.6, 100.65, 99.95, 100.2)


def tape(rows, volume=1000):
    return {START+i*rb.STEP: (*row, volume) for i, row in enumerate(rows)}


def quote(rows, late=0):
    end = START+len(rows)*rb.STEP
    return dict(bars=tape(rows), end=end-late, stamp=end-late)


class LevelTests(unittest.TestCase):
    def test_prices_are_whole_cents_and_the_risk_has_limits(self):
        self.assertEqual([PLAN[k] for k in ("ref", "low", "stop", "target")], [100, 98.5, 98.49, 102.27])
        self.assertIsNone(rb.bracket(100, 99.9))        # closer than 0.3%
        self.assertIsNone(rb.bracket(100, 96.5))        # further than 3%
        self.assertIsNone(rb.bracket(.02, .01))

    def test_three_lower_closes_or_two_percent(self):
        rows = lambda *closes: [(f"d{i}", c, c, .99*c, c) for i, c in enumerate(closes)]
        self.assertTrue(rb.levels(rows(103, 102, 101, 100))["streak"])
        self.assertEqual(rb.levels(rows(100, 101, 102, 99.9))["change"], round(99.9/102-1, 6))
        self.assertFalse(rb.levels(rows(100, 101, 102, 99.9))["streak"])
        self.assertIsNone(rb.levels(rows(100, 103, 101, 100)))
        self.assertIsNone(rb.levels(rows(102, 101, 100)))

    def test_lower_closes_are_counted_on_the_calendar(self):
        closes = {"2026-12-29": 5, "2026-12-28": 6, "2026-12-24": 7, "2026-12-23": 8, "2026-12-22": 7}
        history = {d: (d, c, c, c, c) for d, c in closes.items()}
        self.assertEqual(rb.falls(history, "2026-12-29"), 3)        # Christmas and the weekend do not count
        self.assertEqual(rb.falls(history, "2026-12-23"), 0)
        del history["2026-12-28"]
        self.assertEqual(rb.falls(history, "2026-12-29"), 0)


class SignalTests(unittest.TestCase):
    def signal(self, rows, through=None):
        return rb.signal(PLAN, tape(rows), START, through or START+len(rows)*rb.STEP)

    def test_a_reclaimed_close_is_seen_when_the_quarter_ends(self):
        self.assertEqual(self.signal(RECLAIM[:1])["state"], "reclaim")
        self.assertEqual(self.signal(RECLAIM[:5])["state"], "reclaim")
        found = self.signal(RECLAIM)
        self.assertEqual((found["state"], found["decision"], found["price"]), ("confirm", START+1800, 100.5))
        self.assertEqual((found["active"], found["expires"]), (START+2100, START+3000))
        self.assertEqual(self.signal([(100.5, 100.9, 100.2, 100.8)]*6)["state"], "dip")         # never under it
        self.assertEqual(self.signal([*RECLAIM[:5], (100, 102.6, 99.95, 102.5)])["state"], "extended")

    def test_the_low_a_gap_and_the_window_end_it(self):
        self.assertEqual(self.signal([(99, 99.2, 98.49, 99), *RECLAIM])["state"], "invalid")
        rows = tape(RECLAIM)
        del rows[START+rb.STEP]
        self.assertEqual(rb.signal(PLAN, rows, START, START+1800)["state"], "missing")
        self.assertEqual(self.signal([(99.5, 99.6, 99.4, 99.5)]*24)["state"], "expired")

    def follow(self, *rows, mode="limit"):
        rows = [*RECLAIM, *rows]
        end = START+len(rows)*rb.STEP
        return rb.follow(PLAN, tape(rows), rb.signal(PLAN, tape(rows), START, START+1800), end, mode)

    def test_a_retest_fills_once_and_the_stop_comes_first(self):
        won = self.follow(WAIT, TEST, (100.2, 102.3, 100.1, 102))
        self.assertEqual((won["state"], won["ref"], won["sold"]), ("target", 100, 102.27))
        self.assertAlmostEqual(won["net"], 102.27/100-1-rb.COST)
        both = self.follow(WAIT, TEST, (100.2, 102.3, 98.4, 102))
        self.assertEqual((both["state"], both["sold"]), ("stopped", 98.49))
        gap = self.follow(WAIT, TEST, (98.2, 98.3, 98, 98.1))
        self.assertEqual((gap["state"], gap["sold"]), ("stopped", 98.2))
        flat = (100.2, 100.4, 100, 100.1)
        self.assertEqual(self.follow(WAIT, TEST, *[flat]*10)["state"], "tracking")
        late = self.follow(WAIT, TEST, *[flat]*11)
        self.assertEqual((late["state"], late["sold"], late["at"]), ("time", 100.1, START+7*300+rb.HOLD))

    def test_orders_that_never_fill(self):
        above = (100.6, 100.9, 100.2, 100.7)
        self.assertEqual(self.follow()["state"], "delay")
        self.assertEqual(self.follow(WAIT)["state"], "waiting")
        self.assertEqual(self.follow(WAIT, (100.6, 100.7, 99.995, 100.2), above, above)["state"], "missed")       # the exact price is no fill
        self.assertEqual(self.follow(WAIT, (101, 102.3, 100.9, 102))["state"], "extended")
        self.assertEqual(self.follow((100.5, 102.3, 100.4, 102), TEST)["state"], "cancelled")
        self.assertEqual(self.follow((100.5, 100.6, 98.4, 99), TEST)["state"], "cancelled")

    def test_a_buyer_at_the_opening_does_not_wait(self):
        found = rb.follow(PLAN, tape([(99.9, 100, 99.4, 99.5), (99.5, 102.4, 99.4, 102)]), dict(active=START), START+600, "touch")
        self.assertEqual((found["state"], found["ref"], found["sold"]), ("target", 99.9, 102.27))
        self.assertEqual(rb.follow(PLAN, tape([(98.4, 99, 98, 98.9)]), dict(active=START), START+300, "touch")["state"], "invalid")

    def test_a_reversal_after_a_fall_from_the_opening(self):
        rows = [(100, 100.1, 99.5, 99.6), (99.6, 99.7, 99, 99.1), (99.1, 99.2, 98.6, 98.8),
                (98.8, 99, 98.7, 98.9), (98.9, 99.05, 98.8, 99), (99, 99.6, 98.95, 99.5)]
        found = rb.intraday(tape(rows), START, START+1800)
        self.assertEqual((found["state"], found["ref"], found["low"], found["decision"]), ("confirm", 99.05, 98.7, START+1800))
        self.assertEqual(rb.intraday(tape(rows[:5]), START, START+1500)["state"], "waiting")
        self.assertEqual(rb.intraday(tape([(100, 100.2, 99.9, 100)]*24), START, START+7200)["state"], "expired")


class BoardTests(unittest.TestCase):
    def test_nothing_is_read_from_a_late_or_unopened_tape(self):
        self.assertEqual(rb.observe(PLAN, {}, START, START-60)["state"], "before")
        self.assertEqual(rb.observe(PLAN, {}, START, START+60)["state"], "dip")
        now = START+1800
        self.assertEqual(rb.observe(PLAN, quote(RECLAIM, late=300), START, now)["state"], "missing")
        seen = rb.observe(PLAN, quote(RECLAIM), START, now+30)
        self.assertEqual((seen["state"], seen["seen"], seen["late"]), ("delay", now+30, False))
        self.assertTrue(rb.observe(PLAN, quote(RECLAIM), START, now+200)["late"])

    def test_a_saved_decision_does_not_move(self):
        rows, now = [*RECLAIM, WAIT, TEST], START+8*300
        setup = {k: v for k, v in rb.signal(PLAN, tape(RECLAIM), START, START+1800).items() if k != "state"}
        saved = dict(setup=setup, seen=START+1810, state="waiting")
        moved = quote([(99.9, 100, 98.4, 99.5), *rows[1:]])             # the source revised an early bar below the low
        self.assertEqual(rb.observe(PLAN, moved, START, now)["state"], "invalid")
        self.assertEqual(rb.observe(PLAN, moved, START, now, saved)["state"], "tracking")
        done = dict(saved, state="target", ref=100, sold=102.27, net=.0207, hit=1, at=2)
        kept = rb.observe(PLAN, moved, START, now, done)
        self.assertEqual((kept["state"], kept["net"], kept["seen"]), ("target", .0207, START+1810))

    def server(self):
        closed = market.session(market.date.fromisoformat("2026-12-29"))[1]
        days = ("2026-12-23", "2026-12-24", "2026-12-28", "2026-12-29")
        row = lambda *closes, asOf=closed: dict(day="2026-12-29", asOf=asOf, daily=[(d, c, c+.5, .99*c, c, 1) for d, c in zip(days, closes)])
        rows = dict(AAA=row(103, 102, 101, 100), BBB=row(100, 101, 102, 103), CCC=row(103, 102, 101, 100, asOf=closed-60), DDD=row(103, 102, 101))
        latest = dict(day="2026-12-29", rows=[dict(symbol="NVDA", price=100, low=99, change=-3, confirmed=True), dict(symbol="AMD", price=100, low=99, change=-1, confirmed=True),
                                             dict(symbol="KLAC", price=100, low=99, change=-3, confirmed=False), dict(symbol="XOM", price=100, low=99, change=-3, confirmed=True)])
        return SimpleNamespace(screen=SimpleNamespace(snapshot=lambda: dict(latest=latest)),
                               watch=SimpleNamespace(lock=threading.Lock(), names=list(rows), rows=rows, parallel=SimpleNamespace(cache={"AAA": quote([*RECLAIM, WAIT, TEST])})))

    def test_only_confirmed_closes_make_a_level(self):
        plans, missing = rb.candidates(self.server(), DAY)
        self.assertEqual((sorted(plans), sorted(missing)), (["AAA", "NVDA"], ["CCC", "DDD"]))
        self.assertEqual((plans["AAA"]["tracked"], plans["AAA"]["fell"], plans["NVDA"]["tracked"]), (True, 3, False))

    def test_the_review_keeps_it_apart(self):
        with tempfile.TemporaryDirectory() as folder:
            book = daily_review.Book(Path(folder))
            self.assertTrue(book.watch_rebounds(self.server(), DAY, START+8*300))
            self.assertEqual([r["status"]["state"] for r in book.rebounds["rows"]], ["tracking", "daily"])
            self.assertFalse(book.watch_rebounds(self.server(), DAY, START+8*300))              # nothing new for the page
            row, = book.sessions[DAY]["rows"].values()
            self.assertEqual((row["source"], row["experimental"], row["level"], row["stop"], row["late"]), ("rebound", True, 100, 98.99, True))


if __name__ == "__main__":
    unittest.main()
