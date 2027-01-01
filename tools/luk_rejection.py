"""Research a short after a failed bounce. All signals use completed five-minute
bars. A short in a stock and a cash purchase of an inverse ETF are separate tests.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from statistics import fmean


@dataclass(frozen=True)
class Context:
    close: float
    ema9: float
    ema21: float
    leader: bool


def context(closes):
    """Prior closes only. Reset after a likely split in an unadjusted stock tape."""
    if len(closes) < 60:
        return None
    c = closes[-60:]
    fast = slow = last = c[0]
    for x in c[1:]:
        if x <= 0 or last <= 0 or not .6 < x/last < 1.7:
            return None
        fast += (x-fast)/5
        slow += (x-slow)/11
        last = x
    return Context(last, fast, slow, max(c[-10:]) >= 1.30*c[0])


def triggers(ctx, bars, *, start=0):
    """Track both rules independently. Indices count from the 09:30 ET bar.
    The level has to be approached from below, not merely crossed on the way down.
    """
    out = {}
    if not ctx or not bars:
        return out
    opening = bars[0][0]
    if ctx.close >= ctx.ema9 and not (opening < ctx.ema9 and opening <= .99*ctx.close):
        return out
    levels = {"ema9": ctx.ema9, "ema21": ctx.ema21}
    touched = {}
    for i, (o, high, low, close) in enumerate(bars[start:72], start=start):
        prior = bars[i-1] if i else None
        for name, level in levels.items():
            if prior and prior[3] < level and high >= level*.9975 and high > prior[1]:
                touched[name] = i
        # Earliest signal at 09:45. No new signal after 15:30.
        if i < max(2, start+1) or close >= min(o, prior[2], ctx.ema9):
            continue
        out.setdefault("break", (i, ""))
        for name, at in touched.items():
            if i-at <= 2 and close < levels[name]:
                out["reject"] = (i, name)
                return out
    return out


@dataclass(frozen=True)
class Fill:
    day: str
    symbol: str
    rule: str
    signal: int
    level: str
    leader: bool
    paid: float
    stop: float
    risk: float
    close: float
    next_open: float
    stopped: bool
    unknown_open: bool
    stop_bar: int | None
    retry: Fill | None = None


def execution(day, symbol, rule, ctx, signal, tape, following_open, *, inverse, limit=.03):
    """Use the traded instrument's own OHLC. Returns before fees. A full bar is
    allowed for a human response. An invalidated idea cannot be revived later.
    """
    i, level = signal
    at = i+2
    if at >= len(tape):
        return None
    side = 1 if inverse else -1
    guard = min(b[2] for b in tape[:i+1]) if inverse else max(b[1] for b in tape[:i+1])
    wait = tape[i+1]
    paid = tape[at][0]
    risk = side*(paid-guard)/paid
    if risk <= 0 or risk > limit+1e-12 or (wait[2] <= guard if inverse else wait[1] >= guard):
        return None
    stopped_at = None
    end, morning = tape[-1][3], following_open
    for n, (o, high, low, _) in enumerate(tape[at:], start=at):
        breached = low <= guard if inverse else high >= guard
        if breached:
            stopped_at = n
            end = morning = min(o, guard) if inverse else max(o, guard)
            break
    # A missing overnight quote cannot retroactively change which order was
    # attempted. Mark unresolved exposure at the close and report it separately.
    unknown = morning is None
    return Fill(day, symbol, rule, i, level, ctx.leader, paid, guard, risk,
                side*(end/paid-1), side*((end if unknown else morning)/paid-1),
                stopped_at is not None, unknown, stopped_at)


def with_retry(fill, ctx, bars, tape, tomorrow, *, inverse, limit):
    """Only a new rejection after the stop can qualify. Never reuse the stopped candle."""
    if not fill or fill.rule != "reject" or fill.stop_bar is None:
        return fill
    signal = triggers(ctx, bars, start=fill.stop_bar+1).get("reject")
    if not signal:
        return fill
    other = execution(fill.day, fill.symbol, "retry", ctx, signal, tape, tomorrow,
                      inverse=inverse, limit=limit)
    return replace(fill, retry=other)


def results(fills, exit_name, fee=.002):
    """Trade-level diagnostics. Removing the top five is a concentration check."""
    net = sorted(getattr(t, exit_name)-fee for t in fills)
    return dict(n=len(net), wins=sum(r > 0 for r in net), stopped=sum(t.stopped for t in fills),
                unknown_open=sum(t.unknown_open for t in fills),
                mean=fmean(net) if net else None, worst=net[0] if net else None,
                best=net[-1] if net else None, trim5=fmean(net[:-5]) if len(net) > 5 else None)


def account(calendar, selected, fee=.002, budget=.003, cap=.25, retry=False):
    """One order per day, no replacement for an unfilled first choice. Realize
    yesterday's remaining overnight P&L before today's entry and mark every close.
    """
    equity, pending, peak, dd = 1., 0., 1., 0.
    months = {}
    for day in calendar:
        equity += pending
        pending = 0.
        trade = selected.get(day)
        if trade:
            # Reserve half the risk budget up front even when there is no second entry.
            risk = budget/2 if retry else budget
            for leg in ([trade, trade.retry] if retry and trade.retry else [trade]):
                value = equity*min(cap, risk/(leg.risk+fee))
                equity += value*(leg.close-fee)
                pending = value*(leg.next_open-leg.close)
        peak = max(peak, equity)
        dd = min(dd, equity/peak-1)
        months[day[:7]] = equity
    returns = {m: end/start-1 for (m, end), start in zip(months.items(), [1., *months.values()])}
    return dict(months=returns, total=equity-1, settled=equity+pending-1, drawdown=dd, best=max(returns.values()),
                worst=min(returns.values()), hit50=sum(r >= .5 for r in returns.values()),
                hit100=sum(r >= 1 for r in returns.values()))
