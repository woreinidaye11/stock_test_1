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
    """Flat at 100 before FIRST, except for the gain that ranks it. Then (open, close) or a close per session."""
    stocks = {}
    for name, (gain, *path) in paths.items():
        bars = {d: (100/(1+gain),)*4 for d in DAYS[:FIRST-20]}
        bars |= {d: (100,)*4 for d in DAYS[FIRST-20:FIRST+1]}
        for i, p in enumerate(path):
            o, c = p if isinstance(p, tuple) else (p, p)
            bars[DAYS[FIRST+1+i]] = (o, max(o, c), min(o, c), c)
        for d in DAYS[FIRST+1+len(path):]:
            bars[d] = (c,)*4 if path else (100,)*4
        stocks[name] = dict(first=DAYS[0], quarters={"2025Q3"}, signals=[], bars=bars)
    return study.Market(stocks, DAYS)


class RoundTests(unittest.TestCase):
    def setUp(self):
        saved = study.SIDE, study.COST
        study.SIDE = study.COST = 0
        self.addCleanup(lambda: (setattr(study, "SIDE", saved[0]), setattr(study, "COST", saved[1])))

    def test_the_four_strongest_of_the_list_are_bought(self):
        market = board(A=(.1, 100), B=(.5, 100), C=(.4, 100), D=(.3, 100), E=(.2, 100), LOW=(.9, 100))
        market.lists["2025Q3"].discard("LOW")
        self.assertEqual(market.ranked(FIRST), ["B", "C", "D", "E", "A"])
        market.prices["B"] = {i: (4.9, 4.9) for i in market.prices["B"]}
        self.assertEqual(market.ranked(FIRST)[:2], ["C", "D"])
        market.first["C"] = DAYS[FIRST+1]                       # not enough history yet
        self.assertEqual(market.ranked(FIRST)[0], "D")
        self.assertEqual(sorted(market.ranked(FIRST, seed=1)), ["A", "D", "E"])
        self.assertEqual(market.ranked(FIRST, seed=1), market.ranked(FIRST, seed=1))

    def test_a_fund_starts_at_the_open_and_resets_daily(self):
        same = {n: (.2, (110, 121), 133.1) for n in "ABCD"}
        doubled, value, last, moves = board(**same).round(FIRST)
        self.assertFalse(doubled)
        self.assertAlmostEqual(value, (1.42/1.2)*1.2)           # 21% on the day less the 10% before the purchase, then 10%
        self.assertEqual((last, len(moves)), (FIRST+sprint.SESSIONS, 4*sprint.SESSIONS))

    def test_a_double_is_sold_at_the_next_open(self):
        path = {n: (.2, 120, 180, (162, 300)) for n in "ABCD"}      # bought at 120, +50% is a double, then the open is 10% lower
        doubled, value, last, _ = board(**path).round(FIRST)
        self.assertEqual((doubled, last), (True, FIRST+3))
        self.assertAlmostEqual(value, 2*.8)

    def test_the_floor_sells_everything_at_the_next_open(self):
        path = {n: (.2, 100, (100, 85), (80, 300)) for n in "ABCD"}            # -30% in the fund, then a gap down
        doubled, value, last, _ = board(**path).round(FIRST)
        self.assertEqual((doubled, last), (False, FIRST+3))
        self.assertAlmostEqual(value, .7*(1+2*(80/85-1)))
        one = board(A=(.5, 100, (100, 50)), B=(.4, 100), C=(.3, 100), D=(.2, 100)).round(FIRST)
        self.assertAlmostEqual(one[1], .75)                     # a quarter of the money is gone, which is above the floor

    def test_costs(self):
        study.SIDE, study.COST = .002, .252
        value = board(**{n: (.2, 100, 100) for n in "ABCD"}).round(FIRST)[1]
        self.assertAlmostEqual(value, .998*.999**sprint.SESSIONS*.998)

    def test_no_gain_left_after_taking_off_the_drift(self):
        path = {n: (.2, 100, *(100*1.01**k for k in range(1, 63))) for n in "ABCD"}
        market = board(**path)
        self.assertGreater(market.round(FIRST)[1], 2)
        self.assertAlmostEqual(market.round(FIRST, drift=.01)[1], .98/.994)       # the first day was flat, 30% of it before the open

    def test_a_year_stops_at_a_double_or_when_half_is_gone(self):
        up = board(**{n: (.2, 100, 150) for n in "ABCD"})
        self.assertEqual(up.year(FIRST)[0], True)
        market = board(A=(.2,), B=(.2,), C=(.2,), D=(.2,))
        calls = []
        market.round = lambda i, seed, drift, start: (calls.append(start), (False, start*.7, i+10, []))[1]
        self.assertEqual(market.year(100), (False, .7*.7))
        self.assertEqual(calls, [1., .7])
        market.round = lambda i, seed, drift, start: (False, start*.9, i+10, [])
        self.assertAlmostEqual(market.year(100)[1], .9**sprint.ROUNDS)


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
            path.write_text("date,open,high,low,close,adj_close,volume\n2025-01-02,10,9,9,10,10,1\n", encoding="utf-8")
            self.assertEqual(study.load(path), ("AAA", None))
            self.assertEqual(study.HISTORY-1, 130)

    def test_quarters(self):
        self.assertEqual([universe.quarter(d) for d in ("2026-01-02", "2026-03-31", "2026-04-01", "2026-12-28")], ["2026Q1", "2026Q1", "2026Q2", "2026Q4"])


if __name__ == "__main__":
    unittest.main()
