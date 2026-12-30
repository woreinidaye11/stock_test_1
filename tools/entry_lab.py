"""v48 intraday entry hypotheses. Cash-session data only. Never creates a broker order."""
from datetime import date
from statistics import mean

import market
import multiframe as mt

STEP = 300
STYLES = {"leader":"强板块龙头首回踩","gap":"高开延续","short":"弱股反弹失败",
          "limit":"15 分钟趋势回踩限价","adaptive":"按 QQQ 方向切换"}
PROXIES = set(mt.SECTORS)|{"QQQ","SPY","SOXL","SOXS","SQQQ","TQQQ","LABU","LABD"}
COST = {"long":.0015,"short":.0025}


def readings(q,start,end):
    prev = (q.get("daily") or {}).get("prev")
    if not prev:
        return {}
    result = {}
    bars = []
    total = vol = 0.
    first_pullback = False
    for t in range(start,end-STEP+1,STEP):
        b = q.get("bars",{}).get(t)
        if not b or b[-1]<=0:
            break
        bars.append(b)
        vol += b[4]
        total += sum(b[1:4])*b[4]/3
        vwap = total/vol
        n = len(bars)
        if n<3:
            continue
        current = dict(price=b[3],move=b[3]/prev-1,vwap=vwap,above=b[3]>vwap,
                       high=b[1],low=b[2],positive=b[3]>b[0],red=b[3]<b[0])
        result[t+STEP] = current
        if n==3:
            continue
        prior = result[t]
        tap = b[2]<=vwap and prior["above"]
        current.update(gap=bars[0][0]/prev-1,first=tap and not first_pullback,
                       high15=max(x[1] for x in bars[:3]),back=prior["price"],wasBelow=not prior["above"],
                       ratio=b[4]/mean(x[4] for x in bars[-4:-1]),stopLow=min(x[2] for x in bars[-3:]),
                       stopHigh=max(x[1] for x in bars[-3:]))
        first_pullback |= tap
        done = n//3*3
        if done>=6:
            a,bq = mt.quarter(bars[done-6:done-3]),mt.quarter(bars[done-3:done])
            current["higher"] = bq[1]>a[1] and bq[2]>a[2] and bq[3]>bq[0]
            current["floor"] = a[1]
    return result


def setups(symbol,x,qqq,sector,leader):
    if "gap" not in x:
        return []
    lift = x["move"]-qqq["move"]
    strength = x["positive"] and x["above"]
    forms = []
    if (sector and leader and sector["move"]>=qqq["move"]+.003 and sector["above"] and
            x["move"]>max(sector["move"],0) and strength and x["first"]):
        forms.append("leader")
    if x["gap"]>=.015 and strength and x["back"]<=x["high15"]<x["price"] and x["ratio"]>=1:
        forms.append("gap")
    if x["move"]<0 and lift<=-.0075 and x["wasBelow"] and x["red"] and x["price"]<x["vwap"]<=x["high"]:
        forms.append("short")
    if x.get("higher") and strength and x["price"]>x["floor"]>x["stopLow"] and lift>0:
        forms.append("limit")
    found = []
    for style in forms:
        short = style=="short"
        stop = round(x["stopHigh"]+.01 if short else x["stopLow"]-.01,2)
        limit = round(x["floor"],2) if style=="limit" else None
        if stop<=0 or (limit is not None and limit<=stop):
            continue
        found.append(dict(symbol=symbol,style=style,side="short" if short else "long",
                          level=limit,stop=stop,price=x["price"],lead=round(lift,6)))
    return found


def choose(today,qqq):
    """Fix a single earliest setup for each method, never choose by later fills."""
    candidates = {}
    for row in sorted(today,key=lambda r:(-abs(r["lead"]),r["symbol"])):
        candidates.setdefault(row["style"],row)
    if qqq["move"]>0 and qqq["above"]:
        for k in ("leader","gap","limit"):
            if k in candidates:
                candidates["adaptive"] = candidates[k]
                break
    elif qqq["move"]<0 and not qqq["above"] and "short" in candidates:
        candidates["adaptive"] = candidates["short"]
    return candidates


def picks(day,feeds,end):
    start,close = market.session(date.fromisoformat(day))
    through = min(end,start+7200,close-16*STEP)
    if through<start+4*STEP:
        return {}
    data = {s:readings(q,start,through) for s,q in feeds.items()}
    found = {}
    for at in range(start+4*STEP,through+1,STEP):
        rows = {s:f[at] for s,f in data.items() if at in f}
        q = rows.get("QQQ")
        if not q:
            continue
        names = sorted(set(rows)-PROXIES)
        leaders = set()
        for key in mt.SECTORS:
            group = [s for s in names if mt.sector(s)==key]
            if len(group)>1:
                leaders.add(max(group,key=lambda s:rows[s]["move"]))
        candidates = []
        for s in names:
            candidates.extend(setups(s,rows[s],q,rows.get(mt.sector(s)),s in leaders))
        for k,r in choose(candidates,q).items():
            found.setdefault(k,dict(r,at=at))
        if len(found)==len(STYLES):
            break
    return found


def outcome(signal,bars,through):
    """Wait a full five minutes after the decision. A touched limit must trade through."""
    t = signal["at"]
    short = signal["side"]=="short"
    side = -1 if short else 1
    level,stop = signal["level"],signal["stop"]
    if t+STEP>through:
        return dict(status="wait")
    b = bars.get(t)
    if not b:
        return dict(status="missing")
    if b[1]>=stop if short else b[2]<=stop:
        return dict(status="invalid")
    for k in range(1,4 if level else 2):
        entry_time = t+k*STEP
        if entry_time+STEP>through:
            return dict(status="wait")
        b = bars.get(entry_time)
        if not b:
            return dict(status="missing")
        if level and b[2]>level-.01+1e-8:
            continue
        paid = min(level,b[0]) if level else b[0]
        if (paid-stop)*side<=0:
            # A resting buy limit can fill below its stop in an opening gap.
            if level:
                return dict(status="gap",hit=entry_time,paid=paid,exit=paid,net=-COST["long"])
            return dict(status="invalid")
        break
    else:
        return dict(status="missed")
    target = paid+2*(paid-stop)
    if target<=0:
        return dict(status="invalid")
    base = dict(hit=entry_time,paid=paid,target=target)
    for i in range(12):
        at = entry_time+i*STEP
        if at+STEP>through:
            return dict(base,status="tracking")
        b = bars.get(at)
        if not b:
            return dict(base,status="missing")
        if b[1]>=stop if short else b[2]<=stop:
            exit_price = max(stop,b[0]) if short else min(stop,b[0])
            status = "stop"
        elif (not level or i or b[0]<=level) and (b[2]<=target if short else b[1]>=target):
            exit_price,status = target,"target"
        elif i==11:
            exit_price,status = b[3],"time"
        else:
            continue
        return dict(base,status=status,exit=exit_price,net=side*(exit_price/paid-1)-COST[signal["side"]])
    raise AssertionError("No exit")


def replay(day,feeds,through):
    return {name:dict(row,**outcome(row,feeds[row["symbol"]]["bars"],through))
            for name,row in picks(day,feeds,through).items()}
