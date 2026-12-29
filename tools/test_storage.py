import random
import unittest

import storage_cycle as cycle
import storage_history as history


def series(closes, wick=.01):
    """Daily bars around the given closes: day, open, high, low, close."""
    rows = []
    for i, c in enumerate(closes):
        start = closes[max(i-1, 0)]
        rows.append([f"{2000+i//250}-{i%250:03}", start, max(start, c)*(1+wick), min(start, c)*(1-wick), c])
    return rows


def path(*steps):
    """Closes that move in straight lines: (value, sessions) pairs."""
    out = [steps[0][0]]
    for value, n in steps:
        out += [out[-1]+(value-out[-1])*(k+1)/n for k in range(n)]
    return out


class SnapshotTests(unittest.TestCase):
    def test_averages_and_activity_do_not_see_the_future(self):
        bars = [(str(i), 10, 12, 8, 10, 15) for i in range(21)]
        bars.append(("21", 10, 12, 8, 9, 30))
        bars.append(("22", 10, 12, 8, 11, 90))
        out = cycle.metrics(bars)
        self.assertEqual(out["21"], cycle.metrics(bars[:-1])["21"])
        self.assertEqual((out["21"]["ratio"], out["21"]["cross"], out["22"]["cross"]), (2, -1, 1))
        self.assertIsNone(out["19"]["ratio"])
        self.assertIsNone(out["19"]["ema21"])

    def test_range_is_even_in_percent_and_grows_with_time(self):
        rng = random.Random(4)
        closes = [100]
        for _ in range(60):
            closes.append(closes[-1]*(1+rng.gauss(0, .03)))
        rows = [(str(i), c, c, c, c, 1) for i, c in enumerate(closes)]
        (a, b), (c, d) = cycle.horizon(rows, 3), cycle.horizon(rows, 22)
        self.assertAlmostEqual(a*b, closes[-1]**2, delta=.03*closes[-1])
        self.assertLess(c, a)
        self.assertGreater(d, b)

    def test_sold_at_the_opening_after_the_first_close_under_the_line(self):
        days = [f"2026-{m:02}-{d:02}" for m in range(3, 13) for d in range(1, 29)]
        level = lambda day: 100+20*(day >= "2026-06-10")-60*(day >= "2026-06-20")+30*(day >= "2026-08-10")-50*(day >= "2026-10-05")
        rows = [(d, level(d)+1, level(d)+2, level(d)-2, level(d), 10) for d in days]
        first, second = cycle.sold(rows)
        self.assertEqual((first[1], first[2], first[3], first[5]), (122, "06-21", 61, 58))
        self.assertEqual((second[1], second[2], second[3], second[5]), (92, "10-06", 41, 38))


class HistoryTests(unittest.TestCase):
    def test_best_of_the_last_n(self):
        rng = random.Random(1)
        values = [rng.randrange(40) for _ in range(300)]
        out = history.place(values, 20, lambda a, b: a <= b)
        self.assertEqual(out[:19], [None]*19)
        for i in range(19, 300):
            self.assertEqual(values[out[i]], min(values[i-19:i+1]))

    def test_signs_of_a_low_use_only_the_past(self):
        rows = series(path((100, 300), (60, 40), (75, 8), (66, 5), (90, 12), (95, 80)))
        whole = history.Stock(rows)
        for kind in (10, 21, 50, "higher"):
            hits = list(history.lows(whole, kind))
            self.assertTrue(hits, kind)
            day = hits[-1][0]
            cut = next(i for i, r in enumerate(rows) if r[0] == day)
            early = list(history.lows(history.Stock(rows[:cut+2]), kind))
            self.assertEqual(early[-1][:2], hits[-1][:2], kind)
            self.assertEqual(early[-1][2:], (None, None, None), kind)

    def test_a_lower_low_counts_as_not_held(self):
        rows = series(path((100, 300), (60, 40), (72, 6), (50, 12), (55, 80)))
        first = next(history.lows(history.Stock(rows), 10))
        self.assertEqual(first[2:4], (False, False))

    def test_counts_the_names_that_do_not_confirm_a_high(self):
        lead = series(path((50, 150), (80, 60)))
        same, behind = series(path((20, 150), (30, 60))), series(path((40, 150), (60, 20), (45, 40)))
        found = list(history.lagging(*(history.Stock(r) for r in (lead, same, behind))))
        self.assertEqual(found[-1][0], 1)
        self.assertEqual(found[0][0], 0)

    def test_what_trades_first(self):
        s = history.Stock([["2000-01-01", 10, 10, 10, 10], ["2000-01-02", 10, 12, 9, 11], ["2000-01-03", 11, 16, 4, 9],
                           ["2000-01-04", 9, 20, 9, 19]])
        self.assertEqual(history.reached(s, 0, 15, 5, 1), 0)
        self.assertEqual(history.reached(s, 0, 11, 5, 3), 1)
        self.assertEqual(history.reached(s, 0, 15, 5, 3), 2)        # both on one day: the bad case counts
        self.assertIsNone(history.reached(s, 0, 30, 1, 9))

    def test_holding_and_the_line_start_at_the_same_opening(self):
        rows = series(path((50, 200), (100, 50), (60, 30), (62, 150)))
        s = history.Stock(rows)
        hold, line = list(history.exits(s)), list(history.exits(s, 21))
        self.assertEqual(len(hold), len(line))
        self.assertLess(hold[0], line[0])


if __name__ == "__main__":
    unittest.main()
