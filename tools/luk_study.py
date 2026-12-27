"""Exploratory daily-bar tests inspired by Martin Luk's public interviews.

The hypotheses below are our own proxies. No broker connection or live signals.
Use the same snapshot and price conventions as tools/backtest.py.
"""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import statistics

import backtest
import strategy
import today


MID = "2021-11-30"
RECENT = "2026-08-31"
RISK = .003


def first_touch(bars, ema, peak, i):
    """Rising average, first test since the latest 21-session closing high."""
    return (ema[i] > ema[i-1] and bars[i][3] <= ema[i]*1.005 and bars[i][4] > ema[i]
            and all(bars[j][3] > ema[j]*1.005 for j in range(peak+1, i)))


def weak_bounce(bars, closes, nine, twenty_one, fifty, i):
    """A bearish observation for a forward price study, not a short order."""
    if not nine[i] < twenty_one[i] < fifty[i]:
        return False
    _, o, h, _, c, _ = bars[i]
    if c >= o or min(c/closes[i-k] for k in (21, 63, 126)) > .7:
        return False
    bottom = min(range(i-20, i+1), key=lambda j: (closes[j], -j))
    return 3 <= i-bottom <= 7 and any(
        ema[i] < ema[i-1] and h >= .995*ema[i] and c < ema[i]
        for ema in (nine, twenty_one))


class Study:
    def __init__(self):
        self.long = {name: defaultdict(list) for name in ("age_3_7", "first_21", "first_9_or_21")}
        self.weak = defaultdict(list)

    def collect(self, name, study):
        bars, closes, _, twenty_one, fifty = study
        nine = today.line(closes, 9)
        for i in range(130, len(bars)):
            day, o, _, _, c, _ = bars[i]
            if not backtest.START <= day < backtest.END:
                continue
            if nine[i] < twenty_one[i] < fifty[i]:
                if weak_bounce(bars, closes, nine, twenty_one, fifty, i) and today.pullback(study, i)["liquid"]:
                    self.weak[day].append(name)
                continue
            if c <= o or twenty_one[i] <= fifty[i]:
                continue
            p = today.pullback(study, i)
            if not (p["liquid"] and p["trend"] and p["strong"] and 3 <= p["ago"] <= 7):
                continue
            order = (-round(max(p["g"]), 2), name)
            if p["touch"] and p["rebound"]:
                self.long["age_3_7"][day].append(order)
            peak = i-p["ago"]
            first = first_touch(bars, twenty_one, peak, i)
            if first:
                self.long["first_21"][day].append(order)
            if first or first_touch(bars, nine, peak, i):
                self.long["first_9_or_21"][day].append(order)


def holding_return(prices, start, end):
    """Next open to fifth regular close, with the opening day's adjustment factor."""
    opening = prices[start]
    return prices[end][4] / (opening[0] * (opening[4]/opening[3])) - 1


def above_ema50(benchmark):
    """Classify at the signal close. Use the full pre-sample history for warmup."""
    days = sorted(benchmark)
    closes = [benchmark[d][3] for d in days]
    return {d for d, c, ema in zip(days, closes, today.line(closes, 50)) if c >= ema}


def bounce_summary(dates, weak, prices, benchmark, above):
    # Aggregate same-day tickers before comparing dates. Five-day windows can overlap.
    observations = []
    for i in range(len(dates)-5):
        day = dates[i]
        if not weak.get(day):
            continue
        entry, end = dates[i+1], dates[i+5]
        returns = [holding_return(prices[n], entry, end) for n in weak[day]]
        observations.append((day, end, len(returns), statistics.mean(returns),
                             holding_return(benchmark, entry, end)))

    def summarize(start, finish, trend=None):
        subset = [r for r in observations if start <= r[0] and r[1] <= finish
                  and (trend is None or (r[0] in above) == trend)]
        if not subset:
            return dict(signals=0, dates=0)
        return dict(signals=sum(r[2] for r in subset), dates=len(subset),
                    mean=statistics.mean(r[3] for r in subset),
                    median=statistics.median(r[3] for r in subset),
                    declining_share=statistics.mean(r[3] < 0 for r in subset),
                    qqq_mean=statistics.mean(r[4] for r in subset))
    return dict(all=summarize(dates[0], dates[-1]), early=summarize(dates[0], MID),
                late=summarize(MID, dates[-1]), sep_nov_2026=summarize(RECENT, dates[-1]),
                qqq_at_or_above_50=summarize(dates[0], dates[-1], True),
                qqq_below_50=summarize(dates[0], dates[-1], False))


def stop_width(prices, day, symbol):
    _, high, low, *_ = prices[symbol][day]
    return 1 - low/high


def by_stop_width(dates, prices, signals):
    """Use only the prior signal range, breaking ties by original strength and name."""
    return {d: sorted(signals[d], key=lambda order: (stop_width(prices, d, order[1]), order))
            for d in dates[:-1]}


def setup_summary(dates, prices, signals, breadth, narrow):
    """Planned range before next-day fills, ranking limits or portfolio constraints."""
    widths = [stop_width(prices, d, n) for d in dates[:-1]
              if strategy.qualified(breadth[d]) for _, n in signals[d]]
    result = dict(candidates=len(widths), median_stop=statistics.median(widths) if widths else None)
    # Public GFS case. Show the as-of plan separately from the following bar.
    day, symbol = "2026-05-19", "GFS"
    if symbol in prices and day in dates[:-1] and day in prices[symbol]:
        next_day = dates[dates.index(day)+1]
        _, high, low, *_ = prices[symbol][day]
        o, h, l, *_ = prices[symbol][next_day]
        names = [n for _, n in signals[day]]
        by_width = [n for _, n in narrow[day]]
        result["gfs"] = dict(signal_day=day, rebounds=breadth[day],
                             rank=names.index(symbol)+1 if symbol in names else None,
                             width_rank=by_width.index(symbol)+1 if symbol in by_width else None,
                             trigger=high, floor=low, next_day=next_day,
                             next_open=o, next_high=h, next_low=l)
    return result


def describe(dates, curve, trades):
    result = backtest.summarize(dates, curve)
    mid = curve[dates.index(MID)]
    result.update(closed=len(trades), first_five_cagr=(mid/curve[0])**.2-1,
                  last_five_cagr=(curve[-1]/mid)**.2-1,
                  sep_nov_2026=curve[-1]/curve[dates.index(RECENT)]-1)
    return result


def run(folder):
    study = Study()
    dates, prices, signals, breadth, qqq = backtest.prepare(folder, study.collect)
    for entries in study.long.values():
        for orders in entries.values():
            orders.sort()
    benchmark = {d: (o, h, l, c, adj) for d, o, h, l, c, _, adj in backtest.history(folder/"QQQ.csv")}
    above = above_ema50(benchmark)
    narrow = by_stop_width(dates, prices, signals)
    result = dict(start=dates[0], end=dates[-1], midpoint=MID, symbols=len(today.NAMES),
                  qqq=describe(dates, qqq, []),
                  setups=setup_summary(dates, prices, signals, breadth, narrow),
                  weak_bounce=bounce_summary(dates, study.weak, prices, benchmark, above))
    # Hold the original breadth gate fixed to isolate changes to individual setups.
    variants = {"combined": signals, **study.long, "combined_risk_003": signals,
                "narrow_first": narrow,
                "combined_qqq_50": {d: signals[d] if d in above else [] for d in dates[:-1]}}
    for name in ("combined", "narrow_first"):
        variants[name+"_without_gfs"] = {
            d: [order for order in variants[name][d] if order[1] != "GFS"] for d in dates[:-1]}
    for fee_bps in (10, 25):
        comparison = {}
        for name, orders in variants.items():
            risk = RISK if name == "combined_risk_003" else None
            account_returns = []
            curve, trades = backtest.replay(dates, prices, orders, breadth, fee_bps/10000,
                                             clustered=True, breakout=True, risk_budget=risk,
                                             account_returns=account_returns)
            stats = describe(dates, curve, trades)
            stats["worst_trade_on_account"] = min(account_returns, default=None)
            if risk is not None:
                # Tolerate 0.01 bp for rounding of the daily adjustment factors.
                stats["loss_beyond_plan"] = sum(r < -risk-1e-6 for r in account_returns)
            comparison[name] = stats
        result[f"cost_{fee_bps}_bps"] = comparison
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=backtest.CACHE)
    args = parser.parse_args()
    if not all((args.data / (s+".csv")).is_file() for s in ["QQQ", *today.NAMES]):
        parser.error("Run python tools/backtest.py --fetch or provide --data DIR")
    print(json.dumps(run(args.data), indent=2, allow_nan=False))
