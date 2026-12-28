"""Rebuild observations from real, completed bars in a separate replay namespace."""
import argparse
from datetime import date
import json
from pathlib import Path
import time

import backtest
from journal import Journal, close_time
import market
import overnight
import setups
import today


LOCAL = Path(__file__).resolve().parents[1] / ".kantu-local"


def replay_days(book, folder, names):
    # Use the dated snapshot and the project calendar for 2026.
    benchmark = [r[0] for r in backtest.history(folder/"QQQ.csv") if r[0].startswith("2026-")]
    if not benchmark:
        raise ValueError("No 2026 sessions in QQQ.csv")
    for name in names:
        path = folder/(name+".csv")
        if path.is_file():
            bars = [b[:6] for b in backtest.history(path) if b[0] <= benchmark[-1]]
            source = "日线 CSV"
        elif name in setups.FUNDS:
            bars = [(str(market.day_of(t)), *vals) for t, *vals in
                    market.candles(market.fetch(name, "1d", "2y")) if str(market.day_of(t)) <= benchmark[-1]]
            source = "Yahoo Finance"
        else:
            raise ValueError(f"Missing {path.name}")
        data = today.study(bars)
        nine = today.line(data[1], 9)
        signals = {b[0]: setups.daily(data, i, nine) for i, b in enumerate(bars)
                   if b[0] >= benchmark[0] and i >= 130}
        book.days(name, [b for b in bars if b[0] >= benchmark[0]], signals, "replay", source)
    return dict(start=benchmark[0], end=benchmark[-1], symbols=len(names))


def minutes(book, name, sip_date=None):
    now = int(time.time())
    if sip_date:
        if not overnight.enabled():
            raise ValueError("Alpaca market-data environment variables are missing")
        start, end = market.session(sip_date)
        if today.shut(sip_date) or now < end+900:
            raise ValueError("Choose a completed trading day at least 15 minutes old")
        values = overnight.history(name, start, end-1, now)
        source = "Alpaca SIP"
    else:
        values = list(market.candles(market.fetch(name, "1m", "5d")))
        source = "Yahoo Finance"
    sessions = {}
    for b in values:
        day = market.day_of(b[0])
        start, end = market.session(day)
        if not today.shut(day) and start <= b[0] < end <= now and b[0]%60 == 0:
            sessions.setdefault(str(day), {})[b[0]] = b
    if not sessions:
        raise ValueError("No completed sessions returned for "+name)
    for day, rows in sessions.items():
        bars = [rows[k] for k in sorted(rows)]
        book.minutes(name, day, "regular", bars, close_time(day), 0, "replay", source)
    return dict(first=min(sessions), last=max(sessions), days=len(sessions),
                bars=sum(len(rows) for rows in sessions.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=backtest.CACHE)
    parser.add_argument("--db", type=Path, default=LOCAL/"signals.sqlite3")
    parser.add_argument("--minutes-only", action="store_true")
    parser.add_argument("--symbols", nargs="+", help="Minute replay tickers, defaults to local watchlist")
    parser.add_argument("--sip-date", type=date.fromisoformat, help="Use one delayed Alpaca SIP date for minutes")
    args = parser.parse_args()
    if not args.minutes_only and not (args.data/"QQQ.csv").is_file():
        parser.error("Use python tools/backtest.py --fetch or provide --data DIR")
    if args.sip_date and not overnight.enabled():
        parser.error("Alpaca market-data credentials unavailable. Omit --sip-date for Yahoo Finance.")
    watch = LOCAL/"watchlist.json"
    names = args.symbols or (json.loads(watch.read_bytes()) if watch.exists() else market.DEFAULT)
    names = market.symbols(names, max(1, len(names)))
    args.db.parent.mkdir(parents=True, exist_ok=True)
    book = Journal(args.db)
    info = {}
    if not args.minutes_only:
        info["daily"] = replay_days(book, args.data, [*today.NAMES, *setups.FUNDS])
    info["minutes"] = {}
    for name in names:
        info["minutes"][name] = minutes(book, name, args.sip_date)
    info["stats"] = {frame: book.report("replay", frame)["stats"] for frame in ("1d", "1m", "5m")}
    print(json.dumps(info, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
