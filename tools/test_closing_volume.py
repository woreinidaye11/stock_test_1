"""Late-session timing boundaries. No network or stored market data."""
import unittest

import closing_volume as study


def tape():
    return {m: (10., 11., 100.) for m in range(330,390)}


class ClosingVolume(unittest.TestCase):
    def test_signal_excludes_entry_minute(self):
        bars = tape()
        bars[360] = (100., 1., 100000.)
        self.assertEqual(study.candle(bars,360,5), (1,500.))
        del bars[358]
        self.assertIsNone(study.candle(bars,360,5))

    def test_body_previous_close_and_flat(self):
        bars = tape()
        bars[354] = (10.,12.,5.)
        self.assertEqual(study.candle(bars,360,5,previous=True)[0],-1)
        self.assertEqual(study.candle(bars,360,5)[0],1)
        bars[359] = (10.,10.,10.)
        self.assertEqual(study.candle(bars,360,5)[0],0)

    def test_volume_is_not_the_number_of_up_bars(self):
        bars = tape()
        bars[359] = (10.,9.,5000.)
        self.assertEqual(study.balance(bars,360,1),-1)
        bars[359] = (10.,9.,100.)
        self.assertEqual(study.balance(bars,360,1),1)

    def test_relative_volume_requires_same_time_and_previous_dates(self):
        days = {d:tape() for d in range(11)}
        days[10][355] = (10.,11.,100000.)
        self.assertEqual(study.relative_volume(days,list(range(10)),360,1),500.)
        del days[8]
        self.assertIsNone(study.relative_volume(days,list(range(10)),360,1))
        self.assertIsNone(study.relative_volume(days,list(range(8)),360,1))

    def test_red_switches_fund_and_no_price_after_close(self):
        long = tape()
        short = tape()
        short[366] = (30.,31.,10.)
        short[389] = (28.,28.,10.)
        orders = [(361,1),(366,-1)]
        self.assertEqual(study.trade(orders,{1:long,-1:short},389),[(10.,10.),(30.,28.)])
        self.assertIsNone(study.trade([(390,1)],{1:long},389))
        del short[366]
        self.assertIsNone(study.trade(orders,{1:long,-1:short},389))

    def test_flips_never_see_the_last_close(self):
        bars = tape()
        bars[389] = (100.,1.,20000.)
        self.assertEqual(study.flips(bars,5),[(361,1)])
        bars[384] = (10.,9.,1.)
        self.assertEqual(study.flips(bars,5),[(361,1),(386,-1)])

    def test_overnight_respects_splits_and_does_not_cross_missing_dates(self):
        bars = tape()
        bars[389] = (100.,100.,10.)
        prices = {"fri": ["fri",45,49,48,50], "mon":["mon",49.98,50,49.98,50]}
        self.assertAlmostEqual(study.adjusted_sale("fri","mon",prices,bars),102.)
        self.assertIsNone(study.adjusted_sale("fri","other",prices,bars))
        self.assertIsNone(study.adjusted_sale("mon",None,prices,bars))
        bars[389] = (80.,80.,10.)
        self.assertIsNone(study.adjusted_sale("fri","mon",prices,bars))

    def test_costs_and_empty_session(self):
        self.assertIsNone(study.stats([]))
        s = study.stats([("2026-12-28",1,[(10.,10.01)])], True)
        self.assertEqual(s["grossWin"],100)
        self.assertEqual(s["win"],0)
        self.assertLess(s["netMean"],0)
        self.assertIsNone(s["mean95"])


if __name__=="__main__":
    unittest.main()
