"""Ablation of candle volume filters on the dashboard morning signal and 15:30 pairs."""
from collections import defaultdict
import json
from datetime import date

import market

import closing_volume as cv
import confirm_study
import order_flow
import trend
import vwap_data
import vwap_study as vw


def fits(bars, side):
    p = order_flow.pressure(bars)
    return p and side*(p["up"]-p["down"])>0


def first_signal(bars, prev, move):
    averages = confirm_study.averages(bars)
    for i,seconds in enumerate(trend.CHECKS):
        if trend.quiet(bars[0][0]+seconds):
            continue
        end = seconds//60
        side = trend.side(bars[end-1][4],averages[end-1],*trend.edges(bars[0][1],prev,move[i]))
        if side:
            return end,side


def morning(folder):
    daily = json.loads((folder/"daily/QQQ.json").read_bytes())
    prior = {b[0]:a[4] for a,b in zip(daily,daily[1:])}
    dates = [d for d in prior if d not in vw.HALF]
    before = {d:dates[i-14:i] for i,d in enumerate(dates) if i>=14}
    marks = {d:[bars[0][1],*(bars[s//60-1][4] for s in trend.CHECKS)]
             for d,bars in vw.sessions(folder/"QQQ.csv") if vw.complete(d,bars,1)}
    for day,bars,funds in vw.paired(folder,1):
        move = trend.usual([marks[d] for d in before.get(day,[]) if d in marks])
        if not move or abs(bars[0][1]/prior[day]-1)>.08:
            continue
        signal = first_signal(bars,prior[day],move)
        if not signal:
            continue
        end,side = signal
        entry = end+1
        fund = funds[side]
        paid = fund[entry][1]
        stop = round(paid*trend.worth(bars[0][1],prior[day],side)/
                     trend.worth(bars[end-1][4],prior[day],side),2)
        sale = fund[385][1]
        for b in fund[entry:385]:
            if b[3]<=stop:
                sale = min(stop,b[1])
                break
        yield day,side,bars[end-15:end],[(paid,sale)]


def close(folder, symbols):
    signal,long,inverse = symbols
    days = {k:cv.load(folder/(k+".csv"),1) for k in set(symbols)}
    for day,full in vw.sessions(folder/(signal+".csv")):
        if day in vw.HALF:
            continue
        quote = days[signal][day]
        candle = cv.candle(quote,360,5)
        if not candle or not candle[0] or not cv.candle(quote,360,15):
            continue
        start = market.session(date.fromisoformat(day))[0]
        group = [x for x in full if start+345*60<=x[0]<start+360*60]
        if len(group)!=15:
            continue
        pair = {1:days[long].get(day,{}),-1:days[inverse].get(day,{})}
        if all(f.get(361) and f.get(389) for f in pair.values()):
            side = candle[0]
            yield day,side,group,cv.trade([(361,side)],pair,389)


def compare(stream):
    groups = defaultdict(list)
    differences = defaultdict(list)
    for day,side,bars,legs in stream:
        five,fifteen = fits(bars[-5:],side),fits(bars,side)
        if five is None or fifteen is None:
            continue
        for label,keep in (("base",True),("5",five),("15",fifteen),("both",five and fifteen)):
            for period in ("all","2018-23" if day<"2024" else "2024+"):
                k = period+"/"+label
                if keep:
                    groups[k].append((day,side,legs))
                # Declined signals earn zero; compare on exactly the same original opportunities.
                differences[k].append((day,0. if keep else -vw.payout(legs,.01,1)))
    out = {}
    for k,records in groups.items():
        stats = cv.stats(records)
        report = {key:stats[key] for key in ("days","win","netMean","fixedUSD","worst")}
        report["netPerOriginal"] = round(stats["netMean"]*len(records)/len(differences[k]),4)
        report["change95"] = cv.block_interval(differences[k]) if not k.endswith("/base") else None
        out[k] = report
    return out


def run(folder):
    return dict(morning=compare(morning(folder)),tailQQQ=compare(close(folder,vwap_data.ETF)),
                tailSOXL=compare(close(folder,("SOXL","SOXL","SOXS"))))


if __name__=="__main__":
    print(json.dumps(run(vwap_data.ROOT),indent=2))
