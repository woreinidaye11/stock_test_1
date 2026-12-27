"""Offline portfolio replay of the regular-session pullback screen.

Use --fetch once to cache the pinned public snapshot. No broker or live server
is involved. A CSV directory can also be supplied explicitly via --data.
"""
import argparse
import csv
import json
import math
import statistics
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import strategy
import today


SNAPSHOT = "23e004a0bcba936f5ca2c73b89a6a44110330f78"
SOURCE = f"https://raw.githubusercontent.com/jiaren19/market-data/{SNAPSHOT}/data/"
CACHE = Path(__file__).resolve().parents[1] / ".kantu-local" / ("replay-" + SNAPSHOT[:8])
START, END = "2016-11-30", "2026-11-30"
SLOTS = 5


def download(path):
    if path.exists():
        return
    with urllib.request.urlopen(SOURCE + path.name, timeout=30) as response:
        data = response.read(1_000_000)
    if not data.startswith(b"date,open,high,low,close,adj_close,volume"):
        raise ValueError(f"Unexpected file for {path.name}")
    path.write_bytes(data)


def history(path):
    previous = ""
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            day = row["date"]
            o, h, l, c, adj, v = (float(row[k]) for k in
                                  ("open", "high", "low", "close", "adj_close", "volume"))
            if (day <= previous or not all(math.isfinite(x) for x in (o, h, l, c, adj, v))
                    or min(o, h, l, c, adj) <= 0 or v < 0 or h < max(o, c) or l > min(o, c)):
                raise ValueError(f"Invalid daily bar in {path.name} on {day}")
            previous = day
            yield day, o, h, l, c, v, adj


def prepare(folder, study_hook=None):
    benchmark = list(history(folder / "QQQ.csv"))
    dates = [row[0] for row in benchmark]
    left, right = dates.index(START), dates.index(END)
    sessions = dates[left:right+1]
    prices, signals = {}, defaultdict(list)
    for name in today.NAMES:
        records = list(history(folder / (name + ".csv")))
        if not records or [r[0] for r in records] != dates[dates.index(records[0][0]):]:
            raise ValueError(f"Missing sessions for {name}, cannot verify consecutive days")
        study = today.study([r[:6] for r in records])
        if study_hook is not None:
            study_hook(name, study)
        prices[name] = {}
        for i, (day, o, h, l, c, v, adj) in enumerate(records):
            if not dates[left-strategy.WINDOW+1] <= day <= END:
                continue
            prices[name][day] = (o, h, l, c, adj, study[2][i], v)
            if i >= 130 and day < END and strategy.rebound(study, i):
                gain = max(c / records[i-k][4] - 1 for k in (21, 63, 126))
                signals[day].append((-round(100*gain, 2), name))
    for hits in signals.values():
        hits.sort()
    breadth = {dates[i]: sum(len(signals[d]) for d in dates[i-strategy.WINDOW+1:i+1])
               for i in range(left, right)}
    qqq = [r[-1] / benchmark[left][-1] for r in benchmark[left:right+1]]
    return sessions, prices, signals, breadth, qqq


@dataclass
class Position:
    units: float
    cost: float
    floor: float
    entry_day: str
    signal_equity: float


def replay(dates, prices, signals, breadth, fee, clustered=False, breakout=False, *,
           risk_budget=None, account_returns=None):
    """Orders and their dollar budgets are fixed at the prior close.

    Use split-adjusted OHLC for triggers, adjusted units to include dividends,
    and no same-day recycling of freed slots or sale proceeds.
    Optionally collect closed-trade P&L as fractions of the signal-day account.
    """
    if risk_budget is not None and (not breakout or not 0 < risk_budget <= 1):
        raise ValueError("A risk budget in (0, 1] requires a known breakout level")
    cash, equity, positions = 1.0, [1.0], {}
    closed = []
    for d, t in zip(dates, dates[1:]):
        free = SLOTS - len(positions)
        budget = min(cash/free, equity[-1]/SLOTS) if free else 0
        orders = [n for _, n in signals[d] if n not in positions][:free]
        if budget > 1e-9 and (not clustered or strategy.qualified(breadth[d])):
            for name in orders:
                _, trigger, floor, *_ = prices[name][d]
                stake = budget
                if risk_budget is not None:
                    # Estimate loss at the known trigger, including both fees.
                    # A gap above it or through the stop can exceed this budget.
                    planned_loss = 1 - (floor/trigger) * (1-fee)/(1+fee)
                    if planned_loss <= 0:
                        continue
                    stake = min(stake, equity[-1]*risk_budget/planned_loss)
                o, h, _, c, adj, _, _ = prices[name][t]
                if breakout and not strategy.touched(h, trigger):
                    continue
                entry = max(o, trigger) if breakout else o
                units = stake / (entry * (adj/c) * (1+fee))
                positions[name] = Position(units, stake, floor, t, equity[-1])
                cash -= stake
        assets = 0.0
        for name, pos in list(positions.items()):
            o, _, l, c, adj, _, volume = prices[name][t]
            if volume <= 0:
                raise ValueError(f"Unpriced holding {name} on {t}")
            prior = prices[name][d]
            if pos.entry_day != t and prior[3] < prior[5]:
                exit_price = o  # yesterday closed below EMA10
            elif l <= pos.floor:
                # Daily bars cannot resolve a same-day trigger and stop.
                # Assume the stop followed entry. Gap exits use the worse open.
                exit_price = pos.floor if breakout and pos.entry_day == t else min(o, pos.floor)
            else:
                assets += pos.units * adj
                continue
            proceeds = pos.units * exit_price * (adj/c) * (1-fee)
            closed.append(proceeds/pos.cost-1)
            if account_returns is not None:
                account_returns.append((proceeds-pos.cost)/pos.signal_equity)
            cash += proceeds
            del positions[name]
        equity.append(cash+assets)
    return equity, closed


def summarize(dates, equity):
    # The fixed replay covers exactly ten years, with a month-end starting NAV.
    months = list({day[:7]: x for day, x in zip(dates, equity)}.values())
    if len(months) != 121 or len(equity) != len(dates):
        raise ValueError("Expected 121 month-end observations")
    periods = [b/a-1 for a, b in zip(months, months[2:])]
    peak, drawdown = equity[0], 0.
    for value in equity:
        peak = max(peak, value)
        drawdown = min(drawdown, value/peak-1)
    return dict(cagr=(equity[-1]/equity[0])**.1-1, drawdown=drawdown,
                windows=len(periods), doubles=sum(x >= 1 for x in periods),
                best=max(periods), worst=min(periods), median=statistics.median(periods))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=CACHE)
    parser.add_argument("--fetch", action="store_true", help="Download missing snapshot files")
    parser.add_argument("--fee-bps", type=float, default=10, help="One-way cost in basis points")
    args = parser.parse_args()
    if not 0 <= args.fee_bps < 10000:
        parser.error("Expected one-way cost in [0, 10000)")
    files = [args.data / (n+".csv") for n in ["QQQ", *today.NAMES]]
    if args.fetch:
        args.data.mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(download, files))
    if not all(p.is_file() for p in files):
        parser.error("Missing daily CSVs. Use --fetch once or pass --data DIR.")
    dates, prices, signals, breadth, qqq = prepare(args.data)
    results = {"QQQ": summarize(dates, qqq)}
    for name, group, high in (("baseline", False, False), ("cluster", True, False),
                              ("breakout", False, True), ("combined", True, True)):
        curve, trades = replay(dates, prices, signals, breadth, args.fee_bps/10000, group, high)
        results[name] = dict(summarize(dates, curve), closed=len(trades),
                             win_rate=sum(x > 0 for x in trades)/len(trades) if trades else None)
    print(json.dumps(dict(start=START, end=END, cost_bps=args.fee_bps, slots=SLOTS,
                          universe=len(today.NAMES), results=results), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
