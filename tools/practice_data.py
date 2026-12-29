"""Writes the prices behind the short-term lessons on the practice page.

python tools/breakout_study.py --fetch     first, for the daily bars in .kantu-local/breakout
python tools/practice_data.py              quarter-data.js, real SOXL days
python tools/practice_data.py --night      night-data.js, five-minute bars of Nasdaq futures from the last two months

quarter-data.js: Every price is in hundredths of a per cent from the close before, with distributions, so the page can hide the year.
r is the 2-day RSI of SMH in tenths, a says whether SMH closed over its 5-day average.
"""
import argparse
import json
import math
from datetime import date, datetime, timezone
from pathlib import Path
import urllib.request

import bounce
import breakout_study
import market

FIRST = "2014-01-02"        # the opening prices before are unreliable
BEFORE = 60                 # days of chart in front of the first question
TARGET = Path(__file__).resolve().parents[1]/"quarter-data.js"
FUTURES = TARGET.with_name("night-data.js")
BARS, NIGHT = 264, 186      # five-minute bars from 18:00 to 16:00 in New York, and how many of them come before the US opening


def build(fund, index):
    """fund, index: rows of breakout_study.load."""
    plain = {r[0]: r[4] for r in index}
    days = sorted(plain)
    values = bounce.rsi([plain[d] for d in days])
    average = {d: sum(plain[x] for x in days[max(0, i-bounce.MEAN+1):i+1])/bounce.MEAN for i, d in enumerate(days)}
    strength = dict(zip(days, values))
    start = next(i for i, r in enumerate(fund) if r[0] >= FIRST)-BEFORE
    result, last = dict(from_=fund[start][0], first=BEFORE, gap=[], o=[], h=[], l=[], c=[], r=[], a=""), fund[start-1]
    for row in fund[start:]:
        if row[0] not in plain:
            raise ValueError("No price of the index on "+row[0])
        base = last[4]*last[5]
        for key, price in zip("ohlc", row[1:5]):
            result[key].append(round(1e4*(price*row[5]/base-1)))
        result["gap"].append((date.fromisoformat(row[0])-date.fromisoformat(last[0])).days if result["gap"] else 0)
        value = round(10*strength[row[0]])
        result["r"].append(min(value, 10*bounce.LOW-1) if strength[row[0]] < bounce.LOW else value)      # rounding must not undo a signal
        result["a"] += "1" if plain[row[0]] > average[row[0]] else "0"
        last = row
    result["from"] = result.pop("from_")
    return result


def nights(rows):
    """rows: (time, open, high, low, close) of five-minute bars. Whole futures days only, a bar without a trade stands still.

    Prices are in quarter points. A bar is its opening against the close before, its close against its opening, and both shadows.
    """
    by_time, result = {r[0]: r[1:] for r in rows}, []
    for day in sorted({market.day_of(r[0]) for r in rows}):
        opening, close = market.session(day)
        first = opening-NIGHT*300
        times = [first+300*i for i in range(BARS)]
        if first not in by_time or close-opening != 390*60 or sum(t in by_time for t in times) < BARS-8:
            continue
        last = start = round(4*by_time[first][0])
        bars = []
        for t in times:
            o, h, l, c = (round(4*x) for x in by_time[t]) if t in by_time else (last,)*4
            bars += [o-last, c-o, h-max(o, c), min(o, c)-l]
            last = c
        result.append(dict(t=first, p=start, b=bars))
    return result


def fetch_nights():
    url = "https://query1.finance.yahoo.com/v8/finance/chart/NQ%3DF?range=60d&interval=5m&includePrePost=true"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
        doc = json.load(r)["chart"]["result"][0]
    quote = doc["indicators"]["quote"][0]
    rows = zip(doc["timestamp"], *(quote[k] for k in ("open", "high", "low", "close")))
    return [r for r in rows if all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in r) and not r[0] % 300]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--night", action="store_true")
    if parser.parse_args().night:
        found = nights(fetch_nights())
        FUTURES.write_text("/* 纳指期货最近两个月的真实五分钟线，练一晚用。由 tools/practice_data.py --night 生成，不用改 */\nwindow.KN="+json.dumps(found, separators=(",", ":"))+";\n",
                           encoding="utf-8", newline="\n")
        print(len(found), "nights", *(datetime.fromtimestamp(found[i]["t"], timezone.utc) for i in (0, -1)), FUTURES.stat().st_size, "bytes")
        raise SystemExit
    data = build(*(breakout_study.load(breakout_study.FOLDER, n) for n in ("SOXL", "SMH")))
    text = json.dumps(data, separators=(",", ":"))
    TARGET.write_text("/* SOXL 的真实日线，练一个季度用。由 tools/practice_data.py 生成，不用改 */\nwindow.KQ="+text+";\n", encoding="utf-8", newline="\n")
    print(len(data["o"]), "days from", data["from"], "in", len(text), "characters")
