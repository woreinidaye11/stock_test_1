import http.client
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import market
import market_news as news
import server


NOW = 1798444800  # 03:00 ET, 2026-12-28
LINK = "https://news.google.com/rss/articles/abc?oc=5"


def rss(title="AI chip exports - Reuters", date="Mon, 28 Dec 2026 07:00:00 GMT", link=LINK, source="www.reuters.com"):
    return (f'<rss><channel><item><title>{title}</title><pubDate>{date}</pubDate><link>{link}</link>'
            f'<source url="https://{source}">Reuters</source></item></channel></rss>').encode()


class HeadlineTests(unittest.TestCase):
    def test_source_and_dates(self):
        row, = news.parse(rss(), NOW)
        self.assertEqual((row["title"], row["source"], row["topic"]), ("AI chip exports", "Reuters", "policy"))
        self.assertEqual(row["published"], NOW-3600)
        for date in ("", "invalid", "Mon, 28 Dec 2026 07:00:00", "Mon, 28 Dec 2026 08:00:01 GMT",
                     "Thu, 24 Dec 2026 07:00:00 GMT"):
            self.assertEqual(news.parse(rss(date=date), NOW), [])

    def test_untrusted_sources_links_and_documents(self):
        self.assertFalse(news.parse(rss(source="reuters.com.evil.test"), NOW))
        for link in ("javascript:alert(1)", "http://news.google.com/rss/articles/b",
                     "https://news.google.com@evil.test/rss/articles/a", "https://www.cnbc.com.evil.test/"):
            self.assertFalse(news.parse(rss(link=link), NOW))
        for data in (b"<!DOCTYPE rss>"+rss(), b"<html/>", b"x"*(news.LIMIT+1)):
            with self.assertRaises(ValueError):
                news.parse(data, NOW)

    def test_relevant_topics(self):
        for title, expected in [
            ("US military hits targets", "conflict"), ("Fed leaves interest rates unchanged", "rates"),
            ("Micron raises earnings outlook", "earnings"), ("Megaspeed charged in Nvidia case", "legal"),
            ("Nasdaq futures fall", "market"), ("TSMC adds capacity", "chips"), ("Football playoffs", None)
        ]:
            self.assertEqual(news.topic(title), expected)
        row, = news.parse(rss("Central bank interest rates", link="https://www.cnbc.com/story"), NOW)
        self.assertEqual(row["source"], "CNBC")


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.watch = server.Watch(Path(temp.name), Mock())
        self.screen = Mock(lock=threading.Lock(), latest=None, bounce=None)
        self.store = self.watch.news
        self.clock = market.market_clock(NOW)
        self.assertEqual(self.clock["phase"], "night")

    def sample(self, symbol, age, price):
        self.watch.nights.record(symbol, dict(symbol=symbol, price=price, change=-1, asOf=NOW-age,
                                 day=market.phase_day(self.clock, "night"), phase="night"), NOW)

    def view(self, now=NOW):
        with patch("market_news.time.time", return_value=now):
            return news.context(self.watch, self.screen)

    def test_real_prices_only_and_confirmed_signal(self):
        self.sample("SOXX", 30, 137)
        self.sample("QQQ", 121, 670)
        self.sample("SMH", -1, 433)
        self.watch.rows["SOXL"] = dict(day=self.clock["day"], asOf=self.clock["close"], side="short")
        self.screen.bounce = {"rows":[{"day":"2026-12-23"}, {"day":"2026-12-24"}]}
        view = self.view()
        self.assertEqual(list(view["prices"]), ["SOXX"])
        self.assertEqual(view["chips"]["focus"], "SOXS")
        self.assertEqual(view["bounce"], [{"day": "2026-12-24"}])
        self.watch.rows["SOXL"]["asOf"] -= 1
        self.assertIsNone(self.view()["chips"]["focus"])

    def test_direct_overnight_fund_trade_appears_only_while_fresh(self):
        self.sample("SOXX", 10, 137)
        self.sample("SOXS", 2, 42)
        self.assertEqual(self.view()["prices"]["SOXS"]["price"], 42)
        self.assertNotIn("SOXL", self.view()["prices"])
        self.assertNotIn("SOXS", self.view(NOW+120)["prices"])

    def test_regular_session_uses_available_stocks_without_inventing_an_index(self):
        opening = self.clock["nextOpen"]
        row = dict(day=market.market_clock(opening)["day"], asOf=opening, price=140, change=-2)
        self.watch.rows.update(NVDA=row, AMD=row, MU=dict(row, day=self.clock["day"]))
        self.watch.errors["AMD"] = "offline"
        self.assertEqual(list(self.view(opening+10)["prices"]), ["NVDA"])
        self.assertFalse(self.view(opening+125)["prices"])

    def test_regular_news_keeps_only_prior_close_decisions_due_today(self):
        opening = self.clock["nextOpen"]
        today = market.market_clock(opening)["day"]
        due = dict(index="SMH", fund="SOXL", day=self.clock["day"], next=today, action="wait")
        self.screen.bounce = {"rows": [due, dict(due, next=self.clock["day"]), dict(day=today)]}
        self.assertEqual(self.view(opening+10)["bounce"], [due])

    def test_first_observation_immutable_through_restarts_and_outages(self):
        self.sample("SOXX", 35, 137)
        rows = news.parse(rss(), NOW)
        self.store.store([rows, rows, None], self.view())
        self.assertEqual(self.store.working, 2)
        again = news.News(self.store.path)
        self.sample("SOXX", 0, 138)
        again.store([rows], self.view(NOW+10))
        again.store([None]*3, self.view(NOW+20))
        item, = again.items
        self.assertEqual(item["seen"], NOW)
        self.assertEqual(item["atFirst"]["SOXX"]["price"], 137)
        self.assertEqual((again.last, again.working), (NOW+10, 0))
        with patch("market_news.time.time", return_value=NOW-1):
            self.assertFalse(again.snapshot(self.watch, self.screen)["items"])
        again.store([[]], self.view(NOW+news.WINDOW))
        self.assertFalse(again.items)

    def test_changed_title_is_seen_later_even_when_the_publisher_keeps_the_date(self):
        self.store.store([news.parse(rss(), NOW)], self.view())
        self.store.store([news.parse(rss("US limits AI chip exports"), NOW)], self.view(NOW+30))
        self.assertEqual(self.store.items[0]["seen"], NOW+30)
        db = sqlite3.connect(self.store.path)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT seen FROM stories ORDER BY seen").fetchall(), [(NOW,), (NOW+30,)])
        self.store.store([[]], self.view(NOW+91*86400))
        self.assertEqual(db.execute("SELECT count(*) FROM stories").fetchone()[0], 0)

    def test_http_uses_shared_watch_and_requires_private_identity(self):
        with server.ThreadingHTTPServer((server.HOST, 0), server.Handler) as httpd:
            httpd.watch, httpd.screen = self.watch, self.screen
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                def fetch(path, headers=None):
                    client = http.client.HTTPConnection(server.HOST, httpd.server_port, timeout=4)
                    try:
                        client.request("GET", path, headers=headers or {})
                        result = client.getresponse()
                        return result.status, result.read()
                    finally:
                        client.close()
                self.assertEqual(fetch("/news.js")[0], 200)
                self.assertEqual(json.loads(fetch("/api/news")[1])["items"], [])
                self.assertEqual(fetch("/.kantu-local/market-news.sqlite3")[0], 404)
                httpd.phone = dict(name="example.ts.net", ip="100.64.0.1", login="owner")
                headers = {"Host": "example.ts.net:8765"}
                self.assertEqual(fetch("/api/news", headers)[0], 403)
                headers["Tailscale-User-Login"] = "owner"
                self.assertEqual(fetch("/api/news", headers)[0], 200)
            finally:
                httpd.shutdown()


if __name__ == "__main__":
    unittest.main()
