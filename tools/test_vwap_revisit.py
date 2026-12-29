"""Deterministic research checks. No broker calls, quote sources or local price files required."""
from datetime import date
import unittest

import cash_stop_study as cash
import confirm_study
import market
import vwap_study as vw


def bars(prices):
    return [(i*60,x,x,x,x,1) for i,x in enumerate(prices)]


class VWAP(unittest.TestCase):
    def test_flip_cannot_use_signal_close_as_price(self):
        index = bars([101,99,98,103,101])
        signals = vw.switches(index,[100]*5,1,4)
        self.assertEqual(signals,[(1,1),(2,-1)])
        funds = {1:bars([10,12,11,14,15]),-1:bars([8,9,10,11,12])}
        self.assertEqual(vw.fills(signals,funds,4),[(12,11),(10,12)])
        self.assertEqual(vw.switches(index,[100]*5,1,4,1),[(2,1),(3,-1)])

    def test_ties_and_last_bar(self):
        self.assertEqual(vw.switches(bars([100,99,100,101]),[100]*4,1,3),[(2,-1)])
        self.assertEqual(vw.switches(bars([100,99,100,101]),[100]*4,1,3,keep_ties=False),[(1,1),(2,-1)])

    def test_one_cent_is_charged_on_each_fund(self):
        trades = [(10,10),(50,50)]
        self.assertAlmostEqual(vw.payout(trades,.01,1),9.99/10.01*49.99/50.01-1)
        self.assertEqual(vw.payout(trades,0),0)
        self.assertLess(vw.small_account(trades,1),vw.small_account(trades,.35))
        self.assertEqual(vw.small_account([],1),0)

    def test_signals_are_fixed_by_earlier_data(self):
        up = bars([100+i/10 for i in range(30)])
        a = vw.signals(up,confirm_study.averages(up),1)
        b = up+bars([50]*50)
        after = vw.signals(b,confirm_study.averages(b),1)
        self.assertEqual(a["direction"],(30,1))
        self.assertEqual(after["direction"],a["direction"])
        self.assertEqual(after["aligned"],a["aligned"])
        self.assertNotIn("direction",vw.signals(up[:-1],confirm_study.averages(up[:-1]),1))

    def test_retest_uses_prior_vwap_and_completed_low(self):
        data = bars([100]+[101]*29)
        data[-1] = (29*60,101,102,99,101,1)
        self.assertEqual(vw.signals(data,[100]*30,1)["retest"],(30,1))
        data[-1] = (29*60,101,102,101,101,1)
        self.assertNotIn("retest",vw.signals(data,[100]*30,1))

    def test_fund_stop_pays_the_opening_gap(self):
        index = bars([100,101,102,103,105])
        fund = bars([50,52,45,47,51])
        self.assertEqual(vw.one_trade((1,1),index,{1:fund},4,100,0),[(52,45)])
        self.assertEqual(vw.one_trade((1,1),index,{1:fund},1,100,0),[])

    def test_close_below_vwap_exits_at_next_open_without_reversing(self):
        index = bars([100,102,101,101,104,106])
        fund = bars([50,52,52,53,54,55])
        self.assertEqual(vw.one_trade((1,1),index,{1:fund},5,100,0,[100,100,103,100,100,100],1),[(52,53)])

    def test_no_duplicate_or_partial_sessions(self):
        day = "2026-12-28"
        start = market.session(date.fromisoformat(day))[0]
        data = [(start+300*i, 10,11,9,10,1) for i in range(78)]
        self.assertTrue(vw.complete(day,data,5))
        self.assertFalse(vw.complete(day,data[:-1],5))
        data[-1]=data[-2]
        self.assertFalse(vw.complete(day,data,5))

    def test_paired_month_interval_refuses_tiny_sample(self):
        row = {"trend":(1,.01),"rule":(1,.012)}
        series = [(f"2025-{i:02}-03",row) for i in range(1,13)]
        self.assertIsNone(vw.paired_interval(series[:11],"rule"))
        self.assertEqual(vw.paired_interval(series,"rule"),[20.,20.])


def session(orders=(), buy=(), sell=(), prices=None, up=True):
    return cash.Session("day",up,0.,buy,sell,prices or {},orders)


class Account(unittest.TestCase):
    def test_both_eligible_even_if_second_does_not_cross(self):
        first = cash.Order(.9,1.2)
        left,mark,pending = cash.reserve((first,None),1.,1.)
        self.assertEqual((left,mark,pending),(.5,.45,.6))
        self.assertEqual(cash.reserve((first,first),1.,1.),(0.,.9,1.2))
        self.assertEqual(cash.reserve((None,None),1.,1.),(1.,0.,0.))

    def test_daily_high_decides_fill_not_reservation(self):
        series = [("a",11,11,10,11,1),("b",10,11,9,10,1),("c",10,10.99,9,10,1),("d",12,12,11,11,1)]
        self.assertIsNone(cash.candidates(series,1,.001)["c"])
        series[2] = ("c",10,11,9,10,1)
        order = cash.candidates(series,1,.001)["c"]
        self.assertAlmostEqual(order.next_open,12/11-.001)
        self.assertAlmostEqual(order.close,10/11-.0005)

    def test_20_percent_close_can_exit_much_worse(self):
        seq = [session(),session((cash.Order(.79,.62),)),session(),session()]
        self.assertEqual(cash.attempt(seq,"full",0,2),(.79,.62,1))
        self.assertEqual(cash.statistics([(.79,.62,1)])["worst"],-38)

    def test_double_close_and_realized_amount_are_separate(self):
        seq = [session(),session((cash.Order(2.05,1.6),)),session()]
        result = cash.statistics([cash.attempt(seq,"full",0,1)])
        self.assertEqual(result["target"],100)
        self.assertEqual(result["realizedDouble"],0)
        with self.assertRaises(ValueError):
            cash.attempt(seq,"full",0,2)

    def test_total_cap_is_shared_between_dips_and_orders(self):
        seq = [session(),session((cash.Order(2,2),),("a","b"),prices={"a":(10,11),"b":(10,11)}),
               session(prices={"a":(10,10),"b":(10,10)})]
        mark,exit_value,_ = cash.attempt(seq,"earned",0,1,fee=0)
        self.assertAlmostEqual(mark,1.05)
        self.assertEqual(exit_value,1.)

    def test_scale_up_uses_yesterday_and_does_not_double_count_overnight(self):
        seq = [session(),session((cash.Order(1.25,1.2),)),session((cash.Order(1.,1.1),)),session()]
        mark,sold,_ = cash.attempt(seq,"earned",0,2)
        self.assertAlmostEqual(mark,1.1)
        self.assertAlmostEqual(sold,1.21)
        self.assertEqual(cash.limits("earned",1.09,True)[2],.5)
        self.assertEqual(cash.limits("trend",1.2,False)[2],.5)

    def test_flat_start_does_not_inherit_an_open_trade(self):
        seq = [session(),session(buy=("a",),prices={"a":(10,10)}),session(prices={"a":(11,9)}),
               session(prices={"a":(8,8)})]
        self.assertEqual(cash.attempt(seq,"full",1,1),(1.,1.,1))


if __name__=="__main__":
    unittest.main()
