"""Bigger positions, the broker's limit and the entry ideas of docs/leverage.md. Made-up prices, no network access."""
import random
import unittest
from datetime import date
from types import SimpleNamespace

import account_study
import bounce
import entry_lab as lab
import entry_years
import gear_study as study
import leverage
import market

DAYS = ["2025-01-02"]
while len(DAYS) < 420:
    DAYS.append(str(market.today.after(date.fromisoformat(DAYS[-1]))))


def walk(seed, swing=.012, n=420):
    """day -> (opening, close) of a plain fund and of three times its moves"""
    rng, plain, fund, a, b = random.Random(seed), {}, {}, 100., 50.
    for day in DAYS[:n]:
        gap, move = rng.gauss(0, swing/3), rng.gauss(0, swing)
        opening = a*(1+gap), b*(1+3*gap)
        a, b = opening[0]*(1+move), opening[1]*(1+3*move)
        plain[day], fund[day] = (opening[0], a), (opening[1], b)
    return plain, fund


def flat(*closes, start=40):
    """A quiet stretch, then these closes. Every opening is the close before."""
    values = [100+(i % 2)*.1 for i in range(start)]+list(closes)
    return {d: (values[max(0, i-1)], x) for i, (d, x) in enumerate(zip(DAYS, values))}


class AccountTests(unittest.TestCase):
    def test_without_a_loan_it_is_the_account_of_the_first_card(self):
        dips = {"QQQ": walk(1), "SMH": walk(2)}
        rng = random.Random(3)
        found = {d: [rng.gauss(.01, .04) for _ in range(rng.choice((1, 2)))] for d in DAYS[40::3]}
        rest = dict(signal=dips["QQQ"][0], bills=dict.fromkeys(DAYS, .04), first=DAYS[35])
        for name, share in (("x1", .5), ("calm", .25)):
            curve, note = study.account(dips, found, size=study.CHOICES[name], **rest)
            old = account_study.account(dips, found, rest["signal"], rest["signal"], rest["bills"], share=share, stocks=False, first=DAYS[35])
            self.assertEqual([d for d, _ in curve], [d for d, _ in old])
            for (_, a), (_, b) in zip(curve, old):
                self.assertAlmostEqual(a, b)
            self.assertEqual((note["cut"], note["borrowed"]), (0, 0))

    def run_one(self, closes, tripled, size, **kw):
        plain, fund = flat(*closes), {}
        days = sorted(plain)
        for i, d in enumerate(days):
            fund[d] = (50., 50.) if i < 40 else tripled[i-40]
        return study.account({"A": (plain, fund)}, {}, plain, dict.fromkeys(DAYS, .001), size, first=DAYS[35], fee=0, loan=-.001, **kw)       # bills that just pay their costs, a loan for nothing

    def test_the_broker_lends_no_more_than_a_third(self):
        # Bought at the opening after the fall to 97: double was asked for, 1 / 0.75 is what 75% equity allows.
        closes, prices = (97, 96, 95), [(50, 50), (50, 50), (45, 45)]
        curve, note = self.run_one(closes, prices, study.Size(2., .5, 2., .5, 2.))
        self.assertEqual(note["short"], 1)
        # At 45 the position is worth 1.2 and the equity 0.8667, 0.9 would be needed: a part is sold at the opening.
        self.assertGreaterEqual(note["cut"], 1)
        self.assertAlmostEqual(curve[-1][1], 1-.1*4/3)
        free, note = self.run_one(closes, prices, study.Size(2., .5, 2., .5, 2.), need=.01)
        self.assertEqual((note["cut"], round(free[-1][1], 9)), (0, .8))

    def test_a_forced_sale_locks_the_loss_in(self):
        closes, prices = (97, 96, 95, 94), [(50, 50), (50, 50), (40, 40), (50, 50)]
        held, cut = self.run_one(closes, prices, study.Size(1.25, .25, 1.25, .25, 1.25), need=.01), self.run_one(closes, prices, study.Size(1.25, .25, 1.25, .25, 1.25))
        self.assertAlmostEqual(held[0][-1][1], 1)               # back where it was bought
        self.assertEqual((held[1]["cut"], cut[1]["cut"]), (0, 0))          # 20% lower is exactly the limit at 1.25
        deeper = [(50, 50), (50, 50), (38, 38), (50, 50)]
        self.assertAlmostEqual(self.run_one(closes, deeper, study.Size(1.25, .25, 1.25, .25, 1.25), need=.01)[0][-1][1], 1)
        curve, note = self.run_one(closes, deeper, study.Size(1.25, .25, 1.25, .25, 1.25))
        self.assertGreater(note["cut"], 0)
        self.assertLess(curve[-1][1], 1)

    def test_the_weak_size_is_decided_the_evening_before(self):
        plain, fund = {}, {}
        for i, d in enumerate(DAYS[:260]):
            x = 100+i*.1 if i < 255 else 60.        # over its 200-day average until the crash, under it after that close
            plain[d], fund[d] = (x, x), (x, x)
        size = study.Size(.25, .2, .5, .4, 1.)
        for i, part in ((250, .2), (255, .2), (256, .4)):
            curve, _ = study.account({"A": (plain, fund)}, {DAYS[i]: [.1]}, plain, dict.fromkeys(DAYS, .001), size, first=DAYS[245], last=DAYS[i+2], fee=0)
            self.assertAlmostEqual(curve[-1][1], 1+.1*part)

    def test_in_a_cash_account_a_sale_is_spent_a_session_later(self):
        plain = {d: (100., 100.) for d in DAYS[:60]}
        found = {DAYS[i]: [.1, 0.] for i in (40, 41, 42)}
        run = lambda size, **kw: study.cash_account({"A": (plain, plain)}, found, plain, size, first=DAYS[35], last=DAYS[50], fee=0, **kw)
        # Two halves on day 40 use everything. Sold at the opening of 41, spent again on 42.
        curve, note = run(study.CHOICES["cash"])
        self.assertEqual((note["orders"], note["none"]), (6, 2))
        self.assertAlmostEqual(curve[-1][1], 1.05**2)
        curve, note = run(study.CHOICES["cash"], wait=False)
        self.assertEqual(note["none"], 0)
        self.assertAlmostEqual(curve[-1][1], 1.05**3)
        # Two quarters leave the other half for the next evening.
        curve, note = run(study.CHOICES["calm"])
        self.assertEqual((note["none"], note["smaller"]), (0, 1))        # the gain of the first evening makes the last quarter too large
        self.assertGreater(curve[-1][1], 1.07)

    def test_a_cash_account_never_owes(self):
        dips = {"QQQ": walk(1), "SMH": walk(2)}
        rng = random.Random(3)
        found = {d: [rng.gauss(.01, .04) for _ in range(rng.choice((1, 2)))] for d in DAYS[40::2]}
        for size in (study.CHOICES["cash"], study.Size(1., 1., 1., 1., 9.)):
            curve, note = study.cash_account(dips, found, dips["QQQ"][0], size, first=DAYS[35])
            self.assertGreater(min(v for _, v in curve), .2)
            self.assertGreater(note["none"], 0)
        # With small orders and money that comes back at once it is the account of the first card without interest.
        small = study.Size(.25, .25, .25, .25, 1.)
        curve, _ = study.cash_account(dips, found, dips["QQQ"][0], small, first=DAYS[35], wait=False)
        old, _ = study.account(dips, found, dips["QQQ"][0], dict.fromkeys(DAYS, .001), small, first=DAYS[35], loan=-.001)
        self.assertAlmostEqual(curve[-1][1], old[-1][1], places=2)

    def test_choices_of_the_page(self):
        self.assertEqual(study.CHOICES["x1"], study.Size(.5, .25, .5, .25, 1.))
        self.assertEqual(study.CHOICES["x1.25"], study.Size(.625, .3125, .625, .3125, 1.25))
        shown = study.describe([("2025-03-31", 1.), ("2025-04-10", 2.), ("2025-06-30", 1.5), ("2025-09-30", 3.)], dict(cut=0))
        self.assertEqual([shown[k] for k in ("quarters", "up", "mean", "worst", "deepest", "doubled")], [2, 2, .75, .5, -.25, 1])


class FinancingTests(unittest.TestCase):
    def test_interest_runs_over_the_weekend(self):
        loan = leverage.Financing(1.5, rate=.36)
        self.assertEqual(loan.accrue("2026-12-24"), 0)
        loan.debt = .5
        self.assertAlmostEqual(loan.accrue("2026-12-28"), .5*.36*4/360)
        with self.assertRaises(ValueError):
            loan.accrue("2026-12-24")
        with self.assertRaises(ValueError):
            leverage.Financing(4)

    def lot(self, money, entry, price, left=1.):
        row = SimpleNamespace(opening=price, close=price, adj=1., day="2026-12-28")
        position = SimpleNamespace(entry=entry, left=left, mark=lambda x, factor, fee: left*(x*factor/entry-1))
        return SimpleNamespace(symbol="SOXL", money=money, p=position, initial=SimpleNamespace(adj=1., day="2026-12-24")), {"SOXL": row}

    def test_room_for_a_new_order_and_the_margin(self):
        self.assertEqual(leverage.Financing(1).capacity(1, .4, [], {}), .4)
        self.assertAlmostEqual(leverage.Financing(1.5).capacity(1, 1, [], {}), 1.5)
        capped = leverage.Financing(2, cap=True).capacity(1, 1, [], {})
        self.assertAlmostEqual(capped, 1/(.75+max(leverage.study.FEE.values())/2))
        lot, rows = self.lot(1.25, 50, 50)
        loan = leverage.Financing(1.25)
        loan.inspect("2026-12-28", -.25, [lot], rows, "close")
        self.assertEqual((loan.breaches, round(loan.debt, 6)), ({}, .25))
        lot, rows = self.lot(1.25, 50, 39)          # 22% lower
        loan.inspect("2026-12-29", -.25, [lot], rows, "close")
        self.assertEqual(list(loan.breaches), ["2026-12-29"])
        lot, rows = self.lot(2, 50, 20)
        loan.inspect("2026-12-30", -1, [lot], rows, "close")
        self.assertEqual(loan.depleted, "2026-12-30")


T = market.session(date(2026, 12, 29))[0]


def bars(*rows, volume=1000):
    return {T+i*300: (*r, volume) for i, r in enumerate(rows)}


class EntryTests(unittest.TestCase):
    def read(self, rows, prev=100, **kw):
        return lab.readings(dict(daily=dict(prev=prev), bars=bars(*rows, **kw)), T, T+300*len(rows))

    def test_the_first_touch_of_the_average_price_counts_once(self):
        rows = [(101, 102, 101, 102), (102, 103, 102, 103), (103, 104, 103, 104), (104, 104.2, 101.5, 104), (104, 105, 104, 105), (105, 105.2, 101.2, 105.1)]
        x = self.read(rows)
        self.assertEqual([x[T+n*300].get("first") for n in (3, 4, 5, 6)], [None, True, False, False])
        self.assertAlmostEqual(x[T+1200]["gap"], .01)
        self.assertEqual((x[T+1800]["higher"], x[T+1800]["floor"]), (True, 104))
        self.assertEqual(lab.readings(dict(daily={}, bars=bars(*rows)), T, T+1800), {})
        broken = bars(*rows)
        del broken[T+300]
        self.assertEqual(lab.readings(dict(daily=dict(prev=100), bars=broken), T, T+1800), {})

    def test_each_style_has_its_own_conditions(self):
        calm = dict(move=0., above=True)
        x = dict(price=104, move=.04, vwap=103, above=True, high=104.2, low=102.9, positive=True, red=False, gap=.02, first=True, high15=103.5,
                 back=103.4, wasBelow=False, ratio=1.2, stopLow=102.5, stopHigh=104.3, higher=True, floor=103.6)
        styles = lambda x, q=calm, s=dict(move=.01, above=True), leader=True: [r["style"] for r in lab.setups("X", x, q, s, leader)]
        self.assertEqual(styles(x), ["leader", "gap", "limit"])
        self.assertEqual(styles(x, leader=False), ["gap", "limit"])
        self.assertEqual(styles(dict(x, gap=.01, first=False, higher=False)), [])
        self.assertEqual(styles({k: v for k, v in x.items() if k != "gap"}), [])
        weak = dict(x, move=-.02, above=False, positive=False, red=True, price=98, vwap=98.5, high=98.6, wasBelow=True, stopHigh=98.7)
        row, = lab.setups("X", weak, calm, None, False)
        self.assertEqual((row["side"], row["stop"], row["level"]), ("short", 98.71, None))
        limit = lab.setups("X", x, calm, None, False)[-1]
        self.assertEqual((limit["level"], limit["stop"]), (103.6, 102.49))
        picked = lab.choose([dict(style="gap", lead=.01, symbol="A"), dict(style="gap", lead=.03, symbol="B"), dict(style="short", lead=-.02, symbol="C")], dict(move=-.01, above=False))
        self.assertEqual((picked["gap"]["symbol"], picked["adaptive"]["symbol"]), ("B", "C"))

    def outcome(self, rows, side="long", level=None, stop=98., at=T):
        tape = bars(*rows)
        return lab.outcome(dict(at=at, side=side, level=level, stop=stop), tape, T+300*len(rows))

    def test_orders_wait_five_minutes_and_losses_come_first(self):
        quiet, still = (100, 100.5, 99.5, 100), [(100, 100.4, 99.6, 100.1)]*12
        self.assertEqual(self.outcome([quiet])["status"], "wait")
        self.assertEqual(self.outcome([(100, 100, 97.9, 99), quiet])["status"], "invalid")
        won = self.outcome([quiet, (100, 104.1, 99.9, 104)])
        self.assertEqual((won["status"], won["exit"]), ("target", 104))
        self.assertAlmostEqual(won["net"], .04-lab.COST["long"])
        self.assertEqual(self.outcome([quiet, (100, 104.1, 97.9, 104)])["status"], "stop")
        gap = self.outcome([quiet, quiet, (97, 97.5, 96, 97)])
        self.assertEqual((gap["status"], gap["exit"]), ("stop", 97))
        self.assertEqual(self.outcome([quiet, *still])["status"], "time")
        self.assertEqual(self.outcome([quiet, *still[:5]])["status"], "tracking")
        short = self.outcome([quiet, (100, 100.2, 95.9, 96)], side="short", stop=102.)
        self.assertEqual((short["status"], short["exit"]), ("target", 96))

    def test_a_limit_needs_a_cent_and_lives_for_three_bars(self):
        quiet, above = (100, 100.5, 99.8, 100), (100, 100.4, 99.5, 100)
        self.assertEqual(self.outcome([quiet, above, above, above], level=99.5)["status"], "missed")
        filled = self.outcome([quiet, above, (100, 100.2, 99.49, 100)]+[above]*12, level=99.5)
        self.assertEqual((filled["paid"], filled["hit"]), (99.5, T+600))
        self.assertEqual(self.outcome([quiet, (97.5, 98, 97, 97.5)], level=99.5)["status"], "gap")

    def test_the_years_use_the_first_setup_of_the_day(self):
        rise = [(102+i*.2, 102.3+i*.2, 101.9+i*.2, 102.2+i*.2) for i in range(26)]
        calm = [(100, 100.1, 99.9, 100.05)]*26
        found = entry_years.first("SOXL", "2026-12-29", bars(*rise), bars(*calm), None, (100, 99.9, None))
        self.assertIn("gap", found)
        self.assertEqual(found["adaptive"], found["gap"])
        self.assertEqual(entry_years.first("SOXL", "2026-12-29", bars(*rise), {}, None, (100, None, None)), {})
        calendar = ["2026-12-28", "2026-12-29"]
        self.assertEqual(entry_years.previous({"2026-12-28": {1: (1, 2, 3, 4, 5), 2: (1, 2, 3, 9, 5)}}, "2026-12-29", calendar, {d: i for i, d in enumerate(calendar)}), 9)


if __name__ == "__main__":
    unittest.main()
