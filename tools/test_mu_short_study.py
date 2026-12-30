"""Regression cases for the 11:55 MU study. No remote data required."""
import unittest
from unittest.mock import patch

import mu_short_study as study
import mu_review
import parallel


class StudyTests(unittest.TestCase):
    def test_review_uses_final_price_and_no_delayed_stops(self):
        d="2026-12-29"
        start,close=parallel.session(d)
        raw={"meta":{"regularMarketTime":close,"regularMarketPrice":11.65}}
        self.assertEqual(mu_review.price(raw,{},d),11.65)
        self.assertIsNone(mu_review.price(raw,{},"2026-12-28"))
        bars=[(start-60,12,12,11,12,100),(start,12,12,11.9,11.95,100),
              (start+60,11.95,12,11.89,12,0),(close,12,12,11,12,50)]
        with patch("market.candles",return_value=bars):
            tape=mu_review.minute_tape(raw,d)
        self.assertEqual(len(tape),390)
        self.assertEqual(tape[0],(11.9,12,11.95))
        self.assertIsNone(tape[1])
        self.assertIsNone(tape[-1])

    def test_review_keeps_all_occurrences_and_does_not_use_tomorrow(self):
        d="2026-12-29"
        start,close=parallel.session(d)
        bars={t:(105,106,103,104,100) for t in range(start,close,300)}
        data={s:dict(bars=bars,daily=dict(bias="mixed",prev=100)) for s in study.SYMBOLS}
        def sample(s,q,t,rel):
            if t not in (start+1800,start+2100):
                return {}
            return dict(end=t,price=104,lead=-1,ratio=2,daily=dict(bias="mixed",prev=100,slow=101,fast=102),
                        short=dict(level=108,status="held",score=75,why=["日线方向不符"]))
        with patch("multiframe.study",side_effect=sample):
            result=mu_review.review(d,data,{"MU":105,"MUU":10},[(10,11,10)])
        self.assertEqual(len(result["records"]),2)
        for r in result["records"]:
            self.assertEqual(r["status"],"missed")
            self.assertIsNone(r["limitNet"])
            self.assertAlmostEqual(r["net"],-.002)

    def test_75_is_not_a_probability_or_a_unique_setup(self):
        short = dict(score=75,why=["日线方向不符"],status="held")
        row = dict(short=short,daily=dict(prev=746,slow=758,fast=767,bias="mixed"))
        self.assertEqual(study.snapshot(row),"same")
        row["daily"].update(prev=780,fast=750)
        self.assertEqual(study.snapshot(row),"mixed")
        row["daily"].update(prev=780,fast=767,bias="up")
        self.assertEqual(study.snapshot(row),"up")
        self.assertIsNone(study.snapshot(dict(row,short=dict(short,why=["5分钟量比不足"]))))
        self.assertIsNone(study.snapshot(dict(row,short=dict(short,why=short["why"]+["15分钟结构未确认"]))))
        self.assertIsNone(study.snapshot(dict(row,short=dict(short,score=65))))
        self.assertIsNone(study.snapshot({}))

    def test_sector_split_scale(self):
        for raw,factor in [(100,1),(300,3),(900,9)]:
            self.assertEqual(study.normalize("SOXX",raw,100.5),factor)
        self.assertIsNone(study.normalize("SOXX",400,100))
        self.assertIsNone(study.normalize("MU",300,100))

    def test_short_waits_and_pays_the_spread_assumption(self):
        data = dict(end=0,short=dict(level=100.001))
        bars = {t:(99,100.01,98,99,50) for t in range(0,3600,300)}
        bars[0]=(103,105,100,101,50)
        bars[3300]=(98,104,96,103,50)
        result = study.observe(bars,data,3600,110)
        self.assertEqual(result["limit"],{})
        self.assertAlmostEqual(result["market"]["day"],1-98/99-.002)
        self.assertAlmostEqual(result["instant"]["overnight"],1-110/103-.002)
        bars[600]=(99,100.02,98,99,50)
        result = study.observe(bars,data,3600,110)
        self.assertAlmostEqual(result["limit"]["day"],1-98/100.01-.002)
        self.assertNotIn("60",result["limit"])
        del bars[300]
        self.assertIsNone(study.observe(bars,data,3600,110))

    def test_same_day_selection_and_missing_limits(self):
        def signal(day,v,taken=True):
            returns = dict(instant={},market={"day":v},limit={"day":v} if taken else {})
            return dict(day=day,returns=returns)
        result = study.stats([signal("1",-.05),signal("1",.10),signal("2",.02,False)])
        self.assertEqual(result["bars"],3)
        self.assertEqual(result["market_day"]["n"],2)
        self.assertEqual(result["market_day"]["pct"],50)
        self.assertEqual(result["limit_day"]["pct"],0)
        self.assertEqual(result["limit_day"]["per"],-2.5)
        self.assertEqual(study.stats([dict(day="1",returns=None),signal("1",.08)])["days"],0)


if __name__=="__main__":
    unittest.main()
