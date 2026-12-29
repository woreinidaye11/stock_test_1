"""Read-only opening and overnight research. Never calls trading or notification code."""
from datetime import date
import json
import logging
from pathlib import Path
import time

import market
import nq_nights
import open_fit
import today

REPORT = Path(__file__).resolve().parents[1]/"fit-results.json"


def session_day(clock):
    return str(market.day_of(clock["nextOpen"])) if clock["phase"] in ("pre", "night") else clock["day"]


def change(price, base):
    return round((price/base-1)*100, 4) if market.positive(price) and market.positive(base) else None


def history(conn, symbol, day, now):
    bars = conn.execute("""SELECT day,o,c FROM bars WHERE symbol=? AND phase='regular' AND frame='1d'
        AND day < ? AND stamp <= ? ORDER BY day DESC LIMIT 200""", (symbol, day, now))
    return list(reversed([tuple(row) for row in bars]))


def continuous(rows, day):
    dates = [r[0] for r in rows]+[day]
    return (len(rows) == 200 and all(market.positive(o) and market.positive(c) for _, o, c in rows)
            and all(str(today.after(date.fromisoformat(a))) == b for a, b in zip(dates, dates[1:])))


def reference(conn, symbol, d, opening, previous, close, nights, now):
    day = date.fromisoformat(d)
    start, _ = market.session(day)
    _, cutoff = nq_nights.window(day)
    half = conn.execute("""SELECT c FROM bars WHERE symbol=? AND phase='regular' AND day=? AND
        frame IN ('5m','1m') AND stamp=? AND stamp<=? ORDER BY frame LIMIT 1""",
        (symbol, d, start+1800, now)).fetchone()
    # The local BOATS archive has last-price samples, not OHLC bars. Bound their age and
    # require that we really had the sample at 01:00. Never substitute a sector estimate.
    tick = conn.execute("""SELECT c,stamp FROM bars WHERE symbol=? AND phase='night' AND day=?
        AND frame='1m' AND stamp>? AND stamp<=? AND recorded<=? ORDER BY stamp DESC LIMIT 1""",
        (symbol, d, cutoff-120, cutoff, cutoff)).fetchone() if now >= cutoff else None
    nq = nights.get(d) if now >= cutoff else None
    return dict(day=d, opening=opening, gap=change(opening, previous), half=change(half[0], opening) if half else None,
                body=change(close, opening), overnight=change(tick[0], previous) if tick else None,
                nq=change(nq[1], nq[0]) if nq else None)


def describe(conn, symbol, day, now, row, nights, models):
    prior = history(conn, symbol, day, now)
    start, end = market.session(date.fromisoformat(day))
    # Do not interpret the oldest available late minute as an opening print.
    current = conn.execute("""SELECT o,c FROM bars WHERE symbol=? AND phase='regular' AND
        frame='1d' AND day=? AND stamp<=?""", (symbol, day, now)).fetchone()
    opening, close = current or (None, None)
    if (not current and now >= start and row and row.get("day") == day and row.get("daily")
            and row["daily"][-1][0] == day and row.get("minutes") and row["minutes"][0][0] == start
            and start <= row["asOf"] <= now):
        opening = row["daily"][-1][1]
        if row["asOf"] >= end:
            close = row["daily"][-1][4]
    price_rows = [*prior[-6:], (day, opening, close)]
    recent = [reference(conn, symbol, d, o, prev if str(today.after(date.fromisoformat(p))) == d else None,
                        c, nights, now) for (p, _, prev), (d, o, c) in zip(price_rows, price_rows[1:])]
    result = dict(rows=recent[::-1], complete=continuous(prior, day), forecast={})
    if not result["complete"]:
        return result
    night = nights.get(day) if now >= nq_nights.window(date.fromisoformat(day))[1] else None
    x = open_fit.features([(o, c) for _, o, c in prior], night, opening)
    result.update(five=round(x[2]*100, 3), twenty=round(x[3]*100, 3), trend=round(x[5]*100, 3),
                  volatility=round(x[4]*100, 3))
    for name, (ticker, _) in open_fit.SPECS.items():
        model = models.get(name)
        if ticker == symbol and model and model["through"] < day:
            result["forecast"][name] = {k: round(100*v, 4) for k, v in open_fit.predict(model, x).items()}
    model = models.get("SOXLhalf")
    if symbol == "SOXL" and model and model["through"] < day and recent[-1]["half"] is not None:
        estimates = open_fit.predict(model, x+[recent[-1]["half"]/100])
        if "half" in estimates:
            result["forecast"]["SOXLhalf"] = {k: round(v*100, 4) for k, v in estimates.items()}
    return result


class Panel:
    def __init__(self, folder, report=REPORT):
        self.folder = folder/"fit"
        self.data = None
        self.report = report

    def view(self, clock, now):
        data = self.data
        if data and data["day"] == session_day(clock) and 0 <= now-data["at"] <= 180:
            return data
        return None

    def snapshot(self, watch, day, now, nights, report):
        cutoff = nq_nights.window(date.fromisoformat(day))[1]
        with watch.lock:
            rows = {s: watch.rows.get(s) for s in ("QQQ", "SOXL", "SOXS") if s in watch.names}
        with watch.archive.db() as conn:
            funds = {s: describe(conn, s, day, now, row, nights, report["models"]) for s, row in rows.items()}
        return dict(at=now, day=day, funds=funds, year=report["year"], cutoff=cutoff,
                    source=nights[day][2] if day in nights and now >= cutoff else None)

    def annual(self, day, report):
        """Refresh the annual model from this machine's offline history only if it is present."""
        if day[:4] <= report["year"]:
            return report
        file = self.folder/("models-"+day[:4]+".json")
        if file.exists():
            return json.loads(file.read_bytes())
        if not (self.folder/"QQQ.json").exists() or len(nq_nights.read(self.folder)) < open_fit.MINIMUM:
            return report
        import open_study
        open_study.account.fetch(self.folder, open_study.SYMBOLS)
        minutes = self.folder.parent/"watching"
        new = open_study.report(self.folder, minutes if (minutes/"SOXL.csv").exists() else None)
        if new["year"] == day[:4]:
            tmp = file.with_suffix(".tmp")
            tmp.write_text(json.dumps(new, allow_nan=False), encoding="utf-8")
            tmp.replace(file)
            return new
        return report

    def run(self, watch):
        report = json.loads(self.report.read_bytes())
        nights = nq_nights.read(self.folder)
        retry = renew = 0
        while True:
            now = int(time.time())
            clock = market.market_clock(now)
            day = session_day(clock)
            cutoff = nq_nights.window(date.fromisoformat(day))[1]
            try:
                if day[:4] > report["year"] and now >= renew:
                    renew = now+86400
                    report = self.annual(day, report)
                if day not in nights and now >= max(retry, cutoff+600):
                    retry = now+(300 if now < cutoff+3600 else 3600)
                    incoming = nq_nights.quotes(now=now)
                    if day in incoming:
                        nights.update({d: r for d, r in incoming.items() if d not in nights})
                        nq_nights.save(self.folder, nights)
            except Exception:
                logging.warning("Overnight research update unavailable", exc_info=True)
            try:
                self.data = self.snapshot(watch, day, now, nights, report)
                watch.updates.publish("board")
            except Exception:
                logging.exception("Opening comparison unavailable")
            time.sleep(15 if clock["open"] else 60)
