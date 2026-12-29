"""What followed tops, rebounds and lows of chip and storage stocks since 1990. Offline, only for the storage review.

Every signal is read at a close and bought at the next opening, unless the text says otherwise. The names are listed
today, so companies that went under are missing and the numbers look better than they were.
"""
import argparse
from collections import deque
import json
from pathlib import Path
from statistics import mean, median, pstdev, quantiles
import math
import time
import urllib.request

import today

CACHE = Path(__file__).resolve().parents[1]/".kantu-local/order-flow/history"
NAMES = ("MU WDC STX NTAP HPQ INTC AMD NVDA TXN AMAT LRCX KLAC ADI MCHP QCOM AVGO MRVL ON SWKS TER ASML TSM NXPI MPWR "
         "ENTG COHU AMKR CRUS RMBS SMTC LSCC UCTT ACLS SLAB DIOD POWI").split()
SINCE, LAST = "1990", "2026-12-28"
HALF = 126          # sessions in half a year
MONTH = 22
OPEN, HIGH, LOW, CLOSE = 1, 2, 3, 4


def fetch(symbol, folder):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?period1=315532800&period2={int(time.time())}&interval=1d"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 Kantu/1.0"}), timeout=20) as stream:
        data = json.load(stream)["chart"]["result"][0]
    if data["meta"]["symbol"] != symbol or data["meta"]["dataGranularity"] != "1d":
        raise ValueError(symbol)
    price = data["indicators"]["quote"][0]
    rows = [[time.strftime("%Y-%m-%d", time.gmtime(t)), *(price[k][i] for k in ("open", "high", "low", "close"))]
            for i, t in enumerate(data["timestamp"])]
    folder.mkdir(exist_ok=True, parents=True)
    (folder/(symbol+".json")).write_text(json.dumps(rows), encoding="utf-8")


def load(path, last=LAST):
    return [r for r in json.loads(path.read_bytes()) if r[0] <= last and all(r[1:5])]


def place(values, n, better):
    """Index of the best value among the last n, for every day; None before there are n."""
    out, line = [], deque()
    for i, v in enumerate(values):
        while line and not better(values[line[-1]], v):
            line.pop()
        line.append(i)
        if line[0] <= i-n:
            line.popleft()
        out.append(line[0] if i >= n-1 else None)
    return out


class Stock:
    def __init__(self, rows):
        self.day = [r[0] for r in rows]
        self.open, self.high, self.low, self.close = ([r[k] for r in rows] for k in (OPEN, HIGH, LOW, CLOSE))
        self.line = {n: today.line(self.close, n) for n in (10, 21, 50)}
        self.top = place(self.close, HALF, lambda a, b: a > b)
        self.bottom = place(self.low, HALF, lambda a, b: a <= b)

    def __len__(self):
        return len(self.day)

    def later(self, i, n):
        """From the next opening to the close n sessions after the signal."""
        return self.close[i+n]/self.open[i+1]-1 if i+n < len(self) else None


def runs(s, gain, gap=60):
    """A half-year closing high after a rise of `gain` within 60 sessions."""
    last = -gap
    for i in range(HALF+4, len(s)-1):
        if s.day[i] >= SINCE and i-last >= gap and s.top[i] == i and s.close[i]/s.close[i-60]-1 >= gain:
            last = i
            yield i


def exits(s, n=None):
    """Bought after a rise of 60%, sold at the opening after the first close under the n-day line, or held for half a year."""
    for i in runs(s, .6):
        if i+HALF+1 >= len(s):
            continue
        out = i+HALF
        if n:
            out = next((j for j in range(i+1, i+HALF) if s.close[j] < s.line[n][j]), None)
        yield (s.close[i+HALF] if not n or out is None else s.open[out+1])/s.open[i+1]-1


def alarms(s, kind):
    """Warnings within three weeks of the high of a rise of 80%: how did the next month go?"""
    last = -MONTH
    for i in range(HALF+20, len(s)-1):
        if s.day[i] < SINCE or i-last < MONTH:
            continue
        rise = lambda a, b: max(s.close[j]/s.close[j-60]-1 for j in range(a, b)) >= .8
        if kind == "high":
            hit = s.top[i] == i and rise(i, i+1)
        elif kind == "crash":
            hit = s.close[i]/s.close[i-1]-1 <= -.08 and s.top[i-1] >= i-5 and rise(i-5, i)
        else:
            hit = s.close[i] < s.line[21][i] and s.close[i-1] >= s.line[21][i-1] and s.top[i] >= i-15 and rise(i-15, i+1)
        if hit:
            last = i
            yield s.day[i], s.later(i, MONTH)


def lows(s, kind):
    """First sign of a low after a fall of 35% or more: did the low hold?"""
    used = None
    for i in range(2*HALF+8, len(s)-1):
        j = s.bottom[i]
        if s.day[i] < SINCE or s.close[i] <= s.close[i-1] or not 1 <= i-j <= 40 or j == used:
            continue
        if s.low[j]/max(s.high[max(0, j-HALF):j+1])-1 > -.35:
            continue
        if kind == "jump":
            hit = i-j <= 3 and s.close[i]/s.close[i-1] >= 1.12
        elif kind == "higher":      # a bounce of 15%, a dip of 8% that stays above the low, then a close above the bounce
            p = max(range(j, i), key=lambda k: s.high[k])
            dip = min(s.low[p+1:i], default=0)
            hit = i-p >= 3 and s.high[p]/s.low[j] >= 1.15 and s.low[j] < dip <= .92*s.high[p] and s.close[i] > s.high[p]
        else:
            hit = s.close[i] > s.line[kind][i] and s.close[i-1] <= s.line[kind][i-1]
        if hit:
            used = j
            held = [min(s.low[i+1:i+1+n]) >= s.low[j] if i+n < len(s) else None for n in (MONTH, 60)]
            yield s.day[i], s.close[i]/s.low[j]-1, *held, s.later(i, MONTH)


def reached(s, i, top, low, n):
    """Which price trades first within n sessions: 1 above the top, 2 under the low (also when both happen on one day)."""
    for t in range(i+1, min(len(s), i+1+n)):
        if s.low[t] < low:
            return 2
        if s.high[t] > top:
            return 1
    return 0 if i+n < len(s) else None


def alike(s):
    """Like the end of December 2026: a fall of 40%, the low three to six weeks ago, 10-25% under the top of the bounce,
    15-30% above the low and under the 50-day line."""
    last = -MONTH
    for i in range(2*HALF+8, len(s)-1):
        j = s.bottom[i]
        if s.day[i] < SINCE or i-last < MONTH or s.close[i] >= s.line[50][i] or not 15 <= i-j <= 30:
            continue
        if s.low[j]/max(s.high[max(0, j-HALF):j+1])-1 > -.4:
            continue
        top = max(s.high[j:i+1])
        if .1 <= top/s.close[i]-1 <= .25 and .15 <= 1-s.low[j]/s.close[i] <= .3:
            last = i
            yield (s.day[i], *(s.close[i+n]/s.close[i]-1 if i+n < len(s) else None for n in (3, MONTH)),
                   *(reached(s, i, top, s.low[j], n) for n in (MONTH, 60)))


def lagging(lead, *others):
    """The leader closes at a 60-day high: how many of the others are 5% or more under theirs, and how did its month go?"""
    last = -10
    top, *tops = [place(s.close, 60, lambda a, b: a > b) for s in (lead, *others)]
    where = [{d: i for i, d in enumerate(s.day)} for s in others]
    for i in range(HALF, len(lead)-1):
        spots = [w.get(lead.day[i]) for w in where]
        if i-last < 10 or top[i] != i or any(j is None or t[j] is None for j, t in zip(spots, tops)):
            continue
        last = i
        yield sum(s.close[j] < .95*s.close[t[j]] for s, j, t in zip(others, spots, tops)), lead.later(i, MONTH)


def reach(closes, steps, share=.8416):
    """The middle 60% if the coming days move as much as the last 20. No direction, no forecast."""
    moves = [math.log(b/a) for a, b in zip(closes[-21:], closes[-20:])]
    return math.exp(share*pstdev(moves)*math.sqrt(steps))


def fits(s, steps):
    """How often the later close was inside that range. 60% would be right."""
    for i in range(400, len(s)-steps, max(steps//4, 3)):
        if s.day[i] >= SINCE:
            width = reach(s.close[i-20:i+1], steps)
            yield 1/width <= s.close[i+steps]/s.close[i] <= width


def whole(rows, k):
    return [r[k] for r in rows if r[k] is not None]


def percent(values):
    return round(100*mean(values), 1)


def report(stocks):
    flat = lambda study, *a: [x for s in stocks for x in study(s, *a)]
    span = lambda rows: f"n {len(rows)} months {len({r[0][:7] for r in rows})}"
    for n in (None, 10, 21, 50):
        r = flat(exits, n)
        print("after +60%,", f"sold under the {n}-day line" if n else "held for half a year", "| n", len(r), "mean", percent(r),
              "median", round(100*median(r), 1), "won", percent(x > 0 for x in r), "worst tenth", round(100*quantiles(r, n=10)[0], 1))
    for kind in ("high", "crash", "line"):
        r = flat(alarms, kind)
        later = whole(r, 1)
        print("alarm", kind, "|", span(r), "up a month later", percent(x > 0 for x in later), "median", round(100*median(later), 1))
    for kind in (10, "jump", 21, 50, "higher"):
        r = flat(lows, kind)
        print("low", kind, "|", span(r), "already above the low", round(100*median(whole(r, 1)), 1), "held 22/60 sessions",
              percent(whole(r, 2)), percent(whole(r, 3)), "a month later up", percent(x > 0 for x in whole(r, 4)),
              "median", round(100*median(whole(r, 4)), 1))
    r = flat(alike)
    print("like now |", span(r))
    for k, n in ((1, 3), (2, MONTH)):
        v = whole(r, k)
        q = quantiles(v, n=5, method="inclusive")
        print("  ", n, "sessions: up", percent(x > 0 for x in v), "median", round(100*median(v), 1), "middle 60%", round(100*q[0], 1), round(100*q[3], 1))
    for k, n in ((3, MONTH), (4, 60)):
        v = whole(r, k)
        print("  ", n, "sessions: top first", percent(x == 1 for x in v), "low first", percent(x == 2 for x in v), "neither", percent(x == 0 for x in v))
    r = [x for x in lagging(*stocks[:3]) if x[1] is not None]           # MU against WDC and STX
    for name, group in (("both hard-disk names kept up", [x[1] for x in r if not x[0]]), ("one or two lagged", [x[1] for x in r if x[0]])):
        print("Micron at a 60-day high,", name, "| n", len(group), "up a month later", percent(x > 0 for x in group))
    print("range of the last 20 days held", {n: percent(flat(fits, n)) for n in (3, MONTH)})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--folder", type=Path, default=CACHE)
    args = p.parse_args()
    if args.fetch:
        for name in NAMES:
            fetch(name, args.folder)
    report([Stock(load(args.folder/(name+".json"))) for name in NAMES])
