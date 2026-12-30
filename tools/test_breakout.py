"""The breakout with made-up prices. No network, no waiting."""
from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import breakout
import breakout_study as study
import classic_study
import market
import today

DAYS = ("2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18")     # Tuesday to Friday
OPEN = {d: market.session(date.fromisoformat(d))[0] for d in DAYS}
CLOSE = {d: market.session(date.fromisoformat(d))[1] for d in DAYS}


class RuleTests(unittest.TestCase):
    def test_only_after_a_lower_close(self):
        self.assertEqual(breakout.distance(41, 42, 39, 40), 1.5)
        self.assertIsNone(breakout.distance(40, 42, 39, 40))
        self.assertIsNone(breakout.distance(39, 42, 39, 40))

    def test_the_stop_price_is_in_cents_and_never_lower(self):
        self.assertEqual([breakout.level(*x) for x in ((36.9, 1.8975), (36.9, 1.9), (224.5, 4.5975), (.1, .2))], [38.8, 38.8, 229.1, .3])

    def test_the_first_minute_at_the_price(self):
        bars = [(0, 10, 10.4, 9.8, 10.2), (60, 10.2, 10.49, 10.1, 10.3), (120, 10.3, 10.6, 10.2, 10.5), (180, 10.9, 11, 10.8, 11)]
        self.assertEqual(breakout.reached(bars, 10.5), (120, 10.5))
        self.assertEqual(breakout.reached(bars, 10.7), (180, 10.9))         # jumped over it, so it costs more
        self.assertIsNone(breakout.reached(bars, 11.01))

    def test_what_an_order_still_needs(self):
        item = dict(day=DAYS[1], step=1.)
        self.assertIsNone(breakout.due(item, OPEN[DAYS[1]]-1))
        self.assertEqual(breakout.due(item, OPEN[DAYS[1]]), DAYS[1])
        self.assertIsNone(breakout.due(dict(item, step=None), CLOSE[DAYS[1]]))
        self.assertIsNone(breakout.due(dict(item, hit=1), OPEN[DAYS[2]]-1))
        self.assertEqual(breakout.due(dict(item, hit=1), OPEN[DAYS[2]]), DAYS[2])
        self.assertIsNone(breakout.due(dict(item, hit=1, over=True), OPEN[DAYS[2]]))
        self.assertEqual(breakout.sale(dict(day=DAYS[3])), "2026-12-21")          # over the weekend


class ServiceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"breakout.json"
        # Both close lower on the 16th. SOXL opens at 40 on the 17th, needs 1.50 more and gets there in minute 40. LABU does not.
        self.daily = {"SOXL": {DAYS[0]: (41, 42, 40, 41), DAYS[1]: (41, 42, 39, 40), DAYS[2]: (40, 43, 39.5, 42), DAYS[3]: (43, 44, 42, 43)},
                      "LABU": {DAYS[0]: (200, 205, 199, 204), DAYS[1]: (203, 204, 196, 200), DAYS[2]: (201, 203, 198, 199), DAYS[3]: (199, 200, 190, 191)}}
        self.path_of = {"SOXL": {DAYS[2]: {0: 40, 40: 41.6, 300: 42}, DAYS[3]: {0: 43}}, "LABU": {DAYS[2]: {0: 201, 100: 203}, DAYS[3]: {0: 199}}}
        self.blank, self.calls, self.now = set(), [], 0
        for patcher in (patch.object(market, "fetch", self.fetch), patch.object(breakout.Breakout, "funds", breakout.FUNDS)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_tqqq_only_joins_in_a_weak_market(self):
        self.daily["TQQQ"] = self.daily["SOXL"]
        self.path_of["TQQQ"] = self.path_of["SOXL"]
        evening = CLOSE[DAYS[1]]+1000
        for weak, state, step in ((True, "before", 1.5), (False, "none", None)):
            with patch.object(breakout.Breakout, "funds", ("SOXL", "TQQQ", "LABU")), patch.object(breakout, "weak", return_value=weak) as asked:
                rule = breakout.Breakout(self.path.with_name(f"extra-{weak}"))
                self.at(rule, evening)
                asked.assert_called_once_with(DAYS[1])
                rows = rule.view(evening)["rows"]
                self.assertEqual([(r["fund"], r["half"]) for r in rows], [("SOXL", False), ("TQQQ", True), ("LABU", False)])
                self.assertEqual((rows[1]["state"], rows[1]["step"], rows[1].get("calm", False)), (state, step, not weak))
                if weak:
                    for now in (OPEN[DAYS[2]]+41*60, CLOSE[DAYS[2]]+901, OPEN[DAYS[3]]+20):
                        self.at(rule, now)
                    view = rule.view(OPEN[DAYS[3]]+20)
                    net = view["rows"][1]["held"]["net"]
                    self.assertAlmostEqual(view["record"]["account"], (breakout.SHARE+breakout.SHARE/2)*net, 6)     # both bought at the same price here

    def test_what_a_weak_market_is(self):
        first = date.fromisoformat(DAYS[1])
        days = [first-timedelta(n) for n in range(330) if not today.shut(first-timedelta(n))][::-1]
        def answer(last):
            closes = [100.]*(len(days)-1)+[last]
            stamps = [market.session(d)[0] for d in days]
            return dict(meta=dict(regularMarketTime=CLOSE[DAYS[1]], regularMarketPrice=last), timestamp=stamps,
                        indicators=dict(quote=[{k: closes for k in ("open", "high", "low", "close", "volume")}]))
        for last, weak in ((99., True), (101., False)):
            with patch.object(market, "fetch", return_value=answer(last)) as fetch:
                self.assertIs(breakout.weak(DAYS[1]), weak)
                fetch.assert_called_once_with("QQQ", "1d", "1y")
        days = days[-50:]
        with patch.object(market, "fetch", return_value=answer(99.)), self.assertRaises(market.FeedError):
            breakout.weak(DAYS[1])

    def fetch(self, name, interval, period=None, extended=False):
        self.calls.append((name, interval, period))
        days = [d for d in DAYS if OPEN[d] < self.now]
        last = days[-1]
        o, h, l, c = self.daily[name][last]
        meta = dict(regularMarketTime=min(self.now, CLOSE[last]), regularMarketPrice=c, regularMarketDayHigh=h, regularMarketDayLow=l)
        if interval == "1d":
            rows = [(OPEN[d], *self.daily[name][d], 1) for d in days if (name, d) not in self.blank]
        else:
            rows = []
            for d in days if period == "5d" else days[-1:]:
                points, before = sorted(self.path_of[name].get(d, {}).items()), None
                for i in range(390 if points else 0):
                    price = [p for m, p in points if m <= i][-1]
                    start = price if before is None else before
                    if OPEN[d]+60*i < self.now:
                        rows.append((OPEN[d]+60*i, start, max(start, price), min(start, price), price, 1))
                    before = price
        return dict(meta=meta, timestamp=[r[0] for r in rows], indicators=dict(quote=[{k: [r[i] for r in rows] for i, k in enumerate(("open", "high", "low", "close", "volume"), 1)}]))

    def at(self, rule, now):
        self.now, self.calls = now, []
        return rule.step(now)

    def test_one_trade_from_the_plan_to_the_sale(self):
        rule = breakout.Breakout(self.path)
        evening = CLOSE[DAYS[1]]+1000
        self.at(rule, evening)
        self.assertEqual(self.calls, [("SOXL", "1d", "1mo"), ("LABU", "1d", "1mo")])
        view = rule.view(evening, busy=dict(funds=[], round=False))
        self.assertEqual((view["day"], view["sale"], [r["state"] for r in view["rows"]], [r["step"] for r in view["rows"]]), (DAYS[2], DAYS[3], ["before"]*2, [1.5, 4.]))
        self.at(rule, evening+600)
        self.assertEqual(self.calls, [])

        start = OPEN[DAYS[2]]
        self.assertEqual(rule.view(start+3)["rows"][0]["state"], "opening")
        self.assertEqual(self.at(rule, start+20), 20)
        self.assertEqual(self.calls, [("SOXL", "1m", "1d"), ("LABU", "1m", "1d")])
        view = rule.view(start+20)
        self.assertEqual([(r["state"], r["opening"], r["level"]) for r in view["rows"]], [("waiting", 40, 41.5), ("waiting", 201, 205.)])
        self.assertEqual(view["rows"][0]["live"], dict(day=DAYS[2], time=start+20, price=40, average=40))
        self.assertEqual([r["fell"] for r in view["rows"]], [1, 1])
        self.assertIsNone(rule.view(start+600)["rows"][0]["live"])          # an old price is not shown
        self.at(rule, start+41*60)
        row = rule.view(start+41*60)["rows"][0]
        self.assertEqual((row["state"], row["hit"], row["paid"]), ("hit", start+40*60, 41.5))
        self.assertEqual(self.at(rule, start+7200), 60)                     # nobody sits in front of it any more
        self.assertEqual(self.calls, [(name, "1m", "1d") for name in breakout.FUNDS])
        self.at(rule, start+7200+660)
        self.at(rule, start+7200+720)
        self.assertEqual(self.calls, [("LABU", "1m", "1d")])                # SOXL is bought and its two hours are over, LABU still waits

        rule = breakout.Breakout(self.path)                                 # a restart in between changes nothing
        self.at(rule, CLOSE[DAYS[2]]+61)
        self.assertTrue(rule.items["LABU"][DAYS[2]]["finished"])
        self.assertNotIn("hit", rule.items["LABU"][DAYS[2]])
        self.at(rule, CLOSE[DAYS[2]]+901)
        self.assertEqual(self.calls, [("SOXL", "1d", "1mo"), ("LABU", "1d", "1mo")])
        view = rule.view(CLOSE[DAYS[2]]+901)
        self.assertEqual([(r["fund"], r["state"], bool(r["held"])) for r in view["rows"]], [("SOXL", "none", True), ("LABU", "before", False)])

        self.at(rule, OPEN[DAYS[3]]+20)
        held = rule.view(OPEN[DAYS[3]]+20)["rows"][0]["held"]
        self.assertEqual(held["sold"], 43)
        self.assertAlmostEqual(held["net"], 43/41.5-1-.001, 6)
        record = rule.view(OPEN[DAYS[3]]+20)["record"]
        self.assertEqual((record["trades"], record["won"]), (1, 1))
        self.assertAlmostEqual(record["account"], breakout.SHARE*held["net"], 6)
        self.at(rule, OPEN[DAYS[3]]+90)
        self.assertEqual(self.calls, [("LABU", "1m", "1d")])
        json.dumps(rule.view(OPEN[DAYS[3]]+90), allow_nan=False)

    def test_the_opening_price_is_asked_for_quickly(self):
        rule = breakout.Breakout(self.path)
        self.at(rule, CLOSE[DAYS[1]]+1000)
        self.path_of["SOXL"][DAYS[2]] = {}
        self.assertEqual(self.at(rule, OPEN[DAYS[2]]+5), 10)
        self.assertEqual(rule.view(OPEN[DAYS[2]]+5)["rows"][0]["state"], "opening")
        self.assertEqual(self.at(rule, OPEN[DAYS[2]]+1000), 20)

    def test_the_quote_fills_an_empty_last_day(self):
        self.blank = {("SOXL", DAYS[1]), ("LABU", DAYS[1])}
        rule = breakout.Breakout(self.path)
        self.at(rule, CLOSE[DAYS[1]]+1000)
        self.assertEqual([rule.items[f][DAYS[2]]["step"] for f in breakout.FUNDS], [1.5, 4.])
        self.blank = {("SOXL", DAYS[0])}
        with self.assertRaises(market.FeedError):
            self.at(breakout.Breakout(self.path.with_name("other")), CLOSE[DAYS[1]]+1000)

    def test_the_order_works_until_the_close(self):
        rule = breakout.Breakout(self.path)
        self.at(rule, CLOSE[DAYS[1]]+1000)
        self.path_of["SOXL"][DAYS[2]] = {0: 40, 130: 41.2, 389: 42}         # the last minute of the session, and nothing in the first two hours
        start = OPEN[DAYS[2]]
        self.at(rule, start+7300)
        view = rule.view(start+7300)
        self.assertEqual((view["early"], view["next"], view["rows"][0]["state"]), (start+7200, OPEN[DAYS[3]], "waiting"))
        self.at(rule, start+8100)
        self.assertFalse(rule.items["SOXL"][DAYS[2]].get("trials"))         # those are watched for two hours only
        self.assertEqual(rule.view(start+8100)["rows"][0]["state"], "waiting")
        self.at(rule, CLOSE[DAYS[2]]+61)
        items = {f: rule.items[f][DAYS[2]] for f in breakout.FUNDS}
        self.assertEqual((items["SOXL"]["hit"], items["SOXL"]["paid"]), (start+389*60, 41.5))
        self.assertNotIn("timing", items["SOXL"])
        self.assertTrue(items["LABU"]["finished"])                          # never got there, so the order is gone
        self.assertNotIn("hit", items["LABU"])
        self.at(rule, OPEN[DAYS[3]]+20)
        view = rule.view(OPEN[DAYS[3]]+20)
        self.assertEqual((view["rows"][0]["held"]["sold"], view["record"]["trades"]), (43, 1))

    def test_minutes_without_a_trade_hide_nothing(self):
        rule = breakout.Breakout(self.path)
        self.at(rule, CLOSE[DAYS[1]]+1000)
        full, start = self.fetch, OPEN[DAYS[2]]

        def thin(name, interval, period=None, extended=False):
            data = full(name, interval, period, extended)
            if interval == "1m":                                            # as for LABU: minutes 1, 2 and the last one have no price
                quote = data["indicators"]["quote"][0]
                for i, t in enumerate(data["timestamp"]):
                    if (t-start)//60 in (1, 2, 389):
                        for k in quote:
                            quote[k][i] = None
            return data
        with patch.object(market, "fetch", thin):
            for second in range(20, 180, 20):
                self.at(rule, start+second)
                row = rule.view(start+second)["rows"][0]
                self.assertEqual((row["state"], row["live"]["price"]), ("waiting", 40))
            self.at(rule, CLOSE[DAYS[2]]+61)
            self.assertFalse(rule.items["LABU"][DAYS[2]].get("over"))       # the last minute may still come
            self.at(rule, CLOSE[DAYS[2]]+601)
            self.assertTrue(rule.items["LABU"][DAYS[2]]["over"])

    def test_confirmations_use_the_next_open_and_do_not_create_a_holding(self):
        rule = breakout.Breakout(self.path)
        self.at(rule, CLOSE[DAYS[1]]+1000)
        self.path_of["SOXL"][DAYS[2]] = {0: 40, 3: 39, 9: 40.4, 15: 41}
        start = OPEN[DAYS[2]]
        self.at(rule, start+599)
        self.assertFalse(rule.items["SOXL"][DAYS[2]].get("trials"))
        self.at(rule, start+610)
        self.at(rule, start+960)
        saved = rule.items["SOXL"][DAYS[2]]
        self.assertEqual(saved["trials"]["reclaim"]["time"], start+600)
        self.assertEqual(saved["trials"]["range15"]["paid"], 40.41)
        self.assertNotIn("hit", saved)
        self.at(rule, CLOSE[DAYS[2]]+61)
        again = breakout.Breakout(self.path)
        self.at(again, OPEN[DAYS[3]]+60)
        view = again.view(OPEN[DAYS[3]]+60)
        self.assertIsNone(view["rows"][0]["held"])
        self.assertEqual(view["record"]["trades"], 0)
        self.assertEqual(view["study"]["SOXL"]["range15"]["count"], 1)
        self.assertEqual(view["study"]["SOXL"]["reclaim"]["won"], 1)
        self.assertEqual(view["study"]["SOXL"]["hold5"]["count"], 0)

    def test_a_service_that_was_off_catches_up(self):
        rule = breakout.Breakout(self.path)
        self.at(rule, CLOSE[DAYS[1]]+1000)
        rule = breakout.Breakout(self.path)
        self.at(rule, OPEN[DAYS[3]]+300)
        item = rule.items["SOXL"][DAYS[2]]
        self.assertEqual((item["paid"], item["sold"], item["over"]), (41.5, 43, True))
        self.assertIn(("SOXL", "1m", "5d"), self.calls)
        late = breakout.Breakout(self.path.with_name("late"))               # first started in the middle of the session
        self.at(late, OPEN[DAYS[2]]+3600)
        view = late.view(OPEN[DAYS[2]]+3600)
        self.assertEqual((view["rows"][0]["state"], view["rows"][0]["late"]), ("hit", True))
        self.at(late, OPEN[DAYS[3]]+20)
        self.assertEqual(late.view(OPEN[DAYS[3]]+20)["record"]["trades"], 0)       # not planned in time, so not in the record

    def test_minutes_that_never_come_do_not_ask_for_ever(self):
        rule = breakout.Breakout(self.path)
        self.at(rule, CLOSE[DAYS[1]]+1000)
        self.path_of = {"SOXL": {}, "LABU": {}}
        for f in breakout.FUNDS:
            self.now = CLOSE[DAYS[2]]+5*86400
            rule.follow(f, self.now)
        self.assertTrue(all(rule.items[f][DAYS[2]]["over"] for f in breakout.FUNDS))

    def test_a_damaged_file_is_kept(self):
        self.path.write_text("{", encoding="utf-8")
        with self.assertLogs(level="ERROR"):
            rule = breakout.Breakout(self.path)
        self.at(rule, CLOSE[DAYS[1]]+1000)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{")
        self.assertIn("不再保存", rule.view(CLOSE[DAYS[1]]+1000)["warning"])


class StudyTests(unittest.TestCase):
    ROWS = [("2020-01-02", 10, 11, 9, 10, 1.), ("2020-01-03", 10, 10, 8, 9, 1.), ("2020-01-06", 9, 10.5, 9, 10, 1.), ("2020-01-07", 11, 12, 11, 12, .5),
            ("2020-01-08", 12, 12.4, 12, 12.3, .5), ("2020-01-09", 13, 13, 12, 12, .5)]

    def test_trades_worked_out_by_hand(self):
        self.assertEqual(study.trades(self.ROWS, 0), [("2020-01-06", "2020-01-07", 11*.5/10-1)])       # 9+0.5*2, half of the price was paid out on the way
        self.assertEqual([t[:2] for t in study.trades(self.ROWS, 0, fell=False)], [("2020-01-07", "2020-01-08")])
        self.assertEqual(len(study.trades(self.ROWS, 0, fell=None)), 2)
        (_, _, tripled), = study.trades(self.ROWS, .001, times=3)
        self.assertAlmostEqual(tripled, 3*(11*.5/10-1)-.001)
        self.assertEqual(study.trades(self.ROWS, 0, first="2020-01-07"), [])

    def test_signs_known_at_the_opening(self):
        # closes 100, 95, 90, then an opening 4% lower that recovers by half of the last range and is sold a day later
        rows = [("2020-01-02", 100, 101, 99, 100, 1.), ("2020-01-03", 99, 100, 94, 95, 1.), ("2020-01-06", 95, 95, 89, 90, 1.), ("2020-01-07", 86.4, 92, 86, 91, 1.),
                ("2020-01-08", 93, 94, 90, 90.5, 1.), ("2020-01-09", 91, 95, 90, 94, 1.), ("2020-01-10", 95, 96, 94, 95, 1.)]
        found = study.signs(rows, 0)
        self.assertEqual([t[0] for t in found["both"]], ["2020-01-07"])
        self.assertAlmostEqual(found["both"][0][2], 93/89.4-1)
        self.assertEqual([t[0] for t in found["neither"]], ["2020-01-09"])
        self.assertEqual({k: len(v) for k, v in found.items()}, {"two lower closes or more": 1, "opens 3% lower": 1, "both": 1, "one lower close": 1, "does not": 1, "neither": 1})

    def test_nights_in_the_account(self):
        days, d = [], date(2025, 1, 2)
        while len(days) < 260:
            if not today.shut(d):
                days.append(str(d))
            d += timedelta(1)
        flat = {d: (100., 100.) for d in days}
        dips, args = dict(QQQ=(flat, flat), SMH=(flat, flat)), dict(fee=0., first=days[0])
        curve, _ = classic_study.account({}, {}, dips, flat, flat, .5, False, nights={days[5]: [.1], days[8]: [.2, -.1]}, **args)
        values = dict(curve)
        s = breakout.SHARE
        self.assertEqual((values[days[5]], round(values[days[6]], 9)), (1., round(1+.1*s, 9)))          # paid out at the next opening
        self.assertAlmostEqual(values[days[-1]], (1+.1*s)*(1+.1*s))
        rising = {d: (100+i, 100+i) for i, d in enumerate(days)}
        plain, _ = classic_study.account({}, {}, dips, rising, rising, .5, False, **args)
        moved, _ = classic_study.account({}, {}, dips, rising, rising, .5, False, nights={days[-2]: [0., 0.]}, **args)
        gain = lambda c: c[-1][1]/c[-3][1]-1
        self.assertLess(gain(moved), gain(plain))                                                         # that money was not in QQQ for a day
        self.assertGreater(gain(moved), 0)


if __name__ == "__main__":
    unittest.main()
