"""Replay v42 on archived Yahoo candles. Does not access the live ledger or generate orders."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3
from statistics import mean
import time

import breakout
import market
import multiframe as mt
import order_flow
import parallel as pf
import strategy

CACHE = Path(__file__).resolve().parents[1]/".kantu-local"/"parallel-replay"


def source(folder, symbol, interval, fetch):
    path = folder/f"{symbol}-{interval}.json"
    if not path.exists() and fetch:
        data = market.fetch(symbol,interval,"1y" if interval=="1d" else "60d")
        path.write_text(json.dumps(data),encoding="utf8")
        time.sleep(.2)
    data = json.loads(path.read_bytes())
    if data["meta"]["symbol"] != symbol:
        raise ValueError(f"Wrong symbol in {path}")
    return data


def original(s, day, history, q, start, close):
    """Use the high and low of the preceding close, never a later intraday range."""
    prior = strategy.previous(day)
    old = history.get(strategy.previous(prior))
    last = history.get(prior)
    bars = q["bars"]
    if not old or not last or not bars.get(start):
        return None
    step = breakout.distance(old[4],last[2],last[3],last[4])
    if not step:
        return None
    level = breakout.level(bars[start][0],step)
    for t in range(start,close,mt.BAR):
        b = bars.get(t)
        if not b:
            return None
        if b[1] >= level:
            # Last minute of a five-minute interval gives the correct next closed bar.
            return dict(day=day,fund=s,seen=start-1,level=level,paid=max(level,b[0]),
                        hit=t+240,detected=t+300)
    return None


def intraday(r,q,minutes):
    """Separate same-session experiment. No entry fills on or after the exit candle."""
    end,side = r["end"],mt.SIDES[r["side"]]
    exit_at = pf.session(r["day"])[1]-mt.BAR
    bars = q["bars"]
    if (r["group"]!="scan" or r["state"]!="done" or r["expires"]>exit_at
            or not bars.get(exit_at)):
        return
    r["dayNet"] = side*(bars[exit_at][0]/r["paid"]-1)-r["cost"]
    p = order_flow.pressure([(t,*bars[t]) for t in range(end-3*mt.BAR,end,mt.BAR)])
    r["fiveProxy"] = (p["up"]-p["down"])*side>0
    tape = minutes.get(r["symbol"],[])
    a,b = (order_flow.window(tape,end,n) for n in (5,15))
    if a and b:
        r["minuteProxy"] = min((v["up"]-v["down"])*side for v in (a,b))>0


def day_stats(records,field):
    matched = [r for r in records if field in r]
    def metrics(kept):
        values = [r["dayNet"] for r in kept]
        return dict(n=len(kept),days=len({r["day"] for r in kept}),
                    wins=sum(v>0 for v in values),avg=mean(values) if kept else None,
                    per=sum(values)/len(matched) if matched else None)
    return dict(base=metrics(matched),confirmed=metrics([r for r in matched if r[field]]))


def minute_bars(db,day):
    if not db.is_file():
        return {}
    out = {}
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
        rows = conn.execute("""SELECT symbol,stamp-60,o,h,l,c,v FROM bars
            WHERE phase='regular' AND frame='1m' AND day=? ORDER BY symbol,stamp""",(day,))
        for symbol,*bar in rows:
            out.setdefault(symbol,[]).append(bar)
    return out


def replay_day(day, names, feeds, histories, minutes=None):
    """One pair on each eligible fund, first independent setup per ticker/direction."""
    start,close = pf.session(day)
    out = []
    for s in names:
        q = feeds[s]
        if s in breakout.FUNDS:
            old = original(s,day,histories[s],q,start,close)
            if old:
                at = pf.decision_time(old)
                a = mt.study(s,q,at,mt.relative(feeds,at),old["level"])
                first = pf.early_check(old,q,feeds)
                out.append(pf.ticket(a,"long",at+30,"pair",old,first))
        if q["daily"].get("bias") not in ("up","down"):
            continue
        for end in range(start+1800,close-mt.BAR-pf.LIFE+1,mt.BAR):
            a = mt.study(s,q,end,mt.relative(feeds,end))
            side = "long" if q["daily"]["bias"]=="up" else "short"
            if "limit" in a.get(side,{}):
                out.append(pf.ticket(a,side,end+30))
                break
    for r in out:
        q = feeds[r["symbol"]]
        exit_time = pf.session(r["sale"])[0]
        b = q["bars"].get(exit_time)
        # Enough time to classify missing exit prints and incomplete limit windows.
        pf.advance(r,q,exit_time+6*86400,{"sold":b[0] if b else None})
        intraday(r,q,minutes or {})
    return out


def run(folder, names, cutoff, fetch):
    folder.mkdir(exist_ok=True,parents=True)
    history, quotes = {},{}
    for s in dict.fromkeys(["QQQ",*mt.SECTORS,*names]):
        daily = source(folder,s,"1d",fetch)
        history[s] = {str(market.day_of(b[0])):b for b in market.candles(daily)}
        quotes[s] = mt.closed(source(folder,s,"5m",fetch),int(time.time()))
    days = sorted(d for d in history["QQQ"] if d<=cutoff and quotes["QQQ"]["bars"].get(pf.session(d)[0]))
    if len(days)<2:
        raise ValueError("Need two complete regular sessions")
    records = []
    for d in days[:-1]:
        data = {s:dict(q,daily=mt.trend(history[s].values(),d)) for s,q in quotes.items()}
        records.extend(replay_day(d,names,data,history,minute_bars(CACHE.parent/"watch-bars.sqlite3",d)))
    def summarize(group):
        stats = pf.comparison(group)
        stats["vetoes"] = Counter(reason for r in group if r["group"]=="pair" for reason in r["why"])
        stats["day5m"] = day_stats(group,"fiveProxy")
        stats["day1m"] = day_stats(group,"minuteProxy")
        for side in mt.SIDES:
            stats[side]["days"] = len({r["day"] for r in group if r["group"]=="scan" and
                                       r["side"]==side and r["state"]=="done"})
            stats[side]["intraday"] = day_stats([r for r in group if r["side"]==side],"fiveProxy")
        return stats
    return dict(first=days[0],last=days[-2],through=days[-1],days=len(days)-1,names=len(names),
                all=summarize(records),cyber=summarize([r for r in records if r["symbol"] in mt.CYBER]),
                bySymbol={s:summarize([r for r in records if r["symbol"]==s]) for s in names})


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder",type=Path,default=CACHE)
    p.add_argument("--fetch",action="store_true",help="Download missing candles to the local cache")
    p.add_argument("--watch",action="store_true",help="Also include your local watchlist")
    p.add_argument("--through",type=date.fromisoformat,default=date(2026,12,28))
    args = p.parse_args()
    universe = [*breakout.FUNDS,"SOXS","ANT",*mt.CYBER]
    if args.watch:
        universe.extend(market.symbols(json.loads((CACHE.parent/"watchlist.json").read_bytes()),28))
    result = run(args.folder,list(dict.fromkeys(universe)),str(args.through),args.fetch)
    (args.folder/"summary.json").write_text(json.dumps(result,indent=2,allow_nan=False),encoding="utf8")
    print(json.dumps({k:v for k,v in result.items() if k!="bySymbol"},indent=2))
