"""Offline tests of a 50% calendar-month account target. No dashboard or order changes.

    python tools/monthly_study.py
    python tools/monthly_study.py --archive market-data.tgz --csv monthly.csv

Fractions in JSON and CSV, e.g. 0.5 means a 50% gain. See docs/monthly-50.md.
"""
import argparse
import csv
import json
from math import isfinite, prod
from pathlib import Path
from statistics import fmean, median

import bounce_study
import monthly_trend as trend
import monthly_v71 as v71

PREVIOUS, LAST = "2010-03-31", "2026-11-30"
STOCK_PREVIOUS = "2015-12-31"


def monthly(curve):
    """Input contains only complete months. Prior month-end NAV starts at one."""
    ends = {}
    previous, peak, drawdown = "", 1., 0.
    for day, value in curve.items():
        if day <= previous or not isfinite(value) or value <= 0:
            raise ValueError(f"Invalid or unordered NAV on {day}")
        previous = day
        ends[day[:7]] = value
        peak = max(peak, value)
        drawdown = min(drawdown, value/peak-1)
    nav = [1., *ends.values()]
    return {m: v/b-1 for b, (m, v) in zip(nav, ends.items())}, drawdown


def describe(months, dd):
    returns = list(months.values())
    nav = [1.]
    for r in returns:
        nav.append(nav[-1]*(1+r))
    n = len(returns)
    target = {}
    for span in (1, 3, 6, 12, 24):
        if n >= span:
            hits = sum(y >= 1.5*x for x, y in zip(nav, nav[span:]))
            target[span] = [hits, n+1-span]
    return dict(n=n, up=sum(r > 0 for r in returns), mean=fmean(returns), median=median(returns),
                best=max(returns), best_date=max(months, key=months.get),
                worst=min(returns), worst_date=min(months, key=months.get),
                plus10=sum(r >= .10 for r in returns), minus10=sum(r <= -.10 for r in returns),
                hit_months=[m for m, r in months.items() if r >= .50],
                rolling50=target, drawdown=dd, cagr=nav[-1]**(12/n)-1,
                cagr_best_flat=(nav[-1]/(1+max(returns)))**(12/n)-1)


def rolling21(curve, previous=PREVIOUS):
    """21 close-to-close returns. Count independent time spans separately from overlapping windows."""
    nav = [(previous, 1.), *curve.items()]
    spans = [(y/x-1, a, b) for (a, x), (b, y) in zip(nav, nav[21:])]
    hits = [(a, b) for r, a, b in spans if r >= .5]
    non_overlapping = []
    for start, end in hits:
        if not non_overlapping or start >= non_overlapping[-1][1]:
            non_overlapping.append((start, end))
    return dict(windows=len(spans), hits=len(hits), best=max(spans) if spans else None,
                non_overlapping=non_overlapping)


def contribution(base, variant):
    """Drop the months with the largest relative advantage from BOTH compound paths."""
    if base.keys() != variant.keys():
        raise ValueError("The two paths need the same months")
    ratios = sorted(((1+variant[m])/(1+base[m]), m) for m in base)
    return dict(best_three=[m for _, m in ratios[-3:]],
                relative={n: prod(x for x, _ in ratios[:len(ratios)-n])-1
                          for n in (0, 1, 3, 5) if len(ratios) > n})


def fresh_windows(days, data, size, add):
    """Restart each 21-session window with cash and no carried positions."""
    spans = []
    for i in range(len(days)-20):
        block = days[i:i+21]
        nav, _ = v71.replay(block, data, size, add=add)
        spans.append((nav[block[-1]]-1, block[0], block[-1]))
    return dict(windows=len(spans), hits=sum(r >= .5 for r, _, _ in spans), best=max(spans))


def summarize(curve):
    months, dd = monthly(curve)
    info = describe(months, dd)
    segments = {}
    start = 1.
    for a, b in [("2010", "2017"), ("2018", "2024"), ("2025", "2026")]:
        section = {d: v/start for d, v in curve.items() if a <= d[:4] <= b}
        if section:
            segment = describe(*monthly(section))
            segments[a] = {k: segment[k] for k in ("n", "cagr", "drawdown", "best", "hit_months")}
            start *= next(reversed(section.values()))
    info["periods"] = segments
    return months, info


def write_csv(path, tables):
    with path.open("w", encoding="utf-8", newline="") as stream:
        w = csv.writer(stream, lineterminator="\n")
        w.writerow(["month", *tables])
        for d in sorted({m for table in tables.values() for m in table}):
            w.writerow([d, *(f"{t[d]:.8f}" if d in t else "" for t in tables.values())])


def check_days(days):
    if (not days or days[0] != "2010-04-01" or days[-1] != LAST or
            len(days) != 4192 or days != sorted(set(days)) or STOCK_PREVIOUS not in days):
        raise ValueError("Expected all 4,192 QQQ sessions from April 2010 through November 2026")


def run(archive=None):
    days = sorted(d for d in bounce_study.load(bounce_study.FOLDER, "QQQ") if PREVIOUS < d <= LAST)
    check_days(days)
    tables, results, coverage = {}, {}, {}

    def save(name, curve, counts=None, stress=None):
        table, stats = summarize(curve)
        prior = STOCK_PREVIOUS if name.startswith("leader_") else PREVIOUS
        stats["rolling21"] = rolling21(curve, prior)
        if stress is not None:
            test = describe(*monthly(stress))
            stats["double_cost"] = {k: test[k] for k in ("cagr", "drawdown", "hit_months")}
            stats["double_cost"]["rolling21"] = rolling21(stress, prior)
        tables[name] = table
        results[name] = dict(stats, **(counts or {}))

    data = v71.prepare()
    for key, size, add in [
        ("v71", "base", False), ("v71_add", "base", True),
        ("tq50", "tq50", False), ("tq50_add", "tq50", True),
        ("double", "double", False), ("double_add", "double", True),
        ("full", "full", False), ("full_add", "full", True),
    ]:
        events = []
        curve, adds = v71.replay(days, data, size, add=add, add_log=events)
        stress, _ = v71.replay(days, data, size, add=add, cost_scale=2.)
        save(key, curve, {"adds": adds}, stress)
        results[key]["fresh21"] = fresh_windows(days, data, size, add)
        _, first, last = results[key]["rolling21"]["best"]
        results[key]["adds_in_best21"] = [(day, sym) for day, sym, _ in events if first < day <= last]
    for key, mode, add in [("v71_step", "base", False), ("tq50_add_step", "tq50", True)]:
        curve, _ = v71.replay(days, data, mode, add=add, raise_step=1.005)
        save(key, curve)
    for pct in (5, 12):
        curve, adds = v71.replay(days, data, "tq50", add=True, add_threshold=pct/100)
        save(f"tq50_add_{pct}", curve, {"adds": adds})
    bars, orders, exits = data
    etf_only = bars, {d: e for d, e in orders.items() if e.kind != "large"}, exits
    for key, mode, add in [("v71_etf", "base", False), ("tq50_add_etf", "tq50", True)]:
        curve, _ = v71.replay(days, etf_only, mode, add=add)
        save(key, curve)

    prices, levels, signals, both, bullish = trend.funds(days, PREVIOUS)
    for ticker in ("SOXL", "TQQQ"):
        tape = prices[ticker]
        save("hold_"+ticker, {d: .999*tape[d][1]/tape[days[0]][0] for d in days})

    def compare(name, sessions, previous, tape, features, picks, rule):
        args = sessions, previous, tape, features, picks, bullish, rule
        curve, counts = trend.simulate(*args, fee=.001)
        stress, _ = trend.simulate(*args, fee=.002)
        save(name, curve, counts, stress)

    for key, rule in {
        "half": trend.Rule(), "small_add": trend.Rule(.25, .5), "add": trend.Rule(.5, 1),
        "full": trend.Rule(1), "market": trend.Rule(1, dynamic=True),
        "vol": trend.Rule(.5, 1, trail=True), "brake": trend.Rule(.5, 1, brake=True),
        "inverse": trend.Rule(.5, 1),
    }.items():
        compare("rotation_"+key, days, PREVIOUS, prices, levels, both if key == "inverse" else signals, rule)

    if archive:
        tape, features, selections, coverage = trend.leaders(archive, STOCK_PREVIOUS, LAST)
        period = [d for d in days if d > STOCK_PREVIOUS]
        for kind, picks in selections.items():
            for name, rule in [("half", trend.Rule()), ("add", trend.Rule(.5, 1)), ("full", trend.Rule(1))]:
                compare(f"leader_{kind}_{name}", period, STOCK_PREVIOUS, tape, features, picks, rule)
    comparisons = {f"{a}_to_{b}": contribution(tables[a], tables[b]) for a, b in
                   [("v71", "tq50"), ("v71", "v71_add"), ("tq50", "tq50_add")]}
    return tables, {"first": days[0], "last": days[-1], "stocks": coverage,
                    "contribution": comparisons, "results": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Pinned jiaren19/market-data .tar.gz for individual stocks")
    parser.add_argument("--csv", type=Path, help="Optional table of all monthly net returns")
    args = parser.parse_args()
    monthly_returns, output = run(args.archive)
    if args.csv:
        write_csv(args.csv, monthly_returns)
    print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
