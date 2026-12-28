"""The owner's current round: equity and positions typed in by hand, next to the screen's candidates.

Everything stays in .kantu-local/plan.json. Nothing here reaches a broker, and the data provider
only ever sees ticker symbols. The rules themselves live in tools/sprint.py.

Nothing depends on the page being open. Sales that are due and a reached goal are worked out from
the daily closes since the last save. Every order that was ever offered stays open until the price
history shows that it cannot have filled, or the owner says what happened to it. New orders wait
for that, appear only while the market is closed, and then stay as they are.

A round is played in one of the two ways of tools/sprint.py, chosen when it begins.
"""
import copy
from datetime import date
import json
import logging
import threading

import market
import sprint
import strategy
import today


KINDS = {1: "正股", 2: " 2 倍 ETF", 3: " 3 倍 ETF"}


class Conflict(ValueError):
    """The plan changed in another window after this one was opened."""


def number(value, label, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise ValueError(f"{label}需要是 {low:,.10g} 到 {high:,.10g} 之间的数字")
    return float(value)


def positions(values, latest, way="tight"):
    """Check the typed rows. The stop is always a price of the stock, also for a fund on it. "strong" has none."""
    slots = sprint.WAYS[way].slots
    if not isinstance(values, list) or len(values) > slots:
        raise ValueError(f"这种打法最多同时持有 {slots} 只")
    result = []
    for p in values:
        if not isinstance(p, dict):
            raise ValueError("持仓格式不正确")
        symbol = market.symbols([p.get("symbol")])[0]
        multiple = p.get("multiple", 1)
        if isinstance(multiple, bool) or multiple not in KINDS:
            raise ValueError(f"请选择 {symbol} 是正股还是杠杆 ETF")
        stock = symbol if multiple == 1 else market.symbols([p["stock"]])[0] if p.get("stock") else None
        try:
            day = str(date.fromisoformat(p.get("day")))
        except (TypeError, ValueError):
            raise ValueError(f"请填写 {symbol} 的买入日期") from None
        if day > latest:
            raise ValueError(f"{symbol} 的买入日期还没到。这里填美东日期，现在最晚是 {latest}")
        result.append(dict(symbol=symbol, stock=stock, multiple=multiple, day=day,
                           shares=number(p.get("shares"), f"{symbol} 股数", .0001, 1e7),
                           entry=number(p.get("entry"), f"{symbol} 买入价", .01, 1e6),
                           stop=number(p.get("stop"), f"{symbol} 止损价", .01, 1e6) if way == "tight" else None))
    if len({p["symbol"] for p in result}) != len(result):
        raise ValueError("同一只请合并成一行")
    return result


def mistyped(p, quote):
    """What is wrong with the kind or the stock of a position, going by the fund's own name."""
    fund = quote["leveraged"]
    if fund and fund["inverse"]:
        return f"{p['symbol']} 是反向 ETF，这套规则只做多"
    actual = fund["multiple"] if fund else 1
    if actual != p["multiple"]:
        kind = KINDS.get(actual)
        return f"{p['symbol']} 是{kind}，请改一下类型" if kind else f"{p['symbol']} 是 {actual:g} 倍 ETF，暂不支持"
    if fund and fund["stock"] and p["stock"] not in (None, fund["stock"]):
        return f"{p['symbol']} 跟踪的是 {fund['stock']}"
    return None


def identify(p, quote):
    """Check the typed kind and find the stock its rules look at."""
    if quote and quote["leveraged"] is not False:       # False: a row cached before the kind was recorded
        wrong = mistyped(p, quote)
        if wrong:
            raise ValueError(wrong)
        p["stock"] = p["stock"] or (quote["leveraged"] or {}).get("stock")
    if not p["stock"]:
        raise ValueError(f"请填 {p['symbol']} 跟踪的正股代码。指数 ETF 就填它自己的代码")


def plausible(p, quote, stock):
    """Catch a swapped row, a fund price typed as the stock's stop, or a wrong year, when a position is new."""
    if p["stop"] and p["stock"] == p["symbol"] and p["stop"] >= p["entry"]:
        raise ValueError(f"{p['symbol']} 的止损价应低于买入价，请检查是不是填反了")
    if quote and not .1 <= p["entry"]/quote["regular"] <= 10:        # a 2x fund can lose most of its value on the first day
        raise ValueError(f"{p['symbol']} 的买入价和现价 {quote['regular']:,.2f} 差太远，请检查")
    if stock:
        if p["stop"] and not .33 <= p["stop"]/stock["regular"] <= 2:
            raise ValueError(f"止损价请填 {p['stock']} 的价格（现在 {stock['regular']:,.2f}）" +
                             (f"，不是 {p['symbol']} 的价格" if p["stock"] != p["symbol"] else ""))
        if stock["bars"] and p["day"] < stock["bars"][0][0]:
            raise ValueError(f"{p['symbol']} 的买入日期太早，请检查年份")


def upcoming(clock):
    """The session a new order belongs to: today's while it is open, otherwise the next one."""
    return clock["day"] if clock["open"] else str(market.day_of(clock["nextOpen"]))


def finished(clock):
    """The newest session that has closed."""
    return strategy.previous(clock["day"]) if clock["open"] else clock["day"]


def sessions(first, last):
    """Trading days from first to last, both included."""
    day, days = date.fromisoformat(first), []
    while str(day) <= last:
        days.append(str(day))
        day = today.after(day)
    return days


def last_session(first):
    day = date.fromisoformat(first)
    for _ in range(sprint.SESSIONS-1):
        day = today.after(day)
    return str(day)


def closed_bars(quote):
    """Finished sessions only: (day, low, close, EMA10)."""
    if not quote:
        return []
    return quote["bars"] if quote["final"] else quote["bars"][:-1]


def close_on(quote, day):
    return next((b[2] for b in reversed(closed_bars(quote)) if b[0] == day), None)


def note(p, quote):
    """What the saved equity already contains, and dated closes to recognise a later split by."""
    q, s = quote(p["symbol"]), quote(p["stock"])
    if not q or not s or q["late"] or not closed_bars(q) or not closed_bars(s):
        return
    p["mark"] = q["price"]
    p["seen"] = {name: [closed_bars(x)[-1][0], closed_bars(x)[-1][2]] for name, x in ((p["symbol"], q), (p["stock"], s))}


def rescaled(quote, seen):
    past = next((b[2] for b in quote["bars"] if b[0] == seen[0]), None)
    return past is not None and abs(past/seen[1]-1) > .02


ORDER = ("symbol", "trigger", "limit", "floor", "shares", "cost", "loss", "lossShare", "fund")


def upgrade(data):
    """Bring a file of an earlier version up to date, so that an update never ends a running round."""
    data.setdefault("way", "tight")
    data.setdefault("left", [])
    data.setdefault("protect", False)
    data.setdefault("raised", None)
    data.setdefault("lift", None)
    if data["lift"]:
        base = data["lift"]
        base.setdefault("shares", {p["symbol"]: p["shares"] for p in data["positions"] if p["symbol"] in base["cost"]})
        base.setdefault("offer", sum(base["cost"].values()))
        base.setdefault("done", data["raised"] is not None)
    if "ended" not in data:
        reached = data.pop("reached")
        data["ended"] = [reached, "goal"] if reached else None
    for o in [*((data["orders"] or {}).get("items", [])), *((data["offered"] or {}).get("items", {}).values()), *data["open"]]:
        o.setdefault("add", False)
        o["fund"].setdefault("symbol", None)
    return data


def restore(data):
    """Everything view() relies on, so that a damaged file is refused at start-up and not on every page."""
    for key in ("first", "start", "equity"):
        number(data[key], key, .01, 1e9)
    number(data["leverage"], "leverage", 1, sprint.LEVERAGE)
    if not isinstance(data["protect"], bool) or data["protect"] and data["way"] != "strong":
        raise ValueError("protect")
    if data["raised"] is not None:
        if not data["protect"] or str(date.fromisoformat(data["raised"])) < data["began"]:
            raise ValueError("raised")
    if data["lift"] is not None:
        date.fromisoformat(data["lift"]["day"])
        number(data["lift"]["offer"], "lift", 0, 1e12)
        if not isinstance(data["lift"]["done"], bool):
            raise ValueError("lift")
        for symbol, cost in data["lift"]["cost"].items():
            market.symbols([symbol])
            number(cost, "lift", 0, 1e12)
            number(data["lift"]["shares"].get(symbol, 0), "lift", 0, 1e12)
    for key in ("rounds", "revision", "updated"):
        if isinstance(data[key], bool) or not isinstance(data[key], int):
            raise ValueError(key)
    for key in ("began", "since"):
        date.fromisoformat(data[key])
    if data["ended"] is not None and (str(date.fromisoformat(data["ended"][0])), data["ended"][1]) not in (
            (data["ended"][0], "goal"), (data["ended"][0], "floor")):
        raise ValueError("ended")
    checked = positions(data["positions"], "9999-12-31", data["way"])
    for p, extra in zip(checked, data["positions"]):
        p.update(stock=market.symbols([extra["stock"]])[0], since=str(date.fromisoformat(extra["since"])), mark=extra["mark"], seen={})
        if p["mark"] is not None:
            number(p["mark"], "mark", .0001, 1e7)
            p["seen"] = {name: [str(date.fromisoformat(extra["seen"][name][0])), number(extra["seen"][name][1], "seen", .0001, 1e7)]
                         for name in (p["symbol"], p["stock"])}

    def orders(items):
        for o in items:
            market.symbols([o["symbol"]])
            if not isinstance(o["add"], bool):
                raise ValueError("add")
            for key in ORDER[1:8]:
                if o[key] is not None or key not in ("floor", "loss", "lossShare") or o["floor"] is not None:
                    number(o[key], key, 0, 1e12)
            number(o["fund"]["cost"], "fund", 0, 1e12)
            if o["fund"]["symbol"] is not None:
                market.symbols([o["fund"]["symbol"]])
            if o["floor"] is not None:
                number(o["fund"]["loss"], "fund", 0, 1e4)
        return items
    listed, offered = data["orders"], data["offered"]
    if listed:
        date.fromisoformat(listed["target"])
        orders(listed["items"])
        dict(listed["skipped"])
        int(listed["revision"])
    if offered:
        date.fromisoformat(offered["target"])
        orders(offered["items"].values())
        [market.symbols([symbol]) for symbol in offered.get("left", [])]
    for o in orders(data["open"]):
        date.fromisoformat(o["day"])
    left = market.symbols(data["left"], len(data["left"])) if data["left"] else []
    return dict(data, positions=checked, traded=bool(data["traded"]), log=list(data["log"]), left=left)


class Plan:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.data, self.warning = None, ""
        if path.exists():
            try:
                self.data = restore(upgrade(json.loads(path.read_bytes())))
            except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
                logging.exception("Could not read the local plan")
                self.warning = "本轮计划读取失败，请重新填写。原文件已改名保留。"
                try:
                    path.replace(path.with_suffix(".bad.json"))
                except OSError:
                    logging.exception("Could not keep the damaged plan")

    def symbols(self):
        """What the watchlist has to keep for the open positions."""
        return {s for p in (self.data or {}).get("positions", []) for s in (p["symbol"], p["stock"])}

    def write(self, data):
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        temp.replace(self.path)
        self.data, self.warning = data, ""

    def equity_on(self, data, quote, day):
        """Account value at one confirmed close since the last save, or None while a close is missing."""
        total = data["equity"]
        for p in data["positions"]:
            q, s = quote(p["symbol"]), quote(p["stock"])
            close = close_on(q, day)
            if close is None or p["mark"] is None or not s or any(rescaled(x, p["seen"][k]) for k, x in ((p["symbol"], q), (p["stock"], s))):
                return None
            total += p["shares"]*(close-p["mark"])
        return total

    def ending(self, data, quote, clock):
        """The first close at which everything had to be sold, whether or not anyone looked that evening."""
        if data["ended"]:
            return data["ended"]
        for day in sessions(data["since"], finished(clock)):
            value = self.equity_on(data, quote, day)
            raised = data["raised"] and day >= data["raised"]
            state = value is not None and sprint.state(data["start"], value, first=data["first"], way=data["way"], raised=raised)
            if state in ("goal", "floor"):
                return [day, state]
        return None

    def way(self, payload):
        """A round keeps the way it began with."""
        old = self.data
        way = payload.get("way", "tight") if not old or payload.get("begin") else old["way"]
        if way not in sprint.WAYS:
            raise ValueError("请选择打法")
        return way

    def update(self, payload, quote, clock, now):
        """Save one consistent snapshot of the account. `begin` closes the round and opens another."""
        if not isinstance(payload, dict):
            raise ValueError("格式不正确")
        equity = number(payload.get("equity"), "账户净值", 1, 1e9)
        leverage = number(payload.get("leverage", sprint.LEVERAGE), "总倍数", 1, sprint.LEVERAGE)
        with self.lock:
            old, way = self.data, self.way(payload)
            held = positions(payload.get("positions", []), clock["day"], way)
            if old and payload.get("revision") != old["revision"]:
                raise Conflict("另一个窗口刚改过。请关闭这个窗口，重新打开再填。")
            before = {(p["symbol"], p["day"]): p for p in old["positions"]} if old else {}
            if old and way != old["way"] and any((p["symbol"], p["day"]) in before for p in held):
                raise ValueError("换打法之前，先把手上的卖掉，并撤掉它们的止损单")
            if old and payload.get("begin") and way == "strong" and any((p["symbol"], p["day"]) in before for p in held):
                raise ValueError("冲刺每轮都要全部卖掉。先把手上的卖掉并点「已卖出」，再开始新一轮")
            for p in held:
                q, same = quote(p["symbol"]), before.get((p["symbol"], p["day"]))
                identify(p, q)
                if not same:
                    plausible(p, q, quote(p["stock"]))
                p.update(since=same["since"] if same else p["day"], mark=None, seen={})
                if same and same["stop"] != p["stop"]:       # a moved stop only counts from the next session
                    p["since"] = str(today.after(date.fromisoformat(clock["day"])))
                note(p, quote)
            count = {p["symbol"]: p["shares"] for p in before.values()}
            larger = {p["symbol"] for p in held if p["shares"] > count.get(p["symbol"], p["shares"])}
            added = any((p["symbol"], p["day"]) not in before for p in held)
            closed = payload.get("closed") is True      # bought and sold again since the last save: part of the old round
            data = copy.deepcopy(old) if old else dict(rounds=1, revision=0, traded=False, ended=None, log=[], left=[],
                                                       orders=None, offered=None, open=[])
            if old:
                # A double stays a double. Only the close this save refers to is judged again, unless something was sold.
                # A sale recorded on a later day is the one that was due, whatever prices have done since.
                ended = None if payload.get("undo") is True else self.ending(old, quote, clock)
                sold = set(before)-{(p["symbol"], p["day"]) for p in held}
                wrong = (ended and ended[1] == "floor" and ended[0] == clock["day"] and sold and held
                         and equity > sprint.bottom(old["start"], old["way"], old["raised"]))
                data["ended"] = ended if ended and not wrong and (ended[0] < clock["day"] or sold) else None
            if not old or payload.get("begin"):
                target = str(today.after(date.fromisoformat(clock["day"])))      # the next session that can still get orders
                if old:
                    over = (data["ended"] or ["", ""])[1] == "goal" or sprint.state(
                        old["start"], equity, 1, old["rounds"], old["first"], old["way"]) in ("goal", "quit")
                    data["log"] = [*old["log"], dict(began=old["began"], ended=clock["day"], start=old["start"], end=equity)][-20:]
                    # A finished series, or one that never traded, starts counting afresh.
                    if over or (old["rounds"] == 1 and not (old["traded"] or closed)):
                        data["rounds"], old = 1, None
                    else:
                        data["rounds"] += bool(old["traded"] or closed)
                if not old:
                    data["first"] = equity
                data.update(start=equity, began=target, traded=False, ended=None, way=way, left=[],
                            protect=way == "strong" and payload.get("protect") is True, raised=None, lift=None)
                closed = False
            elif payload.get("start") is not None:
                data["start"] = number(payload["start"], "本轮起点", 1, 1e9)
                if data["rounds"] == 1:
                    data["first"] = data["start"]
            data.update(equity=equity, leverage=leverage, positions=held, updated=int(now), since=clock["day"],
                        traded=data["traded"] or added or closed, revision=data["revision"]+1)
            # A suggested purchase or an overnight move is not a fill. The line goes by what is recorded: it rises with
            # the cost of the positions after an addition was offered, in whatever order the owner answers, and comes
            # down again when that was a mistake. A split changes the share count but not the cost.
            if data["lift"] and held and not data["ended"]:
                # A partial fill counts from a fifth of what was offered. A corrected price or a few shares do not.
                base, now_held = data["lift"], {p["symbol"]: p for p in held}
                more = sum(max(0, now_held[s]["shares"]*now_held[s]["entry"]-paid) for s, paid in base["cost"].items()
                           if s in now_held and now_held[s]["shares"] > base["shares"].get(s, 0))
                if more >= .2*base["offer"]:
                    base["done"] = True
                elif all(s in now_held for s in base["cost"]):      # nothing was sold, so it was a mistake
                    base["done"] = False
                data["raised"] = (data["raised"] or max(clock["day"], base["day"])) if base["done"] and data["protect"] else None
            self.answer(data, payload.get("answered"), larger)
            self.write(data)

    @staticmethod
    def answer(data, answered, larger=()):
        """Close the offered orders the owner has dealt with: recorded, not bought, or sold again.

        larger holds the positions whose recorded share count has grown, which answers an offered addition.
        """
        done = {(p["stock"], p["day"]) for p in data["positions"]}
        if isinstance(answered, list):
            done |= {(a.get("symbol"), a.get("day")) for a in answered if isinstance(a, dict)}
        held = {p["symbol"] for p in data["positions"]}
        settled = lambda o, day: (o["symbol"], day) in done or o["add"] and (o["symbol"] in larger or o["symbol"] not in held)
        data["open"] = [o for o in data["open"] if not settled(o, o["day"])]
        offered = data["offered"]
        if offered:         # recorded during the session, and perhaps sold again before it ends
            offered["items"] = {s: o for s, o in offered["items"].items() if not settled(o, offered["target"])}

    def dismiss(self, payload):
        """An offered order was not bought. Nothing else about the account changes."""
        with self.lock:
            if not self.data:
                return
            data = copy.deepcopy(self.data)
            self.answer(data, payload.get("answered"))
            if data != self.data:
                self.write(data)

    def leave_out(self, payload):
        """The owner does not want this stock in the round, for example because it is being taken over for shares."""
        symbol = market.symbols([payload.get("symbol")])[0]
        with self.lock:
            if not self.data or not self.data["offered"] or symbol not in self.data["offered"]["items"]:
                raise ValueError("这只已经不在单子里了，请刷新页面")
            data = copy.deepcopy(self.data)
            data["left"] = [*data["left"], symbol]
            data["offered"]["left"] = [*data["offered"].get("left", []), symbol]     # its order may already be placed
            del data["offered"]["items"][symbol]
            data["orders"] = None           # made again without it while the market is closed
            self.write(data)

    def follow(self, p, quote, done):
        """What to do with one position, judged on the closes of its stock since the purchase."""
        q, s = quote(p["symbol"]), quote(p["stock"])
        kind = q and q["leveraged"] is not False and mistyped(p, q)
        problem = ("quote" if not q or not s or q["leveraged"] is False else "kind" if kind else "mark" if p["mark"] is None else
                   "split" if any(rescaled(x, p["seen"][k]) for k, x in ((p["symbol"], q), (p["stock"], s))) else
                   "close" if p["day"] <= done and (close_on(q, done) is None or close_on(s, done) is None) else None)
        item = {k: p[k] for k in ("symbol", "stock", "multiple", "shares", "entry", "stop", "day")}
        item.update(pricedAt=q and q.get("pricedAt"), basis=q and q.get("basis"))
        item.update(problem=problem, kind=kind or None, base=close_on(q, done), price=q and round(q["price"], 4), late=bool(q and q["late"] or s and s["late"]),
                    gain=q and round(100*(q["price"]/p["entry"]-1), 2), action=None, due=None, line=None, lineDay=None, touched=False)
        if s and p["stop"] is None and problem not in ("split", "kind"):
            item["action"] = "hold"         # "strong" only ever sells the whole account
        elif s and problem not in ("split", "kind"):
            bars = [b for b in s["bars"] if b[3] is not None]
            closed = bars if s["final"] else bars[:-1]
            below = next((b for b in closed if b[0] >= p["day"] and b[2] < b[3]), None)     # sold at the next open
            action = sprint.advice(p["day"], p["stop"], bars, s["final"], s["regular"] if s["day"] >= p["day"] else None, p["since"])
            decided = below or (closed[-1] if closed else None)
            item.update(action="stop" if action == "stop" else "sell" if below else "hold", due=below and below[0],
                        line=decided and round(decided[3], 2), lineDay=decided and decided[0],
                        touched=any(b[0] >= p["day"] and b[1] <= p["stop"] for b in closed))
        return item

    def view(self, quote, outcome, fund, observation, clock, now):
        """Everything the page shows.

        outcome(symbol, day, trigger, floor) says what an order met in a finished session, or None.
        fund(stock) names a 2x fund, or None. observation is the screen's latest next-session result.
        """
        plan, incomplete = (observation or {}).get("plan"), (observation or {}).get("incomplete", 0)
        target, done = upcoming(clock), finished(clock)
        fresh = bool(plan and plan["target"] == target)
        # Late closes and failed downloads are waited for, but not for ever.
        settled = fresh and (not incomplete or observation.get("read", now) >= clock["close"]+3600)
        result = dict(state="setup", target=target, open=clock["open"], warning=self.warning, positions=[], orders=[], filled=[],
                      scan=dict(count=plan["count"], minimum=plan["minimum"], incomplete=0 if settled else incomplete) if fresh else None,
                      rules=dict(leverage=sprint.LEVERAGE, goal=sprint.GOAL, rounds=sprint.ROUNDS, sessions=sprint.SESSIONS,
                                 chase=sprint.CHASE, days=sprint.DAYS, ways={k: w._asdict() for k, w in sprint.WAYS.items()}))
        with self.lock:
            if not self.data:
                return result
            data = copy.deepcopy(self.data)
            for o in [*((data["orders"] or {}).get("items", [])), *((data["offered"] or {}).get("items", {}).values()), *data["open"]]:
                if not o["add"] and not o["fund"]["symbol"]:
                    o["fund"]["symbol"] = fund(o["symbol"])     # the search can end after the list was made
            for p in data["positions"]:
                if p["mark"] is None and now-data["updated"] <= 900:
                    note(p, quote)          # saved before its first quote arrived
            result["positions"] = items = [self.follow(p, quote, done) for p in data["positions"]]
            typed = done < data["since"]     # saved during this session: no close belongs to that equity yet
            closing = data["equity"] if typed else self.equity_on(data, quote, done)
            ready = closing is not None and not any(i["problem"] for i in items)
            closing = data["equity"] if closing is None else closing
            data["ended"] = ended = self.ending(data, quote, clock)
            session = len(sessions(data["began"], target))
            state = sprint.state(data["start"], closing, session, data["rounds"], data["first"], data["way"], data["raised"] and done >= data["raised"])
            state = ended[1] if ended else "open" if state in ("goal", "floor") else state      # those two need a close
            if state in ("floor", "over") and not data["positions"] and (closing <= data["first"]*(1-sprint.WAYS[data["way"]].ruin)
                                                                        or data["traded"] and data["rounds"] >= sprint.ROUNDS):
                state = "quit"          # say so now, and not only after another round was begun

            offered = data["offered"]
            if offered and offered["target"] != target:
                known = {(o["symbol"], o["day"]) for o in data["open"]}
                data["open"] += [dict(o, day=offered["target"]) for o in offered["items"].values()
                                 if (o["symbol"], offered["target"]) not in known]
                data["offered"] = offered = None
                self.answer(data, None)
            for o in list(data["open"]):
                seen = "sent" if o["floor"] is None else outcome(o["symbol"], o["day"], o["trigger"], o["floor"])
                if seen == "expired":
                    data["open"].remove(o)          # never got there, so it cannot have filled
                else:
                    result["filled"].append(dict(o, state=seen or "unknown"))
            # Something was probably bought or sold that the saved equity does not know about.
            pending = bool(data["open"]) or any(i["action"] == "stop" or i["due"] and i["due"] < done for i in items)

            listed = data["orders"]
            if listed and listed["target"] != target:
                data["orders"] = listed = None
            if not clock["open"]:
                if state != "open" or pending or not ready:
                    data["orders"] = None
                elif settled and not (listed and listed["revision"] == data["revision"]):
                    data["orders"] = self.offer(data, items, closing, plan, observation["strongest"], session, target, fund)
                    given = (offered or {}).get("items", {})
                    for o in data["orders"]["items"]:       # orders that were placed by an earlier list may now be too large
                        was = max((given.get(o["symbol"]) or {}).get(k) or 0 for k in ("shares", "was"))
                        o["was"] = was if o["shares"] < .9*was else None
                    data["offered"] = dict(target=target, items=dict(given, **{o["symbol"]: o for o in data["orders"]["items"]}), left=(offered or {}).get("left", []))
                    adds = {o["symbol"]: o["cost"] for o in data["orders"]["items"] if o["add"]}
                    if adds:
                        base = [p for p in data["positions"] if p["symbol"] in adds]
                        data["lift"] = dict(day=target, offer=sum(adds.values()), done=False, cost={p["symbol"]: p["shares"]*p["entry"] for p in base},
                                            shares={p["symbol"]: p["shares"] for p in base})
            if data != self.data:
                try:
                    self.write(data)
                except OSError:
                    logging.exception("Could not save the plan")
                    self.data, self.warning = data, "本机文件写不进去，关闭后可能丢失本轮计划。"
        live = data["equity"]+sum(p["shares"]*(quote(p["symbol"])["price"]-p["mark"]) for p, i in zip(data["positions"], items)
                                  if i["problem"] in (None, "close"))
        for order in (data["orders"] or {}).get("items", []):
            status = None
            if clock["open"]:
                q, c = quote(order["symbol"]), plan["candidates"].get(order["symbol"]) if fresh else None
                recorded = (order["symbol"] not in (data["offered"] or {}).get("items", {}) if order["add"] else
                            any(p["stock"] == order["symbol"] and p["day"] == target for p in data["positions"]))
                status = ("recorded" if recorded else "sent" if order["floor"] is None else strategy.outcome(*q["range"], order["trigger"], order["floor"], False)
                          if q and q["day"] == target and q["range"] and not q["late"] else c["state"] if c else "unknown")
            result["orders"].append(dict(order, status=status))
        way, listed = sprint.WAYS[data["way"]], {o["symbol"] for o in (data["orders"] or {}).get("items", [])}
        low = sprint.bottom(data["start"], data["way"], data["raised"])
        result.update(protect=data["protect"], raised=data["raised"])
        given, gone = data["offered"] or {}, []
        if given and not clock["open"]:         # placed the evening before by a list that no longer holds
            typed_in = {p["stock"] for p in data["positions"]}      # purchases recorded before they filled are still wanted
            gone = [*(s for s in given.get("left", []) if s not in listed),
                    *(s for s, o in given["items"].items() if (o["add"] or s not in typed_in) and (state != "open" or data["orders"] and s not in listed))]
        result.update(state=state, ready=ready, pending=pending, cancel=gone,
                      reason=None if state != "quit" else "loss" if min(closing, data["start"]) <= data["first"]*(1-way.ruin) else "rounds",
                      way=data["way"], revision=data["revision"], updated=data["updated"], leverage=data["leverage"], entered=data["equity"],
                      ended=ended and ended[0],
                      typed=typed, closed=done, closing=round(closing, 2), live=round(live, 2), start=data["start"], first=data["first"],
                      change=round(100*(closing/data["start"]-1), 2), goalAt=round(data["start"]*(1+sprint.GOAL), 2),
                      lowAt=round(low, 2), liftAt=round(data["start"]*(1+sprint.LIFT), 2) if way.floor else None,
                      borrowed=round(sum(p["shares"]*(i["base"] or 0)*p["multiple"] for p, i in zip(data["positions"], items))/closing, 2) if closing else None,
                      quitAt=round(data["first"]*(1-way.ruin), 2),
                      round=data["rounds"], traded=data["traded"], began=data["began"], ends=last_session(data["began"]),
                      session=session, skipped=(data["orders"] or {}).get("skipped", {}), listed=bool(data["orders"]), log=data["log"][-4:],
                      warning=self.warning)
        return result

    @staticmethod
    def offer(data, items, closing, plan, strongest, session, target, fund):
        """The order list for one session. It is stored and not touched again unless the account is saved."""
        exposure, way = {}, sprint.WAYS[data["way"]]
        for p, i in zip(data["positions"], items):
            exposure[p["stock"]] = exposure.get(p["stock"], 0)+p["shares"]*i["base"]*p["multiple"]
        free, gains, result = way.slots-len(data["positions"]), {}, dict(target=target, revision=data["revision"], items=[], skipped={})
        if data["way"] == "tight":
            names, leverage = [(s, c["high"], c["low"]) for s, c in plan["candidates"].items()], data["leverage"]
        else:                       # own money first, borrowed money only after a gain
            names, leverage = [(s["symbol"], s["close"], None) for s in strongest if s["symbol"] not in data["left"]], min(1., data["leverage"])
            names = names if free and session <= sprint.DAYS else []
            gains = {s["symbol"]: s["gain"] for s in strongest}
            more = 0. if names or (data["lift"] or {}).get("done") else sprint.lift(data["start"], closing, sum(exposure.values()), data["leverage"])
            if more:
                for p, i in zip(data["positions"], items):
                    shares = int(p["shares"]*more+1e-9)
                    if not shares:
                        continue
                    result["items"].append(dict(symbol=p["symbol"], add=True, trigger=round(i["base"], 2), limit=round(i["base"], 2), floor=None, shares=shares,
                                                cost=round(shares*i["base"], 2), loss=None, lossShare=None, gain=None, fund=dict(symbol=None, cost=0, loss=None)))
                return result
        orders, result["skipped"] = sprint.tickets(closing, exposure, names, leverage, free, way.slots)
        for order in orders:
            floor, money = order["floor"], order.pop("money")
            order.update({k: round(v, 2) for k, v in order.items() if isinstance(v, float)}, add=False, gain=gains.get(order["symbol"]),
                         lossShare=None if floor is None else round(100*order["loss"]/closing, 1),
                         fund=dict(symbol=fund(order["symbol"]), cost=round(money/2, 2),
                                   loss=None if floor is None else round(200*(1-floor/order["trigger"]), 1)))
        result["items"] = orders
        return result
