"""Compare LOBSTER executions and queue changes to candle proxies. Offline, Nasdaq only."""
import argparse
from collections import Counter
from itertools import zip_longest
import json
from pathlib import Path
from statistics import mean
import zipfile

from order_flow import pressure

CACHE = Path(__file__).resolve().parents[1]/".kantu-local/order-flow"


def sign(n):
    return (n>0)-(n<0)


def imbalance(old,new):
    """Cont et al., best quote order flow imbalance. Book is ask, size, bid, size."""
    a,q,b,r = old
    x,u,y,v = new
    return v*(y>=b)-r*(y<=b)-u*(x<=a)+q*(x>=a)


def active(kind, direction, quantity):
    # LOBSTER signs the resting order, not the order taking liquidity.
    return -direction*quantity if kind in (4,5) else 0


def read(path):
    prints = [None]*390
    sides = [0]*78
    queue = [0]*78
    quotes = {}
    counts = Counter()
    prev = None
    boundary = 301
    with zipfile.ZipFile(path) as archive:
        def file(key):
            name, = [p for p in archive.namelist() if f"_{key}_10.csv" in p]
            return archive.open(name)
        with file("message") as messages, file("orderbook") as books:
            for msg,book in zip_longest(messages,books):
                if not msg or not book:
                    raise ValueError("Unpaired order book")
                stamp,kind,_,size,price,direction = msg.split(b",")
                sec = float(stamp)-34200
                if not 0<=sec<23400:
                    continue
                minute = int(sec//60)
                slot = minute//5
                current = tuple(map(int,book.split(b",",4)[:4]))
                while sec>boundary:
                    if prev and prev[0]>prev[2]>0 and prev[1]>0 and prev[3]>0 and boundary-previous_time<=5:
                        quotes[boundary//300] = prev
                    boundary += 300
                if prev:
                    queue[slot] += imbalance(prev,current)
                prev,previous_time = current,sec
                kind,size = int(kind),int(size)
                counts[kind] += 1
                amount = active(kind,int(direction),size)
                if not amount:
                    continue
                sides[slot] += amount
                p = int(price)
                if prints[minute] is None:
                    prints[minute] = [minute,p,p,p,p,0]
                b = prints[minute]
                b[2],b[3],b[4],b[5] = max(b[2],p),min(b[3],p),p,b[5]+size
    return prints,sides,queue,quotes,counts


def study(path):
    bars,delta,queue,quotes,counts = read(path)
    stats = dict(messages=sum(counts.values()),executions=counts[4]+counts[5],complete=0)
    result = []
    for i in range(78):
        five = bars[5*i:5*i+5]
        if not all(five):
            continue
        stats["complete"] += 1
        opening,closing = five[0][1],five[-1][4]
        estimate = pressure(five)
        q,r = quotes.get(i+1),quotes.get(i+2)
        row = dict(delta=sign(delta[i]),ofi=sign(queue[i]),candle=sign(closing-opening),
                   proxy=sign(estimate["up"]-estimate["down"]))
        if q and r:
            row["mid"] = (r[0]+r[2])/(q[0]+q[2])-1
            row["long"] = r[2]/q[0]-1
            row["short"] = 1-r[0]/q[2]
        result.append(row)
    return stats,result


def summary(rows):
    out = {}
    for key in ("delta","ofi","candle","proxy"):
        matched = [r for r in rows if r["delta"] and r[key]]
        forward = [r for r in rows if "mid" in r and r[key]]
        if not matched or not forward:
            continue
        out[key] = dict(comparable=len(matched),agreement=round(100*mean(r["delta"]==r[key] for r in matched),2),
                        observations=len(forward),forwardHit=round(100*mean(r["mid"]*r[key]>0 for r in forward),2),
                        crossSpread=round(100*mean(r["long" if r[key]>0 else "short"] for r in forward),4))
    return out


def run(folder):
    all_rows = []
    data = {}
    for k in ("AAPL","MSFT","AMZN","GOOG","INTC"):
        stats,rows = study(folder/f"LOBSTER_SampleFile_{k}_2012-06-21_10.zip")
        data[k] = dict(stats,**summary(rows))
        all_rows.extend(rows)
    data["pooled"] = summary(all_rows)
    return data


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder",type=Path,default=CACHE)
    args = p.parse_args()
    print(json.dumps(run(args.folder),indent=2))
