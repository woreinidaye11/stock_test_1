"""Replay the single intraday observation. Only the daily archive and fixed pool can approximate old empty scans."""
import argparse
from collections import defaultdict
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
import statistics
import time

import bounce
import bounce_study
import daytrade
import market
import strategy
import today
import ways_study

LOCAL = Path(__file__).resolve().parents[1]/".kantu-local"
FOLDER = LOCAL/"daytrade"


def fetch(folder):
    folder.mkdir(parents=True, exist_ok=True)
    now = time.time()
    for symbol in market.DEFAULT:
        bars = []
        for bar in market.candles(market.fetch(symbol, "5m", "60d")):
            start, close = market.session(market.day_of(bar[0]))
            if start <= bar[0] < close <= now and (bar[0]-start) % daytrade.STEP == 0:
                bars.append(bar)
        if not bars:
            raise ValueError(f"No completed sessions for {symbol}")
        (folder/f"{symbol}.json").write_text(json.dumps(bars), encoding="ascii")
        time.sleep(.35)


def sessions(folder):
    result = defaultdict(lambda: defaultdict(list))
    for symbol in market.DEFAULT:
        for bar in json.loads((folder/f"{symbol}.json").read_bytes()):
            result[str(market.day_of(bar[0]))][symbol].append(bar)
    return dict(sorted(result.items()))


def eligibility(days, daily, pool, etfs):
    """Use only preceding closing bars for selection. Pool membership is held fixed, not point in time."""
    previous = {strategy.previous(day) for day in days}
    relevant = set(previous)
    for _ in range(strategy.WINDOW-1):
        relevant |= {strategy.previous(d) for d in relevant}
    names = json.loads(pool.read_bytes())["names"]
    events = defaultdict(set)
    missing = defaultdict(set)
    for symbol in names:
        path = daily/f"{symbol}.csv"
        bars = [b[:6] for b in ways_study.history(path)] if path.is_file() else []
        if not bars:
            for d in relevant:
                missing[d].add(symbol)
            continue
        studied = today.study(bars)
        at = {b[0]: i for i,b in enumerate(bars)}
        for d in relevant:
            if d not in at:
                if d >= bars[0][0]:
                    missing[d].add(symbol)
            elif at[d] >= 130 and strategy.rebound(studied, at[d]):
                events[d].add(symbol)
    dips = set()
    for symbol in bounce.PAIRS:
        bars = bounce_study.load(etfs, symbol, signal=True)
        if not previous <= set(bars):
            raise ValueError(f"Missing {symbol} closes, refresh the bounce study")
        dates = sorted(bars)
        for d, (action, _) in zip(dates, bounce.follow([bars[d][1] for d in dates])):
            if action != "wait":
                dips.add(d)
    result = {}
    for day in days:
        d = strategy.previous(day)
        window = [d]
        for _ in range(strategy.WINDOW-1):
            window.append(strategy.previous(window[-1]))
        if any(missing[x] for x in window):
            result[day] = "missing"
        elif events[d] and strategy.qualified(sum(len(events[x]) for x in window)):
            result[day] = "primary"
        elif d in dips:
            result[day] = "dip"
        else:
            result[day] = "empty"
    return result


def watch_sessions(local, now):
    """Read only completed regular sessions for the current watchlist. Never use samples or change the archive."""
    path = local/"watchlist.json"
    names = json.loads(path.read_bytes()) if path.exists() else market.DEFAULT
    names = market.symbols(names, max(1,len(names)))
    if "QQQ" not in names:
        raise ValueError("The intraday study requires QQQ in the current watchlist")
    history = defaultdict(lambda: defaultdict(list))
    uri = (local/"watch-bars.sqlite3").resolve().as_uri()+"?mode=ro"
    with closing(sqlite3.connect(uri,uri=True)) as conn:
        conn.execute("BEGIN")
        for name in names:
            for d,t,o,h,l,c,v in conn.execute("""SELECT day,stamp,o,h,l,c,v FROM bars
                    WHERE symbol=? AND frame='5m' AND phase='regular' AND kind!='sample'
                    ORDER BY stamp""",(name,)):
                history[d][name].append((t-daytrade.STEP,o,h,l,c,v or 0))
    days = [d for d in sorted(history) if market.session(date.fromisoformat(d))[1] <= now][-60:]
    if not days:
        raise ValueError("No completed sessions in the watchlist archive")
    return names, {d:history[d] for d in days}


def replay(day, bars, mode="either", names=None):
    start = market.session(date.fromisoformat(day))[0]
    first, last = daytrade.hours(day)
    incomplete = False
    for end in range(first, last+1, daytrade.STEP):
        sample = {n: [b for b in series if b[0] < end] for n, series in bars.items()}
        if any(not daytrade.usable(sample.get(n, []), start, end) for n in (names or market.DEFAULT)):
            incomplete = True
        signal = daytrade.pick(day, end, sample, mode=mode)
        if signal:
            data = bars[signal["symbol"]]
            result = daytrade.follow(signal, data, signal["exitBy"])
            stress = daytrade.follow(signal, data, signal["exitBy"], fee=.001)
            return dict(signal, **result, partial=incomplete, higher_cost=stress.get("net"))
    return dict(day=day, state="none", partial=incomplete)


def stats(rows):
    done = [r for r in rows if "net" in r]
    returns = [r["net"] for r in done]
    result = dict(days=len(rows), incomplete=sum(r["partial"] for r in rows), setups=sum(r["state"] != "none" for r in rows),
                  expired=sum(r["state"] in ("expired", "invalid") for r in rows),
                  missing_exit=sum(r["state"] == "missing" for r in rows), trades=len(done))
    if done:
        result.update(winners=sum(x > 0 for x in returns), mean=round(statistics.mean(returns), 6),
                      worst=min(returns), best=max(returns),
                      high_cost_mean=round(statistics.mean(r["higher_cost"] for r in done), 6))
    return result


def run(folder, daily=None, pool=LOCAL/"names.json", etfs=bounce_study.FOLDER, mode="either", watch=False):
    names, history = watch_sessions(LOCAL,time.time()) if watch else (market.DEFAULT,sessions(folder))
    selection = eligibility(history, daily, pool, etfs) if daily else {}
    rows = [dict(replay(d, bars, mode, names), gate=selection.get(d)) for d,bars in history.items()]
    coverage = {name:sum(name in bars for bars in history.values()) for name in names}
    result = dict(first=min(history), last=max(history), mode=mode, sessions_by_symbol=coverage, unconditional=stats(rows), rows=rows)
    if daily:
        empty = [r for r in rows if r["gate"] == "empty"]
        result.update(pool_size=len(json.loads(pool.read_bytes())["names"]),
                      not_evaluable=sum(x=="missing" for x in selection.values()), empty=stats(empty),
                      empty_complete=stats([r for r in empty if not r["partial"]]))
    return result


def save_summary(result, local=LOCAL):
    """Only a dated, aggregate comparison is needed by the dashboard."""
    summary = {k:result[k] for k in ("first","last","sessions_by_symbol","empty","empty_complete")}
    path = local/"watch-study.json"
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(summary,allow_nan=False),encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=FOLDER)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--fetch", action="store_true", help="refresh the 60-day Yahoo Finance 5-minute sample")
    source.add_argument("--watch", action="store_true", help="use the local watchlist and archived regular 5-minute bars")
    parser.add_argument("--save-summary", action="store_true", help="save a dated watchlist comparison for the dashboard")
    parser.add_argument("--mode", choices=("either", "breakout", "pullback"), default="either")
    parser.add_argument("--daily", type=Path, help="CSV snapshot matching --pool for the approximate empty-day subset")
    parser.add_argument("--pool", type=Path, default=LOCAL/"names.json")
    parser.add_argument("--etfs", type=Path, default=bounce_study.FOLDER)
    args = parser.parse_args()
    if args.save_summary and not (args.watch and args.daily and args.mode=="either"):
        parser.error("--save-summary requires --watch, --daily and the combined rule")
    if args.fetch:
        fetch(args.folder)
    result = run(args.folder, args.daily, args.pool, args.etfs, args.mode, args.watch)
    if args.save_summary:
        save_summary(result)
    print(json.dumps(result, allow_nan=False, indent=2))
