"""Six opening setups for observation. Use identically in the scanner and the replay.

Bars are keyed by UTC start time. The decision is available at the END of a
completed five-minute bar. There is no dependency on the trading plan or account.
"""
from datetime import date

import market
import strategy
import today

NAMES = {"pullback": "首次回踩", "base": "整理突破", "gap": "跳空回收",
         "climax": "加速高开失败", "trap": "假突破", "reject": "跌破后首抽"}
LONG = {"pullback", "base", "gap"}
LIMIT = .03
COST = .002


def daily(raw):
    return [(str(market.day_of(t)), o, h, low, c, v) for t, o, h, low, c, v in market.candles(raw)]


def context(history, day):
    """Freeze the reference levels before the open, including the last intact session."""
    past = [b for b in history if b[0] < day][-130:]
    if len(past) < 60 or past[-1][0] != strategy.previous(day):
        return None
    if any(b[5] <= 0 or a[0] != strategy.previous(b[0]) for a, b in zip(past[-22:], past[-21:])):
        return None
    closes = [b[4] for b in past]
    fast, mid, slow = [today.line(closes, n) for n in (9, 21, 50)]
    c = closes[-1]
    peak = max(range(len(past)-21, len(past)), key=lambda i: (closes[i], i))
    adr = sum(b[2]/b[3]-1 for b in past[-5:])/5
    turnover = sum(b[4]*b[5] for b in past[-20:])/20
    shares = sum(b[5] for b in past[-10:])/10
    inside = past[-1][2] <= past[-2][2] and past[-1][3] >= past[-2][3]
    ceiling = max(b[2] for b in past[-5:])
    tight = ceiling/min(b[3] for b in past[-5:])-1 <= adr*1.8
    supports = []
    if fast[-1] > mid[-1] > slow[-1] and mid[-1] > mid[-6]:
        for line in (fast, mid):
            if c >= line[-1] and all(past[i][3] > line[i-1]*1.005 for i in range(peak+1, len(past))):
                supports.append(line[-1])
    resistance = []
    for line in (fast, mid):
        # First rally back to a declining average after a close below it.
        if c >= line[-1] or line[-1] >= line[-6]:
            continue
        for i in range(-1, -11, -1):
            if closes[i-1] >= line[i-1] and closes[i] < line[i]:
                if all(past[j][2] < line[j-1]*.995 for j in range(i+1, 0)):
                    resistance.append(line[-1])
                break
    return dict(prev=c, ema9=fast[-1], ema21=mid[-1], ema50=slow[-1],
                adr=adr, turnover=turnover, volume10=shares, liquid=turnover >= 50_000_000,
                active=adr >= .035, supports=supports, resistance=resistance,
                high=max(b[2] for b in past[-20:]), base=ceiling if
                (inside or tight) and c > mid[-1] > slow[-1] else None,
                extended=c/closes[-11] >= 1.15 and c >= mid[-1]*1.10)


def shape(ctx, seq):
    """For one direction, give the most specific matching pattern priority."""
    o, last, before = seq[0][0], seq[-1], seq[-2]
    c = last[3]
    hi, lo = max(b[1] for b in seq), min(b[2] for b in seq)
    vwap = sum(sum(b[1:4])*b[4] for b in seq)/(3*sum(b[4] for b in seq))
    gap = o/ctx["prev"]-1
    if c > max(before[1], last[0], vwap):
        opening = max(b[1] for b in seq[:3])
        if gap >= .05-1e-10 and min(b[2] for b in seq[:-1]) < o and c > opening:
            return "gap", opening, lo
        for level in ctx["supports"]:
            if lo <= level*1.005 and before[2] <= level*1.005 and c > level:
                return "pullback", level, lo
        if ctx["base"] and before[3] <= ctx["base"] < c:
            return "base", ctx["base"], lo
    if c < min(before[2], last[0], vwap):
        if ctx["extended"] and gap >= .03-1e-10 and c < o:
            return "climax", o, hi
        if hi > ctx["high"] > c:
            return "trap", ctx["high"], hi
        for level in ctx["resistance"]:
            if before[1] >= level*.995 and c < level:
                return "reject", level, hi
    return None


def observe(ctx, day, bars, index, prev_qqq, through):
    """First matching close only. No later data may change that decision."""
    start, end = market.session(date.fromisoformat(day))
    cut = min(through//300*300, end, start+3600)
    if not ctx:
        return dict(state="daily")
    result = {k: ctx[k] for k in ("ema9", "ema21", "ema50", "active", "liquid", "adr", "volume10")}
    seq = []
    for t in range(start, cut, 300):
        b = bars.get(t)
        if not b or b[4] <= 0:
            return dict(result, state="missing")
        seq.append(b)
        if len(seq) == 3:
            result.update(openHigh=max(x[1] for x in seq), gap=seq[0][0]/ctx["prev"]-1)
            result["gapWatch"] = result["gap"] >= .05-1e-10
        if len(seq) >= 4 and result["gapWatch"]:
            if b[3] > result["openHigh"]:
                result["cleared"] = True
        if len(seq) < 4:
            continue
        setup = shape(ctx, seq)
        if not setup:
            continue
        key, level, stop = setup
        side = 1 if key in LONG else -1
        width = side*(b[3]-stop)/b[3]
        q = index.get(t)
        aligned = side*(q[3]-prev_qqq) > 0 if prev_qqq and q and q[4] > 0 else None
        state = ("illiquid" if not ctx["liquid"] else "wide" if not 0 < width <= LIMIT+1e-10
                 else "index" if aligned is None else "against" if not aligned else "matched")
        trend = side*(ctx["prev"]-ctx["ema21"]) > 0
        priority = state=="matched" and ctx["active"] and trend and ctx["volume10"] >= 500_000
        return dict(result, state=state, pattern=key, side=side, at=t+300, aligned=aligned,
                    priority=priority, trend=trend,
                    level=level, price=b[3], stop=stop, width=width,
                    three=b[3]+side*3*abs(b[3]-stop), five=b[3]+side*5*abs(b[3]-stop))
    return dict(result, state="none" if cut >= start+3600 else "waiting")


def entry(signal, bars, through):
    """Allow one full bar for reaction, then use the following open in research."""
    t, side, stop = signal["at"], signal["side"], signal["stop"]
    if through < t+300:
        return dict(status="delay")
    wait = bars.get(t)
    if not wait:
        return dict(status="missing")
    if (wait[2] <= stop if side == 1 else wait[1] >= stop):
        return dict(status="invalid")
    if (wait[1] >= signal["three"] if side == 1 else wait[2] <= signal["three"]):
        return dict(status="extended")
    if through < t+600:
        return dict(status="pending")
    fill = bars.get(t+300)
    if not fill:
        return dict(status="missing")
    price = fill[0]
    width = side*(price-stop)/price
    if width <= 0 or width > LIMIT+1e-10 or side*(price-signal["three"]) >= 0:
        return dict(status="cancelled")
    return dict(status="filled", paid=price, time=t+300)


def intraday(signal, fill, bars, end):
    """Mark from the delayed fill to the first stop or cash close, including gaps."""
    price, side, stop = fill["paid"], signal["side"], signal["stop"]
    for t in range(fill["time"], end, 300):
        b = bars.get(t)
        if not b:
            return None
        if side*(b[0]-stop) <= 0 or (b[2] <= stop if side==1 else b[1] >= stop):
            exit_price = b[0] if side*(b[0]-stop) <= 0 else stop
            return dict(exit="stop", net=side*(exit_price-price)/price-COST)
        if t+300 == end:
            return dict(exit="close", net=side*(b[3]-price)/price-COST)
    return None
