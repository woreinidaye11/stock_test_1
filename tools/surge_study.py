"""Paired intraday long vs short outcomes after a 5% high. Never place orders."""
import argparse
from collections import defaultdict
from datetime import date
import json
from pathlib import Path
from statistics import mean, stdev

import market
import multiframe
import strategy
import strength
import surge
import surge_fetch


def sessions(raw, until):
    daily = defaultdict(dict)
    bars = multiframe.closed(raw,int(raw["meta"]["regularMarketTime"]))["bars"]
    for t,b in bars.items():
        day=str(market.day_of(t))
        if day<=until:
            daily[day][t]=b
    for day,bars in sorted(daily.items()):
        prior = strategy.previous(day)
        past = daily.get(prior,{}).get(market.session(date.fromisoformat(prior))[1]-300)
        if past and past[3]>0:
            yield day,past[3],bars


def signals(day, prev, bars):
    """First of each pattern per session segment, even if execution data is missing."""
    start, close=market.session(date.fromisoformat(day))
    seen=set()
    peak=0
    for t in range(start,close-900,300):
        b=bars.get(t)
        if not b:
            break
        peak=max(peak,b[1])
        if peak<prev*(1+surge.MOVE)-1e-8:
            continue
        bar=strength.inspect_bars(dict(close=prev,priorDrop=False),bars,day,t+300)
        sig=bar.get("surge")
        if not sig or not sig["entry"]:
            continue
        keys=[(sig["section"],sig["pattern"]),("all",sig["pattern"]),("all","touch")]
        if b[3]>=prev*(1+surge.MOVE)-1e-8:
            keys += [("all","chase"),(sig["section"],"chase")]
        if sig["pattern"]=="trend" and (bar.get("volume") or 0)>=1.2:
            keys.append(("all","volume"))
        # Two separate research controls, not automatic changes to the live patterns.
        if t>=start+900:
            before=strength.inspect_bars(dict(close=prev,priorDrop=False),bars,day,t)
            if before.get("surge") and bar.get("quarter") is not None:
                prior=bars[t-300]
                if prior[3]<=before["vwap"] and b[3]>max(bar["vwap"],prior[1]) and bar["quarter"]>0:
                    keys.append(("all","reclaim"))
                if prior[3]>=before["vwap"] and b[3]<min(bar["vwap"],prior[2]) and bar["quarter"]<0:
                    keys.append(("all","reject"))
        for key in keys:
            if key not in seen:
                seen.add(key)
                yield key,surge.matched(bars,sig["entry"],sig["exit"])


def stats(samples, cost=surge.COST):
    """An observation is a mark-to-mark return on notional, not the account return."""
    values=[(d,r) for d,r in samples if r is not None]
    result=dict(n=len(values),missing=len(samples)-len(values))
    if not values:
        return result
    by_day=defaultdict(list)
    for d,x in values:
        by_day[d].append(x)
    result["days"]=len(by_day)
    for name,sign in (("long",1),("short",-1)):
        net=[x*sign-cost for d,x in values]
        daily=[mean(v)*sign-cost for v in by_day.values()]
        half=1.96*stdev(daily)/len(daily)**.5 if len(daily)>1 else None
        result[name]=dict(win=round(100*sum(x>0 for x in net)/len(net),2),
                          stressWin=round(100*sum(x>.002 for x in net)/len(net),2),
                          avg=round(mean(net)*100,4),worst=round(min(net)*100,3),
                          stress=round(100*(mean(net)-.002),4),
                          daily=round(mean(daily)*100,4),half=round(half*100,4) if half is not None else None)
    return result


def intraday(folder, until):
    stocks=strength.read(folder/"sample.json",{})
    files=0
    groups=defaultdict(list)
    days=set()
    for k in sorted(stocks):
        if not market.SYMBOL.fullmatch(k):
            continue
        raw=strength.read(folder/(k+".json.gz"),None)
        if not raw or raw["meta"]["symbol"]!=k or raw["meta"]["instrumentType"]!="EQUITY":
            continue
        files+=1
        for day,prev,bars in sessions(raw,until):
            days.add(day)
            for (part,pattern),move in signals(day,prev,bars):
                groups[part+"."+pattern].append((day,move))
    if not days:
        raise ValueError("No completed 5-minute sessions")
    records={}
    for key,items in sorted(groups.items()):
        records[key]=dict(full=stats(items),early=stats([(d,r) for d,r in items if d<"2026-12-01"]),
                          later=stats([(d,r) for d,r in items if d>="2026-12-01"]))
    return dict(first=min(days),last=max(days),days=len(days),read=files,requested=len(stocks),records=records)


def next_session(archive, pool):
    """A separate test. Only the next session's open-to-close change, with no overnight profit."""
    import vwap_data
    db=vwap_data.connection()
    db.execute("CREATE TEMP TABLE stocks (symbol VARCHAR PRIMARY KEY)")
    db.executemany("INSERT INTO stocks VALUES (?)",[(s,) for s in pool])
    rows=db.execute("""
      WITH daily AS (SELECT k,d,o,h,l,c,first,last FROM read_parquet(?) JOIN stocks ON k=symbol),
      cal AS (SELECT d,lag(d) OVER (ORDER BY d) prior,lead(d) OVER (ORDER BY d) following
              FROM (SELECT DISTINCT d FROM daily)),
      ranked AS (SELECT *,lag(d) OVER w pd,lag(c) OVER w prev,lead(d) OVER w nd,
          lead(o) OVER w next_open,lead(c) OVER w next_close,lead(first) OVER w entry_min,
          lead(last) OVER w exit_min FROM daily WINDOW w AS (PARTITION BY k ORDER BY d))
      SELECT d::VARCHAR,k,prev,h,c,CASE WHEN nd=following AND entry_min=0 AND exit_min=389 AND
           next_open>0 AND next_close>0 THEN next_close/next_open-1 END
      FROM ranked JOIN cal USING(d)
      WHERE pd=prior AND prev>0 AND h>=1.05*prev AND first=0 AND last=389 AND c>0
        AND following IS NOT NULL ORDER BY d,k
    """,[(archive/"*.day.parquet").as_posix()]).fetchall()
    db.close()
    groups=defaultdict(list)
    for day,k,prev,high,close,r in rows:
        key="strong" if close>=1.05*prev and close>=.99*high else "fade" if close<=.98*high else "mixed"
        groups[key].append((day,r))
    return dict(first=rows[0][0],last=rows[-1][0],records={k:stats(x) for k,x in groups.items()})


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--folder",type=Path,default=surge_fetch.ROOT)
    parser.add_argument("--archive", type=Path, help="Optional historical daily parquet directory")
    parser.add_argument("--publish", type=Path, help="Optional dashboard summary, no price histories")
    parser.add_argument("--until", default="2026-12-29")
    args=parser.parse_args()
    result=intraday(args.folder,args.until)
    if args.archive:
        result["next"]=next_session(args.archive,strength.read(args.folder/"sample.json",{}))
    strength.save(args.folder/"result.json",result)
    if args.publish:
        if result["read"]!=result["requested"]:
            raise ValueError("Incomplete fixed sample")
        strength.save(args.publish,result)
    print(result["read"],result["requested"],result["days"],result["first"],result["last"])
    for name,rec in result["records"].items():
        print(name,rec["full"])
    if "next" in result:
        print("next session",json.dumps(result["next"]))
