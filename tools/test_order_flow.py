import unittest
from unittest.mock import patch

import book_sample
import flow_horizon as horizon
import order_flow as flow
import order_flow_study as study


def minutes(n=16):
    return [[60*i,10,12,8,11,5] for i in range(n)]


class OrderFlowTests(unittest.TestCase):
    def test_quote_immediately_before_the_second(self):
        updates = [(0.2,4,12,-1,(101,10,99,10)),(1.0,4,10,1,(104,12,102,7)),
                   (8.5,1,5,-1,(106,10,104,10))]
        signals,quotes = horizon.seconds(updates)
        self.assertEqual(quotes[1][0],101)
        self.assertEqual(quotes[2][0],104)
        self.assertNotIn(7,quotes)
        self.assertEqual((signals["delta"][0],signals["delta"][1]),(12,-10))

    def test_spread_and_lag_can_erase_directional_gain(self):
        quotes={6:(102,1,100,1),11:(103,1,101,1)}
        marked,net = next(horizon.observations({4:10,5:-500},quotes,5))
        self.assertGreater(marked,0)
        self.assertLess(net,0)
        self.assertAlmostEqual(net,101/102-1)
        summary=horizon.results([(marked,net),(0,-.01)])
        self.assertEqual(summary["hitIfMoved"],100)
        self.assertEqual(summary["win"],0)
        self.assertEqual(summary["moved"],1)
        self.assertEqual(list(horizon.observations({4:10},quotes,5,latency=5)),[])

    def test_price_resistance_uses_only_past_quotes(self):
        quotes={6:(102,1,100,1),11:(102,1,100,1),12:(102,1,100,1),17:(98,1,96,1)}
        self.assertEqual(list(horizon.observations({10:1},quotes,5,mode="confirm")),[])
        marked,net=next(horizon.observations({10:1},quotes,5,mode="resist"))
        self.assertGreater(min(marked,net),0)

    def test_only_complete_minutes_and_flat_denominator(self):
        bars = minutes()
        bars[12][4:] = [9,10]
        bars[13][4:] = [10,15]
        bars[15][4:] = [9,99999]
        p = flow.window(bars,900,5)
        self.assertEqual((p["up"],p["down"],p["flat"],p["total"],p["score"]),(15,10,15,40,12.5))
        self.assertEqual(p["change"],10.)

    def test_no_filling_duplicates_gaps_and_zero_volume(self):
        bars = minutes()
        self.assertIsNone(flow.window(bars[:-2],900,5))
        self.assertIsNone(flow.window(bars+[bars[12]],900,5))
        bars[13][5]=0
        self.assertIsNone(flow.window(bars,900,5))
        bars[13][5]=float("nan")
        self.assertIsNone(flow.window(bars,900,5))

    def test_market_time_and_quote_time(self):
        row = dict(day="2026-12-28",minutes=minutes(),asOf=902)
        clock = dict(open=True,close=1200,day="2026-12-28")
        result = flow.reading(row,clock,961)
        self.assertEqual(result["end"],900)
        self.assertEqual(result["fifteen"]["up"],75)
        self.assertEqual(flow.reading(row,clock,1023),{"state":"stale"})
        self.assertEqual(flow.reading(row,clock,961,True),{"state":"stale"})
        self.assertEqual(flow.reading(row,dict(clock,day="2026-12-29"),961),{"state":"stale"})
        self.assertEqual(flow.reading(row,dict(clock,open=False),961),{"state":"closed"})
        row["minutes"] = row["minutes"][2:]
        self.assertIsNone(flow.reading(row,clock,961)["fifteen"])
        self.assertEqual(flow.reading(row,clock,961)["state"],"ready")

    def test_resting_side_is_opposite_aggressor(self):
        self.assertEqual(book_sample.active(4,-1,100),100)
        self.assertEqual(book_sample.active(5,1,100),-100)
        for kind in (1,2,3,6,7):
            self.assertEqual(book_sample.active(kind,1,100),0)

    def test_queue_uses_both_prices_and_sizes(self):
        book = (12,50,10,30)
        self.assertEqual(book_sample.imbalance(book,(12,40,10,45)),25)
        self.assertEqual(book_sample.imbalance(book,(13,300,11,60)),110)
        self.assertEqual(book_sample.imbalance(book,(11,40,9,200)),-70)

    def test_signal_filter_does_not_retry_or_drop_cost_of_skips(self):
        with patch("order_flow_study.trend.quiet",return_value=False):
            bars = minutes(390)
            self.assertEqual(study.first_signal(bars,10,[.02]*5),(30,1))
        result = study.compare([("2025-01-02",1,minutes(15),[(50,51)]),
                                ("2025-01-03",-1,minutes(15),[(50,52)])])
        self.assertEqual(result["all/base"]["days"],2)
        self.assertEqual(result["all/both"]["days"],1)
        self.assertAlmostEqual(result["all/both"]["netPerOriginal"],
                               result["all/both"]["netMean"]/2,places=3)


if __name__=="__main__":
    unittest.main()
