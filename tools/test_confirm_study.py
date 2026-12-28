"""The replay of two agreeing candles, on made-up minutes."""
from datetime import date
from pathlib import Path
import tempfile
import unittest

import confirm_study as study
import daytrade
import market

DAY = "2026-12-22"
START, CLOSE = market.session(date.fromisoformat(DAY))


def session(after, at=30):
    """Flat until ten, a five-minute rise, a minute above it, and then the given minutes to the close."""
    prices = [100.]*at+[100.1, 100.2, 100.3, 100.4, 100.5, 100.6]
    bars = [(START+60*i, p-.05, p+.05, p-.1, p, 1000) for i, p in enumerate(prices)]
    bars += [(START+60*(len(prices)+i), *b, 1000) for i, b in enumerate(after)]
    last = bars[-1][4]
    return bars+[(START+60*i, last, last, last, last, 1000) for i in range(len(bars), 390)]


class StudyTests(unittest.TestCase):
    def test_same_answer_as_the_dashboard(self):
        bars = session([(100.6, 100.7, 100.5, 100.65)])
        i, stop = study.first(bars, bars, False)
        lines = study.averages(bars)
        row = dict(minutes=[[*b, w] for b, w in zip(bars[:i+1], lines)], asOf=START+60*(i+1))
        live = daytrade.both(row, START)
        self.assertEqual((i, live["five"], live["one"], live["low"]), (35, 1, 1, stop))
        self.assertEqual(daytrade.both(dict(row, minutes=row["minutes"][:-1], asOf=START+60*i), START)["five"], 0)
        self.assertIsNone(study.first(bars, bars, True))                    # an inverse fund needs a falling index
        falling = [(t, 200-o, 200-l, 200-h, 200-c, v) for t, o, h, l, c, v in bars]
        self.assertEqual(study.first(bars, falling, True)[0], 35)
        self.assertIsNone(study.first(falling, falling, False))

    def test_bought_later_and_the_stop_comes_first(self):
        entry = (101, 101.1, 100.95, 101)
        def outcome(*bars, reward=1.5):
            b = session([entry, *bars])
            return study.result(b, 36, 100, reward)                         # risk 1, target 102.5
        cost = (1-daytrade.FEE)/(1+daytrade.FEE)
        self.assertAlmostEqual(outcome((101, 102.6, 101, 102)), 102.5/101*cost-1)
        self.assertAlmostEqual(outcome((101, 102.6, 99.9, 102)), 100/101*cost-1)
        self.assertAlmostEqual(outcome((99, 99.5, 98, 99)), 99/101*cost-1)       # through the stop at the open
        self.assertAlmostEqual(outcome((101, 102.6, 101, 102), reward=None), 102/101*cost-1)
        self.assertIsNone(study.result(session([(99, 101, 99, 101)]), 36, 100, 1.5))

    def test_files_and_modelled_funds(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"index.csv"
            days = [date(2026, 12, 21), date(2026, 12, 22)]
            lines = []
            for k, day in enumerate(days):
                start = market.session(day)[0]
                lines += [(start-60, 1, 1, 1, 1, 5)]+[(start+60*i, 100+k, 101+k, 99+k, 100+k, 10) for i in range(390) if i != 200]
            path.write_text("\n".join(",".join(map(str, x)) for x in lines), encoding="ascii")
            index = study.load(path)
        self.assertEqual({d: len(b) for d, b in index.items()}, {str(d): 390 for d in days})
        self.assertEqual(index[DAY][200][1:], (101, 101, 101, 101, 0))
        up, down = study.modelled(index, 3)[DAY][0], study.modelled(index, -3)[DAY][0]
        for got, expected in ((up, (51.5, 53, 50, 51.5)), (down, (48.5, 50, 47, 48.5))):
            for a, b in zip(got[1:5], expected):
                self.assertAlmostEqual(a, b)
        report = study.run(index, index)
        self.assertEqual((report["sessions"], report["sold_at"]), (2, {}))


if __name__ == "__main__":
    unittest.main()
