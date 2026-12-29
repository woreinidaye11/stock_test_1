"""Compare a fixed set of short-term rules on the same sessions. No network or order routing.

See docs/watching-study.md for the input formats and limits. Each row is an
independent, fully funded experiment on ONE ETF with the rest in cash.
"""
import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
import random
from statistics import mean

import breakout
import breakout_study
import confirm_study
import market

ROOT = breakout_study.FOLDER.with_name("watching")
FUNDS = ("SOXL", "LABU", "TQQQ", "TECL", "TNA")
RULES = ("early", "all_day", "delay", "hold5", "range15", "momentum30", "reclaim",
         "intraday", "take2", "half", "range_size")
SHARE = breakout.SHARE


def read_bars(folder, symbol, width):
    """Prices as traded. Never substitute the next low or close for a missing opening print."""
    if width == 1:
        with (folder/f"{symbol}.csv").open(newline="", encoding="utf-8-sig") as f:
            for day, minute, *prices in csv.reader(f):
                yield day, int(minute), *map(float, prices)
    elif width in (5, 60):
        interval = "5m" if width == 5 else "1h"
        for stamp, *prices in json.loads((folder/f"{symbol}-{interval}.json").read_bytes())["rows"]:
            day = market.day_of(stamp)
            start, end = market.session(day)
            if start <= stamp < end and (stamp-start) % (60*width) == 0:
                yield str(day), (stamp-start)//60, *prices
    else:
        raise ValueError("Expected one-minute, five-minute or hourly bars")


def sessions(source):
    """Yield one ordered regular session, excluding duplicates, malformed prints and the closing marker."""
    day, bars, duplicates = None, {}, set()
    for key, minute, o, h, low, c, volume in source:
        if day != key:
            if day is not None:
                if key < day:
                    raise ValueError("Input must be sorted by date")
                yield day, dict(sorted(bars.items()))
            day, bars, duplicates = key, {}, set()
            length = 210 if key in confirm_study.HALF or key in market.today.HALF else 390
        if not 0 <= minute < length or not all(map(market.positive, (o, h, low, c, volume))):
            continue
        if not low <= min(o, c) <= max(o, c) <= h:
            continue
        if minute in bars:
            duplicates.add(minute)
            del bars[minute]
        elif minute not in duplicates:
            bars[minute] = (minute, o, h, low, c, volume)
    if day is not None:
        yield day, dict(sorted(bars.items()))


def units(raw, adjusted):
    """Match raw historical prints with the split-adjusted scale of the daily file at the open."""
    ratio = raw/adjusted
    multiple = round(ratio) if ratio >= 1 else 1/round(1/ratio)
    return multiple if abs(ratio/multiple-1) < .03 else None


def evaluate(bars, width, previous, step, next_open, fee):
    trades = breakout.entries(bars, width, previous, step)
    result = {}
    for rule, (minute, paid) in trades.items():
        result[rule] = (next_open/paid-1-fee, SHARE)
    if "early" in trades and width != 60:
        minute, paid = trades["early"]
        net = result["early"][0]
        result["half"] = net, SHARE/2
        result["range_size"] = net, min(SHARE, .01*previous/(2*step))
        # An 8% net gain on a quarter allocation contributes 2% to the account.
        # No optimistic same-bar sequence. No assumed overnight target fill.
        limit = breakout.level(paid*(1+.02/SHARE+fee), 0)
        reached = breakout.reached([bars[k] for k in sorted(bars) if k > minute], limit)
        result["take2"] = ((reached[1] if reached else next_open)/paid-1-fee, SHARE)
        # A precommitted 11:25 ET exit. If the print is missing, wait for the next one.
        if minute < 115:
            sold = next((bars[k][1] for k in sorted(bars) if k >= 115), next_open)
            result["intraday"] = sold/paid-1-fee, SHARE
    return result


def windows(source, daily, calendar):
    """Require the actual previous two and next trading dates. No joining across missing months."""
    dates = {d: (a, b, e) for a, b, d, e in zip(calendar, calendar[1:], calendar[2:], calendar[3:])}
    prices = {r[0]: r for r in daily}
    for day, bars in sessions(source):
        if day not in dates or 0 not in bars:
            continue
        a, b, e = dates[day]
        if not all(d in prices for d in (a, b, day, e)):
            continue
        scale = units(bars[0][1], prices[day][1])
        if scale is None:
            continue
        _, _, high, low, close, _ = prices[b]
        step = breakout.distance(prices[a][4], high, low, close)
        # The exit is the next regular open in today's units, including cash distributions.
        exit_price = prices[e][1]*prices[e][5]/prices[day][5]*scale
        yield day, bars, close*scale, step*scale if step else None, exit_price


def replay(source, daily, calendar, fee, width):
    for day, bars, previous, step, exit_price in windows(source, daily, calendar):
        trades = evaluate(bars, width, previous, step, exit_price, fee) if step else {}
        yield day, trades


def delta_interval(days, rule):
    """Paired month-block resampling of incremental account bps per observed session."""
    months = defaultdict(list)
    def pnl(row, key):
        net, share = row.get(key, (0, 0))
        return net*share
    for day, row in days:
        months[day[:7]].append(10000*(pnl(row, rule)-pnl(row, "early")))
    blocks = [(sum(values), len(values)) for values in months.values()]
    if len(blocks) < 12 or rule == "early":
        return None
    rng, values = random.Random(20261229), []
    for _ in range(2000):
        picks = rng.choices(blocks, k=len(blocks))
        values.append(sum(x for x, n in picks)/sum(n for x, n in picks))
    values.sort()
    return [round(values[i], 3) for i in (49, 1949)]


def summary(days, rule, intervals=True, allocation=None):
    """Trade metrics refer to the fund. Account metrics include every observed flat day."""
    value = peak = 1.
    worst = 0.
    fund, account, sizes = [], [], []
    for _, row in days:
        if rule in row:
            net, share = row[rule]
            if allocation is not None:
                share = allocation
            fund.append(net)
            sizes.append(share)
        else:
            net = share = 0.
        account.append(net*share)
        value *= 1+account[-1]
        peak = max(peak, value)
        worst = min(worst, value/peak-1)
    pct = lambda x: round(x*100, 4)
    result = dict(days=len(days), trades=len(fund), won=pct(mean(v > 0 for v in fund)) if fund else None,
                  fundMean=pct(mean(fund)) if fund else None, fundWorst=pct(min(fund)) if fund else None,
                  share=pct(mean(sizes)) if sizes else None, accountMean=pct(mean(account)) if account else None,
                  accountTotal=pct(value-1), drawdown=pct(worst), worstDay=pct(min(account)) if account else None,
                  plus2=sum(v >= .02-1e-12 for v in account), minus2=sum(v <= -.02+1e-12 for v in account))
    if intervals:
        result["deltaBps95"] = delta_interval(days, rule)
    return result


def report(folder, history, extra_bps=0, dashboard=False):
    calendar = [r[0] for r in breakout_study.load(history, "SPY")]
    report = {}
    for symbol in breakout.FUNDS if dashboard else FUNDS:
        daily = breakout_study.load(history, symbol)
        for width, suffix in ((1, ".csv"), (5, "-5m.json"), (60, "-1h.json")):
            path = folder/(symbol+suffix)
            if not path.exists():
                continue
            fee = (.002 if symbol == "LABU" else .001)+extra_bps/10000
            days = list(replay(read_bars(folder, symbol, width), daily, calendar, fee, width))
            if not days:
                continue
            splits = {"recent" if width == 5 else "all": days}
            rules = RULES
            if width == 60:
                splits = {"springSummer": [r for r in days if "2026-04-01" <= r[0] < "2026-10-01"]}
                rules = ("early", "all_day")
            if width == 1 and symbol == "SOXL":
                splits.update(earlyYears=[r for r in days if r[0] < "2024-01-01"],
                              laterYears=[r for r in days if r[0] >= "2024-01-01"])
            for label, sample in splits.items():
                if sample:
                    if dashboard:
                        if label not in ("all", "recent"):
                            continue
                        fields = ("trades", "won", "fundMean", "accountMean", "worstDay", "drawdown", "plus2", "minus2")
                        settings = {}
                        for allocation in (.125, .25, .5):
                            values = {}
                            for rule in ("early", *breakout.TRIALS, "all_day", "intraday"):
                                result = summary(sample, rule, intervals=False, allocation=allocation)
                                values[rule] = {k: result[k] for k in fields}
                            settings[str(100*allocation)] = values
                        report[f"{symbol}.{label}"] = dict(first=sample[0][0], last=sample[-1][0], days=len(sample),
                                                            width=width, costs=fee, settings=settings)
                        continue
                    report[f"{symbol}.{label}"] = dict(first=sample[0][0], last=sample[-1][0], width=width,
                        costs=fee, rules={r: summary(sample, r, symbol == "SOXL") for r in rules})
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=ROOT)
    parser.add_argument("--history", type=Path, default=breakout_study.FOLDER)
    parser.add_argument("--extra-bps", type=float, default=0, help="additional round-trip costs in basis points")
    parser.add_argument("--dashboard", type=Path, help="write public aggregate comparison data to this JSON file")
    args = parser.parse_args()
    if not 0 <= args.extra_bps <= 1000:
        parser.error("Extra cost must be between 0 and 1,000 basis points")
    results = report(args.folder, args.history, args.extra_bps, bool(args.dashboard))
    if not results:
        parser.error("No matching inputs. See docs/watching-study.md")
    if args.dashboard:
        if len(results) != 4:
            parser.error("Both 1m and 5m data are required for both funds")
        args.dashboard.write_text(json.dumps(results, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    else:
        print(json.dumps(results, indent=2, allow_nan=False))
