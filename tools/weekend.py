"""Independent weekend sentiment sample. Never supplies equities, fills or signals."""
from contextlib import closing
from email.utils import parsedate_to_datetime
import json
import logging
import math
import sqlite3
from statistics import median
import time
import urllib.request

import setups


# Public, fixed single-stock universe. Keep indices, funds and commodities out of breadth.
STOCKS = tuple("""
TSLA NVDA HOOD INTC PLTR COIN META AAPL MSFT ORCL GOOGL AMZN AMD MU SNDK MSTR CRCL
NFLX COST LLY TSM RIVN BABA USAR CRWV GME HIMS DKNG LITE BX MRVL RKLB CBRS ZM EBAY
ARM SPCX ASML BB DELL IBM AVGO NOW NBIS WDC NOK BE QCOM AMAT GEV IREN NET CRWD RDDT
AAOI MRNA BMNR CVX LRCX UMC TWST GLW ACN TTWO ANT NU ICE MELI STX PANW SNOW SMCI
RBLX WULF COHR APP U
""".split())
INDICATORS = ("XYZ100", "SP500", "SMH", "SOXL", "SOXS", "TQQQ", "MUU", "BRENTOIL")
KEEP = set(STOCKS + INDICATORS)
MAX_AGE = 420
BENCHMARKS = ("SP500", "XYZ100", "SOXL", "SOXS", "MU", "BRENTOIL")
STEP = 300


def intervals(symbol, candles, end):
    """Compare only completed, traded five-minute contract bars at matching endpoints."""
    closes = {}
    for row in candles:
        t = row.get("t")
        if (row.get("s")!="xyz:"+symbol or row.get("i")!="5m" or type(t) is not int
                or t%(STEP*1000) or row.get("T")!=t+STEP*1000-1 or t//1000+STEP>end):
            continue
        try:
            c,v,n = float(row["c"]),float(row["v"]),int(row["n"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(c) and math.isfinite(v) and min(c,v,n)>0:
            closes[t//1000+STEP] = c
    if end not in closes:
        return None
    out = dict(symbol=symbol,end=end)
    for field, lag in (("five",300),("fifteen",900),("thirty",1800),("hour",3600)):
        if end-lag in closes:
            change = (closes[end]/closes[end-lag]-1)*100
            if math.isfinite(change):
                out[field] = round(change,2)
    return out


def tape(symbol, end):
    if symbol not in KEEP:
        return None
    data = dict(type="candleSnapshot", req=dict(coin="xyz:"+symbol,interval="5m",
                startTime=(end-3900)*1000, endTime=end*1000-1))
    req = urllib.request.Request("https://api.hyperliquid.xyz/info", json.dumps(data).encode(),
                                 {"Content-Type":"application/json"})
    try:
        with urllib.request.urlopen(req,timeout=5) as response:
            return intervals(symbol,json.loads(response.read(100_000)),end)
    except Exception as exc:
        logging.warning("Weekend %s bars: %s",symbol,type(exc).__name__)
    return None


def parse(payload):
    meta, contexts = payload
    if len(meta["universe"]) != len(contexts):
        raise ValueError("Inconsistent contract list")
    rows = {}
    for contract, ctx in zip(meta["universe"], contexts):
        name = contract["name"]
        if not name.startswith("xyz:") or name[4:] not in KEEP or contract.get("isDelisted"):
            continue
        try:
            mid, base, volume = (float(ctx[k]) for k in ("midPx", "prevDayPx", "dayNtlVlm"))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if all(math.isfinite(x) and x > 0 for x in (mid, base, volume)):
            change = 100*(mid/base-1)
            if math.isfinite(change):
                rows[name[4:]] = dict(mid=mid, change=round(change, 2))
    if not rows:
        raise ValueError("No quoted contracts")
    return rows


def fetch():
    # One anonymous public request. No user symbols, identifiers or order endpoints.
    request = urllib.request.Request("https://api.hyperliquid.xyz/info",
        b'{"type":"metaAndAssetCtxs","dex":"xyz"}', {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=6) as response:
            stamp = int(parsedate_to_datetime(response.headers["Date"]).timestamp())
            rows = parse(json.loads(response.read(1_000_000)))
            received = time.time()
            # HTTP Date is second-granular. Allow a small clock offset after
            # Windows resumes, but never archive a timestamp in our future.
            if -2 <= received-stamp <= 120:
                return min(stamp,int(received)), rows
            logging.warning("Weekend snapshot outside the time window")
    except Exception as exc:
        logging.warning("Weekend proxy: %s", type(exc).__name__)
    return None


def summary(stamp, rows, previous=None):
    changes = [rows[k]["change"] for k in STOCKS if k in rows]
    result = dict(asOf=stamp, count=len(changes), total=len(STOCKS),
                  down=sum(x < 0 for x in changes), up=sum(x > 0 for x in changes),
                  median=round(median(changes), 2) if changes else None,
                  rows={k: dict(v, stock=k in STOCKS) for k, v in rows.items()})
    result["themes"] = []
    for name, members in setups.THEMES.items():
        symbols = members.split()
        values = [rows[k]["change"] for k in symbols if k in STOCKS and k in rows]
        if len(values)>=3:
            result["themes"].append(dict(name=name, count=len(values), total=len(symbols),
                down=sum(x<0 for x in values), median=round(median(values), 2)))
    result["themes"].sort(key=lambda x:x["median"])
    if previous and 1800 <= stamp-previous[0] <= 2160:
        earlier, old = previous
        result["since"] = earlier
        for k, r in result["rows"].items():
            if k in old:
                r["recent"] = round(100*(r["mid"]/old[k]["mid"]-1), 2)
    return result


class Sample:
    def __init__(self, path):
        self.path = path
        self.latest = None
        self.ok = False

    def update(self, batch, close, tapes=()):
        self.ok = False
        if not batch or batch[0] <= close:
            return
        stamp, rows = batch
        try:
            with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS weekend(stamp INTEGER PRIMARY KEY, quotes TEXT)")
                db.execute("DELETE FROM weekend WHERE stamp<?", (stamp-7*86400,))
                db.execute("INSERT OR IGNORE INTO weekend VALUES (?,?)", (stamp, json.dumps(rows, allow_nan=False)))
                old = db.execute("SELECT stamp, quotes FROM weekend WHERE stamp BETWEEN ? AND ? "
                                 "ORDER BY stamp DESC LIMIT 1", (max(close, stamp-2160), stamp-1800)).fetchone()
                report = summary(stamp, rows, (old[0], json.loads(old[1])) if old else None)
        except (sqlite3.Error, KeyError, ValueError, TypeError, ZeroDivisionError):
            logging.exception("Cannot store weekend comparison")
            report = summary(stamp, rows)
        report["tapes"] = [t for t in tapes if t and 0<=stamp-t["end"]<=STEP+15 and t["end"]>close]
        self.latest = report
        self.ok = True

    def view(self, now, close):
        sample = self.latest
        if sample and close < sample["asOf"] <= now:
            return dict(sample, stale=not self.ok or now-sample["asOf"] > MAX_AGE)
