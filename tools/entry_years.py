"""The intraday entries of entry_lab.py on years of minutes instead of the 59 days of entry_lab_study.py: five 3x funds, 2018 to March 2026.

python tools/entry_years.py       needs the minute archives in .kantu-local/watching and .kantu-local/vwap, and depth_study.py --fetch

QQQ is the market. Where its minutes are missing, Nasdaq futures take its place, with their price at 16:00 as the last close.
"""
import csv
import json
from collections import defaultdict
from datetime import date
from statistics import mean, stdev

import depth_study
import entry_lab as lab
import market
import watching_study as tape

FUNDS = ("SOXL", "TQQQ", "LABU", "TECL", "TNA")
ARCHIVE = tape.ROOT.with_name("vwap")
STEP = lab.STEP


def add(bars, t, o, h, l, c, v):
    old = bars.get(t)
    bars[t] = (old[0], max(old[1], h), min(old[2], l), c, old[4]+v) if old else (o, h, l, c, v)


def fund(symbol):
    """day -> five-minute bars of the regular session, for days with most of their minutes"""
    days = {}
    for day, minutes in tape.sessions(tape.read_bars(tape.ROOT, symbol, 1)):
        if len(minutes) > 150:
            start, bars = market.session(date.fromisoformat(day))[0], {}
            for minute, *values in minutes.values():
                add(bars, start+minute//5*STEP, *values)
            days[day] = bars
    return days


def index(symbol):
    days = defaultdict(dict)
    with (ARCHIVE/f"{symbol}.csv").open(encoding="utf-8") as lines:
        for stamp, *values in csv.reader(lines):
            t = int(float(stamp))
            add(days[str(market.day_of(t))], t//STEP*STEP, *map(float, values))
    result = {}
    for day, bars in days.items():
        start, end = market.session(date.fromisoformat(day))
        result[day] = {t: b for t, b in bars.items() if start <= t < end}
    return result


def previous(days, day, calendar, place):
    """The last price of the session before. None when that session is not in the archive."""
    bars = days.get(calendar[place[day]-1]) if place.get(day) else None
    return bars[max(bars)][3] if bars else None


def first(symbol, day, bars, proxy, sector, closes):
    """style -> what the first setup of the day led to. closes: last closes of the fund, the market and the sector."""
    start, end = market.session(date.fromisoformat(day))
    read = lambda own, last: lab.readings(dict(daily=dict(prev=last), bars=own), start, start+7200) if own and last else {}
    x, q, s = read(bars, closes[0]), read(proxy, closes[1]), read(sector, closes[2])
    found = {}
    for at in range(start+4*STEP, start+7201, STEP):
        if at not in x or at not in q:
            continue
        up, down = q[at]["move"] > 0 and q[at]["above"], q[at]["move"] < 0 and not q[at]["above"]
        for row in lab.setups(symbol, x[at], q[at], s.get(at), True):
            styles = [row["style"]]+["adaptive"]*(down if row["style"] == "short" else up)
            for style in styles:
                if style not in found:
                    found[style] = lab.outcome(dict(row, at=at), bars, end)
    return found


def text(rows):
    values = [x for _, x in rows]
    if len(values) < 15:
        return f"{len(values)} trades"
    days = defaultdict(list)
    for day, x in rows:
        days[day].append(x)
    means = [mean(v) for v in days.values()]
    return f"{len(values):5} trades, {sum(x > 0 for x in values)/len(values):.0%} won, mean {mean(values):+.3%}, t {mean(means)/stdev(means)*len(means)**.5:+.1f} by day"


def run():
    qqq, futures, chips = index("QQQ"), index("NQ"), index("SOXX")
    calendar = [r[0] for r in json.loads((depth_study.FOLDER/"QQQ.json").read_bytes())]
    place, found = {d: i for i, d in enumerate(calendar)}, defaultdict(list)
    for symbol in FUNDS:
        days = fund(symbol)
        for day, bars in days.items():
            start = market.session(date.fromisoformat(day))[0]
            proxy = qqq if start in qqq.get(day, {}) and previous(qqq, day, calendar, place) else futures
            last = previous(days, day, calendar, place)
            if start not in bars or not last or not .6 < bars[start][0]/last < 1.6:         # a split, or no session before it
                continue
            closes = last, previous(proxy, day, calendar, place), previous(chips, day, calendar, place)
            for style, result in first(symbol, day, bars, proxy.get(day), chips.get(day) if symbol == "SOXL" else None, closes).items():
                if "net" in result:
                    found[style].append((symbol, day, result["net"]))
    for style, name in lab.STYLES.items():
        rows = found[style]
        print(name, text([(d, x) for _, d, x in rows]))
        for symbol in FUNDS:
            print("  ", symbol, text([(d, x) for s, d, x in rows if s == symbol]))
        print("   to 2021", text([(d, x) for _, d, x in rows if d < "2022"]), "| later", text([(d, x) for _, d, x in rows if d >= "2022"]))


if __name__ == "__main__":
    run()
