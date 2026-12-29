"""Tests use synthetic bars only, with no account, provider or service dependencies."""
import unittest

import entry_review as review


def rising():
    return {i:(100.,103.,99.,102.,10.) for i in range(0,145,5)}


class EntryReview(unittest.TestCase):
    def test_first_quarter_hour_has_to_close(self):
        bars = rising()
        self.assertFalse(review.confirmed(bars,10,101.))
        self.assertTrue(review.confirmed(bars,15,101.))
        bars[15] = (5.,10.,1.,5.,500000.)
        self.assertTrue(review.confirmed(bars,15,101.))
        del bars[5]
        self.assertFalse(review.confirmed(bars,15,101.))

    def test_touched_but_failed_to_close_and_no_second_chance(self):
        bars = rising()
        bars[20] = (100.,101.5,99.,100.75,10.)
        orders = review.alternatives(bars,20,101.,True)
        self.assertIn("pullback",orders)
        self.assertNotIn("confirm",orders)
        self.assertNotIn("daily",orders)
        self.assertEqual(orders["retry"],(35,100.))

    def test_limit_does_not_fill_at_touch_or_after_expiry(self):
        bars = rising()
        bars[30] = bars[35] = bars[40] = (102.,103.,101.,102.,10.)
        self.assertIsNone(review.limit(bars,30,101))
        bars[40] = (102.,103.,100.99,101.,10.)
        self.assertEqual(review.limit(bars,30,101),(40,101))
        bars[40] = (100.25,103.,100.,101.,10.)
        self.assertEqual(review.limit(bars,30,101),(40,100.25))

    def test_daily_is_independent_of_intraday(self):
        bars = rising()
        r = review.alternatives(bars,0,101,False)
        self.assertEqual(r["confirm"],(20,100.))
        self.assertNotIn("daily",r)
        self.assertNotIn("retry",r)
        self.assertIsNone(review.cyber_limit(bars,False))
        self.assertEqual(review.cyber_limit(bars,True),101.)
        bars[90] = (450,600,300,500,300000)
        self.assertEqual(review.cyber_limit(bars,True),101.)

    def test_no_trade_is_zero_when_comparing_opportunities(self):
        days = [f"2026-12-{i:02d}" for i in range(1,26)]
        bars = rising()
        bars[385] = (102,103,101,102,10)
        prices = {d:(100,101,99,100,123,1) for d in days}
        prices[days[21]] = (101,102,100,101,123,1)
        prices[days[23]] = (100,103,99,102,123,1)
        results = review.compare_entries({days[23]:bars},prices,days)
        self.assertEqual(results["all/next/stop"]["opportunities"],1)
        self.assertEqual(results["all/next/daily"]["n"],0)
        self.assertEqual(results["all/next/daily"]["perOriginal"],0)
        self.assertEqual(review.compare_entries({days[23]:bars},prices,days[:-1]),{})

    def test_same_moves_can_lose_money_both_ways(self):
        pair = review.pair([.001,-.001,.02])
        self.assertEqual(pair["long"]["win"],33.33)
        self.assertEqual(pair["short"]["win"],0)
        self.assertAlmostEqual(pair["long"]["avg"]+pair["short"]["avg"],-.4)


if __name__=="__main__":
    unittest.main()
