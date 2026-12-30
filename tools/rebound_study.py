"""Reproduce the fixed-basket washout count and three same-day entry comparisons, without sending orders."""
import argparse
import json
from pathlib import Path
from statistics import mean, median
import time

import market
import multiframe as mt
import mu_short_study
import parallel
import parallel_replay
import rebound as rb
import setups
import watching_study

CACHE = Path(__file__).resolve().parents[1]/".kantu-local"/"rebound"
END = "2026-12-29"  # Include this close as input. No future prices from the case being discussed.
CHIPS = setups.THEMES["半导体"].split()
MEMORY = setups.THEMES["存储"].split()
EQUIPMENT = setups.THEMES["芯片设备"].split()
ALL = sorted(set(CHIPS+MEMORY+EQUIPMENT))
MODES = ("touch","market","limit")


def load(fetch=False):
    result = {}
    for s in [*ALL,"SOXL","QQQ"]:
        path = CACHE/(s+".json")
        if fetch and not path.is_file():
            CACHE.mkdir(exist_ok=True,parents=True)
            path.write_text(json.dumps(market.fetch(s,"1d","10y")),encoding="utf8")
            time.sleep(.4)
        raw = json.loads(path.read_bytes())
        if raw["meta"]["symbol"]!=s:
            raise ValueError("Mismatched history")
        result[s] = {str(market.day_of(b[0])):b for b in market.candles(raw)
                     if str(market.day_of(b[0]))<=END and b[5]>0}
    return result


def breadth(history, group):
    dates = sorted(history["QQQ"])
    cases = [(d,t) for p,d,t in zip(dates,dates[1:],dates[2:])
             if d>="2018-01-01" and all(d in history[s] and p in history[s] and
             history[s][d][4]<history[s][p][4] for s in group)]
    result = {}
    for s in ("MU","SOXL"):
        rows = [(history[s][d][4],*history[s][t][1:5]) for d,t in cases if d in history[s] and t in history[s]]
        if rows:
            result[s] = dict(n=len(rows),up=sum(c>p for p,o,h,l,c in rows),
                fromOpen=sum(c>o for p,o,h,l,c in rows),above=sum(h/o>=1.01 for p,o,h,l,c in rows),
                below=sum(l/o<=.99 for p,o,h,l,c in rows),
                both=sum(h/o>=1.01 and l/o<=.99 for p,o,h,l,c in rows),
                avg=round(mean(c/o-1 for p,o,h,l,c in rows),6),
                median=round(median(c/o-1 for p,o,h,l,c in rows),6))
    return cases,result


def archive(symbol):
    if symbol=="MU":
        folder = mu_short_study.CACHE
        for day,quotes in mu_short_study.tape(folder,mu_short_study.history(folder)):
            yield day,quotes[symbol]["bars"],1
        return
    used = set()
    source = watching_study.read_bars(watching_study.ROOT,symbol,1)
    for day,minutes in watching_study.sessions(source):
        start,_ = parallel.session(day)
        if 0 not in minutes:
            continue
        buckets = {}
        for m,o,h,l,c,v in minutes.values():
            at = start+(m//5)*300
            prev = buckets.get(at)
            buckets[at] = (prev[0],max(prev[1],h),min(prev[2],l),c,prev[4]+v) if prev else (o,h,l,c,v)
        used.add(day)
        yield day,buckets,None
    raw = parallel_replay.source(parallel_replay.CACHE,symbol,"5m",False)
    days = {}
    for t,b in mt.closed(raw,int(time.time()))["bars"].items():
        d = str(market.day_of(t))
        if d not in used:
            days.setdefault(d,{})[t]=b
    for day,quotes in days.items():
        yield day,quotes,1


def outcomes(history,symbol):
    # Same completeness condition for all methods, irrespective of when an exit occurs.
    cal = sorted(history["QQQ"])
    indices = {d:i for i,d in enumerate(cal)}
    daily = history[symbol]
    rows, dynamic = {},{}
    for day,bars,scale in archive(symbol):
        start,_ = parallel.session(day)
        i = indices.get(day,0)
        if i<4 or day<"2018-01-01" or day>=END or not all(k in daily for k in cal[i-4:i+1]):
            continue
        if not all(bars.get(t) for t in range(start,start+200*60,300)):
            continue
        # Normalize prior daily references to the archive's trading units using only the opening print.
        scale = scale or watching_study.units(bars[start][0],daily[day][1])
        if not scale:
            continue
        end = start+200*60
        extra = rb.intraday(bars,start,end)
        if extra["state"]=="confirm":
            dynamic[day] = {mode:rb.follow(extra,bars,extra,end,mode) for mode in ("market","limit")}
        levels = rb.levels([(d,*(p*scale for p in daily[d][1:5])) for d in cal[i-4:i]])
        if not levels:
            continue
        first = rb.signal(levels,bars,start,end)
        sample = {}
        for mode in MODES:
            trigger = dict(active=start) if mode=="touch" else first
            sample[mode] = rb.follow(levels,bars,trigger,end,mode)
        rows[day]=sample
    return rows,dynamic


def report(rows):
    summary = {}
    for mode in next(iter(rows.values()),{}):
        chosen = [row[mode] for row in rows.values() if "net" in row[mode]]
        nets = [r["net"] for r in chosen]
        summary[mode] = dict(n=len(nets),wins=sum(v>0 for v in nets),stops=sum(r["state"]=="stopped" for r in chosen),
            avg=round(mean(nets),6) if nets else None,median=round(median(nets),6) if nets else None,
            worst=round(min(nets),6) if nets else None,perSetup=round(sum(nets)/len(rows),6) if rows else None)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch",action="store_true")
    parser.add_argument("--daily-only",action="store_true")
    args = parser.parse_args()
    history = load(args.fetch)
    for group in [CHIPS,ALL]:
        cases,stats = breadth(history,group)
        print("Basket",len(group),cases[:1],cases[-1:],json.dumps(stats))
    if not args.daily_only:
        for symbol in ("MU","SOXL"):
            rows, dynamic = outcomes(history,symbol)
            if rows:
                print(symbol,len(rows),min(rows),max(rows),json.dumps(report(rows)))
                recent = {d:x for d,x in rows.items() if d>="2025"}
                print("2025+",len(recent),json.dumps(report(recent)))
            if dynamic:
                print(symbol,"intraday",len(dynamic),min(dynamic),max(dynamic),json.dumps(report(dynamic)))


if __name__=="__main__":
    main()
