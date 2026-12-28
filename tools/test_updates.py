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
        with tempfile.TemporaryDirectory() as root:
            watch = server.Watch(Path(root), Mock())
            watch.started, watch.due = 100, 130
            watch.connected()
            self.assertEqual(watch.due, 115)
            watch.due = 500
            watch.connected()
            self.assertEqual(watch.due, 500)
            watch.due = 130
            watch.retry["SOXS"] = 130
            watch.connected()
            self.assertEqual(watch.due, 130)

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
        self.assertCountEqual(initial["topics"], ["board","korea","screen","journal"])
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
