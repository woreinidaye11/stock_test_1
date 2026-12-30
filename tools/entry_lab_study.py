"""Build v48 research results from local archives only. No account credentials or orders."""
from datetime import date
import json
from pathlib import Path
import time

import entry_lab as lab
import hybrid_study as study
import leverage
import market
import multiframe as mt
import parallel_replay as archive

OUTPUT = Path(__file__).resolve().parents[1]/".kantu-local"/"leverage-results.json"


def summarize(rows,key):
    chosen = [(d,picks[key]) for d,picks in rows if key in picks]
    filled = [(d,r) for d,r in chosen if "net" in r]
    traded = {d:r["net"] for d,r in filled}
    missing = {d for d,r in chosen if r["status"]=="missing"}
    # A missing post-signal path is not a zero-return day.
    curve = [(d,traded.get(d,0)*.25) for d,_ in rows if d not in missing]
    return dict(signals=len(chosen),missing=len(missing),skipped=len(chosen)-len(filled)-len(missing),
                long=sum(r["side"]=="long" for d,r in filled),days=len(curve),
                costs=study.trades(list(traded.values())),
                stressed=study.trades([v-.002 for v in traded.values()]),
                closeOnly=study.stats(curve) if curve else {})


def report():
    names = sorted(p.name[:-len("-5m.json")] for p in archive.CACHE.glob("*-5m.json")
                   if (p.parent/(p.name[:-len("-5m.json")]+"-1d.json")).exists())
    history,quotes = {},{}
    for s in names:
        raw = archive.source(archive.CACHE,s,"1d",False)
        history[s] = list(market.candles(raw))
        raw = archive.source(archive.CACHE,s,"5m",False)
        quotes[s] = mt.closed(raw,int(time.time()))
    dates = sorted({str(market.day_of(t)) for t in quotes["QQQ"]["bars"]})
    history_rows = []
    for d in dates:
        start,close = market.session(date.fromisoformat(d))
        if close>quotes["QQQ"]["stamp"] or not quotes["QQQ"]["bars"].get(start):
            continue
        data = {s:dict(q,daily=mt.trend(history[s],d)) for s,q in quotes.items()}
        history_rows.append((d,lab.replay(d,data,close)))
    groups = {"all":history_rows,"before":[x for x in history_rows if x[0]<"2026-12-01"],
              "later":[x for x in history_rows if x[0]>="2026-12-01"]}
    info = dict(labels=lab.STYLES,names=sorted(set(names)-lab.PROXIES),fees=lab.COST,groups={})
    for key,rows in groups.items():
        if not rows:
            raise ValueError("Missing entry-research window")
        info["groups"][key] = dict(first=rows[0][0],last=rows[-1][0],days=len(rows),
                                   methods={k:summarize(rows,k) for k in lab.STYLES})
    return info


if __name__=="__main__":
    entries = report()
    result = dict(version=48,entries=entries,financing=leverage.report())
    tmp = OUTPUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(result,ensure_ascii=False,separators=(",",":"),allow_nan=False)+"\n",encoding="utf-8")
    tmp.replace(OUTPUT)
    for key,group in entries["groups"].items():
        print(key,group["first"],group["last"],group["days"])
        for k,r in group["methods"].items():
            print(k,r["signals"],r["missing"],r["costs"],r["stressed"].get("avg"))
