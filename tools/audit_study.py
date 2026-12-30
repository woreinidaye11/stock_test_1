"""Check v44 warnings on *all-day* v41 ETF trades with the existing daily price archive."""
from collections import defaultdict
import argparse
import json
from pathlib import Path
from statistics import mean

import breakout
import breakout_study
import daily_review
import entry_review
import watching_study

# End before the motivating examples. Do not tune thresholds on these trades.
BEFORE = "2026-12-29"


def summarize(samples):
    n = len(samples)
    if not n:
        return {"n":0}
    return dict(n=n,wins=sum(v>0 for v in samples),losses=sum(v<0 for v in samples),
                mean=round(mean(samples),6),worst=round(min(samples),6),
                tail=sum(v<=-.05 for v in samples))


def compare(rows, symbol, since):
    """Retain the v41 study's unrounded entry in split-adjusted units. No intraday sequencing claims."""
    index = {row[0]:i for i,row in enumerate(rows)}
    groups = defaultdict(list)
    for day,sale,net in breakout_study.trades(rows,breakout.cost(symbol)):
        i = index[day]
        if i<22 or day<since or sale>=BEFORE:
            continue
        snapshot = daily_review.factors(rows[max(0,i-252):i],rows[i-1][0])
        blocked = bool(daily_review.warnings(snapshot))
        groups["flagged" if blocked else "clear"].append(net)
        groups["all"].append(net)
        if snapshot["hot"]:
            groups["hot"].append(net)
        if snapshot["depressed"] and snapshot["bias"]=="down":
            groups["deepWeak"].append(net)
    return {k:summarize(v) for k,v in groups.items()}


def first_check(bars,level,hit):
    """First review at 09:45 or the end of the touch bar. Allow five full minutes to react."""
    end = max(15,hit+5)
    if not bars.get(end+5):
        return None
    q = {m*60:b for m,b in bars.items() if m<end}
    result = daily_review.frame({"level":level,"side":"long"},q,end*60,0)
    if result.get("missing"):
        return None
    return result["doubleLoss"],bars[end+5][0]


def labu(archive):
    """Same complete early triggers and alignment filters as entry_review. Never exit on the decision bar."""
    prices = entry_review.daily(entry_review.CACHE,"LABU")
    calendar = sorted(entry_review.daily(entry_review.CACHE,"QQQ"))
    series = entry_review.intraday(entry_review.CACHE,"LABU")
    series.update(entry_review.labu_history(entry_review.CACHE,archive))
    groups = defaultdict(list)
    for i,day in enumerate(calendar):
        if i<22 or i+1>=len(calendar) or day not in series:
            continue
        bars = series[day]
        if not all(bars.get(m) for m in range(0,140,5)) or not bars.get(385):
            continue
        before,prior,now,after = [prices.get(d) for d in calendar[i-2:i+2]]
        if not all((before,prior,now,after)) or prior[3]>=before[3]:
            continue
        scale = watching_study.units(bars[0][0],now[0])
        if not scale or abs(bars[385][3]/(now[3]*scale)-1)>.005:
            continue
        level = breakout.level(round(bars[0][0],4),round((prior[1]-prior[2])*scale/2,4))
        hit = next((m for m in range(0,120,5) if bars[m][1]>=level),None)
        if hit is None:
            continue
        paid = max(level,bars[hit][0])
        failed,exit_price = first_check(bars,level,hit)
        net = after[0]*scale*after[5]/now[5]/paid-1-entry_review.COST
        early = exit_price/paid-1-entry_review.COST
        for era in ["all","recent" if day>="2024" else "earlier"]:
            groups[era+"/original"].append(net)
            groups[era+"/withExit"].append(early if failed else net)
            if failed:
                groups[era+"/failed"].append(net)
                groups[era+"/early"].append(early)
                groups[era+"/difference"].append(early-net)
    return {k:summarize(v) for k,v in groups.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--labu",action="store_true",help="Also read the cached intraday archive")
    parser.add_argument("--archive",type=Path)
    args = parser.parse_args()
    for symbol in breakout.FUNDS:
        rows = breakout_study.load(breakout_study.FOLDER,symbol,BEFORE)
        for since in ("2018-01-01","2024-01-01"):
            print(symbol, since,rows[-1][0],json.dumps(compare(rows,symbol,since)))
    if args.labu:
        print(json.dumps(labu(args.archive)))


if __name__=="__main__":
    main()
