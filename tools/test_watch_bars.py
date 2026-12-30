"""Watchlist candle persistence, replay separation, gap handling and selection."""
from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import daytrade_study as study
import journal
import market
import watch_bars as archive

DAY = "2026-12-28"
OPEN, CLOSE = market.session(date.fromisoformat(DAY))


def bars(n, start=OPEN, volume=20):
    return [(start+i*60, 100+i, 103+i, 99+i, 102+i, volume) for i in range(n)]


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/"watch-bars.sqlite3"
        self.a=archive.Archive(self.path)
        self.book=journal.Journal(self.path.with_name("events.sqlite3"))

    def put(self,n=5):
        self.a.save(archive.minutes("SOXS",DAY,"regular",bars(n),CLOSE,CLOSE))

    def test_complete_five_only_and_no_future_candles(self):
        row=dict(symbol="SOXS",day=DAY,minutes=bars(6),asOf=OPEN+300)
        self.a.capture(row,OPEN+299)
        self.assertEqual(self.a.report(["SOXS"])["totals"],{"1m":4})
        self.a.capture(row,OPEN+300)
        result=self.a.report(["SOXS"])
        self.assertEqual(result["totals"],{"1m":5,"5m":1})
        r=result["rows"][0]
        self.assertEqual([r[k] for k in ("o","h","l","c","v","stamp","live")],[100,107,99,106,100,OPEN+300,1])
        self.a.capture(row,OPEN+500)
        self.put()
        restarted=archive.Archive(self.path)
        self.assertEqual(restarted.report(["SOXS"])["rows"],[r])

    def test_the_chart_gets_older_bars_by_their_start(self):
        self.put(10)
        self.a.save(archive.minutes("SOXS",DAY,"pre",bars(5,OPEN-600),OPEN,OPEN))
        self.a.save(archive.samples("SOXS",DAY,[(OPEN-48600+2,49),(OPEN-48600+59,50)],OPEN))
        self.a.save(archive.minutes("A",DAY,"regular",bars(5),CLOSE,CLOSE))
        rows=self.a.history("SOXS","5m")
        self.assertEqual(rows,[[OPEN,100,107,99,106,100,0,DAY],[OPEN+300,105,112,104,111,100,0,DAY]])
        wide=self.a.history("SOXS","5m",True)
        self.assertEqual([r[0] for r in wide],[OPEN-600,OPEN,OPEN+300])
        self.assertEqual(archive.PHASES[wide[0][6]],"pre")
        self.assertEqual([r[0] for r in self.a.history("SOXS","1m")][:2],[OPEN,OPEN+60])
        self.assertEqual(self.a.history("B","5m"),[])
        with self.assertRaises(ValueError):
            self.a.history("SOXS","1d")

    def test_gap_fill_and_incomplete_volume(self):
        b=bars(5,OPEN-600,0)
        def capture(points):
            self.a.save(archive.minutes("A",DAY,"pre",points,OPEN,OPEN))
        capture(b[:2]+b[3:])
        self.assertEqual(self.a.report(["A"])["totals"],{"1m":4})
        capture(b)
        r=self.a.report(["A"])["rows"][0]
        self.assertIsNone(r["v"])
        self.assertEqual((r["phase"],r["kind"]),("pre","aggregate"))

    def test_no_overnight_ohlc_from_sample_and_no_overwriting_true_candles(self):
        start=OPEN-48600
        points=[(start+2,49),(start+59,50),(start+287,51)]
        self.a.save(archive.samples("A",DAY,points,OPEN))
        result=self.a.report(["A"],phase="night")
        self.assertEqual(result["totals"],{})
        r=result["rows"][0]
        self.assertEqual((r["c"],r["o"],r["h"],r["l"],r["v"],r["kind"]),(51,None,None,None,None,"sample"))
        self.a.save(archive.minutes("A",DAY,"night",bars(5,start),OPEN,OPEN,"Alpaca BOATS"))
        self.a.save(archive.samples("A",DAY,points,OPEN))
        r=self.a.report(["A"],phase="night")["rows"][0]
        self.assertEqual((r["c"],r["source"]),(106,"Alpaca BOATS"))

    def test_delayed_bars_and_half_day_close(self):
        start=OPEN-48600
        extra=dict(day=DAY,source="Alpaca BOATS",minutes=bars(5,start),asOf=start+240)
        row=dict(symbol="A",minutes=[],extra={"night":extra})
        self.a.capture(row,start+1199)
        self.assertEqual(self.a.report(["A"])["totals"],{"1m":4})
        self.a.capture(row,start+1200)
        self.assertEqual(self.a.report(["A"])["rows"][0]["live"],0)
        day="2026-12-24"
        close=archive.bounds(day,"regular")[1]
        row=dict(symbol="B",day=day,minutes=bars(7,close-300),daily=[(day,50,51,49,50,50)],asOf=close-1)
        self.a.capture(row,close+30)
        self.assertEqual(self.a.report(["B"])["totals"],{"1m":4})
        row["asOf"]=close+120
        self.a.capture(row,close+120)
        self.assertEqual(self.a.report(["B"])["totals"],{"1m":5,"5m":1,"1d":1})

    def test_filters_indicators_and_paging_do_not_look_forward(self):
        self.put(35)
        a=self.a.report(["SOXS","MU"],"1m")
        self.assertEqual(a["covered"]["1m"],1)
        self.assertEqual(a["rows"][1]["count"],0)
        self.assertEqual((a["rows"][0]["ma5"],a["rows"][0]["ma20"],a["rows"][0]["rsi"]),(134,126.5,100))
        b=self.a.report(["SOXS"],"1m","regular","SOXS",DAY,page=3)
        self.assertEqual((b["page"],len(b["rows"]),b["rows"][0]["ma5"]),(1,11,110))
        self.assertNotIn("rsi",b["rows"][0])
        self.assertEqual(self.a.report(["MU"])["totals"],{})
        self.assertEqual(self.a.report(["SOXS"],"1m","post")["count"],0)
        for kwargs in (dict(frame="10m"),dict(symbol="MU"),dict(day="x"),dict(phase="other")):
            with self.assertRaises(ValueError):
                self.a.report(["SOXS"],**kwargs)

    def test_daily_date_filter_keeps_prior_closes(self):
        for i in range(20):
            d=str(date(2026,11,1)+timedelta(days=i))
            self.a.save([archive.candle("A","1d","regular",d,archive.bounds(d,"regular")[1],
                         (d,100,122,99,100+i,10000),"Y","feed",OPEN)])
        r=self.a.report(["A"],"1d",day=d,symbol="A")
        self.assertEqual((r["count"],len(r["rows"]),r["rows"][0]["ma20"]),(1,1,109.5))

    def test_first_seen_identity_and_source_priority(self):
        self.put()
        alternate=archive.candle("SOXS","5m","regular",DAY,OPEN+300,(OPEN,99,99,99,99,1),
                                 "Y","feed",OPEN+300,True)
        self.a.save([alternate])
        r=self.a.report(["SOXS"])["rows"][0]
        self.assertEqual((r["kind"],r["c"],r["live"]),("aggregate",106,0))

    def test_backfill_replays_without_making_live_signals(self):
        values=bars(35)
        def fetch(symbol,frame,period,extended=False):
            return [values[0]] if frame=="1d" else values
        with patch("market.fetch",side_effect=fetch),patch("market.candles",side_effect=lambda r:r),patch("time.time",return_value=CLOSE+1800):
            self.a.backfill("MU",self.book,pause=0)
        self.assertEqual(self.a.report(["MU"])["totals"],{"1d":1,"1m":35,"5m":7})
        self.assertEqual(self.book.report()["stats"]["total"],0)

    def test_watchlist_filter_preserves_all_events(self):
        for s in ("SOXL","AMD"):
            self.book.days(s,[(DAY,100,101,98,99,100)],{DAY:"short"})
        self.assertEqual(self.book.report(names=[])["stats"]["total"],0)
        self.assertEqual(self.book.report(names=["AMD"])["rows"][0]["symbol"],"AMD")
        self.assertEqual(self.book.report(names=["AMD"],symbol="SOXL")["rows"],[])
        self.assertEqual(self.book.report()["stats"]["total"],2)

    def test_watch_study_excludes_open_sessions_and_other_tickers(self):
        self.put()
        local=self.path.parent
        (local/"watchlist.json").write_text('["QQQ","MU"]')
        self.a.save(archive.minutes("QQQ",DAY,"regular",bars(5),CLOSE,CLOSE))
        with self.assertRaises(ValueError):
            study.watch_sessions(local,CLOSE-1)
        names,history=study.watch_sessions(local,CLOSE)
        self.assertEqual(names,["QQQ","MU"])
        self.assertEqual(list(history[DAY]),["QQQ"])
        self.assertEqual(history[DAY]["QQQ"][0][0],OPEN)
        result=dict(first=DAY,last=DAY,sessions_by_symbol=dict(QQQ=1,MU=0),empty=dict(trades=1),empty_complete={})
        study.save_summary(result,local)
        self.assertEqual(self.a.comparison(names[::-1]),result)
        self.assertIsNone(self.a.comparison(["QQQ","AMD"]))
        (local/"watchlist.json").write_text(json.dumps(["MU"]))
        with self.assertRaises(ValueError):
            study.watch_sessions(local,CLOSE)
