"""The record of the picks with made-up days. No network access."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import market
import picks

MON, TUE, WED, THU, FRI = "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"
BEFORE = {f"2026-11-{d:02}": (100, 101, 99, 100) for d in (23, 24, 25, 27, 30)} | {f"2026-12-{d:02}": (100, 101, 99, 100) for d in (1, 2, 3, 4)}


def item(kind="large", **more):
    return dict(dict(key=kind+"|X", kind=kind, symbol="X", part=.25, day=MON, state="planned"), **more)


class RuleTests(unittest.TestCase):
    def test_a_stock_is_held_until_it_closes_over_its_average(self):
        bars = dict(BEFORE, **{MON: (90, 92, 88, None)})
        bought = picks.advance(item(), bars)
        self.assertEqual((bought["state"], bought["paid"], bought["stop"]), ("open", 90, 72))
        bars.update({MON: (90, 92, 88, 89), TUE: (89, 91, 88, 90)})
        self.assertEqual(picks.advance(bought, bars)["state"], "open")
        bars[WED] = (92, 101, 91, 100)
        due = picks.advance(bought, bars)
        self.assertEqual((due["state"], due["sellOn"]), ("sell", THU))
        bars[THU] = (102, 103, 101, None)
        sold = picks.advance(due, bars)
        self.assertEqual((sold["state"], sold["sold"], sold["soldOn"], sold["why"]), ("closed", 102, THU, "rule"))
        self.assertAlmostEqual(sold["net"], 102/90-1-.002, 5)
        self.assertEqual(picks.advance(item(), bars), dict(sold))           # the same in one go, after a week without the service
        self.assertEqual(picks.advance(sold, dict(bars, **{FRI: (1, 1, 1, 1)})), sold)

    def test_a_stock_is_stopped(self):
        bars = dict(BEFORE, **{MON: (90, 91, 89, 90), TUE: (60, 65, 58, 64)})
        sold = picks.advance(item(), bars)
        self.assertEqual((sold["why"], sold["sold"]), ("stop", 60))         # opened under the stop
        bars[MON] = (90, 91, 70, 85)
        self.assertEqual(picks.advance(item(), bars)["sold"], 72)

    def test_a_breakout_is_bought_at_its_level_or_not_at_all(self):
        plan = item("breakout", step=1.5)
        self.assertEqual(picks.advance(plan, {MON: (40, 41.4, 39, None)})["state"], "planned")
        missed = picks.advance(plan, {MON: (40, 41.4, 39, 41)})
        self.assertEqual((missed["state"], missed["level"]), ("missed", 41.5))
        hit = picks.advance(plan, {MON: (40, 42, 39, None)})
        self.assertEqual((hit["state"], hit["paid"]), ("open", 41.5))
        hit = picks.advance(hit, {MON: (40, 42, 39, 41)})
        self.assertEqual((hit["state"], hit["sellOn"]), ("sell", TUE))
        sold = picks.advance(hit, {MON: (40, 42, 39, 41), TUE: (43, 44, 42, None)})
        self.assertAlmostEqual(sold["net"], 43/41.5-1-.001, 5)

    def test_a_fund_follows_the_closes_of_its_index(self):
        index = dict(BEFORE, **{MON: (90, 91, 89, 89), TUE: (95, 101, 95, 101)})
        fund = {MON: (20, 21, 19, 20), TUE: (22, 26, 22, 26), WED: (27, 28, 26, None)}
        sold = picks.advance(item("bounce", symbol="SOXL"), fund, index)
        self.assertEqual((sold["soldOn"], sold["sold"]), (WED, 27))
        self.assertNotIn("stop", sold)
        down = dict(BEFORE, **{MON: (110, 111, 109, 110), TUE: (99, 100, 90, 91)})
        self.assertEqual(picks.advance(item("short", symbol="SQQQ"), fund, down)["soldOn"], WED)

    def test_ten_sessions_are_the_most(self):
        days = [d for d in (f"2026-12-{n:02}" for n in range(7, 24)) if date.fromisoformat(d).weekday() < 5]
        bars = dict(BEFORE, **{d: (90-n, 91-n, 89-n, 90-n) for n, d in enumerate(days)})
        sold = picks.advance(item(), bars)
        self.assertEqual((sold["soldOn"], sold["why"]), (days[10], "rule"))


class RunnerTests(unittest.TestCase):
    """Bought in a weak market: half is sold, the rest runs on."""
    DAYS = {MON: (90, 92, 88, 89), TUE: (89, 91, 88, 90), WED: (92, 101, 91, 100)}

    def test_half_is_sold_and_the_rest_never_falls_under_the_price_paid(self):
        bars = dict(BEFORE, **self.DAYS, **{THU: (102, 102.5, 101, None)})
        half = picks.advance(item(run=True, shares=21), bars)
        self.assertEqual((half["state"], half["half"], half["halfOn"], half["guard"]), ("half", 102, THU, 90))
        self.assertEqual(picks.halves(21), (11, 10))
        bars.update({THU: (102, 102.5, 101, 102), FRI: (95, 96, 85, 86)})
        sold = picks.advance(half, bars)
        self.assertEqual((sold["state"], sold["sold"], sold["why"], sold["soldOn"]), ("closed", 90, "trail", FRI))
        self.assertAlmostEqual(sold["net"], 11/21*(102/90-1)-.002, 5)
        self.assertEqual(picks.advance(item(run=True, shares=21), bars), sold)      # the same in one go

    def test_the_stop_follows_the_best_price(self):
        bars = dict(BEFORE, **self.DAYS, **{THU: (102, 120, 101, 118)})
        half = picks.advance(item(run=True), bars)
        self.assertEqual((half["guard"], half["raisedOn"], half["lastClose"]), (105.6, THU, THU))
        bars[FRI] = (117, 120.2, 110, 112)                      # a new high by a hair is not worth changing an order
        later = picks.advance(half, bars)
        self.assertEqual((later["guard"], later["raisedOn"], later["lastClose"]), (105.6, THU, FRI))
        bars["2026-12-14"] = (104, 106, 103, 105)               # opens under the stop
        sold = picks.advance(later, bars)
        self.assertEqual((sold["sold"], sold["why"]), (104, "trail"))
        self.assertAlmostEqual(sold["net"], .5*(102/90-1)+.5*(104/90-1)-.002, 5)

    def test_a_loss_or_a_single_share_or_a_strong_market_is_sold_at_once(self):
        bars = dict(BEFORE, **self.DAYS, **{THU: (89, 90, 88, 89)})
        self.assertEqual(picks.advance(item(run=True), bars)["state"], "closed")
        bars[THU] = (102, 103, 101, 102)
        for one in (item(), item(run=True, shares=1)):
            self.assertEqual(picks.advance(one, bars)["sold"], 102)
        self.assertFalse(picks.runs("large", "calm") or picks.runs("short", "weak"))

    def test_sixty_sessions_are_the_most(self):
        days = [str(d) for d in (date(2026, 12, 11).fromordinal(date(2026, 12, 11).toordinal()+n) for n in range(100)) if d.weekday() < 5]
        bars = dict(BEFORE, **self.DAYS, **{THU: (102, 103, 101, 102)}, **{d: (102, 103, 101, 102) for d in days})
        sold = picks.advance(item(run=True), bars)
        self.assertEqual((sold["state"], sold["why"], sold["sold"]), ("closed", "rule", 102))
        self.assertGreater(sold["soldOn"], "2027-03-01")

    def test_prices_recalculated_after_a_split(self):
        bars = dict(BEFORE, **self.DAYS)
        held = picks.advance(item(run=True, shares=20), bars)
        small = {d: tuple(x and x/2 for x in v) for d, v in dict(bars, **{THU: (102, 102.5, 101, 102)}).items()}
        half = picks.advance(held, small)
        self.assertEqual((half["paid"], half["shares"], half["half"], half["guard"]), (45, 40, 51, 45))


class RecordTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.local = Path(folder.name)
        self.start = market.session(date.fromisoformat(MON))[0]

    def test_one_pick_a_session_and_only_in_time(self):
        book = picks.Picks(self.local)
        pick = dict(key="large|X", kind="large", symbol="X", part=.25, shares=3)
        self.assertFalse(book.note(pick, MON, self.start+601))
        self.assertTrue(book.note(pick, MON, self.start-3600))
        self.assertFalse(book.note(dict(pick, symbol="Y"), MON, self.start-3000))
        self.assertEqual(picks.Picks(self.local).of(MON)["symbol"], "X")

    def test_the_source_decides_and_the_sums_follow(self):
        book = picks.Picks(self.local)
        book.note(dict(key="large|X", kind="large", symbol="X", part=.25, shares=3), MON, self.start-3600)
        days = dict(BEFORE, **{MON: (90, 92, 88, 89), TUE: (89, 102, 88, 101), WED: (104, 105, 103, 104)})
        def fetch(symbol, interval, period):
            stamps = [market.session(date.fromisoformat(d))[0] for d in sorted(days)]
            rows = [days[d] for d in sorted(days)]
            return dict(meta=dict(regularMarketTime=stamps[-1]+600, regularMarketPrice=104), timestamp=stamps,
                        indicators=dict(quote=[dict(open=[r[0] for r in rows], high=[r[1] for r in rows], low=[r[2] for r in rows],
                                                    close=[r[3] for r in rows], volume=[1]*len(rows))]))
        now = market.session(date.fromisoformat(WED))[0]+600
        self.assertTrue(book.update(now, fetch))
        self.assertFalse(book.update(now, fetch))
        view = book.view()
        self.assertEqual((view["closed"], view["won"], view["rows"][0]["soldOn"]), (1, 1, WED))
        self.assertAlmostEqual(view["account"], .25*(104/90-1-.002), 4)


if __name__ == "__main__":
    unittest.main()
