"""Offline checks for overnight price samples. Synthetic pages in the shape Yahoo embeds."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.error

import market
import night_quotes as night
import server


NOW = 1798419600 + 3600  # Sunday 21:00 in New York, before the 28 December session
CLOCK = market.market_clock(NOW)


def block(symbol, price=100., ref=98., age=20, **changes):
    values = dict(symbol=symbol, marketState="OVERNIGHT", currency="USD", quoteType="EQUITY",
                  overnightMarketSource="BOATS Real Time Price", overnightMarketTime=NOW-age,
                  overnightMarketPrice=dict(raw=price, fmt=str(price)), regularMarketTime=CLOCK["close"]+1,
                  regularMarketPrice=dict(raw=ref, fmt=str(ref)))
    return {**values, **changes}


def page(*blocks):
    def script(item):
        body = json.dumps(dict(quoteSummary=dict(result=[dict(price=item)], error=None)))
        return ('<script type="application/json" data-sveltekit-fetched data-url="https://example.invalid">'
                + json.dumps(dict(status=200, body=body)) + "</script>")
    return ('<html><script data-sveltekit-fetched>{"status":200,"body":"{}"}</script>'
            + "".join(map(script, blocks)) + "</html>")


def row(symbol, change, age=10, day=None):
    return dict(symbol=symbol, price=100+change, ref=100., change=change, asOf=NOW-age, source=night.SOURCE,
                sampled=True, day=day or market.phase_day(CLOCK, "night"), phase="night")


class PageTests(unittest.TestCase):
    def parse(self, *blocks, clock=CLOCK):
        return night.parse(page(*blocks), "MU", clock, NOW)

    def test_reads_only_the_requested_symbol(self):
        self.assertEqual(CLOCK["phase"], "night")
        got = self.parse(block("NVDA", 1), block("MU", 101, 100))
        self.assertEqual((got["price"], got["change"], got["asOf"], got["day"]), (101, 1, NOW-20, "2026-12-28"))
        with self.assertRaises(ValueError):
            self.parse(block("NVDA"))

    def test_rejects_other_sessions_and_sources(self):
        for changes in (dict(marketState="POSTPOST"), dict(overnightMarketSource="Delayed"), dict(currency="KRW"),
                        dict(overnightMarketTime=CLOCK["latestNight"]-1), dict(overnightMarketTime=NOW+60),
                        dict(regularMarketTime=CLOCK["close"]-86400), dict(quoteType="FUTURE")):
            self.assertIsNone(self.parse(block("MU", **changes)), changes)
        self.assertIsNone(self.parse(block("MU"), clock=dict(CLOCK, phase="pre")))
        with self.assertRaises(ValueError):
            self.parse(block("MU", overnightMarketPrice=None))
        # A computer clock a few seconds behind must not hide a fresh trade.
        self.assertEqual(self.parse(block("MU", age=-5))["asOf"], NOW)


class SampleTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"night.json"
        self.quotes = night.NightQuotes(self.path)

    def show(self, selected="MU", now=NOW, clock=CLOCK):
        return self.quotes.snapshot(["MU"], selected, clock, now)

    def test_samples_movements_and_age(self):
        for minute, change in ((31, -1), (6, 0), (0, 1)):
            self.quotes.record("MU", row("MU", change, minute*60), NOW)
        got = self.show()["detail"]
        self.assertEqual([p for _, p in got["points"]], [99, 100, 101])
        self.assertEqual((got["high"], got["low"], got["m5"]), (101, 99, 1))
        self.assertAlmostEqual(got["m30"], 100*(101/99-1), places=3)
        self.assertFalse(got["late"])
        self.assertTrue(self.show(now=NOW+121)["detail"]["late"])
        self.assertIsNone(night.movement([(0, 100), (900, 101)], 5))  # too far apart to call it five minutes

    def test_states_and_a_new_night(self):
        self.assertEqual(self.show()["state"], "waiting")
        self.quotes.record("MU", None, NOW, failed=True)
        self.assertEqual(self.show()["state"], "failed")
        self.quotes.record("MU", None, NOW)
        self.assertEqual(self.show()["state"], "empty")
        self.quotes.record("MU", row("MU", 3, day="2026-12-24"), NOW)
        self.assertIsNone(self.show()["detail"])
        self.quotes.record("MU", row("MU", 1), NOW)
        self.assertEqual((self.show()["state"], len(self.show()["detail"]["points"])), ("ok", 1))
        self.assertIsNone(self.show(clock=dict(CLOCK, phase="pre")))
        self.quotes.record("MU", row("MU", 2, age=60), NOW)  # an older trade never replaces a newer one
        self.assertEqual(self.show()["detail"]["price"], 101)
        self.assertTrue(self.show()["detail"]["late"])

    def test_samples_survive_a_restart(self):
        self.quotes.record("MU", row("MU", 1, 70), NOW)
        self.quotes.record("MU", row("MU", 2), NOW)
        self.quotes.save(NOW)
        again = night.NightQuotes(self.path)
        self.assertEqual(again.snapshot(["MU"], "MU", CLOCK, NOW)["detail"], self.show()["detail"])
        self.path.write_text('{"points":{"MU":[["x"]]}}')
        self.assertEqual(night.NightQuotes(self.path).quotes, {})

    def test_sector_needs_both_funds_at_the_same_time(self):
        rows = {n: dict(row(n, c), late=False) for n, c in (("SOXX", -1), ("SMH", -2), ("QQQ", .5))}
        got = night.sector(rows)
        self.assertEqual((got["state"], got["mean"], got["relative"]), ("down", -1.5, -2))
        self.assertEqual(got["implied"], dict(SOXL=-3, SOXS=3))
        rows["QQQ"]["late"] = True
        self.assertIsNone(night.sector(rows)["relative"])
        self.assertNotIn("QQQ", night.sector(rows)["changes"])
        self.assertEqual(night.sector({**rows, "SMH": dict(row("SMH", 1), late=False)})["state"], "mixed")
        self.assertIsNone(night.sector({**rows, "SMH": dict(row("SMH", -2, 100), late=False)}))

    def test_an_estimate_for_the_funds_without_overnight_trades(self):
        rows = {"SOXX": dict(row("SOXX", 1.2, 300), late=True), "SMH": dict(row("SMH", 2), late=False)}
        got = night.estimate(rows, NOW)
        self.assertEqual((got["by"], got["SOXL"], got["SOXS"]), ("SOXX", 3.6, -3.6))
        rows["SOXX"] = dict(row("SOXX", 1.2, 700), late=True)
        self.assertEqual(night.estimate(rows, NOW)["by"], "SMH")
        self.assertIsNone(night.estimate({"SOXX": rows["SOXX"]}, NOW))
        self.assertIsNone(night.estimate({}, NOW))

    def test_polling_order_and_quiet_symbols(self):
        names = ["MU", "SOXL", "AMD"]
        self.assertEqual(self.quotes.due(names, {"AMD"}, NOW)[0], "AMD")
        for n in (*names, *night.BENCHMARKS):
            self.quotes.record(n, None if n == "SOXL" else row(n, 1), NOW)
        self.assertEqual(self.quotes.due(names, {"AMD"}, NOW+19), [])
        self.assertEqual(self.quotes.due(names, {"AMD"}, NOW+20), ["AMD"])
        self.assertEqual(self.quotes.due(names, {"AMD"}, NOW+60), ["AMD", "QQQ", "SMH", "SOXX", "MU"])
        self.assertEqual(self.quotes.due(names, set(), NOW+299), [])
        self.assertEqual(self.quotes.due(names, set(), NOW+300), ["QQQ", "SMH", "SOXX", "AMD", "MU"])
        self.assertIn("SOXL", self.quotes.due(names, set(), NOW+600))

    def test_rate_limit_pauses_every_symbol(self):
        with patch.object(night, "fetch", side_effect=urllib.error.HTTPError("", 429, "", {}, None)) as fetch, \
                patch("time.time", return_value=NOW), self.assertLogs(level="WARNING"):
            self.quotes.read("MU", CLOCK)
            self.quotes.read("AMD", CLOCK)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(self.show()["state"], "paused")


class BoardTests(unittest.TestCase):
    def test_sample_fills_the_overnight_price_without_inventing_minutes(self):
        with tempfile.TemporaryDirectory() as root, patch("time.time", return_value=NOW):
            watch = server.Watch(Path(root), Mock())
            watch.names = ["MU"]
            minutes = [[CLOCK["close"]-60, 98, 98, 98, 98, 5]]
            watch.rows = {"MU": dict(symbol="MU", price=98, change=0, day=CLOCK["day"], asOf=CLOCK["close"],
                                     signal=None, fetched=NOW, minutes=minutes, extra={})}
            self.assertNotIn("outer", watch.snapshot("MU")["quotes"][0])
            watch.nights.record("MU", row("MU", 1), NOW)
            result = watch.snapshot("MU")
            outer = result["quotes"][0]["outer"]
            self.assertEqual((outer["phase"], outer["price"], outer["late"]), ("night", 101, False))
            self.assertEqual(result["detail"]["minutes"], minutes)
            self.assertNotIn("night", result["detail"]["extra"])
            # A newer traded minute from another source wins over the sample.
            watch.rows["MU"]["extra"]["night"] = dict(phase="night", day=row("MU", 1)["day"], price=102, change=4,
                                                     asOf=NOW-5, source="Alpaca BOATS", minutes=[])
            self.assertEqual(watch.snapshot("MU")["quotes"][0]["outer"]["price"], 102)

    def test_icon_replaces_only_an_older_service(self):
        with patch.object(server, "running", side_effect=[8, 8, 0]) as running, patch("time.sleep"):
            self.assertTrue(server.replace_older(8))
            self.assertEqual(running.call_args_list[0].kwargs, dict(stop=True))
        with patch.object(server, "running") as running:
            self.assertFalse(server.replace_older(server.VERSION))
            running.assert_not_called()
        with patch.object(server, "running", return_value=8), patch("time.sleep"):
            self.assertFalse(server.replace_older(8))  # it never stopped


if __name__ == "__main__":
    unittest.main()
