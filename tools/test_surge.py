from datetime import date
import unittest

import market
import strength
import surge
import surge_study as study


DAY="2026-12-29"
START,END=market.session(date.fromisoformat(DAY))


def read(**kwargs):
    bar=dict(high=106,last=105.5,five=.5,quarter=1.,vwap=103.,end=START+1800)
    bar.update(kwargs)
    return surge.classify(100,bar,START,END)


class SurgeTests(unittest.TestCase):
    def test_never_short_just_because_the_price_rose(self):
        self.assertEqual(read()["pattern"],"trend")
        self.assertEqual(read(high=114)["pattern"],"mixed")
        self.assertEqual(read(quarter=None)["pattern"],"forming")
        self.assertIsNone(read(high=104.99,last=104))
        self.assertIsNone(read(vwap=0))
        self.assertEqual(read(high=105,last=105)["pattern"],"trend")

    def test_failure_needs_both_red_and_lost_vwap_and_drawdown(self):
        params=dict(last=102,five=-.1,quarter=-.2)
        self.assertEqual(read(**params)["pattern"],"failed")
        self.assertEqual(read(**dict(params,quarter=.2))["pattern"],"mixed")
        self.assertEqual(read(**dict(params,five=.1))["pattern"],"mixed")
        self.assertEqual(read(**dict(params,vwap=102))["pattern"],"mixed")
        self.assertEqual(read(**dict(params,last=104.8,vwap=105))["pattern"],"mixed")

    def test_five_minutes_skipped_before_entry_and_exit_in_session(self):
        self.assertEqual((read()["entry"],read()["exit"]),(START+2100,START+3900))
        tail=read(end=END-1800)
        self.assertEqual((tail["section"],tail["entry"],tail["exit"]),("tail",END-1500,END-300))
        self.assertIsNone(read(end=END-600)["entry"])
        self.assertIsNone(read(end=END)["exit"])
        a,b=market.session(date(2026,12,24))
        self.assertEqual(surge.period(b-1800,a,b),"tail")
        self.assertEqual(surge.period(b-600,a,b),"late")

    def test_no_future_candle_changes_an_earlier_label(self):
        bars={START+300*i:(100+i,101+i,100+i,100.9+i,100) for i in range(6)}
        row=dict(close=100,priorDrop=False)
        def mark():
            return strength.inspect_bars(row,bars,DAY,START+1800)["surge"]
        self.assertEqual(mark(),read(last=105.9,vwap=103.1333))
        before=mark()
        bars[START+1800]=(106,230,10,12,10000)
        self.assertEqual(mark(),before)
        del bars[START+300]
        self.assertEqual(strength.inspect_bars(row,bars,DAY,START+1800)["state"],"missing")

    def test_first_signal_frozen_both_directions_and_missing(self):
        book=[]
        signal=read()
        bar=dict(surge=signal,end=signal["end"],last=105.5)
        for seen in (signal["end"]+122,signal["end"]-1):
            surge.update(book,"ABC",bar,{},seen)
        self.assertFalse(book)
        for i in range(2):
            surge.update(book,"ABC",bar,{},signal["end"]+50)
        self.assertEqual(len(book),1)
        bars={signal["entry"]:(100,110,90,105,10),signal["exit"]:(101,110,90,105,10)}
        surge.update(book,"ABC",dict(end=signal["exit"]),bars,signal["exit"])
        self.assertEqual(book[0]["status"],"pending")
        surge.update(book,"ABC",dict(end=signal["exit"]+300),bars,signal["exit"]+300)
        self.assertEqual((book[0]["long"],book[0]["short"]),(.8,-1.2))
        self.assertIsNone(surge.matched({},signal["entry"],signal["exit"]))

    def test_first_event_is_not_replaced_after_a_missing_fill(self):
        bars={t:(105,106,104,105.5,10) for t in range(START,END,300)}
        del bars[START+600]
        signals=list(study.signals(DAY,100,bars))
        self.assertIn((("all","touch"),None),signals)
        self.assertEqual(sum(k==("all","touch") for k,v in signals),1)

    def test_hourly_selection_preserves_sells_and_reversals(self):
        def asset(symbol,price,high):
            return dict(stock=True,symbol=symbol,watch=False,lag=False,price=price,high=high,
                        close=100,turnover=60_000_000,change=price-100,priorDrop=True)
        stocks=[asset(str(i),97,99) for i in range(24)]
        spike=[asset("GAIN",115,115),asset("FADE",96,107)]
        result=strength.shortlist(dict(rows=stocks+spike,picks=[]))
        self.assertEqual(len(result),26)
        self.assertEqual(surge.select(spike),["GAIN","FADE"])
        spike[1]["lag"]=True
        self.assertEqual(surge.select(spike),["GAIN"])

    def test_observation_costs_and_common_denominator(self):
        result=study.stats([("a",.01),("b",.001),("c",None)])
        self.assertEqual((result["n"],result["missing"],result["days"]),(2,1,2))
        self.assertEqual(result["long"]["win"],50)
        self.assertEqual(result["short"]["win"],0)
        self.assertEqual(result["long"]["avg"],.35)
        self.assertEqual(result["short"]["avg"],-.75)
