"""Optional data preparation for vwap_study. Only derived local files are created."""
import argparse
from pathlib import Path
import time

import market

ROOT = Path(__file__).resolve().parents[1]/".kantu-local"/"vwap"
ETF = ("QQQ", "TQQQ", "SQQQ")
CHIPS = ("SOXX", "SOXL", "SOXS")
PUBLIC = "https://huggingface.co/datasets/mito0o852/OHLCV-1m/resolve/main/data/ohlcv_{}.parquet"


def connection():
    import duckdb
    db = duckdb.connect()
    db.execute("SET threads=2; SET enable_progress_bar=false; SET TimeZone='UTC'")
    return db


def months():
    # Fixed sampling scheme, independent of returns. Preserve the first month of each quarter.
    return [f"{year}-{month:02}" for year in range(2018, 2027) for month in range(1, 13)
            if (year >= 2025 or month in (1, 4, 7, 10)) and (year, month) <= (2026, 3)]


def download(folder, labels):
    db = connection()
    folder.mkdir(parents=True, exist_ok=True)
    db.execute("LOAD httpfs; SET http_retries=1; SET http_timeout=20")
    for key in labels:
        target = folder/(key+".parquet")
        if target.exists():
            continue
        temp = target.with_suffix(".part")
        try:
            db.execute("""COPY (SELECT ticker,epoch(timestamp)::BIGINT AS t,open o,high h,low l,close c,volume v
                FROM read_parquet(?) WHERE ticker IN ('QQQ','TQQQ','SQQQ') AND volume>0 ORDER BY ticker,t)
                TO '{path}' (FORMAT parquet)""".format(path=temp.as_posix().replace("'", "''")), [PUBLIC.format(key)])
            counts = dict(db.execute("SELECT ticker,count(*) FROM read_parquet(?) GROUP BY ticker", [str(temp)]).fetchall())
            if not all(counts.get(s, 0) >= 390 for s in ETF):
                raise ValueError("Incomplete month "+key)
            temp.replace(target)
            print(key, counts, flush=True)
        except Exception as e:
            print(key, "unavailable", type(e).__name__, flush=True)
            if "429" in str(e):
                raise RuntimeError("Provider limited the download. Resume later.") from None
        time.sleep(2)
    db.close()


def export(folder, nq=None, chips=None):
    db = connection()
    labels = {p.stem for p in (folder/"etf").glob("*.parquet")}
    files = [str(folder/"etf"/(m+".parquet")) for m in months() if m in labels]
    print("ETF months", len(files), "missing", sorted(set(months())-labels))
    for name in (*ETF, "NQ", *(CHIPS if chips else ())):
        if name == "NQ":
            if not nq:
                continue
            select = "SELECT epoch(timestamp)::BIGINT AS t,open o,high h,low l,close c,volume v FROM read_parquet(?)"
            args = [(nq/"*.parquet").as_posix()]
        else:
            paths = [str(chips/"*.parquet")] if name in CHIPS else files
            if not paths:
                continue
            select = "SELECT t,o,h,l,c,v FROM read_parquet(?) WHERE ticker=?"
            args = [paths, name]
        out = folder/(name+".csv")
        temp = out.with_suffix(".tmp")
        db.execute("""COPY (SELECT t,o,h,l,c,v FROM ({select})
                WHERE CAST(timezone('America/New_York',to_timestamp(t)) AS TIME) >= TIME '09:30'
                  AND CAST(timezone('America/New_York',to_timestamp(t)) AS TIME) < TIME '16:00'
                ORDER BY t) TO '{out}' (FORMAT csv, HEADER false)""".format(
                    select=select, out=temp.as_posix().replace("'", "''")), args)
        temp.replace(out)
    db.close()


def recent(folder, names=ETF):
    """Use direct Yahoo bars. Drop the quote marker and any unfinished session."""
    import csv
    for interval, period in (("1m", "7d"), ("5m", "60d")):
        path = folder/interval
        path.mkdir(parents=True, exist_ok=True)
        for symbol in names:
            bars = market.candles(market.fetch(symbol, interval, period))
            rows = []
            for bar in bars:
                start, end = market.session(market.day_of(bar[0]))
                if start <= bar[0] < end <= time.time() and bar[0] % 60 == 0:
                    rows.append(bar)
            if not rows:
                raise ValueError("No complete data for "+symbol)
            with (path/(symbol+".csv")).open("w", newline="", encoding="utf-8") as file:
                csv.writer(file).writerows(rows)
            print(symbol, interval, len(rows), market.day_of(rows[0][0]), market.day_of(rows[-1][0]))


def daily(folder):
    import bounce_study
    import breakout_study
    bounce_study.fetch(folder/"daily", [*ETF, *CHIPS, "SMH", "^IRX"])
    breakout_study.fetch(folder/"levels", ["SMH", "IWM", "SOXL", "LABU"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=ROOT)
    parser.add_argument("--download", action="store_true", help="download the selected months using DuckDB httpfs")
    parser.add_argument("--export", action="store_true", help="make regular-session CSV files from local parquet")
    parser.add_argument("--nq", type=Path, help="optional folder of annual NQ minute files with UTC timestamp")
    parser.add_argument("--chips", type=Path, help="optional folder of SOXX/SOXL/SOXS monthly ticker,t,o,h,l,c,v files")
    parser.add_argument("--recent", action="store_true", help="refresh Yahoo 7-day and 60-day samples")
    parser.add_argument("--daily", action="store_true", help="refresh daily prices for both studies")
    args = parser.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    if args.recent:
        recent(args.folder, ETF+CHIPS if args.chips else ETF)
    if args.daily:
        daily(args.folder)
    if args.download:
        download(args.folder/"etf", months())
    if args.export:
        export(args.folder, args.nq, args.chips)
