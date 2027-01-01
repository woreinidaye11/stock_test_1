"""Decision time, path ordering and separation from the cash selector."""
from datetime import date
import json
import unittest
from unittest.mock import patch

import claude_reports
import hourly
import luk
import luk_replay as replay
import luk_scan
import market
import strategy

DAY = "2026-12-31"
OPEN, CLOSE = market.session(date.fromisoformat(DAY))


def session(sign=1, offset=0):
    first = (100, 100.5, 99.5, 100, 10)
    last = (100, 101.5, 99.8, 101, 20) if sign==1 else (100, 100.2, 98.5, 99, 20)
    return {OPEN+300*i:(o+offset,h+offset,l+offset,c+offset,v)
            for i,(o,h,l,c,v) in enumerate([first]*3+[last])}


def context(**overrides):
    return dict(dict(prev=100, ema9=100, ema21=97, ema50=90, supports=[], resistance=[],
                     extended=False, base=None, high=103, liquid=True, active=True, adr=.04, volume10=600000), **overrides)


def trail():
    t = strategy.previous(DAY)
    rows = []
    for i in range(130):
        rows.append((t,100,102,98,100,1_000_000))
        t = strategy.previous(t)
    return rows[::-1]


class SetupTests(unittest.TestCase):
    def test_only_prior_sessions_can_set_levels(self):
        h = trail()
        self.assertEqual(luk.context(h,DAY), luk.context(h+[(DAY,2,990,1,980,2)],DAY))
        self.assertIsNone(luk.context(h[:-1],DAY))
        self.assertIsNone(luk.context(h[:-5]+h[-4:],DAY))
        self.assertIsNone(luk.context(h[-29:],DAY))

    def test_all_six_shapes(self):
        for pattern, sign, offset, settings in [
            ("pullback",1,0,dict(supports=[100])),
            ("base",1,0,dict(base=100.5)),
            ("gap",1,6,{}),
            ("reject",-1,0,dict(resistance=[100])),
            ("climax",-1,4,dict(extended=True)),
            ("trap",-1,0,dict(high=100.2))]:
            with self.subTest(pattern=pattern):
                bars = session(sign, offset)
                r = luk.observe(context(**settings),DAY,bars,session(sign),100,CLOSE)
                self.assertEqual((r["pattern"],r["state"],r["at"],r["side"]),(pattern,"matched",OPEN+1200,sign))
                self.assertAlmostEqual(r["three"],r["price"]+3*(r["price"]-r["stop"]))

    def test_first_decision_is_frozen_and_must_be_closed(self):
        bars = session()
        def obs(t):
            return luk.observe(context(base=100.3),DAY,bars,bars,100,t)
        self.assertEqual(obs(OPEN+1199)["state"],"waiting")
        first = obs(OPEN+1200)
        bars[OPEN+1200]=(101,200,1,1,800)
        self.assertEqual(first,obs(CLOSE))
        bars.pop(OPEN+300)
        self.assertEqual(obs(CLOSE)["state"],"missing")

    def test_priority_does_not_hide_low_volume_or_countertrend_patterns(self):
        bars=session()
        def observe(**settings):
            return luk.observe(context(base=100.3,**settings),DAY,bars,bars,100,CLOSE)
        self.assertTrue(observe(volume10=500000)["priority"])
        for r in [observe(volume10=499999), observe(active=False), observe(ema21=102)]:
            self.assertFalse(r["priority"])
            self.assertEqual(r["state"],"matched")
        short=session(-1)
        s=luk.observe(context(resistance=[100],ema21=103),DAY,short,short,100,CLOSE)
        self.assertTrue(s["priority"])

    def test_gap_in_watch_even_if_no_reclaim(self):
        bars = session(offset=6)
        bars[OPEN]=(106,110,105,106,10)
        bars.update({OPEN+300*i:bars[OPEN+600] for i in range(4,12)})
        r = luk.observe(context(),DAY,bars,bars,100,CLOSE)
        self.assertEqual((r["state"],r["openHigh"],r["gapWatch"]),("none",110,True))
        self.assertNotIn("cleared",r)

    def test_limits_and_qqq_are_not_silent_rejections(self):
        bars = session()
        def check(q,liquid=True):
            return luk.observe(context(base=100.2,liquid=liquid),DAY,bars,q,100,CLOSE)["state"]
        self.assertEqual(check({}),"index")
        self.assertEqual(check(session(-1)),"against")
        self.assertEqual(check(bars,False),"illiquid")
        bars[OPEN]=(100,101,97,100,12)
        self.assertEqual(check(bars),"wide")

    def test_late_and_etf_excluded_but_watch_and_quiet_rallies_included(self):
        template = dict(stock=True, month=-8, change=.2, turnover=90_000_000)
        rows = [dict(template, symbol="MU"), dict(template, symbol="HBM", watch=True, turnover=0),
                dict(template, symbol="SOXL",stock=False), dict(template, symbol="OLD",lag=True)]
        self.assertEqual(set(luk_scan.candidates(dict(rows=rows))),{"MU","HBM"})

    @patch("luk_scan.read_symbol")
    def test_data_shortage_and_quota_do_not_invent_a_match(self, read):
        report=dict(day=DAY,kind="补扫",rows=[dict(symbol="HBM",stock=True,watch=True,close=90)])
        read.return_value=(context(),session())
        result=luk_scan.review(report,CLOSE,{}, {})
        self.assertTrue(result["replay"])
        self.assertEqual(result["rows"][0]["state"],"daily")
        read.side_effect=market.RateLimited("limit")
        result=luk_scan.review(report,CLOSE,{}, {})
        self.assertTrue(result["limited"])
        self.assertFalse(result["rows"])


class ExitTests(unittest.TestCase):
    def setUp(self):
        self.s=dict(at=OPEN,side=1,stop=99,price=100,three=103,ema9=95)
        self.fill=dict(paid=100,time=CLOSE-300)
        self.bars={CLOSE-300:(100,101,99.5,100,20)}

    def test_delay_and_unavailable_or_invalid_prices(self):
        b=session()
        def state(t=CLOSE):
            return luk.entry(self.s,b,t)["status"]
        self.assertEqual(state(OPEN+299),"delay")
        self.assertEqual(state(OPEN+300),"pending")
        self.assertEqual(state(),"filled")
        b[OPEN+300]=(104,105,103,103,10)
        self.assertEqual(state(),"cancelled")
        b.pop(OPEN+300)
        self.assertEqual(state(),"missing")
        b[OPEN]=(100,104,99.5,103,10)
        self.assertEqual(state(),"extended")
        b[OPEN]=(100,104,98,103,10)
        self.assertEqual(state(),"invalid")

    def test_gaps_and_unordered_stop_target(self):
        self.bars[CLOSE-300]=(100,108,98,106,100)
        self.assertAlmostEqual(replay.path_return(self.s,self.fill,self.bars,DAY,[],"scale"),-.012)
        self.bars[CLOSE-300]=(100,101,99.5,100,20)
        future=[("2027-01-04",90,91,89,90,100)]
        self.assertAlmostEqual(replay.path_return(self.s,self.fill,self.bars,DAY,future,"hold"),-.102)
        self.assertIsNone(replay.path_return(self.s,self.fill,{},DAY,future,"day"))

    def test_partial_exit_and_short_cover(self):
        self.bars[CLOSE-300]=(100,106,99.5,104,100)
        future=[("2027-01-04",98,99,95,98,100)]
        self.assertAlmostEqual(replay.path_return(self.s,self.fill,self.bars,DAY,future,"scale"),
                               (.15*3+.15*5-.70*2)/100-luk.COST)
        self.bars[CLOSE-300]=(100,100.5,95,96,20)
        self.assertAlmostEqual(replay.path_return(dict(self.s,side=-1,stop=101),self.fill,
                                                  self.bars,DAY,future,"hold"),.02-luk.COST)

    def test_published_stats_are_internally_consistent(self):
        results=json.loads((replay.ROOT/"luk-results.json").read_bytes())
        for group in ("full","early","late"):
            b=results[group]
            self.assertEqual(sum(v["n"] for v in b["patterns"].values()),b["day"]["n"])
            self.assertEqual(b["active"]["n"],b["activeShort"]["n"]+b["activeLong"]["n"])
            self.assertEqual(b["activeTrend"]["n"],b["trendShort"]["n"]+b["trendLong"]["n"])
            self.assertEqual(len({v["n"] for v in b["paired"].values()}),1)
            self.assertAlmostEqual(b["active"]["avg"]-b["activeStress"]["avg"],luk.COST)

    def test_cash_replay_skips_shorts_and_caps_exposure(self):
        long=dict(day=DAY,dayNet=.01,paid=100,stop=98.6,side=1)
        result=replay.cash_sample([long,dict(long,side=-1)],.003)
        self.assertEqual(result["n"],1)
        self.assertAlmostEqual(result["avg"],13/7000)
        result=replay.cash_sample([dict(long,stop=99.99)],.005)
        self.assertAlmostEqual(result["avg"],69/7000)

    def test_reload_before_mover_lists_existed(self):
        import strength
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as td:
            folder=Path(td)/"strength"
            folder.mkdir()
            slot=OPEN+300
            strength.save(folder/"history.json",[dict(slot=slot)])
            strength.save(folder/"checks.json",dict(slot=slot,luk=dict(planned=0)))
            strength.save(folder/f"{slot}.json.gz",dict(rows=[dict(stock=True,symbol="HBM",change=13)]))
            scanner=strength.Scanner(folder.parent,None)
            self.assertTrue(scanner.upgrade_luk)
            self.assertIn("HBM",luk_scan.candidates(scanner.latest))


class ReportTests(unittest.TestCase):
    def test_only_timely_decisions_are_frozen_then_reviewed_even_after_removal(self):
        signal = luk.observe(context(base=100.4),DAY,session(),session(),100,OPEN+1200)
        signal["symbol"]="HBM"
        study=dict(replay=False,rows=[signal],limited=False)
        log={}
        at=signal["at"]
        self.assertEqual(luk_scan.audit(DAY,study,log,{},at+300),[])
        self.assertEqual(luk_scan.audit(DAY,dict(study,replay=True),log,{},at+1),[])
        luk_scan.audit(DAY,study,log,{},at+60)
        signal.update(price=200)
        luk_scan.audit(DAY,study,log,{},at+75)
        self.assertEqual(log["HBM"]["price"],101)
        bars={t:(101,102,100.5,101.5,1000) for t in range(at,CLOSE,300)}
        bars[at+600]=(95,97,94,96,500)
        final=luk_scan.audit(DAY,dict(study,rows=[]),log,{"HBM":bars},CLOSE+120)
        self.assertEqual(final[0]["outcome"],"stop")
        self.assertAlmostEqual(final[0]["net"],-6/101-luk.COST)
        self.assertEqual(luk_scan.audit(DAY,study,log,{},CLOSE+300),final)

    def test_missing_close_is_never_scored_as_flat(self):
        record=dict(symbol="MU",at=OPEN+1200,outcome="pending",stop=99,side=1,three=103)
        result=luk_scan.audit(DAY,dict(replay=True,limited=True),{"MU":record},{},CLOSE+100)
        self.assertEqual(result[0]["outcome"],"missing")
        self.assertNotIn("net",result[0])

    def test_recap_uses_fixed_label_only_for_the_first_hour(self):
        slot=OPEN+3600
        row=dict(symbol="HBM",pattern="gap",state="matched",side=1,at=slot-600,private="SECRET")
        report=dict(day=DAY,slot=slot,kind="盘中",updated=slot+10,
                    rows=[dict(symbol="HBM",change=6.,stamp=slot,stock=True)],
                    luk=dict(rows=[row],finish=slot,through=slot))
        self.assertIn("首小时复盘 HBM 跳空回收", hourly.digest(report,DAY,slot))
        scan=claude_reports.cross_sector(report,dict(day=DAY,source=slot,kind="hour"),slot+30)
        self.assertNotIn("SECRET",str(scan))
        self.assertEqual(scan["luk"]["rows"][0]["pattern"],"gap")
        report["luk"]["replay"]=True
        self.assertNotIn("首小时复盘",hourly.digest(report,DAY,slot))
        report["luk"]["replay"]=False
        report.update(slot=slot+3600,updated=slot+3620)
        self.assertNotIn("首小时复盘",hourly.digest(report,DAY,slot+3600))
