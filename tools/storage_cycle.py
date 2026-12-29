"""Point-in-time check of the 2026 US storage rotation. No portfolio or live signal changes."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import mean
import urllib.request

import market
import storage_history
import today

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT/".kantu-local/order-flow/daily"
STOCKS = ("MU", "SNDK", "WDC", "STX")
US = ("DRAM", *STOCKS, "SMH", "QQQ")
KOREA = ("000660.KS", "005930.KS")
FIRST, LAST = "2026-04-30", "2026-12-28"
WAVES = (("2026-06-01","2026-07-10","2026-08-20"),("2026-08-20","2026-10-20","2026-12-02"))  # a top, then the low after it


def fetch(symbol, folder):
    if symbol in KOREA:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1d&range=2y"
        req = urllib.request.Request(url, headers={"User-Agent":"Mozilla/5.0 Kantu/1.0"})
        with urllib.request.urlopen(req,timeout=10) as stream:
            data = json.load(stream)["chart"]["result"][0]
        if data["meta"]["symbol"] != symbol or data["meta"]["currency"] != "KRW":
            raise ValueError(symbol)
    else:
        data = market.fetch(symbol,"1d","2y")
    folder.mkdir(exist_ok=True, parents=True)
    (folder/(symbol+".json")).write_text(json.dumps(data),encoding="utf-8")


def load(path, last=LAST):
    raw = json.loads(path.read_bytes())
    price = raw["indicators"]["quote"][0]
    rows = {}
    for i, stamp in enumerate(raw["timestamp"]):
        day = datetime.fromtimestamp(stamp,timezone.utc).date().isoformat()
        bar = tuple(price[k][i] for k in ("open","high","low","close","volume"))
        if day>last or not all(market.positive(x) for x in bar):
            continue
        o,h,low,c,v = bar
        if day in rows or not low<=min(o,c)<=max(o,c)<=h:
            raise ValueError((path.stem,day))
        rows[day] = (day,*bar)
    return sorted(rows.values())


def metrics(rows):
    """EMA as in the dashboard. A closing decision can only be executed on a later day."""
    _,close,fast,mid,slow = today.study(rows)
    out = {}
    for i,(d,o,h,low,c,v) in enumerate(rows):
        if i<10:
            continue
        out[d] = dict(close=c,ema10=fast[i],ema21=mid[i] if i>=20 else None,ema50=slow[i] if i>=49 else None,
                      change=100*(c/close[i-1]-1),ratio=v/mean(r[5] for r in rows[i-20:i]) if i>=20 else None,
                      cross=(c>fast[i] and close[i-1]<=fast[i-1])-(c<fast[i] and close[i-1]>=fast[i-1]))
    return out


def horizon(rows, steps):
    """The middle 60% if the next sessions move as much as the last 20. A size, not a direction."""
    width = storage_history.reach([r[4] for r in rows],steps)
    return [round(rows[-1][4]/width,2),round(rows[-1][4]*width,2)]


def sold(rows):
    """Both tops of the year: the high, the opening after the first close under the 21-day line, and the low that followed."""
    _,close,_,mid,_ = today.study(rows)
    for start,turn,end in WAVES:
        top = max((i for i,r in enumerate(rows) if start<=r[0]<=turn),key=lambda i:rows[i][2])
        low = min((i for i,r in enumerate(rows) if turn<r[0]<=end),key=lambda i:rows[i][3])
        out = next(i for i in range(top,len(rows)-1) if close[i]<mid[i])+1
        yield [rows[top][0][5:],round(rows[top][2],2),rows[out][0][5:],round(rows[out][1],2),rows[low][0][5:],round(rows[low][3],2)]


def summary(bars):
    indicators = {k:metrics(rows) for k,rows in bars.items()}
    days = [d for d in indicators["QQQ"] if FIRST<=d<=LAST]
    if not days or days[0]!=FIRST or days[-1]!=LAST:
        raise ValueError("Both endpoints of the study must be present")
    result = {"days":days,"series":{},"levels":{}}
    for k in US:
        by_date = indicators[k]
        base = by_date[FIRST]["close"]
        # Store derived indices and activity only. Keep source OHLCV off the web server.
        result["series"][k] = [[round(by_date[d]["close"]/base*100,3),
                                round(by_date[d]["ema10"]/base*100,3),
                                round(by_date[d]["ema21"]/base*100,3) if by_date[d]["ema21"] else None,
                                round(by_date[d]["ratio"],2) if by_date[d]["ratio"] else None,
                                by_date[d]["cross"]] for d in days]
        rows = bars[k]
        x = by_date[LAST]
        december = [r for r in rows if r[0].startswith("2026-12")]
        result["levels"][k] = dict(close=round(x["close"],2),ema=[round(x[v],2) for v in ("ema10","ema21","ema50")],
            last5=[round(min(r[3] for r in rows[-5:]),2),round(max(r[2] for r in rows[-5:]),2)],
            month=[round(min(r[3] for r in december),2),round(max(r[2] for r in december),2)],
            three=horizon(rows,3),twentyTwo=horizon(rows,22),sold=list(sold(rows)))
    result["breadth"] = [sum(indicators[k][d]["close"]>indicators[k][d]["ema10"] for k in STOCKS) for d in days]
    return result


def turns(bars):
    """Alternate warnings and repairs, without using forward returns to decide a transition."""
    ix = {k:metrics(bars[k]) for k in ("DRAM",*STOCKS)}
    weak = False
    for i,(d,*_) in enumerate(bars["DRAM"]):
        if d<FIRST or i<20:
            continue
        count = sum(ix[k][d]["close"]>ix[k][d]["ema10"] for k in STOCKS)
        t = ix["DRAM"][d]
        warn = count<=1 and t["close"]<min(t["ema10"],t["ema21"])
        repair = count>=3 and t["close"]>t["ema10"]
        if (not weak and warn) or (weak and repair):
            weak = not weak
            yield i,d,"weak" if weak else "repair",count


def outcomes(bars):
    rows = bars["DRAM"]
    for i,day,kind,count in turns(bars):
        price = rows[i+1][1] if i+1<len(rows) else None
        moves = [round(100*(rows[i+n][4]/price-1),2) if i+n<len(rows) else None for n in (5,10)]
        yield day,kind,count,round(price,2) if price else None,*moves


def report(bars):
    for k,rows in bars.items():
        dates = [r[0] for r in rows]
        ix = metrics(rows)
        months = []
        for n in range(5,13):
            sub = [r for r in rows if r[0].startswith(f"2026-{n:02}")]
            months.append(round(100*(sub[-1][4]/rows[dates.index(sub[0][0])-1][4]-1),2))
        print(k,"May-Dec %",months)
        if k in ("MU","DRAM"):
            print("EMA10 crossings and next open",
                  [(d[5:],x["cross"],round(x["close"],2),round(rows[i+1][1],2))
                   for i,d in enumerate(dates[:-1]) if d>=FIRST and (x:=ix[d])["cross"]])
    for item in outcomes(bars):
        print(*item)


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch",action="store_true")
    p.add_argument("--folder",type=Path,default=CACHE)
    p.add_argument("--output",type=Path,default=CACHE/"storage-cycle.json")
    args = p.parse_args()
    data = {}
    for name in (*US,*KOREA):
        if args.fetch:
            fetch(name,args.folder)
        data[name] = load(args.folder/(name+".json"))
    report(data)
    args.output.write_text(json.dumps(summary(data),separators=(",",":"),allow_nan=False)+"\n",encoding="utf-8")
