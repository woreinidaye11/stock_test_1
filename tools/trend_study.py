"""Replay the morning trend on one-minute bars, with the functions the dashboard uses.

Input are CSV files without a header: epoch seconds, open, high, low, close, volume. Without --up and --down the two 3x
funds are modelled on the index. The order is filled at the open of the minute after the check, the stop when the index
trades at its opening price again. Purchases and sales cost 0.02% each, a stop another 0.02%.
"""
import argparse
from datetime import date
import json
from pathlib import Path
import statistics

import bounce
import bounce_study
import confirm_study
import market
import trend
from quiet_hours import quiet


def replay(index, up=None, down=None, wait=0, checks=len(trend.CHECKS), awake=False):
    """Replay all checks or a prefix. In awake mode skip checks and delayed entries during quiet hours."""
    if not 1 <= checks <= len(trend.CHECKS) or not 0 <= wait < 390-trend.CHECKS[checks-1]//60:
        raise ValueError("Invalid number of checks or entry delay")
    rows, history, before = [], [], None
    for day in sorted(index):
        bars = index[day]
        if len(bars) != 390:                        # a shortened session gives no signal, but its close counts
            before = bars[-1][4]
            continue
        move, last, before = trend.usual(history), before, bars[-1][4]
        history.append([bars[0][1], *(bars[c//60-1][4] for c in trend.CHECKS)])
        if not move or not last or abs(bars[0][1]/last-1) > .08:
            continue
        opening, averages = bars[0][1], confirm_study.averages(bars)
        for k, c in enumerate(trend.CHECKS[:checks]):
            i = c//60
            if awake and quiet(bars[i][0]):
                continue
            lower, upper = trend.edges(opening, last, move[k])
            direction = trend.side(bars[i-1][4], averages[i-1], lower, upper)
            if not direction:
                continue
            i += wait
            if awake and quiet(bars[i][0]):
                break
            fund = up and (up if direction > 0 else down).get(day)
            if up and (not fund or len(fund) != 390) or direction*(bars[i][1]-opening) <= 0:
                break
            price = (lambda j, level: fund[j][4] if level is not None else fund[j][1]) if fund else None
            paid = fund[i][1] if fund else trend.worth(bars[i][1], last, direction)
            stop = paid*trend.worth(opening, last, direction)/trend.worth(bars[i][1], last, direction)
            hit = next((j for j in range(i, 390) if (bars[j][3] <= opening if direction > 0 else bars[j][2] >= opening)), None)
            if hit is None:
                sold = (fund[-1][4] if fund else trend.worth(bars[-1][4], last, direction))*(1-trend.FEE)
            else:
                level = opening if hit == i else (min if direction > 0 else max)(bars[hit][1], opening)
                sold = (price(hit, level) if fund else trend.worth(level, last, direction))*(1-trend.FEE-trend.SLIP)
            rows.append(dict(day=day, side=direction, check=k, part=trend.part(paid, stop), net=sold/(paid*(1+trend.FEE))-1, stopped=hit is not None))
            break
    return rows


def describe(rows, whole=False):
    """whole: the entire account in every trade instead of the size the rule gives."""
    results = [(r["day"], (1 if whole else r["part"])*r["net"]) for r in rows]
    account, high, deepest, quarters, years = 1., 1., 0., {}, {}
    for day, x in results:
        account *= 1+x
        high = max(high, account)
        deepest = min(deepest, account/high-1)
        for table, key in ((quarters, f"{day[:4]}Q{(int(day[5:7])+2)//3}"), (years, day[:4])):
            table[key] = table.get(key, 1.)*(1+x)
    values = [x for _, x in results]
    gains, losses = [x for x in values if x > 0], [x for x in values if x <= 0]
    percent = lambda x: round(100*x, 3)
    deviation = statistics.stdev(values) if len(values) > 1 else 0
    return dict(trades=len(rows), won=percent(len(gains)/len(values)), mean=percent(statistics.mean(values)),
                gain=percent(statistics.mean(gains)) if gains else None, loss=percent(statistics.mean(losses)) if losses else None,
                worst=percent(min(values)), t=round(statistics.mean(values)/deviation*len(values)**.5, 2) if deviation else None,
                quarters=len(quarters), quarters_up=sum(x > 1 for x in quarters.values()), quarter_mean=percent(statistics.mean(quarters.values())-1),
                quarter_worst=percent(min(quarters.values())-1), deepest=percent(deepest), years={k: percent(v-1) for k, v in years.items()})


def quiet_exits(rows):
    """Count exposure at the modelled close, even when only entries respect sleep."""
    return sum(not r["stopped"] and quiet(market.session(date.fromisoformat(r["day"]))[1]-1) for r in rows)


def combined(rows, folder):
    """The dip rule with and without these day trades in the same account."""
    data = {s: bounce_study.load(folder, s) for s in ("QQQ", "TQQQ", "SOXL")}
    plain = {s: bounce_study.load(folder, s, signal=True) for s in bounce.PAIRS}
    pairs = {s: (plain[s], data[f]) for s, f in bounce.PAIRS.items()}
    extra, result = {r["day"]: r["part"]*r["net"] for r in rows}, {}
    for share in (1/2, 1/3, 1/4):
        for name, trades in (("alone", None), ("with day trades", extra)):
            curve = [x for x in bounce_study.account(pairs, share=share, first=rows[0]["day"], idle=data["QQQ"], signal=plain["QQQ"], extra=trades) if x[0] <= rows[-1]["day"]]
            quarters, high, deepest = list(bounce_study.ends(curve, bounce_study.quarter).values()), 0., 0.
            for _, value in curve:
                high = max(high, value)
                deepest = min(deepest, value/high-1)
            result[f"{share:.0%} a fund, {name}"] = dict(quarters=len(quarters), up=sum(x > 0 for x in quarters), mean=round(100*statistics.mean(quarters), 2),
                                                         worst=round(100*min(quarters), 1), deepest=round(100*deepest, 1))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path, help="minutes of QQQ or of the Nasdaq 100 futures")
    parser.add_argument("--up", type=Path, help="minutes of TQQQ")
    parser.add_argument("--down", type=Path, help="minutes of SQQQ")
    parser.add_argument("--wait", type=int, default=0, help="minutes from the check to the order")
    parser.add_argument("--checks", type=int, default=len(trend.CHECKS), choices=range(1, len(trend.CHECKS)+1), help="use only the first checks of the morning")
    parser.add_argument("--awake", action="store_true", help="skip entries from 03:00 to 07:00 Australia/Adelaide, as on the dashboard")
    parser.add_argument("--prefix", type=Path, help="for --dips, start with NQ history and append ETF trades after its last session")
    parser.add_argument("--dips", type=Path, help="folder of tools/bounce_study.py, to put both rules into one account")
    args = parser.parse_args()
    if bool(args.up) != bool(args.down):
        parser.error("--up and --down belong together")
    if args.prefix and not (args.dips and args.up):
        parser.error("--prefix needs --dips and both ETF files")
    load = confirm_study.load
    if not 0 <= args.wait < 390-trend.CHECKS[args.checks-1]//60:
        parser.error("--wait must keep every possible entry inside the session")
    options = dict(wait=args.wait, checks=args.checks, awake=args.awake)
    found = replay(load(args.index), args.up and load(args.up), args.down and load(args.down), **options)
    if not found:
        parser.error("No matching trades in the supplied data")
    report = dict(first=found[0]["day"], last=found[-1]["day"], settings=options, quiet_exits=quiet_exits(found),
                  rule=describe(found), whole_account=describe(found, True))
    if args.dips:
        if args.prefix:
            initial = load(args.prefix)
            if not initial:
                parser.error("No historical sessions in --prefix")
            report["prefix_through"] = max(initial)
            found = replay(initial, **options)+[r for r in found if r["day"] > report["prefix_through"]]
            if not found:
                parser.error("No matching trades across the combined period")
        report["with_the_dip_rule"] = combined(found, args.dips)
    print(json.dumps(report, indent=2))
