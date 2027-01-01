"""Build a fixed table of closed, cost-adjusted trades for cash sizing. No downloads."""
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
import scan_rules
import today

ROOT = Path(__file__).resolve().parents[1]
FIRST, LAST = "2018-01-01", "2026-12-24"


def summarize(returns):
    return dict(n=len(returns), wins=sum(x > 0 for x in returns),
                mean=round(mean(returns), 8), worst=round(min(returns), 8),
                loss=round(mean(x for x in returns if x <= 0), 8) if min(returns) <= 0 else None)


def funds():
    """Use the prior close to gate TQQQ. Never include an unobserved exit."""
    read = lambda name, signal=False: {d: r for d, r in bounce_study.load(
        bounce_study.FOLDER, name, signal=signal).items() if d <= LAST}
    qqq = read('QQQ', True)
    days = sorted(qqq)
    closes = [qqq[d][1] for d in days]
    rising = bounce.rising(closes)
    strong = dict(zip(days, rising))
    for name in (*breakout.FUNDS, *breakout.EXTRA):
        rows = [r for r in breakout_study.load(breakout_study.FOLDER, name) if r[0] <= LAST]
        for before, prior, entry, sale in zip(rows, rows[1:], rows[2:], rows[3:]):
            if entry[0] < FIRST or (name in breakout.EXTRA and strong.get(prior[0], True)):
                continue
            step = breakout.distance(before[4], prior[2], prior[3], prior[4])
            if not step:
                continue
            price = breakout.level(entry[1], round(step, 4))
            if entry[2] >= price:
                yield 'breakout|' + name, sale[1]*sale[5]/(price*entry[5])-1-breakout.cost(name)
    for index, name in bounce.PAIRS.items():
        for _, _, net in bounce_study.trades(read(index, True), read(name), first=FIRST):
            yield 'bounce|' + name, net
    for index, name in bounce.INVERSE_FUNDS.items():
        plain, inverse = read(index, True), read(name)
        days = sorted(plain)
        closes = [plain[d][1] for d in days]
        for i, (action, held) in enumerate(bounce.inverse_steps(closes)[:-1]):
            if action == 'sell':
                entry, sale = days[i+1-held], days[i+1]
                if entry >= FIRST and entry in inverse and sale in inverse:
                    yield 'short|' + name, inverse[sale][0]/inverse[entry][0]*(1-bounce_study.FEE)**2-1
        for i, failed in enumerate(bounce.failed_rallies(closes)[:-2]):
            entry, sale = days[i+1], days[i+2]
            if failed and entry >= FIRST and entry in inverse and sale in inverse:
                yield 'failure|' + name, inverse[sale][0]/inverse[entry][0]-1-.002


def stocks(folder):
    """Fixed watch universe. Rank by the trailing 20 sessions on the signal date only."""
    amounts, trades = defaultdict(list), []
    for symbol in sorted(set(today.NAMES)-scan_rules.TWICE):
        with (folder / (symbol + '.csv')).open(encoding='utf-8') as f:
            rows = [(d, float(o), float(l), float(c), float(a)/float(c), float(v))
                    for d, o, _, l, c, a, v in list(csv.reader(f))[1:] if d <= LAST]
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
                _, opening, low, _, factor, _ = rows[j]
                # The scheduled open sale precedes any stop inside that bar.
                if actions[j-1][0] == 'sell':
                    received = opening*factor
                elif low*factor <= paid*.80:
                    received = min(opening*factor, paid*.80)
                else:
                    continue
                trades.append((day, symbol, received/paid-1-.002))
                break
    leaders = {d: {s for _, s in sorted(group, reverse=True)[:scan_rules.LARGE]}
               for d, group in amounts.items()}
    for day, symbol, net in trades:
        if symbol in leaders[day]:
            yield 'large|' + symbol, net


def build(folder):
    returns = defaultdict(list)
    for key, net in [*funds(), *stocks(folder)]:
        returns[key].append(net)
    return {'first': FIRST, 'last': LAST,
            'stats': {k: summarize(v) for k, v in sorted(returns.items())}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv_folder', type=Path)
    args = parser.parse_args()
    (ROOT / 'pick-history.json').write_text(json.dumps(build(args.csv_folder), indent=2) + '\n', encoding='utf-8')
