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
                raise market.RateLimited("later") if asked.count("MULL") == 1 else market.FeedError("dropped")
            return dict(timestamp=[1], indicators=dict(quote=[{k: [9e6 if k == "volume" and symbol == "MULL" else 3e6 if k == "volume" else 1] for k in ("open", "high", "low", "close", "volume")}]))
        with patch.object(universe, "read", return_value=FUNDS), patch.object(market, "fetch", side_effect=fetch):
            for error in (market.RateLimited, market.FeedError):
                with self.assertRaises(error):
                    book.find_funds(pause=0)
                self.assertIsNone(book.fund("MU"))              # nothing half finished is kept for a quarter
            book.find_funds(pause=0)
        self.assertEqual((book.fund("MU"), asked), ("MULL", ["MUU", "MULL", "MULL", "QQQ", "MULL"]))       # and it goes on where it stopped
        for damaged in ("<html>", FUNDS.rsplit("File Creation", 1)[0]):
            with patch.object(universe, "read", return_value=damaged), self.assertRaises(ValueError):
                universe.doubles(damaged, book.names)

    def test_a_fund_without_history_does_not_hold_up_the_others(self):
        book, *_ = self.make(listing("MU,x,Technology,1,60000000\n"))
        good = dict(timestamp=[1], indicators=dict(quote=[{k: [2e6 if k == "volume" else 1] for k in ("open", "high", "low", "close", "volume")}]))
        online = False

        def fetch(symbol, *_):
            if symbol == "MULL" or symbol == "QQQ" and not online:
                raise market.FeedError("nothing usable")
            return good
        with patch.object(universe, "read", return_value=FUNDS), patch.object(market, "fetch", side_effect=fetch):
            for _ in range(5):                                      # the source itself is down: no fund is to blame
                with self.assertRaises(market.FeedError):
                    book.find_funds(pause=0)
            online = True
            for run in range(1, 12):
                with self.assertRaises(market.FeedError):
                    book.find_funds(pause=0)
                self.assertEqual(book.fund("MU"), "MUU" if run >= 3 else None)      # suggested meanwhile, and MULL is asked again
            book.find_funds(pause=0)
            self.assertEqual((book.fund("MU"), book.data["searched"]), ("MUU", "2026Q4"))
            calls = market.fetch.call_count
            book.find_funds(pause=0)
            self.assertEqual(market.fetch.call_count, calls)                        # given up until the next quarter

    def test_a_fund_that_answers_late_still_gets_its_place(self):
        book, *_ = self.make(listing("MU,x,Technology,1,60000000\n"))
        asked = []

        def fetch(symbol, *_):
            asked.append(symbol)
            if symbol == "MULL" and asked.count("MULL") < 5:
                raise market.FeedError("HTTP 500")
            return dict(timestamp=[1], indicators=dict(quote=[{k: [9e6 if k == "volume" and symbol == "MULL" else 3e6 if k == "volume" else 1] for k in ("open", "high", "low", "close", "volume")}]))
        with patch.object(universe, "read", return_value=FUNDS), patch.object(market, "fetch", side_effect=fetch):
            for _ in range(4):
                with self.assertRaises(market.FeedError):
                    book.find_funds(pause=0)
            self.assertEqual(book.fund("MU"), "MUU")
            book.find_funds(pause=0)
        self.assertEqual((book.fund("MU"), book.data["searched"], asked.count("MUU")), ("MULL", "2026Q4", 1))

    def test_a_new_quarter_asks_every_fund_again(self):
        book, *_ = self.make(listing("MU,x,Technology,1,60000000\n"))
        volume = dict(MUU=2e6, MULL=9e6)

        def fetch(symbol, *_):
            if symbol == "MUU" and not finished:
                raise market.RateLimited("later")
            return dict(timestamp=[1], indicators=dict(quote=[{k: [volume.get(symbol, 1) if k == "volume" else 1] for k in ("open", "high", "low", "close", "volume")}]))
        with patch.object(universe, "read", return_value=FUNDS), patch.object(market, "fetch", side_effect=fetch):
            finished = False
            with self.assertRaises(market.RateLimited):
                book.find_funds(pause=0)
            book.answers["MULL"] = 9e6
            volume["MULL"], finished = 1e6, True                    # it has gone out of fashion by the next quarter
            book.data["quarter"] = "2027Q1"
            book.find_funds(pause=0)
        self.assertEqual(book.fund("MU"), "MUU")

    def test_old_funds_stay_until_the_new_search_ends(self):
        book, *_ = self.make(listing("MU,x,Technology,1,60000000\n"))
        book.save(dict(book.data, funds=dict(MU="MUU"), searched="2026Q4"))
        with patch.object(universe, "read", return_value=listing("MU,x,Technology,1,60000000\n")):
            book.refresh("2027-01-04")
        self.assertEqual(book.fund("MU"), "MUU")
        fetch = dict(timestamp=[1], indicators=dict(quote=[{k: [2e6 if k == "volume" else 1] for k in ("open", "high", "low", "close", "volume")}]))
        with patch.object(universe, "read", return_value=FUNDS), patch.object(market, "fetch", return_value=fetch):
            book.find_funds(pause=0)
        self.assertEqual(book.data["searched"], "2027Q1")

    def test_a_failed_download_is_tried_again(self):
        close = market.market_clock(1798146000+6*3600)["close"]
        book, *_ = self.make(listing())
        calls = []

        def read(name, clock):
            calls.append(name)
            if name == "AB" or name == "AA" and calls.count("AA") == 1 or name == "AC":
                raise market.FeedError(screener.SHORT if name == "AC" else "dropped")
            return dict(symbol=name, signal=None, asOf=close, price=95, gain=50, half=len(name), adr=5, change=1, five=2, turnoverRatio=1, _recent={})
        with patch.object(today, "NAMES", ["MU"]), patch("time.time", return_value=close+6*3600), patch("time.sleep"):
            screen = screener.Screener(self.path.with_name("screen.json"), universe=book)
            screen.read = read
            with patch.object(screen, "dips", return_value=None):
                screen.batch()
        last = screen.latest["strategy"]
        self.assertEqual([calls.count(n) for n in ("AA", "AB", "AC")], [2, 2, 1])
        self.assertEqual((last["incomplete"], last["read"], last["strongest"][0]["symbol"]), (1, close+6*3600, "AA"))

    def test_a_rate_limit_on_a_second_try_keeps_the_scan(self):
        close = market.market_clock(1798146000+6*3600)["close"]
        book, *_ = self.make(listing())
        calls = []

        def read(name, clock):
            calls.append(name)
            if name == "AA":
                raise market.FeedError("dropped") if calls.count("AA") == 1 else market.RateLimited("slow down")
            return dict(symbol=name, signal=None, asOf=close, price=95, gain=50, half=len(name), adr=5, change=1, five=2, turnoverRatio=1, _recent={})
        with patch.object(today, "NAMES", ["MU"]), patch("time.time", return_value=close+6*3600), patch("time.sleep"):
            screen = screener.Screener(self.path.with_name("screen.json"), universe=book)
            screen.read = read
            with patch.object(screen, "dips", return_value=None):
                screen.batch()
        self.assertEqual((screen.latest["strategy"]["incomplete"], "AA" in screen.latest["missing"]), (1, True))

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
            with patch.object(screen, "dips", return_value=None):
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
