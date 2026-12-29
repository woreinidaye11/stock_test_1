"""The breakout of tools/breakout.py on the most traded US stocks while they run. On trial.

After a close: a stock that trades at least $1 billion a day, is up 40% or more in 21 sessions, stands within 10% of its
half-year high and closed lower than the day before. At the next session a buy stop waits at the opening price plus half
of the last session's range, until the close. What it buys is sold at the following opening. One stock a night, the one
that rose most, chosen before anything trades. An eighth of the account until the record of the page is long enough.

The public list of large US stocks has no young listings, so the most active stocks of the day and the owner's watch
list are read too. Closes come twenty names at a time, and only what may fit is read in full. tools/hot_study.py holds
the test on eleven years.
"""
import csv
from datetime import date
import io
import json
import logging
from statistics import mean
import time
import urllib.parse
import urllib.request

import breakout
import market
import strategy
import today
import universe

LOOK = 21               # sessions of the rise
GAIN = .4
NEAR = .1               # at most this far under the highest price of
HALF = 126              # sessions
TURNOVER = 1e9          # dollars a day, averaged over
DAYS = 20               # sessions
CHEAPEST = 5
SHARE = .125
COST = .002             # buying and selling together
KEEP = 3                # stocks on the page. Only the first one is traded
AGAIN = 900             # seconds until the next try when the list could not be read
QUERY = "https://query1.finance.yahoo.com/"
FIELDS = ("fund", "gain", "under", "turnover", "rank")


def ask(path):
    request = urllib.request.Request(QUERY+path, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Kantu/1.0",
                                                          "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=12) as stream:
        return json.load(stream)


def listed():
    """Large US stocks that may trade enough. After a strong month a stock trades more than its three-month average."""
    rows = csv.DictReader(io.StringIO(universe.read(universe.STOCKS)))
    return {r["symbol"] for r in rows if float(r["avg_dollar_volume_63d"] or 0) >= .3*TURNOVER}


def active():
    """The most active stocks of the day, among them new listings."""
    found = ask("v1/finance/screener/predefined/saved?scrIds=most_actives&count=100")["finance"]["result"][0]["quotes"]
    return {q["symbol"] for q in found if q.get("quoteType") == "EQUITY"}


def closes(names, last):
    """Closes up to that session, for at most twenty names."""
    found = ask(f"v7/finance/spark?symbols={urllib.parse.quote(','.join(names))}&range=2mo&interval=1d")["spark"]["result"]
    out = {}
    for item in found:
        data = item["response"][0]
        prices = (data.get("indicators") or {}).get("quote", [{}])[0].get("close") or []
        out[item["symbol"]] = [c for t, c in zip(data.get("timestamp") or [], prices) if market.positive(c) and str(market.day_of(t)) <= last]
    return out


def promising(prices, slack=.05):
    """Worth reading in full. The last close of the bulk answer can still be missing, so its direction does not count here."""
    return len(prices) > LOOK and max(prices[-1]/prices[-1-LOOK], prices[-1]/prices[-LOOK])-1 >= GAIN-slack


def judge(rows, last):
    """The order for the next session, or None. rows: (day, open, high, low, close, volume) up to that close."""
    if len(rows) <= LOOK or rows[-1][0] != last:
        return None
    _, _, high, low, close, _ = rows[-1]
    before, top = rows[-2][4], max(r[2] for r in rows[-HALF:])
    step = breakout.distance(before, high, low, close)
    gain, turnover = close/rows[-1-LOOK][4]-1, mean(r[4]*r[5] for r in rows[-DAYS:])
    if step is None or not step or gain < GAIN or close < (1-NEAR)*top or turnover < TURNOVER or close < CHEAPEST:
        return None
    return dict(last=last, close=round(close, 4), before=round(before, 4), step=round(step, 4), gain=round(gain, 4),
                under=round(1-close/top, 4), turnover=round(turnover))


def daily(name, last):
    """Finished daily bars of one stock, with the last one completed from the quote when the source has left it empty."""
    data = market.fetch(name, "1d", "1y")
    meta = data["meta"]
    if meta.get("instrumentType") != "EQUITY":
        return []
    rows = {str(market.day_of(b[0])): b[1:6] for b in market.candles(data)}
    stamp = meta.get("regularMarketTime")
    high, low, close, volume = (meta.get(k) for k in ("regularMarketDayHigh", "regularMarketDayLow", "regularMarketPrice", "regularMarketVolume"))
    if last not in rows and market.positive(stamp) and str(market.day_of(stamp)) == last and all(map(market.positive, (high, low, close, volume))) \
            and stamp >= market.session(date.fromisoformat(last))[1] and low <= close <= high:
        rows[last] = (close, high, low, close, volume)
    return [(d, *rows[d]) for d in sorted(rows) if d <= last]


class Hot(breakout.Breakout):
    funds, trials, share, cost = (), (), SHARE, staticmethod(lambda fund: COST)

    def __init__(self, path, updates=None, extra=lambda: ()):
        super().__init__(path, updates)
        self.extra = extra              # the owner's watch list
        self.chosen, self.checked, self.tried = None, 0, 0

    def scan(self, last, now):
        """What fits after this close, best first."""
        names, missed = set(), []
        for source in (listed, active):
            try:
                names |= source()
            except market.FeedError:
                raise
            except Exception as exc:
                missed.append(exc)
        if len(missed) == 2:
            raise market.FeedError("热门股名单读取失败")
        names = sorted(n for n in names.union(self.extra()) if market.SYMBOL.fullmatch(n))
        near = []
        for i in range(0, len(names), 20):
            if i:
                time.sleep(.3)
            near += [n for n, prices in closes(names[i:i+20], last).items() if promising(prices)]
        found = []
        for name in near:
            time.sleep(.2)
            fit = judge(daily(name, last), last)
            if fit:
                found.append(dict(fit, fund=name))
        found.sort(key=lambda r: -r["gain"])
        self.checked = len(names)
        return [dict(r, rank=i, seen=now) for i, r in enumerate(found[:KEEP])]

    def step(self, now):
        last, clock = breakout.settled(now), market.market_clock(now)
        if self.chosen != last and now >= self.tried+AGAIN:
            self.tried = now
            day = str(today.after(date.fromisoformat(last)))
            for row in self.scan(last, now):
                if day not in self.items.get(row["fund"], {}):
                    self.save(dict(row, day=day))
            self.chosen, self.tried = last, 0
            self.updates.publish("board")
        for fund in list(self.items):
            self.follow(fund, now)
        rest = self.pause(now, clock)
        return rest if self.chosen == last else min(rest, max(5, self.tried+AGAIN-now))

    def shown(self, day):
        """Tonight's stocks, best first, then the one that is sold at tonight's opening."""
        tonight = sorted((g[day]["rank"], f) for f, g in self.items.items() if day in g)
        sold = [f for f, g in self.items.items() if day not in g and any(breakout.sale(x) == day and "hit" in x and not x.get("rank") for x in g.values())]
        return [f for _, f in tonight]+sorted(sold)

    def view(self, now, busy=None):
        page = super().view(now, busy)
        page.pop("study")
        for row in page["rows"]:
            if row["held"] and row["held"].get("rank"):
                row["held"] = None
        before = strategy.previous(page["day"])
        return dict(page, ready=self.chosen == before, checked=self.checked)
