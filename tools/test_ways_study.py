"""Hand-checked rounds of the four strongest stocks on made-up prices. No network access."""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import sprint
import universe
import ways_study as study


DAYS = [str(date(2025, 1, 1)+timedelta(n)) for n in range(400)]        # every day is a session here
FIRST = DAYS.index("2025-08-01")


def board(**paths):
    """Around 100 before FIRST, except for the gain that ranks it. Then (open, close) or a close per session."""
    stocks = {}
    for name, (gain, *path) in paths.items():
        bars = {d: (100/(1+gain), 103, 100, 100/(1+gain)) for d in DAYS[:FIRST-20]}
        bars |= {d: (100, 103, 100, 100) for d in DAYS[FIRST-20:FIRST+1]}
        for i, p in enumerate(path):
            o, c = p if isinstance(p, tuple) else (p, p)
            bars[DAYS[FIRST+1+i]] = (o, max(o, c), min(o, c), c)
        for d in DAYS[FIRST+1+len(path):]:
            bars[d] = (c,)*4 if path else (100,)*4
        stocks[name] = dict(first=DAYS[0], quarters={"2025Q3"}, signals=[], bars=bars)
    return study.Market(stocks, DAYS)


class RoundTests(unittest.TestCase):
    def setUp(self):
        saved = study.FEE, study.INTEREST
        study.FEE = study.INTEREST = 0
        self.addCleanup(lambda: (setattr(study, "FEE", saved[0]), setattr(study, "INTEREST", saved[1])))

    def test_the_four_strongest_of_the_list_are_bought(self):
        market = board(A=(.1, 100), B=(.5, 100), C=(.4, 100), D=(.3, 100), E=(.2, 100), LOW=(.9, 100))
        market.lists["2025Q3"].discard("LOW")
        self.assertEqual(market.ranked(FIRST), ["B", "C", "D", "E", "A"])
        market.prices["B"] = {i: (4.9, 4.9) for i in market.prices["B"]}
        self.assertEqual(market.ranked(FIRST)[:2], ["C", "D"])
        market.first["C"] = DAYS[FIRST+1]                       # not enough history yet
        self.assertEqual(market.ranked(FIRST)[0], "D")
        market.prices["D"] = {i: (o, c, .01) for i, (o, c, _) in market.prices["D"].items()}        # a takeover target
        self.assertEqual(market.ranked(FIRST), ["E", "A"])
        self.assertEqual(market.ranked(FIRST, weakest=True), ["A", "E"])
        self.assertEqual(market.ranked(FIRST, seed=1), market.ranked(FIRST, seed=1))

    def test_own_money_first_then_twice_the_account(self):
        path = {n: (.2, (100, 105), 110, 121, 133.1) for n in "ABCD"}
        doubled, value, last, moves, floor = board(**path).round(FIRST)
        # Up 10% at the second close. At the next open the shares double at 121, so the last 10% counts twice.
        self.assertEqual((doubled, floor, last), (False, False, FIRST+sprint.SESSIONS+1))
        self.assertAlmostEqual(value, 1.21+2*(1.331-1.21))
        self.assertEqual(len(moves), 4*(sprint.SESSIONS-1))
        self.assertAlmostEqual(board(**path).round(FIRST, leverage=1.)[1], 1.331)
        self.assertAlmostEqual(board(**path).round(FIRST, leverage=1.5)[1], 1.21+1.5*(1.331-1.21), places=2)

    def test_a_double_is_sold_at_the_next_open(self):
        path = {n: (.2, 100, 150, 150, 200, (180, 300)) for n in "ABCD"}        # enlarged at 150: 3 of stock, 1.5 owed
        doubled, value, last, _, floor = board(**path).round(FIRST)
        self.assertEqual((doubled, floor, last), (True, False, FIRST+5))
        self.assertAlmostEqual(value, 3*180/150-1.5)

    def test_expiry_includes_the_last_overnight_gap(self):
        path = {n: (.2, *([100]*63), (90, 140)) for n in "ABCD"}
        self.assertAlmostEqual(board(**path).round(FIRST)[1], .9)

    def test_missing_open_does_not_change_previous_close_ranking(self):
        market = board(**{n: (.8-i*.1,100) for i,n in enumerate("ABCDE")})
        del market.prices["B"][FIRST+1]
        self.assertEqual(market.ranked(FIRST)[:4], list("ABCD"))
        self.assertAlmostEqual(market.round(FIRST)[1], 1.)

    def test_raised_line_only_after_an_addition_and_exit_can_gap(self):
        market = board(**{n: (.2, 100, 110, (110, 104), (100, 150)) for n in "ABCD"})
        hit, end, j, _, floor = market.round(FIRST, protect=True)
        self.assertEqual((hit, j, floor), (False, FIRST+4, True))
        self.assertAlmostEqual(end, .9)
        self.assertFalse(market.round(FIRST)[4])
        self.assertFalse(market.round(FIRST, protect=True, leverage=1)[4])

    def test_the_floor_sells_everything_at_the_next_open(self):
        path = {n: (.2, 100, (100, 85), (80, 300)) for n in "ABCD"}
        doubled, value, last, _, floor = board(**path).round(FIRST)
        self.assertEqual((doubled, floor, last), (False, True, FIRST+3))
        self.assertAlmostEqual(value, .8)
        one = board(A=(.5, 100, (100, 50)), B=(.4, 100), C=(.3, 100), D=(.2, 100)).round(FIRST)
        self.assertEqual((round(one[1], 6), one[4]), (.875, False))             # an eighth of the money is gone, above the floor

    def test_selling_short_is_the_mirror(self):
        path = {n: (.2, 100, 90, 90, 81) for n in "ABCD"}                       # up 10% at 90, then 2.2 short instead of 0.9
        self.assertAlmostEqual(board(**path).round(FIRST, short=True)[1], 1.1+2.2*.1)
        again = {n: (.2, 100, 90, 90, 60, 60, 40) for n in "ABCD"}              # it is enlarged once, however small it gets
        self.assertAlmostEqual(board(**again).round(FIRST, short=True)[1], 1.1+2.2*(1-40/90))

    def test_costs(self):
        study.FEE, study.INTEREST = .001, .252
        value = board(**{n: (.2, 100, 100) for n in "ABCD"}).round(FIRST)[1]
        # The purchase fee is borrowed, then paid for every day, and selling costs once more.
        self.assertAlmostEqual(value, 1-.001*(1+.001*(sprint.SESSIONS-1))-.001, places=5)

    def test_taking_off_the_average_gain(self):
        path = {n: (.2, 100, *(100*1.01**k for k in range(1, 63))) for n in "ABCD"}
        market = board(**path)
        self.assertGreater(market.round(FIRST)[1], 1.9)
        drift = 1-1/1.01
        self.assertAlmostEqual(market.round(FIRST, drift=drift)[1], (1-.7*drift)*(1-.3*drift), places=6)

    def test_an_attempt_ends_with_a_double_or_too_little_money(self):
        up = board(**{n: (.2, 100, 150, 150, 210) for n in "ABCD"})
        self.assertEqual(up.attempt(FIRST)[0::2], (True, 1))
        market = board(A=(.2,), B=(.2,), C=(.2,), D=(.2,))
        calls = []
        market.round = lambda i, seed, drift, start, leverage: (calls.append(start), (False, start*.82, i+10, [], True))[1]
        doubled, left, rounds = market.attempt(100)
        self.assertEqual((doubled, round(left, 6), rounds, [round(c, 6) for c in calls]), (False, .6724, 2, [1, .82]))
        market.round = lambda i, seed, drift, start, leverage: (False, start*.95, i+10, [], False)
        self.assertEqual(market.attempt(100)[2], sprint.ROUNDS)


class ListTests(unittest.TestCase):
    def test_the_list_of_a_quarter_is_known_before_it_starts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"AAA.csv"
            days = [str(d) for n in range(400) if (d := date(2024, 9, 2)+timedelta(n)).weekday() < 5]

            def write(volume):
                path.write_text("date,open,high,low,close,adj_close,volume\n" + "".join(f"{d},10,11,9,10,10,{volume(d)}\n" for d in days), encoding="utf-8")
            write(lambda d: 5_000_000 if d < "2025-07-01" else 1)
            self.assertEqual(study.load(path)[1]["quarters"], {"2025Q2", "2025Q3"})      # 131 sessions first, then 63-day turnover
            write(lambda d: 4_999_999)
            self.assertEqual(study.load(path)[1]["quarters"], set())
            path.write_text("date,open,high,low,close,adj_close,volume\n2025-01-02,10,9,9,10,10,1\n2025-01-03,10,11,9,10,10,1\n2025-01-06,,,,,,\n", encoding="utf-8")
            self.assertEqual([r[0] for r in study.history(path)], ["2025-01-03"])               # only the impossible bar is lost
            self.assertEqual(study.HISTORY-1, 130)

    def test_quarters(self):
        self.assertEqual([universe.quarter(d) for d in ("2026-01-02", "2026-03-31", "2026-04-01", "2026-12-28")], ["2026Q1", "2026Q1", "2026Q2", "2026Q4"])


if __name__ == "__main__":
    unittest.main()
