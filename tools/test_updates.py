"""Offline coverage for the dashboard event stream and shared quote cadence."""
import gzip
import http.client
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import market
import server
from updates import Updates


class UpdatesTests(unittest.TestCase):
    def test_coalesce_per_reader_and_release_on_close(self):
        bus = Updates()
        self.assertFalse(bus.viewing())
        with bus.subscribe() as a:
            self.assertTrue(bus.viewing())
            self.assertEqual(bus.after(a, 0), (a, []))
            bus.publish("board")
            with bus.subscribe() as b:
                bus.publish("korea")
                bus.publish("korea")
                self.assertEqual(bus.after(b, 0)[1], ["korea"])
                newest, topics = bus.after(a, 0)
                self.assertCountEqual(topics, ["board", "korea"])
                self.assertEqual(bus.after(newest, 0)[1], [])
            self.assertTrue(bus.viewing())
        self.assertFalse(bus.viewing())

    def test_market_cadence(self):
        for phase in ("regular", "pre", "night", "post"):
            self.assertEqual(market.delay(dict(phase=phase), 0, True), 15)
            self.assertEqual(market.delay(dict(phase=phase), 0, False), 30)
        closed = dict(phase="closed", boundary=600)
        self.assertEqual(market.delay(closed, 10, True), market.delay(closed, 10, False))

    def test_first_connection_respects_retries_and_market_closure(self):
        now = 1798419600
        with tempfile.TemporaryDirectory() as root, patch("time.time", return_value=now):
            watch = server.Watch(Path(root), Mock())
            watch.names = ["SOXS"]
            watch.last_poll["SOXS"] = now
            watch.due = now+30
            with watch.updates.subscribe("SOXS", korea=False):
                watch.connected()
                self.assertEqual(watch.due, now+15)
                watch.due = now+500
                with patch("time.time", return_value=now-3600):
                    watch.connected()
                    self.assertEqual(watch.due, now+2)
                watch.due = now+30
                watch.retry["SOXS"] = now+30
                watch.connected()
                self.assertEqual(watch.due, now+30)

    def test_focus_tracks_multiple_pages_and_does_not_speed_up_korea(self):
        now = 1798419600+14*3600
        with tempfile.TemporaryDirectory() as root:
            watch = server.Watch(Path(root), Mock())
            watch.names = ["NVDA","AMD","SOXL","SOXS","AAPL"]
            watch.last_poll = dict.fromkeys(watch.names, now)
            bus = watch.updates
            def waits():
                return {k:v-now for k,v in watch.schedule(market.market_clock(now), now).items()}
            with bus.subscribe("NVDA", korea=False):
                self.assertFalse(bus.viewing(korea=True))
                self.assertEqual(waits(), {"NVDA":5,"AMD":15,"SOXL":5,"SOXS":5,"AAPL":15})
                with bus.subscribe("AMD",korea=True), bus.subscribe("NVDA",korea=False):
                    self.assertTrue(bus.viewing(korea=True))
                    self.assertEqual(waits()["AMD"],5)
                    watch.retry["SOXS"] = now+90
                    self.assertEqual(waits()["SOXS"],90)
                self.assertEqual(waits()["AMD"],15)
                self.assertEqual(waits()["NVDA"],5)
            self.assertEqual(waits()["NVDA"],30)

    def test_focus_round_only_fetches_due_watch_symbols(self):
        now = 1798419600+14*3600
        with tempfile.TemporaryDirectory() as root, patch("time.time", return_value=now):
            watch = server.Watch(Path(root), Mock())
            watch.names = ["NVDA","SOXS","SOXL","AMD","TSLA"]
            watch.last_poll = dict.fromkeys(watch.names,now-5)
            watch.feed.read.return_value = {"asOf":now}
            with watch.updates.subscribe("AMD",korea=False):
                watch.update()
                self.assertCountEqual([call.args[0] for call in watch.feed.read.call_args_list],
                                      ["AMD","SOXL","SOXS"])
                self.assertEqual(watch.due,now+5)

    def test_fresh_overnight_trade_required_for_fast_interval(self):
        now = 1798419600+600
        clock = market.market_clock(now)
        with tempfile.TemporaryDirectory() as root:
            watch = server.Watch(Path(root), Mock())
            watch.names = ["SOXL","SOXS"]
            watch.last_poll = dict.fromkeys(watch.names, now)
            def quote(age):
                return dict(extra={"night":dict(day=market.phase_day(clock,"night"),asOf=now-age)})
            watch.rows = {"SOXL":quote(10),"SOXS":quote(900)}
            with watch.updates.subscribe("SOXL", korea=False):
                self.assertEqual(watch.schedule(clock,now),{"SOXL":now+5,"SOXS":now+15})

    def test_an_older_answer_is_no_failure(self):
        now = 1798419600+14*3600
        with tempfile.TemporaryDirectory() as root, patch("time.time", return_value=now):
            watch = server.Watch(Path(root), Mock())
            watch.names = ["SOXL"]
            watch.rows["SOXL"] = dict(asOf=now-5, price=38)
            watch.errors["SOXL"] = "offline"
            watch.feed.read.return_value = dict(asOf=now-20, price=37)
            watch.update()
            self.assertEqual((watch.rows["SOXL"]["price"], watch.errors, watch.retry), (38, {}, {}))

    def test_a_failing_symbol_does_not_delay_the_others(self):
        now = 1798419600+14*3600
        with tempfile.TemporaryDirectory() as root, self.assertLogs(level="WARNING"):
            watch = server.Watch(Path(root), Mock())
            watch.names = ["VRNS", "SOXL"]
            bad = {"VRNS"}
            def read(symbol):
                if symbol in bad:
                    raise market.FeedError("offline")
                return dict(asOf=now)
            watch.feed.read.side_effect = read
            waits = []
            for _ in range(7):
                with patch("time.time", return_value=now):
                    watch.update()
                waits.append(watch.retry["VRNS"]-now)
                now = watch.retry["VRNS"]
            self.assertEqual(waits, [30, 60, 120, 240, 480, 900, 900])
            bad.add("SOXL")
            with patch("time.time", return_value=now):
                watch.update()
            self.assertEqual(watch.retry["SOXL"]-now, 30)
            bad.clear()
            with patch("time.time", return_value=now+900):
                watch.update()
            self.assertEqual((watch.errors, watch.retry, watch.failures), ({}, {}, {}))

    def test_overnight_rate_limit_reaches_watch_backoff(self):
        now = 1798419600
        feed = market.Feed()
        feed.regular["SOXL"] = dict(day=market.market_clock(now)["day"], fetched=now)
        with patch("time.time", return_value=now), patch.object(market, "fetch", side_effect=market.RateLimited):
            with self.assertRaises(market.RateLimited):
                feed.read("SOXL")

    def test_watch_publishes_edits_and_skips_stale_funds(self):
        now = 1798419600  # 20:00 on Sunday in New York
        clock = market.market_clock(now)
        bus = Updates()
        with tempfile.TemporaryDirectory() as root, patch("time.time", return_value=now):
            watch = server.Watch(Path(root), Mock(), updates=bus)
            with bus.subscribe() as cursor:
                watch.edit(["SOXL","SOXS"])
                cursor, topics = bus.after(cursor, 0)
                self.assertEqual(topics, ["board"])
                watch.wake.clear()
                stamp = clock["close"]
                def read(symbol):
                    return dict(symbol=symbol, price=20, change=2, day=clock["day"], fetched=now,
                                asOf=stamp if symbol=="SOXL" else stamp-121, signal=None, side="short",
                                minutes=[[stamp,20,20,20,20,100]])
                watch.feed.read.side_effect = read
                watch.update()
                self.assertCountEqual(bus.after(cursor, 0)[1], ["board", "journal"])
                result = watch.snapshot("SOXL")
                self.assertEqual(result["due"], now+15)
                self.assertEqual([r["symbol"] for r in result["funds"]], ["SOXL"])
                self.assertEqual(result["chips"]["focus"], "SOXS")
                watch.errors["SOXL"] = "offline"
                self.assertFalse(watch.snapshot("SOXS")["chips"]["signals"])


class StreamTests(unittest.TestCase):
    def setUp(self):
        httpd = self.httpd = server.ThreadingHTTPServer((server.HOST, 0), server.Handler)
        self.addCleanup(httpd.server_close)
        httpd.updates = Updates()
        httpd.watch = Mock()
        httpd.screen = Mock(progress=12)
        httpd.korea = Mock()
        httpd.korea.snapshot.return_value = dict(rows=[], state="missing")
        threading.Thread(target=httpd.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(httpd.shutdown)

    def connect(self, headers=None, route="/api/events"):
        conn = http.client.HTTPConnection(server.HOST, self.httpd.server_port, timeout=2)
        self.addCleanup(conn.close)
        conn.request("GET", route, headers=headers or {})
        response = conn.getresponse()
        self.addCleanup(response.close)
        return response

    def frame(self, response):
        line = response.readline()
        self.assertTrue(line.startswith(b"data: "))
        self.assertEqual(response.readline(), b"\n")
        return json.loads(line[6:])

    def test_compression_only_on_opted_in_json(self):
        payload = {"data": "abcdef"*900}
        self.httpd.screen.snapshot.return_value = payload
        response = self.connect({"Accept-Encoding":"deflate, gzip"}, "/api/screen")
        self.assertEqual(response.getheader("Content-Encoding"), "gzip")
        self.assertEqual(json.loads(gzip.decompress(response.read())), payload)
        plain = self.connect({"Accept-Encoding":"gzip;q=0"}, "/api/screen")
        self.assertIsNone(plain.getheader("Content-Encoding"))
        self.assertEqual(json.loads(plain.read()), payload)

    def test_snapshot_incremental_and_reconnect(self):
        response = self.connect({"Accept-Encoding":"gzip"})
        self.assertIsNone(response.getheader("Content-Encoding"))
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers.get_content_type(), "text/event-stream")
        self.assertIn("no-store", response.getheader("Cache-Control"))
        self.assertTrue(response.readline().startswith(b"retry: "))
        initial = self.frame(response)
        self.assertCountEqual(initial["topics"], ["board","korea","screen","journal","plan"])
        self.assertEqual(initial["korea"]["state"], "missing")
        self.httpd.updates.publish("progress")
        message = self.frame(response)
        self.assertEqual(message["progress"], 12)
        self.assertNotIn("korea", message)
        response.close()
        self.httpd.korea.snapshot.return_value = dict(rows=[], state="closed")
        self.httpd.updates.publish("korea")
        fresh = self.connect()
        fresh.readline()
        self.assertEqual(self.frame(fresh)["korea"]["state"], "closed")

    def test_us_page_excludes_korea_payload(self):
        response = self.connect(route="/api/events?symbol=SOXL&korea=0")
        response.readline()
        initial = self.frame(response)
        self.assertNotIn("korea",initial["topics"])
        self.assertNotIn("korea",initial)
        self.assertFalse(self.httpd.updates.viewing(korea=True))
        self.assertEqual(self.httpd.updates.focused(), {"SOXL"})
        self.httpd.updates.publish("board","korea")
        self.assertEqual(self.frame(response)["topics"], ["board"])

    def test_access_control_precedes_subscription(self):
        self.assertEqual(self.connect({"Origin":"https://elsewhere.example"}).status, 403)
        self.assertEqual(self.connect({"Sec-Fetch-Site":"cross-site"}).status, 403)
        self.httpd.phone = dict(ip="100.64.0.1", name="pc.example", login="owner")
        headers = {"Host":"pc.example:8765", "Origin":"http://pc.example:8765"}
        self.assertEqual(self.connect(headers).status, 403)
        headers["Tailscale-User-Login"] = "other"
        self.assertEqual(self.connect(headers).status, 403)
        self.assertFalse(self.httpd.updates.viewing())
        headers["Tailscale-User-Login"] = "owner"
        self.assertEqual(self.connect(headers).status, 200)


if __name__ == "__main__":
    unittest.main()
