"""The round's rules, the saved plan and its page data. No network access."""
import http.client
import json
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

import market
import plan
import screener
import server
import sprint
import strategy
import today


def at(text):
    return int(datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp())


BEFORE, EVENING, NIGHT, DURING, AFTER = (at(t) for t in ("2026-12-23T22:00", "2026-12-24T19:00", "2026-12-28T03:00", "2026-12-28T16:00", "2026-12-28T22:00"))
MUU = dict(multiple=2., inverse=False, stock="MU")


class Quotes(dict):
    """Symbol -> quote. Bars are (day, low, close, EMA10)."""
    def put(self, symbol, *bars, price=None, final=True, late=False, leveraged=None):
        last = bars[-1]
        self[symbol] = dict(price=price or last[2], regular=last[2], day=last[0], final=final, late=late,
                            leveraged=leveraged, range=None, bars=list(bars))
        return self


def signals(*names, count=3, target="2026-12-28", state="next", incomplete=0, strongest=()):
    return dict(plan=dict(target=target, count=count, minimum=3, candidates={n: dict(high=100., low=95., state=state) for n in names}),
                review=None, incomplete=incomplete, strongest=[dict(symbol=n, close=100., gain=50) for n in strongest])


class RuleTests(unittest.TestCase):
    def test_states_and_their_priority(self):
        for equity, session, rounds, first, expected in (
                (10000, 1, 1, None, "open"), (9001, 63, 4, None, "open"), (9000, 1, 1, None, "pause"),
                (20000, 64, 9, None, "goal"), (9500, 64, 1, None, "over"), (7000, 1, 1, None, "quit"),
                (10000, 1, 5, None, "quit"), (10000, 1, 2, 14000, "open"), (9800, 1, 2, 14000, "quit")):
            self.assertEqual(sprint.state(10000, equity, session, rounds, first), expected, (equity, session, rounds, first))

    def test_the_strong_way_has_a_floor_and_no_pause(self):
        for equity, rounds, first, expected in ((20000, 1, None, "goal"), (8501, 1, None, "open"), (8500, 1, None, "floor"), (9000, 5, None, "quit"),
                                                (8600, 2, 13000, "open"), (8400, 2, 13000, "floor"), (9900, 3, 13400, "quit")):
            self.assertEqual(sprint.state(10000, equity, 1, rounds, first, "strong"), expected, (equity, rounds, first))

    def test_orders_never_exceed_the_cap_and_say_why_others_are_left_out(self):
        names = [("A", 100., 95.), ("B", 40., 38.), ("C", 10., 9.)]
        orders, skipped = sprint.tickets(10000, {}, names)
        self.assertEqual([(o["symbol"], o["shares"]) for o in orders], [("A", 97), ("B", 242)])
        self.assertLessEqual(sum(o["shares"]*o["limit"] for o in orders), 20000)
        self.assertAlmostEqual(orders[0]["loss"], 97*5)
        self.assertEqual(skipped, {"C": "full"})
        orders, skipped = sprint.tickets(10000, {"A": 15000}, names)      # a winner has used most of the room
        self.assertLessEqual(orders[0]["shares"]*orders[0]["limit"], 5000)
        self.assertEqual(skipped, {"A": "held", "C": "full"})
        self.assertEqual(sprint.tickets(10000, {"X": 18000}, names[:1]), ([], {"A": "room"}))
        self.assertEqual(sprint.tickets(50, {}, names[:1]), ([], {"A": "price"}))
        self.assertEqual(sprint.tickets(10000, {"X": 20000}, names[:1], free=0), ([], {"A": "full"}))
        self.assertTrue(all(o["cost"] <= 5000 for o in sprint.tickets(10000, {}, names, 1)[0]))

    def test_borrowing_starts_after_a_gain_and_only_once(self):
        self.assertEqual(sprint.lift(10000, 10999, 10999), 0)
        self.assertAlmostEqual(sprint.lift(10000, 11000, 11000), 1)
        self.assertEqual((sprint.lift(1, 1.0999, 1.0999), round(sprint.lift(1, 1.1, 1.1), 6)), (0, 1))      # the replay counts in units of one
        self.assertAlmostEqual(sprint.lift(10000, 11000, 8000), 1.75)          # only three of the four were bought
        self.assertAlmostEqual(sprint.lift(10000, 11000, 11000, 1.5), .5)
        self.assertEqual(sprint.lift(10000, 11000, 10600, 1.), 0)               # no borrowing at all
        self.assertEqual(sprint.lift(10000, 15000, 20000), 0)
        self.assertEqual(sprint.lift(10000, 11000, 0), 0)

    def test_exit_advice(self):
        bars = [("22", 90, 99, 95), ("23", 96, 101, 98), ("24", 97, 97.5, 98)]
        self.assertEqual(sprint.advice("23", 92, bars, True), "sell")
        self.assertEqual(sprint.advice("23", 92, bars, False), "hold")          # today's bar is not final yet
        self.assertEqual(sprint.advice("22", 96, bars, True), "stop")
        self.assertEqual(sprint.advice("22", 96, bars, False, 99, "28"), "hold")   # raised later: older lows do not count
        self.assertEqual(sprint.advice("24", 97.2, bars, True, 97.5), "sell")   # the low may predate the purchase
        self.assertEqual(sprint.advice("24", 97.5, bars, True, 97.5), "stop")
        self.assertEqual(sprint.advice("28", 90, bars, True), "hold")           # bought after the last bar

    def test_candidates_keep_the_signal_day_order(self):
        histories = {n: {"2026-12-24": (10., 9., True, gain)} for n, gain in (("LOW", 31.), ("TOP", 90.), ("MID", 50.))}
        names = strategy.window(histories, "2026-12-24", "2026-12-28", True)["candidates"]
        self.assertEqual(list(names), ["TOP", "MID", "LOW"])


class PlanTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"plan.json"
        self.plan = plan.Plan(self.path)
        self.quotes = Quotes()
        self.past = {}          # (symbol, day) -> high and low of a finished session

    def save(self, equity, *held, now=EVENING, **extra):
        body = dict(dict(equity=equity, positions=list(held), revision=(self.plan.data or {}).get("revision")), **extra)
        self.plan.update(body, self.quotes.get, market.market_clock(now), now)

    def view(self, info=None, now=EVENING):
        def outcome(symbol, day, trigger, floor):
            bar = self.past.get((symbol, day))
            return bar and strategy.outcome(*bar, trigger, floor, True)
        return self.plan.view(self.quotes.get, outcome, dict(MU="MUU").get, info, market.market_clock(now), now)

    def hold(self, **changes):
        return dict(dict(symbol="AAA", shares=100, entry=100, stop=95, day="2026-12-24", multiple=1), **changes)

    def names(self, view):
        return [o["symbol"] for o in view["orders"]]

    def asked(self, view):
        return [(o["symbol"], o["day"], o["state"]) for o in view["filled"]]

    def test_dates_skip_weekends_and_holidays(self):
        evening, during = market.market_clock(EVENING), market.market_clock(DURING)
        self.assertEqual((plan.upcoming(evening), plan.finished(evening)), ("2026-12-28", "2026-12-24"))
        self.assertEqual((plan.upcoming(during), plan.finished(during)), ("2026-12-28", "2026-12-24"))
        self.assertEqual(plan.sessions("2026-12-24", "2026-12-28"), ["2026-12-24", "2026-12-28"])
        self.assertEqual(plan.sessions("2026-12-28", "2026-12-24"), [])
        self.assertEqual(len(plan.sessions("2026-12-28", plan.last_session("2026-12-28"))), sprint.SESSIONS)

    def test_first_page_then_orders(self):
        self.assertEqual(self.view(signals("AAA"))["state"], "setup")
        self.save(10000)
        view = self.view(signals("AAA", "BBB", "CCC"))
        self.assertEqual((view["state"], view["began"], view["session"], view["listed"]), ("open", "2026-12-28", 1, True))
        self.assertEqual((self.names(view), view["skipped"]), (["AAA", "BBB"], {"CCC": "full"}))
        order = view["orders"][0]
        self.assertEqual((order["shares"], order["limit"], order["loss"], order["lossShare"]), (97, 103, 485, 4.8))
        self.assertEqual(order["fund"], dict(symbol=None, cost=4850, loss=10))
        self.assertEqual((view["goalAt"], view["lowAt"], view["quitAt"], view["change"]), (20000, 9000, 7000, 0))

    def test_no_list_before_the_scan_has_settled(self):
        self.save(10000)
        close = market.market_clock(EVENING)["close"]
        for info, now in ((signals("AAA", target="2026-12-24"), EVENING), (None, EVENING), (signals("AAA", incomplete=2), close+1800)):
            view = self.view(info, now)
            self.assertEqual((view["orders"], view["listed"]), ([], False))
        self.assertEqual(view["scan"]["incomplete"], 2)
        late = dict(signals("AAA", incomplete=2), read=close+1800)
        self.assertEqual(self.view(late, close+7200)["listed"], False)    # an old scan does not become complete by waiting
        view = self.view(signals("AAA", incomplete=2), close+3600)        # those two will not arrive any more
        self.assertEqual((self.names(view), view["scan"]["incomplete"]), (["AAA"], 0))
        self.save(10001)
        view = self.view(signals(count=2))
        self.assertEqual((view["orders"], view["listed"]), ([], True))

    def test_orders_are_fixed_before_the_open(self):
        self.save(10000)
        self.assertEqual(self.names(self.view(signals("AAA", "BBB", "CCC"))), ["AAA", "BBB"])
        view = self.view(signals("CCC", "BBB", "AAA", state="hit"), DURING)
        self.assertEqual([(o["symbol"], o["status"]) for o in view["orders"]], [("AAA", "hit"), ("BBB", "hit")])
        self.quotes.put("AAA", ("2026-12-24", 90, 99, 90), ("2026-12-28", 99, 101, 91), final=False)
        self.quotes.put("BBB", ("2026-12-24", 90, 99, 90), ("2026-12-28", 94, 96, 91), final=False)["BBB"]["range"] = (100.5, 94)
        self.save(10000, self.hold(day="2026-12-28", shares=97), now=DURING)
        view = self.view(signals("AAA", "BBB", "CCC", state="waiting"), DURING)
        self.assertEqual([(o["symbol"], o["status"]) for o in view["orders"]], [("AAA", "recorded"), ("BBB", "both")])

    def test_nothing_new_appears_during_a_session(self):
        self.save(10000, now=DURING)
        view = self.view(signals("AAA", state="waiting"), DURING)
        self.assertEqual((view["listed"], view["orders"], view["typed"], view["closing"], view["began"]), (False, [], True, 10000, "2026-12-29"))
        self.assertEqual(self.names(self.view(signals("AAA", target="2026-12-29"), AFTER)), ["AAA"])

    def test_every_order_has_to_be_answered(self):
        later = signals("DDD", target="2026-12-29")
        self.save(10000)
        self.view(signals("AAA", "BBB", "CCC"))
        self.past = {("AAA", "2026-12-28"): (101, 94), ("BBB", "2026-12-28"): (103, 99)}
        view = self.view(later, AFTER)
        self.assertEqual(self.asked(view), [("AAA", "2026-12-28", "both"), ("BBB", "2026-12-28", "hit")])
        self.assertEqual((view["pending"], view["listed"], view["orders"]), (True, False, []))
        self.quotes.put("AAA", ("2026-12-24", 98, 99, 98), ("2026-12-28", 98, 100, 98))
        self.save(10000, self.hold(day="2026-12-28", shares=97), now=AFTER)
        self.assertEqual(self.asked(self.view(later, AFTER)), [("BBB", "2026-12-28", "hit")])
        self.plan.dismiss(dict(answered=[dict(symbol="BBB", day="2026-12-24"), "x", {}]))         # another day's order
        self.assertTrue(self.view(later, AFTER)["pending"])
        self.plan.dismiss(dict(answered=[dict(symbol="BBB", day="2026-12-28")]))
        view = self.view(later, AFTER)
        self.assertEqual((view["pending"], view["filled"], self.names(view)), (False, [], ["DDD"]))
        self.assertEqual(plan.Plan(self.path).data, self.plan.data)

    def test_orders_that_never_triggered_need_no_answer(self):
        self.save(10000)
        self.view(signals("AAA", "BBB"))
        self.past = {("AAA", "2026-12-28"): (99.5, 94)}
        view = self.view(signals("DDD", target="2026-12-29"), AFTER)
        self.assertEqual((self.asked(view), view["orders"]), ([("BBB", "2026-12-28", "unknown")], []))
        self.past["BBB", "2026-12-28"] = 99, 98
        self.assertEqual(self.names(self.view(signals("DDD", target="2026-12-29"), AFTER)), ["DDD"])

    def test_orders_are_remembered_over_days_away(self):
        self.save(10000)
        self.view(signals("AAA"))
        self.past = {("AAA", "2026-12-28"): (101, 99)}
        away = at("2026-12-30T22:00")
        view = self.view(signals("BBB", target="2026-12-31"), away)
        self.assertEqual((self.asked(view), view["orders"]), ([("AAA", "2026-12-28", "hit")], []))
        self.save(9900, now=away, closed=True, answered=[dict(symbol="AAA", day="2026-12-28")])
        self.assertEqual(self.names(self.view(signals("BBB", target="2026-12-31"), away)), ["BBB"])
        self.assertTrue(self.plan.data["traded"])

    def test_an_earlier_list_of_the_same_evening_is_asked_too(self):
        self.save(10000)
        self.view(signals("AAA"))
        self.save(9000)
        self.assertEqual(self.view(signals("AAA"))["state"], "pause")
        self.past = {("AAA", "2026-12-28"): (101, 99)}
        self.assertEqual(self.asked(self.view(None, AFTER)), [("AAA", "2026-12-28", "hit")])

    def test_bought_and_sold_during_one_session(self):
        self.save(10000)
        self.view(signals("AAA"))
        self.save(10000, self.hold(day="2026-12-28", shares=97), now=DURING)
        self.save(9500, now=DURING+60)
        self.past = {("AAA", "2026-12-28"): (101, 94)}
        self.assertEqual(self.names(self.view(signals("BBB", target="2026-12-29"), AFTER)), ["BBB"])

    def test_a_due_sale_stays_due_until_it_is_recorded(self):
        first, second = ("2026-12-23", 98, 100, 97), ("2026-12-24", 96, 97, 98)
        self.quotes.put("AAA", first)
        self.save(10000, self.hold(day="2026-12-23"), now=BEFORE)
        self.quotes.put("AAA", first, second)
        view = self.view(signals("BBB"))
        self.assertEqual((view["positions"][0]["action"], view["pending"], self.names(view)), ("sell", False, ["BBB"]))
        self.quotes.put("AAA", first, second, ("2026-12-28", 97, 105, 98))        # recovered after the sale
        view = self.view(signals("BBB", target="2026-12-29"), AFTER)
        item = view["positions"][0]
        self.assertEqual((item["action"], item["due"], item["line"], view["pending"], view["orders"]), ("sell", "2026-12-24", 98, True, []))
        self.save(9700, now=AFTER, answered=[dict(symbol="BBB", day="2026-12-28")])
        self.assertEqual(self.names(self.view(signals("BBB", target="2026-12-29"), AFTER)), ["BBB"])

    def test_sales_and_doubles_do_not_depend_on_an_open_page(self):
        first = ("2026-12-23", 98, 100, 97)
        self.quotes.put("AAA", first)
        self.save(10000, self.hold(day="2026-12-23"), now=BEFORE)
        self.quotes.put("AAA", first, ("2026-12-24", 96, 97, 98), ("2026-12-28", 97, 105, 98))
        item = self.view(None, AFTER)["positions"][0]
        self.assertEqual((item["action"], item["due"], item["lineDay"]), ("sell", "2026-12-24", "2026-12-24"))
        self.quotes.put("AAA", first, ("2026-12-24", 99, 201, 98), ("2026-12-28", 150, 160, 99))
        view = self.view(signals("BBB", target="2026-12-29"), AFTER)
        self.assertEqual((view["state"], view["ended"], view["closing"], view["orders"]), ("goal", "2026-12-24", 16000, []))
        self.quotes.put("AAA", ("2026-12-28", 15, 16, 9.9))                   # a split afterwards does not undo it
        self.assertEqual(self.view(None, AFTER)["state"], "goal")

    def test_a_touched_stop_holds_back_new_orders(self):
        first = ("2026-12-23", 98, 100, 97)
        self.quotes.put("AAA", first)
        self.save(10000, self.hold(day="2026-12-23"), now=BEFORE)
        self.quotes.put("AAA", first, ("2026-12-24", 94, 101, 98))
        view = self.view(signals("BBB"))
        self.assertEqual((view["positions"][0]["action"], view["pending"], view["orders"]), ("stop", True, []))

    def test_a_stop_hit_on_the_day_of_the_purchase(self):
        self.quotes.put("AAA", ("2026-12-22", 90, 91, 90), ("2026-12-23", 90, 95, 91), ("2026-12-24", 96, 99, 92), ("2026-12-28", 94, 97, 93), final=False)
        self.save(10000, self.hold(day="2026-12-28"), now=DURING)
        self.assertEqual(self.view(None, DURING)["positions"][0]["action"], "hold")       # that low may be older than the purchase
        self.quotes["AAA"]["regular"] = 94.9
        self.assertEqual(self.view(None, DURING)["positions"][0]["action"], "stop")

    def test_decisions_use_the_close_and_not_the_night(self):
        first = ("2026-12-23", 98, 100, 97)
        self.quotes.put("AAA", first)
        self.save(10000, self.hold(day="2026-12-23"), now=BEFORE)
        self.quotes.put("AAA", first, ("2026-12-24", 99, 150, 98), price=205)
        view = self.view(signals("BBB"), NIGHT)
        self.assertEqual((view["closing"], view["change"], view["live"], view["state"]), (15000, 50, 20500, "open"))
        self.assertEqual(view["positions"][0]["gain"], 105)
        # Sized on the closes too: 30,000 allowed, 15,000 already in AAA.
        self.assertEqual(view["orders"][0]["shares"], int(15000//103))
        self.quotes.put("AAA", first, ("2026-12-24", 90, 90, 98), price=99)
        self.assertEqual(self.view(signals("BBB"), NIGHT)["state"], "pause")

    def test_a_double_is_remembered(self):
        first, second = ("2026-12-23", 98, 100, 97), ("2026-12-24", 99, 202, 98)
        self.quotes.put("AAA", first)
        self.save(10000, self.hold(day="2026-12-23"), now=BEFORE)
        self.quotes.put("AAA", first, second)
        self.assertEqual(self.view(signals("BBB"))["state"], "goal")
        self.quotes.put("AAA", first, second, price=190)
        self.assertEqual(self.view(signals("BBB"), NIGHT)["state"], "goal")
        self.save(19500, now=DURING)                          # sold a little below twice the start
        view = self.view(signals("BBB", target="2026-12-29"), AFTER)
        self.assertEqual((view["state"], view["orders"], view["ended"]), ("goal", [], "2026-12-24"))
        self.save(19500, now=AFTER, begin=True)
        self.assertEqual((self.plan.data["rounds"], self.plan.data["first"], self.view(None, AFTER)["state"]), (1, 19500, "open"))

    def test_sold_the_same_evening_after_a_double(self):
        self.quotes.put("AAA", ("2026-12-24", 99, 202, 98))
        self.save(20200, self.hold())
        self.assertEqual(self.view()["state"], "open")        # the first save opens the round at its own equity
        self.save(20200, self.hold(), start=10000)
        self.assertEqual(self.view()["state"], "goal")
        self.save(19800)
        self.assertEqual(self.view()["state"], "goal")

    def test_a_mistyped_double_can_be_corrected(self):
        self.save(10000)
        self.save(100000)
        self.assertEqual(self.view()["state"], "goal")
        self.save(10000)                                      # noticed on the same evening
        self.assertEqual(self.view()["state"], "open")
        self.save(100000)
        self.save(10000, now=AFTER)                           # noticed later
        self.assertEqual(self.view(None, AFTER)["state"], "goal")
        self.save(10000, now=AFTER, undo=True)
        self.assertEqual(self.view(None, AFTER)["state"], "open")

    def test_a_first_quote_after_saving_becomes_the_reference(self):
        self.save(10000, self.hold())
        view = self.view(signals("BBB"))
        self.assertEqual((view["ready"], view["orders"], view["positions"][0]["problem"]), (False, [], "quote"))
        self.quotes.put("AAA", ("2026-12-24", 99, 100, 98))
        self.assertTrue(self.view(None, EVENING+60)["ready"])
        self.quotes.put("AAA", ("2026-12-24", 99, 100, 98), ("2026-12-28", 99, 210, 98))
        self.assertEqual(self.view(None, AFTER)["state"], "goal")

    def test_a_late_first_quote_asks_for_the_equity_again(self):
        self.save(10000, self.hold())
        self.quotes.put("AAA", ("2026-12-24", 99, 100, 98))
        view = self.view(signals("BBB"), EVENING+3600)
        self.assertEqual((view["positions"][0]["problem"], view["orders"]), ("mark", []))

    def test_a_stock_and_its_fund_fill_both_slots(self):
        self.quotes.put("MU", ("2026-12-24", 99, 100, 98)).put("MUU", ("2026-12-24", 9, 10, 9), leveraged=MUU)
        self.save(10000, self.hold(symbol="MU"), self.hold(symbol="MUU", shares=500, entry=10, multiple=2))
        view = self.view(signals("BBB"))
        self.assertEqual((view["orders"], view["skipped"]), ([], {"BBB": "full"}))
        self.save(10000, self.hold(symbol="MUU", shares=700, entry=10, multiple=2))
        view = self.view(signals("MU", "BBB"))
        self.assertEqual((self.names(view), view["skipped"]), (["BBB"], {"MU": "held"}))
        self.assertEqual(view["orders"][0]["shares"], 6000//103)            # 7,000 in a 2x fund moves like 14,000

    def test_a_fund_is_judged_on_its_stock(self):
        first, fund = ("2026-12-23", 98, 100, 97), ("2026-12-23", 9, 10, 11)
        self.quotes.put("MU", first).put("MUU", fund, leveraged=MUU)
        self.save(10000, self.hold(symbol="MUU", shares=500, entry=10, multiple=2, day="2026-12-23"), now=BEFORE)
        for second, action in ((("2026-12-24", 99, 100, 98), "hold"), (("2026-12-24", 99, 97, 98), "sell"), (("2026-12-24", 94, 94, 90), "stop")):
            self.quotes.put("MU", first, second).put("MUU", fund, ("2026-12-24", 9, 10, 11), leveraged=MUU)
            item = self.view()["positions"][0]
            self.assertEqual((item["stock"], item["action"], item["line"], item["problem"]), ("MU", action, second[3], None))
        del self.quotes["MU"]
        view = self.view(signals("BBB"))
        self.assertEqual((view["positions"][0]["problem"], view["positions"][0]["action"], view["ready"], view["orders"]), ("quote", None, False, []))

    def test_an_unnamed_fund_needs_its_stock(self):
        nvidia = dict(multiple=2., inverse=False, stock=None)
        self.quotes.put("NVDX", ("2026-12-24", 9, 10, 9), leveraged=nvidia).put("NVDA", ("2026-12-24", 99, 100, 98))
        fund = self.hold(symbol="NVDX", shares=500, entry=10, multiple=2)
        with self.assertRaisesRegex(ValueError, "NVDX 跟踪的正股"):
            self.save(10000, fund)
        self.save(10000, dict(fund, stock="nvda"))
        self.assertEqual(self.view()["positions"][0]["stock"], "NVDA")

    def test_a_kind_learned_after_saving(self):
        self.save(10000, self.hold(symbol="MUU", stock="LITE", shares=500, entry=10, multiple=2))
        self.quotes.put("LITE", ("2026-12-24", 99, 100, 98)).put("MUU", ("2026-12-24", 9, 10, 9), leveraged=MUU)
        view = self.view(signals("BBB"))
        self.assertEqual((view["positions"][0]["problem"], view["positions"][0]["action"], view["orders"]), ("kind", None, []))
        self.assertIn("MU", view["positions"][0]["kind"])

    def test_wrong_kinds_and_swapped_rows_are_refused(self):
        self.quotes.put("MU", ("2026-12-01", 90, 91, 90), ("2026-12-24", 99, 100, 98)).put("MUU", ("2026-12-24", 9, 10, 9), leveraged=MUU)
        self.quotes.put("SOXS", ("2026-12-24", 9, 10, 9), leveraged=dict(multiple=3., inverse=True, stock=None))
        self.quotes.put("OLD", ("2026-12-24", 99, 100, 98), leveraged=False)
        fund = dict(symbol="MUU", shares=500, entry=10, multiple=2)
        for wrong in (dict(fund, multiple=1), dict(fund, multiple=3), dict(fund, stock="LITE"), dict(fund, stop=9), dict(fund, entry=101),
                      dict(symbol="SOXS", multiple=3), dict(symbol="MU", multiple=2), dict(symbol="MU", entry=95, stop=100),
                      dict(symbol="MU", day="2025-12-24"), dict(symbol="MU", stop=20), dict(symbol="MU", entry=9, stop=8)):
            with self.assertRaises(ValueError, msg=wrong):
                self.save(10000, self.hold(**wrong))
        self.assertIsNone(self.plan.data)
        self.save(10000, self.hold(**fund))
        self.save(10000, self.hold(symbol="OLD"))             # kind unknown: trust the owner

    def test_a_raised_stop_ignores_older_lows(self):
        self.quotes.put("AAA", ("2026-12-22", 99, 101, 98), ("2026-12-23", 104, 110, 99), ("2026-12-24", 109, 120, 100))
        self.save(10000, self.hold(day="2026-12-22"))
        self.save(10000, self.hold(day="2026-12-22", stop=106))
        self.assertEqual(self.view()["positions"][0]["action"], "hold")
        self.quotes.put("AAA", ("2026-12-23", 104, 110, 99), ("2026-12-24", 109, 120, 100), ("2026-12-28", 105, 119, 101))
        self.assertEqual(self.view(None, AFTER)["positions"][0]["action"], "stop")

    def test_a_split_stops_all_advice(self):
        self.quotes.put("AAA", ("2026-12-24", 990, 1000, 980))
        self.save(10000, self.hold(entry=1000, stop=950, shares=10))
        self.quotes.put("AAA", ("2026-12-24", 99, 100, 98), ("2026-12-28", 99, 101, 98))
        view = self.view(signals("BBB", target="2026-12-29"), AFTER)
        self.assertEqual((view["positions"][0]["problem"], view["positions"][0]["action"]), ("split", None))
        self.assertEqual((view["state"], view["ready"], view["orders"]), ("open", False, []))

    def test_a_split_of_the_fund_alone(self):
        self.quotes.put("MU", ("2026-12-24", 99, 100, 98)).put("MUU", ("2026-12-24", 90, 100, 90), leveraged=MUU)
        self.save(10000, self.hold(symbol="MUU", shares=50, entry=100, multiple=2))
        self.quotes.put("MU", ("2026-12-24", 99, 100, 98), ("2026-12-28", 99, 101, 98))
        self.quotes.put("MUU", ("2026-12-24", 9, 10, 9), ("2026-12-28", 9, 10.2, 9), leveraged=MUU)
        view = self.view(None, AFTER)
        self.assertEqual((view["positions"][0]["problem"], view["ready"], view["closing"]), ("split", False, 10000))

    def test_a_known_exit_survives_a_stalled_feed(self):
        self.quotes.put("AAA", ("2026-12-23", 98, 99, 97), ("2026-12-24", 96, 97, 98))
        self.save(10000, self.hold(day="2026-12-23"))
        self.quotes["AAA"]["late"] = True
        item = self.view(None, DURING)["positions"][0]
        self.assertEqual((item["action"], item["line"], item["lineDay"], item["late"]), ("sell", 98, "2026-12-24", True))

    def test_an_unconfirmed_close_holds_back_orders(self):
        self.quotes.put("AAA", ("2026-12-23", 98, 99, 97), ("2026-12-24", 99, 100, 98))
        self.save(10000, self.hold(day="2026-12-23"))
        self.quotes.put("AAA", ("2026-12-24", 99, 100, 98), ("2026-12-28", 90, 91, 98), final=False, late=True)
        view = self.view(signals("BBB", target="2026-12-29"), AFTER)
        self.assertEqual((view["positions"][0]["problem"], view["orders"]), ("close", []))

    def test_the_entry_day_low_is_mentioned(self):
        self.quotes.put("AAA", ("2026-12-24", 94, 104, 98))
        self.save(10000, self.hold())
        item = self.view()["positions"][0]
        self.assertEqual((item["action"], item["touched"]), ("hold", True))

    def test_a_second_window_cannot_drop_a_position(self):
        self.save(10000)
        stale = self.plan.data["revision"]
        self.save(10000, self.hold())
        with self.assertRaises(plan.Conflict):
            self.save(7100, revision=stale)
        self.assertEqual(len(self.plan.data["positions"]), 1)

    def test_only_rounds_with_a_new_trade_count(self):
        def begin(equity, *held):
            self.save(equity, *held, begin=True)
            return self.plan.data["rounds"], self.plan.data["first"]
        self.save(10000)
        self.assertEqual(begin(12000), (1, 12000))            # nothing traded yet: a fresh start
        self.save(12000, self.hold())
        self.assertEqual(begin(11000, self.hold()), (2, 12000))
        self.assertEqual(begin(11000, self.hold()), (2, 12000))      # carried over, nothing new
        self.save(11000, closed=True)
        self.assertEqual(begin(11000), (3, 12000))            # bought and sold between two saves
        self.save(22500)
        self.assertEqual(begin(22500), (1, 22500))            # a double starts a new series
        self.save(22000, begin=True, closed=True)             # the trade belongs to the round that ends
        self.assertEqual((self.plan.data["rounds"], self.plan.data["first"], self.plan.data["traded"]), (2, 22500, False))

    def test_giving_up_says_why(self):
        self.save(10000)
        self.save(6900)
        view = self.view()
        self.assertEqual((view["state"], view["reason"], view["change"]), ("quit", "loss", -31))
        self.save(9500)
        self.plan.data["rounds"] = sprint.ROUNDS+1
        self.assertEqual((self.view()["state"], self.view()["reason"]), ("quit", "rounds"))
        self.save(9500, begin=True)
        self.assertEqual((self.plan.data["rounds"], self.plan.data["first"]), (1, 9500))

    def four(self, close, *days, names="ABCD", **quote):
        """Quotes for a round of the strongest: one close per day for every name."""
        for n in names:
            self.quotes.put(n, *[(d, c, c, c) for d, c in zip(days, close)], **quote)

    def test_strongest_four_are_bought_at_the_open_with_own_money(self):
        self.save(10000, way="strong")
        info = signals("X", strongest=("MU", "B", "C", "D", "E"))
        view = self.view(info)
        self.assertEqual((view["way"], self.names(view), view["skipped"]), ("strong", ["MU", "B", "C", "D"], {"E": "full"}))
        order = view["orders"][0]
        self.assertEqual([order[k] for k in ("shares", "cost", "gain", "add", "floor", "loss", "lossShare", "fund")],
                         [24, 2400, 50, False, None, None, None, dict(symbol="MUU", cost=round(1250/1.03, 2), loss=None)])
        self.assertEqual((view["lowAt"], view["liftAt"], view["goalAt"], view["quitAt"], view["borrowed"]), (8500, 11000, 20000, 7500, 0))
        self.assertEqual({o["status"] for o in self.view(info, DURING)["orders"]}, {"sent"})
        self.assertEqual(plan.Plan(self.path).data, self.plan.data)
        view = self.view(None, AFTER)
        self.assertEqual((self.asked(view)[0], len(view["filled"]), view["pending"]), (("MU", "2026-12-28", "sent"), 4, True))
        self.four((100, 100), "2026-12-24", "2026-12-28", names=["MU", "B", "C"])
        self.save(10000, *(self.hold(symbol=n, day="2026-12-28", shares=24, stop=None) for n in ("MU", "B", "C")), now=AFTER,
                  answered=[dict(symbol="D", day="2026-12-28")])
        view = self.view(signals(target="2026-12-29", strongest=("MU", "D", "E")), AFTER)
        self.assertEqual((self.names(view), view["skipped"]), (["D"], {"MU": "held", "E": "full"}))
        self.assertEqual([i["action"] for i in view["positions"]], ["hold"]*3)

    def test_a_stock_can_be_left_out_of_a_round(self):
        info = signals(strongest=("ZS", "B", "C", "D", "E"))
        self.save(10000, way="strong")
        self.view(info)
        self.plan.leave_out(dict(symbol="zs"))
        self.assertEqual(self.names(self.view(info)), ["B", "C", "D", "E"])
        self.assertEqual(plan.Plan(self.path).data, self.plan.data)
        self.assertEqual([o[0] for o in self.asked(self.view(None, AFTER))], ["B", "C", "D", "E"])
        for wrong in ("ZS", "NONE", "", None):
            with self.assertRaises(ValueError):
                self.plan.leave_out(dict(symbol=wrong))
        self.save(10000, now=AFTER, begin=True, way="strong", answered=[dict(symbol=n, day="2026-12-28") for n in "BCDE"])
        self.assertIn("ZS", self.names(self.view(signals(target="2026-12-29", strongest=("ZS", "B")), AFTER)))

    def test_a_gain_doubles_the_positions_once(self):
        held = [self.hold(symbol=n, shares=25, stop=None) for n in "ABCD"]
        self.four((100,), "2026-12-24")
        self.save(10000, *held, way="strong")
        before = self.path.read_bytes()
        self.four((100, 109.9), "2026-12-24", "2026-12-28", price=130)
        self.assertEqual(self.view(signals(target="2026-12-29"), AFTER)["orders"], [])           # 10,990 at the close
        self.path.write_bytes(before)
        self.plan = plan.Plan(self.path)
        self.four((100, 110), "2026-12-24", "2026-12-28", price=90)
        view = self.view(signals(target="2026-12-29", strongest=("E",)), AFTER)
        self.assertEqual([(o["symbol"], o["add"], o["shares"], o["cost"]) for o in view["orders"]], [(n, True, 25, 2750) for n in "ABCD"])
        self.assertEqual((view["borrowed"], plan.Plan(self.path).data == self.plan.data), (1, True))
        self.assertEqual({o["status"] for o in self.view(None, at("2026-12-29T16:00"))["orders"]}, {"sent"})
        later = at("2026-12-29T22:00")
        self.four((100, 110, 111), "2026-12-24", "2026-12-28", "2026-12-29")
        view = self.view(signals(target="2026-12-30"), later)
        self.assertEqual((self.asked(view)[0], len(view["filled"]), view["orders"]), (("A", "2026-12-29", "sent"), 4, []))
        bigger = [dict(p, shares=50, entry=105) for p in held]
        self.save(11100, *bigger[:3], held[3], now=later)                       # D was not enlarged
        self.assertEqual(self.asked(self.view(signals(target="2026-12-30"), later)), [("D", "2026-12-29", "sent")])
        self.save(11100, *bigger, now=later)
        view = self.view(signals(target="2026-12-30", strongest=("E",)), later)
        self.assertEqual((view["filled"], view["orders"], view["borrowed"], view["pending"]), ([], [], 2, False))

    def test_a_declined_addition_is_offered_again_while_the_gain_lasts(self):
        self.four((100,), "2026-12-24")
        self.save(10000, *(self.hold(symbol=n, shares=25, stop=None) for n in "ABCD"), way="strong")
        self.four((100, 110), "2026-12-24", "2026-12-28")
        self.assertEqual(len(self.view(signals(target="2026-12-29"), AFTER)["orders"]), 4)
        later = at("2026-12-29T22:00")
        self.four((100, 110, 112), "2026-12-24", "2026-12-28", "2026-12-29")
        self.view(None, later)
        self.plan.dismiss(dict(answered=[dict(symbol=n, day="2026-12-29") for n in "ABCD"]))
        self.assertEqual(len(self.view(signals(target="2026-12-30"), later)["orders"]), 4)
        self.save(10000, *(self.hold(symbol=n, shares=25, stop=None) for n in "ABCD"), leverage=1, now=later)
        self.assertEqual(self.view(signals(target="2026-12-30"), later)["orders"], [])

    def test_raised_exit_line_needs_an_actual_add_and_confirmed_close(self):
        held = [self.hold(symbol=n, shares=25, stop=None) for n in "ABCD"]
        self.four((100,), "2026-12-24")
        self.save(10000, *held, way="strong", protect=True)
        self.four((100, 110), "2026-12-24", "2026-12-28")
        view = self.view(signals(target="2026-12-29"), AFTER)
        self.assertEqual((view["protect"], view["lowAt"], view["raised"]), (True, 8500, None))
        self.assertTrue(all(o["add"] for o in view["orders"]))
        later = at("2026-12-29T22:00")
        self.four((100, 110, 110), "2026-12-24", "2026-12-28", "2026-12-29")
        self.view(None, later)
        self.assertIsNone(self.plan.data["raised"])
        increased = [dict(p, shares=50, entry=105) for p in held]
        self.save(11000, *increased, now=later)
        self.plan = plan.Plan(self.path)
        self.four((100, 110, 110), "2026-12-24", "2026-12-28", "2026-12-29", price=99)
        active = self.view(None, later)
        self.assertEqual((active["raised"], active["lowAt"], active["state"]), ("2026-12-29", 10000, "open"))
        self.assertLess(active["live"], active["lowAt"])
        self.four((100, 110, 110, 105), "2026-12-24", "2026-12-28", "2026-12-29", "2026-12-30")
        ended = self.view(None, at("2026-12-30T22:00"))
        self.assertEqual((ended["state"], ended["closing"], ended["ended"]), ("floor", 10000, "2026-12-30"))
        self.save(9900, now=at("2026-12-31T22:00"), begin=True, way="strong")
        self.assertFalse(self.plan.data["protect"])
        self.assertIsNone(self.plan.data["raised"])

    def test_protection_not_retrofitted_to_running_round_or_old_file(self):
        self.save(10000, way="strong")
        self.save(10000, protect=True)
        self.assertFalse(self.plan.data["protect"])
        old = dict(self.plan.data)
        del old["protect"], old["raised"]
        self.path.write_text(json.dumps(old))
        self.assertEqual(plan.Plan(self.path).data, self.plan.data)

    def test_declining_add_does_not_raise_line(self):
        held = [self.hold(symbol=n, shares=25, stop=None) for n in "ABCD"]
        self.four((100,), "2026-12-24")
        self.save(10000, *held, way="strong", protect=True)
        self.four((100, 110), "2026-12-24", "2026-12-28")
        self.view(signals(target="2026-12-29"), AFTER)
        later = at("2026-12-29T22:00")
        self.four((100, 110, 99), "2026-12-24", "2026-12-28", "2026-12-29")
        self.view(None, later)
        self.save(9900, *held, now=later, answered=[dict(symbol=n, day="2026-12-29") for n in "ABCD"])
        self.assertEqual(self.view(None, later)["lowAt"], 8500)

    def test_a_share_may_cost_more_than_its_part(self):
        self.save(1000, way="strong")
        view = self.view(dict(signals(), strongest=[dict(symbol="MU", close=760., gain=90)]))
        order = view["orders"][0]
        self.assertEqual((order["shares"], order["cost"], order["fund"]["cost"], view["skipped"]), (0, 0, round(125/1.03, 2), {}))

    def test_strongest_are_only_bought_early_in_a_round(self):
        self.save(10000, way="strong")
        for now, target, names in (("2026-12-31T22:00", "2027-01-04", ["A"]), ("2027-01-04T22:00", "2027-01-05", [])):
            view = self.view(signals(target=target, strongest=("A",)), at(now))
            self.assertEqual((view["session"], self.names(view), view["listed"]), (5 if names else 6, names, True))
            self.plan.data["offered"] = None

    def test_the_strong_way_sells_everything_at_its_floor(self):
        held = [self.hold(symbol=n, shares=25, stop=None) for n in "ABCD"]
        self.four((100,), "2026-12-24")
        self.save(10000, *held, way="strong")
        self.four((100, 85.1), "2026-12-24", "2026-12-28", price=80)
        self.assertEqual(self.view(None, AFTER)["state"], "open")               # 8,510 at the close, less only at night
        self.four((100, 85, 99), "2026-12-24", "2026-12-28", "2026-12-29")
        later = at("2026-12-29T22:00")
        view = self.view(signals(target="2026-12-30", strongest=("E",)), later)
        self.assertEqual((view["state"], view["ended"], view["orders"]), ("floor", "2026-12-28", []))
        self.save(8300, now=later)
        self.assertEqual(self.view(None, later)["state"], "floor")
        self.save(8300, now=later, begin=True, way="strong")
        self.assertEqual((self.plan.data["rounds"], self.plan.data["first"]), (2, 10000))
        view = self.view(None, later)
        self.assertEqual((view["state"], view["lowAt"], view["quitAt"]), ("open", 7055, 7500))
        self.save(6900, now=later, begin=True, way="strong")
        view = self.view(signals(target="2026-12-30", strongest=("E",)), later)
        self.assertEqual((view["state"], view["reason"], view["orders"]), ("quit", "loss", []))

    def test_a_round_keeps_its_way(self):
        self.save(10000, way="strong")
        self.save(10000, *(self.hold(symbol=n, stop=None) for n in "ABCD"), way="tight")
        self.assertEqual((self.plan.data["way"], len(self.plan.data["positions"])), ("strong", 4))
        with self.assertRaisesRegex(ValueError, "4 只"):
            self.save(10000, *(self.hold(symbol=n) for n in "ABCDE"))
        with self.assertRaisesRegex(ValueError, "2 只"):
            self.save(10000, *(self.hold(symbol=n) for n in "ABC"), begin=True, way="tight")
        with self.assertRaises(ValueError):
            self.save(10000, begin=True, way="wild")
        self.save(10000, begin=True)
        self.assertEqual(self.plan.data["way"], "tight")

    def test_an_update_keeps_a_running_round(self):
        self.quotes.put("AAA", ("2026-12-24", 99, 100, 98))
        self.save(10000, self.hold())
        self.view(signals("BBB"))
        old = json.loads(self.path.read_text(encoding="utf-8"))
        for key in ("way", "left", "ended"):
            del old[key]
        for reached, ended in ((None, None), ("2026-12-24", ["2026-12-24", "goal"])):       # as written by the first versions
            data = json.loads(json.dumps(dict(old, reached=reached)))
            for order in data["orders"]["items"]+list(data["offered"]["items"].values()):
                del order["add"], order["gain"], order["fund"]["symbol"]
            self.path.write_text(json.dumps(data), encoding="utf-8")
            kept = plan.Plan(self.path)
            self.assertEqual((kept.warning, kept.data["way"], kept.data["ended"], len(kept.data["positions"])), ("", "tight", ended, 1))

    def test_positions_are_not_carried_into_another_way(self):
        self.save(10000, self.hold())
        with self.assertRaisesRegex(ValueError, "止损单"):
            self.save(10000, self.hold(stop=None), begin=True, way="strong")
        self.save(10000, begin=True, way="strong")

    def test_a_sale_before_the_save_can_undo_a_floor(self):
        self.four((100,), "2026-12-24")
        held = [self.hold(symbol=n, shares=25, stop=None) for n in "ABCD"]
        self.save(10000, *held, way="strong")
        self.four((100, 84), "2026-12-24", "2026-12-28")
        self.assertEqual(self.view(None, AFTER)["state"], "floor")
        self.save(8700, *held[:3], now=AFTER)                           # D was sold at 96 that morning
        self.assertEqual(self.view(None, AFTER)["state"], "open")
        self.save(8400, *held[:2], now=AFTER)                           # the next close decides again
        self.assertEqual(self.view(None, AFTER)["state"], "floor")

    def test_a_due_sale_stays_due_on_the_next_day(self):
        """Prices bounce, and the owner records the first of the four sales. The other three still have to go."""
        self.four((100,), "2026-12-24")
        held = [self.hold(symbol=n, shares=25, stop=None) for n in "ABCD"]
        self.save(10000, *held, way="strong")
        self.four((100, 84), "2026-12-24", "2026-12-28", price=87)
        self.assertEqual(self.view(None, AFTER)["state"], "floor")
        for now in (at("2026-12-29T16:00"), at("2026-12-29T22:00")):
            if now > at("2026-12-29T21:00"):
                self.four((100, 84, 87), "2026-12-24", "2026-12-28", "2026-12-29")
            held.pop()
            self.save(8700, *held, now=now)
            view = self.view(signals(strongest="ABCDE", target="2026-12-30"), now)
            self.assertEqual((view["state"], view["ended"], self.names(view)), ("floor", "2026-12-28", []))
        self.save(8700, *held, now=now, undo=True)                       # the owner says that the close was wrong
        self.assertEqual(self.view(None, now)["state"], "open")

    def risen(self, protect=True, **more):
        """Four positions of 冲刺 with the raised line chosen, up 10% on the evening of 28 December, additions offered."""
        held = [self.hold(symbol=n, shares=25, stop=None) for n in "ABCD"]
        self.four((100,), "2026-12-24")
        self.save(10000, *held, way="strong", protect=protect, **more)
        self.four((100, 110), "2026-12-24", "2026-12-28")
        self.assertEqual([o["shares"] for o in self.view(signals(target="2026-12-29"), AFTER)["orders"]], [25]*4)
        return held

    def test_the_line_rises_in_whatever_order_the_addition_is_recorded(self):
        later = at("2026-12-29T22:00")
        for case in ("evening before", "not bought by mistake", "new date"):
            with self.subTest(case):
                self.path.unlink(missing_ok=True)
                self.plan = plan.Plan(self.path)
                held = self.risen()
                enlarged = [dict(p, shares=50, entry=105) for p in held]
                if case == "evening before":
                    self.save(11000, *enlarged, now=AFTER)
                    self.assertEqual((self.plan.data["raised"], self.view(None, AFTER)["state"]), ("2026-12-29", "open"))
                    self.plan = plan.Plan(self.path)                            # the date in the future survives a restart
                    self.assertEqual(self.plan.warning, "")
                self.four((100, 110, 109), "2026-12-24", "2026-12-28", "2026-12-29")
                self.view(None, later)
                if case == "not bought by mistake":
                    self.plan.dismiss(dict(answered=[dict(symbol=n, day="2026-12-29") for n in "ABCD"]))
                if case != "evening before":
                    self.save(10800, *(dict(p, day="2026-12-29") if case == "new date" else p for p in enlarged), now=later)
                view = self.view(None, later)
                self.assertEqual((view["raised"], view["lowAt"], view["state"], view["filled"]), ("2026-12-29", 10000, "open", []))
                self.four((100, 110, 109, 104), "2026-12-24", "2026-12-28", "2026-12-29", "2026-12-30")
                self.assertEqual(self.view(None, at("2026-12-30T22:00"))["state"], "floor")

    def test_partial_addition_counts_but_an_entry_price_edit_does_not(self):
        held, later = self.risen(), at("2026-12-29T22:00")
        self.four((100, 110, 112), "2026-12-24", "2026-12-28", "2026-12-29")
        self.save(11200, dict(held[0], entry=140), *held[1:], now=later)
        self.assertIsNone(self.plan.data["raised"])
        self.plan = plan.Plan(self.path)
        self.save(11200, dict(held[0], shares=26, entry=100.38), *held[1:], now=later)         # a correction or a reinvested dividend
        self.assertEqual((self.plan.data["raised"], self.view(None, later)["lowAt"]), (None, 8500))
        self.save(11200, dict(held[0], shares=50, entry=105), *held[1:], now=later)             # one of the four additions filled
        self.assertEqual((self.plan.data["raised"], self.view(None, later)["lowAt"]), ("2026-12-29", 10000))

    def test_the_account_is_enlarged_only_once(self):
        for protect in (True, False):
            with self.subTest(protect=protect):
                self.path.unlink(missing_ok=True)
                self.plan = plan.Plan(self.path)
                held, later = self.risen(protect=protect), at("2026-12-30T22:00")
                self.four((100, 110, 112, 113), "2026-12-24", "2026-12-28", "2026-12-29", "2026-12-30")
                self.view(None, later)
                self.save(11300, *(dict(p, shares=50, entry=105) for p in held), now=later)
                self.save(11300, *(dict(p, shares=50, entry=105) for p in held[2:]), now=later)       # two of them were sold, for a takeover
                self.plan = plan.Plan(self.path)
                view = self.view(signals(target="2026-12-31"), later)
                self.assertEqual((view["state"], [o for o in view["orders"] if o["add"]], view["lowAt"]), ("open", [], 10000 if protect else 8500))

    def test_purchases_recorded_the_evening_before_are_not_cancelled(self):
        self.four((100,), "2026-12-24")
        self.save(10000, way="strong")
        offered = self.view(signals(strongest="ABCDE"))["orders"]
        self.save(10000, *(self.hold(symbol=o["symbol"], shares=o["shares"], stop=None) for o in offered))
        view = self.view(signals(strongest="ABCDE"))
        self.assertEqual((len(view["positions"]), view["orders"], view["cancel"]), (4, [], []))

    def test_a_new_round_does_not_cancel_what_it_lists(self):
        self.save(10000, way="strong")
        self.view(signals(strongest="ABCDE"))
        self.plan.leave_out(dict(symbol="D"))
        self.view(signals(strongest="ABCDE"))
        self.save(10000, begin=True, way="strong", protect=True)
        view = self.view(signals(strongest="ABCDE"))
        self.assertEqual((self.names(view), view["cancel"]), (list("ABCD"), ["E"]))

    def test_a_corrected_mistake_lowers_the_line_again(self):
        held, later = self.risen(), at("2026-12-29T22:00")
        self.four((100, 110, 112), "2026-12-24", "2026-12-28", "2026-12-29")
        self.view(None, later)
        self.save(11200, *(dict(p, shares=50, entry=105) for p in held), now=later)
        self.assertEqual(self.view(None, later)["lowAt"], 10000)
        self.save(11200, *held, now=later)
        view = self.view(signals(target="2026-12-30"), later)
        self.assertEqual((view["raised"], view["lowAt"], [o["add"] for o in view["orders"]]), (None, 8500, [True]*4))
        self.save(11200, *(dict(p, shares=250, entry=10) for p in held), now=later)        # a split is no addition
        self.assertIsNone(self.plan.data["raised"])

    def test_a_strong_round_does_not_take_over_positions(self):
        self.four((100,), "2026-12-24")
        held = [self.hold(symbol=n, shares=25, stop=None) for n in "ABCD"]
        self.save(10000, *held, way="strong")
        self.four((100, 84), "2026-12-24", "2026-12-28")
        self.view(None, AFTER)
        with self.assertRaisesRegex(ValueError, "已卖出"):
            self.save(8400, *held, now=AFTER, begin=True, way="strong")
        self.save(8400, now=AFTER, begin=True, way="strong")
        self.assertEqual(self.plan.data["rounds"], 2)

    def test_orders_that_no_longer_hold_are_named(self):
        self.risen()
        self.save(10900, *(dict(p) for p in self.plan.data["positions"]), now=AFTER)            # the broker shows less: no addition
        view = self.view(signals(target="2026-12-29"), AFTER)
        self.assertEqual((view["state"], view["orders"], view["cancel"]), ("open", [], list("ABCD")))
        self.assertEqual(self.view(signals(target="2026-12-29"), at("2026-12-29T16:00"))["cancel"], [])       # too late to cancel
        self.path.unlink()
        self.plan = plan.Plan(self.path)
        self.save(10000)
        self.assertEqual([o["shares"] for o in self.view(signals("AAA", "BBB"))["orders"]], [97, 97])
        self.save(10000, leverage=1)                                    # less borrowing, so smaller orders
        view = self.view(signals("AAA", "BBB"))
        self.assertEqual(([(o["shares"], o["was"]) for o in view["orders"]], view["cancel"]), ([(48, 97)]*2, []))
        self.save(8900, start=10000)                                    # a pause withdraws them all
        view = self.view(signals("AAA", "BBB"))
        self.assertEqual((view["state"], view["orders"], view["cancel"]), ("pause", [], ["AAA", "BBB"]))

    def test_a_stock_left_out_may_already_be_ordered(self):
        self.save(10000, way="strong")
        self.view(signals(strongest="ABCDE"))
        self.plan.leave_out(dict(symbol="D"))
        self.plan = plan.Plan(self.path)
        view = self.view(signals(strongest="ABCDE"))
        self.assertEqual((self.names(view), view["cancel"]), (list("ABCE"), ["D"]))
        self.assertNotIn("D", [o["symbol"] for o in self.view(None, AFTER)["filled"]])

    def test_the_reason_for_stopping_stays_true_after_a_deposit(self):
        self.save(10000, way="strong")
        self.plan.data.update(rounds=3, start=6900.0, equity=6900.0)
        self.save(8000)
        self.assertEqual((self.view()["state"], self.view()["reason"], self.view()["round"]), ("quit", "loss", 3))

    def test_the_end_of_the_attempt_is_said_at_once(self):
        self.save(10000, way="strong")
        self.save(7400, closed=True)
        self.assertEqual((self.view()["state"], self.view()["reason"]), ("quit", "loss"))
        self.save(9000)
        self.plan.data.update(rounds=sprint.ROUNDS, began="2026-09-01")
        self.assertEqual((self.view()["state"], self.view()["reason"]), ("quit", "rounds"))

    def test_an_order_that_left_the_list_has_to_be_cancelled(self):
        self.save(10000, way="strong")
        self.view(signals(strongest="ABCD"))
        self.save(9990)
        view = self.view(signals(strongest="ABCE"))
        self.assertEqual((self.names(view), view["cancel"]), (["A", "B", "C", "E"], ["D"]))

    def test_a_fund_found_later_is_added(self):
        self.save(10000)
        view = lambda fund: self.plan.view(self.quotes.get, lambda *_: None, fund, signals("AAA"), market.market_clock(EVENING), EVENING)
        self.assertIsNone(view(lambda s: None)["orders"][0]["fund"]["symbol"])
        self.assertEqual(view(lambda s: s+"X")["orders"][0]["fund"]["symbol"], "AAAX")

    def test_a_round_ends_after_its_sessions(self):
        for way in sprint.WAYS:
            self.assertEqual(sprint.state(10000, 11000, 63, way=way), "open")
            self.assertEqual(sprint.state(10000, 11000, 64, way=way), "over")

    def test_corrected_start_and_reload(self):
        self.save(10000)
        self.save(10000, self.hold(), start=9000)
        self.view(signals("BBB"))
        self.assertEqual((self.plan.data["start"], self.plan.data["first"]), (9000, 9000))
        self.assertEqual(plan.Plan(self.path).data, self.plan.data)

    def test_damaged_files_are_kept_and_never_break_the_page(self):
        self.quotes.put("AAA", ("2026-12-24", 99, 100, 98))
        self.save(10000, self.hold())
        self.view(signals("BBB"))
        good = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(plan.Plan(self.path).warning, "")
        order = good["orders"]["items"][0]
        for change in (dict(leverage=None), dict(updated="x"), dict(start=0), dict(equity=0), dict(began="soon"), dict(ended=1), dict(ended=["2026-12-24", "up"]), dict(way="wild"),
                       dict(positions=[dict(good["positions"][0], mark="x")]), dict(positions=[dict(good["positions"][0], seen={})]),
                       dict(orders=dict(good["orders"], items=[{}])), dict(offered=dict(target="x", items={})),
                       dict(offered=dict(good["offered"], items=[order])), dict(open=[order]), dict(open=None), dict(left="A"), None):
            broken = {k: v for k, v in good.items() if k != "traded"} if change is None else dict(good, **change)
            self.path.write_text(json.dumps(broken), encoding="utf-8")
            with self.assertLogs(level="ERROR"):
                loaded = plan.Plan(self.path)
            view = loaded.view(self.quotes.get, lambda *_: None, dict().get, None, market.market_clock(EVENING), EVENING)
            self.assertEqual((view["state"], bool(view["warning"])), ("setup", True), change)
            self.assertEqual(json.loads(self.path.with_suffix(".bad.json").read_text(encoding="utf-8")), broken)

    def test_a_full_disk_is_mentioned_until_it_works_again(self):
        self.save(10000)
        blocked = self.path.with_suffix(".tmp")
        blocked.mkdir()
        with self.assertRaises(OSError):
            self.save(9000)
        self.assertEqual(self.plan.data["equity"], 10000)
        with self.assertLogs(level="ERROR"):
            view = self.view(signals("AAA"))
        self.assertEqual((self.names(view), bool(view["warning"])), (["AAA"], True))
        blocked.rmdir()
        self.save(10000)
        self.assertEqual(self.view(signals("AAA"))["warning"], "")

    def test_bad_input_leaves_the_plan_alone(self):
        self.save(10000)
        before = json.dumps(self.plan.data)
        revision = self.plan.data["revision"]
        for wrong in ([], {}, dict(equity=0), dict(equity=True), dict(equity=float("nan")), dict(equity=10**400), dict(equity=1, leverage=3),
                      dict(equity=1, positions=[self.hold(day="2026-12-28")]), dict(equity=1, positions=[self.hold(day=None)]),
                      dict(equity=1, positions=[self.hold(shares=0)]), dict(equity=1, positions=[self.hold(stop=None)]),
                      dict(equity=1, positions=[self.hold(multiple=4)]), dict(equity=1, positions=[self.hold(), self.hold()]),
                      dict(equity=1, positions=[self.hold(symbol="../x")]), dict(equity=1, positions=["AAA"]),
                      dict(equity=1, positions=[self.hold(symbol=s) for s in "ABC"])):
            if isinstance(wrong, dict):
                wrong["revision"] = revision
            with self.assertRaises(ValueError, msg=wrong):
                self.plan.update(wrong, self.quotes.get, market.market_clock(EVENING), EVENING)
        self.assertEqual(json.dumps(self.plan.data), before)


class QuoteTests(unittest.TestCase):
    def test_overnight_sample_does_not_rewrite_close(self):
        with tempfile.TemporaryDirectory() as folder:
            watch = server.Watch(Path(folder), Mock())
            clock = market.market_clock(NIGHT)
            watch.rows["AMD"] = dict(price=100, day=clock["day"], asOf=clock["close"],
                                     daily=[[clock["day"], 101, 102, 98, 100, 500, 99]])
            watch.nights.record("AMD", dict(price=90, day=market.phase_day(clock, "night"),
                                phase="night", asOf=NIGHT-10), NIGHT)
            quote = watch.quote("AMD", clock, NIGHT)
            self.assertEqual((quote["price"], quote["regular"], quote["basis"]), (90, 100, "night"))
            # The broker's value keeps the last trade of the night, however old, until there is a newer one.
            self.assertEqual(watch.quote("AMD", clock, NIGHT+3600)["price"], 90)
            morning = at("2026-12-28T12:00")
            self.assertEqual(watch.quote("AMD", market.market_clock(morning), morning)["price"], 90)
            watch.rows["AMD"]["extra"] = dict(pre=dict(price=93, asOf=morning-5, day="2026-12-28", phase="pre"))
            self.assertEqual(watch.quote("AMD", market.market_clock(morning), morning)["price"], 93)
            self.assertEqual(watch.quote("AMD", market.market_clock(DURING), DURING)["price"], 100)       # not in regular hours
            watch.rows["AMD"].update(day="2026-12-28", asOf=market.market_clock(AFTER)["close"], daily=[["2026-12-28", 101, 102, 98, 100, 500, 99]], extra={})
            self.assertEqual(watch.quote("AMD", market.market_clock(AFTER), AFTER)["price"], 100)         # that night is over

    def test_leveraged_funds_are_read_from_the_full_name(self):
        def read(name, kind="ETF", **other):
            return market.leveraged(dict(instrumentType=kind, longName=name, **other))
        for name, expected in (("Direxion Daily MU Bull 2X Shares", (2, False, "MU")), ("Tradr 2X Long Lite Daily ETF", (2, False, "LITE")),
                               ("Defiance Daily Target 2X Long SMCI ETF", (2, False, "SMCI")),
                               ("GraniteShares 2x Long ON Daily ETF", (2, False, "ON")),
                               ("Direxion Daily S&P500 Bull 3X Shares", (3, False, None)),
                               ("Direxion Daily S&P Biotech Bull 3X Shares", (3, False, None)),
                               ("T-Rex 2X Long NVIDIA Daily Target ETF", (2, False, None)),
                               ("Direxion Daily Semiconductor Bear 3X Shares", (3, True, None)),
                               ("ProShares UltraPro QQQ", (3, False, None)), ("ProShares UltraPro Short QQQ", (3, True, None))):
            self.assertEqual(tuple(read(name)[k] for k in ("multiple", "inverse", "stock")), expected)
        self.assertIsNone(read("Invesco QQQ Trust"))
        self.assertIsNone(read("Ultra Clean Holdings, Inc.", "EQUITY"))
        self.assertIsNone(read(None, shortName="Defiance Daily Target 2X Long S"))      # cut names are not trusted

    def test_final_and_late_bars_by_phase(self):
        with tempfile.TemporaryDirectory() as folder:
            watch = server.Watch(Path(folder), Mock())
            close = market.market_clock(EVENING)["close"]

            def read(now, day="2026-12-24", stamp=close, **extra):
                watch.rows["AAA"] = dict(dict(price=10., asOf=stamp, day=day, daily=[["2026-12-23", 1, 9, 7, 8, 1, 7.5, 7, 7],
                                                                                    [day, 1, 11, 9, 10, 1, 9.5, 9, 9]]), **extra)
                q = watch.quote("AAA", market.market_clock(now), now)
                return q["final"], q["late"]
            self.assertEqual(read(EVENING), (True, False))
            self.assertEqual(read(EVENING, stamp=close-60), (False, True))            # the closing price is not in yet
            self.assertEqual(read(NIGHT), (True, False))
            self.assertEqual(read(DURING), (True, True))                              # still yesterday's row after the open
            self.assertEqual(read(DURING, "2026-12-28", DURING-10), (False, False))
            self.assertEqual(read(DURING, "2026-12-28", DURING-3600), (False, True))  # the feed stalled this morning
            q = watch.quote("AAA", market.market_clock(DURING), DURING)
            self.assertEqual(q["bars"][-1], ("2026-12-28", 9, 10, 9.5))               # day, low, close, EMA10
            self.assertIs(q["leveraged"], False)
            self.assertIsNone(watch.quote("BBB", market.market_clock(DURING), DURING))

    def test_thin_funds_and_old_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            watch = server.Watch(Path(folder), Mock())
            close = market.market_clock(EVENING)["close"]

            def read(now, day="2026-12-24", **row):
                watch.rows["AAA"] = dict(dict(price=10., day=day, leveraged=dict(multiple=2), daily=[[day, 1, 11, 9, 10, 1, 9.5, 9, 9]]), **row)
                return watch.quote("AAA", market.market_clock(now), now)
            self.assertFalse(read(EVENING, asOf=close-41, fetched=close+1200)["final"])       # no other symbol either: the source may hang
            watch.rows["MU"] = dict(day="2026-12-24", asOf=close)
            self.assertFalse(read(EVENING, asOf=close-41, fetched=close+600)["final"])        # the last trade came before the bell
            self.assertTrue(read(EVENING, asOf=close-41, fetched=close+1200)["final"])
            self.assertFalse(read(EVENING, asOf=close-41, fetched=close+1200, leveraged=None)["final"])       # a stock has a closing trade
            self.assertFalse(read(DURING, asOf=close-7200, fetched=close-7190)["final"])        # the computer slept from midday on
            self.assertTrue(read(DURING, asOf=close, fetched=close)["final"])
            after = dict(post=dict(price=7., asOf=close+3600, day="2026-12-24"), pre=dict(price=9., asOf=close-20000, day="2026-12-24"))
            self.assertEqual(read(NIGHT, asOf=close, fetched=close, extra=after)["price"], 7)     # the broker's value contains it all night
            self.assertEqual(read(DURING, "2026-12-28", asOf=DURING-10, fetched=DURING, extra=after)["price"], 10)

    def test_what_an_order_met_comes_from_confirmed_bars_only(self):
        with tempfile.TemporaryDirectory() as folder:
            screen = screener.Screener(Path(folder)/"screen.json")
            close, day = market.market_clock(EVENING)["close"], "2026-12-24"
            bars = {"2026-12-23": ("2026-12-23", 1, 101, 94, 99, 1), day: (day, 1, 99.995, 96, 98, 1)}
            screen.history["AAA"] = (day, bars, 0, close)
            self.assertEqual([screen.outcome("AAA", d, 100, 95) for d in ("2026-12-22", "2026-12-23", day)], [None, "both", "hit"])
            self.assertEqual(screen.outcome("AAA", day, 100.01, 95), "expired")
            screen.history["AAA"] = (day, bars, 0, close-60)
            self.assertEqual([screen.outcome("AAA", d, 100.01, 95) for d in ("2026-12-23", day)], ["both", None])
            # After a restart only the saved result of the last session is left.
            screen.history.clear()
            screen.latest = dict(strategy=dict(review=dict(target=day, candidates=dict(AAA=dict(state="expired"), BBB=dict(state="unknown")))))
            self.assertEqual([screen.outcome(n, day, 100, 95) for n in ("AAA", "BBB", "CCC")], ["expired", None, None])
            self.assertIsNone(screen.outcome("AAA", "2026-12-23", 100, 95))


class ServiceTests(unittest.TestCase):
    def test_saving_reads_new_symbols_and_follows_them(self):
        def row(symbol):
            if symbol == "ZZZZ":
                raise market.UnknownSymbol("none")
            if symbol == "CRDO":
                raise market.FeedError("offline")
            price = 10. if symbol == "MUU" else 100.
            clock = market.market_clock(server.time.time())
            return dict(symbol=symbol, price=price, asOf=clock["close"], day=clock["day"], minutes=[], fetched=0, change=0, signal=None,
                        leveraged=MUU if symbol == "MUU" else None, daily=[[clock["day"], price, price, price, price, 1, price, price, price]])

        with tempfile.TemporaryDirectory() as folder, server.ThreadingHTTPServer((server.HOST, 0), server.Handler) as httpd:
            root = Path(folder)
            httpd.watch, httpd.screen = server.Watch(root, Mock(read=row)), screener.Screener(root/"screen.json")
            httpd.plan, httpd.updates = plan.Plan(root/"plan.json"), httpd.watch.updates
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            day = market.market_clock(server.time.time())["day"]

            def request(route, data=None, headers=None):
                conn = http.client.HTTPConnection(server.HOST, httpd.server_port, timeout=5)
                try:
                    conn.request("GET" if data is None else "POST", route, None if data is None else json.dumps(data),
                                 {"X-Kantu": "watch"} if headers is None else headers)
                    res = conn.getresponse()
                    return res.status, json.loads(res.read())
                finally:
                    conn.close()

            def body(symbol, revision=None, **extra):
                return dict(equity=5000, revision=revision, positions=[dict(dict(symbol=symbol, shares=3, entry=100, stop=90, day=day), **extra)])
            try:
                self.assertEqual(request("/api/plan")[1]["state"], "setup")
                self.assertEqual(request("/api/plan", body("COHR"), {})[0], 403)
                self.assertEqual(request("/api/plan", dict(body("COHR"), equity=10**400))[0], 400)
                status, reply = request("/api/plan", body("ZZZZ"))
                self.assertEqual((status, "ZZZZ" in reply["error"], "ZZZZ" in httpd.watch.names), (400, True, False))
                cursor = httpd.updates.revision
                self.assertEqual(request("/api/plan", body("COHR"))[0], 200)
                self.assertIn("plan", httpd.updates.after(cursor, 0)[1])
                self.assertEqual(httpd.watch.names[-1], "COHR")
                view = request("/api/plan")[1]
                self.assertEqual((view["entered"], view["ready"]), (5000, True))
                self.assertEqual(request("/api/plan", body("COHR"))[0], 409)
                status, _ = request("/api/plan", body("MUU", view["revision"], entry=10, multiple=2))
                self.assertEqual((status, httpd.watch.names[-1]), (200, "MUU"))       # MU was already on the list
                self.assertEqual(request("/api/plan", body("CRDO", view["revision"]+1))[0], 200)      # offline: follow it later
                self.assertFalse(request("/api/plan")[1]["ready"])
                most = market.MAX_SYMBOLS+server.PLAN_SYMBOLS
                own = [n for n in today.NAMES if n not in ("COHR", "CRDO")]
                httpd.watch.edit(own[:most], most)
                status, reply = request("/api/plan", body("COHR", view["revision"]+2))
                self.assertEqual((status, "COHR" in reply["error"], own[0] in reply["error"]), (400, True, True))
                httpd.watch.edit(own[:market.MAX_SYMBOLS])
                self.assertEqual(request("/api/plan", body("COHR", view["revision"]+2))[0], 200)       # a position does not use up the list
                self.assertEqual(request("/api/watchlist", [*own[:market.MAX_SYMBOLS], "COHR"])[0], 200)
                status, reply = request("/api/watchlist", own[:market.MAX_SYMBOLS-1])
                self.assertEqual((status, reply["error"][:4]), (400, "COHR"))
                self.assertEqual(request("/api/watchlist", [*own[:market.MAX_SYMBOLS+1], "COHR"])[0], 400)
                httpd.watch.edit([*own[:24], "COHR"], most)                     # names that sold positions left behind
                self.assertEqual(request("/api/watchlist", [*own[:25], "COHR"])[0], 400)
                self.assertEqual(request("/api/watchlist", [*own[:23], "COHR"])[0], 200)
                httpd.watch.edit([*own[:market.MAX_SYMBOLS], "COHR"], most)
                item = dict(symbol="XYZ", day=day, trigger=1, limit=1, floor=1, shares=1, cost=1, loss=0, lossShare=0, add=False, fund=dict(symbol=None, cost=1, loss=0))
                httpd.plan.data["open"] = [item]
                self.assertEqual([o["symbol"] for o in request("/api/plan")[1]["filled"]], ["XYZ"])
                self.assertEqual(request("/api/plan", dict(dismiss=True, answered=[dict(symbol="XYZ", day=day)]))[0], 200)
                self.assertEqual(request("/api/plan")[1]["filled"], [])
                self.assertEqual(request("/api/plan", dict(leave=True, symbol="XYZ"))[0], 400)
            finally:
                httpd.shutdown()


if __name__ == "__main__":
    unittest.main()
