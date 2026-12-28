"""Append-only signal identities and fixed-window outcomes from observed bars."""
from contextlib import closing, contextmanager
from datetime import date
import logging
import sqlite3
import time

import market
import setups
import today


def close_time(day):
    return market.session(date.fromisoformat(day))[1]


def after_five(day):
    d = date.fromisoformat(day)
    for _ in range(5):
        d = today.after(d)
    return market.session(d)[1]


def phase_end(day, phase):
    opening, close = market.session(date.fromisoformat(day))
    return {"night": opening-19800, "pre": opening, "regular": close, "post": close+14400}[phase]


class Journal:
    """One short transaction per symbol. The server and CLI share a local SQLite file."""
    def __init__(self, path):
        self.path = path
        self.warning = ""
        with self.db() as conn:
            conn.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS events(
                  id INTEGER PRIMARY KEY, origin TEXT, symbol TEXT, day TEXT, phase TEXT, frame TEXT,
                  stamp INTEGER, recorded INTEGER, side TEXT, price REAL, stop REAL, source TEXT,
                  ratio REAL, avwap REAL, expiry INTEGER, expected INTEGER,
                  seen INTEGER DEFAULT 0, last INTEGER, movement REAL, best REAL, worst REAL,
                  stopAt INTEGER, stopPrice REAL, complete INTEGER DEFAULT 0,
                  UNIQUE(origin, symbol, frame, phase, stamp)
                );
                CREATE INDEX IF NOT EXISTS pending ON events(origin,symbol,frame,complete,stamp);
                CREATE INDEX IF NOT EXISTS recent ON events(origin, stamp DESC);
            """)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

    def safely(self, method, *args):
        try:
            method(*args)
        except Exception:
            logging.exception("Signal journal update failed")
            self.warning = "部分信号未写入，请检查本机日志或磁盘空间。"

    @staticmethod
    def insert(conn, origin, symbol, day, phase, frame, stamp, side, price, stop, source,
               expiry, expected, ratio=None, avwap=None):
        conn.execute("""INSERT OR IGNORE INTO events
          (origin,symbol,day,phase,frame,stamp,recorded,side,price,stop,source,
           expiry,expected,ratio,avwap) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (origin, symbol, day, phase, frame, stamp, int(time.time()), side, price,
                      stop, source, expiry, expected, ratio, avwap))

    @staticmethod
    def follow(conn, origin, symbol, phase, daily, bars, source):
        """Bars are keyed by exclusive close times. Never count the signal candle.

        Recalculate from the whole observed window so duplicates, missing minutes
        and late gap fills are safe. The stop is a separate diagnostic; continue
        measuring excursions over the full horizon after a stop.
        """
        if not bars:
            return
        pending = conn.execute("""SELECT * FROM events WHERE origin=? AND symbol=? AND phase=? AND source=?
          AND (frame='1d')=? AND complete=0 AND stamp<? AND expiry>=?""",
                               (origin, symbol, phase, source, daily, bars[-1][0], bars[0][0]))
        for event in pending.fetchall():
            points = [b for b in bars if event["stamp"] < b[0] <= event["expiry"]]
            if not points or len(points) < event["seen"]:
                continue
            side = 1 if event["side"] == "long" else -1
            def move(px):
                return side*(px/event["price"]-1)*100
            moves = [move(px) for b in points for px in b[2:4]]
            stop_at = stop_price = None
            for ts, o, h, l, *_ in points:
                if (l <= event["stop"] if side == 1 else h >= event["stop"]):
                    stop_at = ts
                    stop_price = (min if side == 1 else max)(o, event["stop"])
                    break
            complete = len(points) == event["expected"] and points[-1][0] == event["expiry"]
            conn.execute("""UPDATE events SET seen=?, last=?, movement=?, best=?, worst=?,
              stopAt=?, stopPrice=?, complete=? WHERE id=?""",
                         (len(points), points[-1][0], move(points[-1][4]), max(0, max(moves)),
                          min(0, min(moves)), stop_at, stop_price, complete, event["id"]))

    def days(self, symbol, bars, signals, origin="live", source="Yahoo Finance"):
        """signals maps eligible completed dates to long/short. Rows are ascending."""
        with self.db() as conn:
            series = [(close_time(b[0]), *b[1:5]) for b in bars]
            for b, candle in zip(bars, series):
                day, _, h, l, c = b[:5]
                side = signals.get(day)
                if side:
                    self.insert(conn, origin, symbol, day, "regular", "1d", candle[0], side,
                                c, l if side == "long" else h, source, after_five(day), 5)
            self.follow(conn, origin, symbol, "regular", True, series, source)

    def minutes(self, symbol, day, phase, bars, through, start, origin="live", source="Yahoo Finance"):
        expiry = phase_end(day, phase)
        through = min(through, expiry)
        closed = [b for b in bars if b[0]+60 <= through]
        signals = list(setups.events(closed, start, through))
        with self.db() as conn:
            for s in signals:
                stamp = s["end"]
                until = min(stamp+1800, expiry)
                anchor = s["low" if s["side"] == "long" else "high"]
                self.insert(conn, origin, symbol, day, phase, str(s["width"])+"m", stamp, s["side"],
                            s["price"], s["stop"], source, until, (until-stamp)//60, s["ratio"], anchor["value"])
            self.follow(conn, origin, symbol, phase, False, [(b[0]+60, *b[1:5]) for b in closed], source)

    def watch(self, row, now):
        clock = market.market_clock(now)
        name = row["symbol"]
        if not clock["open"] and row["day"] == clock["day"] and row["asOf"] >= clock["close"]:
            self.days(name, row["daily"][-8:], {row["day"]: row.get("side")})
        for phase, data in [("regular", row), *row.get("extra", {}).items()]:
            if data.get("source") == "Alpaca BOATS":
                # This endpoint deliberately lags by at least 15 minutes. Its
                # timestamps are the starts of minutes already known to be closed.
                self.minutes(name, data["day"], phase, data["minutes"], min(now-900, data["asOf"]+60),
                             0, "replay", data["source"])
                continue
            # Closed sessions can finish an existing observation but never start a new one.
            active = (phase == clock["phase"] and data["day"] == market.phase_day(clock, phase)
                      and 0 <= now-data["asOf"] <= 120 and (phase == "regular" or not row.get("extraError")))
            cutoff = min(now, data["asOf"])
            start = now-121 if active else cutoff
            self.minutes(name, data["day"], phase, data["minutes"], cutoff, start,
                         source=data.get("source", "Yahoo Finance"))

    def report(self, origin="live", frame="", side="", symbol="", page=0, size=12, outcome="", phase="", names=None):
        if origin not in ("live", "replay") or frame not in ("", "1d", "1m", "5m") or side not in ("", "long", "short"):
            raise ValueError("Invalid filter")
        if phase not in ("", "regular", "post", "night", "pre"):
            raise ValueError("Invalid session")
        where, args = "origin=?", [origin]
        if names is not None:
            where += " AND symbol IN ("+",".join("?" for _ in names)+")" if names else " AND 0"
            args.extend(names)
        for key, val in (("frame", frame), ("side", side), ("symbol", symbol), ("phase", phase)):
            if val:
                where += " AND "+key+"=?"
                args.append(val)
        now = int(time.time())
        if outcome == "stopped":
            where += " AND stopAt IS NOT NULL"
        elif outcome == "negative":
            where += " AND complete=1 AND movement<0"
        elif outcome == "incomplete":
            where += " AND complete=0 AND expiry<?"
            args.append(now-120)
        elif outcome == "open":
            where += " AND complete=0 AND expiry>=?"
            args.append(now-120)
        elif outcome:
            raise ValueError("Invalid outcome")
        with self.db() as conn:
            stats = dict(conn.execute("""SELECT COUNT(*) AS total, COUNT(CASE WHEN complete=1 THEN 1 END) AS done,
                COUNT(CASE WHEN complete=1 AND movement>0 THEN 1 END) AS positive,
                COUNT(CASE WHEN complete=1 AND stopAt IS NOT NULL THEN 1 END) AS stopped,
                COUNT(CASE WHEN complete=0 AND expiry<? THEN 1 END) AS incomplete,
                AVG(CASE WHEN complete=1 THEN movement END) AS average FROM events WHERE """+where,
                                      [now-120, *args]).fetchone())
            page = min(max(0, page), max(0, (stats["total"]-1)//size))
            rows = [dict(r) for r in conn.execute("SELECT * FROM events WHERE "+where+
                    " ORDER BY stamp DESC,id DESC LIMIT ? OFFSET ?", [*args, size, page*size])]
        return dict(origin=origin, rows=rows, page=page, size=size, stats=stats,
                    now=now, warning=self.warning)
