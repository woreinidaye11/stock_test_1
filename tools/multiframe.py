"""v42 research. Closed US regular-session candles, independent of order plans."""
from datetime import date
import math
from statistics import mean

import market
import setups
import strategy
import today

BAR = 300
MAX_LAG = 120
VOLUME = 1.2
LEAD = .30  # percentage points vs QQQ
CYBER = tuple(k for k in setups.THEMES["网络安全"].split() if k != "VRNS")
SECTORS = {
    "CIBR": ("网络安全", set(CYBER)),
    "SOXX": ("半导体", set(setups.THEMES["半导体"].split()+setups.THEMES["芯片设备"].split()+["SOXL","SOXS"])),
    "XBI": ("生物科技", set("LABU LABD MRNA BNTX VRTX GILD AMGN REGN ALNY".split())),
    "IGV": ("软件", set("MSFT ORCL CRM NOW DDOG SNOW MDB PLTR".split())),
}
SIDES = {"long": 1, "short": -1}


def sector(symbol):
    return next((k for k,(_,names) in SECTORS.items() if symbol in names or symbol == k), None)


def trend(history, day):
    """history contains actual daily candles, including a possible partial day. Ignore it."""
    prices = {str(market.day_of(b[0])): b[4] for b in history if str(market.day_of(b[0])) < day}
    prior = strategy.previous(day)
    if prior not in prices:
        return {}
    closes = [prices[k] for k in sorted(prices)]
    out = dict(prior=prior, prev=prices[prior])
    if len(closes) >= 21:
        fast, slow = (today.line(closes, n)[-1] for n in (10, 21))
        out.update(fast=round(fast, 4), slow=round(slow, 4),
                   bias="up" if min(closes[-1], fast) > slow else
                        "down" if max(closes[-1], fast) < slow else "mixed")
    return out


def closed(data, now):
    """Use bar start timestamps. Keep holes, reject unfinished candles and last-price markers."""
    stamp = data["meta"].get("regularMarketTime")
    if not market.positive(stamp) or stamp > now+MAX_LAG:
        raise market.FeedError("行情时间异常")
    out = {}
    for t,o,h,low,c,v in market.candles(data):
        start, end = market.session(market.day_of(t))
        if not (start <= t < end and t % BAR == 0 and t+BAR <= min(now, stamp) and v > 0):
            continue
        out[t] = None if t in out else (o,h,low,c,v)
    return dict(stamp=stamp, bars=out)


def relative(quotes, end):
    """All returns refer to the same finished bar and previous cash close."""
    def change(k):
        q = quotes.get(k, {})
        b = q.get("bars", {}).get(end-BAR)
        prev = q.get("daily", {}).get("prev")
        return (b[3]/prev-1)*100 if b and prev else None
    index = change("QQQ")
    return {k:dict(symbol=k, name=label, change=move,
                   lead=round(move-index, 4) if move is not None and index is not None else None)
            for k,(label,_) in SECTORS.items() for move in [change(k)]}


def quarter(bars):
    return [bars[0][0],max(b[1] for b in bars),min(b[2] for b in bars),bars[-1][3]]


def direction(bars, daily, avg, ratio, quarters, side, proxy, lead, trigger=None):
    """A missing daily or sector input never counts as favorable evidence."""
    sign = SIDES[side]
    last = bars[-1]
    price = last[3]
    rising = sign == 1
    bullish = (price-last[0])*sign > 0
    ma = daily.get("bias") == ("up" if rising else "down")
    structure = 0
    if len(quarters) == 2:
        left, right = quarters
        structure = sum((right[i]-left[i])*sign > 0 for i in (1,2))
    aligned = bool(quarters and (quarters[-1][3]-quarters[-1][0])*sign > 0)
    vol = ratio is not None and ratio >= VOLUME
    ahead = (price-avg)*sign > 0
    strength = lead is not None and lead*sign >= LEAD
    opposite = lead is not None and lead*sign <= -LEAD
    level = trigger
    if level is None and len(bars) >= 4:
        previous = bars[-4:-1]
        level = max(b[1] for b in previous) if rising else min(b[2] for b in previous)
    cleared = level is not None and (price-level)*sign > 0
    extreme = 1 if rising else 2
    tested = level is not None and (last[extreme]-level)*sign >= 0
    state = "wait" if level is None else "held" if cleared and ahead else "failed" if tested or cleared else "inside"
    # Look for a previous close beyond a range fixed BEFORE that candle, then loss of it.
    lost = None
    if trigger is not None:
        if not cleared or not ahead:
            state, lost = "failed", trigger
    elif state != "held":
        for i in range(len(bars)-2, max(2,len(bars)-5), -1):
            ref = (max if rising else min)(b[extreme] for b in bars[i-3:i])
            if (bars[i][3]-ref)*sign > 0 and (price-ref)*sign <= 0:
                state, lost = "lost", ref
                break
    score = (25*ma + 10*structure + 10*bullish + 10*vol + 10*ahead + 10*strength + 15*cleared)
    why = []
    if not ma:
        why.append("日线方向不符" if "bias" in daily else "日线不足")
    if structure != 2 or not aligned:
        why.append("等待两根15分钟线" if len(quarters)<2 else "15分钟结构未确认")
    if not bullish or not vol:
        why.append("5分钟方向不符" if not bullish else "5分钟量比不足")
    if not ahead:
        why.append("未站上VWAP" if rising else "未跌破VWAP")
    if state != "held":
        why.append({"failed":"突破失败" if rising else "跌破失败", "lost":"突破后失守" if rising else "跌破后收回"}.get(
            state, "未突破" if rising else "未跌破"))
    if proxy and (lead is None or opposite):
        why.append("板块行情缺失" if lead is None else "板块逆向")
    out = dict(score=score, status=state, level=level, lost=lost, why=why, structure=structure)
    if not why:
        # Buy prices round down, short-sale prices up. Use the broken edge, not a later best price.
        price_limit = (math.floor(level*100+1e-7) if rising else math.ceil(level*100-1e-7))/100
        out.update(limit=price_limit, zone=sorted([round(avg, 4),price_limit]))
    return out


def study(symbol, q, end, sectors, trigger=None):
    """A snapshot at an exclusive five-minute boundary. No data after that close."""
    day = market.day_of(end)
    start, close = market.session(day)
    daily = q.get("daily", {})
    proxy = sector(symbol)
    lead = sectors.get(proxy, {}).get("lead")
    inverse = symbol in ("SOXS","LABD")
    if inverse and lead is not None:
        lead = -lead
    result = dict(symbol=symbol, end=end, stamp=q.get("stamp"), daily=daily,
                  proxy=proxy, lead=lead, inverse=inverse)
    if end <= start or end > close or end % BAR:
        return dict(result, error="等待常规盘5分钟收线")
    raw = q.get("bars", {})
    bars = [raw.get(t) for t in range(start, end, BAR)]
    if not all(bars):
        return dict(result, error=q.get("error") or ("等待本根报价" if not bars[-1] else "5分钟线有缺口"))
    volume = sum(b[4] for b in bars)
    avg = sum(sum(b[1:4])*b[4] for b in bars)/(3*volume)
    ratio = bars[-1][4]/mean(b[4] for b in bars[-6:-1]) if len(bars)>=6 else None
    n = len(bars)//3*3
    quarters = [quarter(bars[i:i+3]) for i in range(max(0,n-6),n,3)]
    result.update(price=bars[-1][3], vwap=round(avg,4), ratio=round(ratio,3) if ratio is not None else None,
                  quarters=quarters, bar=bars[-1], quarterEnd=start+n*BAR)
    for side in SIDES:
        target = trigger if side=="long" else None
        result[side] = direction(bars,daily,avg,ratio,quarters,side,proxy,lead,target)
    return result
