"""Replay both ways of playing a round on the lists the dashboard would have made, quarter by quarter.

    python tools/ways_study.py --full DIR --small DIR [--fetch]
    python tools/ways_study.py --full DIR --small DIR --sizing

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


FEE = sprint_study.FEE              # of every purchase and sale
INTEREST = sprint_study.INTEREST    # yearly, on borrowed money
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


def history(path):
    """Like backtest.history, but one impossible bar is skipped instead of losing the whole stock."""
    previous = ""
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            try:
                o, h, l, c, adj, v = (float(row[k]) for k in ("open", "high", "low", "close", "adj_close", "volume"))
            except (TypeError, ValueError):
                continue
            if row["date"] > previous and 0 < min(o, h, l, c, adj) and l <= min(o, c) and max(o, c) <= h and v >= 0:
                previous = row["date"]
                yield previous, o, h, l, c, v, adj


def load(path):
    """Bars with EMA10, signal days and, for every quarter, whether the stock is on the list."""
    records = list(history(path))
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
        if table.exists():      # a stock without a label here can still come from the other folder
            chosen = {r["symbol"] for r in csv.DictReader(io.StringIO(table.read_text(encoding="utf-8-sig"))) if r["sector"] == universe.SECTOR}
        for path in sorted(folder.glob("*.csv")):
            if path.stem[0] not in "_^" and (chosen is None or path.stem in chosen):
                paths.setdefault(path.stem, path)
    with ProcessPoolExecutor(8) as pool:
        return {name: stock for name, stock in pool.map(load, paths.values(), chunksize=8) if stock}


class Market:
    """Prices by position in one common calendar, and the list of each quarter."""
    def __init__(self, stocks, dates):
        self.dates = dates
        at = {d: i for i, d in enumerate(dates)}
        self.prices = {n: {at[d]: (b[0], b[3], b[1]/b[2]-1) for d, b in s["bars"].items() if d in at} for n, s in stocks.items()}
        self.first = {n: s["first"] for n, s in stocks.items()}
        self.lists = defaultdict(set)
        for name, stock in stocks.items():
            for quarter in stock["quarters"]:
                self.lists[quarter].add(name)

    def ranked(self, i, seed=None, weakest=False):
        """Names for purchases after the close of session i, strongest first, or shuffled for the control."""
        pool = []
        for name in sorted(self.lists[universe.quarter(self.dates[i+1])]):
            p = self.prices[name]
            if (i in p and i-HALF_YEAR in p and p[i][1] >= 5 and self.first[name] <= self.dates[i]
                    and statistics.mean(p[j][2] for j in range(i-19, i+1) if j in p) >= sprint.MOVES):
                pool.append(name)
        if seed is None:
            return sorted(pool, key=lambda n: self.prices[n][i][1]/self.prices[n][i-HALF_YEAR][1]*(1 if weakest else -1))
        random.Random(f"{universe.quarter(self.dates[i+1])}{seed}").shuffle(pool)
        return pool

    def round(self, i, seed=None, drift=0., start=1., leverage=sprint.LEVERAGE, short=False, *, protect=False, names=None):
        """One round of "strong", bought at the open of session i+1 with own money, enlarged once after the gain.

        Returns (doubled, end value, session it ended, daily moves, whether the floor was hit). drift is taken off
        every daily move. short sells the weakest names instead, by the same rule in the mirror.
        """
        slots, side = sprint.WAYS["strong"].slots, -1 if short else 1
        # Freeze the choices at the signal close. A missing open leaves cash, never the fifth-ranked stock.
        chosen = self.ranked(i, seed, short)[:slots] if names is None else names
        names = [n for n in chosen if i+1 in self.prices[n]]
        shares, price = {}, {n: self.prices[n][i+1][0] for n in names}
        cash = start
        for name in names:
            shares[name] = side*start/slots/price[name]
            cash -= side*start/slots+start/slots*FEE
        moves, state, more, lifted = [], "open", 0., False
        for j in range(i+1, min(i+2+sprint.SESSIONS, len(self.dates))):
            bars = {n: self.prices[n].get(j) for n in names}
            if j > i+1:
                opening = {n: price[n]*(bars[n][0]/before[n]*(1-.3*drift) if bars[n] else 1) for n in names}
                worth = sum(shares[n]*opening[n] for n in names)
                if state != "open" or j > i+sprint.SESSIONS:
                    return state == "goal", max(0., cash+worth-abs(worth)*FEE), j, moves, state == "floor"
                if more:
                    cash -= worth*more+abs(worth)*more*FEE
                    shares = {n: x*(1+more) for n, x in shares.items()}
                    more = 0.
                for n in names:
                    if bars[n]:
                        moves.append(bars[n][1]/before[n]-1)
                        price[n] *= bars[n][1]/before[n]*(1-drift)
            else:
                price = {n: price[n]*bars[n][1]/bars[n][0]*(1-.7*drift) for n in names}
            before = {n: bars[n][1] if bars[n] else before[n] for n in names}
            worth = sum(shares[n]*price[n] for n in names)
            value = cash+worth
            cash -= max(0., abs(worth)-value)*INTEREST/252
            state = sprint.state(start, value, way="strong", raised=protect and lifted)
            if state == "open" and not lifted:
                more = sprint.lift(start, value, abs(worth), leverage)
                lifted = more > 0
        return state == "goal", max(0., value-abs(worth)*FEE), j, moves, state == "floor"

    def attempt(self, i, drift=0., leverage=sprint.LEVERAGE):
        """Rounds with the same money until one doubles or the rules say stop. Returns (a round doubled, what is left, rounds)."""
        start, rounds = 1., 0
        while rounds < sprint.ROUNDS and sprint.state(start, start, first=1., way="strong") == "open":
            doubled, start, i, *_ = self.round(i, None, drift, start, leverage)
            rounds += 1
            if doubled:
                return True, start, rounds
        return False, start, rounds


def describe(rows):
    """rows: (first session, doubled, end as a gain, floor hit)"""
    def part(chosen):
        ends = [r[2] for r in chosen]
        sold = [r[2] for r in chosen if r[3]]
        return dict(rounds=len(chosen), doubled=sprint_study.share(chosen, lambda r: r[1]), floor_hit=sprint_study.share(chosen, lambda r: r[3]),
                    floor_median=round(statistics.median(sold), 4) if sold else None, up=sprint_study.share(ends, lambda x: x > 0), **{f"down_{k}": sprint_study.share(ends, lambda x: x <= -k/100) for k in (10, 20, 30, 50)},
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
    what, option, leverage = task
    board = BOARD
    starts = range(HISTORY, len(board.dates)-sprint.SESSIONS-1)
    drift = 0.
    if option == "no drift":
        drift = statistics.mean(m for i in starts[::21] for m in board.round(i, leverage=1.)[3])
    if what == "attempt":
        rows = [board.attempt(i, drift, leverage) for i in range(HISTORY, len(board.dates)-sprint.ROUNDS*(sprint.SESSIONS+1)-1, 3)]
        return dict(starts=len(rows), a_round_doubled=sprint_study.share(rows, lambda r: r[0]), quarter_gone=sprint_study.share(rows, lambda r: r[1] <= .75),
                    half_gone=sprint_study.share(rows, lambda r: r[1] <= .55), up=sprint_study.share(rows, lambda r: r[1] > 1), median_left=round(statistics.median(r[1] for r in rows), 3))
    seed = option if isinstance(option, int) else None
    results = [(i, board.round(i, seed, drift, 1., leverage, option == "short")) for i in (starts if seed is None else starts[::3])]
    return describe([(board.dates[i+1], r[0], r[1]-1, r[4]) for i, r in results])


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


def sizing(stocks, dates):
    """Compare identical starts. Report proceeds at the next open separately from a target touched at a close."""
    board = Market(stocks, dates)
    slots = sprint.WAYS["strong"].slots
    variants = {"own": (1., False), "one_and_half": (1.5, False),
                "two": (2., False), "two_exit_at_start_after_lift": (2., True)}
    trials = {k: [] for k in variants}
    for i in range(HISTORY, len(dates)-sprint.SESSIONS-1):
        picks = board.ranked(i)[:slots]
        for key, (leverage, protect) in variants.items():
            hit, value, _, _, floor = board.round(i, leverage=leverage, protect=protect, names=picks)
            trials[key].append((dates[i+1], hit, value-1, floor))

    def report(rows):
        if not rows:
            return None
        returns = [r[2] for r in rows]
        return dict(n=len(rows), hit=round(statistics.mean(r[1] for r in rows), 5),
                    doubled=round(statistics.mean(x >= sprint.GOAL for x in returns), 5),
                    down20=round(statistics.mean(x <= -.2 for x in returns), 5),
                    positive=round(statistics.mean(x > 0 for x in returns), 5),
                    median=round(statistics.median(returns), 5), worst=round(min(returns), 5))

    # Split by the first session, as in the main table.
    return {k: dict(all=report(v), before_2024=report([r for r in v if r[0] < sprint_study.SPLIT]),
                    since_2024=report([r for r in v if r[0] >= sprint_study.SPLIT]),
                    nonoverlap=report(v[::sprint.SESSIONS+1])) for k, v in trials.items()}


def run(full, small=None, compare=False):
    stocks = read([full, *([small] if small else [])])
    dates = [r[0] for r in backtest.history(full/"QQQ.csv") if r[0] >= backtest.START]
    if compare:
        return dict(first=dates[0], last=dates[-1], stocks=len(stocks), sizing=sizing(stocks, dates))
    tasks = [("round", None, 2.), ("round", "no drift", 2.), ("attempt", None, 2.), ("attempt", "no drift", 2.), ("round", None, 1.5), ("round", None, 1.), ("round", "short", 2.),
             *(("round", seed, 2.) for seed in range(12))]
    with ProcessPoolExecutor(7, initializer=setup, initargs=(stocks, dates)) as pool:
        steady = pool.submit(tight, stocks, dates)
        strong, flat, attempt, flat_attempt, less, none, short, *drawn = pool.map(job, tasks)
        steady = steady.result()
    chances = sorted(r["all"]["doubled"] for r in drawn)
    return dict(start=dates[0], end=dates[-1], stocks=len(stocks), list_sizes={q: len(v) for q, v in sorted(Market(stocks, dates).lists.items())},
                strong=strong, strong_without_average_gain=flat, strong_borrowing_to_1_5=less["all"], strong_without_borrowing=none["all"], weakest_sold_short=short,
                four_at_random=dict(draws=len(drawn), doubled_median=round(statistics.median(chances), 4), doubled_range=[chances[0], chances[-1]],
                                    floor_hit_median=round(statistics.median(r["all"]["floor_hit"] for r in drawn), 4)),
                attempt=attempt, attempt_without_average_gain=flat_attempt, tight=steady, qqq=holding(full, dates))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--full", type=Path, required=True, metavar="DIR", help="data folder of the complete snapshot")
    parser.add_argument("--small", type=Path, metavar="DIR", help="folder with today's smaller technology stocks")
    parser.add_argument("--fetch", action="store_true", help="download those first")
    parser.add_argument("--sizing", action="store_true", help="compare leverage and one exit rule on the same starts")
    args = parser.parse_args()
    if args.fetch:
        if not args.small:
            parser.error("--fetch needs --small DIR")
        fetch(args.small, {p.stem for p in args.full.glob("*.csv")})
    print(json.dumps(run(args.full, args.small, args.sizing), indent=2, allow_nan=False))
