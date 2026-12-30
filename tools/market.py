"""US chart data. Keep extended quotes separate from the regular-session study."""
import http.client
import json
import math
import re
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone

import today
import overnight
import scan_rules
import setups


DEFAULT = "NVDA TSLA AAPL MSFT AMD SPY MU ORCL HOOD QQQ SOXL SOXS".split()
MAX_SYMBOLS = 24
POLL = 30
FAST_POLL = 15
FOCUS_POLL = 5
UTC = timezone.utc
SYMBOL = re.compile(r"[A-Z]{1,6}(?:-[A-Z])?")


def symbols(values, most=MAX_SYMBOLS):
    if not isinstance(values, list) or not 1 <= len(values) <= most:
        raise ValueError(f"请保留 1 至 {most} 只自选股")
    result = []
    for value in values:
        if not isinstance(value, str):
            raise ValueError("代码格式不正确")
        name = re.sub(r"^(NASDAQ|NYSE|AMEX|NYSEARCA|BATS):", "", value.strip().upper())
        name = name.replace(".", "-")
        if not SYMBOL.fullmatch(name):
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
    close = session(d)[1]
    night = upcoming - 13*3600 - 1800
    pre = upcoming - 5*3600 - 1800
    if active:
        phase, boundary = "regular", close
    elif pre <= now < upcoming:
        phase, boundary = "pre", upcoming
    elif night <= now < pre:
        phase, boundary = "night", pre
    elif close <= now < close + 4*3600:
        phase, boundary = "post", close+4*3600
    else:
        phase, boundary = "closed", night
    latest_night = night if now >= night else session(d)[0]-48600
    return dict(open=active, day=str(d), close=close, nextOpen=upcoming,
                latestNight=latest_night, phase=phase, boundary=boundary)


def stale(row, clock, now):
    if row["day"] != clock["day"]:
        return True
    return min(now, clock["close"]) - row["asOf"] > 120


def delay(clock, now, viewing=False):
    if clock["phase"] != "closed":
        return FAST_POLL if viewing else POLL
    return max(1, clock["boundary"] - now + 2)


class FeedError(Exception):
    pass


class RateLimited(FeedError):
    pass


YEAR = 252      # sessions in the daily chart


class UnknownSymbol(FeedError):
    pass


def fetch(symbol, interval, period=None, extended=False):
    period = period or ("1d" if interval == "1m" else "1y")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={period}&interval={interval}"
    if extended:
        url += "&includePrePost=true"
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Kantu/1.0",
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=7) as response:
            chart = json.loads(response.read(2_000_000))["chart"] or {}
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise RateLimited("行情源限流，稍后重试") from exc
        if exc.code == 404:
            raise UnknownSymbol("未找到代码或暂无行情") from exc
        raise FeedError(f"行情源返回 HTTP {exc.code}") from exc
    except (OSError, http.client.HTTPException) as exc:     # also an answer that was cut off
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
    if not result.get("timestamp"):         # no trade in the period, as in the first seconds of a session
        return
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


def minute_study(bars, start=None):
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
    if start is None:
        start = session(day_of(bars[-1][0]))[0]
    missing = (bars[-1][0]-start)//60 + 1 - len(bars)
    return dict(minutes=points, missing=missing, m5=change(5), m30=change(30), rsi=rsi(list(prices.values())),
                vwap=points[-1][-1], volume=volume)


STOCKS = set(today.NAMES)       # tickers to look for in the names of funds. The quarterly list adds its own.


def leveraged(meta):
    """Multiple, direction and, for a single-stock fund, the stock if we know it. None for ordinary shares.

    Read from the full name. Yahoo cuts the short one, which can leave the first letter of a ticker.
    """
    name = meta.get("longName") or ""
    if meta.get("instrumentType") != "ETF":
        return None
    words = re.findall(r"[A-Za-z]+", re.sub(r"S&P ?\d*|U\.S\.", " ", name))
    found = re.search(r"\b([1-4](?:\.\d+)?)x\b", name, re.I)
    multiple = float(found[1]) if found else 3. if re.search(r"\bUltraPro\b", name) else 2. if re.search(r"\bUltra", name) else None
    if not multiple:
        return None
    # Short tickers are also ordinary letters, so they only count between the words that surround a ticker.
    stock = next((w.upper() for before, w, after in zip(["", *words], words, [*words[1:], ""]) if w.upper() in STOCKS
                  and (len(w) > 2 or w.isupper() and before.lower() in ("long", "daily") and after.lower() in ("bull", "daily"))),
                 None) if found else None
    return dict(multiple=multiple, inverse=bool(re.search(r"\b(bear|short|inverse)\b|UltraShort", name, re.I)), stock=stock)


def analyze(symbol, minute, history):
    m = minute["meta"]
    stamp, price = m.get("regularMarketTime"), m.get("regularMarketPrice")
    if not positive(stamp) or not positive(price) or stamp > time.time()+120:
        raise FeedError("行情时间或价格异常")
    day = str(day_of(stamp))
    bars = intraday(minute, stamp)
    last = bars[-1]
    if stamp-last[0] < 60 or last[0]+60 == session(day_of(stamp))[1]:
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
    levels = setups.metrics(study, len(daily)-1) if test else {}
    # The odds behind it are those of single stocks. Funds have rules of their own.
    scan = scan_rules.reading([b[4] for b in daily], test["turnover"], [b[2]/b[3]-1 for b in daily[-5:]],
                              stamp < session(day_of(stamp))[1]) if test and m.get("instrumentType") != "ETF" else None
    chart = [[bar[0], *(round(v, 4) for v in bar[1:]), *(round(s[i], 4) if i+1 >= n else None
              for s, n in zip(study[2:], (10, 21, 50)))] for i, bar in enumerate(daily)]
    return dict(symbol=symbol, day=day, asOf=int(stamp), price=round(price, 4), prev=yesterday,
                name=str(m.get("shortName") or m.get("longName") or symbol)[:70],
                change=round(100*(price/yesterday-1), 3) if positive(yesterday) else None,
                check=test, scan=scan, signal=match["k"] if match else None, daily=chart[-YEAR:], regularRange=[high, low],
                side=levels.get("side"), levels=levels,
                leveraged=leveraged(m), ma200=round(sum(study[1][-200:])/200, 4) if len(daily) >= 200 else None,
                fetched=int(time.time()), **minute_info)


def extra_period(t):
    """Return the local trading date and phase. The night before Monday belongs to Monday."""
    d = day_of(t)
    start, _ = session(d)
    if not today.shut(d):
        if start-48600 <= t < start-19800:
            return "night", str(d)
        if start-19800 <= t < start:
            return "pre", str(d)
    # After 19:00 EST the UTC date is already tomorrow.
    d = day_of(t-5*3600)
    end = session(d)[1]
    if not today.shut(d) and end <= t < end+4*3600:
        return "post", str(d)
    return None


def extra_series(bars, daily, now, source="Yahoo Finance", summary=False):
    groups = {}
    for t,o,h,l,c,v in bars:
        period = extra_period(t)
        if not period or t > now+60:
            continue
        phase, day = period
        if phase not in groups or day > groups[phase][0]:
            groups[phase] = (day, {})
        date_key, group = groups[phase]
        if day != date_key:
            continue
        minute = t//60*60
        old = group.get(minute)
        if old:
            o,h,l,v = old[1],max(old[2],h),min(old[3],l),max(old[5],v)
        group[minute] = [t,o,h,l,c,v]
    result = {}
    for phase, (day, points) in groups.items():
        base = [b for b in daily if b[0] < day or (phase=="post" and b[0]==day)]
        if not base:
            continue
        ref = base[-1]
        if phase == "post" and ref[0] != day:
            continue
        if phase != "post" and str(today.after(date.fromisoformat(ref[0]))) != day:
            continue
        series = [[tm, *points[tm][1:]] for tm in sorted(points)]
        # Yahoo's first after-hours point can be the closing auction print.
        # Its volume belongs to the regular close, not the following session.
        if phase == "post" and source == "Yahoo Finance" and series[0][0] == session(date.fromisoformat(day))[1]:
            if series[0][1] == series[0][2] == series[0][3] == series[0][4] and series[0][5] > 0:
                series.pop(0)
                if not series:
                    continue
        if source == "Yahoo Finance" and sum(b[5] > 0 for b in series) < len(series)/2:
            for bar in series:
                bar[5] = 0
        stamp, price = points[series[-1][0]][0],series[-1][4]
        entry = dict(day=day, phase=phase, price=round(price,4), asOf=stamp, source=source,
                     ref=ref[4], change=round(100*(price/ref[4]-1),3))
        if not summary:
            entry.update(minute_study(series, series[0][0]))
            entry.update(high=max(b[2] for b in series), low=min(b[3] for b in series),
                         refHigh=ref[2], refLow=ref[3], ema=ref[7])
        result[phase] = entry
    return result


def phase_day(clock, phase):
    return str(day_of(clock["nextOpen"])) if phase in ("night","pre") else clock["day"]


def current_extra(row, clock):
    phase = clock["phase"]
    data = row.get("extra", {}).get(phase)
    if data and data["day"] == phase_day(clock, phase):
        return data


def years(symbol, period="10y"):
    """Daily bars with the three averages, for the chart far back. The source has already taken splits out."""
    bars = [(str(day_of(t)), *values) for t, *values in candles(fetch(symbol, "1d", period))]
    closes = [b[4] for b in bars]
    lines = [today.line(closes, n) for n in (10, 21, 50)]
    return [[bar[0], *(round(v, 4) for v in bar[1:]), *(round(s[i], 4) if i+1 >= n else None for s, n in zip(lines, (10, 21, 50)))]
            for i, bar in enumerate(bars)]


class Feed:
    """Each worker updates a different symbol. Reuse the year's history within a session."""
    def __init__(self):
        self.history = {}
        self.regular = {}
        self.ext = {}

    def regular_row(self, symbol):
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

    def read(self, symbol):
        now = int(time.time())
        clock = market_clock(now)
        row = self.regular.get(symbol)
        if (not row or clock["open"] or row["day"] != clock["day"]
                or row["fetched"] < clock["close"]+1200 or now-row["fetched"] > 3600):
            row = self.regular_row(symbol)
            self.regular[symbol] = row
        cached = self.ext.get(symbol)
        if not cached or not clock["open"] or now-cached[0] > 900:
            try:
                source = fetch(symbol, "1m", extended=True)
                data = extra_series(candles(source), row["daily"], now)
                if overnight.enabled():
                    try:
                        night = overnight.bars(symbol, clock, now)
                        data.update(extra_series(night, row["daily"], now, "Alpaca BOATS"))
                    except overnight.Unavailable as exc:
                        return dict(row, extra=data, extraError=str(exc))
                cached = self.ext[symbol] = (now, data)
            except RateLimited:
                # Let Watch schedule a backoff instead of retrying on every live refresh.
                raise
            except (FeedError, OSError, KeyError, ValueError, TypeError):
                return dict(row, extra=cached[1] if cached else {}, extraError="盘外行情更新失败")
        return dict(row, extra=cached[1], extraFetched=cached[0])


def with_readings(row, now):
    """Keep partial candles visible on the chart, excluded from both confirmations."""
    def add(data):
        end = min(now, data["asOf"])
        if data.get("source") == "Alpaca BOATS":
            end = min(now-900, data["asOf"]+60)
        elif "phase" not in data:
            end = min(end, session(date.fromisoformat(data["day"]))[1])
        return dict(data, entries=setups.readings(data["minutes"], end))
    return dict(add(row), extra={k: add(v) for k, v in row.get("extra", {}).items()})
