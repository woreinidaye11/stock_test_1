"""Mechanical entry alternatives after a trigger. All times are minutes from 09:30 ET.

The decision doesn't inspect any later bar or the eventual exit. A missing
print is distinct from a valid order that never trades through its limit.
"""
from statistics import stdev

DELAY = 5
LIFE = 10


def exposure(closes, cap=.25):
    """Size for a 1% account move per historical standard deviation, never above cap."""
    recent = closes[-21:]
    if len(recent) != 21 or any(x is None or x <= 0 for x in recent):
        return None
    volatility = stdev(b/a-1 for a, b in zip(recent, recent[1:]))
    return min(cap, .01/volatility) if volatility else cap


def decision(bars, start, level, through, cutoff, width=1):
    """Compare fixed waits with one limit order. 'through' is the exclusive end of the closed bars.

    A timed order uses only the open of its scheduled bar, even if it is still
    forming. A limit fill needs one cent of penetration on a completed bar.
    """
    if width not in (1, 5):
        raise ValueError("Use one- or five-minute bars")
    first = start+DELAY
    last = min(first+LIFE, cutoff)
    result = {}
    for delay in ((1, 2, 5) if width == 1 else (5,)):
        minute = start+delay
        state = "expired" if minute >= cutoff else "pending" if through < minute else "missing" if minute not in bars else "filled"
        result[f"wait{delay}"] = dict(state=state, time=minute, price=bars[minute][1] if state == "filled" else None)
    retest = dict(state="expired" if first >= cutoff else "pending" if through < first else "working",
                  first=first, end=last, limit=level)
    result["retest"] = retest
    for minute in range(first, min(through-width+1, last), width):
        if minute not in bars:
            retest["state"] = "missing"
            break
        bar = bars[minute]
        if bar[3] <= level-.01+1e-8:
            retest.update(state="filled", time=minute, price=min(level, bar[1]))
            break
    else:
        if through >= last and first < cutoff:
            retest["state"] = "expired"
    return result
