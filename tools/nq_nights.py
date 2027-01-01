"""Two time-aligned NQ endpoints, kept outside all ETF price and order paths."""
import argparse
import json
from pathlib import Path
import time
import urllib.request

import market

ROOT = Path(__file__).resolve().parents[1]/".kantu-local"/"fit"
FILE = "nights.json"


def window(day):
    # Both endpoints use the target US cash session's UTC offset, even on DST Mondays.
    start = market.session(day)[0]-48600
    return start, start+18000


def extract(bars, width, now, source):
    """Bar timestamps are starts. Only the endpoints matter, never interpolate either price."""
    starts, ends = {}, {}
    for stamp, o, c, volume in bars:
        stamp = int(stamp)
        day = market.day_of(stamp)
        start, end = window(day)
        if end > now or day.weekday() > 4 or not market.positive(volume):
            continue
        if stamp == start and market.positive(o):
            starts[str(day)] = o if str(day) not in starts else None
        if stamp+width == end and market.positive(c):
            ends[str(day)] = c if str(day) not in ends else None
    return {d: [o, ends[d], source] for d, o in starts.items() if o and ends.get(d)}


def parquet(folder):
    import duckdb  # Optional offline import only. The local service uses the standard library.
    series = duckdb.connect()
    try:
        rows = series.execute("""
            SELECT epoch(timestamp), open, close, volume FROM read_parquet(?)
            WHERE (hour(timestamp) IN (0,1) AND minute(timestamp)=0)
               OR (hour(timestamp) IN (4,5) AND minute(timestamp)=59)
            """, [(folder/"*.parquet").as_posix()]).fetchall()
    finally:
        series.close()
    return extract(rows, 60, time.time(), "NQ 1m")


def quotes(interval="5m", period="5d", now=None):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/NQ%3DF?range={period}&interval={interval}&includePrePost=true"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=10) as r:
        chart = json.load(r)["chart"]["result"][0]
    if chart["meta"]["symbol"] != "NQ=F":
        raise ValueError("Expected Nasdaq futures")
    if not chart.get("timestamp"):
        return {}  # A holiday response can carry metadata without any trades.
    q = chart["indicators"]["quote"][0]
    rows = zip(chart["timestamp"], q["open"], q["close"], q["volume"])
    # The free feed lags. A price marker alone doesn't prove the last bar has closed.
    through = min(now if now is not None else time.time(), chart["timestamp"][-1])
    return extract(rows, {"1h": 3600, "5m": 300}[interval], through, "NQ=F "+interval)


def read(folder=ROOT):
    file = folder/FILE
    return json.loads(file.read_bytes()) if file.exists() else {}


def save(folder, data):
    folder.mkdir(exist_ok=True, parents=True)
    tmp = folder/(FILE+".tmp")
    tmp.write_text(json.dumps(data, sort_keys=True, allow_nan=False), encoding="utf-8")
    tmp.replace(folder/FILE)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parquet", type=Path, help="NQ one-minute UTC files")
    parser.add_argument("--recent", action="store_true", help="extend with Yahoo Finance NQ=F")
    parser.add_argument("--folder", type=Path, default=ROOT)
    args = parser.parse_args()
    data = read(args.folder)
    if args.parquet:
        data.update(parquet(args.parquet))
    if args.recent:
        recent = quotes("1h", "2y")
        recent.update(quotes("5m", "60d"))
        for d, row in recent.items():
            if d not in data or data[d][2] == "NQ=F 1h":
                data[d] = row
    if not data:
        parser.error("No complete nights")
    save(args.folder, data)
    print(len(data), min(data), max(data), data[max(data)])
