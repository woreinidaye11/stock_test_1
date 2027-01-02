"""Session and instrument boundaries for the single-symbol view. No network calls."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import direction
import market
import multiframe as mt
import server

DAY = "2026-12-29"
PRIOR = "2026-12-28"
OPEN, CLOSE = market.session(date.fromisoformat(DAY))
END = OPEN+1800
NOW = END+12
SATURDAY = market.session(date(2026, 12, 31))[1]+86400+300


def case(sign=1, symbol="EX"):
    fast, slow = 100, 100-sign
    history = [[PRIOR,100,101,99,100,1000,fast,slow],
               [DAY,100,107,93,100+sign*6,800,100-sign*5,100]]
    row = dict(symbol=symbol, day=DAY, price=100+6*sign, change=6*sign, asOf=NOW, daily=history)
    bars = {}
    for i in range(6):
        o = 100+sign*i
        c = o+sign*.8
        bars[OPEN+i*300] = (o,max(o,c)+.1,min(o,c)-.1,c,200 if i==5 else 100)
    data = dict(stamp=END+5, bars=bars, daily=dict(prior=PRIOR, bias="up" if sign==1 else "down"))
    return row, mt.study(symbol, data, END, {})


class DirectionTests(unittest.TestCase):
    def test_only_one_ticker_leaves_the_question(self):
        for q, symbol in [("MU 是做空还是做多？","MU"),("美光现在能追空吗","MU"),("Should I short $NVDA?","NVDA"),
                          ("BRK.B","BRK-B"),("NASDAQ:tsla","TSLA"),("S","S"),("on 做空吗","ON")]:
            self.assertEqual(direction.parse({"q":[q]}),symbol)
        for bad in ("", "美光和英伟达", "NVDA SOXL", "SOXL/SOXS", "ABC123", "BTC-USD",
                    "../../SOXS", "123", "?", "请看一下", "MU"*42):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                direction.parse({"q":[bad]})
        for bad in ({}, {"symbol":["MU","TSLA"]}, {"q":["MU"],"symbol":["S"]}, {"symbol":["MU做多"]}):
            with self.assertRaises(ValueError):
                direction.parse(bad)

    def test_long_and_short_retest_require_v42_and_completed_daily(self):
        for sign, side in [(1,"long"),(-1,"short")]:
            row, frame = case(sign)
            r = direction.evaluate("EX",row,NOW,frame=frame)
            self.assertEqual((r["bias"],r["setup"],r["state"]),(side,side,"retest"))
            self.assertEqual(r["daily"]["day"],PRIOR)
            self.assertEqual(r["level"],frame[side]["limit"])
            row["price"] = (r["level"]+r["invalidation"])/2
            self.assertEqual(direction.evaluate("EX",row,NOW,frame=frame)["state"],"zone")
            row["price"] = r["invalidation"]-sign*.01
            r = direction.evaluate("EX",row,NOW,frame=frame)
            self.assertEqual((r["bias"],r["setup"],r["state"]),("wait",None,"lost"))

    def test_weak_evidence_can_give_a_lean_but_no_zone(self):
        row, frame = case(-1,"MU")  # no SOXX relative quote
        r = direction.evaluate("MU",row,NOW,frame=frame)
        self.assertEqual(r["bias"],"short")
        self.assertIsNone(r["setup"])
        self.assertNotIn("level",r)
        row, frame = case()
        row["daily"].pop(0)
        self.assertIsNone(direction.evaluate("EX",row,NOW,frame=frame)["setup"])
        frame["long"]["structure"] = 1
        self.assertEqual(direction.evaluate("EX",row,NOW,frame=frame)["bias"],"wait")

    def test_gaps_old_other_or_future_frames_are_never_confirmed(self):
        row, frame = case()
        for wrong in (None,dict(frame, end=END-300),dict(frame, end=END+300),dict(frame, symbol="XYZ"),
                      dict(frame, error="gap"),dict(frame, stamp=NOW+1),dict(frame, stamp=END-1)):
            r = direction.evaluate("EX",row,NOW,frame=wrong)
            self.assertEqual((r["state"], r["setup"]),("pending",None))
        for wrong in (dict(row,asOf=NOW-121),dict(row,asOf=NOW+1),dict(row,day=PRIOR)):
            self.assertEqual(direction.evaluate("EX",wrong,NOW,frame=frame)["state"],"stale")
        self.assertEqual(direction.evaluate("EX",row,NOW,error="stale",frame=frame)["bias"],"wait")

    def test_overnight_samples_and_estimates(self):
        row, frame = case()
        now = OPEN-8*3600
        night = dict(symbol="EX",phase="night",day=DAY,price=98,change=-2,asOf=now,source="BOATS",
                     sampled=True,m30=-.4)
        r = direction.evaluate("EX",row,now,night=night,frame=frame)
        self.assertEqual((r["bias"],r["basis"],r["setup"]),("short","night",None))
        for wrong in (dict(night,late=True),dict(night,asOf=now-121),dict(night,sampled=False),
                      dict(night,day=PRIOR),dict(night,symbol="SOXS")):
            self.assertEqual(direction.evaluate("EX",row,now,night=wrong)["bias"],"wait")
        bounce = direction.evaluate("EX",row,now,night=dict(night,m30=.1))
        self.assertEqual((bounce["bias"],bounce["state"],bounce["setup"]), ("short","counter",None))
        self.assertEqual(direction.evaluate("EX",row,OPEN-900,night=night)["state"],"missing")

    def test_premarket_and_after_hours_never_inherit_regular_triggers(self):
        row,frame = case()
        for phase, now in (("pre",OPEN-700),("post",CLOSE+600)):
            q = dict(day=DAY,price=102,change=2,asOf=now,source="Yahoo Finance",m30=.4)
            row["extra"] = {phase:q}
            r=direction.evaluate("EX",row,now,frame=frame)
            self.assertEqual((r["bias"],r["basis"],r["setup"]),("long",phase,None))
            q["asOf"]-=121
            self.assertEqual(direction.evaluate("EX",row,now)["state"],"stale")
        self.assertEqual(direction.outside(.49,.6),dict(bias="wait",state="flat"))
        self.assertEqual(direction.outside(.5,-.01),dict(bias="long",state="counter"))
        self.assertEqual(direction.outside(-.5,None),dict(bias="short",state="observe"))

    def test_closed_fallback_is_labelled_and_expired_data_is_not_promoted(self):
        row,frame = case()
        now = SATURDAY
        clock = market.market_clock(now)
        row["day"] = row["daily"][-1][0] = clock["day"]
        r=direction.evaluate("EX",dict(row,asOf=clock["close"]),now,frame=frame)
        self.assertEqual((r["basis"],r["state"],r["setup"]),("daily","closed",None))
        self.assertEqual(direction.evaluate("EX",row,now)["state"],"missing")
        s = dict(asOf=now,stale=False,rows={"EX":dict(mid=70,change=-7,recent=.2)})
        rebound = direction.evaluate("EX",row,now,sample=s)
        self.assertEqual((rebound["bias"], rebound["state"], rebound["setup"]), ("short","counter",None))
        for bad in (dict(s,stale=True),dict(s,asOf=now-421),dict(s,asOf=now+1)):
            self.assertEqual(direction.evaluate("EX",row,now,sample=bad)["state"],"stale")

    @patch("direction.time.time",return_value=SATURDAY)
    def test_inverse_mapping_one_instrument_is_enough(self, _):
        with TemporaryDirectory() as folder:
            w = server.Watch(Path(folder), Mock())
            before = w.names[:]
            for symbol,move in (("SOXL",-10),("SOXS",10)):
                w.news.weekend.update((SATURDAY, {symbol:dict(change=move,mid=55)}), SATURDAY-500,
                    [dict(symbol=symbol,end=SATURDAY,five=.2,fifteen=.4,thirty=move/3)])
                d=w.direction.lookup(w,symbol)
                self.assertEqual(d["bias"],"long" if symbol=="SOXS" else "short")
                self.assertEqual(d["basis"],"contract")
                self.assertEqual(d["exposure"]["bias"],"short")
                self.assertEqual(d["exposure"]["compare"],"SOXS")
                self.assertIsNone(d["setup"])
                self.assertEqual(d["fifteen"],.4)
            self.assertEqual(w.names,before)
            w.feed.read.assert_not_called()

    @patch("direction.time.time",return_value=SATURDAY)
    @patch("market.Feed.regular_row",side_effect=market.UnknownSymbol())
    def test_ad_hoc_cache_cannot_write_to_watchlist(self, fetch, _):
        with TemporaryDirectory() as folder:
            w = server.Watch(Path(folder), Mock())
            for _ in range(2):
                self.assertEqual(w.direction.lookup(w,"BAD")["state"],"unknown")
            fetch.assert_called_once_with("BAD")
            self.assertNotIn("BAD",w.rows)
            self.assertNotIn("BAD",w.names)
            self.assertFalse((Path(folder)/"watchlist.json").exists())

    @patch("direction.time.time",return_value=SATURDAY)
    @patch("weekend.tape",return_value=None)
    @patch("market.Feed.regular_row",return_value=None)
    def test_extra_contract_bars_fetched_once_outside_watchlist(self, fetch, tape, _):
        with TemporaryDirectory() as folder:
            w = server.Watch(Path(folder), Mock())
            w.news.weekend.update((SATURDAY, {"TSM":dict(change=-3,mid=55)}), SATURDAY-500)
            for _ in range(2):
                self.assertEqual(w.direction.lookup(w,"TSM")["bias"],"short")
            self.assertEqual(tape.call_count,1)
            self.assertEqual(fetch.call_count,1)
            self.assertEqual(w.news.weekend.latest["tapes"],[])
