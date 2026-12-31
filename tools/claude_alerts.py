"""Local watchlist events for a user-started Claude Code Monitor.

No model calls, broker connection or notification credentials. Output is a
small allowlisted JSON event stream, never the board or its private URLs.
"""
import argparse
import http.client
import json
import math
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import market
from quiet_hours import quiet


DB = Path(__file__).resolve().parents[1] / ".kantu-local" / "alerts.sqlite3"
NIGHT = 14 * 3600
SLICE = 29 * 60
EXTENDED_MOVE = 2.0
# The 3x chip ETFs pass 2% on most evenings, so they alert only on bigger moves.
EXTENDED_MOVE_BY_SYMBOL = {"SOXL": 6.0, "SOXS": 6.0}
# Momentum direction alerts are noisy; set True to send them again.
MOMENTUM_ALERTS = False


def get_board(symbol=None):
    conn = http.client.HTTPConnection("127.0.0.1", 8765, timeout=3)
    try:
        conn.request("GET", "/api/board" + ("?symbol=" + symbol if symbol else ""))
        response = conn.getresponse()
        if response.status != 200:
            raise OSError("Dashboard unavailable")
        return json.loads(response.read(2_000_000))
    finally:
        conn.close()


def events(board, now):
    """Emit only current readings. Extended moves never qualify as regular hits."""
    clock = market.market_clock(now)
    phase = clock["phase"]
    if phase == "closed" or board["clock"]["phase"] != phase:
        return []
    result = []
    signal = (board.get("double") or {}).get("signal") or {}
    if signal.get("fresh") and signal["age"] == 0:              # once in some years, after a close
        result.append(dict(symbol="NYSE", event="broad_rise", phase="close", et=signal["fired"]))

    def emit(name, kind, point):
        t, price = point["asOf"], point["price"]
        if not 0 <= now-t <= 120 or not market.positive(price) or (quiet(t) and not quiet(now)):
            return
        tick_clock = market.market_clock(t)
        if tick_clock["phase"] != phase or tick_clock["day"] != clock["day"]:
            return
        # Recover New York time from the corresponding regular session's UTC open.
        opening = (market.session(market.day_of(t))[0] if phase == "regular"
                   else clock["nextOpen"] if phase in ("pre", "night")
                   else market.session(market.day_of(clock["close"]))[0])
        offset = opening % 86400 - (9*3600 + 1800)
        et = datetime.fromtimestamp(t-offset, timezone.utc).strftime("%Y-%m-%d %H:%M")
        result.append(dict(symbol=name, event=kind, phase=phase, price=round(price, 2), et=et))

    for q in board["quotes"]:
        name = q["symbol"]
        if market.symbols([name])[0] != name or q.get("error"):
            continue
        if phase != "regular":
            outer = q.get("outer")
            move = EXTENDED_MOVE_BY_SYMBOL.get(name, EXTENDED_MOVE)
            if outer and not outer["late"] and outer["phase"] == phase and abs(outer["change"]) >= move:
                emit(name, "extended_up" if outer["change"] > 0 else "extended_down", outer)
            continue
        if q.get("stale", True) or name != board["selected"]:
            continue
        d = board["detail"]
        if not d or d["symbol"] != name or d["day"] != clock["day"]:
            continue
        item = board.get("observation")
        if item and item["target"] == clock["day"] and item["state"] in ("hit", "both"):
            emit(name, item["state"], d)
        if not MOMENTUM_ALERTS:
            continue
        bars = d["minutes"][-31:]
        if (len(bars) != 31 or not 0 <= now-bars[-1][0] <= 120
                or any(b[0]-a[0] != 60 for a,b in zip(bars, bars[1:]))
                or not market.positive(d["vwap"])
                or not all(isinstance(d[k], (int,float)) and math.isfinite(d[k]) for k in ("m5","m30"))):
            continue
        if d["m5"] > 0 and d["m30"] > 0 and d["price"] > d["vwap"]:
            emit(name, "momentum_up", d)
        elif d["m5"] < 0 and d["m30"] < 0 and d["price"] < d["vwap"]:
            emit(name, "momentum_down", d)
    return result


def report_event(now):
    try:
        data = json.loads((DB.parent / "claude-reports" / "ready.json").read_bytes())
        slot, finished = data["slot"], data["finished"]
        if (type(slot) is int and type(finished) is int and 0 < slot <= finished
                and 0 <= now - finished < 120 and not quiet(finished) and not quiet(slot)):
            return dict(event="report", slot=slot)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def scan():
    board = get_board()
    names = market.symbols([q["symbol"] for q in board["quotes"]], max(1, len(board["quotes"])))      # the plan may add to the list
    now = int(time.time())
    phase = market.market_clock(now)["phase"]
    readings = events(board, now)
    if phase == "regular":
        for name in names:
            if name != board["selected"]:
                detail = get_board(name)
                if detail["selected"] == name:
                    readings.extend(events(detail, int(time.time())))
    if market.market_clock(time.time())["phase"] != phase:
        readings = []
    report = report_event(int(time.time()))
    if report:
        readings.append(report)
    return dict(phase=phase, symbols=len(names)), readings


def initialize(db):
    db.execute("CREATE TABLE IF NOT EXISTS watch(id INTEGER PRIMARY KEY, expires INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS seen(key TEXT PRIMARY KEY)")


def expiry(db):
    row = db.execute("SELECT expires FROM watch WHERE id=1").fetchone()
    return row[0] if row else 0


def record(db, readings):
    fresh = []
    for item in readings:
        # One alert of each type per ticker and trading session, including
        # across a Monitor renewal or two simultaneous readers.
        key = (("report", item["slot"]) if item["event"] == "report"
               else (item["symbol"], item["phase"], item["event"]))
        if db.execute("INSERT OR IGNORE INTO seen VALUES (?)", (json.dumps(key),)).rowcount:
            fresh.append(item)
    return fresh


def start(db, readings, now):
    with db:
        db.execute("DELETE FROM seen")
        db.execute("INSERT OR REPLACE INTO watch VALUES (1, ?)", (now+NIGHT,))
        record(db, readings)  # do not push a backlog when the user connects
    return now+NIGHT


def output(kind, **details):
    print(json.dumps(dict(kind=kind, **details), separators=(",", ":"), allow_nan=False), flush=True)


FAILURES = (OSError, http.client.HTTPException, KeyError, TypeError, ValueError, IndexError, OverflowError)


def listen(db, until):
    stop = time.monotonic()+SLICE
    failures = 0
    reported = False
    while time.time() < until and expiry(db) == until:
        if time.monotonic() >= stop:
            output("renew")
            return
        muted = quiet(time.time())
        try:
            _, readings = scan()
        except FAILURES:
            failures += 1
            if failures == 3 and not muted and not quiet(time.time()):
                output("offline")
                reported = True
        else:
            if reported and not muted and not quiet(time.time()):
                output("online")
            failures = 0
            reported = False
            with db:
                db.execute("BEGIN IMMEDIATE")
                if expiry(db) != until or time.time() >= until:
                    break
                new = record(db, readings)
            # Still consume sleeping-hour events so a renewal or 07:00 cannot
            # replay a condition that remained true throughout the night.
            if new and not muted and not quiet(time.time()):
                signals = [item for item in new if item["event"] != "report"]
                if signals:
                    output("signals", items=signals)
                if len(signals) < len(new):
                    output("report")
        time.sleep(max(0, min(30, until-time.time(), stop-time.monotonic())))
    output("ended")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--check", action="store_true")
    options.add_argument("--start", action="store_true")
    options.add_argument("--listen", type=int, metavar="EXPIRY")
    options.add_argument("--stop", action="store_true")
    options.add_argument("--can-push", action="store_true", help="check quiet hours immediately before a phone push")
    args = parser.parse_args()
    if args.can_push:
        output("quiet" if quiet(time.time()) else "allowed")
        return 0
    if args.check or args.start:
        try:
            info, readings = scan()
        except FAILURES:
            output("offline")
            return 1
        if args.check:
            output("check", **info, active=len(readings))
            return 0
    DB.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(DB)
    try:
        initialize(db)
        if args.start:
            until = start(db, readings, int(time.time()))
            output("ready", **info, expires=until)
        elif args.stop:
            with db:
                db.execute("DELETE FROM watch")
            output("stopped")
        else:
            listen(db, args.listen)
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
