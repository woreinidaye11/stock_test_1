"""The classic rule with made-up closes. No network, no waiting."""
from datetime import date, timedelta
import json
import math
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

import bounce_study
import classic
import classic_study as study
import market
import today

RISE = [100+i*.1 for i in range(260)]


def sessions(n, last="2026-12-28"):
    days, d = [], date.fromisoformat(last)
    while len(days) < n:
        if not today.shut(d):
            days.append(str(d))
        d -= timedelta(1)
    return days[::-1]


class RuleTests(unittest.TestCase):
    def test_a_trade_from_the_dip_to_the_recovery(self):
        closes = [*RISE, 125, 123.5, 122, 123, 125, 127, 128]
        steps = classic.follow(closes)[len(RISE):]
        self.assertEqual([a for a, _ in steps], ["wait", "buy", "hold", "hold", "sell", "wait", "wait"])
        self.assertEqual(steps[4][1], 3)
        self.assertEqual([round(x, 1) for x in classic.rsi(closes)[-7:]], [25.0, 9.4, 5.1, 32.4, 61.8, 75.8, 80.5])      # worked out by hand
        self.assertEqual({a for a, _ in classic.follow(closes)[:len(RISE)]}, {"wait"})
        self.assertEqual({a for a, _ in classic.follow(closes[-150:])}, {"wait"})                   # no 200-day average, no trade
        under = [x-60 if i > 200 else x for i, x in enumerate(RISE)]
        self.assertEqual({a for a, _ in classic.follow([*under, 60, 58, 56])}, {"wait"})             # cheap, but in a falling market

    def test_a_broken_average_ends_the_trade(self):
        closes = [*RISE, 125, 123.5, 122, 115, 109]
        average = classic.averages(closes)
        self.assertLess(closes[-1], .97*average[-1])
        self.assertGreater(closes[-2], .97*average[-2])
        self.assertEqual([a for a, _ in classic.follow(closes)[-4:]], ["buy", "hold", "hold", "sell"])
        self.assertLess(classic.rsi(closes)[-1], classic.LOW)

    def test_the_levels_on_the_page_are_the_rule(self):
        rng, seen = random.Random(3), {"buy": 0, "none": 0, "over": 0, "under": 0}
        for _ in range(150):
            closes = [100.]
            for _ in range(280+rng.randrange(20)):
                closes.append(closes[-1]*math.exp(rng.gauss(.0006, .012)))
            days = sessions(len(closes))
            result = classic.state(days, closes)
            after = lambda price: classic.follow([*closes, price])[-1][0]
            if result["action"] == "wait":
                if "buyAt" in result:
                    seen["buy"] += 1
                    self.assertEqual((after(result["buyAt"]), after(result["buyAt"]+.01)), ("buy", "wait"))
                else:
                    seen["none"] += 1
                    self.assertNotIn("buy", {after(closes[-1]*(1-k/200)) for k in range(80)})
            elif result["action"] in ("hold", "buy"):
                high, low = result["sellAbove"], result["sellBelow"]
                if low+.03 < high:
                    seen["over"] += 1
                    seen["under"] += 1
                    self.assertEqual([after(p) for p in (high+.02, high-.02, low+.02, low-.02)], ["sell", "hold", "hold", "sell"])
        self.assertTrue(all(seen.values()), seen)

    def test_what_the_page_gets(self):
        closes = [*RISE, 125, 123.5, 122, 123]
        days = sessions(len(closes))
        result = classic.state(days, closes)
        self.assertEqual((result["action"], result["held"], result["bought"], result["above"]), ("hold", 2, days[-2], True))
        self.assertNotIn("buyAt", result)
        json.dumps(result, allow_nan=False)


class ReadTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"classic.json"
        self.days = sessions(300)
        self.close = market.session(date.fromisoformat(self.days[-1]))[1]
        self.prices = {n: [100+i*.1 for i in range(300)] for n in classic.PAIRS}
        self.prices["XBI"][-1] = 128.5
        self.lost, self.calls = {}, []
        for patcher in (patch.object(market, "fetch", self.fetch), patch("time.sleep")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def fetch(self, name, interval, period=None, extended=False):
        self.calls.append(name)
        if isinstance(self.lost.get(name), Exception):
            raise self.lost[name]
        rows = [(d, p) for d, p in zip(self.days, self.prices[name]) if d != self.lost.get(name)]
        stamps = [market.session(date.fromisoformat(d))[0] for d, _ in rows]
        values = [p for _, p in rows]
        return dict(meta=dict(regularMarketTime=self.close, regularMarketPrice=self.prices[name][-1]), timestamp=stamps,
                    indicators=dict(quote=[dict(open=values, high=values, low=values, close=values, volume=[1]*len(values))]))

    def test_one_reading_after_every_close(self):
        rule = classic.Classic(self.path)
        self.assertEqual(rule.settled(self.close+100), self.days[-2])
        self.assertEqual(rule.settled(self.close+901), self.days[-1])
        self.assertEqual(rule.step(self.close+1000), 300)
        view = rule.view(self.close+1000)
        first = view["rows"][0]
        self.assertEqual((view["day"], view["missing"], len(view["rows"])), (self.days[-1], [], 7))
        self.assertEqual((first["index"], first["fund"], first["action"], first["next"]), ("XBI", "LABU", "buy", "2026-12-29"))
        self.assertEqual(len(self.calls), 7)
        rule.step(self.close+2000)
        restarted = classic.Classic(self.path)
        restarted.step(self.close+3000)
        self.assertEqual((len(self.calls), restarted.view(self.close+3000)["rows"]), (7, view["rows"]))
        later = market.session(date(2026, 12, 29))[1]+1000
        self.assertEqual((restarted.view(later)["rows"], len(restarted.view(later)["missing"])), ([], 7))       # old closes are never shown as new

    def test_a_gap_and_a_rate_limit_wait(self):
        rule = classic.Classic(self.path)
        self.lost = {"SPY": self.days[-5], "XLE": self.days[-1], "DIA": market.FeedError("offline")}
        with self.assertLogs(level="WARNING"):
            self.assertEqual(rule.step(self.close+1000), 60)
        self.assertEqual(rule.view(self.close+1000)["missing"], ["SPY", "DIA"])         # the closing price itself comes with the quote
        self.calls.clear()
        rule.step(self.close+1060)
        self.assertEqual(self.calls, [])
        self.lost = {}
        self.assertEqual(rule.step(self.close+1700), 300)
        self.assertEqual(sorted(self.calls), ["DIA", "SPY"])
        rule = classic.Classic(self.path.with_name("other"))
        self.lost = {"SPY": market.RateLimited("slow down")}
        self.calls.clear()
        rule.step(self.close+1000)
        rule.step(self.close+1100)
        self.assertEqual(self.calls, ["SPY"])


class StudyTests(unittest.TestCase):
    def prices(self, closes):
        days = sessions(len(closes))
        plain = {d: (a, b) for d, a, b in zip(days, [closes[0], *closes], closes)}
        value, fund = 100., {}
        for a, b, d in zip([closes[0], *closes], closes, days):
            fund[d] = (value, value*(1+3*(b/a-1)))
            value = fund[d][1]
        return plain, fund

    def test_trades_use_the_next_open_of_the_fund(self):
        closes = [*RISE, 125, 123.5, 122, 123, 125, 127, 128]
        plain, fund = self.prices(closes)
        days = sorted(plain)
        k = len(RISE)
        (bought, sold, result), = study.trades(plain, fund, "2025", fee=0)
        self.assertEqual((bought, sold), (days[k+2], days[k+5]))
        self.assertAlmostEqual(result, fund[days[k+5]][0]/fund[days[k+2]][0]-1)

    def test_one_account(self):
        quiet = [*RISE, *(126+i*.1 for i in range(7))]
        dip = [*RISE, 125, 123.5, 122, 123, 125, 127, 128]
        flat, dipping = self.prices(quiet), self.prices(dip)
        dips, idle = dict(QQQ=flat, SMH=flat), flat[0]
        args = dict(share=.5, first=sorted(flat[0])[200], fee=.001)
        alone, _ = study.account({}, {}, dips, idle, idle, **args)
        same = bounce_study.account(dips, share=.5, first=args["first"], idle=idle, signal=idle, fee=.001)
        for (a, x), (b, y) in zip(alone, same):
            self.assertEqual(a, b)
            self.assertAlmostEqual(x, y, 3)
        markets = {n: dipping for n in ("SPY", "DIA", "IWM")}
        curve, results = study.account({n: p for n, (p, _) in markets.items()}, {n: f for n, (_, f) in markets.items()}, dips, idle, idle, **args)
        self.assertEqual([r[0] for r in results], ["DIA", "IWM"])                        # two at most, the alphabet decides between equals
        self.assertGreater(curve[-1][1], alone[-1][1])
        self.assertTrue(all(r[-1] > 0 for r in results))
        self.assertEqual(study.quarters(curve)["quarters"], 1)                             # the first quarter is only the start
        report = study.describe([*results, ("SPY", "2026-12-28", -.1)])
        self.assertEqual((report["trades"], report["loss"], report["worst"][0]), (3, -.1, -.1))


if __name__ == "__main__":
    unittest.main()
