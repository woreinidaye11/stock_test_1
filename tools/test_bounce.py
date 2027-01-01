"""The dip rule, its replay and what the page gets. Made-up closes, no network access."""
import tempfile
import http.client
import json
import math
import random
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import bounce
import bounce_study as study
import market
import screener


DAYS = [str(date(2025, 1, 1)+timedelta(n)) for n in range(400)]
FLAT = [100+(i % 2)*.1 for i in range(40)]


class RuleTests(unittest.TestCase):
    def test_rsi(self):
        self.assertEqual(bounce.rsi([1, 1, 1]), [50, 50, 50])
        self.assertEqual([round(x) for x in bounce.rsi([10, 11, 12, 11, 10, 9])], [50, 100, 100, 43, 20, 10])

    def test_a_trade_from_the_fall_to_the_recovery(self):
        closes = [*FLAT, 97, 94, 91, 92, 93, 97, 98]
        steps = bounce.follow(closes)[len(FLAT):]
        # Bought at the open after 97, held until a close above the average of five, sold at the open after that.
        self.assertEqual(steps, [("buy", 0), ("hold", 1), ("hold", 2), ("hold", 3), ("hold", 4), ("sell", 5), ("wait", 0)])
        for i in range(30, len(closes)):
            action, held = bounce.follow(closes)[i]
            self.assertEqual(bounce.decide(closes[:i+1], held), action)

    def test_a_trade_ends_after_ten_sessions(self):
        closes = [*FLAT, *(97-k*.9 for k in range(14))]
        steps = bounce.follow(closes)[len(FLAT):]
        self.assertEqual([a for a, _ in steps], ["buy", *["hold"]*9, "sell", "buy", "hold", "hold"])

    def test_the_levels_on_the_page_are_the_rule(self):
        level = bounce.threshold(FLAT)
        self.assertEqual([bounce.decide([*FLAT, x], 0) for x in (level-.01, level+.01)], ["buy", "wait"])
        closes = [*FLAT, 97, 94, 91]
        shown = bounce.state(DAYS[:len(closes)], closes)
        self.assertEqual((shown["action"], shown["held"], shown["bought"]), ("hold", 2, DAYS[len(FLAT)+1]))
        self.assertEqual([bounce.decide([*closes, x], 3) for x in (shown["sellAbove"]-.02, shown["sellAbove"]+.02)], ["hold", "sell"])
        waiting = bounce.state(DAYS[:len(FLAT)], FLAT)
        self.assertEqual((waiting["action"], waiting["buyAt"], waiting["day"]), ("wait", round(level, 2), DAYS[len(FLAT)-1]))
        self.assertAlmostEqual(waiting["fall"], 100*(level/FLAT[-1]-1), places=1)

    def test_a_small_fall_brings_the_next_level_nearer(self):
        closes = [100+i*.3+(i % 3) for i in range(40)]
        shown = bounce.state(DAYS[:40], closes)
        self.assertEqual([x["down"] for x in shown["ahead"]], [1, 2])
        for x in shown["ahead"]:
            after = [*closes, x["close"]]
            self.assertEqual(x["close"], round(closes[-1]*(1-x["down"]/100), 2))
            self.assertEqual([bounce.decide([*after, y], 0) for y in (x["buyAt"], round(x["buyAt"]+.01, 2))], ["buy", "wait"])
            self.assertGreater(x["fall"], shown["fall"])
        self.assertEqual([x["down"] for x in bounce.ahead([*closes, bounce.threshold(closes)+.5])], [])     # one percent less is a purchase already

    def test_a_sale_is_mentioned_for_ten_sessions(self):
        closes = [*FLAT, 97, 94, 91, 92, 93, 97, 98]
        k = len(closes)-1                               # the open at which the rule sold
        self.assertEqual(bounce.state(DAYS[:k+1], closes)["sold"], DAYS[k])
        self.assertNotIn("sold", bounce.state(DAYS[:k], closes[:k]))        # the evening before: the page says sell
        again = [*closes, bounce.threshold(closes)-1]   # the next fall comes before the owner has looked
        self.assertEqual([bounce.state(DAYS[:k+2], again).get(x) for x in ("action", "sold")], ["buy", DAYS[k]])
        self.assertNotIn("sold", bounce.state(DAYS[:k+3], [*again, again[-1]-1]))        # held again
        quiet = [*closes, *(98+(i % 2)*.01 for i in range(12))]
        shown = [bounce.state(DAYS[:n], quiet[:n]) for n in range(k+1, len(quiet)+1)]
        self.assertEqual([s.get("sold") for s in shown if s["action"] == "wait"], [DAYS[k]]*10+[None]*(sum(s["action"] == "wait" for s in shown)-10))

    def test_idle_money_follows_the_long_average(self):
        closes = [100.]*199
        self.assertEqual(bounce.rising(closes), [False]*199)
        self.assertEqual(bounce.rising([*closes, 101, 99])[-2:], [True, False])
        shown = bounce.idle(DAYS[:201], [*closes, 101, 99])
        self.assertEqual((shown["hold"], shown["before"], shown["average"]), (False, True, 100))
        self.assertIsNone(bounce.idle(DAYS[:5], [1.]*5)["average"])

    def test_cent_threshold_requires_both_conditions_or_no_price(self):
        for closes in (FLAT, [100.]*40, [100., 101., 100.]*16):
            level = bounce.threshold(closes)
            self.assertEqual(bounce.decide(closes+[level], 0), "buy")
            self.assertEqual(bounce.decide(closes+[round(level+.01, 2)], 0), "wait")
        huge_gain = [100.]*40+[190.]
        self.assertIsNone(bounce.threshold(huge_gain))
        self.assertNotIn("buyAt", bounce.state(DAYS[:len(huge_gain)], huge_gain))


class ShortTests(unittest.TestCase):
    """The inverse fund after a jump in a weak market."""
    FALL = [300-i*.5 for i in range(230)]           # far under its 200-day average
    DAYS = [str(i) for i in range(400)]

    def read(self, closes):
        return bounce.short(self.DAYS[:len(closes)], closes)

    def test_a_jump_buys_and_a_close_under_the_average_sells(self):
        jump = [*self.FALL, 187, 188.5, 194]
        self.assertEqual([self.read(jump[:n])["action"] for n in (231, 232, 233)], ["wait", "wait", "buy"])
        bought = self.read(jump)
        self.assertEqual((bought["fund"], bought["held"], bought["sellBelow"]), ("SQQQ", 0, round(sum(jump[-4:])/4, 2)))
        kept = self.read([*jump, 195])
        self.assertEqual((kept["action"], kept["held"]), ("hold", 1))
        self.assertEqual(self.read([*jump, 195, 180])["action"], "sell")
        self.assertEqual(self.read([*jump, 195, 180, 179])["action"], "wait")
        steady = [*jump, *(195+i*.2 for i in range(bounce.MOST))]
        self.assertEqual((self.read(steady)["action"], self.read(steady[:-1])["action"]), ("sell", "hold"))

    def test_the_level_is_the_first_close_that_buys(self):
        closes = [*self.FALL, 187, 188.5]
        level = self.read(closes)["buyAt"]
        self.assertEqual([self.read([*closes, x])["action"] for x in (level, level-.02)], ["buy", "wait"])
        self.assertGreater(self.read(closes)["rise"], 0)

    def test_nothing_in_a_strong_market(self):
        rise = [100+i*.5+(i % 2) for i in range(230)]
        for closes in (rise, [*rise, 240, 250]):
            view = self.read(closes)
            self.assertEqual((view["action"], view["weak"], "buyAt" in view), ("wait", False, False))
        near = [*self.FALL[:225], *(self.FALL[224]+i for i in range(1, 4))]
        self.assertNotIn("buyAt", self.read([*near, 150]))         # what it would take ends the weak market


class ReplayTests(unittest.TestCase):
    def test_soxs_regular_open_uses_last_close_and_only_observed_exit_days(self):
        prices = {"a": (99, 100), "b": (107, 110), "c": (121, 100), "d": (108, 109)}
        traded = {day: prices[day] for day in "abd"}
        sample = study.gaps(prices, traded, .07, .10, after=(0, 1, 2))
        self.assertEqual(sample["close_1"]["trades"], 2)
        self.assertEqual(sample["close_2"]["trades"], 0)
        self.assertEqual(sample["close_3"]["mean"], round(109/107*(1-study.FEE)**2-1, 4))
        self.assertEqual(study.gaps(prices, prices, .07, .10)["close_1"]["trades"], 2)

    def test_quotes_for_signal_and_total_return_are_distinct(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"SMH.json"
            path.write_text(json.dumps([["2026-12-18", 98, 99, 99, 100]]))
            self.assertEqual(study.load(path.parent, "SMH", signal=True)["2026-12-18"], (99,100))
            self.assertEqual(study.load(path.parent, "SMH")["2026-12-18"], (98,99))
            path.write_text(json.dumps([["2026-12-18", 98, 99]]))
            with self.assertRaisesRegex(ValueError, "fetch"):
                study.load(path.parent, "SMH", signal=True)

    def test_unfinished_quarter_has_no_vote(self):
        curve = [("2024-12-31", .5), ("2025-12-31", 1), ("2026-03-31", 1.2), ("2026-04-02", .7)]
        shown = study.describe(curve)
        self.assertEqual((shown["quarters"], shown["worst"], shown["running"]), (2, .2, {"2026Q2": round(.7/1.2-1, 4)}))
        self.assertEqual((shown["by_year"], shown["year_mean"], shown["deepest_fall"]), ({"2025": 1}, 1, round(.7/1.2-1, 4)))
        self.assertEqual((study.describe(curve[:-1])["quarters"], study.describe(curve[:-1])["running"]), (2, {}))
        self.assertIsNone(study.describe(curve[1:])["year_mean"])

    def test_the_first_quarter_starts_from_the_close_before_it(self):
        self.assertEqual(study.quarter(study.SINCE), "2010Q1")
        self.assertEqual(study.quarter(str(study.today.after(date.fromisoformat(study.SINCE)))), "2010Q2")

    def test_a_missing_day_stops_the_study(self):
        full = {d: (1, 1) for d in DAYS[:9]}
        study.whole(dict(QQQ=full, SOXL={d: full[d] for d in DAYS[3:9]}))            # a younger fund is no problem
        for lost in (DAYS[5], DAYS[8]):
            with self.assertRaisesRegex(ValueError, "SOXL.*"+lost):
                study.whole(dict(QQQ=full, SOXL={d: x for d, x in full.items() if d != lost}))

    def test_other_purchases_keep_the_sale(self):
        rng = random.Random(3)
        for _ in range(20):
            closes = [100.]
            for _ in range(200):
                closes.append(closes[-1]*(1+rng.gauss(0, .02)))
            self.assertEqual(study.buying()(closes), bounce.follow(closes))
            for follow, low in ((study.buying(101), 101), (study.buying(every=True), None)):
                steps = follow(closes)
                for i in range(30, len(closes)):
                    average = sum(closes[i-4:i+1])/5
                    step, held = steps[i]
                    self.assertEqual(step, ("sell" if closes[i] > average or held >= 10 else "hold") if held else "buy" if low is None or closes[i] <= average else "wait")

    def test_both_orders_split_available_proceeds_after_a_gap_and_fees(self):
        closes = [*FLAT, 97, 94]
        plain, first = self.pair(closes)
        last = DAYS[len(closes)-1]
        first[last] = (100, 120)
        other = dict(first, **{last: (100, 90)})
        idle = {d: (100, 100) for d in plain}
        idle[last] = (80, 90)
        def run(a, b):
            return study.account(dict(A=(plain,a), B=(plain,b)), first="2025", idle=idle, trend=False, fee=.01)[-1][1]
        self.assertAlmostEqual(run(first, other), .99*.8*.99*.99*1.05)
        self.assertAlmostEqual(run(first, other), run(other, first))

    def pair(self, closes, factor=3):
        """Plain and tripled fund whose opens equal the close before."""
        plain, fund, value = {}, {}, 100.
        for i, c in enumerate(closes):
            before = closes[i-1] if i else c
            opening, value = value, value*(1+factor*(c/before-1))
            plain[DAYS[i]], fund[DAYS[i]] = (before, c), (opening, value)
        return plain, fund

    def test_trades_and_account_use_the_next_open(self):
        closes = [*FLAT, 97, 94, 91, 92, 93, 97, 98]
        plain, fund = self.pair(closes)
        (bought, sold, result), = study.trades(plain, fund, first="2025", fee=0)
        k = len(FLAT)
        self.assertEqual((bought, sold), (DAYS[k+1], DAYS[k+6]))
        self.assertAlmostEqual(result, fund[DAYS[k+5]][1]/fund[DAYS[k]][1]-1)          # every open is the close before
        curve = study.account(dict(A=(plain, fund)), first="2025", fee=0)
        self.assertAlmostEqual(curve[-1][1], 1+.5*result)
        costly = study.account(dict(A=(plain, fund)), first="2025", fee=.01)[-1][1]
        self.assertAlmostEqual(costly, 1-.5+.5*.99*(1+result)*.99)

    def test_a_stop_and_a_trend_filter_leave_the_rest_of_the_signal_alone(self):
        closes = [*FLAT, 97, 94, 91, 92, 93, 97, 98]
        plain, fund = self.pair(closes)
        k, pairs = len(FLAT), dict(A=(plain, fund))
        value = lambda i: fund[DAYS[i]][1]/fund[DAYS[k]][1]          # bought at the open after the fall to 97
        self.assertLess(value(k+1), .92)
        stopped = study.account(pairs, first="2025", fee=0, stop=.08)
        self.assertAlmostEqual(stopped[-1][1], .5+.5*value(k+1))        # out at the next open, and not in again
        self.assertEqual(study.account(pairs, first="2025", fee=0, stop=.5), study.account(pairs, first="2025", fee=0))
        self.assertEqual(study.account(pairs, first="2025", fee=0, above=True)[-1][1], 1)      # no 200-day average yet

    def test_any_day_uses_the_exit_of_the_rule(self):
        closes = [*FLAT, 97, 94, 91, 92, 93, 97, 98]
        plain, fund = self.pair(closes)
        k, results = len(FLAT), study.any_day(plain, fund, first=DAYS[31], fee=0)
        rule, = study.trades(plain, fund, first="2025", fee=0)
        self.assertAlmostEqual(results[k-30], rule[2])                      # bought on the evening of the fall
        # The day before the fall it is held through it, and a purchase at the last evening has no exit yet.
        self.assertAlmostEqual(results[k-1-30], fund[DAYS[k+5]][1]/fund[DAYS[k-1]][1]-1)
        self.assertEqual(len(results), len(closes)-2-30)

    def test_starts_on_any_day(self):
        curve = [(d, v) for d, v in zip(DAYS, [100, 79, 120, 90, 110])]
        self.assertEqual(study.starts(curve, 2), dict(starts=3, lost=.333, down_10=0, down_20=0, median=round(90/79-1, 4), worst=round(110/120-1, 4), best=.2,
                                                     seen_down_10=.667, seen_down_20=.667, seen_doubled=0))

    def test_an_account_against_another(self):
        days = [f"{y}-{m}" for y in range(2015, 2025) for m in ("03-31", "06-30", "09-30", "12-31")]
        one, two = ([(d, x**i) for i, d in enumerate(days)] for x in (1.05, 1.02))
        self.assertEqual(study.ahead(one, two, draws=40), dict(mean=.03, low=.03, high=.03, better=39, quarters=39))
        mixed = study.ahead([(d, v*(1.2 if i % 2 else 1)) for i, (d, v) in enumerate(two)], two, block=3)
        self.assertLess(mixed["low"], mixed["mean"])
        self.assertGreater(mixed["high"], mixed["mean"])

    def test_nights_are_from_the_close_to_the_next_open(self):
        fund = {d: (110., 100.) for d in DAYS if d >= "2025-09-15"}
        days = len(fund)-1
        with patch.object(study, "SINCE", "2025"):
            result = study.nights(dict(fund, **{max(fund): (90., 100.)}), 0)
        self.assertEqual((result["trades"], result["won"], result["worst"]), (days, round((days-1)/days, 3), -.1))

    def test_idle_money_waits_in_the_plain_fund(self):
        closes = [*(100+i*.05 for i in range(210)), 106, 103, 100, 101, 103, 107, 108, 109]
        plain, fund = self.pair(closes)
        with_idle = study.account(dict(A=(plain, fund)), first=DAYS[205], fee=0, idle=plain)
        k = 211                                         # the evening of the signal: bought at the open of k+1
        self.assertEqual(bounce.follow(closes)[k-1][0], "buy")
        before = with_idle[k-1-205][1]
        self.assertAlmostEqual(before, closes[k-1]/closes[205])
        after = with_idle[k-205][1]
        self.assertAlmostEqual(after, before*(.5*fund[DAYS[k]][1]/fund[DAYS[k]][0]+.5*plain[DAYS[k]][1]/plain[DAYS[k]][0]))
        plain, fund = self.pair([*[120.]*200, *FLAT])           # below the average and quiet again: cash
        self.assertEqual(study.account(dict(A=(plain, fund)), first=DAYS[215], fee=0, idle=plain)[-1][1], 1)

    def test_day_trades_on_top_wait_while_a_fund_is_held(self):
        closes = [*FLAT, 97, 94, 91, 92, 93, 97, 98]
        plain, fund = self.pair(closes)
        k, pairs = len(FLAT), dict(A=(plain, fund))
        value = lambda extra, **kw: study.account(pairs, first="2025", fee=0, extra=extra, **kw)[-1][1]
        self.assertAlmostEqual(value({DAYS[5]: .02}), 1.02*value(None))
        self.assertEqual(value({DAYS[k+3]: .5}), value(None))                   # the fund uses the money on that day
        plain, fund = self.pair([100+i*.05 for i in range(230)])                # money in the plain fund: borrowed on top
        args = dict(first=DAYS[210], fee=0, idle=plain)
        alone, both = (study.account(dict(A=(plain, fund)), extra=x, **args) for x in (None, {DAYS[215]: -.01}))
        self.assertAlmostEqual(both[5][1], alone[5][1]-.01*alone[4][1])
        self.assertLess(both[-1][1], alone[-1][1])

    def test_modelled_funds_cost_money(self):
        plain = {d: (100., 100.) for d in DAYS[:253]}
        fund = study.modelled(plain, {DAYS[0]: (0, 5.)})
        self.assertAlmostEqual(fund[DAYS[252]][1], 100*(1-(.0095+2*.054)/252)**252)


class PageTests(unittest.TestCase):
    def test_only_confirmed_closes_count_and_old_results_stay_dated(self):
        clock = market.market_clock(1798146000+6*3600)           # after the close of 24 December
        day = clock["day"]
        closes = dict(QQQ=[*FLAT, 97], SMH=[*FLAT, 101])
        with tempfile.TemporaryDirectory() as folder, patch("time.sleep"):
            screen = screener.Screener(Path(folder)/"screen.json")
            closes.update(TQQQ=[*FLAT, 55.5], SOXL=[*FLAT, 41], SQQQ=[*FLAT, 17], SOXS=[*FLAT, 19])

            def daily(name, asked, saved, stamp=clock["close"]):
                values, days = closes[name], sorted({str(date.fromisoformat(day)-timedelta(n)) for n in range(len(closes[name]))})
                return {d: (d, c, c, c, c, 1) for d, c in zip(days, values)}, stamp
            with patch.object(screen, "daily", side_effect=daily):
                shown = screen.dips(clock, None)
            self.assertEqual([(r["index"], r["fund"], r["action"], r["day"]) for r in shown["rows"]], [("QQQ", "TQQQ", "buy", day), ("SMH", "SOXL", "wait", day)])
            self.assertEqual((shown["idle"]["day"], shown["idle"]["hold"]), (day, False))
            self.assertEqual([r["price"] for r in shown["rows"]], [55.5, 41])       # the page says the level in the price of the 3x fund
            with patch.object(screen, "daily", side_effect=lambda *a: daily(*a, stamp=clock["close"]-60)):
                early = screen.dips(clock, None)                    # the closing price is not in yet
            self.assertEqual([r["action"] for r in early["rows"]], ["wait", "wait"])
            self.assertEqual([r["price"] for r in early["rows"]], [FLAT[-1]]*2)     # of the same day as the level, not the newest
            self.assertLess(early["rows"][0]["day"], day)
            with patch.object(screen, "daily", side_effect=market.FeedError("offline")), self.assertLogs(level="WARNING"):
                self.assertEqual([r["fund"] for r in shown["inverses"]], ["SQQQ", "SOXS"])
                self.assertEqual(screen.dips(clock, shown), shown)
                self.assertEqual(screen.dips(clock, None), dict(rows=[], idle=None, short=None, inverses=[]))

    def feed(self, closes, stamp=None, day="2026-12-24", drop=()):
        """Daily bars ending with 24 December on real sessions. closes: symbol -> values, drop: (symbol, day) that came back empty."""
        days = [day]
        while len(days) < 60:
            days.insert(0, screener.strategy.previous(days[0]))

        def daily(name, asked, saved):
            values = closes.get(name, FLAT)
            if isinstance(values, Exception):
                raise values
            bars = {d: (d, c, c, c, c, 1) for d, c in zip(days[-len(values):], values) if (name, d) not in drop}
            self.screen.history[name] = (asked, bars, 0, stamp)
            return bars, stamp
        return days, daily

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"screen.json"
        self.screen = screener.Screener(self.path)
        self.clock = market.market_clock(1798146000+6*3600)              # after the close of 24 December
        self.calm = dict(QQQ=FLAT, SMH=FLAT)

    def test_a_session_that_came_back_empty_stops_the_rule(self):
        days, daily = self.feed(self.calm, self.clock["close"], drop=[("SMH", "2026-12-22")])
        with patch("time.sleep"), patch.object(self.screen, "daily", side_effect=daily), self.assertLogs(level="WARNING") as said:
            shown = self.screen.dips(self.clock, None)
        self.assertEqual([r["index"] for r in shown["rows"]], ["QQQ"])
        self.assertIn("SMH: no bar for 2026-12-22", said.output[0])
        self.assertEqual(list(self.screen.history), ["QQQ", "TQQQ", "SQQQ"])        # the next try reads the whole year again
        # Both lack the same day and no stock has been read, as after a restart. The calendar knows better.
        for lost in ("2026-12-22", "2026-12-23", "2026-12-10"):
            days, daily = self.feed(self.calm, self.clock["close"], drop=[(n, lost) for n in self.calm])
            with patch("time.sleep"), patch.object(self.screen, "daily", side_effect=daily), self.assertLogs(level="WARNING"):
                self.assertEqual(self.screen.dips(self.clock, None)["rows"], [])
        # A closure nobody could plan for: the stocks lack it too. Right after it the rule still waits.
        for lost, found in (("2026-12-10", 2), ("2026-12-23", 0)):
            days, daily = self.feed(self.calm, self.clock["close"], drop=[(n, lost) for n in self.calm])
            for n in range(20):
                self.screen.history[f"S{n}"] = (self.clock["day"], {d: None for d in days if d != lost}, 0, 0)
            with patch("time.sleep"), patch.object(self.screen, "daily", side_effect=daily):
                self.assertEqual(len(self.screen.dips(self.clock, None)["rows"]), found)

    def test_the_rule_does_not_need_the_price_of_the_3x_fund(self):
        _, daily = self.feed(dict(self.calm, SOXL=market.FeedError("offline")), self.clock["close"])
        with patch("time.sleep"), patch.object(self.screen, "daily", side_effect=daily), self.assertLogs(level="WARNING"):
            shown = self.screen.dips(self.clock, None)
        self.assertEqual([(r["action"], r["price"]) for r in shown["rows"]], [("wait", FLAT[-1]), ("wait", None)])
        # A result saved by an older version has no price: it is read again soon instead of after the next session.
        for rows, again in ((shown["rows"], math.inf), ([{k: v for k, v in r.items() if k != "price"} for r in shown["rows"]], 0)):
            self.path.write_text(json.dumps(dict(day=self.clock["day"], strategy=dict(strongest=[], incomplete=0), bounce=dict(shown, rows=rows))), encoding="utf-8")
            with patch("time.time", return_value=self.clock["close"]+6*3600):
                self.assertEqual(screener.Screener(self.path).again, again)

    def test_a_newer_result_is_never_replaced_by_an_older_one(self):
        _, daily = self.feed(self.calm, self.clock["close"])
        with patch("time.sleep"), patch.object(self.screen, "daily", side_effect=daily):
            good = self.screen.dips(self.clock, None)
        _, daily = self.feed(dict(QQQ=[*FLAT, 90], SMH=[*FLAT, 90]), self.clock["close"]-60)         # the closing price is missing again
        with patch("time.sleep"), patch.object(self.screen, "daily", side_effect=daily):
            self.assertEqual(self.screen.dips(self.clock, good), good)

    def test_the_two_funds_and_the_list_do_not_hold_each_other_up(self):
        broken = http.client.IncompleteRead(b"")
        _, daily = self.feed(dict(QQQ=FLAT, SMH=broken), self.clock["close"])
        now = self.clock["close"]+6*3600
        with patch("time.sleep"), patch("time.time", return_value=now), patch.object(self.screen, "daily", side_effect=daily), \
                patch.object(self.screen, "scan", side_effect=market.FeedError("list offline")), self.assertLogs(level="WARNING"):
            with self.assertRaises(market.FeedError):
                self.screen.batch()
        self.assertEqual([r["index"] for r in self.screen.snapshot()["bounce"]["rows"]], ["QQQ"])
        self.assertEqual(self.screen.again, now+900)                    # tried again without the list
        _, daily = self.feed(self.calm, self.clock["close"])
        with patch("time.sleep"), patch("time.time", return_value=now), patch.object(self.screen, "daily", side_effect=daily):
            self.screen.latest = dict(day=self.clock["day"], strategy=dict(strongest=[], incomplete=0))
            self.screen.renew()
            self.assertEqual((self.screen.again, len(self.screen.latest["bounce"]["rows"])), (math.inf, 2))
            self.assertEqual(screener.Screener(self.path).again, math.inf)          # after a restart nothing is asked again
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            saved["bounce"]["rows"].pop()
            self.path.write_text(json.dumps(saved), encoding="utf-8")
            self.assertEqual(screener.Screener(self.path).again, 0)                 # unless one of them is missing

    def test_answers_that_make_no_sense_count_as_a_failed_download(self):
        for body in (b'{"chart": null}', b'{"chart": {"result": []}}'):
            reply = Mock(read=Mock(return_value=body))
            reply.__enter__ = Mock(return_value=reply)
            reply.__exit__ = Mock(return_value=False)
            with patch("urllib.request.urlopen", return_value=reply), self.assertRaises(market.FeedError):
                market.fetch("QQQ", "1d")
        with patch("urllib.request.urlopen", side_effect=http.client.IncompleteRead(b"")), self.assertRaises(market.FeedError):
            market.fetch("QQQ", "1d")


if __name__ == "__main__":
    unittest.main()
