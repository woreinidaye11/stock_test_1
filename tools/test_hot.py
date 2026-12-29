"""The trial rule with made-up prices. No network, no waiting."""
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import breakout
import hot
import hot_study
import market
import strategy

LAST, DAY, NEXT = "2026-12-16", "2026-12-17", "2026-12-18"
OPEN = {d: market.session(date.fromisoformat(d))[0] for d in (LAST, DAY, NEXT)}
CLOSE = {d: market.session(date.fromisoformat(d))[1] for d in (LAST, DAY, NEXT)}


def history(first=100., last=150., before=152., volume=1e7, n=40, high=None):
    """n sessions up to LAST: flat, then a rise within 21 sessions, and a lower close at the end."""
    days, d = [LAST], LAST
    while len(days) < n:
        d = strategy.previous(d)
        days.append(d)
    rows = []
    for i, day in enumerate(reversed(days)):
        left = n-1-i
        c = last if not left else before if left == 1 else first if left >= 21 else first+(before-first)*(21-left)/20
        rows.append((day, c, c*1.01, c*.99, c, volume))
    rows[-1] = (LAST, before, high or before*1.01, last*.98, last, volume)
    return rows


class RuleTests(unittest.TestCase):
    def test_the_four_conditions(self):
        good = hot.judge(history(), LAST)
        self.assertEqual((good["gain"], good["step"]), (.5, round(.5*(152*1.01-150*.98), 4)))
        self.assertIsNone(hot.judge(history(last=139.), LAST))              # up less than 40%
        self.assertIsNone(hot.judge(history(before=149.), LAST))            # closed higher
        self.assertIsNone(hot.judge(history(volume=5e6), LAST))             # trades too little
        self.assertIsNone(hot.judge(history(high=170.), LAST))              # too far under the high
        self.assertIsNone(hot.judge(history(), DAY))                        # the last close is missing
        self.assertIsNone(hot.judge(history(n=21), LAST))
        self.assertIsNotNone(hot.judge(history(n=22), LAST))                # a month after the first day is enough

    def test_the_bulk_list_only_sorts_out(self):
        self.assertTrue(hot.promising([r[4] for r in history()]))
        self.assertTrue(hot.promising([r[4] for r in history()][:-1]))      # the last close came later
        self.assertFalse(hot.promising([100.]*40))
        self.assertFalse(hot.promising([100.]*21))

    def test_the_study_sees_the_same_days(self):
        rows = history()+[(DAY, 151., 158., 150., 157., 1e7), (NEXT, 160., 161., 159., 160., 1e7)]
        found = [s for s in hot_study.signals("AAA", rows) if hot_study.fits(s)]
        judged = [r[0] for i, r in enumerate(rows) if i+2 < len(rows) and hot.judge(rows[:i+1], r[0])]
        self.assertEqual([s["day"] for s in found], judged)
        self.assertEqual(judged, [LAST])
        price = 151+.5*(152*1.01-150*.98)
        self.assertAlmostEqual(found[0]["net"], 160/price-1-hot.COST)

    def test_one_a_night_is_chosen_before_it_triggers(self):
        rows = [dict(day="2026-01-05", gain=.5, net=.03), dict(day="2026-01-05", gain=.7, net=None), dict(day="2026-01-06", gain=.4, net=-.01)]
        self.assertEqual([s["gain"] for s in hot_study.first(rows)], [.7, .4])


class ServiceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"hot.json"
        self.now, self.asked = CLOSE[LAST]+1000, []
        self.daily = {"AAA": history(), "BBB": history(last=145.), "CCC": history(last=120.), "FUND": history()}
        self.minutes = {"AAA": {DAY: (151., 160.), NEXT: (165., 165.)}, "BBB": {DAY: (150., 151.), NEXT: (149., 149.)}}
        for name, value in (("listed", lambda: {"AAA", "CCC"}), ("active", lambda: {"BBB", "FUND"}), ("closes", self.closes)):
            p = patch.object(hot, name, value)
            p.start()
            self.addCleanup(p.stop)
        for target in (patch.object(market, "fetch", self.fetch), patch.object(hot.time, "sleep", lambda s: None)):
            target.start()
            self.addCleanup(target.stop)

    def closes(self, names, last):
        return {n: [r[4] for r in self.daily[n] if r[0] <= last] for n in names if n in self.daily}

    def fetch(self, name, interval, period=None, extended=False):
        self.asked.append((name, interval))
        kind = "ETF" if name == "FUND" else "EQUITY"
        rows = []
        if interval == "1d":
            rows = [(market.session(date.fromisoformat(d))[0], o, h, l, c, v) for d, o, h, l, c, v in self.daily[name]]
        else:
            for d, (first, later) in self.minutes[name].items():
                for i in range(390):
                    if OPEN[d]+60*i < self.now:
                        p = first if i < 40 else later
                        rows.append((OPEN[d]+60*i, p, p, p, p, 1000))
        last = max((r for r in rows), default=(self.now, 1, 1, 1, 1, 1))
        return dict(meta=dict(instrumentType=kind, regularMarketTime=last[0], regularMarketPrice=last[4], regularMarketDayHigh=last[2],
                              regularMarketDayLow=last[3], regularMarketVolume=1), timestamp=[r[0] for r in rows],
                    indicators=dict(quote=[{k: [r[i] for r in rows] for i, k in enumerate(("open", "high", "low", "close", "volume"), 1)}]))

    def make(self):
        return hot.Hot(self.path, extra=lambda: ["CCC"])

    def test_chooses_the_strongest_and_follows_it_to_the_next_opening(self):
        h = self.make()
        self.assertFalse(h.view(self.now)["ready"])
        h.step(self.now)
        page = h.view(self.now)
        self.assertEqual([(r["fund"], r["rank"], r["state"]) for r in page["rows"]], [("AAA", 0, "before"), ("BBB", 1, "before")])
        self.assertTrue(page["ready"])
        self.assertEqual((page["day"], page["checked"], page["share"]), (DAY, 4, hot.SHARE))
        self.assertNotIn(("CCC", "1d"), self.asked)         # its closes already showed that it does not fit
        asked = len(self.asked)
        h.step(self.now+60)
        self.assertEqual(len(self.asked), asked)            # once per close
        self.now = OPEN[DAY]+2460
        h.step(self.now)
        a, b = h.view(self.now)["rows"]
        self.assertEqual((a["state"], a["hit"], a["paid"], a["late"]), ("hit", OPEN[DAY]+2400, 160., False))
        self.assertEqual(b["state"], "waiting")
        self.now = OPEN[NEXT]+120
        self.daily = {n: rows+[(DAY, 151, 160, 150, 159, 1e7)] for n, rows in self.daily.items()}
        h = self.make()                                     # after a restart
        h.step(self.now)
        page = h.view(self.now)
        held = next(r for r in page["rows"] if r["fund"] == "AAA")["held"]
        self.assertEqual((held["sold"], held["net"]), (165., round(165/160-1-hot.COST, 6)))
        self.assertEqual(page["record"], dict(trades=1, won=1, account=round(hot.SHARE*held["net"], 6)))

    def test_a_spare_stock_never_counts(self):
        self.minutes["BBB"][DAY] = (150., 170.)
        h = self.make()
        h.step(self.now)
        for self.now in (OPEN[DAY]+2460, OPEN[NEXT]+120):
            h.step(self.now)
        self.assertEqual(h.view(self.now)["record"]["trades"], 1)
        self.assertIn("net", h.items["BBB"][DAY])
        self.assertTrue(all(not r["held"] for r in h.view(self.now)["rows"] if r["fund"] == "BBB"))

    def test_chosen_after_the_opening_is_marked_and_not_counted(self):
        self.now = OPEN[DAY]+3600
        h = self.make()
        h.step(self.now)
        self.assertTrue(h.view(self.now)["rows"][0]["late"])
        self.now = OPEN[NEXT]+120
        h.step(self.now)
        self.assertEqual(h.view(self.now)["record"]["trades"], 0)

    def test_waits_after_a_failed_list_and_keeps_following(self):
        h = self.make()
        with patch.object(hot, "listed", side_effect=OSError), patch.object(hot, "active", side_effect=KeyError):
            with self.assertRaises(market.FeedError):
                h.step(self.now)
            self.assertEqual(h.step(self.now+60), min(840, h.step(self.now+60)))
        self.assertFalse(h.view(self.now)["ready"])
        h.step(self.now+hot.AGAIN)
        self.assertTrue(h.view(self.now)["ready"])
        with patch.object(hot, "active", side_effect=OSError):      # one of the two sources is enough
            self.assertEqual(len(hot.Hot(self.path).scan(LAST, self.now)), 1)

    def test_an_empty_evening(self):
        self.daily = {n: history(last=120.) for n in self.daily}
        h = self.make()
        h.step(self.now)
        page = h.view(self.now)
        self.assertEqual((page["rows"], page["ready"]), ([], True))

    def test_the_two_funds_keep_their_own_rule(self):
        self.assertEqual(breakout.Breakout.share, .25)
        self.assertEqual((breakout.cost("SOXL"), hot.Hot.cost("SOXL")), (.001, .002))


if __name__ == "__main__":
    unittest.main()
