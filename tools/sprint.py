"""Rules for one round of about a quarter, up to 2x. No orders, no account access.

There are two ways to play a round. "tight" buys strong stocks as they turn up after a dip and sells each one
at its stop: small losses, and seldom a double. "strong" buys the four strongest stocks and holds them for the
whole round: several times the chance of a double, and often a loss of about 30%. Both take their names from
the quarterly list in tools/universe.py. The dashboard (tools/plan.py) and the replays (tools/sprint_study.py)
both use this module, so the page asks for exactly what was replayed.
"""
from typing import NamedTuple

SESSIONS = 63    # one round, about a quarter
LEVERAGE = 2.0   # largest total position value as a multiple of equity
CHASE = .03      # room for a gap: limit price above the trigger, and share counts of purchases at the open
GOAL = 1.0       # +100% since the round began: sell everything at the next open
ROUNDS = 4       # give up after this many rounds with a trade and no double
DAYS = 5         # "strong" only buys in the first sessions of a round


class Way(NamedTuple):
    slots: int          # positions at the same time, each with an equal share of the allowed total
    pause: float | None     # this far down: open nothing new, open positions keep their own exits
    floor: float | None     # this far down at a close: sell everything at the next open
    ruin: float         # give up once this share of the first round's money is gone


WAYS = {"tight": Way(2, .10, None, .3), "strong": Way(4, None, .30, .5)}


def bottom(start, first, way):
    """The closing value at which "strong" sells everything: its own floor, or the end of the whole attempt."""
    w = WAYS[way]
    return max(start*(1-w.floor), first*(1-w.ruin)) if w.floor else None


def state(start, equity, session=1, rounds=1, first=None, way="tight"):
    """What the account may do next. equity is a closing value, never an intraday or overnight one."""
    w, first = WAYS[way], first or start
    if equity >= start*(1+GOAL):
        return "goal"
    if start <= first*(1-w.ruin) or rounds > ROUNDS or (not w.floor and equity <= first*(1-w.ruin)):
        return "quit"
    if w.floor and equity <= bottom(start, first, way):
        return "floor"
    if session > SESSIONS:
        return "over"
    return "pause" if w.pause and equity <= start*(1-w.pause) else "open"


def tickets(equity, held, candidates, leverage=LEVERAGE, free=None, slots=WAYS["tight"].slots):
    """Whole-share orders for the next session, and why the other candidates get none.

    held maps each stock to its market exposure, a 2x fund counted twice. candidates is
    [(symbol, price, floor)], best first: the trigger of a stop-limit order, or the last close for a purchase
    at the open, which has no floor. Each slot gets an equal share of the allowed total. Every order could
    fill on the same day 3% higher, and together they still fit. "money" is the exposure to buy. Purchases at
    the open are made by amount, mostly in funds, so one share of the stock may cost more than that.
    """
    slot = equity*leverage/slots
    room = equity*leverage - sum(held.values())
    free = slots-len(held) if free is None else free
    orders, skipped = [], {}
    for symbol, price, floor in candidates:
        limit = price*(1+CHASE)
        budget = min(slot, room)
        shares = int(budget // limit) if budget > 0 else 0
        reason = ("held" if symbol in held else "full" if free <= 0 else
                  "room" if budget < slot/4 else "price" if not shares and floor is not None else None)
        if reason:
            skipped[symbol] = reason
            continue
        used = shares*limit if floor is not None else budget
        free -= 1
        room -= used
        orders.append(dict(symbol=symbol, trigger=price, limit=limit, floor=floor, shares=shares, cost=shares*price,
                           money=used/(1+CHASE), loss=None if floor is None else shares*(price-floor)))
    return orders, skipped


def advice(day, stop, bars, closed, price=None, since=None):
    """What to do with a position bought on `day`, judged on the stock itself. Only for "tight".

    bars is [(day, low, close, ema10), ...] ending with the newest session. closed tells whether
    that session has finished. `since` is the first session the present stop applies to. The low of
    the entry day may predate the purchase, so on that day only the current price counts.
    """
    if any(b[0] > day and b[0] >= (since or day) and b[1] <= stop for b in bars) or (price is not None and price <= stop):
        return "stop"
    final = [b for b in (bars if closed else bars[:-1]) if b[0] >= day]
    if final and final[-1][2] < final[-1][3]:
        return "sell"
    return "hold"
