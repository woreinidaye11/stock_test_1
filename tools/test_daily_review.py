from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import threading

import audit_study
import breakout
import daily_review as audit
import parallel
import strategy

DAY="2026-12-29"
START,CLOSE=parallel.session(DAY)
AFTER="2026-12-30"


def daily(prices):
    result = {}
    key = DAY
    for price in reversed(prices):
        key = strategy.previous(key)
        result[key] = (parallel.session(key)[0],price,price+1,price-1,price,50)
    return result


def bars():
    return {t:(100,102,99,101,50) for t in range(START,CLOSE,300)}


def setup():
    return dict(day=DAY,fund="LABU",step=2,seen=START-3600,level=100,
                hit=START+180,paid=100,detected=START+259)


def data():
    return dict(minutes={START+180:(100,180,30,100,30),START+300:(102,103,97,100,40)},
                five=bars(),close=98)


def sources():
    return SimpleNamespace(
        hot=SimpleNamespace(lock=threading.Lock(),items={},failed=False),
        breakout=SimpleNamespace(lock=threading.Lock(),items={},failed=False),
        classic=Mock(),double=Mock(),trend=SimpleNamespace(days={},failed=False),
        screen=Mock(),updates=Mock(),
        watch=SimpleNamespace(intraday=SimpleNamespace(history={},failed=False),lock=threading.Lock(),names=[],rows={},
                              parallel=SimpleNamespace(ledger=SimpleNamespace(records={}),latest={},cache={})))


def empty():
    s = sources()
    s.screen.snapshot.return_value={}
    s.classic.view.return_value={"rows":[]}
    s.double.view.return_value={}
    return s


class Risk(unittest.TestCase):
    def test_no_same_or_future_session_in_daily(self):
        h = daily([100]*21+[145])
        signal = audit.risk(h,DAY)
        h[DAY] = (START,50,300,1,2,90)
        h[AFTER] = (CLOSE,300,400,1,350,90)
        self.assertEqual(signal,audit.risk(h,DAY))
        self.assertTrue(signal["hot"])
        self.assertAlmostEqual(signal["gain"],.45)
        self.assertIn("高位回撤风险",audit.warnings(signal))
        h.pop(strategy.previous(DAY))
        self.assertEqual(audit.risk(h,DAY),{})
        self.assertTrue(audit.warnings({}))

    def test_drawdown_not_an_entry_or_a_short_confirmation(self):
        signal = audit.risk(daily([100]*21+[77]),DAY)
        self.assertTrue(signal["depressed"])
        self.assertIn("深跌后反弹待确认",audit.warnings(signal))
        self.assertIn("深跌反抽风险",audit.warnings(signal,"short"))
        self.assertEqual(audit.warnings(audit.risk(daily([100]*25),DAY)),[])

    def test_late_vs_timely(self):
        x = setup()
        self.assertFalse(audit.trigger("breakout",x)["late"])
        self.assertTrue(audit.trigger("hot",dict(x,seen=START))["late"])
        self.assertTrue(audit.trigger("hot",dict(x,detected=x["hit"]+241))["late"])

    def test_backfill_is_not_a_timely_warning(self):
        row = audit.trigger("breakout",setup())
        self.assertEqual(audit.risk_timing(row),"missing")
        self.assertEqual(audit.risk_timing(dict(row,checked=START-300)),"prior")
        self.assertEqual(audit.risk_timing(dict(row,checked=CLOSE+901)),"replay")
        self.assertEqual(audit.risk_timing(dict(row,checked=START+181)),"replay")

    def test_cash_hours_and_manual_import(self):
        t = START+1200
        row = audit.note(DAY,"ANT","09:45",158.3,"short",t)
        self.assertTrue(row["late"])
        self.assertEqual(row["hit"],START+900)
        for bad in ("09:07","09:60","11:22"):
            with self.assertRaises(ValueError):
                audit.note(DAY,"ANT",bad,158,"long",t)
        with self.assertRaises(ValueError):
            audit.note(DAY,"ANT/..","09:45",158,"long",t)
        with self.assertRaises(ValueError):
            audit.note("2026-12-24","ANT","13:00",158,"long",t)


class Replay(unittest.TestCase):
    def test_before_first_and_failure_are_time_ordered(self):
        x = audit.trigger("breakout",setup())
        tape = data()
        tape["five"][START+600] = (101,102,95,96,100)
        tape["five"][START+900] = (80,83,76,77,100000)
        p = audit.replay(x,tape)
        self.assertEqual(p["first"]["end"],START+900)
        self.assertEqual(p["failed"],p["first"])
        self.assertEqual(p["first"]["price"],96)
        self.assertNotIn("before",p)
        self.assertGreater(p["first"]["vwap"],99)
        tape["five"].pop(START+300)
        q = audit.replay(x,tape)
        self.assertTrue(q["first"]["missing"])
        self.assertNotIn("failed",q)
        self.assertEqual(q["gaps"],1)

    def test_skip_touch_bar_and_use_next_minute_after_receipt(self):
        row = audit.trigger("breakout",setup())
        p = audit.replay(row,data())
        self.assertEqual(p["nextMinute"],START+300)
        self.assertAlmostEqual(p["afterNotice"],98/102-1,5)
        self.assertEqual((p["mae"],p["mfe"],p["toClose"]),(-.03,.03,-.02))
        self.assertIsNone(row["net"])
        self.assertEqual(row["sale"],AFTER)

    def test_short_and_stop_are_independent_of_holding_to_close(self):
        row = audit.entry("scan",DAY,"MU","short",ref=100,hit=START,decision=START,net=-.01)
        m = data()
        m["five"][START+300]=(100,104,96,103,10)
        p = audit.replay(row,m)
        self.assertEqual((p["mfe"],p["mae"],p["toClose"]),(.04,-.04,.02))
        self.assertEqual(row["net"],-.01)

    def test_unfilled_does_not_imply_return(self):
        row = audit.entry("intraday",DAY,"ANT",ref=100,state="expired",decision=START+1800)
        p = audit.replay(row,data())
        self.assertNotIn("toClose",p)
        self.assertNotIn("mae",p)
        self.assertEqual(p["before"]["end"],START+1800)

    def test_monitor_never_backdates(self):
        row = audit.trigger("breakout",setup())
        sample = dict(end=START+900,price=98,vwap=99)
        audit.monitor(row,sample,START+1300)
        self.assertNotIn("failure",row)
        audit.monitor(row,sample,START+930)
        audit.monitor(row,dict(sample,end=START+1200),START+1230)
        self.assertEqual(row["failure"]["observed"],START+930)

    def test_early_exit_buffer(self):
        prices = {m:(101,103,99,102,100) for m in range(0,30,5)}
        prices[10] = (102,103,98,99,100)
        prices[15] = (99,200,89,91,80)
        prices[20] = (91,120,88,95,10)
        self.assertEqual(audit_study.first_check(prices,100,0),(True,91))
        prices.pop(5)
        self.assertIsNone(audit_study.first_check(prices,100,0))


class Archive(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.book = audit.Book(self.root)

    def test_all_strategies_backups_and_independent_sides(self):
        server = empty()
        server.hot.items = {"ANT":{DAY:dict(setup(),fund="ANT",rank=0)},
                            "ZZ":{DAY:dict(setup(),fund="ZZ",rank=1)}}
        server.breakout.items = {"LABU":{DAY:setup()}}
        server.watch.intraday.history = {DAY:dict(symbol="ANT",seen=START+1820,end=START+1800,
            entry=100,stop=99,target=102,style="breakout",volume=1.2,fromTime=START+2100,until=START+2400,
            state="stopped",price=99,net=-.011)}
        server.trend.days = {DAY:dict(signal=dict(fund="SQQQ",seen=START+1200,time=START+1200,paid=108,stop=105))}
        server.screen.snapshot.return_value = dict(
            latest=dict(strategy=dict(review=dict(target=DAY,candidates={"XYZ":dict(high=95,low=90,state="both")}))),
            bounce=dict(rows=[dict(fund="SOXL",action="buy",index="SMH",next=DAY)]))
        server.classic.view.return_value = {"rows":[dict(fund="AAA",index="SPY",action="hold",next=DAY)]}
        server.double.view.return_value = dict(day=strategy.previous(DAY),fund="SOXL",weather=dict(fit=True))
        rows = [dict(day=DAY,symbol="MU",side=side,group="scan",end=START+1800,recorded=START+1810,
                     state="missed",sale=AFTER,limit=100) for side in ("long","short")]
        rows.append(dict(day=DAY,symbol="LABU",side="long",group="pair",state="review",why=["不足"]))
        server.watch.parallel.ledger.records = {parallel.key(r):r for r in rows}
        result = list(audit.collect(server,{DAY},CLOSE))
        self.assertCountEqual([r["source"] for r in result],
            ["breakout","hot","intraday","trend","scan","scan","screen","bounce","classic","double"])
        self.assertNotIn("ZZ",{r["symbol"] for r in result})
        self.assertEqual(len({audit.identity(r) for r in result}),10)
        self.assertEqual(next(r for r in result if r["symbol"]=="SQQQ")["side"],"long")
        self.assertEqual(next(r for r in result if r["symbol"]=="LABU")["confirmation"]["state"],"review")

    def test_quiet_hours_and_preopen_coverage(self):
        server = empty()
        server.trend.days = {DAY:dict(signal=dict(fund="SQQQ",seen=START+1810,time=START+1800,paid=108,stop=105))}
        with patch.object(audit.trend,"quiet",return_value=True):
            self.assertTrue(next(audit.collect(server,{DAY},CLOSE))["late"])
        server.trend.days = {}
        server.breakout.items = {"LABU":{DAY:dict(setup(),seen=START-900)}}
        with patch.object(audit,"load_history",return_value=daily([110]*21+[78])):
            self.book.step(server,START-400)
        self.assertIn("深跌后反弹待确认",self.book.live["breakout|LABU|long|"]["why"])
        self.assertNotIn(DAY,[d["day"] for d in self.book.latest["sessions"]])

    def test_settlement_across_restart(self):
        s = empty()
        row = setup()
        s.breakout.items = {"LABU":{DAY:row}}
        with patch.object(audit,"tape",return_value=data()) as feed, patch.object(audit,"load_history",return_value=daily([100]*25)):
            self.book.step(s,CLOSE+breakout.READY-1)
            self.assertNotIn(DAY,[r["day"] for r in self.book.latest["sessions"]])
            self.book.step(s,CLOSE+breakout.READY)
            before = self.book.latest["sessions"][0]
            self.assertIsNone(before["rows"][0]["net"])
            book = audit.Book(self.root)
            row.update(sold=98,net=-.022)
            book.step(s,parallel.session(AFTER)[0]+500)
            after = book.latest["sessions"][0]
            self.assertEqual(len(after["rows"]),1)
            self.assertEqual(after["rows"][0]["net"],-.022)
            self.assertEqual(after["rows"][0]["path"],before["rows"][0]["path"])
            self.assertEqual(before["rows"][0]["exitComparison"],{})
            self.assertEqual(after["rows"][0]["exitComparison"],dict(baseGross=-.02,gross=-.02))
            # First complete close 101 lifts the ATR(14)=2 stop to 99. The
            # following low hits 99 before the original sale at the next open.
            self.assertEqual(before["rows"][0]["hybridGross"],-.01)
            self.assertEqual(after["rows"][0]["hybridGross"],-.01)
            self.assertEqual(feed.call_count,1)
            s.breakout.items = {}
            book.step(s,parallel.session(AFTER)[0]+600)
            self.assertEqual(len(book.latest["sessions"][0]["rows"]),1)

    def test_no_signals_and_short_day(self):
        s = empty()
        day = "2026-12-24"
        start,end=parallel.session(day)
        self.book.step(s,start+2)
        self.book.step(s,end+901)
        report = self.book.latest["sessions"][0]
        self.assertEqual(report["day"],day)
        self.assertEqual(report["rows"],[])
        self.assertGreater(report["gap"],180)

    def test_unavailable_feed_and_retry_no_fake_close(self):
        s = empty()
        s.breakout.items={"LABU":{DAY:setup()}}
        with patch.object(audit,"load_history",side_effect=audit.market.RateLimited()):
            self.book.step(s,CLOSE+1200)
        self.assertEqual(self.book.latest["sessions"][0]["missing"],1)
        self.assertTrue(self.book.latest["warning"])
        with patch.object(audit,"load_history",return_value=daily([90]*23)),patch.object(audit,"tape",return_value=data()):
            self.book.step(s,CLOSE+2200)
        self.assertEqual(self.book.latest["sessions"][0]["missing"],0)

    def test_invalid_file_never_replaced(self):
        path = self.book.path/(DAY+".json")
        path.write_text("broken",encoding="utf8")
        with self.assertLogs(level="ERROR"):
            book = audit.Book(self.root)
        book.step(empty(),CLOSE+1800)
        self.assertEqual(path.read_text(encoding="utf8"),"broken")
        self.assertTrue(book.latest["warning"])


if __name__=="__main__":
    unittest.main()
