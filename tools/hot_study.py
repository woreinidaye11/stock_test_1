"""The trial rule of tools/hot.py on the daily files of about 1,100 US stocks that trade $200 million a day or more.

python tools/hot_study.py --folder <files with date,open,high,low,close,adj_close,volume>

The order is known before the session: after a lower close, half of the last range on top of the opening. Sold at the
opening after that. The files hold companies that still trade, so the numbers are a little too good.
"""
import argparse
from collections import defaultdict, deque
import csv
from pathlib import Path
from statistics import mean, median

import breakout
import hot

SKIP = set("SOXL SOXS TQQQ SQQQ UVXY UVIX SVIX LABU LABD NVDL NVDU TSLL TSLQ TSLZ MSTU MSTX MSTZ CONL FNGU SPXL SPXS UPRO SPXU TNA "
           "TZA YINN YANG KOLD BOIL BITX BITU ETHU FNGD NUGT JNUG DUST NAIL FAS FAZ TECL TECS AMDL PLTU SMCX SMCL MUU IONX RGTX QBTX "
           "ROBN HOOX CWEB GDXU BULZ WEBL USD ROM UCO SCO AGQ ZSL NVDX SSO QLD UWM IBIT ETHA GBTC FBTC BITO ETHE SLV GLD ARKB BITB "
           "DPST HIBL GUSH ERX EDC".split())        # funds. The rule is for companies
LOOSE = dict(gain=.2, near=.25, turnover=2e8)       # kept for the comparison with the neighbours


def load(path):
    with open(path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            try:
                row = r["date"], *(float(r[k]) for k in ("open", "high", "low", "close", "volume"))
            except (ValueError, TypeError):
                continue
            if min(row[1:5]) > 0:
                yield row


def signals(name, rows):
    """Every close that passes the loose limits, with what a purchase would have brought. part is the share of the range."""
    top, money, total = deque(), deque(), 0.
    for i, (day, o, h, l, c, v) in enumerate(rows):
        while top and top[-1][1] <= h:
            top.pop()
        top.append((i, h))
        if top[0][0] <= i-hot.HALF:
            top.popleft()
        money.append(c*v)
        total += c*v
        if len(money) > hot.DAYS:
            total -= money.popleft()
        if i < hot.LOOK or i+2 >= len(rows) or total/len(money) < LOOSE["turnover"] or c < hot.CHEAPEST:
            continue
        gain, near = c/rows[i-hot.LOOK][4]-1, c/top[0][1]
        if gain < LOOSE["gain"] or near < 1-LOOSE["near"]:
            continue
        opening, high, after = rows[i+1][1], rows[i+1][2], rows[i+2][1]
        def bought(part):
            price = opening+part*(h-l)
            return after/price-1-hot.COST if high >= price else None
        yield dict(name=name, day=day, gain=gain, near=near, turnover=total/len(money), fell=c < rows[i-1][4],
                   net=bought(breakout.PART), parts={p: bought(p) for p in (.3, .7)})


def fits(s, gain=hot.GAIN, near=hot.NEAR, low=hot.TURNOVER, high=float("inf"), fell=True):
    return s["gain"] >= gain and s["near"] >= 1-near and low <= s["turnover"] < high and s["fell"] == fell


def first(found):
    """One stock a night, chosen before the session: the one that rose most."""
    nights = {}
    for s in found:
        if s["day"] not in nights or s["gain"] > nights[s["day"]]["gain"]:
            nights[s["day"]] = s
    return [nights[d] for d in sorted(nights)]


def line(label, found, part=None):
    net = [x for s in found if (x := s["parts"][part] if part else s["net"]) is not None and -.7 < x < 1.5]
    if len(net) < 8:
        return f"{label}: {len(net)} times"
    months = defaultdict(list)
    for s in found:
        if s["net"] is not None:
            months[s["day"][:7]].append(s["net"])
    rest = sorted(net)[:int(.97*len(net))]
    return (f"{label}: n {len(net)} won {100*mean(x > 0 for x in net):.0f}% average {100*mean(net):+.2f}% median {100*median(net):+.2f}% "
            f"worst {100*min(net):.0f}% | months up {100*mean(mean(m) > 0 for m in months.values()):.0f}% of {len(months)} | without the best 3% {100*mean(rest):+.2f}%")


def quarters(found, share):
    account = defaultdict(lambda: 1.)
    for s in found:
        if s["net"] is not None:
            account[s["day"][:4]+"Q"+str((int(s["day"][5:7])+2)//3)] *= 1+share*s["net"]
    every = [account.get(f"{y}Q{q}", 1.)-1 for y in range(2016, 2027) for q in range(1, 5)]
    return f"{share:.1%} of the account: quarters up {sum(x > 0 for x in every)} down {sum(x < 0 for x in every)} average {100*mean(every):+.2f}% worst {100*min(every):+.1f}%"


def report(found):
    rule = [s for s in found if fits(s)]
    pick = first(rule)
    print(line("the rule, one a night", pick))
    for a, b in (("2015", "2020"), ("2020", "2025"), ("2025", "2026"), ("2026", "2027")):
        print("  ", line(f"{a} to {b}", [s for s in pick if a <= s["day"] < b]))
    print("  ", quarters(pick, .25), "|", quarters(pick, hot.SHARE))
    print(line("every stock that fits", rule))
    print(line("after a higher close", [s for s in found if fits(s, fell=False)]))
    for gain, top in ((.2, .4), (.3, None), (.5, None), (.6, None)):
        print(line(f"up {gain:.0%}"+(f" to {top:.0%}" if top else " or more"), [s for s in found if fits(s, gain) and (not top or s["gain"] < top)]))
    for near in (.05, .15, .2):
        print(line(f"within {near:.0%} of the high", [s for s in found if fits(s, near=near)]))
    for part in (.3, .7):
        print(line(f"{part} of the range", rule, part))
    for low, high in ((2e8, 5e8), (5e8, 1e9), (1e9, 2e9), (2e9, 5e9), (5e9, float("inf"))):
        print(line(f"${low/1e9:g} to {high/1e9:g} billion a day", [s for s in found if fits(s, low=low, high=high)]))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder", type=Path, required=True)
    args = p.parse_args()
    report([s for path in sorted(args.folder.glob("[A-Z]*.csv")) if path.stem not in SKIP and path.stem.isalpha()
            for s in signals(path.stem, list(load(path)))])
