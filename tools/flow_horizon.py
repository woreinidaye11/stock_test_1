"""Short horizons on LOBSTER samples. Each quote must have been posted before the boundary."""
from collections import defaultdict
from itertools import zip_longest
from statistics import mean
import json
import zipfile

import book_sample as book


def seconds(events):
    # Input lines are paired book states just AFTER the corresponding message.
    delta,ofi,quotes = defaultdict(int),defaultdict(int),{}
    previous,stamp,boundary = None,None,1
    for sec,kind,size,direction,current in events:
        if not 0 <= sec < 23400:
            continue
        while sec>=boundary:
            if previous and 0<boundary-stamp<=5 and previous[0]>previous[2]>0 and min(previous[1::2])>0:
                quotes[boundary]=previous
            boundary+=1
        if previous:
            ofi[int(sec)] += book.imbalance(previous,current)
        delta[int(sec)] += book.active(kind,direction,size)
        previous,stamp = current,sec
    return dict(delta=delta,ofi=ofi),quotes


def events(path):
    with zipfile.ZipFile(path) as archive:
        def source(key):
            name, = [n for n in archive.namelist() if f"_{key}_10.csv" in n]
            return archive.open(name)
        with source("message") as messages,source("orderbook") as books:
            for msg,line in zip_longest(messages,books):
                if not msg or not line:
                    raise ValueError("Unpaired update")
                stamp,kind,_,size,_,direction=msg.split(b",")
                yield float(stamp)-34200,int(kind),int(size),int(direction),tuple(map(int,line.split(b",",4)[:4]))


def observations(signal,quotes,hold,latency=1,lookback=5,mode="follow"):
    """Past five seconds, wait, then hold. No overlapping positions for this ticker."""
    for end in range(lookback,23400-latency-hold+1,max(lookback,hold+latency)):
        side = book.sign(sum(signal.get(i,0) for i in range(end-lookback,end)))
        if not side:
            continue
        if mode!="follow":
            # A price that resists aggressive trades is only a proxy for absorption.
            before,after = quotes.get(end-lookback),quotes.get(end)
            if not before or not after:
                continue
            response = side*(after[0]+after[2]-before[0]-before[2])
            if mode=="resist" and response<=0:
                side = -side
            elif mode!="confirm" or response<=0:
                continue
        a,b=quotes.get(end+latency),quotes.get(end+latency+hold)
        if a and b:
            mark = side*((b[0]+b[2])/(a[0]+a[2])-1)
            net = b[2]/a[0]-1 if side>0 else 1-b[0]/a[2]
            yield mark,net


def results(values):
    moves=[v for v,_ in values if v]
    if not values:
        return dict(n=0)
    return dict(n=len(values),moved=len(moves),
                hitIfMoved=round(100*mean(m>0 for m in moves),2) if moves else None,
                midBp=round(10000*mean(m for m,_ in values),3),
                netBp=round(10000*mean(v for _,v in values),3),
                win=round(100*mean(v>0 for _,v in values),2))


def run(folder=book.CACHE):
    samples=defaultdict(list)
    for symbol in ("AAPL","MSFT","AMZN","GOOG","INTC"):
        data,quotes=seconds(events(folder/f"LOBSTER_SampleFile_{symbol}_2012-06-21_10.zip"))
        for k,flow in data.items():
            for lag in (1,5):
                for hold in (1,5,30,60,300):
                    samples[f"{k}/{lag}/{hold}"].extend(observations(flow,quotes,hold,lag))
        for mode in ("confirm","resist"):
            for hold in (30,60,300):
                samples[f"{mode}/1/{hold}"].extend(observations(data["delta"],quotes,hold,mode=mode))
    return {k:results(v) for k,v in samples.items()}


if __name__=="__main__":
    print(json.dumps(run(),indent=2,allow_nan=False))
