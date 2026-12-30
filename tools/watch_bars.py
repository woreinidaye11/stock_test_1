"""Closed watchlist candles. Independent of signal generation, order plans and the batch universe."""
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import date
import json
import logging
import sqlite3
import threading
import time

import market
import setups
import strategy
import today

STEPS = {"1m": 60, "5m": 300}
PHASES = ("regular", "night", "pre", "post")
PLACES = {phase: i for i, phase in enumerate(PHASES)}      # chart.js reads them by number
YAHOO = "Yahoo Finance"
PAGE = 24


def bounds(day, phase):
    start, end = market.session(date.fromisoformat(day))
    return {"regular": (start, end), "night": (start-48600, start-19800),
            "pre": (start-19800, start), "post": (end, end+14400)}[phase]


def candle(symbol, frame, phase, day, stamp, bar, source, kind, now, observed=False):
    o,h,l,c,v = bar[1:6]
    # Missing extended-session volume is not a zero-volume trade.
    volume = int(v) if market.positive(v) else None
    return (symbol, frame, phase, day, stamp, o, h, l, c, volume, source, kind, int(now),
            int(observed and 0 <= now-stamp <= 120))


def minutes(symbol, day, phase, bars, through, now, source=YAHOO, observed=False):
    """Keys use the exclusive end of a bar. Do not fill holes or cross a phase boundary."""
    start, end = bounds(day, phase)
    cutoff = min(end, through, now)
    rows = {b[0]:b for b in bars if start <= b[0] and b[0]+60 <= cutoff and b[0]%60 == 0}
    for t, b in rows.items():
        yield candle(symbol, "1m", phase, day, t+60, b, source, "feed", now, observed)
        if t%300 or not all(t+i*60 in rows for i in range(1,5)):
            continue
        part = [rows[t+i*60] for i in range(5)]
        volume = sum(x[5] for x in part) if all(market.positive(x[5]) for x in part) else None
        combined = (t,b[1],max(x[2] for x in part),min(x[3] for x in part),part[-1][4],volume)
        yield candle(symbol, "5m", phase, day, t+300, combined, source, "aggregate", now, observed)


def samples(symbol, day, points, now):
    """An overnight last-price sample is never an OHLC candle, even if all five minutes have samples."""
    start,end = bounds(day,"night")
    for frame, width in STEPS.items():
        latest = {}
        for t,price in sorted(points):
            stamp = (t//width+1)*width
            if start <= t and stamp <= min(now, end) and market.positive(price):
                latest[stamp] = price
        for stamp, price in latest.items():
            yield candle(symbol, frame, "night", day, stamp, (0,None,None,None,price,None),
                         "Yahoo BOATS", "sample", now, True)


def analysis(history, i):
    """Newest first. Use only contiguous earlier minutes from this session, never future prices."""
    row = dict(history[i])
    if row["kind"] == "sample":
        return row
    window = []
    for b in history[i:i+20]:
        if b["kind"] == "sample":
            break
        if row["frame"] != "1d" and (b["day"] != row["day"] or b["phase"] != row["phase"]
                or b["stamp"] != row["stamp"]-len(window)*STEPS[row["frame"]]):
            break
        window.append(b)
    if len(window)>1:
        row["change"] = round(100*(row["c"]/window[1]["c"]-1), 4)
    for k in (5,20):
        if len(window)>=k:
            row[f"ma{k}"] = round(sum(b["c"] for b in window[:k])/k, 4)
    if len(window)>=15:
        row["rsi"] = market.rsi([b["c"] for b in reversed(window[:15])])
    if len(window)>=6 and all(b["v"] for b in window[:6]):
        row["ratio"] = round(5*row["v"]/sum(b["v"] for b in window[1:6]), 3)
    return row


class Archive:
    def __init__(self, path):
        self.path = path
        self.warning = ""
        self.pending = set()
        self.failed = set()
        self.state = {}
        self.wake = threading.Event()
        with self.db() as conn:
            conn.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS bars(
                    symbol TEXT, frame TEXT, phase TEXT, day TEXT, stamp INTEGER,
                    o REAL,h REAL,l REAL,c REAL NOT NULL,v INTEGER,
                    source TEXT,kind TEXT,recorded INTEGER,live INTEGER,
                    PRIMARY KEY(symbol,frame,stamp,phase)
                ) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS periods ON bars(symbol,frame,phase,day,stamp);
                CREATE TABLE IF NOT EXISTS fetched(symbol TEXT PRIMARY KEY, day TEXT);
            """)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

    def comparison(self, names):
        """A dated study applies only to the exact watchlist on which it was run."""
        try:
            data = json.loads(self.path.with_name("watch-study.json").read_bytes())
            if set(data["sessions_by_symbol"]) == set(names) and data["empty"]["trades"]:
                return data
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return None

    def save(self, rows):
        rows = list(rows)
        if not rows:
            return
        with self.db() as conn:
            # Prefer full bars over samples, and local five-minute aggregates over historical fallback.
            # An original live observation must never become a replay (or vice versa) on a refresh.
            conn.executemany("""
                INSERT INTO bars VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(symbol,frame,stamp,phase) DO UPDATE SET
                    o=excluded.o,h=excluded.h,l=excluded.l,c=excluded.c,v=excluded.v,
                    source=excluded.source,kind=excluded.kind,
                    recorded=CASE WHEN bars.kind='sample' AND excluded.kind!='sample' THEN excluded.recorded ELSE bars.recorded END,
                    live=CASE WHEN bars.kind='sample' AND excluded.kind!='sample' THEN excluded.live ELSE bars.live END
                WHERE (excluded.kind!='sample' OR bars.kind='sample')
                    AND (bars.kind!='aggregate' OR excluded.kind='aggregate')
                    AND NOT (bars.v IS NOT NULL AND excluded.v IS NULL)
                    AND (bars.o,bars.h,bars.l,bars.c,bars.v,bars.kind) IS NOT
                        (excluded.o,excluded.h,excluded.l,excluded.c,excluded.v,excluded.kind)
                """, rows)

    def capture(self, row, now):
        name = row["symbol"]
        for phase, data in [("regular",row), *row.get("extra",{}).items()]:
            if phase not in PHASES or not data.get("minutes"):
                continue
            source = data.get("source",YAHOO)
            delayed = source == "Alpaca BOATS"
            through = min(now-900,data["asOf"]+60) if delayed else min(now,data["asOf"])
            key = (name,phase)
            marker = (data["day"], through//60, len(data["minutes"]), source)
            if self.state.get(key) == marker:
                continue
            self.save(minutes(name,data["day"],phase,data["minutes"],through,now,source,not delayed))
            self.state[key] = marker
        closed = [b for b in row.get("daily",[]) if bounds(b[0],"regular")[1] <= min(now,row["asOf"])]
        if closed and self.state.get((name,"1d")) != closed[-1][:6]:
            self.save(candle(name,"1d","regular",b[0],bounds(b[0],"regular")[1],b,YAHOO,"feed",now,True) for b in closed)
            self.state[name,"1d"] = closed[-1][:6]

    def backfill(self, name, book, pause=.35):
        """Backfill only the selected symbol. Reconstructed signals always go to replay."""
        for frame, period, extended in [("1m","5d",False),("1m","5d",True),("5m","60d",False),("1d","1y",False)]:
            data = market.fetch(name, frame, period, extended=extended)
            now = int(time.time())
            values = list(market.candles(data))
            if not values:
                raise market.FeedError("未取得历史行情")
            if frame == "1d":
                days = {}
                for t,*prices in values:
                    day = market.day_of(t)
                    if not today.shut(day) and market.session(day)[1] <= now:
                        days[str(day)] = (str(day),*prices)
                bars = [days[d] for d in sorted(days)]
                self.save(candle(name,"1d","regular",b[0],bounds(b[0],"regular")[1],b,YAHOO,"feed",now) for b in bars)
                if bars:
                    study = today.study(bars)
                    nine = today.line(study[1],9)
                    signals = {b[0]:setups.daily(study,i,nine) for i,b in enumerate(bars) if i>=130}
                    book.days(name,bars,signals,"replay")
            elif frame == "5m":
                records = []
                for b in values:
                    day = market.day_of(b[0])
                    start,end = market.session(day)
                    if not today.shut(day) and start<=b[0] and b[0]+300<=min(now,end) and b[0]%300==0:
                        records.append(candle(name,frame,"regular",str(day),b[0]+300,b,YAHOO,"feed",now))
                self.save(records)
            else:
                groups = defaultdict(dict)
                for b in values:
                    t = b[0]
                    if t%60 or t+60>now:
                        continue
                    day = market.day_of(t)
                    start,end = market.session(day)
                    if extended:
                        key = market.extra_period(t)
                        if key and not (key[0]=="post" and t==bounds(key[1],"post")[0] and b[5] and b[1]==b[2]==b[3]==b[4]):
                            groups[key][t] = b
                    elif not today.shut(day) and start <= t < end:
                        groups["regular",str(day)][t] = b
                for (phase,day),bucket in groups.items():
                    bars = [bucket[t] for t in sorted(bucket)]
                    if extended and sum(b[5]>0 for b in bars)*2 < len(bars):
                        bars = [(*b[:5],0) for b in bars]
                    self.save(minutes(name,day,phase,bars,now,now))
                    if phase=="regular" and bounds(day,phase)[1] <= now:
                        book.minutes(name,day,phase,bars,bounds(day,phase)[1],0,"replay")
            if pause:
                time.sleep(pause)

    def warm(self, watch):
        """New symbols and missed sessions get their own history without competing with the fast poller."""
        retry = {}
        while True:
            now = time.time()
            try:
                clock = market.market_clock(now)
                # One refresh per completed session. Leave time for closing auction corrections.
                day = clock["day"]
                if clock["open"] or now < clock["close"]+1200:
                    day = strategy.previous(day)
                with watch.lock:
                    names = list(watch.names)
                with self.db() as conn:
                    have = dict(conn.execute("SELECT symbol,day FROM fetched"))
                missing = [s for s in names if have.get(s,"") < day]
                self.pending = set(missing)
                self.failed.intersection_update(missing)
                name = next((s for s in missing if retry.get(s,0) <= now), None)
                if name:
                    try:
                        self.backfill(name,watch.journal)
                        with self.db() as conn:
                            conn.execute("INSERT OR REPLACE INTO fetched VALUES (?,?)",(name,day))
                        self.failed.discard(name)
                        watch.updates.publish("journal")
                    except Exception as exc:
                        logging.warning("Watchlist history %s: %s",name,type(exc).__name__)
                        self.failed.add(name)
                        retry[name] = now+900
                        if isinstance(exc,market.RateLimited):
                            time.sleep(300)
                        else:
                            time.sleep(2)
                    continue
            except Exception:
                logging.exception("Watchlist history unavailable")
            self.wake.wait(60)
            self.wake.clear()

    def collect(self, watch, now):
        with watch.lock:
            names = list(watch.names)
            rows = [watch.rows[n] for n in names if n in watch.rows and n not in watch.errors]
        with watch.nights.lock:
            nights = {n:(watch.nights.quotes[n]["day"],list(watch.nights.points.get(n,{}).values()))
                      for n in names if n in watch.nights.quotes}
        for row in rows:
            self.capture(row, now)
        for name, (day, points) in nights.items():
            key = (name,"sample")
            marker = (day,now//60,len(points))
            if points and self.state.get(key) != marker:
                self.save(samples(name, day, points, now))
                self.state[key] = marker

    def run(self, watch):
        """Keep file writes away from the quote loop, even when no browser is open."""
        while True:
            try:
                self.collect(watch,int(time.time()))
                self.warning = ""
            except Exception:
                logging.exception("Watchlist candle archive unavailable")
                self.warning = "部分行情未写入，正在重试。"
            time.sleep(12)

    def history(self, symbol, frame, extended=False):
        """[start, open, high, low, close, volume, place of the session in PHASES, day], oldest first. Samples without a candle stay out."""
        if frame not in ("1m", "5m"):
            raise ValueError("只有 1 分钟和 5 分钟")
        where = "" if extended else " AND phase='regular'"
        with self.db() as conn:
            rows = conn.execute("""SELECT stamp,o,h,l,c,v,phase,day FROM bars WHERE symbol=? AND frame=? AND kind!='sample' AND o IS NOT NULL"""
                                +where+" ORDER BY stamp", (symbol, frame)).fetchall()
        return [[r["stamp"]-STEPS[frame], *(round(r[k], 4) for k in "ohlc"), r["v"] or 0, PLACES[r["phase"]], r["day"]] for r in rows]

    def report(self, names, frame="5m", phase="", symbol="", day="", page=0):
        if frame not in ("1m","5m","1d") or (phase and phase not in PHASES) or (symbol and symbol not in names):
            raise ValueError("筛选条件无效")
        if day and str(date.fromisoformat(day)) != day:
            raise ValueError("日期无效")
        if frame == "1d":
            phase = "regular"
        rows, totals, covered = [], {}, {}
        where, params = "symbol=? AND frame=?", []
        for k,x in (("phase", phase),("day",day)):
            if x:
                where += " AND "+k+"=?"
                params.append(x)
        count, page = 0, max(0,page)
        with self.db() as conn:
            conn.execute("BEGIN")
            if names:
                query = """SELECT frame,count(*),count(distinct symbol) FROM bars
                           WHERE kind!='sample' AND symbol IN ("""+",".join("?" for _ in names)+") GROUP BY frame"
                for f, n, distinct in conn.execute(query,names):
                    totals[f], covered[f] = n, distinct
            for name in ([symbol] if symbol else names):
                args = (name,frame,*params)
                n = conn.execute("SELECT count(*) FROM bars WHERE "+where,args).fetchone()[0]
                count += n
                if symbol:
                    page = min(page,max(0,(n-1)//PAGE))
                offset,limit = (page*PAGE,PAGE) if symbol else (0,1)
                history = conn.execute("SELECT * FROM bars WHERE "+where+" ORDER BY stamp DESC LIMIT ? OFFSET ?",
                                       (*args,limit+19,offset)).fetchall()
                if not history and not symbol:
                    rows.append(dict(symbol=name,count=0))
                visible = min(limit,len(history))
                if history and frame=="1d" and day:
                    # A date filter restricts displayed rows, not the prior closes used for indicators.
                    history.extend(conn.execute("""SELECT * FROM bars WHERE symbol=? AND frame='1d' AND day<?
                        ORDER BY stamp DESC LIMIT 19""",(name,day)))
                for i in range(visible):
                    rows.append(dict(analysis(history,i),count=n))
        return dict(names=names, totals=totals, covered=covered, rows=rows, frame=frame, phase=phase, symbol=symbol,
                    day=day, count=count, page=page if symbol else 0, size=PAGE, now=int(time.time()),
                    pending=len(self.pending.intersection(names)), failed=sorted(self.failed.intersection(names)), warning=self.warning)
