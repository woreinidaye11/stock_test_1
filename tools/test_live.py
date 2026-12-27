"""Offline tests. Run with python -m unittest discover -s tools."""
import http.client
import json
import tempfile
import threading
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import market
import screener
import server
import today


def at(day, clock):
    return int(datetime.fromisoformat(day+"T"+clock).replace(tzinfo=timezone.utc).timestamp())


def daily_bars():
    # A liquid rising series with a closing peak four sessions before the pullback.
    prices = [30+i*.25 for i in range(150)] + [70, 69, 68, 67.8, 67.5]
    return [(str(i), p-.5, p+2, p-3, p, 2_000_000) for i, p in enumerate(prices)]


class MarketTests(unittest.TestCase):
    def test_default_list_and_codes(self):
        names = market.symbols(market.DEFAULT)
        self.assertEqual(len(names), 12)
        self.assertTrue({"SOXL", "SOXS", "QQQ", "SPY"} <= set(names))
        self.assertEqual(market.symbols([" nasdaq:nvda", "BRK.B", "NVDA"]), ["NVDA", "BRK-B"])
        for invalid in ([], ["bad/name"], ["AA?x"], [1], ["A"]*21):
            with self.assertRaises(ValueError):
                market.symbols(invalid)

    def test_dst_half_day_holiday_weekend(self):
        for day, start, end in (("2026-12-24", "14:30", "18:00"),
                                ("2027-03-12", "14:30", "21:00"),
                                ("2027-03-15", "13:30", "20:00"),
                                ("2027-11-08", "14:30", "21:00")):
            self.assertEqual(market.session(date.fromisoformat(day)), (at(day,start),at(day,end)))
            self.assertTrue(market.market_clock(at(day,start))["open"])
            self.assertFalse(market.market_clock(at(day,end))["open"])
        for day in ("2026-12-25", "2026-12-26", "2026-12-27"):
            clock = market.market_clock(at(day, "15:10"))
            self.assertEqual(clock["day"], "2026-12-24")
            self.assertFalse(clock["open"])
            self.assertEqual(clock["nextOpen"], at("2026-12-28", "14:30"))

    def test_open_refresh_and_staleness(self):
        now = at("2026-12-28","16:00")
        clock = market.market_clock(now)
        self.assertEqual(market.delay(clock, now), 30)
        self.assertFalse(market.stale({"day":clock["day"], "asOf":now-10},clock,now))
        self.assertTrue(market.stale({"day":clock["day"], "asOf":now-121},clock,now))

    def test_shared_pullback_rules(self):
        bars = daily_bars()
        i = len(bars)-1
        for kind, close in [("look",67.5), ("soon",66.9), (None,72)]:
            bars[-1] = ("154",67,73,64,close,2_000_000)
            s = today.study(bars)
            hit = today.fit(s,i)
            self.assertEqual(hit and hit["k"], kind)
            self.assertEqual(screener.summarize("TEST",bars,1)["signal"],kind)
        self.assertIsNone(today.pullback(s, 129))

    def test_minute_gaps_and_volume(self):
        start, end = market.session(date(2026,12,24))
        series = [[start+i*60,10+i,11+i,9+i,10+i,1] for i in range(31)]
        s = market.minute_study(series)
        self.assertEqual((s["rsi"],s["m30"],s["vwap"],s["volume"]), (100,300,25,31))
        del series[-6]
        s = market.minute_study(series)
        self.assertEqual(s["missing"],1)
        self.assertIsNone(s["m5"])
        self.assertIsNone(market.rsi([1,2]))
        self.assertEqual(market.rsi([1]*15),50)
        q = dict(open=[1,2,2,3],high=[1,2,3,3],low=[1,2,2,3],close=[1,2,2,3],volume=[5,0,30,0])
        doc = {"timestamp":[start-60,start,end-60,end],"indicators":{"quote":[q]}}
        bars = market.intraday(doc,end)
        self.assertEqual(bars, [[start,2,2,2,2,0],[end-60,2,3,2,3,30]])

    def test_current_daily_bar_is_replaced_once(self):
        stamp = at("2026-12-24","16:01")
        q = dict(open=[10,11],high=[11,12],low=[9,10],close=[11,12],volume=[100,200])
        doc = {"timestamp":[stamp-60,stamp],"indicators":{"quote":[q]},
               "meta":{"regularMarketTime":stamp, "regularMarketPrice":12, "previousClose":10}}
        hist = [(stamp-86400,10,10,9,10,200), (stamp,10,11,10,11,100)]
        result = market.analyze("TEST",doc,hist)
        self.assertEqual(len(result["daily"]),2)
        self.assertEqual(result["daily"][-1][1:6],[10,12,9,12,300])
        self.assertEqual(result["change"],20)
        self.assertIsNone(result["check"])


class ServiceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.watch = server.Watch(self.root, Mock())
        self.screen = screener.Screener(self.root/"screen.json")

    def test_errors_preserve_snapshot(self):
        self.watch.edit(["NVDA"])
        self.watch.rows["NVDA"] = dict(price=91, change=1, day="2026-12-24", asOf=1, fetched=1,
                                      signal=None,minutes=[[1,1,1,1,91,1]])
        self.watch.feed.read.side_effect = market.FeedError("offline")
        with self.assertLogs(level="WARNING"):
            self.watch.update()
        q = self.watch.snapshot("NVDA")["quotes"][0]
        self.assertEqual((q["price"],q["error"]),(91,"offline"))
        restored = server.Watch(self.root, Mock())
        self.assertEqual(restored.names,["NVDA"])
        self.assertTrue(restored.errors["NVDA"])

    @patch.object(today, "NAMES", ["AAA","BBB","CCC"])
    def test_incomplete_scan_never_replaces_previous(self):
        self.screen.latest = {"day":"previous"}
        self.screen.read = Mock(side_effect=market.FeedError("offline"))
        with self.assertRaises(market.FeedError):
            self.screen.batch()
        self.assertEqual(self.screen.latest, {"day":"previous"})

    def test_local_server(self):
        with server.ThreadingHTTPServer((server.HOST,0),server.Handler) as httpd:
            httpd.watch, httpd.screen = self.watch,self.screen
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            def request(route, data=None, headers=None):
                conn = http.client.HTTPConnection(server.HOST,httpd.server_port,timeout=3)
                try:
                    conn.request("GET" if data is None else "POST",route,data,headers or {})
                    res = conn.getresponse()
                    return res.status,res.read()
                finally:
                    conn.close()
            try:
                for route in ("/","/live.css","/live.js","/screen.js","/practice/","/practice/pools.js","/api/screen"):
                    self.assertEqual(request(route)[0],200)
                for route in ("/.git/config","/.kantu-local/cache.json","/practice/../tools/server.py"):
                    self.assertEqual(request(route)[0],404)
                self.assertEqual(request("/api/board",headers={"Host":"other.example"})[0],403)
                self.assertEqual(request("/api/watchlist",'["TSLA"]')[0],403)
                self.assertEqual(request("/api/watchlist",'["TSLA"]',{"X-Kantu":"watch","Origin":"https://other.example"})[0],403)
                self.assertEqual(request("/api/watchlist",'["TSLA"]',{"X-Kantu":"watch"})[0],200)
                self.assertEqual(json.loads(request("/api/board")[1])["selected"],"TSLA")
            finally:
                httpd.shutdown()


if __name__ == "__main__":
    unittest.main()
