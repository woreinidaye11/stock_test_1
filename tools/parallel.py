"""Local v41/v42 shadow ledger. Never reads positions or sends orders."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
import json
import logging
import sqlite3
from statistics import mean
import time

import breakout
import market
import multiframe as mt
import today

BAR = mt.BAR
LIFE = 3*BAR
FINAL = ("done", "missed", "skipped", "review", "missing")


def session(day):
    return market.session(date.fromisoformat(day))


def decision_time(item):
    """First closed five after the hit, with at least two finished quarters of structure."""
    return max(session(item["day"])[0]+1800, item["hit"]//BAR*BAR+BAR)


def early_check(item, quote, feeds):
    """Diagnostic of the first possible v41 retest. A failed first close vetoes a later re-entry."""
    end = max(session(item["day"])[0]+900, item["hit"]//BAR*BAR+BAR)
    return mt.study(item["fund"], quote, end, mt.relative(feeds,end), item["level"])


def ticket(sample, side, now, group="scan", item=None, first=None):
    """Freeze prices and evidence at the decision, even if a provider later revises its bars."""
    end, symbol = sample["end"], sample["symbol"]
    day = str(market.day_of(end))
    start, close = session(day)
    signal = sample.get(side, {})
    why = [sample["error"]] if sample.get("error") else list(signal["why"])
    late = not 0 <= now-end <= mt.MAX_LAG
    rec = dict(symbol=symbol, day=day, side=side, group=group, end=end, recorded=now,
               cost=breakout.cost(symbol), sample=sample, sale=str(today.after(date.fromisoformat(day))))
    if item:
        rec.update(base=item["paid"], level=item["level"], hit=item["hit"], detected=item["detected"])
        if item["seen"] >= start or item["detected"]-item["hit"] > breakout.SEEN:
            late = True
            rec["notice"] = "v41 开盘后补选或延迟触发"
        if first:
            rec["first"] = {k:first.get(k) for k in ("end","price","vwap")}
            if first.get("error"):
                why.append("首根确认数据不足")
                rec["notice"] = "首次确认缺行情"
            elif first["price"] <= max(item["level"],first["vwap"]):
                why.insert(0,"首次确认失守")
    if end+BAR+LIFE > close:
        why.append("收盘前时间不足")
    rec["why"] = why
    if late:
        rec.update(state="review", notice=rec.get("notice","v42 未在确认后两分钟内记录"))
    elif sample.get("error") or (sample.get("proxy") and sample.get("lead") is None) or (
            "bias" not in sample["daily"] or (first and first.get("error"))):
        rec.update(state="missing")
    elif why:
        rec.update(state="skipped")
    else:
        rec.update(state="waiting", limit=signal["limit"], zone=signal["zone"],
                   active=end+BAR, expires=end+BAR+LIFE)
    return rec


def fill(rec, bars, through):
    """Never infer order within the confirmation candle. Require one cent of penetration."""
    sign, limit = mt.SIDES[rec["side"]], rec["limit"]
    for at in range(rec["active"], rec["expires"], BAR):
        if at+BAR > through:
            break
        b = bars.get(at)
        if not b:
            return "gap"
        extreme = b[2] if sign>0 else b[1]
        if (limit-extreme)*sign >= .01-1e-8:
            price = (min if sign>0 else max)(b[0],limit)
            rec.update(state="filled", filled=at, paid=price)
            return "filled"
    if through >= rec["expires"]:
        rec.update(state="missed")
    return rec["state"]


def advance(rec, quote, now, original=None):
    """Resume frozen orders after a restart. Use the same opening print for both entries."""
    if rec["state"] in ("done","review","missing") or "baseNet" in rec:
        return
    opened = session(rec["sale"])[0]
    bars = quote.get("bars", {})
    if rec["state"] == "waiting":
        result = fill(rec, bars, min(now, quote.get("stamp",0)))
        if result in ("gap","waiting"):
            if now >= rec["expires"]+2*86400:
                rec.update(state="missing",notice="回踩窗口行情不全")
            return
    if now < opened+BAR:
        return
    if rec["group"] == "pair":
        # v41 already records its exact exit, even if the first minute had no trade.
        exit_price = (original or {}).get("sold")
    elif rec["state"] == "filled":
        exit_price = bars[opened][0] if bars.get(opened) else None
    else:
        return
    if not exit_price:
        if now >= opened+5*86400:
            rec.update(state="missing", notice="下一场开盘价缺失")
        return
    rec.update(sold=exit_price)
    if "base" in rec:
        rec["baseNet"] = exit_price/rec["base"]-1-rec["cost"]
    if rec["state"] == "filled":
        net = (exit_price/rec["paid"]-1)*mt.SIDES[rec["side"]]-rec["cost"]
        rec.update(state="done", net=net)


def comparison(records):
    """Paired returns include zero for a deliberate skip or expiry, never for missing data."""
    def metrics(values, count):
        return dict(n=len(values), wins=sum(v>0 for v in values),
                    avg=mean(values) if values else None,
                    per=sum(values)/count if count else None)
    pairs = [r for r in records if r["group"]=="pair"]
    valid = [r for r in pairs if "baseNet" in r and r["state"] in ("done","skipped","missed")]
    out = dict(paired=len(valid), excluded=sum(r["state"] in ("review","missing") for r in pairs),
               base=metrics([r["baseNet"] for r in valid],len(valid)),
               new=metrics([r["net"] for r in valid if "net" in r],len(valid)))
    out["pending"] = len(pairs)-out["excluded"]-len(valid)
    for side in mt.SIDES:
        scans = [r for r in records if r["group"]=="scan" and r["side"]==side]
        settled = [r for r in scans if r["state"] in ("done","missed")]
        out[side] = dict(metrics([r["net"] for r in settled if "net" in r],len(settled)),
                         signals=len(scans), closed=len(settled),
                         missing=sum(r["state"]=="missing" for r in scans))
    return out


def key(r):
    return r["day"], r["symbol"], r["group"], r["side"]


def compact(rec):
    out = {k:v for k,v in rec.items() if k!="sample"}
    evidence = rec["sample"]
    out.update(score=evidence.get(rec["side"],{}).get("score"),
               daily=evidence.get("daily",{}).get("bias"))
    out.update({k:evidence.get(k) for k in ("price","vwap","ratio","lead","proxy")})
    return out


class Ledger:
    """One writer, one immutable signal key per day/symbol/experiment/direction."""
    def __init__(self,path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS signals(
                day TEXT, symbol TEXT, experiment TEXT, side TEXT, payload TEXT NOT NULL,
                PRIMARY KEY(day,symbol,experiment,side)) WITHOUT ROWID""")
            self.records = {key(r):r for payload, in db.execute("SELECT payload FROM signals")
                            for r in [json.loads(payload)]}

    def save(self,updates):
        if updates:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.executemany("INSERT OR REPLACE INTO signals VALUES(?,?,?,?,?)",
                    [(*k,json.dumps(v,ensure_ascii=False,allow_nan=False)) for k,v in updates.items()])
            self.records.update(updates)

    def pending(self):
        for r in self.records.values():
            if r["state"] not in FINAL or (r["state"] in ("skipped","missed") and
                    r["group"]=="pair" and "baseNet" not in r):
                yield r

    def process(self, day, end, now, names, feeds, items):
        sectors = mt.relative(feeds,end)
        changes = {}
        rows = []
        for s in names:
            q = feeds.get(s,{})
            analysis = mt.study(s,q,end,sectors)
            rows.append(analysis)
            item = items.get((day,s))
            if item and item.get("step"):
                analysis["original"] = {k:item.get(k) for k in ("level","hit","paid","detected")}
            if item and item.get("hit") and decision_time(item) <= end:
                at = decision_time(item)
                if (day,s,"pair","long") not in self.records:
                    confirmation = mt.study(s,q,at,mt.relative(feeds,at),item["level"])
                    first = early_check(item,q,feeds)
                    r = ticket(confirmation,"long",now,"pair",item,first)
                    # Give an incomplete quote the full decision window to arrive.
                    if r["state"] != "missing" or now-at >= mt.MAX_LAG:
                        changes[key(r)] = r
            for side in mt.SIDES:
                if (day,s,"scan",side) in self.records or "limit" not in analysis.get(side,{}):
                    continue
                r = ticket(analysis,side,now)
                if r["state"] == "waiting":
                    changes[key(r)] = r
        for rec in self.pending():
            r = dict(rec)
            advance(r,feeds.get(r["symbol"],{}),now,items.get((r["day"],r["symbol"])))
            if r != rec:
                changes[key(r)] = r
        self.save(changes)
        records = sorted(self.records.values(),key=lambda r:(r["end"],r["group"]=="pair"),reverse=True)
        return dict(day=day,end=end,updated=now,rows=rows,stats=comparison(records),
                    sectors=sorted(sectors.values(),key=lambda x:x["lead"] if x["lead"] is not None else -1000,reverse=True),
                    records=[compact(r) for r in records[:100]])

def universe(server, day):
    with server.watch.lock:
        names = list(server.watch.names)
    items = {}
    for source in (server.breakout,server.hot):
        with source.lock:
            raw = source.items
        for symbol,history in raw.items():
            for d,r in history.items():
                if d==day and not r.get("rank"):
                    names.append(symbol)
                if not r.get("rank"):
                    items[d,symbol] = r
    return list(dict.fromkeys([*breakout.FUNDS,*names,*mt.CYBER])), items


class Observer:
    """No client needs to stay connected. Publish one completed snapshot to both listeners."""
    def __init__(self,path):
        self.path = path
        self.latest = dict(updated=0,warning="正在读取多周期行情")
        self.ledger = None
        self.histories = {}
        self.cache = {}
        self.blocked = 0

    def read(self, symbol, day, end, now):
        old = self.cache.get(symbol,{})
        if old.get("end")==end and old.get("bars",{}).get(end-BAR) and old.get("daily"):
            return old
        if now < self.blocked:
            return dict(error="行情限流")
        try:
            if symbol not in self.histories:
                data = market.fetch(symbol,"1d","1y")
                daily = mt.trend(market.candles(data),day)
                if daily:
                    self.histories[symbol] = daily
            # Five sessions also cover pending exits after a restart or watchlist removal.
            q = mt.closed(market.fetch(symbol,"5m","5d"),int(time.time()))
            q.update(daily=self.histories.get(symbol,{}), end=end)
            self.cache[symbol] = q
            return q
        except market.RateLimited:
            self.blocked = max(self.blocked, now+900)
            return dict(error="行情限流，暂停15分钟")
        except (market.FeedError,ValueError,KeyError,TypeError,OSError):
            return dict(error="行情读取失败")

    def step(self, server, now):
        if not self.ledger:
            self.ledger = Ledger(self.path)
        clock = market.market_clock(now)
        day = clock["day"]
        start, close = session(day)
        end = min(now//BAR*BAR, close)
        if end==start:
            self.latest = dict(updated=now,warning="等待美东 09:35 第一根5分钟线")
            return start+BAR+12
        if self.latest.get("day")!=day:
            self.cache.clear()
            self.histories.clear()
        names, items = universe(server,day)
        all_names = list(dict.fromkeys(["QQQ",*mt.SECTORS,*names,*(r["symbol"] for r in self.ledger.pending())]))
        self.cache = {s:q for s,q in self.cache.items() if s in all_names}
        def read(s):
            return self.read(s,day,end,now)
        with ThreadPoolExecutor(max_workers=3) as pool:
            feeds = dict(zip(all_names,pool.map(read,all_names)))
        if market.market_clock(time.time())["day"] != day:
            return int(time.time())+3
        # v41 can record its first hit while we are fetching quotes.
        _,items = universe(server,day)
        finished = int(time.time())
        result = self.ledger.process(day,end,finished,names,feeds,items)
        if self.blocked > finished:
            result["warning"] = "行情源限流，暂停采集"
        self.latest = result
        if end==close and finished>=end+mt.MAX_LAG:
            return min(clock["nextOpen"]+3,finished+1800)
        # Recheck missing quotes and delayed v41 events without refetching completed symbols.
        for offset in (12,65,mt.MAX_LAG+1,BAR+12):
            if end+offset>finished:
                return end+offset
        return finished+3

    def run(self, server):
        while True:
            try:
                due = self.step(server,int(time.time()))
            except Exception:
                logging.exception("v42 observation failed")
                self.latest = dict(updated=int(time.time()),warning="多周期读取或保存异常，正在重试")
                due = time.time()+60
            server.updates.publish("board")
            time.sleep(max(2,due-time.time()))
