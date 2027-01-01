"""Build a fixed table of closed, cost-adjusted trades for cash sizing. No downloads.

`stats` has every rule since 2018. `markets` has the same rules apart for days on which QQQ was over its 200-day average and
for the others, the funds since 2010, and the large stocks as one rule that buys a single one a day: those over their own 200-day
average first, and among them the most traded. The large stocks of `markets` are the 20 most traded of the whole US market on
each day, delisted ones included: today's watchlist only has the names that did well, which made this rule look better than the
funds. In a weak market they are sold as the alerts say: half at the planned sale when
it is a gain, the rest under a stop that follows the best price (tools/picks.py, docs/trailing.md). `stats` sells everything.
"""
import argparse
import csv
from collections import defaultdict
import json
from pathlib import Path
from statistics import mean

import bounce
import bounce_study
import breakout
import breakout_study
import picks
import scan_rules
import today

ROOT = Path(__file__).resolve().parents[1]
FIRST, LAST = "2018-01-01", "2026-12-24"
FUNDS_FIRST = "2010-04-01"


def summarize(returns):
    return dict(n=len(returns), wins=sum(x > 0 for x in returns),
                mean=round(mean(returns), 8), worst=round(min(returns), 8),
                loss=round(mean(x for x in returns if x <= 0), 8) if min(returns) <= 0 else None)


def half_runs(bars, i, paid):
    """The result when half is sold at the opening of bar i and the rest trailed. bars: (opening, high, low, close), all adjusted.
    Without an end in the data the last close counts."""
    opening = bars[i][0]
    if opening <= paid:
        return opening/paid-1
    guard, peak, price = max(paid, opening*(1-picks.TRAIL)), opening, None
    for n, (o, high, low, close) in enumerate(bars[i:i+picks.RUN_MOST+1]):
        if n and (o <= guard or n == picks.RUN_MOST):
            price = o
        elif low <= guard:
            price = guard
        if price:
            break
        peak = max(peak, high)
        guard = max(guard, peak*(1-picks.TRAIL))
    return .5*(opening/paid-1)+.5*((price or close)/paid-1)


def funds(first=FIRST, trail=False):
    """(key, net result, was the market weak at the signal). Use the prior close to gate TQQQ. Never include an unobserved exit."""
    read = lambda name, signal=False: {d: r for d, r in bounce_study.load(
        bounce_study.FOLDER, name, signal=signal).items() if d <= LAST}
    qqq = read('QQQ', True)
    days = sorted(qqq)
    closes = [qqq[d][1] for d in days]
    rising = bounce.rising(closes)
    strong = dict(zip(days, rising))
    weak_before = {d: not strong[p] for p, d in zip(days, days[1:])}
    tapes = {n: [r for r in breakout_study.load(breakout_study.FOLDER, n) if r[0] <= LAST] for n in (*breakout.FUNDS, *breakout.EXTRA)}
    prices = {n: [tuple(x*r[5] for x in r[1:5]) for r in rows] for n, rows in tapes.items()}
    place = {n: {r[0]: i for i, r in enumerate(rows)} for n, rows in tapes.items()}
    for name in (*breakout.FUNDS, *breakout.EXTRA):
        rows = tapes[name]
        for before, prior, entry, sale in zip(rows, rows[1:], rows[2:], rows[3:]):
            weak = not strong.get(prior[0], False)
            if entry[0] < first or (name in breakout.EXTRA and strong.get(prior[0], True)):
                continue
            step = breakout.distance(before[4], prior[2], prior[3], prior[4])
            if not step:
                continue
            price = breakout.level(entry[1], round(step, 4))
            if entry[2] >= price:
                gain = half_runs(prices[name], place[name][sale[0]], price*entry[5]) if trail and weak else sale[1]*sale[5]/(price*entry[5])-1
                yield 'breakout|' + name, gain-breakout.cost(name), weak
    for index, name in bounce.PAIRS.items():
        for entry, sale, net in bounce_study.trades(read(index, True), read(name), first=first):
            weak, at = weak_before.get(entry, True), place.get(name, {})
            if trail and weak and entry in at and sale in at:
                net = half_runs(prices[name], at[sale], prices[name][at[entry]][0])-2*bounce_study.FEE
            yield 'bounce|' + name, net, weak
    for index, name in bounce.INVERSE_FUNDS.items():
        plain, inverse = read(index, True), read(name)
        days = sorted(plain)
        closes = [plain[d][1] for d in days]
        for i, (action, held) in enumerate(bounce.inverse_steps(closes)[:-1]):
            if action == 'sell':
                entry, sale = days[i+1-held], days[i+1]
                if entry >= first and entry in inverse and sale in inverse:
                    yield 'short|' + name, inverse[sale][0]/inverse[entry][0]*(1-bounce_study.FEE)**2-1, weak_before.get(entry, True)
        for i, failed in enumerate(bounce.failed_rallies(closes)[:-2]):
            entry, sale = days[i+1], days[i+2]
            if failed and entry >= first and entry in inverse and sale in inverse:
                yield 'failure|' + name, inverse[sale][0]/inverse[entry][0]-1-.002, weak_before.get(entry, True)


def weak_days():
    rows = bounce_study.load(bounce_study.FOLDER, 'QQQ', signal=True)
    days = sorted(rows)
    return {d: not up for d, up in zip(days, bounce.rising([rows[d][1] for d in days]))}


def stocks(folder, trail=None, names=None):
    """Rank by the trailing 20 sessions on the signal date only. names: the watchlist without them. trail: days on which half runs on."""
    amounts, trades = defaultdict(list), []
    for symbol in names or sorted(set(today.NAMES)-scan_rules.TWICE):
        with (folder / (symbol + '.csv')).open(encoding='utf-8') as f:
            rows = [(d, float(o), float(l), float(c), float(a)/float(c), float(v), float(h))
                    for d, o, h, l, c, a, v in list(csv.reader(f))[1:] if d <= LAST]
        bars = [tuple(x*r[4] for x in (r[1], r[6], r[2], r[3])) for r in rows]
        actions = bounce.follow([r[3] for r in rows])
        for i in range(130, len(rows)-1):
            day = rows[i][0]
            if rows[i+1][0] < FIRST:
                continue
            amounts[day].append((sum(r[3]*r[5] for r in rows[i-19:i+1]), symbol))
            if actions[i][0] != 'buy':
                continue
            paid = rows[i+1][1]*rows[i+1][4]
            for j in range(i+1, len(rows)):
                _, opening, low, _, factor, *_ = rows[j]
                # The scheduled open sale precedes any stop inside that bar.
                if actions[j-1][0] == 'sell':
                    received = paid*(1+half_runs(bars, j, paid)) if trail and trail.get(day, True) else opening*factor
                elif low*factor <= paid*.80:
                    received = min(opening*factor, paid*.80)
                else:
                    continue
                trades.append((day, symbol, received/paid-1-.002, rows[i][3] > mean(r[3] for r in rows[max(0, i-199):i+1])))
                break
    leaders = {d: [s for _, s in sorted(group, reverse=True)[:scan_rules.LARGE]]
               for d, group in amounts.items()}
    for day, symbol, net, above in trades:
        if symbol in leaders[day]:
            yield day, not above, leaders[day].index(symbol), symbol, net


def build(folder, market):
    returns, markets = defaultdict(list), {'weak': defaultdict(list), 'calm': defaultdict(list)}
    for key, net, _ in funds():
        returns[key].append(net)
    for key, net, weak in funds(FUNDS_FIRST, trail=True):
        markets['weak' if weak else 'calm'][key].append(net)
    weak, seen = weak_days(), set()
    for *_, symbol, net in sorted(stocks(folder)):
        returns['large|' + symbol].append(net)
    names = sorted(p.stem for p in market.glob('*.csv'))
    for day, *_, net in sorted(stocks(market, weak, names)):
        if day not in seen:
            seen.add(day)
            markets['weak' if weak.get(day, True) else 'calm']['large|*'].append(net)
    table = lambda group: {k: summarize(v) for k, v in sorted(group.items())}
    return {'first': FIRST, 'last': LAST, 'fundsFirst': FUNDS_FIRST, 'largeFirst': min(seen), 'largeLast': max(seen), 'stats': table(returns),
            'markets': {k: table(v) for k, v in markets.items()}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv_folder', type=Path)
    parser.add_argument('market_folder', type=Path, help='the same files for every stock that was among the most traded')
    args = parser.parse_args()
    (ROOT / 'pick-history.json').write_text(json.dumps(build(args.csv_folder, args.market_folder), indent=2) + '\n', encoding='utf-8')
