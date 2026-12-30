"""Fetch a broad fixed basket of recent US equity bars. No symbols chosen by the move being tested."""
import argparse
from collections import defaultdict
import csv
import io
import json
from pathlib import Path
import time

import market
import strength
import universe

ROOT = Path(__file__).resolve().parents[1]/".kantu-local"/"surge"


def basket(stocks):
    groups = defaultdict(list)
    for symbol,(sector,amount) in stocks.items():
        if sector and market.SYMBOL.fullmatch(symbol):
            groups[sector].append((amount,symbol))
    names = {}
    for rows in groups.values():
        for i,(amount,symbol) in enumerate(sorted(rows,reverse=True)):
            if i<12 or amount>=500_000_000:
                names[symbol]=stocks[symbol]
    return names


def collect(folder):
    folder.mkdir(parents=True,exist_ok=True)
    path=folder/"sample.json"
    if not path.exists():
        raw=strength.read(folder.parent/"strength"/"universe.json",{}).get("stocks")
        if not raw:
            raw={r["symbol"]:[r["sector"],int(float(r["avg_dollar_volume_63d"] or 0))]
                 for r in csv.DictReader(io.StringIO(universe.read(universe.STOCKS)))}
        strength.save(path,basket(raw))
    names=json.loads(path.read_bytes())
    print("Fixed sample",len(names),flush=True)
    for i,symbol in enumerate(sorted(names)):
        if not market.SYMBOL.fullmatch(symbol):
            continue
        dest=folder/(symbol+".json.gz")
        if dest.exists():
            continue
        try:
            data=market.fetch(symbol,"5m","60d")
            if data["meta"]["instrumentType"]=="EQUITY":
                strength.save(dest,data)
        except market.RateLimited:
            print("Rate limited. Resume later.")
            return
        except (market.FeedError,OSError,ValueError) as exc:
            print(symbol,str(exc),flush=True)
        if (i+1)%50==0:
            print("Read",i+1,flush=True)
        time.sleep(.50)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--folder",type=Path,default=ROOT)
    collect(parser.parse_args().folder)
