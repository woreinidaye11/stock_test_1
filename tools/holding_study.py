"""How long to hold, and two prompts on the dashboard that look like trades.

Day trades: does a trailing stop help a purchase at the open that is sold by the close? Uses Yahoo's
60-minute bars, about three years. Longer holds: a 200-day average on index funds, and what the daily
reset costs a 2x single-stock fund. Also: what SOXS did after the page showed a bearish SOXL pattern.
--fetch stores the bars in .kantu-local/holding, about 270 requests.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date
import json
import math
from pathlib import Path
import statistics
import time
import urllib.request

import backtest
import market
import setups
import today


CACHE = Path(__file__).resolve().parents[1]/".kantu-local"/"holding"
# Fund, stock, and distributions missing from Yahoo's adjusted prices (ex-date, dollars per share).
PAIRS = (("MUU", "MU", {}), ("LITX", "LITE", {"2026-12-21": 1.74609}))
TRAILS = (None, 1/4, 1/3, 1/2)


def fetch(folder):
    folder.mkdir(parents=True, exist_ok=True)

    def hourly(name):
        target = folder/f"{name}-60m.csv"
        if target.exists():
            return
        for period in ("730d", "2y", "1y"):
            try:
                bars = list(market.candles(market.fetch(name, "60m", period)))
            except market.RateLimited:
                raise
            except market.FeedError:
                continue
            target.write_text("\n".join(",".join(map(str, b)) for b in bars))
            return

    def daily(name):
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{name}?period1=1104537600"
               f"&period2={int(time.time())}&interval=1d")
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 Kantu/1.0"})
        with urllib.request.urlopen(request, timeout=20) as response:
            result = json.load(response)["chart"]["result"][0]
        q = result["indicators"]["quote"][0]
        rows = zip(result["timestamp"], q["open"], q["high"], q["low"], q["close"], q["volume"],
                   result["indicators"]["adjclose"][0]["adjclose"])
        (folder/f"{name}-1d.csv").write_text("\n".join(",".join(map(str, (market.day_of(t), *row)))
                                                      for t, *row in rows if all(x is not None for x in row)))
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(hourly, today.NAMES))
        list(pool.map(daily, ["QQQ", *setups.FUNDS, *(n for pair in PAIRS for n in pair[:2])]))


def day_trade(bars, close, swing, trail):
    """Bought at the first open. The stop trails the highest price of the bars already finished."""
    entry = top = bars[0][1]
    for _, opening, high, low, *_ in bars:
        stop = top*(1-trail*swing) if trail else 0
        if low <= stop:
            return min(opening, stop)/entry-1
        top = max(top, high)
    return close/entry-1


def day_trades(folder, snapshot):
    results, after_gain = {k: [] for k in TRAILS}, []
    for name in today.NAMES:
        source = folder/f"{name}-60m.csv"
        if not source.exists():
            continue
        daily = list(backtest.history(snapshot/f"{name}.csv"))
        index = {r[0]: i for i, r in enumerate(daily)}
        sessions = {}
        with source.open(newline="") as f:
            for row in csv.reader(f):
                t = int(row[0])
                day = market.day_of(t)
                start, end = market.session(day)
                if start <= t < end and (t-start) % 3600 == 0:
                    sessions.setdefault(str(day), []).append((t, *map(float, row[1:])))
        for day, bars in sessions.items():
            i = index.get(day)
            if i is None or i < 60 or len(bars) < 6:
                continue
            before, close = daily[i-20:i], daily[i][4]
            swing = sum(b[2]/b[3]-1 for b in before)/20
            if swing < .04 or sum(b[4]*b[5] for b in before)/20 < 5e7 or abs(bars[-1][4]/close-1) > .015:
                continue                # too quiet, too thin, or a split the two sources handle differently
            bars.sort()
            for k in TRAILS:
                results[k].append((day, day_trade(bars, close, swing, k)))
            if bars[0][4] > bars[0][1]:
                after_gain.append(close/bars[0][4]-1)

    def summary(rows):
        by_day = {}
        for day, value in rows:
            by_day.setdefault(day, []).append(value)
        means, ordered = [statistics.mean(v) for v in by_day.values()], sorted(v for _, v in rows)
        return dict(trades=len(rows), days=len(means), average=statistics.mean(means), median=statistics.median(ordered),
                    above_entry=sum(v > 0 for v in ordered)/len(ordered),
                    standard_error=statistics.stdev(means)/math.sqrt(len(means)), worst_tenth=ordered[len(rows)//10],
                    worst_percent=ordered[len(rows)//100], best_tenth=ordered[-len(rows)//10])
    report = {"hold to the close" if k is None else f"trail {k:.2f} of the daily range": summary(v) for k, v in results.items()}
    return dict(report, after_a_rising_first_hour=dict(trades=len(after_gain), rising=sum(x > 0 for x in after_gain)/len(after_gain)))


def daily_bars(folder, name):
    """Date, open, high, low, close, volume, adjusted close."""
    with (folder/f"{name}-1d.csv").open(newline="") as f:
        return [(r[0], *map(float, r[1:])) for r in csv.reader(f)]


def after_bearish_soxl(folder, sessions=10):
    """SOXS bought at the next open after each bearish SOXL pattern, against any other day."""
    stock, inverse = (daily_bars(folder, n) for n in setups.FUNDS)
    place = {r[0]: i for i, r in enumerate(inverse)}
    # Keep the high and low around the open and close, as the dashboard does.
    study = today.study([(d, o, max(o, h, c), min(o, l, c), c, v) for d, o, h, l, c, v, _ in stock])
    nine = today.line(study[1], 9)

    def hold(i):
        return inverse[i+sessions][4]/inverse[i+1][1]-1
    hits = [place[stock[i][0]] for i in range(130, len(stock))
            if setups.daily(study, i, nine) == "short" and place.get(stock[i][0], len(inverse)) < len(inverse)-sessions]
    returns, usual = [hold(i) for i in hits], [hold(i) for i in range(hits[0], len(inverse)-sessions)]
    return dict(signals=len(returns), first=inverse[hits[0]][0], sessions=sessions, average=statistics.mean(returns),
                median=statistics.median(returns), rising=sum(x > 0 for x in returns)/len(returns),
                any_day_since=statistics.mean(usual))


def long_hold(series, start, average=None, cost=.0005, cash=.03):
    """Held throughout, or only on the day after a close above the moving average."""
    first = next(i for i, (d, _) in enumerate(series) if d >= start)
    value = peak = 1.
    worst, held = 0., False
    for i in range(first+1, len(series)):
        wanted = average is None or series[i-1][1] > statistics.fmean(c for _, c in series[max(0, i-average):i])
        value *= series[i][1]/series[i-1][1] if wanted else 1+cash/252
        value *= 1-cost*(wanted != held)
        held, peak = wanted, max(peak, value)
        worst = min(worst, value/peak-1)
    years = (date.fromisoformat(series[-1][0])-date.fromisoformat(series[first][0])).days/365.25
    return dict(start=series[first][0], end=series[-1][0], yearly=value**(1/years)-1, worst_drop=worst)


def reset_cost(folder, fund, stock, paid):
    """Total return of both. Listed distributions are added only while Yahoo's adjusted price lacks them."""
    a, b = ({r[0]: r for r in daily_bars(folder, n)} for n in (fund, stock))
    days = sorted(set(a) & set(b))
    value = top = 1.
    for x, y in zip(days, days[1:]):
        known = abs((a[y][6]/a[y][4])/(a[x][6]/a[x][4])-1) > 1e-4
        value *= a[y][6]/a[x][6] if known or y not in paid else (a[y][4]+paid[y])/a[x][4]
        top = max(top, value)
    return dict(start=days[0], end=days[-1], stock=b[days[-1]][6]/b[days[0]][6]-1, fund=value-1, from_peak=value/top-1)


def run(folder, snapshot):
    index = [(r[0], r[6]) for r in daily_bars(folder, "QQQ")]
    return dict(day_trades=day_trades(folder, snapshot),
                qqq_held=long_hold(index, "2006-01-01"), qqq_above_200_day=long_hold(index, "2006-01-01", 200),
                funds={f: reset_cost(folder, f, s, paid) for f, s, paid in PAIRS},
                soxs_after_bearish_soxl=after_bearish_soxl(folder))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--data", type=Path, default=CACHE)
    parser.add_argument("--snapshot", type=Path, default=backtest.CACHE)
    args = parser.parse_args()
    if args.fetch:
        fetch(args.data)
    if not (args.data/"QQQ-1d.csv").is_file() or not (args.snapshot/"QQQ.csv").is_file():
        parser.error("Run tools/backtest.py --fetch, then this script with --fetch")
    print(json.dumps(run(args.data, args.snapshot), indent=2, allow_nan=False))
