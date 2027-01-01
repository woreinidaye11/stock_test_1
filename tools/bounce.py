"""Buy sharp falls of the Nasdaq 100 and of the chip stocks, sell the first recovery. Many small gains, now and then a large loss.

After a close at which the 2-day RSI of QQQ or SMH is under 5, the 3x fund on it is bought at the next open with half
of the money. It is sold at the open after the plain fund has closed above its 5-day average, or after 10 sessions.
Money that is not in such a trade is in QQQ while QQQ closes above its 200-day average, and in cash otherwise.
The rule only looks at closes, so the dashboard can say what it does without knowing the owner's account.
tools/bounce_study.py replays it with the same functions.
"""
import math


PAIRS = {"QQQ": "TQQQ", "SMH": "SOXL"}
LOW = 5             # RSI(2) under this buys
HIGH = 95           # and over this, while QQQ is under its 200-day average, the inverse fund is bought
INVERSE = "SQQQ"
INVERSE_FUNDS = {"QQQ": "SQQQ", "SMH": "SOXS"}
MEAN = 5            # sessions in the average that ends a trade
MOST = 10           # sessions a trade may last
SHARE = .5          # of the money, for each of the two
IDLE, TREND = "QQQ", 200    # where the rest of the money waits, and the average that has to hold


def rsi(closes):
    """The 2-day RSI after every close, with Wilder's smoothing."""
    up = down = 0.
    result = [50.]
    for a, b in zip(closes, closes[1:]):
        up, down = (up+max(b-a, 0))/2, (down+max(a-b, 0))/2
        result.append(100*up/(up+down) if up+down else 50.)
    return result


def action(price, average, value, held):
    if held:
        return "sell" if price > average or held >= MOST else "hold"
    return "buy" if value < LOW and price <= average else "wait"


def decide(closes, held):
    """What to do at the next open. held: sessions the present position has lasted, 0 without one."""
    average = sum(closes[-MEAN:])/len(closes[-MEAN:])
    return action(closes[-1], average, rsi(closes)[-1], held)


def follow(closes, start=30):
    """Run the rule through all closes. Returns the decision after each one and how long a position had lasted."""
    values, held, steps = rsi(closes), 0, []
    for i in range(len(closes)):
        result = "wait"
        if i >= start:
            average = sum(closes[i-MEAN+1:i+1])/MEAN
            result = action(closes[i], average, values[i], held)
        steps.append((result, held))
        held = held+1 if result == "hold" else 1 if result == "buy" else 0
    return steps


def rising(closes):
    """After every close: is the fund above its 200-day average? Unknown counts as no."""
    total, result = 0., []
    for i, x in enumerate(closes):
        total += x-(closes[i-TREND] if i >= TREND else 0)
        result.append(i >= TREND-1 and x > total/TREND)
    return result


def threshold(closes):
    """Highest whole cent passing both tests. Even a 50% fall can leave RSI too high."""
    if len(closes) < 30:
        return None
    low, high = 0, math.ceil(100*max(closes[-MEAN+1:]))+1
    while high-low > 1:
        middle = (low+high)//2
        if decide([*closes, middle/100], 0) == "buy":
            low = middle
        else:
            high = middle
    return low/100 if low else None


def ahead(closes, falls=(1, 2)):
    """What a small fall tonight does to the level for the close after it. Every lower close brings it nearer."""
    result = []
    for fall in falls:
        price = round(closes[-1]*(1-fall/100), 2)
        more = [*closes, price]
        if decide(more, 0) == "buy":
            break
        level = threshold(more)
        if level is not None:
            result.append(dict(down=fall, close=price, buyAt=level, fall=round(100*(level/price-1), 1)))
    return result


def state(days, closes):
    """Everything the page shows about one of the two, after its last confirmed close."""
    steps = follow(closes)
    action, held = steps[-1]
    result = dict(day=days[-1], close=round(closes[-1], 2), rsi=round(rsi(closes)[-1], 2), action=action, held=held)
    sales = [i for i in range(max(1, len(steps)-MOST), len(steps)) if steps[i-1][0] == "sell"]
    if sales and not held:          # still worth saying to an owner who missed that open
        result["sold"] = days[sales[-1]]
    if action == "wait":
        level = threshold(closes)
        if level is not None:
            result.update(buyAt=level, fall=round(100*(level/closes[-1]-1), 1), ahead=ahead(closes))
    elif action != "sell":      # a close above the average of itself and the four before it
        result["sellAbove"] = round(sum(closes[-MEAN+1:])/(MEAN-1), 2)
    if action == "hold" or action == "sell":
        result["bought"] = days[-held]
    return result


def failed_rallies(closes):
    """Close crosses back under EMA9 in a 9 < 21 < 50 downtrend. No intrabar forecasts."""
    fast = mid = slow = closes[0]
    result = [False]
    for i in range(1, len(closes)):
        above = closes[i-1] >= fast
        fast += (closes[i]-fast)/5
        mid += (closes[i]-mid)/11
        slow += (closes[i]-slow)*2/51
        result.append(i >= 49 and above and closes[i] < fast < mid < slow)
    return result


def inverse_steps(closes):
    """One decision per completed close for the weak-market inverse rule."""
    values, over, held = rsi(closes), rising(closes), 0
    steps = [("wait", 0)] * min(len(closes), TREND-1)
    for i in range(TREND-1, len(closes)):
        average = sum(closes[i-MEAN+1:i+1])/MEAN
        if held:
            step = "sell" if closes[i] < average or held >= MOST else "hold", held
        else:
            step = "buy" if values[i] > HIGH and closes[i] >= average and not over[i] else "wait", 0
        held = step[1]+1 if step[0] in ("buy", "hold") else 0
        steps.append(step)
    return steps


def short(days, closes, index=IDLE):
    """Buy the inverse at the next open and sell after a close under the 5-day average or ten sessions."""
    values, over, step = rsi(closes), rising(closes), inverse_steps(closes)[-1]
    result = dict(index=index, fund=INVERSE_FUNDS[index], day=days[-1], close=round(closes[-1], 2), action=step[0], held=step[1], weak=not over[-1])
    if step[0] == "wait" and result["weak"]:
        up = down = 0.
        for a, b in zip(closes, closes[1:]):
            up, down = (up+max(b-a, 0))/2, (down+max(a-b, 0))/2
        level = max(closes[-1]+max(0, down*HIGH/(100-HIGH)-up), sum(closes[-MEAN+1:])/(MEAN-1))
        if level < sum(closes[-TREND+1:])/(TREND-1):        # higher up the market would no longer be weak
            result.update(buyAt=math.floor(100*level+1)/100, rise=round(100*(level/closes[-1]-1), 1))
    elif step[0] in ("buy", "hold"):
        result["sellBelow"] = round(sum(closes[-MEAN+1:])/(MEAN-1), 2)
    return result


def idle(days, closes):
    """What the rest of the money does at the next open, and what it did before that."""
    up = rising(closes)
    average = sum(closes[-TREND:])/TREND if len(closes) >= TREND else None
    return dict(day=days[-1], close=round(closes[-1], 2), average=average and round(average, 2), hold=up[-1], before=up[-2] if len(up) > 1 else False)
