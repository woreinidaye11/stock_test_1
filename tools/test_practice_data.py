"""The days behind the quarter on the practice page. No network."""
from datetime import date, timedelta
import json
import unittest

import market
import practice_data
import today


def rows(closes, first="2013-09-02", factor=1.):
    result, d = [], date.fromisoformat(first)
    for c in closes:
        while today.shut(d):
            d += timedelta(1)
        result.append((str(d), c*.99, c*1.02, c*.98, c, factor))
        d += timedelta(1)
    return result


class DataTests(unittest.TestCase):
    def test_every_price_comes_back(self):
        closes = [100+(i % 7)-(i % 3)*2 for i in range(140)]
        fund = rows(closes)
        data = practice_data.build(fund, fund)
        start = next(i for i, r in enumerate(fund) if r[0] >= practice_data.FIRST)-practice_data.BEFORE
        self.assertEqual((data["from"], data["first"], len(data["o"])), (fund[start][0], practice_data.BEFORE, len(fund)-start))
        self.assertTrue(all(len(data[k]) == len(data["o"]) for k in ("gap", "h", "l", "c", "r", "a")))
        last, day = closes[start-1], date.fromisoformat(data["from"])
        for i, row in enumerate(fund[start:]):
            day += timedelta(data["gap"][i])
            self.assertEqual(str(day), row[0])
            for key, price in zip("ohlc", row[1:5]):
                self.assertAlmostEqual(last*(1+data[key][i]/1e4), price, delta=.02)
            last = row[4]
        json.dumps(data, allow_nan=False)

    def test_a_signal_survives_rounding(self):
        closes = [100+i*.1 for i in range(130)]+[100, 90, 85]
        data = practice_data.build(rows(closes), rows(closes))
        self.assertLess(data["r"][-1], 50)
        self.assertEqual(data["a"][-3:], "000")
        self.assertGreaterEqual(data["r"][-5], 50)
        self.assertEqual(data["a"][-5], "1")

    def test_a_missing_day_of_the_index_stops(self):
        fund = rows([100.]*140)
        with self.assertRaises(ValueError):
            practice_data.build(fund, fund[:-1])

    def futures(self, day="2026-12-22", lost=()):
        start = market.session(date.fromisoformat(day))[0]-practice_data.NIGHT*300
        price, result = 28000., []
        for i in range(practice_data.BARS+20):
            close = price+(i % 5-2)*.75
            if i not in lost:
                result.append((start+300*i, price+.25, max(price+.25, close)+1, min(price+.25, close)-.5, close))
            price = close
        return result

    def test_a_night_comes_back(self):
        rows = self.futures()
        night, = practice_data.nights(rows)
        self.assertEqual((night["t"], night["p"], len(night["b"])), (rows[0][0], 4*28000+1, 4*practice_data.BARS))
        last = night["p"]
        for i, (_, o, h, l, c) in enumerate(rows[:practice_data.BARS]):
            gap, body, over, under = night["b"][4*i:4*i+4]
            opening, close = last+gap, last+gap+body
            self.assertEqual([opening/4, (max(opening, close)+over)/4, (min(opening, close)-under)/4, close/4], [o, h, l, c])
            last = close

    def test_lost_bars_stand_still_and_short_nights_are_left_out(self):
        night, = practice_data.nights(self.futures(lost={7, 8}))
        self.assertEqual(night["b"][4*7:4*9], [0]*8)
        self.assertEqual(practice_data.nights(self.futures(lost=set(range(20, 40)))), [])
        self.assertEqual(practice_data.nights(self.futures(lost={0})), [])
        self.assertEqual(practice_data.nights(self.futures("2026-12-24")), [])                  # closes at one o'clock

    def test_the_nights_on_the_page(self):
        text = practice_data.FUTURES.read_text(encoding="utf-8")
        found = json.loads(text[text.index("=")+1:text.rindex(";")])
        self.assertGreater(len(found), 20)
        for night in found:
            self.assertEqual(len(night["b"]), 4*practice_data.BARS)
            self.assertGreaterEqual(min(night["b"][2::4]+night["b"][3::4]), 0)

    def test_the_file_on_the_page(self):
        text = practice_data.TARGET.read_text(encoding="utf-8")
        data = json.loads(text[text.index("{"):text.rindex(";")])
        self.assertGreater(len(data["o"]), 3000)
        self.assertTrue(all(l <= min(o, c) and h >= max(o, c) for o, h, l, c in zip(data["o"], data["h"], data["l"], data["c"])))


if __name__ == "__main__":
    unittest.main()
