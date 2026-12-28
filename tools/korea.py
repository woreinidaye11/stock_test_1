"""Read-only Korean market context, independent of the US session clock."""
from datetime import datetime, timedelta, timezone
import http.client
import json
import math
import threading
import time
import urllib.request

from updates import Updates


KST = timezone(timedelta(hours=9))
NAMES = {"000660": "SK 海力士", "005930": "三星电子", "KOSPI": "KOSPI"}
BASE = "https://polling.finance.naver.com/api/realtime/domestic/"
MAX_LAG = 120
MIN_POLL = 7
DAY_POLL = 30


def number(raw):
    value = float(str(raw).replace(",", ""))
    if not math.isfinite(value):
        raise ValueError("Non-finite price")
    return value


def quote(item, now):
    key = item["itemCode"]
    exchange = item["stockExchangeType"]
    if exchange["code"] != "KS" or exchange["zoneId"] != "Asia/Seoul":
        raise ValueError("Wrong market")
    dt = datetime.fromisoformat(item["localTradedAt"])
    if dt.utcoffset() != KST.utcoffset(None) or dt.timestamp() > now+30:
        raise ValueError("Invalid Korean exchange time")
    # Top-level regular prices only. NXT and after-hours fields are separate.
    price = number(item["closePrice"])
    prev = price-number(item["compareToPreviousClosePrice"])
    opening, high, low = (number(item[k+"Price"]) for k in ("open", "high", "low"))
    if min(low, prev) <= 0 or low > min(opening, price) or high < max(opening, price):
        raise ValueError("Invalid Korean OHLC")
    status = item["marketStatus"]
    if item.get("tradeStopType", {}).get("name", "TRADING") != "TRADING":
        status = "HALTED"
    return dict(symbol=key, name=NAMES[key], price=price, previous=prev, open=opening, high=high, low=low,
                change=round(100*(price/prev-1), 3), gap=round(100*(opening/prev-1), 3),
                rebound=round(100*(price/opening-1), 3), day=dt.date().isoformat(),
                asOf=int(dt.timestamp()), status=status)


def fetch(path):
    req = urllib.request.Request(BASE+path, headers={"Accept":"application/json", "User-Agent":"Mozilla/5.0 Kantu/1.0"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read(250_000))


def evaluate(quotes, now, failed=False):
    rows = [dict(quotes[k]) for k in NAMES if k in quotes]
    result = dict(rows=rows, state="missing", now=now, source="Naver Finance")
    if len(rows) != len(NAMES):
        return result
    current = datetime.fromtimestamp(now, KST)
    stamps = [r["asOf"] for r in rows]
    status = {r["status"] for r in rows}
    if failed or len({r["day"] for r in rows}) != 1:
        result["state"] = "stale"
    elif status <= {"CLOSE", "CLOSED"}:
        result["state"] = "closed"
    elif status != {"OPEN"} or rows[0]["day"] != current.date().isoformat():
        result["state"] = "stale"
    elif now-min(stamps) > MAX_LAG or max(stamps)-min(stamps) > 60:
        result["state"] = "stale"
    else:
        result["state"] = "open"
    if result["state"] not in ("open", "closed"):
        return result
    for row in rows[:2]:
        row["relative"] = round(row["change"]-rows[2]["change"], 3)
    result["meanRelative"] = round(sum(r["relative"] for r in rows[:2])/2, 3)
    result["direction"] = ("weaker" if all(r["relative"] < 0 for r in rows[:2]) else
                           "stronger" if all(r["relative"] > 0 for r in rows[:2]) else "mixed")
    return result


def delay(now):
    # Probe across the usual session and allow for an exceptional opening time.
    local = datetime.fromtimestamp(now, KST)
    if local.weekday() < 5 and 8 <= local.hour < 17:
        return DAY_POLL
    return 600


class KoreaFeed:
    def __init__(self, updates=None):
        self.updates = updates or Updates()
        self.lock = threading.Lock()
        self.quotes = {}
        self.failed = False
        self.minimum = MIN_POLL

    def update(self):
        stocks, index = fetch("stock/000660,005930"), fetch("index/KOSPI")
        minimum = max(MIN_POLL, *(math.ceil(number(p.get("pollingInterval", 0))/1000)
                                  for p in (stocks, index)))
        if minimum > 3600:
            raise ValueError("Unexpected Korea polling interval")
        raw = stocks["datas"] + index["datas"]
        now = int(time.time())
        rows = {item["itemCode"]: quote(item, now) for item in raw}
        if set(rows) != set(NAMES):
            raise ValueError("Incomplete Korea snapshot")
        with self.lock:
            if any(k in self.quotes and row["asOf"] < self.quotes[k]["asOf"] for k, row in rows.items()):
                raise ValueError("Old Korea snapshot")
            self.quotes, self.failed, self.minimum = rows, False, minimum

    def snapshot(self):
        with self.lock:
            return evaluate(self.quotes, int(time.time()), self.failed)

    def wait(self, failures):
        interval = delay(time.time())
        normal = max(interval, self.minimum)
        if failures:
            time.sleep(max(normal, DAY_POLL*2**failures))
        elif interval == DAY_POLL and self.quotes and all(row["status"] == "OPEN" for row in self.quotes.values()):
            # A page opened during the idle wait. Respect both endpoints' polling intervals.
            start = time.monotonic()
            if self.updates.viewing(normal, korea=True):
                time.sleep(max(0, self.minimum - (time.monotonic()-start)))
        else:
            time.sleep(normal)

    def run(self):
        failures = 0
        while True:
            try:
                self.update()
                failures = 0
            except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, http.client.HTTPException):
                with self.lock:
                    self.failed = True
                failures = min(4, failures+1)
            self.updates.publish("korea")
            self.wait(failures)
