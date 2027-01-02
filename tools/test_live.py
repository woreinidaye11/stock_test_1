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
import overnight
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
    def test_extended_session_clock_and_dst(self):
        for day, time, phase in [
            ("2026-12-24","18:00","post"), ("2026-12-24","22:00","closed"),
            ("2026-12-25","02:00","closed"), ("2026-12-28","00:59","closed"),
            ("2026-12-28","01:00","night"), ("2026-12-28","08:59","night"),
            ("2026-12-28","09:00","pre"), ("2026-12-28","14:30","regular"),
            ("2026-12-29","00:45","post"), ("2027-03-15","00:00","night"),
            ("2027-03-15","08:00","pre"), ("2027-03-15","13:30","regular"),
        ]:
            now = at(day,time)
            c = market.market_clock(now)
            self.assertEqual(c["phase"],phase,(day,time))
            slot = market.extra_period(now)
            self.assertEqual(slot and slot[0], phase if phase not in ("regular","closed") else None)
            if phase not in ("closed","regular"):
                self.assertEqual(slot[1], market.phase_day(c,phase))
                self.assertEqual(market.delay(c, now),30)

    def test_extended_bars_preserve_regular_close(self):
        daily = [["2026-12-24",94,101,93,100,999,95,98],["2026-12-28",104,110,101,109,333,98,101]]
        def bar(t,price,v=0):
            return [at("2026-12-28",t),price,price,price,price,v]
        bars = [bar("01:01",102),bar("08:55",103),bar("09:00",104),bar("14:30",105),
                bar("21:00",109,99999),bar("21:01",110),bar("21:02",111)]
        result = market.extra_series(bars,daily,at("2026-12-28","23:59"))
        self.assertEqual(result["night"]["change"],3)
        self.assertEqual(result["pre"]["ref"],100)
        self.assertEqual(result["post"]["ref"],109)
        self.assertEqual(result["post"]["low"],110)
        self.assertIsNone(result["post"]["vwap"])
        self.assertEqual(daily[-1][4],109)
        self.assertNotIn("night",market.extra_series(bars[2:],daily,at("2026-12-28","23:59")))

    def test_optional_overnight_feed_is_delayed(self):
        now = at("2026-12-28","03:00")
        clock = market.market_clock(now)
        opener = Mock()
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = json.dumps({"bars":{"AMD":[
            dict(t="2026-12-28T02:30:00Z",o=100,h=103,l=99,c=101,v=80),
            dict(t="2026-12-28T02:58:00Z",o=102,h=103,l=99,c=102,v=100)]}}).encode()
        opener.open.return_value = response
        with patch.dict("os.environ", {"APCA_API_KEY_ID":"test","APCA_API_SECRET_KEY":"test"}), \
                patch("urllib.request.build_opener",return_value=opener):
            result = overnight.bars("AMD",clock,now)
            self.assertEqual([r[4] for r in result],[101])
            self.assertIn("feed=boats",opener.open.call_args.args[0].full_url)

    def test_default_list_and_codes(self):
        names = market.symbols(market.DEFAULT)
        self.assertEqual(len(names), 12)
        self.assertTrue({"SOXL", "SOXS", "QQQ", "SPY"} <= set(names))
        self.assertEqual(market.symbols([" nasdaq:nvda", "BRK.B", "NVDA"]), ["NVDA", "BRK-B"])
        for invalid in ([], ["bad/name"], ["AA?x"], [1], ["A"]*(market.MAX_SYMBOLS+1)):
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

    def test_a_session_without_trades_has_no_candles(self):
        self.assertEqual(list(market.candles({"indicators":{"quote":[{}]}})), [])
        with self.assertRaises(market.FeedError):
            market.intraday({"indicators":{"quote":[{}]}}, at("2026-12-24","09:30"))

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

    def test_a_stock_gets_the_reading_of_the_scan_and_a_fund_does_not(self):
        stamp = at("2026-12-24","15:00")
        n = 160
        rises = [100+i*.8+(i % 3)*.5 for i in range(n)]
        hist = [(stamp-86400*(n-i),x,x*1.03,x*.99,x,2_000_000) for i,x in enumerate(rises)]
        q = {k:[rises[-1]] for k in ("open","high","low","close")}
        def read(kind):
            doc = {"timestamp":[stamp-60],"indicators":{"quote":[dict(q,volume=[900])]},
                   "meta":{"regularMarketTime":stamp,"regularMarketPrice":rises[-1],"previousClose":rises[-1],"instrumentType":kind}}
            return market.analyze("TEST",doc,hist)["scan"]
        stock = read("EQUITY")
        self.assertEqual(stock["pick"],"near")
        self.assertAlmostEqual(stock["buyAt"],market.scan_rules.needed(rises),places=2)        # while the session runs the level of the evening before counts
        self.assertIsNone(read("ETF"))

    def test_ten_years_carry_their_averages(self):
        stamp = at("2026-12-24","09:30")
        n = 60
        q = {k:[100+i for i in range(n)] for k in ("open","high","low","close","volume")}
        doc = {"timestamp":[stamp-86400*(n-1-i) for i in range(n)],"indicators":{"quote":[q]}}
        with patch.object(market,"fetch",return_value=doc) as fetch:
            rows = market.years("TEST")
        fetch.assert_called_once_with("TEST","1d","10y")
        self.assertEqual((len(rows),rows[-1][0],rows[-1][4]),(n,"2026-12-24",159))
        self.assertEqual([[r[k] is None for k in (6,7,8)] for r in (rows[8],rows[9],rows[20],rows[49])],[[True]*3,[False,True,True],[False,False,True],[False]*3])
        self.assertAlmostEqual(rows[-1][8],today.line([100.+i for i in range(n)],50)[-1],places=3)

    def test_the_daily_chart_covers_a_year(self):
        stamp = at("2026-12-24","16:01")
        q = dict(open=[10],high=[11],low=[9],close=[11],volume=[100])
        doc = {"timestamp":[stamp],"indicators":{"quote":[q]},
               "meta":{"regularMarketTime":stamp, "regularMarketPrice":12, "previousClose":10}}
        hist = [(stamp-86400*n,10,10,9,10,200) for n in range(300,-1,-1)]
        for days, shown in ((hist,market.YEAR), (hist[-40:],40)):
            daily = market.analyze("TEST",doc,days)["daily"]
            self.assertEqual((len(daily),daily[-1][0]),(shown,"2026-12-24"))
            self.assertEqual([b[8] is None for b in daily[:50]], [False]*50 if shown>50 else [True]*40)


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
        with patch.object(market, "fetch", side_effect=market.FeedError("offline")), self.assertLogs(level="WARNING"):
            with self.assertRaises(market.FeedError):
                self.screen.batch()
        self.assertEqual(self.screen.latest["day"], "previous")

    @patch.object(today, "NAMES", [f"A{c}" for c in "ABCDEFGHIJKLMNOPQRST"])
    def test_a_stock_that_stopped_trading_holds_nothing_up(self):
        start, end = market.session(date(2026,12,28))
        last = market.session(date(2026,12,24))[1]
        self.screen.universe.names = set(today.NAMES)
        self.screen.universe.refresh = Mock()
        stopped = {"AA"}
        def fetch(name, interval, period=None, extended=False):
            stamp = last if name in stopped else self.now
            return dict(meta=dict(regularMarketTime=stamp, regularMarketPrice=50.), timestamp=[], indicators=dict(quote=[{}]))
        def daily(name, day, saved, read=screener.Screener.daily):
            if name in stopped:
                return read(self.screen, name, day, saved)
            return {day: (day, 50., 51., 49., 50., 1_000_000)}, self.now
        row = dict(price=50., change=0., five=0., turnoverRatio=1., signal=None, gain=0., half=0., adr=5., side=None)
        self.screen.daily = daily
        for self.now, names, expected in ((start+600, {"AA"}, (1, "报价日期不符")), (start+1200, {"AA"}, (0, screener.QUIET)),
                                          (end+60, {"AA"}, (0, screener.QUIET)), (start+1200, {"AA","AB","AC","AD"}, (4, screener.QUIET))):
            stopped = names
            with patch.object(market, "fetch", fetch), patch("time.time", side_effect=lambda: self.now), patch("time.sleep"), \
                    patch.object(screener, "summarize", lambda name, bars, stamp, running: dict(row, symbol=name, asOf=stamp, _recent={}, ema=50.)):
                self.screen.scan()
            found = self.screen.latest
            self.assertEqual((found["strategy"]["incomplete"], found["missing"]["AA"]), expected)

    def test_a_blank_close_is_taken_from_the_quote(self):
        days = [date(2026,12,23), date(2026,12,24)]
        stamps, end = [market.session(d)[0] for d in days], market.session(days[1])[1]
        def answer(closing):
            quote = dict(open=[90,95], high=[96,99], low=[89,94], close=[95,closing], volume=[10,20])
            return dict(meta=dict(regularMarketTime=end, regularMarketPrice=98.), timestamp=stamps, indicators=dict(quote=[quote]))
        for closing in (98., None):
            with patch.object(market, "fetch", return_value=answer(closing)):
                bars, stamp = self.screen.daily("QQQ", "2026-12-24", None)
            self.assertEqual((bars["2026-12-24"], len(bars), stamp), (("2026-12-24", 95, 99, 94, 98., 20), 2, end))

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
                for route in ("/","/live.css","/live.js","/screen.js","/parallel.js","/mu-review.js","/daily-review.js","/rebound.js","/exits.js","/hybrid.js","/hybrid-results.json","/leverage.js","/chart.js","/practice/","/practice/pools.js","/api/screen","/strength.js","/api/strength"):
                    self.assertEqual(request(route)[0],200)
                for asset in ("luk.js", "luk-results.json", "direction.css", "direction.js"):
                    self.assertEqual(request("/"+asset)[0],200)
                for path in ("/api/direction", "/api/direction?symbol=MU&symbol=AMD", "/api/direction?q=MU+AMD"):
                    self.assertEqual(request(path)[0],400)
                status, answer = request("/api/direction?q=MU+long+or+short")
                self.assertEqual(status,200)
                self.assertEqual(json.loads(answer)["symbol"],"MU")
                for asset in server.LANG_FILES:
                    for base in ("/", "/practice/"):
                        self.assertEqual(request(base + asset)[0], 200)
                for site in ("cross-site", "same-site"):
                    link = {"Sec-Fetch-Site":site, "Sec-Fetch-Mode":"navigate", "Sec-Fetch-Dest":"document"}
                    for home in ("/", "/live.html", "/index.html"):
                        self.assertEqual(request(home + "?from=link", headers=link), request("/"))
                    self.assertEqual(request("/practice", headers=link)[0], 302)
                    self.assertEqual(request("/practice/", headers=link)[0], 200)
                    self.assertEqual(request("/storage.html", headers=link)[0], 200)
                    for api in ("/api/health", "/api/board", "/live.js"):
                        self.assertEqual(request(api, headers=link)[0], 403)
                    self.assertEqual(request("/api/watchlist",'["TSLA"]',{**link,"X-Kantu":"watch"})[0],403)
                    for field, value in (("Sec-Fetch-Mode","cors"), ("Sec-Fetch-Dest","iframe"),
                                         ("Host","other.example"), ("Origin","https://other.example"),
                                         ("X-Forwarded-For","127.0.0.1")):
                        self.assertEqual(request("/", headers={**link,field:value})[0],403)
                self.assertEqual(request("/api/strength?slot=invalid")[0],400)
                self.assertEqual(request("/api/briefings?slot=invalid")[0],400)
                self.assertEqual(request("/api/briefings")[0],200)
                self.assertEqual(request("/briefings.js")[0],200)
                self.assertEqual(request("/api/claude-reports?slot=invalid")[0],400)
                self.assertEqual(request("/api/claude-reports")[0],200)
                self.assertEqual(request("/claude-reports.js")[0],200)
                self.assertEqual(request("/surge-results.json")[0],200)
                with patch.object(market,"years",return_value=[["2026-12-24",1,2,1,2,5,2,2,2]]) as read:
                    for _ in range(2):
                        self.assertEqual(json.loads(request("/api/candles?symbol=nvda&frame=1d")[1])["rows"][0][0],"2026-12-24")
                    self.assertEqual(read.call_count,1)         # once a session for each symbol
                self.assertEqual([request("/api/candles?"+q)[0] for q in ("symbol=XYZ&frame=1d","symbol=NVDA&frame=1h","symbol=NVDA")],[400,400,400])
                self.assertEqual(json.loads(request("/api/candles?symbol=NVDA&frame=5m")[1]),{"rows":[]})
                self.watch.archive = Mock()
                self.watch.archive.history.return_value=[[1,2,3,1,2,5,0,"2026-12-24"]]
                self.assertEqual(len(json.loads(request("/api/candles?symbol=NVDA&frame=5m&extended=1")[1])["rows"]),1)
                self.watch.archive.history.assert_called_once_with("NVDA","5m",True)
                self.watch.archive = None
                with patch.object(market,"years",side_effect=market.FeedError("offline")):
                    self.assertEqual(request("/api/candles?symbol=TSLA&frame=1d")[0],503)
                self.watch.parallel = Mock(latest={"updated":42})
                self.watch.mu_review = Mock(latest={"updated":43})
                self.watch.audit = Mock(latest={"updated":44,"sessions":[]},live={},rebounds={"rows":[]})
                self.watch.exits = Mock(updated=46)
                self.watch.exits.snapshot.return_value={"plans":[]}
                self.watch.exits.request.return_value={"ok":True}
                self.assertEqual(json.loads(request("/api/exits")[1]),{"plans":[]})
                self.assertEqual(request("/api/exits","{}")[0],403)
                self.assertEqual(request("/api/exits","{}",{"X-Kantu":"watch"})[0],200)
                self.assertEqual(json.loads(request("/api/board")[1])["exitAt"],46)
                self.assertEqual(json.loads(request("/api/board")[1])["rebounds"],{"rows":[]})
                self.screen.bounce = {"rows":[],"idle":{"hold":False}}
                self.assertEqual(json.loads(request("/api/board")[1])["dips"],self.screen.bounce)
                self.assertEqual(json.loads(request("/api/daily-review")[1])["updated"],44)
                self.assertEqual(json.loads(request("/api/board")[1])["auditAt"],44)
                self.watch.mu_review.snapshot.return_value={"sessions":[]}
                self.assertEqual(json.loads(request("/api/mu-review")[1]),{"sessions":[]})
                self.assertEqual(json.loads(request("/api/parallel")[1]),{"updated":42})
                self.assertEqual(json.loads(request("/api/board")[1])["parallelAt"],42)
                for route in ("/.git/config","/.kantu-local/cache.json","/practice/../tools/server.py"):
                    self.assertEqual(request(route)[0],404)
                self.assertEqual(request("/api/board",headers={"Host":"other.example"})[0],403)
                self.assertEqual(request("/api/watchlist",'["TSLA"]')[0],403)
                self.assertEqual(request("/api/watchlist",'["TSLA"]',{"X-Kantu":"watch","Origin":"https://other.example"})[0],403)
                self.assertEqual(request("/api/watchlist",'["TSLA"]',{"X-Kantu":"watch"})[0],200)
                self.assertEqual(json.loads(request("/api/board")[1])["selected"],"TSLA")
                httpd.phone = dict(name="example.ts.net", ip="100.64.0.1", login="owner")
                headers = {"Host":"example.ts.net:8765","Origin":"http://example.ts.net:8765","X-Kantu":"watch"}
                self.assertEqual(request("/api/board",headers=headers)[0],403)
                headers["Tailscale-User-Login"] = "someone-else"
                self.assertEqual(request("/api/board",headers=headers)[0],403)
                self.assertEqual(request("/api/parallel",headers=headers)[0],403)
                self.assertEqual(request("/api/direction?symbol=TSLA",headers=headers)[0],403)
                self.assertEqual(request("/api/exits",headers=headers)[0],403)
                self.assertEqual(request("/api/exits","{}",headers)[0],403)
                self.assertEqual(request("/api/mu-review",headers=headers)[0],403)
                self.assertEqual(request("/api/daily-review",headers=headers)[0],403)
                self.assertEqual(request("/api/strength?brief=1",headers=headers)[0],403)
                self.assertEqual(request("/api/briefings",headers=headers)[0],403)
                headers["Tailscale-User-Login"] = "owner"
                self.assertEqual(request("/api/board",headers=headers)[0],200)
                self.assertEqual(request("/api/direction?symbol=TSLA",headers=headers)[0],200)
                self.assertEqual(json.loads(request("/api/parallel",headers=headers)[1]),{"updated":42})
                self.assertEqual(json.loads(request("/api/mu-review",headers=headers)[1]),{"sessions":[]})
                self.assertEqual(json.loads(request("/api/daily-review",headers=headers)[1])["updated"],44)
                self.assertEqual(json.loads(request("/api/exits",headers=headers)[1]),{"plans":[]})
                self.assertEqual(request("/api/strength",headers=headers)[0],200)
                self.assertEqual(request("/api/briefings",headers=headers)[0],200)
                self.assertEqual(request("/api/watchlist",'["QQQ"]',headers)[0],200)
                self.assertEqual(self.watch.names, ["QQQ"])
                self.assertEqual(request("/api/stop","{}",headers)[0],403)
            finally:
                httpd.shutdown()


if __name__ == "__main__":
    unittest.main()
