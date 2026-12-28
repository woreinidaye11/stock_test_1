"""Replay the two-position round on daily bars, the way the dashboard asks a person to trade it.

Orders are fixed the evening before: best-ranked candidates first, whole shares, a stop-limit buy
at the signal high and a sell stop at the signal low. After a close at the goal, everything is sold
at the next open. Every session is tried as a starting day with fresh money. Those rounds overlap,
so the shares describe these years and are not independent trials.

Uses the snapshot from tools/backtest.py. --full adds the stocks outside our list, to show how much
of the result comes from our choice of names.
"""
import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import random
import statistics

import backtest
import sprint
import strategy
import today


MONEY = 10_000
FEE = .001          # each side, doubled for the thinner 2x funds
TICKET = 1.0        # dollars per order
INTEREST = .0764    # yearly, on borrowed money
FUND_COST = .0595   # yearly, management fee and financing inside a 2x fund
SPLIT = "2024-01-01"
# Funds that also sit in the full snapshot. The rule is about single stocks.
FUNDS = set("QQQ SPY SMH SOXX SOXL SOXS TQQQ SQQQ IWM DIA XLK ARKK IGV TLT GLD USO UVXY VXX JETS OIH SIL URA WGMI".split())


class Account:
    """Cash and positions, valued at each close. The same object can run through several rounds.

    With funds=True each position is a 2x daily fund on the stock: half the money, nothing borrowed,
    and the multiple starts again from every close.
    """
    def __init__(self, book, money=MONEY, leverage=sprint.LEVERAGE, funds=False, caught=None):
        self.prices, self.signals, self.breadth = book
        self.cash = self.value = self.first = float(money)
        self.held, self.trades = {}, 0       # symbol -> [market value, stop on the stock]
        self.leverage, self.funds, self.caught = leverage, funds, caught
        self.fee = FEE*2 if funds else FEE

    def growth(self, old, new, close):
        """Change in value while the stock goes from old to new, in the session after `close`."""
        if not self.funds:
            return new/old
        return max(0., 1+2*(new/close-1))/(1+2*(old/close-1))

    def leave(self, name, old, new, close):
        self.cash += self.held.pop(name)[0]*self.growth(old, new, close)*(1-self.fee)-TICKET

    def session(self, d, t, start):
        """Trade session t with orders placed on the evening of d. Returns that evening's state."""
        multiple = 2 if self.funds else 1
        worth = {n: multiple*value for n, (value, _) in self.held.items()}
        state = sprint.state(start, self.value, first=self.first)
        if not self.funds:
            self.cash -= max(0, sum(worth.values())-self.value)*INTEREST/252
        orders = []
        if state == "open" and strategy.qualified(self.breadth.get(d, 0)):
            names = [(n, *self.prices[n][d][1:3]) for _, n in self.signals.get(d, ()) if t in self.prices[n]]
            orders, _ = sprint.tickets(self.value, worth, names, self.leverage)
        for name, position in list(self.held.items()):
            before, bar = self.prices[name][d], self.prices[name].get(t)
            close = before[3]
            if bar is None:                               # no more data: value it at the last close
                self.leave(name, close, close, close)
            elif state == "goal" or close < before[5]:    # yesterday closed below EMA10
                self.leave(name, close, bar[0], close)
            elif bar[2] <= position[1]:
                self.leave(name, close, min(bar[0], position[1]), close)
            else:
                position[0] *= self.growth(close, bar[3], close)-(FUND_COST/252 if self.funds else 0)
        for order in orders:
            name, trigger, limit, floor = (order[k] for k in ("symbol", "trigger", "limit", "floor"))
            close = self.prices[name][d][3]
            o, h, l, c, *_ = self.prices[name][t]
            price = min(max(o, trigger), limit)
            if h < trigger or (o > limit and l > limit) or (self.caught and not self.caught()):
                continue
            paid = order["shares"]*price/multiple
            self.cash -= paid*(1+self.fee)+TICKET
            self.held[name] = [paid, floor]
            self.trades += 1
            if l <= floor:           # the order of events is unknown: assume bought, then stopped
                self.leave(name, price, floor, close)
            else:
                self.held[name][0] *= self.growth(price, c, close)
        self.value = max(0., self.cash+sum(value for value, _ in self.held.values()))
        return state


def attempt(book, days, **options):
    """One round. days[0] is the evening before the first session. Returns (doubled, end, worst day)."""
    account = Account(book, **options)
    start, worst = account.value, 0.
    for d, t in zip(days, days[1:]):
        before = account.value
        state = account.session(d, t, start)
        worst = min(worst, account.value/before-1)
        if state == "goal":
            return True, account.value/start-1, worst
    return account.value >= start*(1+sprint.GOAL), account.value/start-1, worst


def campaign(book, dates, first, **options):
    """Round after round with the same money until a double or until the rules say stop."""
    account, rounds, i = Account(book, **options), 1, first
    while i+sprint.SESSIONS < len(dates):
        start, before = account.value, account.trades
        for d, t in zip(dates[i:], dates[i+1:i+1+sprint.SESSIONS]):
            state = account.session(d, t, start)
            i += 1
            if state == "goal":
                return "double", account.value, i-first
            if state == "quit" and not account.held:
                return "quit", account.value, i-first
        if account.trades > before:      # a round without a trade does not use up a try
            rounds += 1
        if rounds > sprint.ROUNDS:
            return "quit", account.value, i-first
    return "data", account.value, i-first


def share(rows, test):
    return round(sum(map(test, rows))/len(rows), 4) if rows else None


def describe(rows):
    ends = sorted(r[2] for r in rows)
    if not ends:
        return dict(rounds=0)
    lost = [x for x in ends if x <= -sprint.WAYS["tight"].pause]
    return dict(rounds=len(ends), doubled=share(rows, lambda r: r[1]), idle=share(ends, lambda x: abs(x) < 1e-9),
                down_10=share(ends, lambda x: x <= -.1), down_20=share(ends, lambda x: x <= -.2),
                down_30=share(ends, lambda x: x <= -.3), median=round(statistics.median(ends), 4),
                losing_median=round(statistics.median(lost), 4) if lost else None,
                losing_worst_tenth=round(lost[len(lost)//10], 4) if lost else None,
                worst=round(ends[0], 4), worst_day=round(min(r[3] for r in rows), 4))


def quarter(day):
    return f"{day[:4]}Q{(int(day[5:7])+2)//3}"


def study(book, dates, **options):
    rows = [(dates[i+1], *attempt(book, dates[i:i+sprint.SESSIONS+1], **options))
            for i in range(len(dates)-sprint.SESSIONS)]
    starts = {}
    for r in rows:
        starts.setdefault(quarter(r[0]), r)
    starts.pop(quarter(rows[0][0]), None)      # the sample begins inside that quarter
    return dict(all=describe(rows), before_2024=describe([r for r in rows if r[0] < SPLIT]),
                since_2024=describe([r for r in rows if r[0] >= SPLIT]),
                quarter_starts={q: [r[1], round(r[2], 3)] for q, r in starts.items()})


def campaigns(book, dates, **options):
    """Starts that leave at least a year of data. Undecided ones are reported, not dropped."""
    rows = [campaign(book, dates, i, **options) for i in range(0, len(dates)-4*sprint.SESSIONS, 5)]
    ends = sorted(r[1]/MONEY-1 for r in rows)
    return dict(starts=len(rows), doubled_a_round=share(rows, lambda r: r[0] == "double"),
                reached_twice_the_money=share(rows, lambda r: r[1] >= 2*MONEY*.95),
                stopped_by_the_rules=share(rows, lambda r: r[0] == "quit"),
                undecided=share(rows, lambda r: r[0] == "data"),
                median_years=round(statistics.median(r[2] for r in rows)/252, 1),
                median_end=round(statistics.median(ends), 3), worst_tenth=round(ends[len(ends)//10], 3),
                worst=round(ends[0], 3))


def load(path):
    """Bars and signal days of one stock outside our list, or the reason it is left out."""
    try:
        records = list(backtest.history(path))
    except (ValueError, KeyError):
        return path.stem, None, None
    if len(records) < 140:
        return path.stem, {}, []
    s = today.study([r[:6] for r in records])
    hits = [(records[i][0], -round(100*max(records[i][4]/records[i-k][4]-1 for k in (21, 63, 126)), 2))
            for i in range(130, len(records)-1) if records[i][0] >= backtest.START and strategy.rebound(s, i)]
    bars = {r[0]: (*r[1:5], r[6], s[2][i], r[5]) for i, r in enumerate(records) if r[0] >= backtest.START}
    return path.stem, bars if hits else {}, hits


def others(folder):
    names = [p for p in sorted(folder.glob("*.csv")) if p.stem not in FUNDS and p.stem not in today.NAMES
             and p.stem[0] not in "_^" and "." not in p.stem and not p.stem.endswith("-USD")]
    prices, signals, skipped = {}, defaultdict(list), 0
    with ProcessPoolExecutor(8) as pool:
        for name, bars, hits in pool.map(load, names, chunksize=16):
            skipped += bars is None
            if hits:
                prices[name] = bars
                for day, order in hits:
                    signals[day].append((order, name))
    for hits in signals.values():
        hits.sort()
    return prices, signals, len(names), skipped


def run(folder, full=None):
    dates, prices, signals, breadth, _ = backtest.prepare(folder)
    ours = prices, signals, breadth
    rng = random.Random(1)
    result = dict(start=dates[0], end=dates[-1], money=MONEY, sessions=sprint.SESSIONS,
                  our_list=study(ours, dates), our_list_campaigns=campaigns(ours, dates),
                  double_funds=study(ours, dates, funds=True), leverage_1_5=study(ours, dates, leverage=1.5),
                  no_borrowing=study(ours, dates, leverage=1.),
                  one_in_five_missed=study(ours, dates, caught=lambda: rng.random() < .8))
    if full:
        more, extra, files, skipped = others(full)
        outside = more, extra, breadth
        both = {**prices, **more}, {d: sorted([*signals.get(d, ()), *extra.get(d, ())]) for d in dates}, breadth
        # The three-day count above still comes from our list. Here the other stocks count their own.
        own = more, extra, {d: sum(len(extra.get(x, ())) for x in dates[max(0, i-strategy.WINDOW+1):i+1])
                            for i, d in enumerate(dates)}
        result.update(other_files=files, with_signals=len(more), unreadable=skipped, other_stocks=study(outside, dates),
                      other_stocks_own_count=study(own, dates),
                      other_stocks_funds=study(outside, dates, funds=True),
                      other_stocks_campaigns=campaigns(outside, dates), both=study(both, dates),
                      both_campaigns=campaigns(both, dates))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=backtest.CACHE)
    parser.add_argument("--full", type=Path, metavar="DIR", help="data folder of the complete snapshot repository")
    args = parser.parse_args()
    if not all((args.data/(s+".csv")).is_file() for s in ["QQQ", *today.NAMES]):
        parser.error("Run python tools/backtest.py --fetch or provide --data DIR")
    print(json.dumps(run(args.data, args.full), indent=2, allow_nan=False))
