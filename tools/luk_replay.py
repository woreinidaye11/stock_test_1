"""Replay the scanner's first-hour observations on the fixed surge basket, offline by default."""
import argparse
from collections import Counter, defaultdict
from datetime import date
import json
import math
from pathlib import Path
from statistics import mean
import time

import luk
import market
import multiframe
import strategy
import strength
import today

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT/".kantu-local"/"luk-lab"
SAMPLE = LAB.parent/"surge"
SPLIT = "2026-12-01"
FIRST = "2026-10-07"
LAST = "2026-12-30"
HORIZON = "2026-12-31"


def collect(names):
    LAB.mkdir(parents=True, exist_ok=True)
    for symbol, interval in [("QQQ", "5m"), *((s, "1d") for s in sorted(set(names)|{"QQQ"}))]:
        path = LAB/f"{symbol}-{interval}.json.gz"
        if path.exists() or not market.SYMBOL.fullmatch(symbol):
            continue
        try:
            strength.save(path, market.fetch(symbol, interval, "60d" if interval=="5m" else "1y"))
        except market.RateLimited:
            raise
        except market.FeedError:
            print("Unavailable", symbol)
        time.sleep(.5)


def path_return(signal, fill, bars, day, future, mode, *, detail=None, trim=.15):
    """Unlevered return on trade notional. Stops precede ambiguous targets.

    First day uses five-minute bars after entry. Later sessions use daily bars,
    so trades through both extremes on a day are scored against the trade.
    """
    end = market.session(date.fromisoformat(day))[1]
    if mode == "day":
        mark = luk.intraday(signal, fill, bars, end)
        return mark and mark["net"]
    price, sign = fill["paid"], signal["side"]
    stop = signal["stop"]
    risk = abs(price-stop)
    left, realized = 1., 0.
    targets = [price+sign*n*risk for n in (3, 5)] if mode in ("scale","partial") else []
    ema = signal["ema9"]
    take_open = False

    def finish(exit_price):
        if detail is not None:
            detail["exitDay"] = day if n == 0 else session[0]
        return (realized + left*sign*(exit_price-price))/price - luk.COST

    for n, session in enumerate([day, *future]):
        if n == 0:
            candles = (bars.get(t) for t in range(fill["time"], end, 300))
        elif not session or session[5] <= 0:
            return None
        else:
            candles = [session[1:6]]
        for bar in candles:
            if not bar:
                return None
            o, h, low, c, _ = bar
            if take_open or sign*(o-stop) <= 0:
                return finish(o)
            if (low <= stop if sign == 1 else h >= stop):
                return finish(stop)
            while targets and (h >= targets[0] if sign == 1 else low <= targets[0]):
                realized += trim*sign*(targets.pop(0)-price)
                left -= trim
        if n == (9 if sign == 1 else 1):
            return finish(c)
        ema += (c-ema)*.2
        take_open = sign*(c-ema) < 0
        if mode in ("scale","protect") and sign*(ema-price) >= 0:
            stop = price
    return None


def later(day, count=9):
    d = date.fromisoformat(day)
    for _ in range(count):
        d = today.after(d)
        yield str(d)


def summarize(records, field):
    rows = [(r["day"], r[field]) for r in records if r.get(field) is not None]
    results = [v for d, v in rows]
    out = dict(n=len(rows), dates=len({d for d, _ in rows}), absent=len(records)-len(rows))
    if rows:
        days = defaultdict(list)
        for d, v in rows:
            days[d].append(v)
        out.update(wins=sum(v > 0 for v in results), avg=round(mean(results), 7),
                   byDay=round(mean(mean(x) for x in days.values()), 7),
                   worst=round(min(results), 7), best=round(max(results), 7))
        wins = [v for v in results if v > 0]
        losses = [v for v in results if v < 0]
        if wins and losses:
            out.update(meanWin=round(mean(wins), 7), meanLoss=round(mean(losses), 7),
                       payoff=round(mean(wins)/-mean(losses), 3))
        if len(days) > 1:
            best = max(days, key=lambda d: sum(days[d]))
            out["withoutBestDate"] = round(mean(v for d, v in rows if d != best), 7)
    return out


def cash_sample(rows, budget, equity=10000):
    """Reset to equal available cash on every long. No simultaneous portfolio assumption."""
    outcomes = []
    for r in rows:
        if r["side"] != 1 or r.get("dayNet") is None:
            continue
        price = r["paid"]
        shares = math.floor(min(equity/(price*(1+luk.COST)), equity*budget/(price-r["stop"]+price*luk.COST)))
        if shares:
            outcomes.append(dict(day=r["day"], accountNet=r["dayNet"]*price*shares/equity))
    return dict(summarize(outcomes,"accountNet"), budget=budget, equity=equity)


def evaluate(rows):
    matched = [r for r in rows if r["state"]=="matched"]
    active = [r for r in matched if r["active"]]
    filtered = [r for r in active if r["priority"]]
    eligible = [r for r in matched if r["mature"]]
    # Paired comparison. Do not silently discard incomplete paths from counts.
    pair = [r for r in eligible if all(r.get(k) is not None for k in ("dayNet","hold","scale"))]
    return dict(observations=len(rows), states=dict(Counter(r["state"] for r in rows)),
                attempts=dict(Counter(r["status"] for r in matched)), mature=len(eligible),
                day=summarize(matched, "dayNet"),
                against=summarize([r for r in rows if r["state"]=="against"], "dayNet"),
                active=summarize(active, "dayNet"),
                activeLong=summarize([r for r in active if r["side"]==1], "dayNet"),
                activeShort=summarize([r for r in active if r["side"]==-1], "dayNet"),
                activeTrend=summarize(filtered, "dayNet"),
                trendLong=summarize([r for r in filtered if r["side"]==1], "dayNet"),
                trendShort=summarize([r for r in filtered if r["side"]==-1], "dayNet"),
                trendStress=summarize([dict(r, stress=r["dayNet"]-luk.COST) for r in filtered
                                       if r.get("dayNet") is not None], "stress"),
                cash=[cash_sample(active, risk) for risk in (.003, .005)],
                activeStress=summarize([dict(r, stress=r["dayNet"]-luk.COST) for r in active
                                        if r.get("dayNet") is not None], "stress"),
                paired={k:summarize(pair, k) for k in ("dayNet","hold","scale")},
                patterns={k:summarize([r for r in matched if r["pattern"]==k], "dayNet")
                          for k in luk.NAMES})


def observations():
    """Return the frozen observations for paired studies without touching the live ledger."""
    names = strength.read(SAMPLE/"sample.json", {})
    if not names:
        raise ValueError("Missing fixed sample. Run tools/surge_fetch.py first.")
    index = strength.read(LAB/"QQQ-5m.json.gz", {})
    prior = {b[0]:b[4] for b in luk.daily(strength.read(LAB/"QQQ-1d.json.gz", {}))}
    qbars = multiframe.closed(index, int(time.time()))["bars"]
    dates = sorted({str(market.day_of(t)) for t in qbars if qbars[t]})
    dates = [d for d in dates if FIRST <= d <= LAST]
    coverage = Counter()
    rows = []
    for symbol in sorted(names):
        raw = strength.read(SAMPLE/(symbol+".json.gz"), {})
        hist = strength.read(LAB/(symbol+"-1d.json.gz"), {})
        if not all(x.get("meta",{}).get("symbol")==symbol for x in (raw,hist)):
            continue
        history = luk.daily(hist)
        daily = {b[0]:b for b in history}
        bars = multiframe.closed(raw, int(time.time()))["bars"]
        coverage["stocks"] += 1
        for day in dates:
            ctx = luk.context(history, day)
            start, end = market.session(date.fromisoformat(day))
            s = luk.observe(ctx, day, bars, qbars, prior.get(strategy.previous(day)), end)
            coverage[s["state"]] += 1
            if "pattern" not in s:
                continue
            fill = luk.entry(s, bars, end)
            dates_after = list(later(day))
            r = dict(s, day=day, symbol=symbol, **fill, mature=dates_after[-1] <= HORIZON)
            if r["status"]=="filled" and s["state"] in ("matched", "against"):
                r["dayNet"] = path_return(s, fill, bars, day, [], "day")
                if r["mature"]:
                    future = [daily.get(d) for d in dates_after]
                    for mode in ("scale","hold"):
                        r[mode] = path_return(s, fill, bars, day, future, mode)
            rows.append(r)
    if not rows:
        raise ValueError("No overlapping data. Run with --fetch or check archive dates.")
    return rows, dict(first=dates[0], last=dates[-1], days=len(dates), requested=len(names),
                      split=SPLIT, cost=luk.COST, coverage=dict(coverage))


def replay():
    rows, sample = observations()
    return dict(sample, full=evaluate(rows),
                early=evaluate([r for r in rows if r["day"] < SPLIT]),
                late=evaluate([r for r in rows if r["day"] >= SPLIT]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--output", type=Path, default=LAB/"results.json")
    args = parser.parse_args()
    if args.fetch:
        collect(strength.read(SAMPLE/"sample.json", {}))
    result = replay()
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n", encoding="utf8")
    print(result["coverage"], result["full"]["day"], result["full"]["paired"])
