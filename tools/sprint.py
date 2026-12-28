"""Rules for one round: two positions, up to 2x, about one quarter. No orders, no account access.

The dashboard (tools/plan.py) and the replay (tools/sprint_study.py) both use this module,
so the page asks for exactly what was replayed.
"""

SESSIONS = 63    # one round, about a quarter
SLOTS = 2
LEVERAGE = 2.0   # largest total position value as a multiple of equity
CHASE = .03      # limit price above the trigger, so that a gap cannot break the borrowing cap
GOAL = 1.0       # +100% since the round began: sell everything at the next open
PAUSE = .10      # at -10% or worse: open nothing new, open positions keep their own exits
ROUNDS = 4       # give up after this many rounds with a trade and no double
RUIN = .3        # or once this share of the first round's money is gone


def state(start, equity, session=1, rounds=1, first=None):
    """What the account may do next. equity is a closing value, never an intraday or overnight one."""
    if equity >= start*(1+GOAL):
        return "goal"
    if equity <= (first or start)*(1-RUIN) or rounds > ROUNDS:
        return "quit"
    if session > SESSIONS:
        return "over"
    return "pause" if equity <= start*(1-PAUSE) else "open"


def tickets(equity, held, candidates, leverage=LEVERAGE, free=None):
    """Whole-share orders for the next session, and why the other candidates get none.

    held maps each stock to its market exposure, a 2x fund counted twice. candidates is
    [(symbol, trigger, floor)], best first. Each slot gets an equal share of the allowed total.
    Every order could fill on the same day at its limit, and together they still fit.
    """
    slot = equity*leverage/SLOTS
    room = equity*leverage - sum(held.values())
    free = SLOTS-len(held) if free is None else free
    orders, skipped = [], {}
    for symbol, trigger, floor in candidates:
        limit = trigger*(1+CHASE)
        budget = min(slot, room)
        shares = int(budget // limit) if budget > 0 else 0
        reason = ("held" if symbol in held else "full" if free <= 0 else
                  "room" if budget < slot/4 else "price" if not shares else None)
        if reason:
            skipped[symbol] = reason
            continue
        free -= 1
        room -= shares*limit
        orders.append(dict(symbol=symbol, trigger=trigger, limit=limit, floor=floor, shares=shares,
                           cost=shares*trigger, loss=shares*(trigger-floor)))
    return orders, skipped


def advice(day, stop, bars, closed, price=None, since=None):
    """What to do with a position bought on `day`, judged on the stock itself.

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
