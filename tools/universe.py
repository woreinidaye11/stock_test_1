"""The stock list of the round plan. One fixed rule makes it anew for every quarter, so nobody picks names.

The rule: technology stocks that trade at least $50 million a day, by the public data behind the daily bars.
A quarter's list is made on the evening before its first session. A public symbol directory also names the
2x funds on each stock, and the most traded one is kept. Everything is saved in .kantu-local/names.json.
"""
from collections import Counter, defaultdict
import csv
import http.client
import io
import json
import logging
from statistics import mean
import threading
import time
import urllib.request

import market
import today


STOCKS = today.SOURCE + "_universe.csv"
SYMBOLS = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqtraded.txt"
SECTOR = "Technology"
TURNOVER = 5e7      # dollars a day, averaged over 63 sessions
FEWEST = 100        # a shorter list means that the file is damaged
THIN = 1e6          # a fund that trades less than this is not suggested
SCAN = 240          # seconds a scan of the whole list may take


def quarter(day):
    return f"{day[:4]}Q{(int(day[5:7])+2)//3}"


def read(url):
    if "://" not in url:
        with open(url, encoding="utf-8-sig") as f:
            return f.read()
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as r:
        data, size = r.read(5_000_000), r.headers.get("Content-Length")
    if size and len(data) < min(int(size), 5_000_000):
        raise OSError("the download was cut off")
    return data.decode("utf-8-sig")


def choose(text):
    """The names that meet the rule, from the daily file of the larger US stocks."""
    names = sorted(r["symbol"] for r in csv.DictReader(io.StringIO(text)) if r["sector"] == SECTOR
                   and float(r["avg_dollar_volume_63d"] or 0) >= TURNOVER and market.SYMBOL.fullmatch(r["symbol"]))
    if len(names) < FEWEST:
        raise ValueError(f"only {len(names)} names")
    return names


def doubles(text, names):
    """The 2x long funds on each stock, going by the full names in the symbol directory."""
    lines = text.splitlines()
    if not lines or not lines[-1].startswith("File Creation Time"):
        raise ValueError("the symbol directory is not complete")
    funds = defaultdict(list)
    for line in lines[1:]:
        x = line.split("|")
        if len(x) > 7 and x[5] == "Y" and x[7] == "N":      # a fund, and not a test entry
            fund = market.leveraged(dict(instrumentType="ETF", longName=x[2]))
            if fund and fund["multiple"] == 2 and not fund["inverse"] and fund["stock"] in names:
                funds[fund["stock"]].append(x[1])
    return dict(funds)


class Universe:
    """The list in use and the suggested 2x fund for each stock. Without a path it stays on the fixed list."""
    def __init__(self, path=None):
        self.path = path
        self.made = threading.Event()
        self.answers, self.tries, self.asked = {}, Counter(), None      # fund -> dollars a day, while a search for one quarter goes on
        self.data = dict(quarter=None, made=None, names=list(today.NAMES), added=[], dropped=[], funds=None)
        if path and path.exists():
            try:
                data = json.loads(path.read_bytes())
                if len(data["names"]) < FEWEST or not all(map(market.SYMBOL.fullmatch, data["names"])) or data["quarter"][4] != "Q":
                    raise ValueError("incomplete list")
                dict(data["funds"] or {})
                self.data = data
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                logging.exception("Could not read the stock list")
        self.names = frozenset(self.data["names"])
        market.STOCKS.update(self.names)

    def save(self, data):
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temp.replace(self.path)
        self.data, self.names = data, frozenset(data["names"])
        market.STOCKS.update(self.names)

    def refresh(self, session):
        """Make the list for the quarter of the coming session, once. After a failure the old one stays in use."""
        now = quarter(session)
        if not self.path or self.data["quarter"] == now:
            return False
        try:
            names = choose(read(STOCKS))
            old = set(self.data["names"])
            self.save(dict(quarter=now, made=session, names=names, funds=self.data["funds"],        # the old ones until the new search ends
                           added=sorted(set(names)-old), dropped=sorted(old-set(names))))
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as exc:
            logging.warning("The stock list was not renewed: %s", exc)
            return False
        self.made.set()
        return True

    def find_funds(self, pause=.5):
        """Once per list: the most traded 2x fund on each stock. Some hundred slow requests, in the background.

        The result is only saved when every fund was read. After an interruption the next run goes on from there.
        A fund that cannot be read holds up the others for three runs, and is asked for again until the twelfth.
        """
        if not self.path or self.data["quarter"] is None or self.data["funds"] is not None and self.data.get("searched") == self.data["quarter"]:
            return
        data, funds = self.data, doubles(read(SYMBOLS), self.names)
        if self.asked != data["quarter"]:
            self.answers, self.tries, self.asked = {}, Counter(), data["quarter"]
        failed = []
        for fund in dict.fromkeys(f for group in funds.values() for f in group if f not in self.answers):
            time.sleep(pause)
            try:
                self.answers[fund] = mean(b[4]*b[5] for b in market.candles(market.fetch(fund, "1d", "1mo")))
            except market.UnknownSymbol:
                self.answers[fund] = 0
            except market.RateLimited:
                raise
            except (market.FeedError, KeyError, ValueError, IndexError, TypeError):
                failed.append(fund)
        if failed:
            market.fetch("QQQ", "1d", "5d")         # raises when it is the source that fails, and then nothing counts
            self.tries.update(failed)
        left = [f for f in failed if self.tries[f] < 12]
        if any(self.tries[f] < 3 for f in left):
            raise market.FeedError(f"{len(left)} funds could not be read")
        volume = lambda f: self.answers.get(f, 0)
        best = {stock: max(group, key=volume) for stock, group in funds.items()}
        if self.data is data:
            self.save(dict(data, funds={s: f for s, f in sorted(best.items()) if volume(f) >= THIN}, searched=None if left else data["quarter"]))
            if not left:
                self.answers = {}
        if left:
            raise market.FeedError(f"{len(left)} funds are still missing")

    def fund(self, stock):
        return (self.data["funds"] or {}).get(stock)

    def run(self):
        while True:
            try:
                self.find_funds()
            except Exception as exc:
                logging.warning("2x funds not found yet: %s", exc)
            if self.made.wait(1800):
                self.made.clear()
                time.sleep(SCAN)        # a new list is made at the start of a scan, which asks the same source
