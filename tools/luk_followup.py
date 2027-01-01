"""Offline sensitivity tests for v68. No live signals, network calls or broker access."""
from collections import defaultdict
import json
import math
from pathlib import Path
from statistics import mean
import time

import backtest
import luk
import luk_replay
import market
import multiframe
import strength
import today

MID = "2021-11-30"
RISK = .003
HOLD = 20
CAPITAL = 10000.          # an example, the results are shares of it
REPORT = Path(__file__).resolve().parents[1]/".kantu-local"/"luk-lab"/"followup.json"


def stats(rows, field="net"):
    kept = [r for r in rows if r.get(field) is not None]
    out = luk_replay.summarize(rows, field)
    if len(kept)>5:
        out["withoutTop5"] = round(mean(sorted(r[field] for r in kept)[:-5]),7)
    if kept:
        out["avgR"] = round(mean(r[field]/(r["distance"]+luk.COST) for r in kept), 4)
    return out


def tape(symbol):
    raw = strength.read(luk_replay.SAMPLE/(symbol+".json.gz"),{})
    hist = strength.read(luk_replay.LAB/(symbol+"-1d.json.gz"),{})
    return multiframe.closed(raw,int(time.time()))["bars"], {b[0]:b for b in luk.daily(hist)}


def swing(cache, r, method, trim=.15):
    if r["symbol"] not in cache:
        cache[r["symbol"]] = tape(r["symbol"])
    bars, hist = cache[r["symbol"]]
    future = [hist.get(day) for day in luk_replay.later(r["day"])]
    detail = {}
    net = luk_replay.path_return(r,r,bars,r["day"],future,method,detail=detail,trim=trim)
    if net is None:
        raise ValueError("Incomplete outcome for a selected opportunity")
    return net, detail["exitDay"]


def one_at_time(rows, cache, method, cost=luk.COST, by_volume=False):
    """Single cash position, one attempt per date, no same-day recycling or hindsight choice."""
    capital = CAPITAL
    blocked = ""
    returns = []
    attempts = 0
    eligible = [r for r in rows if r.get("priority") and r["side"]==1 and r["mature"]]
    for r in sorted(eligible,key=lambda x:(x["at"],-x["volume10"] if by_volume else 0,x["symbol"])):
        if r["day"]<=blocked:
            continue
        blocked = r["day"]
        attempts += 1
        if r["status"]=="missing":
            raise ValueError("Missing fill")
        if r["status"]!="filled":
            continue
        price = r["paid"]
        shares = math.floor(min(capital/(price*(1+cost)), capital*RISK/(price-r["stop"]+price*cost)))
        if not shares:
            continue
        if method=="day":
            net = r["dayNet"]
        else:
            net,blocked = swing(cache,r,method,math.floor(shares*.15)/shares)
        pnl = shares*price*(net+luk.COST-cost)
        returns.append(pnl/capital)
        capital += pnl
    return dict(attempts=attempts, n=len(returns), wins=sum(v>0 for v in returns),
                total=round(capital/CAPITAL-1,7), worst=min(returns,default=None),
                withoutBest=math.prod(1+v for v in sorted(returns)[:-1])-1 if len(returns)>1 else None)


def intraday(rows):
    # Reproduce the exact v68 subset before changing one filter at a time.
    group = [dict(r, distance=abs(r["paid"]-r["stop"])/r["paid"]) for r in rows
             if r["status"]=="filled" and r["state"] in ("matched","against")
             and r["active"] and r["trend"] and r["volume10"]>=500_000]
    base = [r for r in group if r["priority"]]
    opposite = [r for r in group if r["state"]=="against"]
    narrow = [r for r in base if max(r["width"],r["distance"]) <= .5*r["adr"]]
    groups = {"priority":base, "halfADR":narrow,"against":opposite,
              "againstLong":[r for r in opposite if r["side"]>0],
              "againstShort":[r for r in opposite if r["side"]<0]}
    for side, label in ((1,"long"),(-1,"short")):
        groups[label] = [r for r in base if r["side"]==side]
    records,cache = {},{}
    for k, g in groups.items():
        paired = [r for r in g if r["mature"] and all(r.get(f) is not None for f in ("dayNet","hold","scale"))]
        records[k] = dict(all=stats(g,"dayNet"),
                          paired={f:stats(paired,f) for f in ("dayNet","hold","scale")})
        if k=="long":
            filled = [r for r in g if r.get("dayNet") is not None]
            records[k]["byFirstRecap"] = sum(r["time"] <= market.session(market.day_of(r["time"]))[0]+3600
                                              for r in filled)
            for method in ("partial","protect"):
                records[k]["paired"][method] = stats(
                    [dict(r, net=swing(cache,r,method)[0]) for r in paired])
    records["cash"] = {method:one_at_time(rows,cache,method) for method in
                       ("day","hold","partial","protect","scale")}
    records["cash"]["stress"] = one_at_time(rows,cache,"scale",.004)
    records["cash"]["dayStress"] = one_at_time(rows,cache,"day",.004)
    records["tieByVolume"] = {m:one_at_time(rows,cache,m,by_volume=True) for m in ("day","scale")}
    return records


def signals(bars, qqq):
    """Daily proxies, completely separate from the 5-minute observations."""
    closes = [b[4] for b in bars]
    nine, mid, slow, long = [today.line(closes,k) for k in (9,21,50,150)]
    for i in range(150,len(bars)-HOLD):
        d, _, high, low, c, v, _ = bars[i]
        if d<backtest.START or bars[i+HOLD][0]>backtest.END:
            continue
        if not (v>0 and c>=5 and c>slow[i]>long[i] and mid[i]>mid[i-5]):
            continue
        if not (sum(b[4]*b[5] for b in bars[i-20:i])>=1e9 and
                sum(b[5] for b in bars[i-10:i])>=5e6):
            continue
        adr = sum(b[2]/b[3]-1 for b in bars[i-5:i])/5
        if adr < .035:
            continue
        ref = bars[i-21][0]
        rs = c/closes[i-21]-qqq[d]/qqq[ref]
        if rs<=0:
            continue
        peak = max(range(i-21,i), key=lambda j:(bars[j][2],j))
        breakout = c>bars[peak][2]
        pull = any(low <= line[i] < c and all(bars[j][3]>line[j] for j in range(peak+1,i))
                   for line in (nine,mid))
        if breakout == pull:  # Skip both ambiguous outside bars and no setup.
            continue
        yield dict(day=d, i=i, kind="pull" if pull else "break", rs=rs, stop=low,
                   adr=adr, red=qqq[d]<qqq[bars[i-1][0]], ema9=nine[i],ema21=mid[i])


def exit_path(s, path, qqq, policy):
    """A close decision can only be executed at the following open."""
    stop = s["stop"]
    price = path[0][1]
    prev = s["day"]
    line = s["ema21"] if policy=="ema21" else s["ema9"]
    factor = 2/(22 if policy=="ema21" else 10)
    sell = False
    for j,(day,o,h,lo,c,v,adj) in enumerate(path):
        if sell or o<=stop:
            return j,o/price-1-luk.COST
        if lo<=stop:
            return j,stop/price-1-luk.COST
        line += factor*(c-line)
        sell = c<line or (policy=="index" and qqq[day]<qqq[prev])
        prev = day
    return len(path)-1,path[-1][4]/price-1-luk.COST


def paths(s, bars, qqq):
    p = bars[s["i"]+1:s["i"]+1+HOLD]
    entry = p[0][1]
    distance = (entry-s["stop"])/entry
    if not 0 < distance <= .03:
        return None
    if any(b[5]<=0 for b in p):
        raise ValueError("Missing volume on a selected path")
    row = dict(s, entry=entry, distance=distance)
    for method in ("index","ema9","ema21"):
        j, net = exit_path(s,p,qqq,method)
        row[method] = net
        row[method+"End"] = p[j][0]
    return row


def cash(opportunities, method, prices, dates, cost=luk.COST):
    """Single position. Freeze the top signal before observing the next open."""
    cash = peak = CAPITAL
    position = None
    choices, returns = 0, []
    min_dd = 0.
    for d in dates:
        value = cash
        if position:
            r, shares, initial = position
            price = r["entry"]
            if d == r[method+"End"]:
                pnl = shares*price*(r[method]+luk.COST-cost)
                cash = value = initial+pnl
                returns.append((d,pnl/initial))
                position = None
            else:
                value = initial+shares*(prices[r["symbol"]][d]-price*(1+cost))
        peak = max(peak,value)
        min_dd = min(min_dd,value/peak-1)
        if position is not None or d not in opportunities:
            continue
        choices += 1
        # The order of candidates only uses data known at the signal close.
        _, _, r = min(opportunities[d], key=lambda x:x[:2])
        if r is None:
            continue
        shares = math.floor(min(cash/(r["entry"]*(1+cost)),cash*RISK/(r["entry"]*(r["distance"]+cost))))
        if shares:
            position = r,shares,cash
    if position:
        raise ValueError("Not enough time to finish the last trade")
    tail = sorted(net for _,net in returns)[:-5]
    return dict(attempts=choices, trades=len(returns), wins=sum(net>0 for _,net in returns),
                total=round(cash/CAPITAL-1,6), drawdown=round(min_dd,6),
                withoutTop5=round(math.prod(1+v for v in tail)-1,6) if tail else None)


def daily():
    q = {r[0]:r[4] for r in backtest.history(backtest.CACHE/"QQQ.csv")}
    dates = list(q)
    index = {d:j for j,d in enumerate(dates)}
    names, outcomes = {}, []
    candidates = {k:defaultdict(list) for k in ("pull","break")}
    for symbol in today.NAMES:
        bars = list(backtest.history(backtest.CACHE/(symbol+".csv")))
        if [b[0] for b in bars] != dates[index[bars[0][0]]:]:
            raise ValueError(f"Calendar mismatch: {symbol}")
        names[symbol] = {b[0]:b[4] for b in bars}
        for s in signals(bars,q):
            s["symbol"] = symbol
            r = paths(s,bars,q)
            candidates[s["kind"]][s["day"]].append((-s["rs"],symbol,r))
            if r:
                outcomes.append(r)
    periods = {"all":[r for r in outcomes],"early":[r for r in outcomes if r["ema9End"]<=MID and
               r["ema21End"]<=MID and r["indexEnd"]<=MID],"late":[r for r in outcomes if r["day"]>MID]}
    results = {}
    for key,records in periods.items():
        pull = [r for r in records if r["kind"]=="pull"]
        groups = dict(pull=pull, breakout=[r for r in records if r["kind"]=="break"],
                      pullRed=[r for r in pull if r["red"]],pullOther=[r for r in pull if not r["red"]],
                      halfADR=[r for r in pull if r["distance"] <= .5*r["adr"]])
        results[key] = {k:{method:stats(group,method) for method in ("index","ema9","ema21")}
                        for k,group in groups.items()}
    calendar = [d for d in dates if backtest.START<=d<=backtest.END]
    for kind, book in candidates.items():
        results[kind+"Cash"] = {m:cash(book,m,names,calendar) for m in ("index","ema9","ema21")}
        results[kind+"Cash"]["stress9"] = cash(book,"ema9",names,calendar,.004)
    return results


def memory_fades():
    """A small peer test. The trigger uses the stock, peer evidence ends yesterday."""
    symbols = ("MU","STX","WDC","SNDK")
    raw = {s:list(backtest.history(backtest.CACHE/(s+".csv"))) for s in (*symbols,"QQQ")}
    prices = {s:{b[0]:b[4] for b in bars} for s,bars in raw.items()}
    observations = []
    for name in symbols:
        bars = raw[name]
        ema = today.line([r[4] for r in bars],9)
        for i in range(50,len(bars)-2):
            d,_,high,_,c,_,_ = bars[i]
            if d<backtest.START or bars[i+2][0]>backtest.END:
                continue
            if not (bars[i-1][4]<ema[i-1] and high>=ema[i-1] and c<min(ema[i-1],bars[i-1][4])):
                continue
            prior, earlier = bars[i-1][0],bars[i-6][0]
            moves = {s:table[prior]/table[earlier] for s,table in prices.items()
                     if earlier in table and prior in table and s!=name}
            peer = [r<moves["QQQ"] for s,r in moves.items() if s!="QQQ"]
            if len(peer)<2:
                continue
            price = bars[i+1][1]
            width = high/price-1
            if not 0 < width <= .03:
                continue
            exit_price = bars[i+2][4]
            for b in bars[i+1:i+3]:
                if b[2]>=high:
                    exit_price = max(high,b[1])
                    break
            observations.append(dict(day=d, symbol=name, weak=sum(peer)>len(peer)/2,
                                     distance=width, net=1-exit_price/price-luk.COST))
    return {k:stats([r for r in observations if r["weak"]==flag])
            for k,flag in (("lag",True),("other",False))}


if __name__ == "__main__":
    rows, metadata = luk_replay.observations()
    data = dict(sample=metadata, intraday=intraday(rows),daily=daily(),peers=memory_fades())
    REPORT.parent.mkdir(exist_ok=True,parents=True)
    REPORT.write_text(json.dumps(data, ensure_ascii=False,allow_nan=False,indent=2),encoding="utf8")
    print(REPORT)
