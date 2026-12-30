"""Closing review for the MU trend veto. Reconstructed candles never enter the live ledger."""
import json
import logging
import time

import breakout
import market
import mu_short_study as study
import multiframe as mt
import parallel
import strategy


def minute_tape(raw, day):
    start,close = parallel.session(day)
    values = {}
    for t,o,h,low,c,v in market.candles(raw):
        if start<=t<close and t%60==0 and v>0:
            values[t] = None if t in values else (low,h,c)
    return [values.get(t) for t in range(start,close,60)]


def price(raw, daily, day):
    meta = raw["meta"]
    stamp = meta.get("regularMarketTime")
    if (stamp and str(market.day_of(stamp))==day and stamp>=parallel.session(day)[1]
            and market.positive(meta.get("regularMarketPrice"))):
        return meta["regularMarketPrice"]
    return daily.get(day,[None]*5)[4]


def review(day,quotes,closes,muu):
    start,close = parallel.session(day)
    bars = quotes["MU"]["bars"]
    signals, path = [],[]
    for end in range(start+300,close+1,300):
        candle = bars.get(end-300)
        path.append(candle[3] if candle else None)
        if end<start+1800 or end+1200>close-300:
            continue
        sample = mt.study("MU",quotes["MU"],end,mt.relative(quotes,end))
        kind = study.snapshot(sample)
        if not kind:
            continue
        # Freeze a hypothetical order without modifying the rejected v42 setup.
        active = end+300
        level = sample["short"]["level"]
        order = study.limit_order(end,level)
        status = parallel.fill(order,bars,close)
        sale = bars.get(close-300)
        def result(p):
            return 1-sale[0]/p-study.COST if p and sale else None
        direct = bars[active][0] if bars.get(active) else None
        signals.append(dict(end=end,price=sample["price"],level=level,ratio=sample["ratio"],
                            lead=sample["lead"],kind=kind,direct=direct,net=result(direct),
                            order=order,status=status,limitNet=result(order.get("paid"))))
    prior = quotes["MU"]["daily"].get("prev")
    if not (prior and closes.get("MU") and closes.get("MUU") and any(path) and any(muu)):
        raise market.FeedError("收盘或分钟行情不全")
    missing = sum(p is None for p in path)
    sector_gaps = sum(not quotes[k]["bars"].get(t) for k in ("SOXX","QQQ") for t in range(start,close,300))
    if any("bias" not in quotes[k]["daily"] for k in study.SYMBOLS):
        raise market.FeedError("缺少前一日的日线数据")
    return dict(day=day,start=start,close=close,reference=prior,prices=closes,
                path=path,muu=muu,records=signals,missing=missing+sector_gaps,
                exit=bars[close-300][0] if bars.get(close-300) else None)


def collect(day):
    symbols = (*study.SYMBOLS,"MUU")
    history = {s:{str(market.day_of(b[0])):b for b in market.candles(market.fetch(s,"1d","1y"))}
               for s in symbols}
    raw = {s:market.fetch(s,"1m" if s=="MUU" else "5m","5d") for s in symbols}
    data = {s:mt.closed(raw[s],int(time.time())) for s in study.SYMBOLS}
    sessions = []
    for d in (day,strategy.previous(day)):
        quotes = {s:dict(q,daily=mt.trend(history[s].values(),d)) for s,q in data.items()}
        prices = {s:price(raw[s],history[s],d) for s in ("MU","MUU")}
        try:
            sessions.append(review(d,quotes,prices,minute_tape(raw["MUU"],d)))
        except market.FeedError:
            if d==day:
                raise
    return sessions


class Review:
    """Refresh once the US closing prices have settled. Persist locally through restarts."""
    def __init__(self,folder):
        self.path = folder/"mu-review.json"
        self.reference = folder/"mu-review-level.json"
        self.latest = dict(updated=0,sessions=[])
        try:
            saved = json.loads(self.path.read_bytes())
            if saved.get("sessions") and saved.get("updated"):
                self.latest = saved
        except (OSError,ValueError,TypeError,AttributeError):
            pass

    def snapshot(self):
        try:
            ref = json.loads(self.reference.read_bytes())
            if market.positive(ref.get("price")) and isinstance(ref.get("day"),str):
                return dict(self.latest,reference=dict(day=ref["day"],price=ref["price"]))
        except (OSError,ValueError,TypeError,AttributeError):
            pass
        return self.latest

    def run(self,updates):
        while True:
            delay = 300
            try:
                day = breakout.settled(time.time())
                latest = self.latest["sessions"]
                if not latest or latest[0]["day"]!=day:
                    report = dict(sessions=collect(day),updated=int(time.time()))
                    tmp = self.path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(report,ensure_ascii=False,allow_nan=False),encoding="utf8")
                    tmp.replace(self.path)
                    self.latest = report
                    updates.publish("board")
            except Exception:
                logging.exception("Closing MU review is unavailable")
                self.latest = dict(self.latest,warning="收盘复盘更新失败，等待重试",updated=int(time.time()))
                updates.publish("board")
                delay = 900
            time.sleep(delay)
