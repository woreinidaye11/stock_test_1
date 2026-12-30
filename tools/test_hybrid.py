from datetime import date
import json
from math import prod
import unittest

import hybrid as h
import hybrid_study as study
import market


DAY = "2026-12-29"
START,CLOSE = market.session(date.fromisoformat(DAY))


def candle(i,o=100,high=101,low=99,c=100,vwap=100,floor=None):
    return START+i*300,(o,high,low,c,1),vwap,floor,False


def day(name,opening=100,close=100,signal=None,fill=None,guard=False,frames=None):
    return study.Session(name,START,opening,close,1,5,frames or [],100 if fill else None,
                         fill,guard,signal,"up",0)


class Frames(unittest.TestCase):
    def test_wilder_uses_overnight_gaps(self):
        rows = [(i,100,101,99,100,100) for i in range(15)]
        self.assertEqual(h.atr(rows),2)
        self.assertIsNone(h.atr(rows[:-1]))
        rows.append((15,110,111,109,110,1))
        self.assertAlmostEqual(h.atr(rows),2+9/14)

    def test_regime(self):
        self.assertIsNone(h.regime([1]*199))
        self.assertEqual(h.regime(list(range(200))),"up")
        self.assertEqual(h.regime(list(reversed(range(200)))),"down")
        self.assertEqual(h.regime([100]*200),"flat")

    def test_structure_needs_three_complete_quarters(self):
        bars = {START+300*i:(100,102,98,101,10) for i in range(10)}
        bars[START+300*8]=(100,100,94,95,50)
        data = list(h.frames(bars,START,START+2999))
        self.assertEqual(len(data),9)
        self.assertTrue(all(f[3] is None for f in data[:8]))
        self.assertEqual(data[-1][3],98)
        self.assertAlmostEqual(data[-1][2],(80*301+50*289)/(3*130))
        del bars[START+300]
        data = list(h.frames(bars,START,START+2700))
        self.assertTrue(data[1][-1])
        self.assertIsNone(data[-1][3])
        self.assertIsNone(data[-1][2])

    def test_five_minute_aggregation_and_holes(self):
        tape = {0:(0,210,220,200,214,4),2:(2,215,225,215,220,2)}
        bars,lost = study.aggregate(tape,1,10,2,START)
        self.assertEqual(lost,8)
        self.assertEqual(bars,{START:(105,112.5,100,110,6)})


class Exit(unittest.TestCase):
    def test_next_open_only_after_two_consecutive_closes(self):
        p = h.Position("two",100,10,100)
        p.advance(candle(0,c=99))
        p.advance(candle(1,c=99,vwap=98))
        self.assertEqual(p.streak,0)
        p.advance(candle(2,c=99))
        p.advance((START+900,None,None,None,True))
        p.advance(candle(4,c=99))
        self.assertFalse(p.pending)
        p.advance(candle(5,c=99))
        self.assertTrue(p.pending)
        self.assertEqual(p.events,[])
        p.advance(candle(6,o=96,low=95))
        self.assertEqual(p.events[0]["at"],START+1800)
        self.assertAlmostEqual(p.realized,-.04)

    def test_break_waits_for_print_not_last_close(self):
        p = h.Position("structure",100,5,100)
        p.advance(candle(8,c=97,low=96,floor=98))
        self.assertEqual(p.left,1)
        p.advance(candle(9,o=92,low=90))
        self.assertEqual(p.left,0)
        self.assertAlmostEqual(p.realized,-.08)

    def test_trail_never_uses_future_high_and_pays_gap(self):
        p = h.Position("atr",100,5,100)
        p.advance(candle(0,high=110,low=96,c=104))
        self.assertEqual((p.left,p.stop),(1,99))
        p.advance(candle(1,o=103,high=103,low=100,c=100))
        self.assertEqual(p.stop,99)
        p.advance(candle(2,o=89,low=88,c=99))
        self.assertAlmostEqual(p.realized,-.11)

    def test_half_sold_once_and_reserved_stop(self):
        p = h.Position("mix",100,5,100)
        p.advance(candle(0,high=111,c=109))
        self.assertEqual((p.left,p.stop),(.5,104))
        p.advance(candle(1,o=110,high=115,low=106,c=109))
        self.assertEqual(p.left,.5)
        p.advance(candle(2,o=108,low=102,high=110))
        self.assertAlmostEqual(p.realized,.07)
        self.assertEqual(len(p.events),2)
        p = h.Position("mix",100,5,100)
        p.advance(candle(0,high=111,low=94,c=100))
        self.assertAlmostEqual(p.realized,-.05)
        self.assertEqual(len(p.events),1)

    def test_first_touch_excluded_and_sale_fills_later(self):
        r = dict(source="breakout",hit=START+60,day=DAY,ref=100,level=100)
        days = [("2026-12-"+str(d),100,101,99,100) for d in range(10,26)]
        bars = {START:(100,110,80,101,50),START+300:(100,101,90,100,2)}
        a = h.review(r,days+[(DAY,100,200,1,150)],bars,START+599)
        self.assertEqual((a["atr"],a["events"]),(2,[]))
        self.assertIsNone(h.outcome(r,a))
        self.assertEqual(h.outcome(dict(r,sold=110),a),.1)
        b = h.review(r,days,bars,START+600)
        self.assertEqual(h.outcome(r,b),-.02)
        b = h.review(r,days,bars,START+900)
        self.assertEqual(b["gaps"],0)
        self.assertIsNone(h.outcome(r,h.review(r,days,{},START+600)))


class Portfolio(unittest.TestCase):
    def test_cash_days_and_overnight_mark(self):
        days = ["a","b","c","d"]
        books = {"SOXL":{d:day(d) for d in days}}
        books["SOXL"]["b"] = day("b",close=108,fill=(START,100))
        books["SOXL"]["c"] = day("c",opening=90)
        curve,closed,pending = study.account(days,books,"base")
        self.assertEqual((len(closed),pending),(1,0))
        self.assertAlmostEqual(curve[1][1],.25*(.08-.0005))
        self.assertAlmostEqual(prod(1+r for _,r in curve),1+.25*(-.10-.001))
        self.assertEqual(study.stats(curve)["flat"],2)
        self.assertEqual(study.stats(curve)["minus"],1)
        self.assertEqual(study.stats(curve)["plus"],0)

    def test_prior_filter_and_available_cash(self):
        a,b = "a","b"
        books = {"SOXL":{a:day(a,signal="buy",fill=(START,100)),b:day(b,opening=101,signal="sell")},
                 "TQQQ":{a:day(a,signal="buy"),b:day(b,opening=103,signal="sell")},
                 "LABU":{a:day(a,fill=(START,100),guard=True),b:day(b,opening=104)}}
        curve,closed,_ = study.account([a,b],books,"base",False)
        self.assertEqual([x[1] for x in closed],["bounce","bounce"])
        self.assertAlmostEqual(prod(1+r for _,r in curve),1.019)
        subset = {"LABU":books["LABU"]}
        self.assertEqual(study.account([a,b],subset,"base")[1],[])
        self.assertEqual(len(study.account([a,b],subset,"base",guard=False)[1]),1)

    def test_unpaired_end_not_reported_as_closed(self):
        s = day("a",close=95,fill=(START,100),frames=[candle(1,low=80)])
        for rule in h.RULES:
            curve,closed,unmatched = study.account(["a"],{"SOXL":{"a":s}},rule)
            self.assertEqual((closed,unmatched),([],1))
            self.assertLess(curve[0][1],0)

    def test_drawdown_includes_first_day_and_threshold_equality(self):
        result = study.stats([("2026-01-02",-.02),("2026-01-05",.02),("2026-01-06",0)])
        self.assertEqual((result["plus"],result["minus"],result["flat"]),(1,1,1))
        self.assertEqual(result["drawdown"],-2)
        self.assertEqual(result["total"],-.04)
        self.assertIsNone(study.interval([("2026-01-02",.02)]))

    def test_published_comparison_uses_equal_samples(self):
        report = json.loads(study.OUTPUT.read_bytes())
        self.assertEqual(report["version"],47)
        for data in report["accounts"].values():
            for runs in data["runs"].values():
                self.assertEqual(set(runs),set(h.RULES))
                for name,r in runs.items():
                    if name!="base":
                        self.assertLessEqual(r["entryDates"],r["different"])
                        self.assertLessEqual(r["better"],r["different"])
                    self.assertEqual(r["days"],data["days"])
                    self.assertEqual(r["trades"]["n"],runs["base"]["trades"]["n"])
                    self.assertEqual(r["trades"]["n"],sum(v["n"] for v in r["regimes"].values()))
                    self.assertLessEqual(r["plus"]+r["minus"]+r["flat"],data["days"])
