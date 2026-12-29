"""The morning trend with made-up prices. No network, no waiting."""
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import confirm_study
import market
import today
import trend
import trend_study

DAY = "2026-12-22"
START, CLOSE = market.session(date.fromisoformat(DAY))


def earlier(n, day=DAY):
    """The last n whole sessions before the day, oldest first."""
    found, d = [], date.fromisoformat(day)
    while len(found) < n:
        d -= trend.date.resolution
        if not today.shut(d) and str(d) not in today.HALF:
            found.append(str(d))
    return found[::-1]


def minutes(day, path, volume=1000):
    """path: price by minute after the open, held until the next one. Every minute opens where the last one closed."""
    start, _ = market.session(date.fromisoformat(day))
    points, last, bars = sorted(path.items()), None, []
    for i in range(390):
        price = [p for m, p in points if m <= i][-1]
        o = price if last is None else last
        bars.append((start+60*i, o, max(o, price), min(o, price), price, volume))
        last = price
    return bars


# Fourteen days that open at 100 and stand at 100.5 or 99.5 from the first check on, so the usual move is half a per cent.
PAST = {d: minutes(d, {0: 100, 20: 100.5 if k % 2 else 99.5, 380: 100}) for k, d in enumerate(earlier(14))}
RISE = {0: 100, 50: 100.4, 70: 101, 200: 102}           # inside at 10:00 and 10:30, above the edge at 11:00


def answer(bars, now, before=100., width=60):
    """What the quote source would send at this moment."""
    seen = [b for b in bars if b[0] < now]
    if width == 300:
        seen = [(seen[i][0], seen[i][1], max(b[2] for b in seen[i:i+5]), min(b[3] for b in seen[i:i+5]), seen[min(i+4, len(seen)-1)][4], 5) for i in range(0, len(seen), 5)]
    return dict(meta=dict(regularMarketTime=min(now, bars[-1][0]+60), regularMarketPrice=seen[-1][4], previousClose=before), timestamp=[b[0] for b in seen],
                indicators=dict(quote=[{k: [b[i] for b in seen] for i, k in enumerate(("open", "high", "low", "close", "volume"), 1)}]))


class RuleTests(unittest.TestCase):
    def test_edges_need_the_average_price_as_well(self):
        lower, upper = trend.edges(100, 102, .01)
        self.assertAlmostEqual(lower, 99)
        self.assertAlmostEqual(upper, 103.02)
        self.assertEqual([trend.side(p, a, lower, upper) for p, a in ((103.1, 103), (103.1, 103.2), (103, 100), (98.9, 99), (98.9, 98.8), (100, 100))], [1, 0, 0, -1, 0, 0])

    def test_a_full_loss_costs_a_hundredth_and_never_more_than_half_is_used(self):
        self.assertAlmostEqual(trend.part(100, 96), .25)
        self.assertEqual((trend.part(100, 99), trend.part(100, 98.5), trend.part(100, 100)), (.5, .5, 0))
        self.assertAlmostEqual(trend.worth(101, 100, 1), 1.03)
        self.assertAlmostEqual(trend.worth(101, 100, -1), .97)

    def test_the_usual_move_needs_fourteen_whole_sessions(self):
        marks = [trend.marks([(START+300*i, 100, 101, 99, 100+k % 2, 5) for i in range(78)], START) for k in range(20)]
        self.assertAlmostEqual(trend.usual(marks)[0], .005)
        self.assertIsNone(trend.usual(marks[:13]))
        self.assertIsNone(trend.marks([(START, 100, 100, 100, 100, 1)], START))

    def test_only_closed_minutes_count(self):
        bars, moment = minutes(DAY, RISE), START+5400
        found = trend.judge(bars, START, moment, 100, 100, .005)
        self.assertEqual((found["side"], found["price"], found["upper"]), (1, 101, 100.5))
        self.assertIsNone(trend.judge(bars[:89], START, moment, 100, 100, .005))          # the last minute has not arrived
        self.assertEqual(trend.judge([*bars[:90], (moment, 101, 101, 50, 50, 9e9)], START, moment, 100, 100, .005), found)
        self.assertEqual(trend.judge(bars, START, START+3600, 100, 100, .005)["side"], 0)
        self.assertEqual(trend.judge(bars, START, moment, 100, 101, .005)["side"], 0)       # the last close was higher
        self.assertIsNone(trend.judge(bars[30:], START, moment, 100, 100, .005))

    def test_stop_order_gap_and_sale_at_the_close(self):
        signal = dict(time=START+1800, paid=100, stop=98)
        def result(path, through=CLOSE):
            return trend.outcome(minutes(DAY, path), signal, CLOSE, through)
        self.assertEqual((result({0: 100, 60: 97})["state"], result({0: 100, 60: 97})["price"]), ("stopped", 98))
        gap = minutes(DAY, {0: 100})
        gap[60] = (*gap[60][:1], 95, 95, 94, 94, 1)
        self.assertEqual(trend.outcome(gap, signal, CLOSE, CLOSE)["price"], 95)
        self.assertEqual(result({0: 97, 30: 100, 300: 103})["state"], "stopped")       # the minute of the order opens where the last one ended
        done = result({0: 100, 300: 103})
        self.assertEqual((done["state"], done["price"], done["at"]), ("closed", 103, CLOSE))
        self.assertAlmostEqual(done["net"], 103*(1-trend.FEE)/(100*(1+trend.FEE))-1, 5)
        self.assertIsNone(result({0: 100, 300: 103}, START+9000))
        self.assertIsNone(trend.outcome(minutes(DAY, {0: 100})[:300], signal, CLOSE, CLOSE))   # the end of the day is missing


class DayTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"trend.json"
        self.trend, self.now, self.calls = trend.Trend(self.path), 0, []
        self.today = dict(QQQ=minutes(DAY, RISE), TQQQ=minutes(DAY, {0: 50, 70: 51.5, 200: 53}), SQQQ=minutes(DAY, {0: 20}))
        patcher = patch.object(market, "fetch", self.fetch)
        patcher.start()
        self.addCleanup(patcher.stop)

    def fetch(self, name, interval, period=None, extended=False):
        self.calls.append((name, interval))
        if interval == "5m":
            return answer([b for d in sorted(PAST) for b in PAST[d]]+self.today[name], self.now, width=300)
        if period is None and self.now > CLOSE+18*3600:
            raise market.FeedError("no such session here")
        return answer(self.today[name], self.now, {"QQQ": 100., "TQQQ": 50., "SQQQ": 20.}[name])

    def go(self, now):
        self.now = now
        return self.trend.step(now)

    def test_a_day_from_the_first_check_to_the_close(self):
        self.assertGreater(self.go(START+60), 200)
        self.go(START+400)
        self.assertEqual(self.trend.days[DAY]["usual"], [.005]*5)
        view = self.trend.view(START+600)
        self.assertEqual((view["state"], view["next"], round(view["checks"][0]["lower"], 2)), ("watching", START+1800, 99.5))
        self.assertEqual((self.trend.view(START-60)["state"], trend.Trend(self.path.with_name("none")).view(START+600)["state"]), ("waiting", "loading"))
        wait = self.go(START+1803)
        self.assertEqual((self.trend.view(START+1803)["state"], wait), ("watching", 120))
        self.go(START+3603)
        view = self.trend.view(START+3700)
        self.assertEqual([c.get("side") for c in view["checks"]], [0, 0, None, None, None])
        self.assertEqual((view["next"], round(view["checks"][2]["upper"], 2)), (START+5400, 100.5))
        self.go(START+5403)
        view = self.trend.view(START+5500)
        signal = view["signal"]
        self.assertEqual((view["state"], signal["fund"], signal["time"], signal["paid"]), ("signal", "TQQQ", START+5400, 51.5))
        self.assertEqual((signal["stop"], signal["part"]), (50, round(.01/(1-50/51.5), 4)))         # back at the open the fund is back at its last close
        self.assertEqual(self.trend.view(START+5400+trend.LATE+1)["state"], "late")
        self.go(START+7300)
        self.assertEqual(len(self.trend.days[DAY]["checks"]), 3)                        # one trade a day, no further checks
        restarted = trend.Trend(self.path)
        self.assertEqual(restarted.view(START+5500)["signal"]["fund"], "TQQQ")
        self.go(CLOSE+90)
        view = self.trend.view(CLOSE-1)
        self.assertEqual((view["state"], view["signal"]["price"]), ("closed", 53))
        self.assertEqual((view["record"]["trades"], view["record"]["won"]), (1, 1))
        self.assertAlmostEqual(view["record"]["account"], signal["part"]*view["signal"]["net"], 5)
        self.assertEqual(self.trend.view(CLOSE+7200)["last"]["day"], DAY)

    def test_the_replay_gives_the_same_trade(self):
        index = {**PAST, DAY: self.today["QQQ"]}
        row, = trend_study.replay(index, {DAY: self.today["TQQQ"]}, {DAY: self.today["SQQQ"]})
        self.go(START+5403)
        self.go(CLOSE+90)
        signal = self.trend.days[DAY]["signal"]
        self.assertEqual((row["side"], row["check"], row["stopped"]), (1, 2, False))
        self.assertAlmostEqual(row["part"], signal["part"], 3)
        self.assertAlmostEqual(row["net"], signal["net"], 5)
        modelled, = trend_study.replay(index)
        self.assertAlmostEqual(modelled["net"], 1.06*(1-trend.FEE)/(1.03*(1+trend.FEE))-1)
        self.assertEqual(trend_study.replay(index, wait=5)[0]["check"], 2)
        self.assertEqual(trend_study.describe([row, dict(row, net=-.01)])["trades"], 2)

    def test_sleep_skips_late_checks_but_keeps_all_five_baselines(self):
        self.today["QQQ"] = minutes(DAY, {0: 100, 100: 101})
        self.go(START+5403)
        view = self.trend.view(START+5410)
        self.assertEqual([c["quiet"] for c in view["checks"]], [False]*3+[True]*2)
        self.assertEqual((view["state"], view["next"], view["quietExit"]), ("none", None, False))
        self.calls.clear()
        self.go(START+9003)
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.trend.days[DAY]["signal"])
        self.assertEqual(len(trend.Trend(self.path).days[DAY]["usual"]), 5)
        index = {**PAST, DAY: self.today["QQQ"]}
        self.assertEqual(trend_study.replay(index)[0]["check"], 3)
        self.assertEqual(trend_study.replay(index, checks=3), [])
        self.assertEqual(trend_study.replay(index, awake=True), [])
        self.assertEqual(trend_study.replay({**PAST, DAY: minutes(DAY, RISE)}, wait=30, awake=True), [])
        for options in (dict(wait=-1), dict(wait=240), dict(checks=0), dict(checks=6)):
            with self.assertRaises(ValueError):
                trend_study.replay(index, **options)

    def test_adelaide_winter_all_five_checks_but_exit_during_sleep(self):
        winter = "2026-07-14"
        opening, _ = market.session(date.fromisoformat(winter))
        view = self.trend.view(opening+60)
        self.assertTrue(view["quietExit"])
        self.assertFalse(any(c["quiet"] for c in view["checks"]))
        index = {**{d: minutes(d, {0: 100, 10: 100.5, 350: 100}) for d in earlier(14, winter)},
                 winter: minutes(winter, {0: 100, 140: 101})}
        single = trend_study.replay(index, awake=True)
        self.assertEqual(single[0]["check"], 4)
        self.assertIsNone(trend_study.describe(single)["t"])
        self.assertEqual(trend_study.quiet_exits(single), 1)
        self.assertEqual(trend_study.quiet_exits([dict(single[0], stopped=True), dict(single[0], day=DAY)]), 0)
        self.assertEqual(trend_study.replay(index, checks=3), [])

    def test_quote_must_reach_checkpoint_and_stay_fresh(self):
        self.go(START+400)
        moment = START+5400
        with patch.object(self.trend, "quote", return_value=({}, self.today["QQQ"], moment-1, 101)):
            self.assertEqual(self.go(START+1802), 120)
            self.assertEqual(self.go(moment+5), 8)
        self.go(moment+10)
        self.assertEqual(self.trend.view(moment+131)["state"], "stale")
        self.go(START+7200)  # 03:00 Adelaide, keep following a previous signal
        self.assertEqual(self.trend.view(START+7200)["state"], "late")
        self.assertEqual(self.trend.days[DAY]["signal"]["asOf"], START+7200)

    def test_falling_day_quiet_day_and_stop(self):
        self.today["QQQ"] = minutes(DAY, {0: 100, 20: 99, 150: 100.2})
        self.today["SQQQ"] = minutes(DAY, {0: 20, 20: 20.6, 150: 19.9})
        self.go(START+1803)
        self.assertEqual(self.trend.days[DAY]["signal"]["fund"], "SQQQ")
        self.go(START+9100)
        view = self.trend.view(START+9200)
        self.assertEqual((view["state"], view["signal"]["price"], view["signal"]["stop"]), ("stopped", 20, 20))
        self.trend.days = {}
        self.today["QQQ"] = minutes(DAY, {0: 100})
        self.go(START+9100)
        self.assertEqual(self.trend.view(START+9200)["state"], "none")

    def test_a_late_start_is_shown_but_not_counted(self):
        self.go(START+12000)
        view = self.trend.view(START+12000)
        self.assertEqual((view["state"], view["signal"]["time"]), ("late", START+5400))
        self.go(CLOSE+90)
        self.assertEqual(self.trend.view(CLOSE+100)["record"]["trades"], 0)

    def test_a_missing_minute_waits_and_then_gives_no_answer(self):
        self.go(START+400)
        whole = self.today["QQQ"]
        self.today["QQQ"] = whole[:25]
        self.assertEqual(self.go(START+1803), 8)
        self.assertEqual(self.trend.days[DAY]["checks"], [])
        self.go(START+2401)
        self.assertIsNone(self.trend.days[DAY]["checks"][0]["side"])
        self.today["QQQ"] = whole
        self.go(START+5403)
        self.assertEqual(self.trend.days[DAY]["signal"]["time"], START+5400)

    def test_a_lost_first_minute_costs_one_download_and_not_the_day(self):
        whole = self.today["QQQ"]
        self.today["QQQ"] = whole[1:]
        five = answer([b for d in sorted(PAST) for b in PAST[d]]+whole[5:], START+400, width=300)        # nothing of the opening at all
        with patch.object(market, "fetch", side_effect=lambda n, i, *a, **k: five if i == "5m" else answer(self.today[n], self.now)) as source:
            for now in (START+400, START+420):
                with self.assertRaises(market.FeedError):
                    self.go(now)
            self.assertEqual([c.args[1] for c in source.call_args_list], ["5m", "1m", "1m"])
            self.today["QQQ"] = whole
            self.go(START+440)
        self.assertEqual(self.trend.days[DAY]["opening"], 100)
        self.trend = trend.Trend(self.path.with_name("other"))
        self.today["QQQ"] = whole[1:]
        with patch.object(self, "fetch", self.fetch):
            patched = lambda n, i, p=None, extended=False: answer([b for d in sorted(PAST) for b in PAST[d]]+whole, self.now, width=300) if i == "5m" else self.fetch(n, i, p)
            with patch.object(market, "fetch", patched):
                self.go(START+5403)
        self.assertEqual((self.trend.days[DAY]["opening"], self.trend.days[DAY]["signal"]["time"]), (100, START+5400))

    def test_an_open_record_is_finished_the_next_day(self):
        for later in (10*3600, 20*3600):                    # before the next bell, and in the next session
            self.trend = trend.Trend(self.path.with_name(str(later)))
            self.go(START+5403)
            try:
                self.go(CLOSE+later)
            except market.FeedError:
                pass                                        # nothing is known about the new day here
            self.assertEqual(self.trend.days[DAY]["signal"]["state"], "closed")

    def test_a_record_without_an_end_is_not_asked_for_all_night(self):
        self.go(START+5403)
        self.today["TQQQ"] = self.today["TQQQ"][:200]
        self.assertEqual((self.go(CLOSE+90), self.go(CLOSE+3700)), (60, 1800))
        self.assertIsNone(self.trend.days[DAY]["signal"].get("state"))
        self.calls.clear()
        for later in (20*3600, 20*3600+60, 21*3600+60):
            with self.assertRaises(market.FeedError):
                self.go(CLOSE+later)
        self.assertEqual([n for n, _ in self.calls].count("TQQQ"), 2)

    def test_half_days_and_broken_records(self):
        half = market.session(date(2026, 12, 24))[0]
        self.assertEqual(self.go(half+1900), 600)
        self.assertEqual(self.trend.view(half+1900)["state"], "short")
        self.path.write_text("{")
        with self.assertLogs(level="ERROR"):
            broken = trend.Trend(self.path)
        self.trend = broken
        self.go(START+1803)
        self.assertEqual(self.path.read_text(), "{")
        self.assertTrue(broken.view(START+1803)["warning"])
        self.assertEqual(json.loads(json.dumps(broken.view(START+1803)))["state"], "watching")


if __name__ == "__main__":
    unittest.main()
