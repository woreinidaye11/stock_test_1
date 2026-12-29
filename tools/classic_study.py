"""Replay the classic rule by itself and in one account with the dip rule. Signals from closes without dividends, money with them.

python tools/classic_study.py --fetch      downloads the public daily bars that are not there yet, 14 besides those of bounce_study.py
"""
import argparse
import json
from pathlib import Path
import statistics

import bounce
import bounce_study
import breakout
import classic

FOLDER = bounce_study.FOLDER
SINCE = "2010-03-31"


def trades(plain, fund, first=SINCE, last="9999", fee=bounce_study.FEE):
    """(bought, sold, result) of every signal of one market, bought and sold at the next open of the fund."""
    days = sorted(plain)
    steps = classic.follow([plain[d][1] for d in days])
    result, paid = [], None
    for day, following, (act, _) in zip(days, days[1:], steps):
        if act == "buy" and first <= following < last and following in fund:
            paid = following
        elif act == "sell" and paid:
            if following in fund:
                result.append((paid, following, fund[following][0]*(1-fee)/(fund[paid][0]*(1+fee))-1))
            paid = None
    return result


def account(plain, funds, dips, idle, signal, share, use=True, first=SINCE, last="9999", fee=bounce_study.FEE, nights=None):
    """Value after every close. The dip rule takes its share first, then at most two classic trades use what is left.

    A classic trade is only opened on the evening of its signal, as on the page. The rest is in QQQ above its 200-day average.
    nights adds the breakouts of tools/breakout_study.py, as day -> results until the next opening. Their money is taken out of
    QQQ at the opening before, because the time of the breakout is not known from daily prices.
    """
    steps, values = {}, {}
    for name, (closes, _) in dips.items():
        days = sorted(closes)
        steps[name] = dict(zip(days, bounce.follow([closes[d][1] for d in days])))
    for name in plain if use else ():
        days = sorted(plain[name])
        series = [plain[name][d][1] for d in days]
        steps[name], values[name] = dict(zip(days, classic.follow(series))), dict(zip(days, classic.rsi(series)))
    up = dict(zip(sorted(signal), bounce.rising([signal[d][1] for d in sorted(signal)])))
    price = {**{n: f for n, (_, f) in dips.items()}, **funds}
    calendar = [d for d in sorted(set(idle).intersection(*(set(f) for _, f in dips.values()))) if first <= d < last]
    cash, held, rest, value, curve, results, night = 1., {}, 0., 1., [(calendar[0], 1.)], [], (0., 0.)
    for before, day in zip(calendar, calendar[1:]):
        cash, night = cash+sum(night), (0., 0.)
        for name in [n for n in held if steps[n][before][0] == "sell" and day in price[n]]:
            units, paid = held.pop(name)
            cash += units*price[name][day][0]*(1-fee)
            if name not in dips:
                results.append((name, day, price[name][day][0]*(1-fee)/(paid*(1+fee))-1))
        wanted = [(n, share) for n in dips if n not in held and steps[n][before][0] == "buy"]
        room = classic.MOST-sum(n not in dips for n in held)
        fresh = sorted((values[n][before], n) for n in values if n not in held and steps[n].get(before, "-")[0] == "buy" and day in price[n])
        wanted += [(n, classic.SHARE) for _, n in fresh[:max(0, room)]]
        keep, opening, needed = up.get(before, False), idle[day][0], sum(s for _, s in wanted)*value
        if rest and (not keep or needed > cash):
            units = min(rest, max(0., needed-cash)/(opening*(1-fee))) if keep else rest
            cash += units*opening*(1-fee)
            rest -= units
        for name, part in wanted:
            money = min(cash, part*value)
            if money > .02*value:
                held[name] = money/(price[name][day][0]*(1+fee)), price[name][day][0]
                cash -= money
        if nights and day in nights:
            each = min(breakout.SHARE*value, (cash+rest*opening*(1-fee))/len(nights[day]))
            needed = each*len(nights[day])
            rest -= max(0., needed-cash)/(opening*(1-fee))
            cash, night = max(0., cash-needed), (needed, each*sum(nights[day]))
        if keep and cash > 1e-9:
            rest, cash = rest+cash/(opening*(1+fee)), 0.
        value = cash+night[0]+rest*idle[day][1]+sum(units*price[n].get(day, (0, paid))[1] for n, (units, paid) in held.items())
        curve.append((day, value))
    return curve, results


def describe(results):
    values = sorted(r[-1] for r in results)
    wins = [x for x in values if x > 0]
    return dict(trades=len(values), won=round(len(wins)/len(values), 3), mean=round(statistics.mean(values), 4), gain=round(statistics.mean(wins), 4),
                loss=round(statistics.mean(x for x in values if x <= 0), 4), worst=[round(x, 3) for x in values[:5]])


def quarters(curve):
    results, high, deepest = list(bounce_study.ends(curve, bounce_study.quarter).values()), 0., 0.
    for _, value in curve:
        high = max(high, value)
        deepest = min(deepest, value/high-1)
    return dict(quarters=len(results), up=sum(x > 0 for x in results), mean=round(statistics.mean(results), 4), worst=round(min(results), 3), deepest=round(deepest, 3))


def run(folder, last="9999"):
    load = bounce_study.load
    plain, funds = {n: load(folder, n, signal=True) for n in classic.PAIRS}, {n: load(folder, f) for n, f in classic.PAIRS.items()}
    dips = {n: (load(folder, n, signal=True), load(folder, f)) for n, f in bounce.PAIRS.items()}
    idle, signal = load(folder, "QQQ"), load(folder, "QQQ", signal=True)
    found = {n: trades(plain[n], funds[n], last=last) for n in plain}
    report = dict(all_signals=describe([x for t in found.values() for x in t]), plain_funds_since_2000=describe(
        [x for n in plain for x in trades(plain[n], load(folder, n), "2000-04-01", last)]), by_market={classic.PAIRS[n]: describe(t) for n, t in found.items()}, account={})
    for share in (1/2, 1/3, 1/4):
        for use in (False, True):
            curve, results = account(plain, funds, dips, idle, signal, share, use, last=last)
            report["account"][f"{share:.0%} a fund"+(", with the classic rule" if use else "")] = dict(quarters(curve), **(dict(classic=describe(results)) if use else {}))
    for a, b in (("2010-03-31", "2015-01-01"), ("2015-01-01", "2020-01-01"), ("2020-01-01", "2024-01-01"), ("2024-01-01", last)):
        report["account"][f"50% a fund, {a[:4]} to {min(b, '2027')[:4]}, mean quarter without and with"] = [
            quarters(account(plain, funds, dips, idle, signal, 1/2, use, a, b)[0])["mean"] for use in (False, True)]
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--folder", type=Path, default=FOLDER)
    parser.add_argument("--last", default="9999", help="leave out this day and later ones")
    args = parser.parse_args()
    if args.fetch:
        bounce_study.fetch(args.folder, [*classic.PAIRS, *classic.PAIRS.values(), *bounce_study.SYMBOLS])
    print(json.dumps(run(args.folder, args.last), indent=2))
