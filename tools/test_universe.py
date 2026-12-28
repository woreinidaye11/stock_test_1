"""The quarterly stock list, the 2x funds on it, and which list the plan uses. No network access."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import market
import screener
import strategy
import today
import universe


HEAD = "symbol,name,sector,market_cap,avg_dollar_volume_63d\n"
CODES = [a+b for a in "ABCDEFGHIJKL" for b in "ABCDEFGHIJ"]       # 120 made-up tickers
FUNDS = """Nasdaq Traded|Symbol|Security Name|Listing Exchange|Market Category|ETF|Round Lot Size|Test Issue|Financial Status|CQS Symbol|NASDAQ Symbol|NextShares
Y|MU|Micron Technology, Inc. - Common Stock|Q|Q|N|100|N|N||MU|N
Y|MUU|Direxion Daily MU Bull 2X Shares|Q|G|Y|100|N|N||MUU|N
Y|MULL|GraniteShares 2x Long MU Daily ETF|Q|G|Y|100|N|N||MULL|N
Y|MUD|Direxion Daily MU Bear 1X Shares|Q|G|Y|100|N|N||MUD|N
Y|MUZ|T-REX 2X Inverse MU Daily Target ETF|Q|G|Y|100|N|N||MUZ|N
Y|TESTM|Direxion Daily MU Bull 2X Shares|Q|G|Y|100|Y|N||TESTM|N
Y|NVDL|GraniteShares 2x Long NVDA Daily ETF|Q|G|Y|100|N|N||NVDL|N
File Creation Time: 1224202621:32|||||||||||
"""


def listing(*extra):
    return HEAD+"".join(f"{n},Name,Technology,1,60000000\n" for n in CODES)+"".join(extra)


class UniverseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"names.json"
        known = set(market.STOCKS)
        self.addCleanup(lambda: (market.STOCKS.clear(), market.STOCKS.update(known)))

    def make(self, text, session="2026-12-28"):
        book = universe.Universe(self.path)
        with patch.object(universe, "read", return_value=text) as read:
            return book, book.refresh(session), read.call_count

    def test_the_rule(self):
        names = universe.choose(listing("BIG,x,Technology,1,50000000\n", "THIN,x,Technology,1,49999999\n", "OIL,x,Energy,1,900000000\n",
                                        "NONE,x,Technology,1,\n", "BRK/B,x,Technology,1,60000000\n"))
        self.assertEqual(set(names)-set(CODES), {"BIG"})
        with self.assertRaises(ValueError):
            universe.choose(HEAD+"MU,x,Technology,1,60000000\n")          # a damaged file must not empty the list
        with self.assertRaises(KeyError):
            universe.choose("a,b\n1,2\n")

    def test_one_list_per_quarter(self):
        book, made, _ = self.make(listing("MU,x,Technology,1,60000000\n"))
        self.assertEqual((made, book.data["quarter"], len(book.names)), (True, "2026Q4", 121))
        self.assertIn("AAPL", book.data["dropped"])
        self.assertIn("AA", market.STOCKS)
        again, made, asked = self.make(listing(), "2026-12-31")
        self.assertEqual((made, asked, again.data), (False, 0, book.data))
        book, made, _ = self.make(listing("NEW,x,Technology,1,60000000\n"), "2027-01-04")
        self.assertEqual((book.data["quarter"], book.data["added"], book.data["dropped"]), ("2027Q1", ["NEW"], ["MU"]))

    def test_a_failure_keeps_the_old_list(self):
        book, *_ = self.make(listing())
        with patch.object(universe, "read", side_effect=OSError("offline")), self.assertLogs(level="WARNING"):
            self.assertFalse(book.refresh("2027-01-04"))
        self.assertEqual((book.data["quarter"], len(book.names)), ("2026Q4", 120))
        for damaged in ("{", "[]", json.dumps(dict(book.data, names=["A"])), json.dumps(dict(book.data, names=[1]*120)), json.dumps(dict(book.data, funds=3))):
            self.path.write_text(damaged, encoding="utf-8")
            with self.assertLogs(level="ERROR"):
                self.assertEqual(universe.Universe(self.path).names, frozenset(today.NAMES))

    def test_the_most_traded_double_is_suggested(self):
        book, *_ = self.make(listing("MU,x,Technology,1,60000000\n"))
        self.assertEqual(universe.doubles(FUNDS, book.names), {"MU": ["MUU", "MULL"]})       # NVDA is not on this list
        trades = dict(MUU=3e6, MULL=9e6)

        def fetch(symbol, *_):
            if symbol == "NVDL":
                raise market.UnknownSymbol("none")
            return dict(timestamp=[1], indicators=dict(quote=[{k: [1 if k != "volume" else trades[symbol]] for k in ("open", "high", "low", "close", "volume")}]))
        with patch.object(universe, "read", return_value=FUNDS), patch.object(market, "fetch", side_effect=fetch):
            book.find_funds(pause=0)
            self.assertEqual((book.fund("MU"), book.fund("AA")), ("MULL", None))
            book.find_funds(pause=0)
            self.assertEqual(market.fetch.call_count, 2)        # once per list
        self.assertEqual(universe.Universe(self.path).fund("MU"), "MULL")

    def test_a_dropped_connection_does_not_hide_a_fund(self):
        book, *_ = self.make(listing("MU,x,Technology,1,60000000\n"))
        asked = []

        def fetch(symbol, *_):
            asked.append(symbol)
            if symbol == "MULL" and asked.count("MULL") < 3:
                raise market.FeedError("dropped")
            return dict(timestamp=[1], indicators=dict(quote=[{k: [9e6 if k == "volume" and symbol == "MULL" else 3e6 if k == "volume" else 1] for k in ("open", "high", "low", "close", "volume")}]))
        with patch.object(universe, "read", return_value=FUNDS), patch.object(market, "fetch", side_effect=fetch):
            book.find_funds(pause=0)
        self.assertEqual((book.fund("MU"), asked), ("MULL", ["MUU", "MULL", "MULL", "MULL"]))
        old = dict(book.data, funds={})
        del old["tries"]
        self.path.write_text(json.dumps(old), encoding="utf-8")                 # an earlier search without second tries is repeated
        again = universe.Universe(self.path)
        with patch.object(universe, "read", return_value=FUNDS), patch.object(market, "fetch", side_effect=fetch):
            again.find_funds(pause=0)
        self.assertEqual(again.fund("MU"), "MULL")

    def test_a_new_list_wakes_the_fund_search(self):
        book = universe.Universe(self.path)
        steps = []

        def search():
            steps.append(book.data["quarter"])
            if len(steps) == 2:
                raise SystemExit
            with patch.object(universe, "read", return_value=listing()):
                book.refresh("2026-12-28")
        with patch.object(book, "find_funds", side_effect=search), patch("time.sleep") as pause, self.assertRaises(SystemExit):
            book.run()
        self.assertEqual((steps, pause.call_args.args), ([None, "2026Q4"], (universe.SCAN,)))

    def test_thin_funds_and_rate_limits(self):
        book, *_ = self.make(listing("MU,x,Technology,1,60000000\n"))
        with patch.object(universe, "read", return_value=FUNDS), patch.object(market, "fetch", side_effect=market.RateLimited("slow down")):
            with self.assertRaises(market.RateLimited):
                book.find_funds(pause=0)
        self.assertIsNone(book.data["funds"])                   # asked again later
        small = dict(timestamp=[1], indicators=dict(quote=[{k: [10] for k in ("open", "high", "low", "close", "volume")}]))
        with patch.object(universe, "read", return_value=FUNDS), patch.object(market, "fetch", return_value=small):
            book.find_funds(pause=0)
        self.assertEqual(book.data["funds"], {})

    def test_the_plan_uses_the_quarterly_list_and_the_themes_the_fixed_one(self):
        day, close = "2026-12-24", market.market_clock(1798146000+6*3600)["close"]
        book, *_ = self.make(listing())

        def read(name, clock):
            return dict(symbol=name, signal="look", asOf=close, price=95, gain=50, half=len(name), adr=5, change=1, five=2, turnoverRatio=1,
                        _recent={day: (100, 80, True)})
        with patch.object(today, "NAMES", ["MU", "SNDK", "WDC"]), patch("time.time", return_value=close+6*3600), patch("time.sleep"):
            screen = screener.Screener(self.path.with_name("screen.json"), universe=book)
            screen.read = read
            screen.batch()
        last = screen.latest
        self.assertEqual((len(last["rows"]), screen.snapshot()["total"]), (123, len(book.names | set(today.NAMES))))
        self.assertEqual(last["strategy"]["plan"]["count"], 120)
        self.assertFalse({"MU", "SNDK", "WDC"} & set(last["strategy"]["plan"]["candidates"]))
        self.assertEqual([r["symbol"] for r in last["strategy"]["strongest"][:3]], ["AA", "AB", "AC"])
        self.assertEqual([g["name"] for g in last["themes"]], ["存储"])
        self.assertEqual(screen.snapshot()["list"], dict(quarter="2026Q4", size=120, added=len(book.data["added"]), dropped=len(book.data["dropped"])))

    def test_only_confirmed_closes_from_five_dollars_are_ranked(self):
        clock = dict(open=False, close=100)
        rows = [dict(symbol=n, price=p, half=h, asOf=t, adr=a) for n, p, h, t, a in (("A", 9, 10, 100, 2), ("B", 4.99, 90, 100, 5), ("C", 9, 80, 99, 5), ("D", 9, 10, 100, 5),
                                                                                     ("E", 9, 20.4, 101, 5), ("BOUGHT", 9, 120, 100, 1.9))]
        self.assertEqual([(r["symbol"], r["gain"]) for r in strategy.strongest(rows, clock)], [("E", 20), ("A", 10), ("D", 10)])
        self.assertEqual(len(strategy.strongest(rows, clock, 1)), 1)
        self.assertEqual(strategy.strongest(rows, dict(clock, open=True)), [])


if __name__ == "__main__":
    unittest.main()
