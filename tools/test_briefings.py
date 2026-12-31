"""Daily review clock, session isolation and missing-data regression tests."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import briefings as b
import market


DAY = date(2026,12,31)
OPEN,CLOSE = market.session(DAY)
MORNING,EVENING,BEFORE,END = b.slots(DAY)


class Clock(unittest.TestCase):
    def test_both_dst_switches_and_early_close(self):
        for d in (DAY,date(2027,3,15),date(2027,6,15),date(2027,11,26)):
            start,end = market.session(d)
            slots = b.slots(d)
            self.assertEqual([b.adelaide(s["slot"]).strftime("%H:%M") for s in slots[:2]],["11:30","19:30"])
            self.assertEqual([s["slot"] for s in slots[2:]],[start-900,end+900])
            self.assertEqual([market.market_clock(s["slot"])["phase"] for s in slots],["night","pre","pre","post"])
            self.assertTrue(all(b.eligible(s,s["slot"]) for s in slots))
        self.assertEqual(b.adelaide(BEFORE["slot"]).strftime("%Y-%m-%d %H:%M"),"2027-01-01 00:45")
        self.assertEqual(b.adelaide(END["slot"]).strftime("%H:%M"),"07:45")
        self.assertEqual(b.slots(date(2027,11,26))[-1]["slot"]-market.session(date(2027,11,26))[0],225*60)

    def test_holidays_and_late_recovery(self):
        self.assertEqual(b.slots(date(2027,1,1)),[])
        self.assertEqual(b.slots(date(2027,1,2)),[])
        self.assertFalse(b.eligible(MORNING,EVENING["slot"]))
        self.assertFalse(b.eligible(EVENING,BEFORE["slot"]))
        self.assertFalse(b.eligible(BEFORE,OPEN))
        self.assertFalse(b.eligible(END,CLOSE))
        self.assertTrue(b.eligible(END,market.session(date(2027,1,4))[0]-1800))
        self.assertFalse(b.eligible(END,market.session(date(2027,1,4))[0]))
        self.assertEqual(next(e for e in b.calendar(CLOSE) if e["slot"]>END["slot"])["day"],"2027-01-04")


class Coverage(unittest.TestCase):
    def test_single_basket_does_not_imply_rotation(self):
        rows = {s:dict(symbol=s,price=110,change=1) for s in ["MU","STX","WDC","SIMO"]}
        ranking = b.themes(rows,True)
        self.assertIn("暂不比较",b.preference(ranking))
        b.compare(rows,ranking,{s:dict(price=100) for s in ["MU","STX","WDC","SNDK"]})
        storage = next(t for t in ranking if t["name"]=="存储")
        self.assertEqual(storage["compared"],3)
        self.assertEqual(storage["since"],10)
        self.assertNotIn("since",rows["SIMO"])

    def test_wake_does_not_run_on_battery_and_only_arms_once(self):
        api=Mock()
        power=[1]
        def status(out):
            out[0]=power[0]
            return 1
        api.GetSystemPowerStatus.side_effect=status
        timer=b.briefing_wake.Wake(api)
        with patch.object(b.briefing_wake.ctypes,"set_last_error",create=True), \
                patch.object(b.briefing_wake.ctypes,"get_last_error",return_value=0,create=True):
            timer.schedule(OPEN,OPEN-120)
            timer.schedule(OPEN,OPEN-60)
            api.SetWaitableTimer.assert_called_once()
            self.assertEqual(timer.at,OPEN-30)
            power[0]=0
            timer.schedule(OPEN,OPEN-50)
            api.CancelWaitableTimer.assert_called_once()
            self.assertEqual(timer.at,0)
            self.assertEqual(timer.status,"battery")

    def test_missing_minute_is_not_a_vote(self):
        bars = [(CLOSE-60*(30-i),i+1,i+3,i+1,i+2,100) for i in range(30)]
        result = b.bars_at_close(bars+[(CLOSE,100,100,100,100,10**7)],CLOSE)
        self.assertEqual(result["pressure"],100)
        self.assertEqual(result["fifteen"],"抬升")
        self.assertEqual(result["minutes"],30)
        self.assertLess(result["vwap"],30)
        sparse = b.bars_at_close(bars[:-1],CLOSE)
        for k in ("pressure","tail","fifteen","five"):
            self.assertIsNone(sparse[k])

    def test_late_wrong_day_wrong_phase_and_future_rejected(self):
        for event,phase in [(MORNING,"night"),(EVENING,"pre"),(BEFORE,"pre")]:
            now = event["slot"]+180
            clock = market.market_clock(now)
            x = dict(price=101,ref=100,asOf=now-20,phase=phase,day=str(DAY))
            self.assertEqual(b.quoted(x,clock,now)["change"],1)
            for wrong in [dict(day="2026-12-30"),dict(phase="post"),dict(asOf=now-121),dict(asOf=now+10),dict(ref=0)]:
                self.assertIsNone(b.quoted(dict(x,**wrong),clock,now))

    def test_theme_denominators_do_not_leak_volume_into_night(self):
        rows = {s:dict(symbol=s,change=i+1,ratio=1.5,price=100,vwap=110,tail=.5)
                for i,s in enumerate(["MU","SNDK","STX"])}
        def storage(outer):
            return next(t for t in b.themes(rows,outer) if t["name"]=="存储")
        self.assertEqual(storage(False)["ratio"],1.5)
        self.assertEqual(storage(False)["n"],3)
        self.assertEqual(storage(False)["above"],0)
        self.assertEqual(storage(True)["covered"],0)
        self.assertIsNone(storage(True)["ratio"])
        self.assertIsNone(storage(True)["tail"])
        del rows["MU"]
        self.assertIsNone(storage(True)["change"])
        self.assertIn("不足",b.preference(b.themes(rows)))

    def test_signal_direction_and_unfilled(self):
        item=dict(symbol="X",label="观察",state="filled",ref=40,hit=OPEN,side="short",path={"close":38})
        a = {"sessions":[dict(day=str(DAY),rows=[item,dict(item,hit=None)])]}
        self.assertIsNone(b.audit_rows(a,"2027-01-01"))
        self.assertEqual([r["move"] for r in b.audit_rows(a,str(DAY))["rows"]],[5,None])

    def test_report_requires_matching_day_and_settled_screen(self):
        now = END["slot"]+20
        base = str(DAY)
        row = dict(symbol="MU",change=1,price=101,lag=False,stamp=CLOSE)
        broad = dict(day=base,slot=END["slot"],rows=[row],stockCount=1,sectors=[],updated=now)
        screen = dict(day=base,provisional=False,rows=[dict(row,asOf=CLOSE,confirmed=True)])
        audit = dict(sessions=[dict(day=base,rows=[])])
        ns = SimpleNamespace
        watch = ns(names=["MU"],rows={},lock=threading.Lock(),audit=ns(latest=audit),strength=ns(snapshot=lambda t:broad))
        server = ns(watch=watch,screen=ns(snapshot=lambda:dict(latest=screen)))
        with patch.object(b,"regular_rows",return_value=({"MU":row},False)),patch.object(b.time,"time",return_value=now):
            self.assertEqual(b.make_report(server,END,now)["base"],base)
            screen["provisional"]=True
            with self.assertRaises(market.FeedError):
                b.make_report(server,END,now)
            screen["provisional"]=False
            broad["day"]="2026-12-30"
            with self.assertRaises(market.FeedError):
                b.make_report(server,END,now)


class Persistence(unittest.TestCase):
    def test_deduplicate_after_restart_retry_and_compare(self):
        with TemporaryDirectory() as d, patch.object(b,"make_report") as generate, \
                patch.object(b,"calendar",return_value=b.slots(DAY)):
            root = Path(d)
            book = b.Book(root,Mock())
            now = MORNING["slot"]
            generate.side_effect=market.FeedError("等候行情")
            book.step(None,now)
            self.assertIn("等候",book.error)
            book.step(None,now+5)
            generate.assert_called_once()
            def report(server,event,t):
                return dict(event,started=t,finished=t+30,late=False,cash=False,base="2026-12-30",themes=[],
                            rows={"MU":{"price":100 if t<OPEN-3600 else 110}})
            generate.side_effect=report
            book.step(None,now+30)
            book = b.Book(root,Mock())
            book.step(None,now+90)
            self.assertEqual(generate.call_count,2)
            book.step(None,BEFORE["slot"])
            self.assertEqual(book.snapshot(BEFORE["slot"]+31)["report"]["rows"]["MU"]["since"],10)
            self.assertNotIn("since",book.snapshot(OPEN,now)["report"]["rows"]["MU"])
            self.assertIsNone(book.snapshot(OPEN,42)["report"])
            self.assertEqual(len(list((root/"briefings").glob("*.json.gz"))),2)

    def test_failed_fetch_not_recorded_as_no_candidates(self):
        with TemporaryDirectory() as d, patch.object(b,"make_report",side_effect=market.FeedError("行情延迟")):
            book=b.Book(Path(d),Mock())
            book.since=BEFORE["slot"]
            book.step(None,BEFORE["slot"])
            result=book.snapshot(OPEN)
            self.assertIsNone(result["report"])
            self.assertIn(BEFORE,result["missed"])
