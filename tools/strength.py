"""Cross-sector US equity watch. Informational only, independent of trading rules."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date
import gzip
import io
import json
import logging
from statistics import median
import threading
import time
import urllib.error
import urllib.parse

import hot
import leadership
import luk_scan
import market
import multiframe
import rebound
import strategy
import surge
import today
import universe


SECTORS = {"Health Care": "医疗健康", "Consumer Discretionary": "可选消费", "Finance": "金融",
           "Technology": "科技", "Industrials": "工业", "Real Estate": "房地产", "Utilities": "公用事业",
           "Energy": "能源", "Consumer Staples": "必需消费", "Basic Materials": "基础材料",
           "Telecommunications": "通信", "Miscellaneous": "其他"}
LIQUID = 50_000_000
MAX_AGE = 120
CHECK = 24
LIMIT = 6


def save(path, item):
    tmp = path.with_suffix(".tmp")
    raw = json.dumps(item, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    tmp.write_bytes(gzip.compress(raw,compresslevel=3) if path.suffix==".gz" else raw)
    tmp.replace(path)


def read(path, default):
    try:
        raw = path.read_bytes()
        return json.loads(gzip.decompress(raw) if path.suffix==".gz" else raw)
    except (OSError, ValueError, EOFError):
        return default


def slots(day):
    """US exchange time, including scheduled short sessions. No synthetic scans during downtime."""
    d = date.fromisoformat(day)
    if today.shut(d):
        return {}
    start, end = market.session(d)
    return {start+300: "开盘", **{t: "盘中" for t in range(start+3600, end, 3600)},
            end-600: "尾盘", end+900: "收盘复盘"}


def schedule(now):
    day = market.market_clock(now)["day"]
    first = market.session(date.fromisoformat(day))[0]+300
    if now < first:
        day = strategy.previous(day)
    times = slots(day)
    following = slots(str(today.after(date.fromisoformat(day))))
    due = max(t for t in times if t <= now)
    return day, due, min(t for t in [*times, *following] if t > now)


def pool(folder, day, watch):
    """All industries, even if there is no qualifying stock in the legacy hot list."""
    path = folder/"universe.json"
    source = read(path, {})
    warnings = []
    if source.get("day") != day:
        try:
            rows = csv.DictReader(io.StringIO(universe.read(universe.STOCKS)))
            stocks = {r["symbol"]: [r["sector"], int(float(r["avg_dollar_volume_63d"] or 0))]
                      for r in rows if market.SYMBOL.fullmatch(r["symbol"])}
            if len(stocks) < 1000 or len({v[0] for v in stocks.values()}) < 10:
                raise ValueError("incomplete list")
            source = dict(day=day, stocks=stocks)
            save(path, source)
        except Exception:
            if not source:
                raise market.FeedError("跨行业名单暂不可用")
            warnings.append("沿用 "+source["day"]+" 名单")
    stocks = source["stocks"]
    for key, label in (("most_actives", "活跃"), ("day_gainers", "涨幅"), ("day_losers", "跌幅")):
        try:
            found = hot.ask("v1/finance/screener/predefined/saved?scrIds="+key+"&count=100")
            for q in found["finance"]["result"][0]["quotes"]:
                if q.get("quoteType") == "EQUITY" and market.SYMBOL.fullmatch(q["symbol"]):
                    stocks.setdefault(q["symbol"], [q.get("sector") or "", 0])
        except Exception:
            warnings.append(label+"补充榜不可用")
    for s in set(watch) | {"QQQ"}:
        stocks.setdefault(s, ["", 0])
    return stocks, warnings


def batches(names):
    """Spark supports twenty tickers per request. A failed batch cannot erase the others."""
    stop = threading.Event()

    def request(group):
        if stop.wait(.22):
            return []
        path = "v7/finance/spark?symbols="+urllib.parse.quote(",".join(group))+"&range=2mo&interval=1d"
        try:
            return hot.ask(path)["spark"]["result"] or []
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                stop.set()
        except (OSError, LookupError, ValueError, TypeError):
            pass
        return []

    with ThreadPoolExecutor(max_workers=2) as threads:
        for chunk in threads.map(request, [names[i:i+20] for i in range(0, len(names), 20)]):
            yield from chunk
    if stop.is_set():
        raise market.RateLimited("跨行业扫描受限，稍后重试")


def days_before(day):
    days = [day]
    for _ in range(21):
        days.append(strategy.previous(days[-1]))
    return days


def changes(prices, days):
    """Date-aligned returns. A missing session cannot extend a streak."""
    values = [prices.get(d) for d in days]
    def change(i, j):
        if values[i] and values[j]:
            return round((values[i]/values[j]-1)*100, 4)
    def streak(i):
        n = 0
        for a, b in zip(values[i:], values[i+1:]):
            if not a or not b or a >= b:
                break
            n += 1
        return n
    if not values[0] or not values[1]:
        return None
    def sold(i):
        pct = change(i, i+1)
        return (pct is not None and pct <= -2) or streak(i) >= 3
    return dict(price=values[0], close=values[1], change=change(0,1), previous=change(1,2), older=change(2,3),
                week=change(0,5), month=change(0,21), falls=streak(0), drop=sold(0),
                priorDrop=sold(1), second=sold(2) and (change(1,2) or 0)>0)


def quote(item, days, now, stocks):
    data = item["response"][0]
    meta, s = data["meta"], item["symbol"]
    stamp = meta.get("regularMarketTime")
    if (s not in stocks or meta.get("symbol") != s or meta.get("currency") != "USD"
            or meta.get("exchangeTimezoneName") != "America/New_York"
            or meta.get("instrumentType") not in ("EQUITY","ETF")
            or not market.positive(stamp) or stamp > now+5 or str(market.day_of(stamp)) != days[0]):
        return None
    start, close = market.session(date.fromisoformat(days[0]))
    if stamp < start or not market.positive(meta.get("regularMarketPrice")):
        return None
    prices = {str(market.day_of(t)): c for t,c in zip(data.get("timestamp",[]),data["indicators"]["quote"][0]["close"])
              if market.positive(t) and market.positive(c)}
    prices[days[0]] = meta["regularMarketPrice"]
    row = changes(prices,days)
    if not row:
        return None
    sector, turnover = stocks[s]
    high, low = meta.get("regularMarketDayHigh"), meta.get("regularMarketDayLow")
    valid = all(market.positive(x) for x in (high,low)) and low <= row["price"] <= high
    return dict(row, **leadership.history([prices.get(d) for d in days]),
                symbol=s, name=meta.get("shortName") or s, sector=SECTORS.get(sector,sector or "未分类"),
                stock=meta["instrumentType"]=="EQUITY", turnover=turnover, stamp=stamp,
                lag=min(now, close)-stamp > MAX_AGE, low=low if valid else None, high=high if valid else None,
                position=round((row["price"]-low)/(high-low),3) if valid and high>low else None)


def movers(rows):
    """Uncapped by sector or setup. Show both tails even if none is actionable."""
    pool = sorted((r for r in rows if r.get("stock") and not r.get("lag")
                   and isinstance(r.get("change"), (float, int))),
                  key=lambda r: (-r["change"], r["symbol"]))
    return {name: [r["symbol"] for r in ordered if sign*r["change"] > 0][:3]
            for name, ordered, sign in (("up", pool, 1), ("down", reversed(pool), -1))}


def rank(rows, watch):
    """Show all issues. Choose a small, liquid and diverse review list, never an order."""
    groups = defaultdict(list)
    index = next((r for r in rows if r["symbol"]=="QQQ" and not r["lag"]), None)
    for r in rows:
        if r["stock"] and not r["lag"]:
            groups[r["sector"]].append(r["change"])
    medians = {k:round(median(v),4) for k,v in groups.items() if len(v)>=5 and k!="未分类"}
    for r in rows:
        r["watch"] = r["symbol"] in watch
        r["dayLow"] = round(100*(r["low"]/r["close"]-1),4) if r.get("low") else None
        r["recovered"] = (r["dayLow"] or 0)<=-2 and r["change"]>0
        r["peer"] = medians.get(r["sector"])
        r["edge"] = round(r["change"]-r["peer"],4) if r["peer"] is not None else None
        r["vsQQQ"] = round(r["change"]-index["change"],4) if index else None
    stocks = sorted((r for r in rows if r["stock"] and not r["lag"]),key=lambda r:(-r["change"],r["symbol"]))
    for i,r in enumerate(stocks,1):
        r["rank"] = i
    liquid = [r for r in stocks if r["turnover"]>=LIQUID or r["watch"]]
    rebounds = sorted([r for r in liquid if r["priorDrop"] and r["change"]>0],
                      key=lambda r:(r["previous"] or 0)>-2)
    follow = sorted([r for r in liquid if r["second"] and r["change"]>0],
                    key=lambda r:(r["older"] or 0)>-2)
    strong = [r for r in liquid if r["change"]>0 and (r["edge"] or 0)>0]
    intraday = [r for r in liquid if r["recovered"]]
    drops = sorted([r for r in liquid if r["drop"]], key=lambda r:(r["change"],r["symbol"]))
    picks, seen, counts = [], set(), defaultdict(int)
    def take(queue, label, count, limit=2):
        for r in queue:
            if count<=0 or len(picks)>=LIMIT:
                break
            if r["symbol"] in seen or counts[r["sector"]]>=limit:
                continue
            picks.append(dict(symbol=r["symbol"], reason=label))
            seen.add(r["symbol"])
            counts[r["sector"]] += 1
            count -= 1
    large = [r for r in drops if r["turnover"]>=hot.TURNOVER and r["change"]<=-2]
    for label, queue, n in (("跌后回升",rebounds,2),("回升延续",follow,1),("领涨",strong,1)):
        take(queue,label,n)
    take(large,"高额急跌",1,3)
    take(intraday,"盘中翻红",1)
    take(drops,"急跌观察",2)
    for label,queue in (("跌后回升",rebounds),("领涨",strong),("急跌观察",drops)):
        take(queue,label,LIMIT,3)
    def first(queue, sector):
        return next((r["symbol"] for r in queue if r["sector"]==sector),None)
    sectors = [dict(name=k, n=len(v), up=sum(x>0 for x in v), median=medians.get(k),
                    leader=first(strong,k), reversal=first(rebounds,k), selloff=first(drops,k))
               for k,v in sorted(groups.items(),key=lambda x:-median(x[1]))]
    return dict(picks=picks, movers=movers(rows), sectors=sectors, spikes=surge.select(rows),
                spikeCount=sum(surge.high_move(r) for r in stocks),
                leaders=[r["symbol"] for r in stocks if r["change"]>0][:10],
                recovered=[r["symbol"] for r in stocks if r["recovered"]][:10],
                reversals=[r["symbol"] for r in stocks if r["priorDrop"] and r["change"]>0][:10],
                selloffs=[r["symbol"] for r in reversed(stocks) if r["drop"]][:10],
                stockCount=len(stocks), drops=sum(r["drop"] for r in stocks),
                recovery=sum(r["priorDrop"] and r["change"]>0 for r in stocks))


def scan(folder, watch, now):
    day, slot, _ = schedule(now)
    stocks, warnings = pool(folder, day, watch)
    names = sorted(stocks, key=lambda s:(s not in watch,s))
    days = days_before(day)
    found = {}
    for item in batches(names):
        try:
            r = quote(item, days, int(time.time()), stocks)
            if r:
                found[r["symbol"]] = r
        except (LookupError, TypeError, ValueError, OverflowError):
            continue
    if len(found) < len(names)//2:
        raise market.FeedError("本轮有效行情不足一半，保留上次记录")
    rows = list(found.values())
    missing = sorted(set(names)-found.keys())
    report = rank(rows, watch)
    if not report["stockCount"]:
        raise market.FeedError("没有时效合格的常规盘报价")
    return dict(report, day=day, slot=slot, kind="补扫" if now-slot>300 else slots(day)[slot], started=now, updated=int(time.time()),
                requested=len(names), missing=missing, warnings=warnings, late=sum(r["lag"] for r in rows), rows=rows)


def shortlist(report):
    """All stocks are ranked. Spend the separate minute-data budget on picks, watches and liquid selloffs."""
    stocks = {r["symbol"]:r for r in report["rows"] if r["stock"] and not r["lag"]}
    chosen = [p["symbol"] for p in report["picks"]]
    for side in report.get("movers", {}).values():
        chosen.extend(s for s in side if s in stocks)
    chosen += [p["symbol"] for p in report.get("carry",[]) if p["symbol"] in stocks]
    eligible = [r for r in stocks.values() if r["priorDrop"]]
    chosen += [r["symbol"] for r in sorted(eligible,key=lambda r:(not r["watch"],-r["turnover"],r["symbol"]))]
    base = list(dict.fromkeys(chosen))[:CHECK]
    return [stocks[s] for s in dict.fromkeys(base+surge.select(report["rows"]))]


def inspect_bars(row, bars, day, through):
    start, end = market.session(date.fromisoformat(day))
    through = min(end,through//300*300)
    series = [bars.get(t) for t in range(start, through, 300)]
    if not series or not all(b and b[4]>0 for b in series):
        return dict(state="missing")
    last = series[-1]
    avg = sum(sum(b[1:4])*b[4] for b in series)/(3*sum(b[4] for b in series))
    rec = dict(state="observe", end=through, last=round(last[3],4), vwap=round(avg,4),
               low=min(b[2] for b in series), high=max(b[1] for b in series),
               open=series[0][0], five=round((last[3]/last[0]-1)*100,3))
    if len(series)>=7:
        rec["volume"] = round(last[4]*6/sum(b[4] for b in series[-7:-1]),2)
    complete = len(series)//3*3
    if complete:
        rec["quarterEnd"] = start+complete*300
        rec["quarter"] = round(100*(series[complete-1][3]/series[complete-3][0]-1),3)
    rec["surge"] = surge.classify(row.get("close"),rec,start,end)
    if not row["priorDrop"]:
        return rec
    prior = strategy.previous(day)
    a,b = market.session(date.fromisoformat(prior))
    yesterday = [bars.get(t) for t in range(a,b,300)]
    if not all(yesterday) or abs(yesterday[-1][3]/row["close"]-1)>.005:
        return dict(rec, state="priorMissing")
    plan = rebound.bracket(row["close"],min(x[2] for x in yesterday),prior=prior)
    if not plan:
        return dict(rec,state="outside")
    decision = rebound.signal(plan,bars,start,through)
    status = rebound.follow(plan,bars,decision,through)
    return dict(rec, plan=plan, decision=decision.get("decision"), **status)


def check(row, day, now, book, shared=None):
    try:
        time.sleep(.20)
        raw = market.fetch(row["symbol"], "5m", "5d")
        data = multiframe.closed(raw, int(time.time()))
        if shared is not None:
            shared[row["symbol"]] = data["bars"]
        through = min(now,market.session(date.fromisoformat(day))[1])//300*300
        if data["stamp"]>=through:
            bar = inspect_bars(row, data["bars"], day, through)
            surge.update(book,row["symbol"],bar,data["bars"],int(time.time()))
            return bar
    except market.RateLimited:
        raise
    except (market.FeedError, OSError, LookupError, TypeError, ValueError):
        pass
    return dict(state="missing")


def examine(report, now, folder):
    rows = shortlist(report)
    path = folder/("surge-"+report["day"]+".json")
    book = read(path,[])
    pending = {r["symbol"] for r in book if r["status"]=="pending"}
    remaining = pending-{r["symbol"] for r in rows}
    rows += [r for r in report["rows"] if r["symbol"] in remaining]
    review, shared = {}, {}
    limited = False
    for r in rows:
        try:
            review[r["symbol"]] = check(r, report["day"], now, book, shared)
        except market.RateLimited:
            limited = True
            break
    if now>=market.session(date.fromisoformat(report["day"]))[1]+900:
        for item in book:
            if item["status"]=="pending":
                item["status"]="missing"
    save(path,book)
    cache_path = folder/"luk-open.json"
    cache = read(cache_path, {})
    if cache.get("day") != report["day"]:
        cache = dict(day=report["day"], symbols={})
    try:
        luk = luk_scan.review(report, now, shared, cache["symbols"], limited)
        save(cache_path, cache)
        audit_path = folder/("luk-"+report["day"]+".json")
        observed = read(audit_path, {})
        luk["audit"] = luk_scan.audit(report["day"], luk, observed, shared, int(time.time()))
        if observed:
            save(audit_path, observed)
    except Exception:
        logging.exception("Luk research scan unavailable")
        luk = None
    return dict(day=report["day"], slot=report["slot"], checked=now, examined=int(time.time()), review=review,
                surgeLog=book, planned=len(rows), complete=sum("end" in v for v in review.values()), luk=luk)


def summary(report):
    by_name = {r["symbol"]:r for r in report["rows"]}
    return dict(day=report["day"], slot=report["slot"], kind=report["kind"], updated=report["updated"],
                stocks=report["stockCount"], total=report["requested"],
                leadership={k: report["leadership"][k] for k in ("strong","weak")} if "leadership" in report else {},
                picks=[dict(p,price=by_name[p["symbol"]]["price"],change=by_name[p["symbol"]]["change"])
                       for p in report["picks"]])


def compare(report, previous):
    quotes = {r["symbol"]:r for r in report["rows"] if not r["lag"]}
    return [dict(p, since=previous["updated"],
                 move=round((quotes[p["symbol"]]["price"]/p["price"]-1)*100,3) if p["symbol"] in quotes else None)
            for p in previous["picks"]]


def first_seen(report, history):
    """Mark every pick once per session, at first sight. Keep losses and unavailable marks."""
    items = {}
    for record in reversed(history):
        if record["day"]==report["day"] and record["slot"]<report["slot"]:
            for pick in record["picks"]:
                items.setdefault(pick["symbol"],dict(pick,since=record["updated"]))
    quotes = {r["symbol"]:r for r in report["rows"] if not r["lag"]}
    for symbol,p in items.items():
        p["mark"] = quotes[symbol]["price"] if symbol in quotes else None
        p["move"] = round(100*(p["mark"]/p["price"]-1),3) if p["mark"] else None
    return sorted(items.values(),key=lambda p:(p["move"] is None,p["move"],p["symbol"]))


class Scanner:
    """Persist the time actually observed and keep a report for each slot, across restarts."""
    def __init__(self, folder, updates):
        self.root = folder/"strength"
        self.root.mkdir(exist_ok=True)
        self.updates = updates
        self.log = read(self.root/"history.json", [])
        self.latest = read(self.path(self.log[0]["slot"]), {}) if self.log else {}
        if self.latest.get("rows") and "movers" not in self.latest:
            self.latest["movers"] = movers(self.latest["rows"])
        if self.latest.get("rows") and not self.latest.get("leadership"):
            self.reconstruct(self.latest)
        self.detail = read(self.root/"checks.json", {})
        expected = len(luk_scan.candidates(self.latest)) if self.latest.get("rows") else 0
        prior_study = self.detail.get("luk") or {}
        self.upgrade_luk = bool(self.detail and (prior_study.get("planned") != expected
                                                or prior_study.get("revision") != luk_scan.REVISION))
        self.error = ""
        self.updated = int(time.time())

    def path(self, slot):
        return self.root/(str(slot)+".json.gz")

    def publish(self):
        self.updated = int(time.time())
        self.updates.publish("board")

    def reconstruct(self, report):
        def cached(name):
            raw = read(self.root.parent/"luk-lab"/(name+"-1d.json.gz"), {})
            try:
                if raw["meta"]["symbol"]==name and raw["meta"]["currency"]=="USD":
                    closes = raw["indicators"]["quote"][0]["close"]
                    return {str(market.day_of(t)):c for t,c in zip(raw["timestamp"],closes)
                            if market.positive(t) and market.positive(c)}
            except (TypeError, LookupError, ValueError, OverflowError, OSError):
                pass
            return {}
        if report.get("day"):
            leadership.supplement(report["rows"],days_before(report["day"]),cached)
        report["leadership"] = self.analyze(report)

    def analyze(self, report):
        if not report.get("day"):
            return leadership.evaluate(report)
        prior = strategy.previous(report["day"])
        before = next((r for r in self.log if r.get("day")==prior and r["slot"]==max(slots(prior))), None)
        if before and before.get("updated",0)>=market.session(date.fromisoformat(report["day"]))[0]:
            before = None
        if before and not before.get("leadership"):
            archive = read(self.path(before["slot"]), {})
            if archive.get("day")==prior and archive.get("rows"):
                before = dict(before, leadership=leadership.evaluate(archive))
        return leadership.evaluate(report, before)

    def record(self, report):
        slot = report["slot"]
        prior = strategy.previous(report["day"])
        before = next((r for r in self.log if r["day"]==prior and r["slot"]==max(slots(prior))), None)
        report["carry"] = compare(report, before) if before else []
        report["lastPicks"] = compare(report,self.log[0]) if self.log and self.log[0]["day"]==report["day"] and self.log[0]["slot"]<slot else []
        report["firstSeen"] = first_seen(report,self.log)
        report["leadership"] = self.analyze(report)
        save(self.path(slot), report)
        recent = [summary(report)]+[r for r in self.log if r["slot"]!=slot]
        save(self.root/"history.json", recent[:150])
        self.latest, self.log, self.error = report, recent[:150], ""
        self.publish()

    def snapshot(self, now, selected=None):
        day, due, after = schedule(now)
        live = self.latest
        report = live
        if selected and selected!=live.get("slot"):
            report = read(self.path(selected),{}) if any(r["slot"]==selected for r in self.log) else {}
        if report.get("rows") and "movers" not in report:
            report = dict(report, movers=movers(report["rows"]))
        if report.get("rows") and not report.get("leadership"):
            self.reconstruct(report)
        detail = self.detail
        checks = detail if not selected and detail.get("slot")==report.get("slot") else report.get("checks",{})
        completed = {r["slot"] for r in self.log if r["day"]==day and r["kind"]!="补扫"}
        missed = [t for t in slots(day) if t <= now-300 and t not in completed]
        return dict(report, **checks, history=self.log[:30], due=due, next=after,
                    behind=live.get("slot")!=due, missed=missed, error=self.error,
                    version=self.updated, now=now)

    def brief(self, now):
        data = self.snapshot(now)
        names = {p["symbol"] for p in data.get("picks",[])}
        names.update(data.get("spikes",[]))
        names.update(s for s,q in data.get("review",{}).items() if q.get("surge"))
        data["rows"] = [r for r in data.get("rows",[]) if r["symbol"] in names]
        data["history"] = data["history"][:2]
        data["missing"] = len(data.get("missing",[]))
        data["clock"] = market.market_clock(now)
        return data

    def step(self, watch, now):
        day, slot, after = schedule(now)
        close = market.session(date.fromisoformat(day))[1]
        fresh = self.latest.get("slot")!=slot
        if fresh:
            with watch.lock:
                names = list(watch.names)
            report = scan(self.root, names, now)
            self.record(report)
        # Watch the same names between scans, without recalculating the hourly ranking.
        checked = self.detail.get("checked",self.detail.get("examined",0))
        if fresh or self.upgrade_luk or self.detail.get("slot")!=slot or "surgeLog" not in self.detail or (now<close and now//300>checked//300 and now%300>=35):
            data = examine(self.latest, int(time.time()), self.root)
            if fresh:
                saved = dict(self.latest,checks=data)
                save(self.path(slot), saved)
                self.latest = saved
            save(self.root/"checks.json", data)
            self.upgrade_luk = False
            self.detail, self.error = data, ""
            self.publish()
        next_check = ((now-35)//300+1)*300+35
        return min(after,next_check) if now<close else after

    def run(self, watch):
        while True:
            try:
                wake = self.step(watch,int(time.time()))
            except Exception as exc:
                logging.exception("Cross-sector scan failed")
                self.error = str(exc) if isinstance(exc,market.FeedError) else "扫描暂不可用，正在重试"
                self.publish()
                wake = time.time()+180
            time.sleep(max(5,min(180,wake-time.time()+1)))
