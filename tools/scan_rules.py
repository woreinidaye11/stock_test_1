"""The filters of the scan: what a stock has to look like, and the close it is waiting for. The results are in docs/scan.md.

large   the most traded stocks of the list by the rule of tools/bounce.py: bought after a close with a two-day RSI under 5
dip     strong, lively and fallen sharply: bought at the next opening, sold at the opening after a close over the 5-day
        average, after ten sessions at the latest, or 20% down. Tested well while QQQ is over its 200-day average.
near    as strong, waiting for the close that makes it a dip
pop     weak and risen sharply: the mirror for a short sale. Only watched.
"""
import math
from statistics import mean, median

import bounce

LOW, HIGH = 10, 90          # two-day RSI
HALF = 30                   # percent in half a year
AMOUNT = 50_000_000         # traded a day
LARGE = 20                  # stocks, by the money traded in them
TWICE = {"GOOG"}            # the same company as GOOGL
SWING = .03                 # between high and low on the middle one of five days: less has nothing to bounce, like a stock being bought out


def needed(closes, low=LOW):
    """The highest next close with a two-day RSI under low that is not over the 5-day average it is part of."""
    up = down = 0.
    for a, b in zip(closes, closes[1:]):
        up, down = (up+max(b-a, 0))/2, (down+max(a-b, 0))/2
    need, high = up*(100/low-1)-down, 100/low-1         # the fall that is missing, or below zero the rise that is allowed
    return min(closes[-1]-(need if need > 0 else need/high), mean(closes[-bounce.MEAN+1:]))


def large(days, closes):
    """The rule for one of the most traded stocks after its last full session: what to do at the next opening, or the close to wait for."""
    action, held = bounce.follow(closes)[-1]
    result = dict(day=days[-1], action=action, held=held)
    if action == "wait":
        result["buyAt"] = math.floor(100*needed(closes, bounce.LOW))/100
    elif action != "sell":
        result["sellAbove"] = round(mean(closes[-bounce.MEAN+1:]), 2)
    return result


def reading(closes, amount, swings, running=False):
    """One stock after its last close. swings: high over low of the last days.

    running: the last price still changes, so it is held against the level of the evening before.
    """
    price, average = closes[-1], mean(closes[-bounce.MEAN:])
    fifty, long, half = mean(closes[-50:]), mean(closes[-200:]), 100*(price/closes[-127]-1)
    value = bounce.rsi(closes)[-1]
    result = dict(rsi=round(value, 1), fifty=round(100*(price/fifty-1), 1), long=round(100*(price/long-1), 1), pick=None)
    if price < 5 or amount < AMOUNT:
        return result
    if price > max(fifty, long) and half >= HALF and median(swings[-5:]) >= SWING:
        level = needed(closes[:-1] if running else closes)
        dip = value < LOW and price <= average
        if dip or level > max(fifty, long):         # further down it would no longer be a strong stock
            result.update(pick="dip" if dip else "near", buyAt=round(level, 2), fall=round(100*(level/price-1), 1))
    elif price < min(fifty, long) and half <= -HALF and value > HIGH and price >= average:
        result["pick"] = "pop"
    return result
