"""Replay both ways of playing a round on the lists the dashboard would have made, quarter by quarter.

    python tools/ways_study.py --full DIR --small DIR [--fetch]

Both folders hold one CSV per stock. --full is the data folder of the complete snapshot. It only has stocks
worth $2 billion or more today: those that were hot and then collapsed are missing, and without them every
result looks too good. --small is a folder with today's smaller technology stocks. --fetch fills it first,
with some 450 slow requests. Stocks that were delisted or bought are still missing from both.

Every session is tried as a starting day. Those rounds overlap, so the shares describe these years and are
not independent trials. The rules come from tools/sprint.py and the list from tools/universe.py.
"""
import argparse
import csv
import io
import json
import random
import re
import statistics
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import backtest
import market
import sprint
import sprint_study
import strategy
import today
import universe


SIDE = .002         # buying or selling a 2x fund
COST = .20          # yearly, against twice the stock's daily move. The median of 35 real funds was 17%
HISTORY = 131       # sessions a stock needs before it can be ranked, as in the scan
HALF_YEAR = 126
LISTING = "https://raw.githubusercontent.com/rreichel3/US-Stock-Symbols/main/{0}/{0}_full_tickers.json"


def fetch(folder, known):
    """Daily bars of the technology stocks that the snapshot leaves out because they are small today."""
    folder.mkdir(parents=True, exist_ok=True)
    rows = [r for place in ("nasdaq", "nyse", "amex") for r in json.loads(universe.read(LISTING.format(place)))]
    kind = re.compile(r"Preferred|Notes|Warrant|Units|Rights")
    for row in rows:
        name = row["symbol"]
        path = folder/f"{name}.csv"
        if row["sector"] != universe.SECTOR or name in known or path.exists() or not re.fullmatch("[A-Z]{1,5}", name) or kind.search(row["name"]):
            continue
        time.sleep(.5)
        try:
            bars = [b for b in market.candles(market.fetch(name, "1d", "10y"))]
        except market.RateLimited:
            raise
        except (market.FeedError, KeyError, ValueError):
            continue
        path.write_text("date,open,high,low,close,adj_close,volume\n" + "".join(
            f"{market.day_of(t)},{o},{h},{l},{c},{c},{v}\n" for t, o, h, l, c, v in bars), encoding="utf-8")


def load(path):
    """Bars with EMA10, signal days and, for every quarter, whether the stock is on the list."""
    try:
        records = list(backtest.history(path))
    except (ValueError, KeyError):
        return path.stem, None
    if len(records) < HISTORY+1:
        return path.stem, {}
    study = today.study([r[:6] for r in records])
    quarters, signals = set(), []
    for i in range(HISTORY-1, len(records)-1):
        day, following = records[i][0], records[i+1][0]
        if universe.quarter(day) != universe.quarter(following):
            if statistics.mean(r[4]*r[5] for r in records[i-62:i+1]) >= universe.TURNOVER:
                quarters.add(universe.quarter(following))
        if day >= backtest.START and strategy.rebound(study, i):
            signals.append((day, -round(100*max(records[i][4]/records[i-k][4]-1 for k in (21, 63, HALF_YEAR)), 2)))
    # A stock enters the list with its first ranked quarter, never before it has enough history.
    return path.stem, dict(first=records[HISTORY-1][0], quarters=quarters, signals=signals,
                           bars={r[0]: (*r[1:5], r[6], study[2][i], r[5]) for i, r in enumerate(records)})


def read(folders):
    """Technology stocks of all folders. The snapshot carries the sectors, the other folder has only this one."""
    paths = {}
    for folder in folders:
        table = folder/"_universe.csv"
        chosen = None
        if table.exists():
            chosen = {r["symbol"] for r in csv.DictReader(io.StringIO(table.read_text(encoding="utf-8-sig"))) if r["sector"] == universe.SECTOR}
        for path in sorted(folder.glob("*.csv")):
            if path.stem[0] not in "_^" and (chosen is None or path.stem in chosen):
                paths.setdefault(path.stem, path)
    stocks, unreadable = {}, 0
    with ProcessPoolExecutor(8) as pool:
        for name, stock in pool.map(load, paths.values(), chunksize=8):
            unreadable += stock is None
            if stock:
                stocks[name] = stock
    return stocks, unreadable


class Market:
    """Prices by position in one common calendar, and the list of each quarter."""
    def __init__(self, stocks, dates):
        self.dates = dates
        at = {d: i for i, d in enumerate(dates)}
        self.prices = {n: {at[d]: (b[0], b[3]) for d, b in s["bars"].items() if d in at} for n, s in stocks.items()}
        self.first = {n: s["first"] for n, s in stocks.items()}
        self.lists = defaultdict(set)
        for name, stock in stocks.items():
            for quarter in stock["quarters"]:
                self.lists[quarter].add(name)

    def ranked(self, i, seed=None):
        """Names for purchases after the close of session i, strongest first, or shuffled for the control."""
        pool = [n for n in sorted(self.lists[universe.quarter(self.dates[i+1])])
                if i in (p := self.prices[n]) and i+1 in p and i-HALF_YEAR in p and p[i][1] >= 5 and self.first[n] <= self.dates[i]]
        if seed is None:
            return sorted(pool, key=lambda n: -self.prices[n][i][1]/self.prices[n][i-HALF_YEAR][1])
        random.Random(f"{universe.quarter(self.dates[i+1])}{seed}").shuffle(pool)
        return pool

    def round(self, i, seed=None, drift=0., start=1., first=1.):
        """One round of "strong" in 2x daily funds, bought at the open of session i+1.

        Returns (doubled, end value, session it ended, daily moves of the stocks held). drift is taken off
        every daily move, to see what is left without any average gain.
        """
        slots = sprint.WAYS["strong"].slots
        names = self.ranked(i, seed)[:slots]
        legs = {n: start/slots*(1-SIDE) for n in names}
        cash, moves, state = start-start/slots*len(names), [], "open"
        for j in range(i+1, min(i+1+sprint.SESSIONS, len(self.dates))):
            for name in list(legs):
                before, bar = self.prices[name].get(j-1), self.prices[name].get(j)
                if not before or not bar:           # no more data: value it at the last close
                    cash += legs.pop(name)*(1-SIDE)
                    continue
                gap = max(0., 1+2*(bar[0]/before[1]-1-.3*drift))
                if state != "open":
                    cash += legs.pop(name)*gap*(1-SIDE)
                    continue
                move = bar[1]/before[1]-1
                moves.append(move)
                growth = max(0., 1+2*(move-drift))*(1-COST/252)
                legs[name] *= growth/max(.01, gap) if j == i+1 else growth
            if state != "open":
                return state == "goal", cash, j, moves
            state = sprint.state(start, cash+sum(legs.values()), first=first, way="strong")     # what the broker shows
        return state == "goal", cash+sum(legs.values())*(1-SIDE), j, moves

    def year(self, i, drift=0.):
        """Rounds back to back with the same money for at most a year. Returns (a round doubled, what is left)."""
        start, rounds, last = 1., 0, i+4*sprint.SESSIONS
        while i+sprint.SESSIONS+1 < min(last+2, len(self.dates)) and rounds < sprint.ROUNDS:
            doubled, value, i, _ = self.round(i, None, drift, start)
            if doubled:
                return True, value
            start, rounds = value, rounds+1
            if sprint.state(start, start, first=1., way="strong") == "quit":
                break
        return False, start


def describe(rows):
    """rows: (first session, doubled, end as a gain)"""
    def part(chosen):
        ends = [r[2] for r in chosen]
        return dict(rounds=len(chosen), doubled=sprint_study.share(chosen, lambda r: r[1]), **{f"down_{k}": sprint_study.share(ends, lambda x: x <= -k/100) for k in (10, 20, 30, 50)},
                    median=round(statistics.median(ends), 4), mean=round(statistics.mean(ends), 4), worst=round(min(ends), 4))
    starts = {}
    for r in rows:
        starts.setdefault(universe.quarter(r[0]), r[1])
    return dict(all=part(rows), before_2024=part([r for r in rows if r[0] < sprint_study.SPLIT]), since_2024=part([r for r in rows if r[0] >= sprint_study.SPLIT]),
                doubled_by_year={y: sprint_study.share([r for r in rows if r[0][:4] == y], lambda r: r[1]) for y in sorted({r[0][:4] for r in rows})},
                doubled_by_quarter={q: sprint_study.share([r for r in rows if universe.quarter(r[0]) == q], lambda r: r[1]) for q in starts},
                quarter_starts=f"{sum(starts.values())} of {len(starts)}: {' '.join(q for q, hit in starts.items() if hit)}")


BOARD = None


def setup(stocks, dates):
    global BOARD
    BOARD = Market(stocks, dates)


def job(task):
    what, option = task
    board = BOARD
    starts = range(HISTORY, len(board.dates)-sprint.SESSIONS-1)
    drift = 0.
    if option == "no drift":
        drift = statistics.mean(m for i in starts[::21] for m in board.round(i)[3])
    if what == "year":
        rows = [board.year(i, drift) for i in range(HISTORY, len(board.dates)-4*sprint.SESSIONS-2, 3)]
        return dict(starts=len(rows), a_round_doubled=sprint_study.share(rows, lambda r: r[0]), half_gone=sprint_study.share(rows, lambda r: r[1] <= .55),
                    median_left=round(statistics.median(r[1] for r in rows), 3))
    seed = option if isinstance(option, int) else None
    return describe([(board.dates[i+1], r[0], r[1]-1) for i in (starts if seed is None else starts[::3]) for r in [board.round(i, seed, drift)]])


def tight(stocks, dates):
    """The replay of tools/sprint_study.py with signals from the quarterly list only."""
    signals = defaultdict(list)
    for name, stock in stocks.items():
        for day, order in stock["signals"]:
            if universe.quarter(day) in stock["quarters"]:
                signals[day].append((order, name))
    for hits in signals.values():
        hits.sort()
    breadth = {d: sum(len(signals.get(x, ())) for x in dates[max(0, i-strategy.WINDOW+1):i+1]) for i, d in enumerate(dates)}
    book = {n: s["bars"] for n, s in stocks.items()}, signals, breadth
    ends, years = [], []
    for i in range(len(dates)-sprint.SESSIONS):
        ends.append(sprint_study.attempt(book, dates[i:i+sprint.SESSIONS+1])[1])
    for i in range(0, len(dates)-4*sprint.SESSIONS-1, 3):       # four rounds in a row with the same money
        account = sprint_study.Account(book)
        for first in range(i, i+4*sprint.SESSIONS, sprint.SESSIONS):
            start = account.value
            for d, t in zip(dates[first:], dates[first+1:first+1+sprint.SESSIONS]):
                account.session(d, t, start)
        years.append(account.value/sprint_study.MONEY-1)
    return dict(sprint_study.study(book, dates), round_ends=spread(ends), year_ends=spread(years))


def spread(ends):
    """How often money was made or lost, whatever the size."""
    ends = sorted(ends)
    return dict(up=sprint_study.share(ends, lambda x: x > .001), down=sprint_study.share(ends, lambda x: x < -.001), mean=round(statistics.mean(ends), 4),
                median=round(statistics.median(ends), 4), worst_tenth=round(ends[len(ends)//10], 4),
                mean_without_best_5_percent=round(statistics.mean(ends[:len(ends)-len(ends)//20]), 4))


def holding(folder, dates):
    """The same starting days with QQQ and no borrowing, distributions included."""
    close = {r[0]: r[6] for r in backtest.history(folder/"QQQ.csv")}
    after = lambda n, step: [close[dates[i+n]]/close[dates[i]]-1 for i in range(0, len(dates)-n, step)]
    return dict(round_ends=spread(after(sprint.SESSIONS, 1)), year_ends=spread(after(4*sprint.SESSIONS, 3)), best_round=round(max(after(sprint.SESSIONS, 1)), 4))


def run(full, small=None):
    stocks, unreadable = read([full, *([small] if small else [])])
    dates = [r[0] for r in backtest.history(full/"QQQ.csv") if r[0] >= backtest.START]
    tasks = [("round", None), ("round", "no drift"), ("year", None), ("year", "no drift"), *(("round", seed) for seed in range(12))]
    with ProcessPoolExecutor(7, initializer=setup, initargs=(stocks, dates)) as pool:
        steady = pool.submit(tight, stocks, dates)
        strong, flat, year, flat_year, *drawn = pool.map(job, tasks)
        steady = steady.result()
    chances = sorted(r["all"]["doubled"] for r in drawn)
    sizes = {q: len(v) for q, v in sorted(Market(stocks, dates).lists.items())}
    return dict(start=dates[0], end=dates[-1], stocks=len(stocks), unreadable=unreadable, list_sizes=sizes, strong=strong, strong_without_average_gain=flat,
                four_at_random=dict(draws=len(drawn), doubled_median=round(statistics.median(chances), 4), doubled_range=[chances[0], chances[-1]],
                                    down_30_median=statistics.median(r["all"]["down_30"] for r in drawn)),
                strong_for_a_year=year, strong_for_a_year_without_average_gain=flat_year, tight=steady, qqq=holding(full, dates))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--full", type=Path, required=True, metavar="DIR", help="data folder of the complete snapshot")
    parser.add_argument("--small", type=Path, metavar="DIR", help="folder with today's smaller technology stocks")
    parser.add_argument("--fetch", action="store_true", help="download those first")
    args = parser.parse_args()
    if args.fetch:
        if not args.small:
            parser.error("--fetch needs --small DIR")
        fetch(args.small, {p.stem for p in args.full.glob("*.csv")})
    print(json.dumps(run(args.full, args.small), indent=2, allow_nan=False))
