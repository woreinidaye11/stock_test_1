"""No network or account required. Use exact ET boundaries, including a short day."""
from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import market
import multiframe as mt
import parallel as pf
import parallel_replay as replay

DAY = "2026-12-29"
START,CLOSE = pf.session(DAY)
END = START+1800
NEXT = pf.session("2026-12-30")[0]


def quotes(sign=1):
    bars = {}
    for i in range(6):
        p = 100+sign*i
        o,c = p,p+sign*.8
        bars[START+i*300] = (o,max(o,c)+.1,min(o,c)-.1,c,200 if i==5 else 100)
    return dict(stamp=END+5, daily=dict(prev=100,fast=100,slow=100-sign,bias="up" if sign>0 else "down"),bars=bars)


def item(**kwargs):
    return dict(dict(day=DAY,fund="EX",hit=END-60,paid=105.,level=105.,seen=START-10,detected=END-5,step=5),**kwargs)


def order(sign=1):
    s = mt.study("EX",quotes(sign),END,{})
    return pf.ticket(s,"long" if sign==1 else "short", END+10)


class CandleTests(unittest.TestCase):
    def test_partial_daily_never_used(self):
        data = [(START-i*86400,90,105,90,100-i,5) for i in reversed(range(1,28))]
        a = mt.trend(data,DAY)
        self.assertEqual(a["bias"],"up")
        self.assertEqual(mt.trend(data+[(START,100,100,1,1,2000)],DAY),a)
        self.assertEqual(mt.trend(data[:-1],DAY),{})
        self.assertNotIn("bias",mt.trend(data[-18:],DAY))

    def test_filter_time_volume_and_markers(self):
        ts=[START-300,START,START+12,START+300,START+600,START+900,START+1200]
        q = {k:[1]*len(ts) for k in ("open","high","low","close","volume")}
        q["volume"][3] = 0
        raw=dict(meta=dict(regularMarketTime=START+950),timestamp=ts,indicators={"quote":[q]})
        self.assertEqual(list(mt.closed(raw,START+1000)["bars"]),[START,START+600])
        self.assertEqual(list(mt.closed(raw,START+2000)["bars"]),[START,START+600])
        ts[2] = START
        self.assertIsNone(mt.closed(raw,START+1000)["bars"][START])

    def test_only_closed_values_and_full_window(self):
        q = quotes()
        a = mt.study("EX",q,END,{})
        self.assertEqual(a["long"]["score"],90)
        self.assertEqual(a["long"]["limit"],104.9)
        self.assertEqual(a["ratio"],2)
        self.assertEqual(a["long"]["structure"],2)
        self.assertEqual(a["short"]["score"],10)  # volume alone
        q["bars"][END] = (100,1000,1,5,1e9)
        self.assertEqual(mt.study("EX",q,END,{}),a)
        self.assertEqual(mt.study("EX",q,END+300,{})["quarters"],a["quarters"])
        del q["bars"][START+300]
        self.assertIn("error",mt.study("EX",q,END,{}))
        self.assertNotIn("limit",mt.study("EX",quotes(),END-300,{})["long"])

    def test_partial_confirmation_and_failed_retest(self):
        q = quotes()
        q["bars"][END-300]=(104,106,103,104.7,200)
        s = mt.study("EX",q,END,{})
        self.assertEqual(s["long"]["status"],"failed")
        self.assertNotIn("limit",s["long"])
        q = quotes()
        q["bars"][END]=(105,105.2,103,104.7,200)
        s = mt.study("EX",q,END+300,{})
        self.assertEqual(s["long"]["status"],"lost")
        self.assertAlmostEqual(s["long"]["lost"],104.9)
        q = quotes(-1)
        q["bars"][END-300]=(96,97,94,95.3,200)
        self.assertEqual(mt.study("EX",q,END,{})["short"]["status"],"failed")

    def test_sector_direction_inversion_and_missing(self):
        q=quotes()
        feeds={"QQQ":quotes(), "SOXX":quotes()}
        feeds["SOXX"]["daily"]["prev"]=102
        ranks = mt.relative(feeds,END)
        self.assertLess(ranks["SOXX"]["lead"],-1)
        self.assertNotIn("limit",mt.study("SOXL",q,END,ranks)["long"])
        s = mt.study("SOXS",q,END,ranks)
        self.assertEqual(s["long"]["score"],100)
        self.assertIn("limit",s["long"])
        self.assertIn("板块行情缺失",mt.study("ZS",q,END,{})["long"]["why"])
        self.assertNotIn("limit",mt.study("ZS",q,END,{})["long"])
        self.assertIsNone(mt.relative(feeds,END+300)["SOXX"]["lead"])

    def test_no_confidence_from_low_volume_or_flat_quarter(self):
        q = quotes()
        q["bars"][END-300]=(*q["bars"][END-300][:4],119)
        self.assertNotIn("limit",mt.study("EX",q,END,{})["long"])
        q["bars"][END-300]=(*q["bars"][END-300][:4],120)
        self.assertIn("limit",mt.study("EX",q,END,{})["long"])
        q["bars"][START]=(100,100.9,90,100.8,100)
        q["bars"][START+900]=(103,104,80,103.8,100)
        self.assertIn("15分钟结构未确认",mt.study("EX",q,END,{})["long"]["why"])


class OrderTests(unittest.TestCase):
    def test_intraday_does_not_mix_overnight_or_late_limits(self):
        r=order()
        r.update(state="done",paid=105,net=.12)
        q=quotes()
        q["bars"][CLOSE-300]=(101,115,85,110,100)
        tape={"EX":[(END-60*i,10,12,9,11,10) for i in reversed(range(1,16))]}
        replay.intraday(r,q,tape)
        self.assertTrue(r["minuteProxy"])
        self.assertTrue(r["fiveProxy"])
        self.assertAlmostEqual(r["dayNet"],101/105-1-.002)
        self.assertEqual(r["net"],.12)
        late=dict(order(),state="done",expires=CLOSE)
        replay.intraday(late,q,tape)
        self.assertNotIn("dayNet",late)
        second=dict(r,minuteProxy=False)
        stats=replay.day_stats([r,second,late],"minuteProxy")
        self.assertEqual((stats["base"]["n"],stats["confirmed"]["n"]),(2,1))
        self.assertAlmostEqual(stats["confirmed"]["per"],r["dayNet"]/2)

    def test_replay_no_trigger_across_a_data_gap(self):
        history={"2026-12-24":(0,102,110,98,102,1),"2026-12-28":(0,101,105,95,100,1)}
        q=quotes()
        r=replay.original("EX",DAY,history,q,START,CLOSE)
        self.assertEqual(r["paid"],105)
        self.assertEqual(pf.decision_time(r),END)
        del q["bars"][START+600]
        self.assertIsNone(replay.original("EX",DAY,history,q,START,CLOSE))

    def test_delay_penetration_and_expiry(self):
        rec=order()
        self.assertEqual(rec["state"],"waiting")
        self.assertEqual((rec["active"],rec["expires"]),(END+300,END+1200))
        bars={END+i*300:(105,106,104.9,105,100) for i in range(5)}
        bars[END]=bars[END+1200]=(100,106,99,100,100)
        self.assertEqual(pf.fill(rec,bars,END+1199),"waiting")
        self.assertEqual(pf.fill(rec,bars,END+1500),"missed")
        bars[END+300]=(105,105,104.89,105,100)
        rec=order()
        self.assertEqual(pf.fill(rec,bars,END+600),"filled")
        self.assertEqual(rec["paid"],104.9)
        bars[END+300]=(103,105,102,105,100)
        pf.fill(rec:=order(),bars,END+600)
        self.assertEqual(rec["paid"],103)

    def test_short_fill_and_next_open(self):
        r=order(-1)
        self.assertEqual(r["limit"],95.1)
        q = dict(stamp=NEXT+301,bars={END+300:(96,97,93,94,10),NEXT:(94,95,88,90,5)})
        pf.advance(r,q,NEXT+299)
        self.assertEqual(r["state"],"filled")
        self.assertEqual(r["paid"],96)
        pf.advance(r,q,NEXT+300)
        self.assertEqual(r["state"],"done")
        self.assertAlmostEqual(r["net"],1-94/96-.002)

    def test_gaps_never_become_missed_or_wins(self):
        r=order()
        q = dict(stamp=NEXT+301,bars={END+600:(95,101,90,98,10)})
        pf.advance(r,q,NEXT+300)
        self.assertEqual(r["state"],"waiting")
        pf.advance(r,q,NEXT+3*86400)
        self.assertEqual(r["state"],"missing")
        self.assertEqual(pf.comparison([r])["long"]["closed"],0)

    def test_late_and_early_close(self):
        a=mt.study("EX",quotes(),END,{},105)
        def paired(now,original):
            return pf.ticket(a,"long",now,"pair",original)["state"]
        self.assertEqual(paired(END+120,item()),"waiting")
        self.assertEqual(paired(END+121,item()),"review")
        self.assertEqual(paired(END+15,item(seen=START)),"review")
        self.assertEqual(paired(END+181,item(detected=END+181)),"review")
        early=market.session(date(2026,12,24))[1]
        self.assertEqual(pf.ticket(dict(a,end=early-900),"long",early-880)["state"],"skipped")
        self.assertEqual(pf.ticket(dict(a,end=early-1200),"long",early-1190)["state"],"waiting")

    def test_first_failure_vetoes_reentry(self):
        q=quotes()
        a=mt.study("EX",q,END,{},105)
        old=item(hit=START+180,detected=START+220)
        first=pf.early_check(old,q,{"EX":q})
        self.assertEqual(first["end"],START+900)
        self.assertEqual(pf.decision_time(old),END)
        r=pf.ticket(a,"long",END+10,"pair",old,first)
        self.assertEqual(r["state"],"skipped")
        self.assertIn("首次确认失守",r["why"])

    def test_matched_denominators(self):
        records=[dict(group="pair",state="done",net=.03,baseNet=.04),
                 dict(group="pair",state="missed",baseNet=-.02),
                 dict(group="pair",state="skipped",baseNet=.01),
                 dict(group="pair",state="missing"),dict(group="pair",state="review"),
                 dict(group="pair",state="waiting"),dict(group="scan",side="short",state="done",net=.1)]
        x=pf.comparison(records)
        self.assertEqual((x["paired"],x["excluded"],x["pending"]),(3,2,1))
        self.assertEqual(x["new"]["n"],1)
        self.assertAlmostEqual(x["new"]["avg"],.03)
        self.assertAlmostEqual(x["new"]["per"],.01)
        self.assertAlmostEqual(x["base"]["per"],.01)
        self.assertEqual(x["short"]["wins"],1)

    def test_restart_idempotency_and_shared_open(self):
        with tempfile.TemporaryDirectory() as d:
            db=Path(d)/"records.sqlite3"
            ledger=pf.Ledger(db)
            q=quotes()
            items={(DAY,"EX"):item()}
            def process(ledger):
                return ledger.process(DAY,END,END+30,["EX"],{"EX":q},items)
            process(ledger)
            q["bars"][END-300]=(95,101,90,98,10)
            process(ledger)
            ledger=pf.Ledger(db)
            self.assertEqual(len(ledger.records),2)
            pair=ledger.records[DAY,"EX","pair","long"]
            self.assertEqual(pair["sample"]["price"],105.8)
            self.assertEqual(pair["limit"],105)
            q["stamp"]=NEXT+301
            q["bars"].update({END+300:(105.2,106,103,104,50),NEXT:(110,112,103,110,10)})
            items[DAY,"EX"]["sold"]=109
            ledger.process("2026-12-30",NEXT+300,NEXT+330,[],{"EX":q},items)
            records=pf.Ledger(db).records
            self.assertEqual(records[DAY,"EX","pair","long"]["sold"],109)
            self.assertEqual(records[DAY,"EX","scan","long"]["sold"],110)
            self.assertEqual(pf.comparison(records.values())["paired"],1)

    def test_preopen_cache_cannot_create_today_signals(self):
        with tempfile.TemporaryDirectory() as d:
            ledger=pf.Ledger(Path(d)/"records.sqlite3")
            x=ledger.process(DAY,END,END+180,["EX"],{"EX":quotes()},{(DAY,"EX"):item()})
            self.assertEqual(len(x["records"]),1)
            self.assertEqual(x["records"][0]["state"],"review")
            self.assertEqual(x["stats"]["paired"],0)

    def test_rate_limit_backs_off(self):
        monitor=pf.Observer(None)
        with patch("market.fetch",side_effect=market.RateLimited("limit")) as fetch:
            monitor.read("LABU",DAY,END,END+10)
            monitor.read("ANT",DAY,END,END+11)
        self.assertEqual(fetch.call_count,1)
        self.assertEqual(monitor.blocked,END+910)


if __name__=="__main__":
    unittest.main()
