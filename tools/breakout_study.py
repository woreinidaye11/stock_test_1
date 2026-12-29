"""Replay the breakout of tools/breakout.py: on its own funds, on others, before 2010, and in one account with the other rules.

python tools/breakout_study.py --fetch      downloads the public daily bars that are not there yet
Signals from prices without distributions, money with them. Bought at the stop price, sold at the next opening.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import statistics
import time
import urllib.request

import bounce
import bounce_study
import breakout
import classic
import classic_study
import market

FOLDER = bounce_study.FOLDER.with_name("breakout")
SINCE = "2010-03-31"
OTHERS = "TQQQ TECL UPRO TNA FAS ERX NUGT DPST NAIL RETL KORU EDC GUSH JNUG HIBL NVDL TSLL".split()
PLAIN = "SMH QQQ SPY IWM XLK XLF".split()       # three times their move stands in for a 3x fund before 2010
TWINS = dict(SOXL="SMH", LABU="XBI")            # traded more in the early years, so their opening prices are better
ERAS = (("2010-03-31", "2014-01-01"), ("2014-01-01", "2018-01-01"), ("2018-01-01", "2022-01-01"), ("2022-01-01", "9999"))


def fetch(folder, symbols):
    """(day, open, high, low, close, share of the close that is left once later distributions are taken off)"""
    folder.mkdir(parents=True, exist_ok=True)
    clock = market.market_clock(time.time())
    for symbol in symbols:
        path = folder/f"{symbol}.json"
        if path.exists() and json.loads(path.read_bytes())[-1][0] == breakout.settled(time.time()):
            continue
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?period1=0&period2={int(time.time())}&interval=1d"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
            doc = json.load(r)["chart"]["result"][0]
        quote, rows = doc["indicators"]["quote"][0], []
        for t, *prices, a in zip(doc["timestamp"], *(quote[k] for k in ("open", "high", "low", "close")), doc["indicators"]["adjclose"][0]["adjclose"]):
            day = datetime.fromtimestamp(t+doc["meta"]["gmtoffset"], timezone.utc).strftime("%Y-%m-%d")
            if None not in (*prices, a) and prices[3] and (day < clock["day"] or day == clock["day"] and not clock["open"]):
                rows.append((day, *prices, a/prices[3]))
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(rows, allow_nan=False), encoding="utf-8")
        temp.replace(path)
        time.sleep(1)


def load(folder, symbol, last="9999"):
    return [r for r in map(tuple, json.loads((folder/f"{symbol}.json").read_bytes())) if r[0] < last]


def trades(rows, cost, part=breakout.PART, fell=True, times=1, first=SINCE, last="9999"):
    """[(day bought, day sold, result)]. fell: only after a lower close, False only after the others, None always."""
    result = []
    for before, a, b, c in zip(rows, rows[1:], rows[2:], rows[3:]):
        if not first <= b[0] < last or fell is not None and (breakout.distance(before[4], a[2], a[3], a[4]) is not None) != fell:
            continue
        price = b[1]+part*(a[2]-a[3])
        if b[2] >= price:
            result.append((b[0], c[0], times*(c[1]*c[5]/(price*b[5])-1)-cost))
    return result


def signs(rows, cost, last="9999"):
    """The trades after a lower close, sorted by what is known at the opening: lower closes in a row, and an opening 3% under the last close."""
    falls, count = {}, 0
    for before, a in zip(rows, rows[1:]):
        count = count+1 if a[4] < before[4] else 0
        falls[a[0]] = count
    position, found = {r[0]: i for i, r in enumerate(rows)}, {}
    for trade in trades(rows, cost, last=last):
        i = position[trade[0]]
        many, low = falls[rows[i-1][0]] >= 2, rows[i][1] <= .97*rows[i-1][4]
        for name, true in (("two lower closes or more", many), ("one lower close", not many), ("opens 3% lower", low), ("does not", not low), ("both", many and low), ("neither", not many and not low)):
            if true:
                found.setdefault(name, []).append(trade)
    return found


def describe(results):
    values = [x for *_, x in results]
    if len(values) < 30:
        return dict(trades=len(values))
    mean, wins = statistics.mean(values), [x for x in values if x > 0]
    return dict(trades=len(values), won=round(len(wins)/len(values), 3), mean=round(mean, 4), t=round(mean/statistics.stdev(values)*len(values)**.5, 1),
                gain=round(statistics.mean(wins), 4), loss=round(statistics.mean(x for x in values if x <= 0), 4), worst=round(min(values), 3))


def nights(folder, funds=breakout.FUNDS, last="9999", part=breakout.PART):
    """day -> results of what was bought that day, for the account in classic_study.py"""
    found = {}
    for fund in funds:
        for day, _, result in trades(load(folder, fund, last), breakout.cost(fund), part):
            found.setdefault(day, []).append(result)
    return found


def run(folder, last="9999"):
    text = lambda rows: " ".join(f"{k} {v}" for k, v in describe(rows).items())
    print("After a lower close / after the others, sold at the next opening, costs taken off")
    for fund in (*breakout.FUNDS, *OTHERS):
        rows = load(folder, fund, last)
        print(f"  {fund:5}", text(trades(rows, breakout.cost(fund))), "/", text(trades(rows, breakout.cost(fund), fell=False)))
    for fund in breakout.FUNDS:
        rows = load(folder, fund, last)
        print(f"{fund} by period:", " | ".join(f"{a[:4]}: "+text(trades(rows, breakout.cost(fund), first=a, last=b)) for a, b in ERAS))
        twin = load(folder, TWINS[fund], last)
        print(f"  three times {TWINS[fund]}:", " | ".join(f"{a[:4]}: "+text(trades(twin, breakout.cost(fund), times=3, first=max(a, rows[0][0]), last=b)) for a, b in ERAS))
        print("  since 2018:", text(trades(rows, breakout.cost(fund), first="2018-01-01")), "| since 2024:", text(trades(rows, breakout.cost(fund), first="2024-01-01")))
        print("  other parts of the range:", " | ".join(f"{p}: "+text(trades(rows, breakout.cost(fund), part=p)) for p in (.3, .4, .6, .7, .8, 1.)))
        print("  bought at the opening after every lower close:", text(trades(rows, breakout.cost(fund), part=0)))
        for name, group in signs(rows, breakout.cost(fund), last).items():
            print(f"  {name}:", text(group))
        print("  costs of 0.4%:", text(trades(rows, .004)))
    print("Before 2010, three times the plain fund")
    for fund in PLAIN:
        rows = load(folder, fund)
        print(f"  {fund:4}", text(trades(rows, .001, times=3, first="1993", last=SINCE)), "/", text(trades(rows, .001, times=3, fell=False, first="1993", last=SINCE)))
    prices = bounce_study.load
    plain, funds = {n: prices(bounce_study.FOLDER, n, signal=True) for n in classic.PAIRS}, {n: prices(bounce_study.FOLDER, f) for n, f in classic.PAIRS.items()}
    dips = {n: (prices(bounce_study.FOLDER, n, signal=True), prices(bounce_study.FOLDER, f)) for n, f in bounce.PAIRS.items()}
    idle, signal, found = prices(bounce_study.FOLDER, "QQQ"), prices(bounce_study.FOLDER, "QQQ", signal=True), nights(folder, last=last)
    cash = {d: (1., 1.) for d in idle}
    print("One account, quarters with the running one. The dip rule takes its share first, the breakout a quarter a fund of what is free")
    for share in (1/2, 1/3, 1/4):
        for rest, name in ((idle, "rest in QQQ"), (cash, "rest in cash")):
            for use, extra in ((False, None), (False, found), (True, None), (True, found)):
                curve, _ = classic_study.account(plain, funds, dips, rest, signal, share, use, last=last, nights=extra)
                print(f"  dip {share:.0%}{', RSI 25' if use else ''}{', breakout' if extra else ''}, {name}:", classic_study.quarters(curve))
    curve, _ = classic_study.account(plain, funds, dips, cash, signal, 1/2, False, last=last, nights=nights(folder, last=last, part=0))
    print("  dip 50%, bought at the opening after every lower close instead, rest in cash:", classic_study.quarters(curve))
    for a, b in ERAS:
        print(f"  dip 50%, rest in QQQ, from {a[:4]}, mean quarter without and with the breakout:",
              *(classic_study.quarters(classic_study.account(plain, funds, dips, idle, signal, 1/2, False, a, min(b, last), nights=x)[0])["mean"] for x in (None, found)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--folder", type=Path, default=FOLDER)
    parser.add_argument("--last", default="9999", help="leave out this day and later ones")
    args = parser.parse_args()
    if args.fetch:
        fetch(args.folder, dict.fromkeys((*breakout.FUNDS, *OTHERS, *PLAIN, *TWINS.values())))
        needed = dict.fromkeys((*classic.PAIRS, *classic.PAIRS.values(), *bounce.PAIRS, *bounce.PAIRS.values()))
        bounce_study.fetch(bounce_study.FOLDER, [n for n in needed if not (bounce_study.FOLDER/f"{n}.json").exists()] or ["QQQ"])
    run(args.folder, args.last)
