"""The bold trade with made-up prices. No network, no waiting."""
from datetime import date
import http.client
import json
from pathlib import Path
import tempfile
import threading
import types
import unittest
from unittest.mock import patch

import double
import double_study as study
import market
import plan
import server
import today

DAYS = ("2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21")
OPEN = {d: market.session(date.fromisoformat(d))[0] for d in DAYS}
CLOSE = {d: market.session(date.fromisoformat(d))[1] for d in DAYS}
FIRST, SECOND = dict(day=DAYS[0], price=40., shares=125.), dict(day=DAYS[2], price=50., shares=100.)


class RuleTests(unittest.TestCase):
    def test_the_three_prices(self):
        line = double.levels(10000, [FIRST])                    # 5000 in the fund, 5000 in cash
        self.assertEqual({k: round(v, 6) for k, v in line.items()}, dict(shares=125, cash=5000, goal=120, stop=28, add=48))
        line = double.levels(10000, [FIRST, SECOND])
        self.assertEqual((line["shares"], line["cash"], line["add"]), (225, 0, None))
        self.assertAlmostEqual(line["goal"], 20000/225)
        self.assertAlmostEqual(line["stop"], 8500/225)
        line = double.levels(10000, [dict(FIRST, shares=250.)], "full")
        self.assertEqual((line["goal"], line["stop"], line["add"]), (80, 28, None))

    def test_the_kind_of_time(self):
        calm = [100.]*400
        self.assertIsNone(double.weather(calm[:300]))
        self.assertEqual(double.weather(calm), dict(fall=0, move=0, fit=False))
        wild = [100*(1.04 if i % 2 else 1) for i in range(20)]
        crash = [100.]*340+[68.]*30+[.72*x for x in wild]
        seen = double.weather(crash)
        self.assertEqual((seen["fall"], seen["fit"]), (-.32, True))
        self.assertGreater(seen["move"], .03)
        seen = double.weather(crash[:370])
        self.assertEqual((seen["fall"], seen["move"], seen["fit"]), (-.32, 0, False))       # deep enough, but it has calmed down
        late = [100.]*260+[68.]+[72.]*(double.SPAN+20)+[.72*x for x in wild]
        self.assertFalse(double.weather(late)["fit"])                                 # the low is more than a quarter ago

    def test_what_the_prices_did(self):
        trade = dict(way="half", start=10000, fills=[FIRST])
        bar = lambda i, high, low, close: (DAYS[i], high, low, close)
        self.assertEqual(double.follow(trade, []), ("hold", DAYS[0], 0))
        self.assertEqual(double.follow(trade, [bar(0, 130, 20, 41)]), ("hold", DAYS[0], 1))         # the day's extremes may have come before the purchase
        self.assertEqual(double.follow(trade, [bar(0, 42, 27, 27.5)])[:2], ("stop", DAYS[0]))
        self.assertEqual(double.follow(trade, [bar(0, 42, 39, 41), bar(1, 49, 40, 47.9)]), ("hold", DAYS[1], 2))
        self.assertEqual(double.follow(trade, [bar(0, 42, 39, 41), bar(1, 49, 40, 48), bar(2, 49, 40, 41)]), ("add", DAYS[1], 3))      # it stays due
        self.assertEqual(double.follow(trade, [bar(0, 42, 39, 41), bar(1, 45, 28, 44)])[:2], ("stop", DAYS[1]))
        self.assertEqual(double.follow(trade, [bar(0, 42, 39, 41), bar(1, 121, 40, 44)])[:2], ("goal", DAYS[1]))
        self.assertEqual(double.follow(trade, [bar(0, 42, 39, 41), bar(1, 121, 27, 44)])[:2], ("check", DAYS[1]))
        both = dict(trade, fills=[FIRST, SECOND])
        self.assertEqual(double.follow(both, [bar(0, 42, 39, 41), bar(1, 49, 40, 48), bar(2, 90, 30, 50)]), ("hold", DAYS[2], 3))      # only from the last purchase on
        self.assertEqual(double.follow(both, [bar(2, 52, 48, 50), bar(3, 89, 48, 60)])[:2], ("goal", DAYS[3]))

    def test_half_a_year_is_enough(self):
        days, d = [], date(2026, 1, 5)
        while len(days) < double.SESSIONS+1:
            days.append(str(d))
            d = today.after(d)
        trade = dict(way="half", start=10000, fills=[dict(FIRST, day=days[0])])
        flat = [(d, 41, 39, 40) for d in days]
        self.assertEqual(double.follow(trade, flat[:double.SESSIONS-1])[0], "hold")
        self.assertEqual(double.follow(trade, flat[:double.SESSIONS]), ("time", days[-2], double.SESSIONS))


class ServiceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path, self.now = Path(folder.name)/"double.json", CLOSE[DAYS[0]]+1000
        self.closes = {"SOXL": dict(zip(DAYS, (41, 48.5, 50, 60, 95))), "SMH": dict(zip(DAYS, (450, 460, 470, 480, 500)))}
        patcher = patch.object(market, "fetch", self.fetch)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.calls = 0

    def fetch(self, name, interval, period=None, extended=False):
        self.calls += 1
        rows, d = [], date(2025, 6, 2)
        while str(d) <= DAYS[-1]:
            stamp, close = market.session(d)
            price = self.closes[name].get(str(d), 40 if name == "SOXL" else 700 if str(d) < "2026-11-20" else 440+20*(d.day % 2))
            if stamp < self.now:
                rows.append((stamp, price, price*1.01, price*.99, price if self.now >= close+3600 else None, 1))      # the last bar of the evening is empty
                last, end = price, close
            d = today.after(d)
        meta = dict(regularMarketTime=min(self.now, end), regularMarketPrice=last, regularMarketDayHigh=last*1.01, regularMarketDayLow=last*.99)
        return dict(meta=meta, timestamp=[r[0] for r in rows], indicators=dict(quote=[{k: [r[i] for r in rows] for i, k in enumerate(("open", "high", "low", "close", "volume"), 1)}]))

    def at(self, bold, now):
        self.now = now
        bold.step(now)
        return bold.view(now)

    def test_from_the_first_purchase_to_the_sale(self):
        bold = double.Double(self.path)
        self.assertIsNone(bold.view(self.now)["weather"])
        view = self.at(bold, CLOSE[DAYS[0]]+1000)
        self.assertEqual((view["day"], view["close"], view["trade"], view["weather"]["fit"], bold.running), (DAYS[0], 41, None, True, False))
        self.calls = 0
        self.at(bold, CLOSE[DAYS[0]]+2000)
        self.assertEqual(self.calls, 0)                                         # once after every close is enough

        now = OPEN[DAYS[1]]+600
        bold.update(dict(do="begin", revision=0, way="half", start=10000, price=40, shares=125), now)
        view = self.at(bold, now)
        self.assertEqual((view["trade"]["fills"], view["trade"]["state"], view["trade"]["last"] > "2027-06-01"), ([dict(day=DAYS[1], price=40, shares=125)], "hold", True))
        self.assertTrue(bold.running)
        view = self.at(bold, CLOSE[DAYS[1]]+1000)
        self.assertEqual((view["trade"]["state"], view["trade"]["due"], view["trade"]["add"]), ("add", DAYS[2], 48))
        self.assertAlmostEqual(view["trade"]["value"], 5000+125*48.5)
        self.assertAlmostEqual(view["trade"]["change"], .1062, 4)

        now = OPEN[DAYS[2]]+60
        bold.update(dict(do="add", revision=1, price=49, shares=102), now)
        bold = double.Double(self.path)                                         # a restart in between changes nothing
        view = self.at(bold, CLOSE[DAYS[3]]+1000)
        self.assertEqual((view["trade"]["state"], view["trade"]["add"], view["trade"]["lasted"]), ("hold", None, 3))
        view = self.at(bold, CLOSE[DAYS[4]]+1000)
        self.assertEqual((view["trade"]["state"], view["trade"]["since"]), ("goal", DAYS[4]))
        with self.assertRaises(plan.Conflict):
            bold.update(dict(do="end", revision=1, price=88.1), self.now)
        bold.update(dict(do="end", revision=2, price=88.1), self.now)
        view = bold.view(self.now)
        self.assertEqual((view["trade"], view["past"][0]["ended"], bold.running), (None, DAYS[4], False))
        self.assertAlmostEqual(view["past"][0]["change"], (10000-125*40-102*49+227*88.1)/10000-1, 4)
        json.dumps(view, allow_nan=False)

    def test_two_losses_in_a_row_are_enough(self):
        bold = double.Double(self.path)
        for i in range(2):
            self.assertFalse(bold.view(self.now)["stopped"])
            bold.update(dict(do="begin", revision=2*i, way="full", start=10000, price=40, shares=250, day=DAYS[0]), self.now)
            bold.update(dict(do="end", revision=2*i+1, price=28), self.now)
        self.assertTrue(bold.view(self.now)["stopped"])
        self.assertEqual([p["change"] for p in bold.view(self.now)["past"]], [-.3, -.3])

    def test_a_mistake_can_be_undone(self):
        bold = double.Double(self.path)
        bold.update(dict(do="begin", revision=0, start=10000, price=40, shares=125, day=DAYS[0]), self.now)
        bold.update(dict(do="add", revision=1, price=48, shares=100, day=DAYS[0]), self.now)
        bold.update(dict(do="undo", revision=2), self.now)
        self.assertEqual(len(bold.data["trade"]["fills"]), 1)
        bold.update(dict(do="undo", revision=3), self.now)
        self.assertEqual((bold.data["trade"], bold.data["past"]), (None, []))

    def test_what_is_refused(self):
        bold = double.Double(self.path)
        good = dict(do="begin", revision=0, start=10000, price=40, shares=125, day=DAYS[0])
        for bad in (dict(shares=12), dict(shares=250), dict(price=0), dict(price=None), dict(start="x"), dict(day="2026-12-31"), dict(day="nonsense"), dict(way="both"), dict(do="add"), dict(do="end"), dict(do="undo"), dict(shares=True)):
            with self.assertRaises(ValueError, msg=str(bad)):
                bold.update({**good, **bad}, self.now)
        with self.assertRaises(ValueError):
            bold.update([], self.now)
        self.assertFalse(self.path.exists())
        bold.update(good, self.now)
        with self.assertRaises(ValueError):
            bold.update(dict(do="add", revision=1, price=48, shares=400, day=DAYS[0]), self.now)        # that would need a loan
        with self.assertRaises(ValueError):
            bold.update(dict(do="add", revision=1, price=48, shares=100, day="2026-12-14"), self.now)

    def test_another_share_count_is_noticed(self):
        bold = double.Double(self.path)
        bold.update(dict(do="begin", revision=0, start=10000, price=4, shares=1250, day=DAYS[0]), self.now)
        self.assertEqual(self.at(bold, self.now)["trade"]["state"], "split")

    def test_a_damaged_file_is_kept(self):
        self.path.write_text('{"revision": 1, "trade": {"way": "half"}, "past": []}', encoding="utf-8")
        with self.assertLogs(level="ERROR"):
            bold = double.Double(self.path)
        self.assertIn("不再保存", bold.view(self.now)["warning"])
        with self.assertRaises(ValueError):
            bold.update(dict(do="begin", revision=0, start=10000, price=40, shares=125, day=DAYS[0]), self.now)
        self.assertIn('"revision": 1', self.path.read_text(encoding="utf-8"))

    def test_the_other_rules_wait(self):
        empty = plan.Plan(self.path.with_name("plan.json"))
        bold = double.Double(self.path)
        fake = types.SimpleNamespace(screen=types.SimpleNamespace(bounce=None), plan=empty, double=bold)
        self.assertEqual(server.occupied(fake, DAYS[0]), dict(funds=[], round=False, double=False))
        bold.update(dict(do="begin", revision=0, start=10000, price=40, shares=125, day=DAYS[0]), self.now)
        self.assertEqual(server.occupied(fake, DAYS[0]), dict(funds=[], round=True, double=True))


    def test_changes_come_only_from_the_page(self):
        with server.ThreadingHTTPServer((server.HOST, 0), server.Handler) as httpd:
            httpd.double = double.Double(self.path)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()

            def send(payload, **headers):
                link = http.client.HTTPConnection(server.HOST, httpd.server_port, timeout=3)
                link.request("POST", "/api/double", json.dumps(payload), headers)
                answer = link.getresponse()
                result = answer.status, json.loads(answer.read())
                link.close()
                return result
            good = dict(do="begin", revision=0, start=10000, price=40, shares=125, day=DAYS[0])
            self.assertEqual(send(good)[0], 403)
            self.assertEqual(send(good, **{"X-Kantu": "watch", "Origin": "http://elsewhere.example"})[0], 403)
            self.assertFalse(httpd.double.running)
            self.assertEqual(send(good, **{"X-Kantu": "watch"}), (200, dict(ok=True)))
            self.assertTrue(httpd.double.running)
            self.assertEqual(send(good, **{"X-Kantu": "watch"})[0], 409)                    # another window was faster
            status, answer = send(dict(good, revision=1), **{"X-Kantu": "watch"})
            self.assertEqual((status, bool(answer["error"])), (400, True))
            link = http.client.HTTPConnection(server.HOST, httpd.server_port, timeout=3)
            link.request("GET", "/double.js")
            self.assertEqual(link.getresponse().status, 200)
            link.close()
            httpd.shutdown()


class StudyTests(unittest.TestCase):
    def market(self, path):
        """300 quiet sessions, then the given (open, high, low, close) of the 3x fund itself."""
        m = types.SimpleNamespace(bars=[(100.,)*4]*300+[tuple(map(float, p)) for p in path]+[(100.,)*4]*double.SESSIONS)
        return m

    def test_trades_worked_out_by_hand(self):
        with patch.object(study, "FEE", 0), patch.object(study, "SLIP", 0):
            up = self.market([(100, 105, 99, 104), (104, 125, 103, 122), (125, 130, 120, 128), (140, 300, 139, 280)])
            doubled, change, lasted = study.play(up, 299)
            self.assertEqual((doubled, lasted), (True, 4))                      # half at 100, the rest at 125 after a close 11% up
            self.assertAlmostEqual(change, 1)
            down = self.market([(100, 105, 99, 104), (80, 81, 60, 65)])
            self.assertEqual(study.play(down, 299)[0], False)
            self.assertAlmostEqual(study.play(down, 299)[1], -.15)              # 30% under the purchase, with half of the account
            gap = self.market([(100, 105, 99, 104), (50, 52, 45, 50)])
            self.assertAlmostEqual(study.play(gap, 299)[1], -.25)               # opened under the stop
            self.assertAlmostEqual(study.play(down, 299, "full")[1], -.3)
            quiet = self.market([(100, 101, 99, 100)])
            self.assertEqual(study.play(quiet, 299), (False, 0, double.SESSIONS))
        self.assertIsNone(study.play(quiet, 305))                               # not over before the data end

    def test_the_same_kind_of_time_as_on_the_page(self):
        rows, price, d = [], 100., date(2024, 1, 2)
        for i in range(420):
            price *= .7 if i == 380 else 1.05 if i > 380 and i % 2 else .96 if i > 380 else 1.
            rows.append((str(d), price, price*1.01, price*.99, price, 1.))
            d = today.after(d)
        m = study.Market(rows, {rows[0][0]: (3., 3.)})
        for i in (379, 385, 402, 419):
            seen = double.weather([r[4] for r in rows[:i+1]])
            self.assertEqual((round(m.fall[i], 4), round(m.move[i], 4), m.fits(i)), (seen["fall"], seen["move"], seen["fit"]))
        self.assertTrue(m.fits(419))
        self.assertAlmostEqual(m.bars[381][3]/m.bars[380][3], 1+3*.05-(.0095+2*.034)/252, 6)


if __name__ == "__main__":
    unittest.main()
