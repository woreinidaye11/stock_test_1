"""Offline study of MU shorts rejected only by v42's daily trend filter. No live signals."""
from collections import defaultdict
import argparse
import json
import math
from pathlib import Path
from statistics import mean, median
import time

import market
import multiframe as mt
import parallel
import parallel_replay as replay
import vwap_data

CACHE = replay.CACHE.parent/"mu75"
SYMBOLS = ("MU","SOXX","QQQ")
CUTOFF = "2026-12-28"  # Last possible exit. Never use the signal day's future outcomes.
COST = .002


def download(folder):
    """Optional. Only request the three tickers from public files, keep everything local."""
    folder.mkdir(parents=True,exist_ok=True)
    for s in SYMBOLS:
        daily = folder/f"{s}-1d.json"
        if not daily.exists():
            daily.write_text(json.dumps(market.fetch(s,"1d","5y")),encoding="utf8")
        replay.CACHE.mkdir(parents=True,exist_ok=True)
        replay.source(replay.CACHE,s,"5m",True)
    db = vwap_data.connection()
    db.execute("LOAD httpfs; SET http_retries=1; SET http_timeout=20")
    for i in range(4,27):  # 2024-05 through 2026-03, the available historical archive
        month = f"{2024+i//12}-{1+i%12:02}"
        target = folder/f"{month}.parquet"
        if target.exists():
            continue
        temp = target.with_suffix(".partial")
        db.execute("""COPY (SELECT ticker,epoch(timestamp)::BIGINT AS t,open o,high h,low l,close c,volume v
                         FROM read_parquet(?) WHERE ticker IN ('MU','SOXX','QQQ') AND volume>0 ORDER BY ticker,t)
                         TO '{}' (FORMAT parquet)""".format(temp.as_posix().replace("'","''")),
                   [vwap_data.PUBLIC.format(month)])
        temp.replace(target)
        time.sleep(2)
    db.close()


def history(folder):
    return {s:{str(market.day_of(b[0])):b for b in market.candles(json.loads((folder/f"{s}-1d.json").read_bytes()))
               if str(market.day_of(b[0]))<=CUTOFF} for s in SYMBOLS}


def normalize(s, first, opening):
    """Split scale from the two opening prints alone, never from a future close."""
    factors = [1,3,9] if s=="SOXX" else [1]
    return next((k for k in factors if abs(first/(opening*k)-1)<.02),None)


def tape(folder, daily):
    """Public minute archive aggregated into 5-minute candles, then recent cached Yahoo bars."""
    output = defaultdict(dict)
    files = sorted(folder.glob("????-??.parquet"))
    if files:
        db = vwap_data.connection()
        rows = db.execute("""
            SELECT ticker,t-t%300 AS stamp,arg_min(o,t),max(h),min(l),arg_max(c,t),sum(v),
                   count(*)=count(distinct t) AND bool_and(l<=least(o,c) AND h>=greatest(o,c) AND l>0)
            FROM read_parquet(?) WHERE v>0 AND t%60=0
            GROUP BY ticker,stamp ORDER BY ticker,stamp""",[[str(p) for p in files]]).fetchall()
        db.close()
        for s,t,o,h,lo,c,v,ok in rows:
            d = market.day_of(t)
            start,close = market.session(d)
            if ok and start<=t<close and str(d) in daily[s]:
                output[str(d)].setdefault(s,{})[t] = (o,h,lo,c,v)
    archive = set(output)
    recent = {s:mt.closed(replay.source(replay.CACHE,s,"5m",False),int(time.time())) for s in SYMBOLS}
    for s,q in recent.items():
        for t,b in q["bars"].items():
            d = str(market.day_of(t))
            if b and d in daily[s] and d not in archive:
                output[d].setdefault(s,{})[t] = b
    for d,by_symbol in sorted(output.items()):
        start,_ = parallel.session(d)
        if not all(by_symbol.get(s,{}).get(start) for s in SYMBOLS):
            continue
        quotes = {}
        for s in SYMBOLS:
            bars = by_symbol[s]
            # Only the archive has pre-split SOXX quotes. Recent Yahoo data uses matching units.
            factor = normalize(s,bars[start][0],daily[s][d][1]) if d in archive else 1
            series = mt.trend(daily[s].values(),d)
            if not factor or not series.get("bias"):
                break
            if factor!=1:
                bars = {t:(o/factor,h/factor,l/factor,c/factor,v) for t,(o,h,l,c,v) in bars.items()}
            quotes[s] = dict(daily=series,bars=bars)
        if len(quotes)==3:
            yield d,quotes


def snapshot(row):
    """Match every intraday requirement, including the sign of the finished 15-minute bar."""
    entry = row.get("short",{})
    if entry.get("score")!=75 or entry["status"]!="held" or entry["why"]!=["日线方向不符"]:
        return None
    daily = row["daily"]
    return "same" if daily["prev"] < daily["slow"] < daily["fast"] else daily["bias"]


def limit_order(end,level):
    target = math.ceil(level*100-1e-7)/100
    return dict(side="short",state="waiting",limit=target,active=end+300,expires=end+1200)


def observe(bars, row, close, exit_price):
    end = row["end"]
    active = end+300
    order = limit_order(end,row["short"]["level"])
    state = parallel.fill(order,bars,close)
    if state=="gap" or not bars.get(active) or not bars.get(close-300):
        return None
    def pay(t,price):
        sales = {"day":bars[close-300][0],"overnight":exit_price}
        for minutes in (15,30,60):
            at = t+60*minutes
            if at<=close-300 and bars.get(at):
                sales[str(minutes)] = bars[at][0]
        return {k:1-v/price-COST for k,v in sales.items()}
    return {"instant":pay(end,bars[end][0]) if bars.get(end) else {},
            "market":pay(active,bars[active][0]),
            "limit":pay(order["filled"],order["paid"]) if state=="filled" else {}}


def collect(folder):
    daily = history(folder)
    calendar = sorted(daily["QQQ"])
    following = dict(zip(calendar,calendar[1:]))
    days,events = [],[]
    for d,quotes in tape(folder,daily):
        if d not in following or following[d] not in daily["MU"]:
            continue
        days.append(d)
        start,close = parallel.session(d)
        for end in range(start+1800,close-1499,300):
            row = mt.study("MU",quotes["MU"],end,mt.relative(quotes,end))
            kind = snapshot(row)
            if kind:
                returns = observe(quotes["MU"]["bars"],row,close,daily["MU"][following[d]][1])
                events.append(dict(day=d,minute=(end-start)//60,kind=kind,ratio=row["ratio"],
                                   lead=row["lead"],price=row["price"],vwap=row["vwap"],returns=returns))
    return days,events

def first_per_day(events):
    first = {}
    for e in events:
        first.setdefault(e["day"],e)
    return [e for e in first.values() if e["returns"] is not None]


def stats(events):
    obs = first_per_day(events)
    result = dict(bars=len(events),days=len(obs))
    for mode in ("instant","market","limit"):
        for exit_name in ("15","30","60","day","overnight"):
            returns = [e["returns"][mode][exit_name] for e in obs if exit_name in e["returns"][mode]]
            if not returns:
                continue
            result[mode+"_"+exit_name] = dict(n=len(returns),wins=sum(r>0 for r in returns),
                pct=round(100*mean(r>0 for r in returns),2),net=round(100*mean(returns),4),
                median=round(100*median(returns),4),worst=round(100*min(returns),4),
                best=round(100*max(returns),4),
                per=round(100*sum(returns)/len(obs),4) if exit_name in ("day","overnight") and mode!="instant" else None)
    return result


def summarize(days,events):
    selected = [e for e in events if e["kind"]=="same"]
    recent = [e for e in events if e["day"]>="2026-10-05"]
    return dict(first=days[0],last=days[-1],days=len(days),months=sorted({d[:7] for d in days}),
                all=stats(events),recent=stats(recent),mixed=stats([e for e in events if e["kind"]!="up"]),
                same=stats(selected),sameRecent=stats([e for e in recent if e["kind"]=="same"]),
                higherVolume=stats([e for e in selected if e["ratio"]>=2]),
                sameSector=stats([e for e in selected if e["lead"]<=-1]),
                midday=stats([e for e in selected if 120<=e["minute"]<=180]),
                sameTime=stats([e for e in selected if e["minute"]==145]))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder",type=Path,default=CACHE)
    parser.add_argument("--fetch",action="store_true")
    args=parser.parse_args()
    if args.fetch:
        download(args.folder)
    days,events = collect(args.folder)
    report = summarize(days,events)
    (args.folder/"stats.json").write_text(json.dumps(report,indent=2,allow_nan=False),encoding="utf8")
    (args.folder/"events.json").write_text(json.dumps(events,allow_nan=False),encoding="utf8")
    for name,result in report.items():
        if isinstance(result,dict):
            print(name,result["bars"],result["days"],result.get("market_day"),result.get("limit_day"))
