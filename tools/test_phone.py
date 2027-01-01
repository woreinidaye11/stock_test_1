"""The phone line, the messages and their schedule, offline. No Claude process is ever started here."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import unittest
from unittest.mock import Mock, patch

import courier
import market
import phone
import picks
import strength
import todo

LAST, DAY, NEXT = "2026-12-30", "2026-12-31", "2027-01-04"
START, CLOSE = market.session(date.fromisoformat(DAY))
THEN = market.session(date.fromisoformat(NEXT))[0]
OWNER = {"account": 10000, "size": "weak"}
ODDS = dict(n=149, wins=94, mean=.0191, worst=-.16)


def board(now=START-3600, key="breakout|SOXL", **order):
    """Made-up, with SOXL waiting for a breakout and one large stock that fell far enough."""
    day = DAY if now < CLOSE else NEXT
    row = dict(fund="SOXL", day=day, close=35.42, step=1.8, state="before", held=None)
    row.update(order)
    pick = dict(key=key, second="large|AAA", reason="selected" if key else "none", market="weak",
                rows=[dict(ODDS, key="breakout|SOXL"), dict(ODDS, key="large|AAA", n=130, wins=87, mean=.0153, worst=-.2)])
    return dict(clock=market.market_clock(now), breakout=dict(day=day, start=market.session(date.fromisoformat(day))[0], next=THEN if day == DAY else THEN+86400, rows=[row]),
                dips=dict(rows=[dict(index="QQQ", fund="TQQQ", next=day, action="wait", close=669.63, buyAt=662.43, price=51.5)], idle=dict(hold=False)),
                large=[dict(symbol="AAA", next=day, action="buy", price=100., sellAbove=104.5, rank=3), dict(symbol="BBB", next=day, action="wait", price=50., buyAt=49.5, rank=4)],
                quotes=[dict(symbol="SOXL", price=36.), dict(symbol="AAA", price=103.)], cashPick=pick)


class MessageTests(unittest.TestCase):
    def check(self, message, act=True):
        self.assertLessEqual(len(message["text"]), phone.MOST)
        self.assertIs(message["act"], act)
        return message["text"], message["detail"]

    def test_the_first_words_are_what_to_do(self):
        text, detail = self.check(todo.evening(board(), OWNER))
        self.assertEqual(text, "今晚要做：1:01 挂 SOXL 买入STP，触发价=开盘价+1.80，134 股(50%)，碰到才买，周二 1:00开盘卖，赚就先卖一半。")
        for part in ("1. **1:01**　挂 SOXL（半导体 3 倍）买入止损单 STP，134 股（50%，约 $4,987）", "149 次，63% 赚钱", "**第二名**　AAA", "QQQ 收在 662.43", "BBB 收在 49.50", "隔夜跳空", "**移动止盈怎么做**"):
            self.assertIn(part, detail)
        text, detail = self.check(todo.evening(board(key="large|AAA"), OWNER))
        self.assertEqual(text, "今晚要做：1:00 开盘买 AAA 25 股(25%)。")
        self.assertIn("AAA 收盘站上 5 日线（现在约 104.50），再下一个开盘卖：亏就全卖，赚就先卖一半、剩一半移动止盈，最多拿 10 个交易日，中途跌 20% 先卖", detail)
        calm = board(key="large|AAA")
        calm["cashPick"]["market"] = "calm"
        detail = self.check(todo.evening(calm, OWNER))[1]
        self.assertIn("再下一个开盘卖，最多拿 10 个交易日", detail)
        self.assertNotIn("移动止盈", detail)
        self.assertIn("账户的 50%", self.check(todo.evening(board(), {}))[0])            # no account on this computer

    def test_nothing_to_do_is_said_as_plainly(self):
        text, detail = self.check(todo.evening(board(key=None), OWNER), False)
        self.assertTrue(text.startswith("今晚不用操作，没有新单。在等：BBB 收在 49.50"))
        self.assertTrue(detail.startswith("**不用操作 · 周五 1/1**"))

    def test_what_is_sold_comes_first(self):
        due = [dict(symbol="CCC", shares=7, day=LAST, part=.25, paid=50., state="sell")]
        self.assertTrue(self.check(todo.evening(board(), OWNER, due, due))[0].startswith("今晚要做：1:00 开盘卖 CCC 7 股；1:01 挂 SOXL"))
        order = todo.opening(board(level=37.3, opening=35.5, state="waiting"), OWNER)
        text, detail = self.check(todo.at_open(order, due))
        self.assertEqual(text, "现在做：先卖 CCC 7 股；再挂 SOXL 买入STP 37.30，134 股(50%)，当天有效。挂好就能睡，周二 1:00开盘卖，赚就先卖一半。")
        self.assertIn("停止价 37.30 → 数量 134 → 有效期 DAY", detail)
        self.assertIn("今晚没有新单", self.check(todo.at_open(None, due))[0])

    def test_half_is_sold_and_the_rest_is_trailed(self):
        item = dict(symbol="CCC", kind="large", shares=7, day=LAST, part=.25, paid=50., state="sell", run=True, sellOn=DAY)
        text, detail = self.check(todo.evening(board(), OWNER, [item], [item]))
        self.assertTrue(text.startswith("今晚要做：1:00 开盘卖 CCC：高于 50.00 先卖 4 股，剩下挂止损 50.00；低于就全卖；1:01 挂 SOXL"))
        self.assertIn("低于买入价：7 股卖掉", detail)
        half = dict(item, state="half", half=54., halfOn=DAY, guard=50.)
        text, detail = self.check(todo.at_open(None, [half]))
        self.assertTrue(text.startswith("现在做：卖 CCC 4 股，剩 3 股挂止损 50.00。"))
        self.assertIn("剩下 3 股挂卖出止损单 STP，停止价 50.00，有效期 GTC", detail)
        self.assertIn("卖 CCC 7 股", self.check(todo.at_open(None, [dict(item, state="closed", sold=49.)]))[0])
        up = dict(half, guard=55.44, raisedOn=DAY, lastClose=DAY)
        after = board(CLOSE+3600, key=None)
        text, detail = self.check(todo.morning(after, OWNER, None, held=[up]))
        self.assertTrue(text.startswith("CCC 先卖的一半 +8.0%，剩下的还拿着。周二要做：CCC 剩下 3 股的止损改到 55.44。"))
        self.assertIn("剩 3 股，止损应该挂在 55.44", detail)
        quiet = self.check(todo.evening(after, OWNER, held=[dict(up, lastClose=NEXT)]), False)
        self.assertIn("今晚不用动", quiet[1])
        self.assertIn("卖掉 CCC 剩下的 3 股", todo.at_open(None, [dict(up, endOn=NEXT)])["text"])
        done = dict(up, state="closed", sold=55.44, net=.09, why="trail")
        self.assertIn("CCC 50.00 买，54.00 先卖一半，剩下的 55.44 卖，整笔 +9.0%", todo.morning(after, OWNER, None, closed=[done])["text"])
        self.assertAlmostEqual(picks.kept(half), 3/7)

    def test_the_order_waits_for_its_price(self):
        self.assertIsNone(todo.opening(board(state="opening"), OWNER))
        self.assertIsNone(todo.opening(board(key=None), OWNER))
        self.assertTrue(self.check(todo.opening(board(key="large|AAA"), OWNER))[0].startswith("现在做：买 AAA 25 股"))
        hit = board(level=37.3, opening=35.5, state="hit", hit=START+2400, paid=37.3)
        text, _ = self.check(todo.trigger(hit, OWNER))
        self.assertTrue(text.startswith("SOXL 10:10 ET 碰到 37.30。挂了单的已买到，现在不用动，周二 1:00开盘卖，赚就先卖一半。"))
        self.assertEqual(todo.opening(hit, OWNER)["text"], text)
        self.assertIsNone(todo.trigger(board(level=37.3, opening=35.5, state="waiting"), OWNER))

    def test_the_scan_says_first_that_nothing_is_to_be_done(self):
        rows = [dict(symbol=s, stock=True, lag=False, change=c, price=10., sector="科技") for s, c in (("UP", 12.3), ("DOWN", -4.2))]
        text, detail = self.check(todo.digest(dict(rows=rows), board(level=37.3, opening=35.5, state="waiting"), OWNER, START+3600), False)
        self.assertEqual(text, "10:30 ET 不用操作。SOXL 还没到 37.30，现在 36.00，差 3.6%。涨 UP +12.3%；跌 DOWN -4.2%。")
        self.assertIn("不追，也不做空", detail)
        held = [dict(symbol="AAA", paid=100., kind="large", day=LAST, state="open")]
        self.assertIn("AAA 103.00，比买入+3.0%", todo.digest(dict(rows=rows), board(key=None), OWNER, START+3600, held)["text"])

    def test_the_morning_tells_the_result_and_what_comes_next(self):
        after = board(CLOSE+3600)
        missed = dict(symbol="SOXL", state="missed", kind="breakout")
        self.assertTrue(self.check(todo.morning(after, OWNER, missed))[0].startswith("SOXL 昨晚没触发，没有成交。周二要做：1:01 挂 SOXL"))
        sold = dict(symbol="AAA", state="closed", kind="large", paid=100., sold=104., net=.038, why="rule")
        text, detail = self.check(todo.morning(after, OWNER, None, closed=[sold]))
        self.assertTrue(text.startswith("AAA 100.00 买、104.00 卖，+3.8%。周二要做"))
        self.assertTrue(detail.startswith("**昨晚的结果**　AAA 100.00 买"))
        self.assertIn("昨晚没有单。下一场还没有新单。", self.check(todo.morning(board(CLOSE+3600, key=None), OWNER, None), False)[0])


class LineTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.local = Path(folder.name)
        phone.switch(self.local, True)
        self.phone = phone.Phone(self.local)
        self.calls, self.answer = [], ""
        self.phone.claude = self.claude
        self.noon = START-12*3600

    def claude(self, *args, **_):
        self.calls.append(args)
        out = "claude attach 123abc45" if args[0] == "--bg" else self.answer if args[0] == "logs" else ""
        return SimpleNamespace(returncode=0, stdout=out)

    def message(self, text="今晚要做：卖掉"):
        return dict(text=text, detail="**细节**", act=True)

    def test_one_message_from_the_record_to_the_phone(self):
        self.assertTrue(self.phone.say("a", self.message(), self.noon+900, self.noon))
        self.assertFalse(self.phone.say("a", self.message("again"), self.noon+900, self.noon))
        self.phone.step(self.noon, False)
        start = self.calls[0]
        self.assertEqual(start[0], "--bg")
        self.assertIn("--remote-control", start)
        allowed = start[start.index("--allowedTools")+1:start.index("--")]
        self.assertEqual(len(allowed), 2)
        self.assertRegex(allowed[0], r"^Bash\(python .*/tools/phone\.py --wait\)$")
        self.assertEqual(allowed[1], "PushNotification")
        self.assertNotIn("卖掉", start[-1])                                     # the message itself never stands in the instructions
        self.phone.step(self.noon+phone.WARM-5, True)
        self.assertIsNone(self.phone.box.take(self.noon))                       # still too early, the session would stay silent
        with patch.object(self.phone.box, "heard", return_value=self.noon+phone.WARM):
            self.phone.step(self.noon+phone.WARM, True)
            got = phone.wait(self.phone.box, clock=lambda: self.noon+phone.WARM+1, rest=lambda _: None)
            self.assertEqual(got, dict(kind="push", text="今晚要做：卖掉", detail="**细节**"))
            self.answer = "PushNotification(earlier message)\n Mobile push requested"
            self.phone.box.taken = lambda name: self.noon+phone.WARM+1
            self.phone.step(self.noon+phone.WARM+8, True)
            self.assertEqual(self.phone.rows[0]["state"], "sent")
            self.answer += "\nPushNotification(今晚要做：\n   卖掉)\n Mobile push requested"
            self.phone.step(self.noon+phone.WARM+12, True)
        self.assertEqual(self.phone.view(self.noon+200)["rows"][0]["stateText"], "已推到手机")
        self.assertEqual(phone.Phone(self.local).rows[0]["state"], "requested")
        self.assertEqual([c[0] for c in self.calls if c[0] in ("--bg", "stop")], ["--bg"])      # it stays open to be read

    def test_nothing_is_sent_at_night_or_when_switched_off(self):
        night = START+3*3600                                                    # 04:00 in Adelaide
        self.phone.say("night", self.message(), night+900, night)
        self.phone.step(night, True)
        phone.switch(self.local, False)
        self.phone.say("off", self.message(), self.noon+900, self.noon)
        self.phone.step(self.noon, True)
        self.assertEqual([r["state"] for r in self.phone.rows], ["muted", "off"])
        self.assertEqual(self.calls, [])

    def test_late_messages_stay_in_the_record_only(self):
        self.phone.say("a", self.message(), self.noon+60, self.noon)
        self.phone.step(self.noon+61, False)
        self.assertEqual((self.phone.rows[0]["state"], self.calls), ("late", []))
        box = phone.Box(self.local)
        box.put("x", dict(kind="push", until=10, text="old"))
        self.assertIsNone(box.take(11))

    def test_a_session_that_went_silent_is_replaced(self):
        with patch.object(self.phone.box, "heard", return_value=0):
            self.phone.step(self.noon, True)
            self.phone.step(self.noon+30, True)
            self.assertEqual([c[0] for c in self.calls], ["--bg"])
            self.phone.step(self.noon+phone.SILENT+1, True)
        self.assertEqual([c[0] for c in self.calls], ["--bg", "stop", "--bg"])
        self.assertEqual(self.calls[1][1], "123abc45")                          # only the one it had opened

    def test_waiting_ends_by_itself_and_the_rest_is_kept_for_the_end(self):
        ticks = iter(range(0, 2000, 300))
        self.assertEqual(phone.wait(self.phone.box, clock=lambda: next(ticks), rest=lambda _: None), dict(kind="idle"))
        self.phone.line = dict(ident="1", started=0)
        self.phone.rest("**Ende**", 100)
        self.phone.rest("**Ende**", 200)
        self.assertEqual(phone.wait(self.phone.box, clock=lambda: 150, rest=lambda _: None), dict(kind="rest", detail="**Ende**"))
        self.assertIsNone(self.phone.box.take(210))

    def test_what_the_tool_answered(self):
        for log, state in (("I sent it", "unverified"), ("PushNotification(abc) Not sent because active", "suppressed"),
                           ("PushNotification(abc) Terminal and mobile notification sent.", "requested"), ("PushNotification(abc)", "unverified"),
                           ("PushNotification(other) Mobile push requested", "unverified")):
            self.assertEqual(phone.delivery(log, "abc"), state)


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.local = Path(folder.name)
        strength.save(self.local/"push.json", OWNER)
        strength.save(self.local/"claude-reports.json", dict(phone=True, hourly=True))
        self.now, self.board = 0, None
        self.desk = courier.Courier(self.local, read=lambda: self.board)
        self.desk.phone.step = Mock()
        self.desk.phone.rest = Mock()
        self.desk.picks.update = Mock(return_value=False)

    def at(self, now, report=None, **order):
        self.board = board(now, **order)
        return self.desk.step(now, report)

    def keys(self):
        return [r["key"] for r in self.desk.phone.rows]

    def test_a_night(self):
        self.at(START-4*3600)
        self.assertEqual(self.keys(), [])
        self.desk.phone.step.assert_called_with(START-4*3600, False)
        self.at(START-3*3600-100)
        self.desk.phone.step.assert_called_with(START-3*3600-100, True)         # the session warms up before the first message
        self.at(START-3*3600)
        self.at(START-3*3600+30)
        self.assertEqual(self.keys(), ["evening-"+DAY])
        self.assertEqual(self.desk.picks.of(DAY)["symbol"], "SOXL")
        self.at(START+10, state="opening")
        self.at(START+40, state="waiting", level=37.3, opening=35.5)
        scan = dict(day=DAY, slot=START+3600, kind="盘中", examined=1, rows=[])
        self.at(START+2420, state="hit", level=37.3, opening=35.5, hit=START+2400, paid=37.3)
        self.at(START+3660, scan, state="hit", level=37.3, opening=35.5, hit=START+2400, paid=37.3)
        self.assertEqual(self.keys(), ["evening-"+DAY, "open-"+DAY, "hit-"+DAY, f"scan-{START+3600}"])
        self.at(START+7260, dict(scan, slot=START+7200), state="hit", level=37.3, opening=35.5, hit=START+2400, paid=37.3)
        self.assertEqual(self.desk.phone.rows[-1]["state"], "muted")            # 03:01 in Adelaide
        self.at(CLOSE+600)
        self.assertNotIn("morning-"+DAY, self.keys())
        self.at(CLOSE+1300)
        self.assertEqual(self.keys()[-1], "morning-"+DAY)
        self.desk.phone.rows[-1]["state"] = "requested"
        self.at(CLOSE+1400)
        self.desk.phone.rest.assert_called_once()

    def test_a_trigger_found_after_a_restart_is_no_news(self):
        self.at(START+40, state="waiting", level=37.3, opening=35.5)
        self.at(START+3000, state="hit", level=37.3, opening=35.5, hit=START+600, paid=37.3)
        self.assertEqual(self.keys(), ["open-"+DAY])

    def test_it_waits_for_complete_data_but_not_for_ever(self):
        self.board = board(START-3*3600)
        self.board["large"][0]["next"] = LAST
        self.desk.step(START-3*3600, None)
        self.assertEqual(self.keys(), [])
        self.desk.step(START-1100, None)
        self.assertEqual(self.keys(), ["evening-"+DAY])

    def test_sales_are_named_at_the_opening_even_without_a_new_order(self):
        self.desk.picks.items = [dict(key="large|AAA", kind="large", symbol="AAA", part=.25, shares=3, day=LAST, state="sell", sellOn=DAY, paid=90.)]
        self.at(START+20, key=None)
        self.assertIn("卖 AAA 3 股", self.desk.phone.rows[0]["text"])

    def test_half_or_all_waits_for_the_opening_price(self):
        item = dict(key="large|AAA", kind="large", symbol="AAA", part=.25, shares=3, day=LAST, state="sell", sellOn=DAY, paid=90., run=True)
        self.desk.picks.items = [item]
        self.at(START+20, key=None)
        self.assertEqual(self.keys(), [])
        self.desk.picks.update = Mock(side_effect=lambda now: item.update(state="half", half=95., halfOn=DAY, guard=90.))
        self.at(START+30, key=None)
        self.assertTrue(self.desk.phone.rows[0]["text"].startswith("现在做：卖 AAA 2 股，剩 1 股挂止损 90.00。"))

    def test_without_an_opening_price_both_ways_are_named(self):
        self.desk.picks.items = [dict(key="large|AAA", kind="large", symbol="AAA", part=.25, shares=3, day=LAST, state="sell", sellOn=DAY, paid=90., run=True)]
        self.at(START+95, key=None)
        self.assertIn("高于 90.00 先卖 2 股", self.desk.phone.rows[0]["text"])

    def test_the_test_message_is_asked_for_by_a_file(self):
        self.board = board()
        self.desk.ask(START-3600)
        strength.save(self.local/"notify"/"ask.json", dict(test=1)) if (self.local/"notify").exists() else None
        self.desk.ask(START-3600)
        self.assertTrue(self.desk.phone.rows[-1]["text"].startswith("测试，不用操作。"))
        self.assertFalse((self.local/"notify"/"ask.json").exists())
        json.dumps(self.desk.view(START), ensure_ascii=False, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
