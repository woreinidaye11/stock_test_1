from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import exit_desk as desk
import exit_rules as rules
import exit_study
import strategy

DAY = "2026-12-29"
START,CLOSE = rules.session(DAY)
PRIOR = strategy.previous(DAY)
NEXT = rules.next_open(DAY)


def history(n=31):
    day = DAY
    days = []
    for _ in range(n):
        day = strategy.previous(day)
        days.append((day,100,103,97,100,10))
    return list(reversed(days))


def tape():
    return {t:(100,101,99,100,10) for t in range(START,CLOSE,300)}


def context():
    return rules.context(history(),tape(),DAY,START+1200)


def source(at=START+1215):
    row = dict(day=DAY,price=100,asOf=at,minutes=[],daily=history()+[(DAY,100,101,99,100,1)])
    return desk.frame(row,dict(bars=tape()),at)


class Mechanics(unittest.TestCase):
    def test_no_lookahead(self):
        bars = tape()
        bars[START+1200] = (100,200,5,140,500)
        d = history()+[(DAY,100,200,5,150,500)]
        ctx = rules.context(d,bars,DAY,START+1499)
        self.assertEqual(ctx,context())
        self.assertEqual(ctx["ema"],{"9":100,"21":100})
        self.assertEqual(ctx["pivots"]["day"],[99,101])
        self.assertEqual(ctx["pivots"]["prior"],[97,103])

    def test_finished_quarter_does_not_slide(self):
        bars = tape()
        bars[START+900] = (100,102,98,100,500)
        ctx = rules.context(history(),bars,DAY,START+1200)
        self.assertEqual(rules.design(ctx,"pullback",100)["stop"],98.99)
        self.assertEqual(rules.design(ctx,"short",100,anchor="5")["stop"],102.01)
        self.assertEqual(rules.design(ctx,"trend",100)["stop"],97.99)
        self.assertEqual(rules.design(ctx,"trend",100)["trail"],9)
        self.assertEqual(rules.design(ctx,"pullback",100)["trail"],21)

    def test_pivot_rounding_and_inputs(self):
        ctx = context()
        ctx["pivots"]["prior"]=[223.17999267578125,246]
        self.assertEqual(rules.design(ctx,"bounce",228,anchor="prior")["initial"],223.17)
        for mode,entry,stop in (("short",100,99),("trend",100,101),("long",100,99),
                                ("trend",True,1),("trend",100,float("nan")),("bounce",50,None)):
            with self.assertRaises(ValueError):
                rules.design(ctx,mode,entry,stop)
        with self.assertRaises(ValueError):
            rules.design(ctx,"breakout",110,100,trigger=115)

    def test_risk_budget(self):
        s = rules.sizing(159.10,157.81,7000,.3)
        self.assertEqual((s["budget"],s["limit"],s["loss"]),(21,16,20.64))
        self.assertTrue(rules.sizing(100,102,7000,.3,11)["over"])
        self.assertEqual(rules.sizing(100,99.99,7000,.3)["limit"],70)
        self.assertEqual(rules.sizing(100,99.90,7000,.1)["limit"],70)
        self.assertEqual(rules.sizing(100,50,7000,.1)["shares"],0)
        for q in (0,True,3.2,-4):
            with self.assertRaises(ValueError):
                rules.sizing(101,100,7000,.3,q)

    def test_only_open_gap(self):
        days = history()
        days[-1]=(PRIOR,90,93,88,92,5)
        c = rules.context(days,{},DAY,START)
        self.assertIn(("下跳缺口上沿",97),c["levels"])
        days[-1]=(PRIOR,90,97,88,92,5)
        self.assertNotIn(("下跳缺口上沿",97),rules.context(days,{},DAY,START)["levels"])

    def test_partial_then_gap(self):
        p = rules.design(context(),"bounce",99,97)
        self.assertEqual([v["price"] for v in p["targets"]],[100,103])
        rules.bar(p,START,(99,101,98,101,5))
        self.assertEqual(p["left"],.5)
        rules.bar(p,START+300,(94,104,92,99,10))
        self.assertEqual((p["events"][-1]["price"],p["left"]),(94,0))
        self.assertAlmostEqual(p["realized"],-2/99)

    def test_short_levels_and_reverse_stop(self):
        p = rules.design(context(),"short",100,102)
        self.assertEqual([t["price"] for t in p["targets"]],[99,97])
        rules.bar(p,START,(100,101,96,98,10))
        self.assertAlmostEqual(p["realized"],.02)
        p = rules.design(context(),"short",100,101)
        rules.bar(p,START,(100,102,97,98,10))
        self.assertEqual(p["realized"],-.01)
        p = rules.design(context(),"short",90,92)
        self.assertEqual(p["targets"][0]["price"],84)
        rules.bar(p,START,(95,98,91,94,10))
        self.assertAlmostEqual(p["realized"],-5/90)

    def test_ema_only_tightens_and_never_applies_early(self):
        days = history()+[(DAY,100,112,97,110,10)]
        long = rules.design(context(),"trend",100,95)
        short = rules.design(context(),"short",100,101)
        rules.tighten(long,days,DAY)
        self.assertEqual(long["stop"],95)
        rules.tighten(long,days,"2026-12-30")
        rules.tighten(short,days,"2026-12-30")
        self.assertEqual((long["stop"],short["stop"]),(102,101))
        with self.assertRaises(ValueError):
            rules.tighten(long,days,"2026-12-31")

    def test_fail_close_then_next_open(self):
        p = rules.design(context(),"breakout",101,95,trigger=100)
        rules.bar(p,START,(101,102,98,99,3),98)
        self.assertNotIn("fail",p)
        rules.bar(p,START+300,(100,101,98,99,4),100)
        self.assertTrue(p["fail"])
        self.assertEqual(p["events"],[])
        rules.bar(p,START+600,(96,100,90,99,4),100)
        self.assertEqual((p["events"][0]["price"],p["events"][0]["at"]),(96,START+600))

    def test_breakout_replay_ignores_touch_and_publishes_later_outcome(self):
        row = dict(day=DAY,source="breakout",hit=START+120,ref=100,level=100,sale="2026-12-30")
        b = tape()
        b[START]=(100,130,70,100,5)
        hist = {r[0]:r for r in history()}
        p = rules.replay(row,hist,dict(five=b))
        self.assertEqual(p["events"],[])
        self.assertEqual(rules.comparison(row,p),{})
        self.assertEqual(rules.comparison(dict(row,sold=110,net=.098),p),dict(baseGross=.1,gross=.1))
        b[START+300]=(100,104,95,101,4)
        early = rules.replay(row,hist,dict(five=b))
        self.assertEqual(rules.comparison(row,early),dict(gross=-.0301))
        self.assertIsNone(rules.study_mode(dict(row,hit=None)))

    def test_same_candle_ambiguous_and_time_limit(self):
        row = dict(day=DAY,source="intraday",hit=START+1800,ref=100,stop=98)
        b = tape()
        b[row["hit"]]=(101,107,97,102,5)
        hist = {r[0]:r for r in history()}
        p = rules.replay(row,hist,dict(five=b))
        self.assertEqual((p["left"],p["realized"]),(0,-.02))
        b = {t:(100,100.2,99,100.1,5) for t in b}
        p = rules.replay(row,hist,dict(five=b))
        self.assertEqual(p["events"][-1]["at"],row["hit"]+1800)
        self.assertEqual(p["events"][-1]["reason"],"日内到期")

    def test_holes_pause_then_resume_and_no_double_count(self):
        p = rules.design(context(),"trend",100,97)
        p["cursor"] = START
        b = tape()
        b[START+300]=None
        b[START+600]=(96,105,95,101,5)
        self.assertTrue(rules.advance(p,b,history(),CLOSE))
        self.assertEqual((p["cursor"],p["left"]),(START+300,1))
        b[START+300]=(101,105,98,101,5)
        self.assertEqual(rules.advance(p,b,history(),CLOSE),"")
        rules.advance(p,b,history(),CLOSE)
        self.assertEqual(len(p["events"]),1)
        self.assertEqual(p["realized"],-.04)

    def test_no_skipping_missing_minutes_in_primary_study(self):
        b = {i:(i,100,101,99,100,5) for i in range(4)}
        self.assertFalse(exit_study.five_minutes(b,START,START+300))
        self.assertEqual(exit_study.five_minutes(b,START,START+300,False)[START][-1],20)


class Tracking(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.desk = desk.Desk(self.folder,Mock())
        self.now = START+1215
        self.data = dict(symbol="SOXL",mode="trend",entry=100,qty=10,percent=.3,equity=7000,op="preview")
        self.desk.process({"SOXL":source()},[],self.now)

    def track(self):
        p = self.desk.request(self.data,self.now)
        self.assertFalse(self.desk.items)
        self.desk.request(dict(self.data,op="track",confirmed=[p["day"],p["initial"],p["targets"],p["active"]]),self.now)

    def test_restart_next_full_bar_and_remove(self):
        self.track()
        with self.assertRaises(ValueError):
            self.desk.request(dict(self.data,op="track"),self.now)
        self.assertEqual(self.desk.items[0]["cursor"],START+1500)
        again = desk.Desk(self.folder,Mock())
        f = source(START+1810)
        f["bars"][START+1200] = (100,102,80,101,10)
        again.process({"SOXL":f},[],START+1810)
        self.assertFalse(again.items[0]["events"])
        f = source(START+2110)
        f["bars"][START+1800] = (94,100,88,91,10)
        again.process({"SOXL":f},[],START+2110)
        p = again.snapshot()["plans"][0]
        self.assertEqual(p["realized"],-.06)
        again.request(dict(op="remove",id=p["id"]),START+2200)
        self.assertFalse(desk.Desk(self.folder,Mock()).items)

    def test_stale_and_estimated_never_register(self):
        for changes in ({"entry":None},{"qty":None}):
            with self.assertRaises(ValueError):
                self.desk.request(dict(self.data,op="track",**changes),self.now)
        with self.assertRaisesRegex(ValueError,"延迟"):
            self.desk.request(dict(self.data,op="track"),self.now+200)
        for bad in ([],{},dict(self.data,symbol=["ABC"]),dict(self.data,mode={}),dict(self.data,entry=False)):
            with self.assertRaises(ValueError):
                self.desk.request(bad,self.now)
        for value in (float("nan"),float("inf"),10**700,1e-125):
            with self.assertRaises(ValueError):
                self.desk.request(dict(self.data,equity=value),self.now)
        self.assertFalse(self.desk.items)

    def test_premarket_uses_no_overnight_estimate(self):
        quote = dict(price=100,asOf=CLOSE,day=DAY,minutes=[],daily=history()+[(DAY,100,102,98,100,5)],
                     extra={"night":{"price":60}})
        f = desk.frame(quote,{},NEXT-3600)
        p = desk.prepare(dict(self.data,mode="bounce",entry=None),f,NEXT-3600)
        self.assertEqual((p["entry"],p["initial"],p["cursor"]),(100,97.99,NEXT))
        self.assertTrue(desk.prepare(dict(self.data,mode="intraday"),f,NEXT-3600)["warning"])

    def test_explicit_one_minute_anchor_excludes_unfinished_candle(self):
        q = dict(day=DAY,price=100,asOf=self.now,daily=history(),minutes=[
            [START+1140,100,101,98,100,50,100],[START+1200,100,102,91,100,30,100]])
        f = desk.frame(q,dict(bars=tape()),self.now)
        p = desk.prepare(dict(self.data,anchor="1"),f,self.now)
        self.assertEqual(p["initial"],97.99)

    def test_auto_signal_never_creates_a_manual_record(self):
        rec = dict(symbol="SOXL",source="breakout",day=DAY,label="突破",hit=START+60,ref=100,level=100)
        self.desk.process({"SOXL":source()},[rec],self.now)
        self.assertEqual(self.desk.snapshot()["signals"][0]["initial"],96.99)
        self.assertFalse(self.desk.file.exists())

    def test_bad_file_is_not_destroyed(self):
        self.desk.file.write_text("{",encoding="utf8")
        with self.assertLogs(level="ERROR"):
            bad = desk.Desk(self.folder,Mock())
        with self.assertRaises(ValueError):
            bad.save([])
        self.assertEqual(bad.file.read_text(),"{")
