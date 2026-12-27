"""Read regular-session US charts. No brokerage connection or credentials."""
import json
import math
import re
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone

import today


DEFAULT = "NVDA TSLA AAPL MSFT AMD SPY MU ORCL HOOD QQQ SOXL SOXS".split()
MAX_SYMBOLS = 20
POLL = 30
UTC = timezone.utc


def symbols(values):
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_SYMBOLS:
        raise ValueError("请保留 1 至 20 只自选股")
    result = []
    for value in values:
        if not isinstance(value, str):
            raise ValueError("代码格式不正确")
        name = re.sub(r"^(NASDAQ|NYSE|AMEX|NYSEARCA|BATS):", "", value.strip().upper())
        name = name.replace(".", "-")
        if not re.fullmatch(r"[A-Z]{1,6}(?:-[A-Z])?", name):
            raise ValueError("请输入美股代码，例如 NVDA、BRK.B")
        if name not in result:
            result.append(name)
    return result


def session(day):
    """NYSE cash session in UTC. US DST since 2007 changes on non-trading Sundays.

    This also works on Windows installations without an IANA time zone package.
    """
    march = date(day.year, 3, 8)
    nov = date(day.year, 11, 1)
    summer = march + timedelta(days=6-march.weekday()) <= day < nov + timedelta(days=6-nov.weekday())
    start = int(datetime(day.year, day.month, day.day, 13 if summer else 14, 30, tzinfo=UTC).timestamp())
    return start, start + (210 if str(day) in today.HALF else 390) * 60


def market_clock(now):
    # The regular session opens and closes on the same UTC date.
    d = datetime.fromtimestamp(now, UTC).date()
    start, end = session(d)
    active = not today.shut(d) and start <= now < end
    upcoming = start if not today.shut(d) and now < start else session(today.after(d))[0]
    if now < start:
        d -= timedelta(days=1)
    while today.shut(d):
        d -= timedelta(days=1)
    return dict(open=active, day=str(d), close=session(d)[1], nextOpen=upcoming)


def stale(row, clock, now):
    if row["day"] != clock["day"]:
        return True
    return min(now, clock["close"]) - row["asOf"] > 120


def delay(clock, now):
    if clock["open"]:
        return POLL
    # Check for late prints after the closing auction, then sleep until the open.
    if now - clock["close"] < 1200:
        return 180
    return max(1, clock["nextOpen"] - now + 2)


class FeedError(Exception):
    pass


class RateLimited(FeedError):
    pass


def fetch(symbol, interval, period=None):
    period = period or ("1d" if interval == "1m" else "1y")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={period}&interval={interval}"
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Kantu/1.0",
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=7) as response:
            chart = json.loads(response.read(2_000_000))["chart"]
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise RateLimited("行情源限流，稍后重试") from exc
        if exc.code == 404:
            raise FeedError("未找到代码或暂无行情") from exc
        raise FeedError(f"行情源返回 HTTP {exc.code}") from exc
    except OSError as exc:
        raise FeedError("行情源连接失败") from exc
    if not chart.get("result"):
        raise FeedError("行情源没有返回数据")
    result = chart["result"][0]
    m = result["meta"]
    if (m.get("symbol") != symbol or m.get("currency") != "USD"
            or m.get("exchangeTimezoneName") != "America/New_York"
            or m.get("instrumentType") not in ("EQUITY", "ETF")):
        raise FeedError("只支持美元计价的美股和 ETF")
    return result


def positive(n):
    return isinstance(n, (int, float)) and math.isfinite(n) and n > 0


def candles(result):
    q = result["indicators"]["quote"][0]
    for t, o, h, l, c, v in zip(result["timestamp"], *(q[k] for k in ("open", "high", "low", "close", "volume"))):
        if all(positive(x) for x in (t, o, h, l, c)) and l <= h:
            yield (int(t), o, max(h, o, c), min(l, o, c), c, int(v) if positive(v) else 0)


def day_of(t):
    return datetime.fromtimestamp(t, UTC).date()


def intraday(result, as_of):
    """Drop other sessions. Fold Yahoo's extra price marker into the last candle."""
    start, end = session(day_of(as_of))
    by_time = {}
    for t, o, h, l, c, v in candles(result):
        if not start <= t <= min(as_of, end + 60):
            continue
        minute = min(t // 60 * 60, end - 60)
        if minute in by_time:
            _, first, high, low, _, volume = by_time[minute]
            o, h, l, v = first, max(h, high), min(l, low), max(v, volume)
        by_time[minute] = [minute, o, h, l, c, v]
    if not by_time:
        raise FeedError("暂无本交易日的分钟线")
    return [by_time[t] for t in sorted(by_time)]


def rsi(values, period=14):
    if len(values) <= period:
        return None
    moves = [y-x for x, y in zip(values, values[1:])]
    up = sum(max(x, 0) for x in moves[:period]) / period
    down = sum(max(-x, 0) for x in moves[:period]) / period
    for change in moves[period:]:
        up = ((period-1)*up + max(change, 0)) / period
        down = ((period-1)*down + max(-change, 0)) / period
    return round(100*up/(up+down), 1) if up+down else 50.0


def minute_study(bars):
    total, volume = 0, 0
    points, prices = [], {}
    for t, o, h, l, c, v in bars:
        total += v * (h+l+c)/3
        volume += v
        prices[t] = c
        points.append([t, *(round(x, 4) for x in (o, h, l, c)), v, round(total/volume, 4) if volume else None])
    def change(n):
        old = prices.get(t - n*60)
        return round(100*(c/old-1), 3) if old else None
    missing = (bars[-1][0]-session(day_of(bars[-1][0]))[0])//60 + 1 - len(bars)
    return dict(minutes=points, missing=missing, m5=change(5), m30=change(30), rsi=rsi(list(prices.values())),
                vwap=points[-1][-1], volume=volume)


def analyze(symbol, minute, history):
    m = minute["meta"]
    stamp, price = m.get("regularMarketTime"), m.get("regularMarketPrice")
    if not positive(stamp) or not positive(price) or stamp > time.time()+120:
        raise FeedError("行情时间或价格异常")
    day = str(day_of(stamp))
    bars = intraday(minute, stamp)
    last = bars[-1]
    if stamp-last[0] <= 90:
        last[2], last[3], last[4] = max(last[2], price), min(last[3], price), price
    minute_info = minute_study(bars)
    past = {str(day_of(t)): (str(day_of(t)), *values) for t, *values in history if str(day_of(t)) <= day}
    # Keep the previous completed daily candles. Replace today's partial bar exactly once.
    current = past.pop(day, None)
    opening = current[1] if current else bars[0][1]
    high = max([price, *[b[2] for b in bars], m.get("regularMarketDayHigh") or 0, current[2] if current else 0])
    low = min([price, *[b[3] for b in bars], m.get("regularMarketDayLow") or price, current[3] if current else price])
    volume = m.get("regularMarketVolume") or minute_info["volume"]
    daily = [past[k] for k in sorted(past)]
    yesterday = m.get("previousClose") or (daily[-1][4] if daily else None)
    daily.append((day, opening, max(high, opening), min(low, opening), price, volume))
    study = today.study(daily)
    test = today.pullback(study, len(daily)-1)
    match = today.fit(study, len(daily)-1)
    chart = [[bar[0], *(round(v, 4) for v in bar[1:]), *(round(s[i], 4) if i+1 >= n else None
              for s, n in zip(study[2:], (10, 21, 50)))] for i, bar in enumerate(daily)]
    return dict(symbol=symbol, day=day, asOf=int(stamp), price=round(price, 4), prev=yesterday,
                name=str(m.get("shortName") or m.get("longName") or symbol)[:70],
                change=round(100*(price/yesterday-1), 3) if positive(yesterday) else None,
                check=test, signal=match["k"] if match else None, daily=chart[-100:],
                fetched=int(time.time()), **minute_info)


class Feed:
    """Each worker updates a different symbol. Reuse the year's history within a session."""
    def __init__(self):
        self.history = {}

    def read(self, symbol):
        minute = fetch(symbol, "1m")
        stamp = minute["meta"].get("regularMarketTime")
        if not positive(stamp):
            raise FeedError("无有效报价时间")
        day = day_of(stamp)
        cached = self.history.get(symbol)
        if not cached or cached[0] != day:
            bars = list(candles(fetch(symbol, "1d")))
            if not bars:
                raise FeedError("未取得日线")
            self.history[symbol] = (day, bars)
        return analyze(symbol, minute, self.history[symbol][1])
