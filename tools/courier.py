"""Decides when the phone hears something. tools/todo.py writes the messages, tools/phone.py sends and records them.

Three hours before the opening   what there is to do tonight
At the opening                   the order itself, with its price and number of shares
When the order is reached        bought, and when it is sold
Every hour, if switched on       the scan, starting with "nothing to do"
After the close                  what became of it, and what comes next. Not before the quiet hours are over

From 03:00 to 07:00 in Adelaide only explicitly enabled conflict alerts may ring.
"""
import logging
import threading
import time
from datetime import date

import claude_alerts
import conflict_news
import market
import phone
import picks
import strength
import todo
import tonight
from quiet_hours import quiet

EARLY = 3*3600          # seconds from the evening message to the opening
LEAD = phone.WARM+60    # the session has to be up before the first message of the evening
INTERVALS = ("开盘", "盘中")
FRESH = 240             # a trigger noticed later than this is no news any more


def ready(board):
    """Is everything that decides about the next session there?"""
    b, dips, large = board.get("breakout") or {}, (board.get("dips") or {}).get("rows") or [], board.get("large") or []
    day = b.get("day")
    return bool(day and dips and large and all(r.get("next") == day for r in [*dips, *large])
                and not any(r.get("state") == "loading" for r in b.get("rows", [])) and (board.get("cashPick") or {}).get("reason") != "pending")


class Courier:
    def __init__(self, local, updates=None, read=lambda: claude_alerts.get_board("SOXL")):
        self.local, self.read = local, read
        self.phone, self.picks = phone.Phone(local, updates), picks.Picks(local)
        self.looked = 0
        self.wake = threading.Event()

    def conflicts(self, events, now):
        """Cross-source attack reports are independent of the trading calendar."""
        if not self.phone.conflicts_enabled():
            return
        for e in events:
            msg = conflict_news.notification(e,now)
            if msg:
                key = f"conflict-{e['key']}-{e['seen']}"
                if self.phone.say(key,msg,now+1800,now,"conflict"):
                    self.wake.set()

    def settings(self):
        return strength.read(self.local/"push.json", {})

    def switches(self):
        return strength.read(self.local/"claude-reports.json", {})

    def say(self, key, message, until, now, kind):
        if message:
            self.phone.say(key, message, until, now, kind)

    def refresh(self, now):
        """The picks only change with daily prices: look every five minutes, and not at all while nothing is open."""
        if now-self.looked >= 300 and any(i["state"] not in ("closed", "missed") for i in self.picks.items):
            self.looked = now
            self.picks.update(now)

    def evening(self, board, now, settings):
        b = board["breakout"]
        start, day = b["start"], b["day"]
        if not start-EARLY <= now < start or self.phone.find("evening-"+day) or not ready(board) and now < start-1200:
            return
        chosen = todo.pick(board, settings)
        if chosen:
            self.picks.note(chosen, day, now)
        due = self.picks.due(day)
        self.say("evening-"+day, todo.evening(board, settings, due, self.picks.held()), start, now, "evening")

    def session(self, board, now, settings, report):
        b = board["breakout"]
        start, day, chosen = b["start"], b["day"], todo.pick(board, settings)
        due = self.picks.due(day)
        if now < start+1800 and not self.phone.find("open-"+day):
            unknown = lambda: any(i["state"] == "sell" and i.get("run") for i in due) and now < start+90
            if unknown():                   # half or all of it: that depends on the opening price
                self.picks.update(now)
                due = self.picks.due(day)
            order = todo.opening(board, settings)
            if not unknown() and (order or due and (not chosen or chosen["kind"] != "breakout" or now > start+90)):
                self.say("open-"+day, todo.at_open(order, due), start+(1800 if chosen and chosen["kind"] == "breakout" else 900), now, "open")
        if chosen and chosen.get("hit") and now-chosen["hit"] <= FRESH and self.phone.find("open-"+day):
            self.say("hit-"+day, todo.trigger(board, settings), chosen["hit"]+900, now, "hit")
        if report and self.switches().get("hourly"):
            slot = report.get("slot", 0)
            if (report.get("day") == day and report.get("kind") in INTERVALS and slot <= now < slot+900 and report.get("examined")
                    and slot > start+600):              # the first scan comes right after the order of the evening
                held = [i for i in self.picks.held() if i["day"] < day or i["kind"] != "breakout"]
                self.say(f"scan-{slot}", todo.digest(report, board, settings, slot, held), slot+1200, now, "scan")

    def after(self, board, now, settings):
        """After the close, as soon as the data of the day is complete and the owner is up."""
        clock = board["clock"]
        if clock["open"] or quiet(now) or not clock["close"]+1200 <= now < clock["close"]+10*3600 or self.phone.find("morning-"+clock["day"]):
            return False
        if not ready(board) and now < clock["close"]+2*3600:
            return True
        self.looked = now
        self.picks.update(now)
        last = self.picks.of(clock["day"])
        day = board["breakout"]["day"]
        self.say("morning-"+clock["day"], todo.morning(board, settings, last, self.picks.due(day), self.picks.held(), self.picks.closed_on(clock["day"])),
                 now+3*3600, now, "morning")
        return True

    def expects(self, clock, start, now):
        """Should a session be listening now?"""
        if start-EARLY-LEAD <= now < start:
            return True
        close = clock["close"]
        begin = market.session(date.fromisoformat(clock["day"]))[0]
        if not begin <= now < close+10*3600:
            return False
        last = self.phone.find("morning-"+clock["day"])
        return not last or last["state"] in ("new", "sent")

    def step(self, now, report=None):
        board = self.read()
        clock, b = board["clock"], board.get("breakout")
        if not b:
            if self.phone.conflicts_enabled():
                self.phone.step(now,True)
            return 30
        settings = self.settings()
        self.refresh(now)
        self.evening(board, now, settings)
        if clock["open"]:
            self.session(board, now, settings, report)
        self.after(board, now, settings)
        listening = self.expects(clock, b["start"], now)
        live = listening or self.phone.conflicts_enabled()
        self.phone.step(now, live)
        pending = any(r["state"] in ("new","sent") for r in self.phone.rows)
        if not live and not clock["open"] and not pending:
            self.phone.rest(f"**今天的提醒结束了。**下一条大约 {tonight.when(b['start']-EARLY)}，到时候会开一个新的会话，这里的记录不会删。", now)
        if pending:
            return 5
        return 8 if listening and not quiet(now) else 45

    def ask(self, now):
        """A test the owner asked for on the command line."""
        path = self.local/"notify"/"ask.json"
        if path.exists():
            path.unlink(missing_ok=True)
            self.phone.say(f"test-{now}", todo.test(self.read(), self.settings(), self.picks.held()), now+1200, now, "test")

    def run(self, scanner):
        while True:
            pause = 60
            self.wake.clear()
            try:
                now = int(time.time())
                if any(r["kind"]=="conflict" and r["state"] in ("new","sent") for r in self.phone.rows):
                    # A missing price feed must not block an urgent notification.
                    self.phone.step(now,True)
                self.ask(now)
                pause = self.step(now, scanner.snapshot(now) if scanner and self.switches().get("hourly") else None)
            except (OSError, ValueError, LookupError, TypeError) as exc:
                logging.warning("Courier: %s", repr(exc)[:200])
                pause = 20
            except Exception:
                logging.exception("Courier suspended for a minute")
            self.wake.wait(pause)

    def start(self, scanner):
        threading.Thread(target=self.run, args=(scanner,), daemon=True).start()

    def view(self, now):
        return dict(self.phone.view(now), picks=self.picks.view(), hourly=bool(self.switches().get("hourly")))
