"""Writes quarter-data.js, the real SOXL days behind the short-term lessons on the practice page.

python tools/breakout_study.py --fetch     first, for the daily bars in .kantu-local/breakout
python tools/practice_data.py

Every price is in hundredths of a per cent from the close before, with distributions, so the page can hide the year.
r is the 2-day RSI of SMH in tenths, a says whether SMH closed over its 5-day average.
"""
import json
from datetime import date
from pathlib import Path

import bounce
import breakout_study

FIRST = "2014-01-02"        # the opening prices before are unreliable
BEFORE = 60                 # days of chart in front of the first question
TARGET = Path(__file__).resolve().parents[1]/"quarter-data.js"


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


if __name__ == "__main__":
    data = build(*(breakout_study.load(breakout_study.FOLDER, n) for n in ("SOXL", "SMH")))
    text = json.dumps(data, separators=(",", ":"))
    TARGET.write_text("/* SOXL 的真实日线，练一个季度用。由 tools/practice_data.py 生成，不用改 */\nwindow.KQ="+text+";\n", encoding="utf-8", newline="\n")
    print(len(data["o"]), "days from", data["from"], "in", len(text), "characters")
