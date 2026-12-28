"""Intraday observations share the live and replay rules, with no effect on broker orders."""
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest

import daytrade as dt
import daytrade_study as study
import market

DAY = "2026-12-28"
PRIOR = "2026-12-24"
FIRST, LAST = dt.hours(DAY)
START = FIRST-1800
END = FIRST+300
STEP = dt.STEP


def candles(inverse=False):
    # The last candle breaks the first half-hour high. All timestamps are bar opens.
    result = [(START+i*STEP, 100, 100.20, 99.90, 100.1, 50000) for i in range(6)]
    result.append((FIRST, 100.1, 100.6, 100, 100.5, 75000))
    if inverse:
        result[-1] = (FIRST, 100.1, 100.2, 99, 99.1, 75000)
    return result


def minutes(bars):
    return [(t+i*60, o, h, l, c, v//5) for t,o,h,l,c,v in bars for i in range(5)]


def primary():
    return dict(incomplete=0, plan=dict(day=PRIOR, target=DAY, candidates={}))


def dips():
    return dict(idle=dict(day=PRIOR), rows=[dict(index=n, day=PRIOR, next=DAY, action="wait") for n in ("SMH","QQQ")])


def setup():
    return dt.pick(DAY, END, {"QQQ":candles(), "AMD":candles()})


class GateTests(unittest.TestCase):
    def test_no_silent_fallback_from_missing_scans(self):
        self.assertIsNone(dt.gate(DAY, primary(), dips()))
        for o in (None, {}, dict(primary(), incomplete=1), dict(primary(), plan=dict(primary()["plan"], target=PRIOR))):
            self.assertEqual(dt.gate(DAY, o, dips()), "scan")
        for data in (None, dict(dips(), rows=dips()["rows"][:1]), dict(dips(), idle=dict(day=DAY))):
            self.assertEqual(dt.gate(DAY, primary(), data), "scan")
        o=primary()
        o["plan"]["candidates"]["AMD"] = dict(state="waiting")
        self.assertEqual(dt.gate(DAY, o, dips()), "primary")
        for action in ("buy","hold","sell"):
            data=dips()
            data["rows"][1]["action"]=action
            self.assertEqual(dt.gate(DAY, primary(), data), "dip")

    def test_no_interference_with_the_plan(self):
        account=dict(positions=[], open=[], way="tight", start=100, equity=100, first=100, rounds=1, began=PRIOR)
        self.assertIsNone(dt.gate(DAY, primary(), dips(), account))
        for item in (dict(positions=[{}]), dict(open=[{}]), dict(orders=dict(items=[{}])), dict(offered=dict(items={"AMD":{}}))):
            self.assertEqual(dt.gate(DAY, primary(), dips(), dict(account, **item)), "account")
        for item in (dict(equity=88), dict(way="strong"), dict(ended=["2026-12-24","floor"]), dict(began="2026-06-01")):
            self.assertEqual(dt.gate(DAY, primary(), dips(), dict(account, **item)), "risk")

    def test_early_close_and_regular_window(self):
        self.assertEqual(LAST-FIRST, 270*60)
        first, last = dt.hours(PRIOR)
        self.assertEqual(last-first, 130*60)
        self.assertEqual(last+(dt.WINDOW+1)*STEP, market.market_clock(first)["close"]-900)


class SignalTests(unittest.TestCase):
    def test_only_complete_bars(self):
        points = minutes(candles())
        self.assertEqual(dt.aggregate(points, START, FIRST), candles()[:-1])
        self.assertEqual(dt.aggregate(points[1:], START, END), [])
        self.assertEqual(dt.aggregate([*points, points[-1]], START, END), [])
        self.assertEqual(dt.aggregate([(*points[0][:5],0), *points[1:]], START, END), [])
        self.assertIsNone(dt.pick(DAY, FIRST, {"QQQ":candles()}))

    def test_a_lost_minute_does_not_end_the_day(self):
        points = minutes(candles())
        whole = dt.aggregate(points, START, FIRST)
        for i in (12, 13):
            self.assertEqual(dt.aggregate([(*p[:5],0) if k==i else p for k,p in enumerate(points)], START, FIRST), whole)
            self.assertEqual([b[5] for b in dt.aggregate(points[:i]+points[i+1:], START, FIRST)], [b[5] for b in whole])
        self.assertEqual(dt.aggregate(points[:12]+points[14:], START, FIRST), [])
        self.assertEqual(dt.aggregate([(*p[:5],0) if k==34 else p for k,p in enumerate(points)], START, END), [])

    def test_benchmark_and_volume(self):
        self.assertIsNone(dt.pick(DAY, END, {"SOXS":candles()}))
        self.assertEqual(dt.pick(DAY, END, {"QQQ":candles(True), "SOXS":candles(), "SOXL":candles()})["symbol"], "SOXS")
        self.assertIsNone(dt.pick(DAY, END, {"QQQ":candles(True), "SOXL":candles()}))
        self.assertEqual(setup()["symbol"], "AMD")
        bars=candles()
        bars[-1]=(*bars[-1][:5], 100000)
        self.assertEqual(dt.pick(DAY, END, {"QQQ":candles(), "MSFT":bars})["symbol"], "MSFT")
        bars[-1]=(*bars[-1][:5], 59000)
        self.assertIsNone(dt.pick(DAY, END, {"QQQ":bars}))

    def test_separate_shapes_and_one_signal(self):
        bars=candles()
        self.assertEqual(setup()["style"], "both")
        self.assertEqual(dt.pick(DAY, END, {"QQQ":bars}, mode="pullback")["style"], "pullback")
        self.assertEqual(dt.pick(DAY, END, {"QQQ":bars}, mode="breakout")["style"], "breakout")
        self.assertIsNone(dt.pick(DAY, FIRST, {"QQQ":bars[:6]}, mode="breakout"))
        self.assertEqual(study.replay(DAY, {"QQQ":bars})["state"], "missing")

    def test_wait_before_retest_and_outcome(self):
        s=setup()
        quiet = [(END+i*STEP, 100.6, 100.7, 100.4, 100.6, 50000) for i in range(7)]
        self.assertEqual(dt.follow(s, quiet, END+299)["state"], "prepare")
        self.assertEqual(dt.follow(s, quiet, END+300)["state"], "retest")
        self.assertEqual(dt.follow(s, quiet, END+600)["state"], "tracking")
        self.assertEqual(dt.follow(s, quiet, s["exitBy"])["state"], "time")
        self.assertLess(dt.follow(s, quiet, s["exitBy"])["net"],0)
        self.assertEqual(dt.follow(s, quiet[1:], s["exitBy"])["state"], "missing")
        quiet[0]=(END,100.6,102,100.5,100.7,50000)
        self.assertEqual(dt.follow(s, quiet, s["exitBy"])["state"], "invalid")

    def test_no_hindsight_targets_or_optimistic_stops(self):
        s=setup()
        def outcome(second, third):
            bars=[(END,100.6,100.7,100.4,100.6,50000), (END+STEP,*second,50000), (END+2*STEP,*third,50000)]
            return dt.follow(s,bars,END+3*STEP)
        unknown=(100.6,102,100.4,100.6)
        target=(100.5,102,100.4,101.5)
        stop=(100.5,102,99,100.1)
        gap=(98,99,97,98)
        self.assertEqual(outcome(unknown,stop)["state"],"stopped")
        self.assertEqual(outcome(unknown,gap)["price"],98)
        self.assertEqual(outcome(stop,target)["state"],"stopped")
        self.assertEqual(outcome(target,stop)["state"],"target")
        self.assertEqual(outcome(gap,target)["state"],"expired")
        self.assertEqual(outcome((101,101.1,100.9,101),target)["state"],"expired")


class ObservationTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/"intraday.json"
        self.plan=SimpleNamespace(lock=threading.Lock(), data=None, warning="")
        self.screen=SimpleNamespace(lock=threading.Lock(), latest={"strategy":primary()}, bounce=dips(), warning="")
        self.watch=SimpleNamespace(lock=threading.Lock(), names=["QQQ","AMD"], errors={},
            rows={n:dict(day=DAY, minutes=minutes(candles()), asOf=END+30, price=100.5) for n in ["AMD","QQQ"]})
        self.obs=dt.Observer(self.path,self.screen,self.plan)

    def test_no_replay_from_late_stale_or_future_quotes(self):
        self.assertEqual(self.obs.view(self.watch, START-10)["state"],"waiting")
        self.obs.update(self.watch, END+29)
        self.obs.update(self.watch, END+91)
        for epoch in [END-1, END+31]:
            self.watch.rows["QQQ"]["asOf"]=epoch
            self.obs.update(self.watch,END+30)
            self.assertEqual(self.obs.view(self.watch,END+30)["state"],"missing")
        self.assertFalse(self.path.exists())

    def test_first_observation_survives_other_pages_and_restart(self):
        self.obs.update(self.watch,END+30)
        self.assertEqual(self.obs.view(self.watch,END+30)["state"],"prepare")
        self.assertEqual(self.obs.view(self.watch,END+130)["state"],"missing")
        restarted=dt.Observer(self.path,self.screen,self.plan)
        self.watch.names=["QQQ"]
        restarted.update(self.watch,END+40)
        self.assertEqual(restarted.view(self.watch,END+40)["signal"]["symbol"], "AMD")
        self.watch.names.append("AMD")
        self.screen.warning="offline"
        self.assertEqual(restarted.view(self.watch,END+50)["state"], "blocked")
        self.watch.rows["AMD"]["minutes"]+=minutes([(END,100.6,101,99,100.7,10000)])
        self.watch.rows["AMD"]["asOf"]=END+STEP+40
        restarted.update(self.watch, END+STEP+40)
        self.assertEqual(restarted.view(self.watch,END+STEP+40)["state"],"invalid")
        self.assertEqual(len(json.loads(self.path.read_bytes())),1)
        self.assertEqual(restarted.view(self.watch,market.market_clock(END)["close"]+10)["recent"][0]["state"],"invalid")

    def test_broken_file_blocks_new_signals(self):
        self.path.write_text("{")
        with self.assertLogs(level="ERROR"):
            bad=dt.Observer(self.path,self.screen,self.plan)
        bad.update(self.watch,END+30)
        self.assertEqual(bad.view(self.watch,END+30)["state"],"storage")
        self.assertEqual(self.path.read_text(),"{")
