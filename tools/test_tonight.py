"""The daily line for the phone. Made-up boards, no network access."""
import io
import json
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import market
import tonight

DAY, NEXT = "2026-12-30", "2026-12-31"
START, THEN = market.session(date.fromisoformat(DAY))[0], market.session(date.fromisoformat(NEXT))[0]
OWNER = {"account": 10000, "size": "weak"}


def board(action="wait", weak=True, fund=None, **changes):
    row = dict(fund="SOXL", day=DAY, close=37.2, before=39.64, step=1.21, state="before", held=None)
    row.update(changes)
    dips = [dict(index="QQQ", fund="TQQQ", next=DAY, action="wait", close=674.72, price=53.01, buyAt=655.23),
            dict(index="SMH", fund="SOXL", next=DAY, action=action, close=444.03, price=37.2, buyAt=420.53 if action == "wait" else None)]
    return dict(breakout=dict(day=DAY, start=START, next=THEN, rows=[dict(fund="LABU", day=DAY, step=5.4, state="before", close=222., held=dict(hit=1, paid=228.))]+([row] if fund is None else [])),
                dips=dict(rows=dips, idle=dict(hold=not weak)), guards={})


class LineTests(unittest.TestCase):
    def plan(self, *args, owner=OWNER, now=START-3*3600, **kw):
        text = tonight.plan(board(*args, **kw), owner, now)
        self.assertLessEqual(len(text), tonight.MOST)
        self.assertNotIn("LABU", text)
        return text

    def test_an_evening_with_an_order(self):
        text = self.plan()
        self.assertTrue(text.startswith("周四 1:00开盘：SOXL涨到开盘价+1.21才买，50%约130股，周五 1:00开盘卖。"))
        self.assertIn("SOXL约31.3(SMH收≤420.53)", text)
        self.assertIn("TQQQ约48.4(QQQ收≤655.23)", text)
        self.assertIn("25%约65股", self.plan(weak=False))
        self.assertIn("50%，", self.plan(owner={}))                 # no account: only the part, in the usual size
        flagged = board()
        flagged["guards"]["breakout|SOXL|long|"] = dict(why=["前收低于两条均线"])
        self.assertIn("(有风险提示)", tonight.plan(flagged, OWNER, START-60))

    def test_the_dip_rule_comes_first(self):
        bought = self.plan("buy")
        self.assertTrue(bought.startswith("周四 1:00开盘：开盘买SOXL 50%约134股，SMH跌到恐慌价了；SOXL涨到"))
        self.assertIn("抄底的SOXL开盘卖；", self.plan("sell"))
        self.assertIn("抄底的SOXL继续拿；", self.plan("hold"))
        self.assertIn("昨晚的SOXL买到了就开盘卖；", self.plan(held=dict(hit=1, paid=38.)))
        self.assertNotIn("昨晚的SOXL", self.plan(held=dict(hit=1, paid=38., net=.01)))

    def test_a_weak_market_has_a_second_breakout_and_a_short_side(self):
        both = board()
        both["breakout"]["rows"].append(dict(fund="TQQQ", day=DAY, close=53.01, step=.73, state="before", half=True))
        text = tonight.plan(both, OWNER, START-60)
        self.assertIn("SOXL涨到开盘价+1.21才买，50%约130股，TQQQ涨到开盘价+0.73才买，25%约46股，周五 1:00开盘卖", text)
        self.assertLessEqual(len(text), tonight.MOST)
        both["breakout"]["rows"][1].update(level=39.08, opening=37.86, state="waiting")
        both["breakout"]["rows"][2].update(level=54.12, opening=53.39, state="waiting")
        self.assertEqual(tonight.opening(both, OWNER, START+90), "SOXL开37.86，触发价39.08，50%约127股；TQQQ开53.39，触发价54.12，25%约46股。"
                         "挂买入STP，当天有效，挂好可以睡。先看可用资金。周五 1:00开盘卖。")
        both["breakout"]["rows"][1]["state"] = "hit"
        self.assertIn("SOXL已经碰到触发价39.08，挂了单的去看成交，没挂就别追；TQQQ开53.39", tonight.opening(both, OWNER, START+90))
        both["breakout"]["rows"][1].update(step=None, state="none")         # only TQQQ closed lower
        self.assertTrue(tonight.opening(both, OWNER, START+90).startswith("TQQQ开"))
        for action, said in (("buy", "开盘买SQQQ 25%约63股，QQQ在弱市急涨了；"), ("sell", "SQQQ开盘卖；"), ("hold", "SQQQ继续拿；"), ("wait", "")):
            both["dips"]["short"] = dict(action=action, next=DAY, price=39.16)
            self.assertIn(said, tonight.plan(both, OWNER, START-60))
        self.assertNotIn("SQQQ", tonight.plan(both, OWNER, START-60))

    def test_single_stocks_are_named_when_their_rule_acts(self):
        stocks = [dict(symbol=s, action=a, next=d) for s, a, d in (("AAA", "buy", DAY), ("BBB", "wait", DAY), ("CCC", "sell", DAY), ("DDD", "buy", NEXT))]
        text = tonight.plan(dict(board(), large=stocks), OWNER, START-60)
        self.assertIn("CCC买过的开盘卖；个股开盘买AAA，每只25%；", text)
        self.assertNotIn("DDD", text)
        self.assertNotIn("个股", tonight.plan(dict(board(), large=stocks[1:2]), OWNER, START-60))

    def test_the_watched_fund_is_only_named_when_the_rule_acts(self):
        def text(action, day=DAY, dips="wait"):
            return tonight.plan(dict(board(dips), watched=dict(action=action, close=100., next=day)), OWNER, START-60)
        self.assertIn("开盘买CIBR 50%约50股，网络安全急跌到位了；", text("buy"))
        self.assertIn("CIBR买了的话开盘卖；", text("sell"))
        self.assertIn("CIBR买了的话继续拿；", text("hold"))
        for quiet in (text("wait"), text("buy", NEXT), text("buy", dips="buy"), self.plan()):
            self.assertNotIn("CIBR", quiet)

    def test_the_watched_fund_is_judged_by_full_sessions(self):
        days = [str(date(2026, 11, 2)+timedelta(n)) for n in range(58)]
        closes = [100+i*.5 for i in range(55)]+[110, 100, 130]          # two sharp falls, then the day that is still running
        rows = [[d, c, c, c, c, 1] for d, c in zip(days, closes)]
        read = lambda running, symbol="CIBR": tonight.watched(dict(clock=dict(open=running), detail=dict(symbol=symbol, daily=rows)))
        self.assertEqual((read(True)["day"], read(True)["close"]), (days[-2], 100))
        self.assertIn(read(True)["action"], ("buy", "hold"))
        self.assertEqual(read(False)["action"], "sell")
        self.assertEqual(read(True)["next"], "2026-12-29")
        self.assertIsNone(read(True, "SOXL"))
        self.assertIsNone(tonight.watched({}))

    def test_nothing_to_do_and_nothing_known(self):
        self.assertIn("SOXL昨天没跌，不挂突破单。抄底等", self.plan(step=None, state="none"))
        self.assertIn("还没算出来", self.plan(step=None, state="loading"))
        self.assertEqual(self.plan(now=START-3*86400), "今晚美股休市，不用看盘。下一场周四 1:00开盘。")
        self.assertEqual(tonight.plan({}, OWNER, START), tonight.DOWN)
        stale = board()
        stale["dips"]["rows"][1]["next"] = "2026-12-29"
        self.assertIn("SOXL抄底价还没更新。", tonight.plan(stale, OWNER, START-60))

    def test_the_exact_order_after_the_opening(self):
        after = lambda now=START+90, **kw: tonight.opening(board(**kw), OWNER, now)
        self.assertEqual(after(level=39.01, opening=37.8, state="waiting"),
                         "SOXL开37.80，触发价39.01，50%约128股。挂买入STP，当天有效，挂好可以睡。先看可用资金。周五 1:00开盘卖。")
        self.assertIn("还没读到", after())
        spare = board()
        spare["detail"] = dict(symbol="SOXL", day=DAY, daily=[["2026-12-29", 1, 1, 1, 1], [DAY, 37.86, 38.1, 37.5, 37.9]])
        self.assertIn("SOXL开37.86，触发价39.07，", tonight.opening(spare, OWNER, START+90))
        spare["detail"]["day"] = "2026-12-29"
        self.assertIn("还没读到", tonight.opening(spare, OWNER, START+90))
        self.assertIn("没挂就别追", after(level=39.01, opening=37.8, state="hit"))
        self.assertEqual([after(step=None), after(now=START-60, level=39.01), tonight.opening({}, OWNER, START)], ["", "", ""])

    def test_the_sizes_are_those_of_the_page(self):
        page = (Path(tonight.__file__).resolve().parents[1]/"live.js").read_text(encoding="utf-8")
        found = re.search(r"const SIZES = \{(.*?)\};", page).group(1)
        shown = {k: tuple(float(x) for x in v.split(",")) for k, v in re.findall(r"(\w+):\[([^\]]+)\]", found)}
        self.assertEqual(shown, tonight.SIZES)

    def test_the_command_survives_a_missing_service_and_file(self):
        def run(*argv, **kw):
            out = io.StringIO()
            out.reconfigure = lambda **_: None
            with patch("sys.argv", ["tonight.py", *argv]), patch.object(tonight.claude_alerts, "get_board", **kw), patch("time.sleep"), \
                    patch("time.time", side_effect=[START+20*i for i in range(1, 90)]), redirect_stdout(out):
                tonight.main()
            return out.getvalue().strip()
        with tempfile.TemporaryDirectory() as folder, patch.object(tonight, "SETTINGS", Path(folder)/"push.json"):
            self.assertEqual(run(side_effect=OSError), tonight.DOWN)
            tonight.SETTINGS.write_text(json.dumps(OWNER))
            ready = board(level=39.01, opening=37.8, state="waiting")
            self.assertIn("128股", run("--open", side_effect=[board(), ready]))
            self.assertEqual(run("--open", return_value=board(step=None)), "")
            slept, clock = [], [START-3*3600]           # started in the evening
            def sleep(seconds):
                slept.append(seconds)
                clock[0] += seconds
            out = io.StringIO()
            out.reconfigure = lambda **_: None
            with patch("sys.argv", ["tonight.py", "--open"]), patch.object(tonight.claude_alerts, "get_board", side_effect=[board(), board(), ready]), \
                    patch("time.sleep", side_effect=sleep), patch("time.time", side_effect=lambda: clock[0]), redirect_stdout(out):
                tonight.main()
            self.assertEqual(slept, [3*3600+40, 5])
            self.assertIn("触发价39.01", out.getvalue())


if __name__ == "__main__":
    unittest.main()
