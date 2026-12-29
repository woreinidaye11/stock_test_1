"""Audit v41 breakout entries and compare cyber longs/shorts on identical dates. Offline only."""
import argparse
from collections import defaultdict
import csv
from datetime import date
import json
from pathlib import Path
from statistics import mean, median
import time

import breakout
import closing_volume
import market
import today
import vwap_study
import watching_study

CACHE = Path(__file__).resolve().parents[1]/".kantu-local/entry-review"
CYBER = ("CRWD","PANW","ZS","FTNT","S","VRNS","OKTA","QLYS")
FUNDS = ("CIBR","HACK","BUG")
DAY = "2026-12-29"   # Incomplete. No returns from this session in the study.
COST = .002


def fetch(folder):
    folder.mkdir(exist_ok=True,parents=True)
    for period,interval,tag in (("10y","1d","1d"),("60d","5m","5m"),("2y","60m","2y")):
        for symbol in ("QQQ",*CYBER,*FUNDS,"LABU","ANT"):
            if tag=="2y" and symbol in ("LABU","ANT"):
                continue
            path = folder/f"{symbol}-{tag}.json"
            if not path.exists():
                data = market.fetch(symbol,interval,period)
                path.write_text(json.dumps(data),encoding="utf-8")
                time.sleep(.25)


def load(folder,symbol,tag):
    raw = json.loads((folder/f"{symbol}-{tag}.json").read_bytes())
    if raw["meta"]["symbol"]!=symbol:
        raise ValueError(symbol)
    return raw


def daily(folder,symbol):
    data = load(folder,symbol,"1d")
    rows = {}
    adj = data["indicators"]["adjclose"][0]["adjclose"]
    factors = dict(zip(data["timestamp"],adj))
    for t,o,h,low,c,v in market.candles(data):
        d = str(market.day_of(t))
        if d>=DAY or not v or not factors.get(t):
            continue
        rows[d] = (o,h,low,c,v,factors[t]/c)
    return rows


def intraday(folder,symbol,tag="5m"):
    days = defaultdict(dict)
    step = 5 if tag=="5m" else 60
    for t,o,h,low,c,v in market.candles(load(folder,symbol,tag)):
        d = market.day_of(t)
        start = market.session(d)[0]
        minute,remainder = divmod(t-start,60)
        if (remainder or minute%step or not 0<=minute<390 or str(d) in vwap_study.HALF
                or str(d)>DAY or not v or not low<=min(o,c)<=max(o,c)<=h):
            continue
        bars = days[str(d)]
        bars[minute] = None if minute in bars else (o,h,low,c,v)
    return days


def labu_history(folder,archive):
    """Collapse available trades to five minutes before analysis. Keep only one source per date."""
    sources = []
    csv_path = folder.parent/"watching/LABU.csv"
    if csv_path.exists():
        with csv_path.open(encoding="utf-8-sig") as f:
            sources.append([(d,int(m),*map(float,bar)) for d,m,*bar in csv.reader(f)])
    if archive:
        import duckdb
        for sub in ("watch/soxl","watch/other","v37/labu"):
            if not any((archive/sub).glob("*.parquet")):
                continue
            sources.append(duckdb.execute("""SELECT q::DATE::VARCHAR, hour(q)*60+minute(q)-570,
                o,h,l,c,v FROM read_parquet(?) WHERE k='LABU' ORDER BY q""",
                [(archive/sub/"*.parquet").as_posix()]).fetchall())
    out = {}
    for source in sources:
        byday = defaultdict(dict)
        for d,m,o,h,low,c,v in source:
            if d in out or d in vwap_study.HALF or not 0<=m<390 or not v or not low<=min(o,c)<=max(o,c)<=h:
                continue
            at = m//5*5
            b = byday[d].get(at)
            byday[d][at] = (o,h,low,c,v) if not b else (b[0],max(b[1],h),min(b[2],low),c,b[4]+v)
        out.update(byday)
    return out


def confirmed(bars,end,target):
    """At end, read only closed candles. The last finished quarter-hour may end before end."""
    if end<15 or end%5 or not all(bars.get(i) for i in range(0,end,5)):
        return False
    q = end//15*15
    last = bars[end-5]
    v = sum(bars[i][4] for i in range(0,end,5))
    if not v:
        return False
    avg = sum(sum(bars[i][1:4])*bars[i][4] for i in range(0,end,5))/(3*v)
    return (bars[q-5][3]>bars[q-15][0] and last[3]>max(last[0],avg,target))


def limit(bars,start,target,life=15):
    """Buy only when there is a one-cent trade-through. Do not chase a gap up."""
    for m in range(start,start+life,5):
        b = bars.get(m)
        if not b:
            return None
        if b[2]<=target-.01+1e-8:
            return (m,min(target,b[0]))
    return None


def alternatives(bars,hit,target,trend):
    """Matched opportunities. One trigger attempt, with a separate retry sensitivity check."""
    result = {"stop":(hit,max(target,bars[hit][0])), "pullback":limit(bars,hit+5,target,10)}
    end = max(15,hit+5)
    if confirmed(bars,end,target):
        result["confirmMarket"] = (end+5,bars[end+5][0]) if bars.get(end+5) else None
        result["confirm"] = limit(bars,end+5,target)
        if trend:
            result["daily"] = result["confirm"]
            result["dailyMarket"] = result["confirmMarket"]
    if trend:
        retry = next((t for t in range(end,121,5) if confirmed(bars,t,target)),None)
        if retry:
            result["retry"] = limit(bars,retry+5,target)
    return result


def summary(values):
    return dict(n=len(values),win=round(100*mean(v>0 for v in values),2),
                avg=round(100*mean(values),4),median=round(100*median(values),4),
                worst=round(100*min(values),4)) if values else dict(n=0)


def compare_entries(series,prices,calendar):
    fast,slow = [today.line([p[3] for p in prices.values()],n) for n in (10,21)]
    index = {d:i for i,d in enumerate(prices)}
    results = defaultdict(list)
    for i,d in enumerate(calendar):
        if i<2 or i+1==len(calendar) or d not in series or d not in index or index[d]<21:
            continue
        bars = series[d]
        if not all(bars.get(m) for m in range(0,140,5)) or not bars.get(385):
            continue
        before,prior,now,after = [prices.get(x) for x in calendar[i-2:i+2]]
        if not all((before,prior,now,after)) or prior[3]>=before[3]:
            continue
        scale = watching_study.units(bars[0][0],now[0])
        if not scale or abs(bars[385][3]/(now[3]*scale)-1)>.005:
            continue
        target = breakout.level(round(bars[0][0],4),round((prior[1]-prior[2])*scale/2,4))
        hit = next((m for m in range(0,120,5) if bars[m][1]>=target),None)
        if hit is None:
            continue
        j = index[d]-1
        chosen = alternatives(bars,hit,target,prior[3]>slow[j] and fast[j]>slow[j])
        for exit_name,price in (("1555",bars[385][0]),("next",after[0]*scale*after[5]/now[5])):
            for group in ("all","early" if d<"2024" else "late"):
                results[group,exit_name].append((d,{k:price/fill[1]-1-COST for k,fill in chosen.items() if fill}))
    out = {}
    for (group,exit_name),obs in results.items():
        for rule in ("stop","pullback","confirmMarket","confirm","dailyMarket","daily","retry"):
            taken = [x[rule] for _,x in obs if rule in x]
            paired = [(d,item.get(rule,0)-item["stop"]) for d,item in obs]
            out[f"{group}/{exit_name}/{rule}"] = dict(summary(taken),opportunities=len(obs),
                 first=obs[0][0],last=obs[-1][0],months=len({d[:7] for d,_ in obs}),
                 perOriginal=round(100*sum(taken)/len(obs),4),change95=closing_volume.block_interval(paired))
    return out


def pair(moves,cost=COST):
    """Gross moves on identical dates. Short is a direct short, not a long inverse fund."""
    return {label:summary([side*m-cost for m in moves]) for label,side in (("long",1),("short",-1))}


def cyber_limit(bars,trend):
    """At 11:00, fix a pullback level halfway through the last completed quarter-hour."""
    if not trend or not all(bars.get(t) for t in range(0,90,5)):
        return None
    group = [bars[t] for t in (75,80,85)]
    level = int(100*(max(b[1] for b in group)+min(b[2] for b in group))/2)/100
    if not confirmed(bars,90,level):
        return None
    return level


def cyber(folder):
    symbols = ("QQQ",*FUNDS,*CYBER)
    prices = {k:daily(folder,k) for k in symbols}
    days = sorted(prices["QQQ"])
    groups = defaultdict(list)
    pullbacks = defaultdict(list)
    current = {}
    trends = {}
    for k in symbols:
        closes = [r[3] for r in prices[k].values()]
        trends[k] = {d:min(c,f)>s for d,c,f,s in zip(prices[k],closes,today.line(closes,10),today.line(closes,21))}
    for tag,check,entry,last in (("2y",60,120,360),("5m",90,95,385)):
        quotes = {k:intraday(folder,k,tag) for k in symbols}
        step = 60 if tag=="2y" else 5
        for prior,d in zip(days,days[1:]+[DAY]):
            changes,moves = {},{}
            for k in symbols:
                prev = prices[k].get(prior)
                grid = quotes[k].get(d,{})
                mark = grid.get(check-step)
                if not prev or not mark:
                    continue
                changes[k] = mark[3]/prev[3]-1
                if d!=DAY and grid.get(entry) and grid.get(last):
                    moves[k] = grid[last][3 if tag=="2y" else 0]/grid[entry][0]-1
            if d==DAY:
                current[tag] = {k:round(100*v,2) for k,v in changes.items()}
                continue
            if not {"CIBR","QQQ"}<=changes.keys():
                continue
            rise = changes["CIBR"]
            lead = rise-changes["QQQ"]
            members = [k for k in CYBER if k in changes]
            if tag=="5m" and rise>=.01 and lead>=.01:
                for k in ("CIBR",*members):
                    grid = quotes[k][d]
                    if not grid.get(last) or not all(grid.get(i) for i in range(0,125,5)):
                        continue
                    level = cyber_limit(grid,trends[k].get(prior))
                    fill = limit(grid,95,level,30) if level else None
                    pullbacks[k].append((d,level is not None,grid[last][0]/fill[1]-1-COST if fill else None))
            for group,eligible in (("all",True),("strong",rise>=.01 and lead>=.01),
                                   ("broad",rise>=.01 and lead>=.01 and len(members)>=6
                                    and all(changes[k]>0 for k in members))):
                if not eligible:
                    continue
                key = tag+"/"+group
                for k,v in moves.items():
                    groups[key+"/"+k].append((d,v))
                if len(members)>=6 and all(k in moves for k in members):
                    groups[key+"/basket"].append((d,mean(moves[k] for k in members)))
    # The long daily study starts only AFTER a completed strong session.
    for i,d in enumerate(days):
        if not i or i+1==len(days):
            continue
        p = days[i-1]
        q,c = prices["QQQ"],prices["CIBR"]
        if d not in c or p not in c:
            continue
        move = c[d][3]/c[p][3]-1
        if move<.01 or move-(q[d][3]/q[p][3]-1)<.01:
            continue
        for hold in (1,5):
            if i+hold>=len(days):
                continue
            day1,exit_day = days[i+1],days[i+hold]
            for k in FUNDS:
                a,b = prices[k].get(day1),prices[k].get(exit_day)
                if a and b:
                    groups[f"daily/{hold}/{k}"].append((d,b[3]*b[5]/(a[0]*a[5])-1))
    out = {}
    for key,obs in sorted(groups.items()):
        moves = [r for _,r in obs]
        out[key] = dict(pair(moves),first=obs[0][0],last=obs[-1][0],lowCost=pair(moves,.0005),
                        long95=closing_volume.block_interval([(d,r-COST) for d,r in obs]))
    limits = {}
    for k,obs in pullbacks.items():
        returns = [r for _,_,r in obs if r is not None]
        limits[k] = dict(summary(returns),days=len(obs),placed=sum(p for _,p,_ in obs))
    per_date = defaultdict(list)
    for k,obs in pullbacks.items():
        if k in CYBER:
            for d,_,r in obs:
                if r is not None:
                    per_date[d].append(r)
    limits["basket"] = dict(summary([mean(rs) for rs in per_date.values()]),
                            fills=sum(map(len,per_date.values())))
    return dict(asOf=current,history=out,limits=limits)


def run(folder,archive):
    result = {"cyber":cyber(folder)}
    calendar = sorted(daily(folder,"QQQ"))
    for name in ("ANT","LABU"):
        five = intraday(folder,name)
        if name=="LABU":
            five.update(labu_history(folder,archive))
        result[name] = compare_entries(five,daily(folder,name),calendar)
        today_bars = {m:b for m,b in five[DAY].items() if m<100}
        hit,level = (0,228.45) if name=="LABU" else (20,157.92)
        rows = daily(folder,name)
        closes = [b[3] for b in rows.values()]
        passes = min(closes[-1],today.line(closes,10)[-1])>today.line(closes,21)[-1]
        result[name+"Today"] = alternatives(today_bars,hit,level,passes)
    return result


def export(result,path):
    """Only grouped performance leaves the local cache."""
    def rows():
        for k in ("ANT","LABU"):
            for name,stats in result[k].items():
                yield dict(market=k,case=name,side="long",costPct=.2,**stats)
        for key,values in result["cyber"]["history"].items():
            case,symbol = key.rsplit("/",1)
            for cost,stats in ((.2,values),(.05,values["lowCost"])):
                for side in ("long","short"):
                    yield dict(market=symbol,case=case,side=side,costPct=cost,
                               first=values["first"],last=values["last"],**stats[side])
        for name,stats in result["cyber"]["limits"].items():
            yield dict(market=name,case="5m/strong/limit",side="long",costPct=.2,**stats)
    records = list(rows())
    columns = list(dict.fromkeys(k for row in records for k in row))
    with path.open("w",encoding="utf-8",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=columns,lineterminator="\n")
        writer.writeheader()
        writer.writerows(records)


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder",type=Path,default=CACHE)
    p.add_argument("--archive",type=Path)
    p.add_argument("--fetch",action="store_true")
    p.add_argument("--output",type=Path,default=CACHE/"results.json")
    p.add_argument("--csv",type=Path)
    args = p.parse_args()
    if args.fetch:
        fetch(args.folder)
    result = run(args.folder,args.archive)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    if args.csv:
        export(result,args.csv)
