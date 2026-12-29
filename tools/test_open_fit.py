"""No external feeds. Test timing, walk-forward validation and the read-only panel."""
from datetime import date, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import bounce_study
import breakout
import entry_timing
import execution_study
import market
import nq_nights
import open_fit
import open_panel
import open_study
import today
import watch_bars


def training(n=10):
    return [("2019-01-01", "2019-01-02", [i/100, 1, 0, 0, .1, 0, i/1000, .1], i/20) for i in range(n)]


class TimingTests(unittest.TestCase):
    def test_wait_and_limit_do_not_use_unfinished_low(self):
        bars = {m: (m, 20.1, 21, 20, 20.1, 2) for m in range(9)}
        bars[6] = (6, 19, 21, 18, 20, 2)
        first = entry_timing.decision(bars, 0, 20, 4, 120)
        self.assertEqual(first["wait5"]["state"], "pending")
        start = entry_timing.decision(bars, 0, 20, 6, 120)
        self.assertEqual(start["wait5"]["price"], 20.1)
        self.assertEqual(start["retest"]["state"], "working")
        filled = entry_timing.decision(bars, 0, 20, 7, 120)
        self.assertEqual(filled["retest"]["price"], 19)
        self.assertEqual(filled["retest"]["time"], 6)

    def test_no_trade_at_1130_and_no_invented_1m_prices(self):
        result = entry_timing.decision({}, 115, 11, 120, 120, 5)
        self.assertEqual(set(result), {"wait5", "retest"})
        self.assertEqual({a["state"] for a in result.values()}, {"expired"})
        result = entry_timing.decision({}, 10, 11, 120, 120, 1)
        self.assertEqual({a["state"] for a in result.values()}, {"missing"})

    def test_comparison_uses_common_observations_and_zero_on_expiry(self):
        missed = entry_timing.decision({}, 119, 12, 120, 120)
        gap = entry_timing.decision({}, 0, 12, 120, 120)
        rows = [("2026-01-02", .25, 11, {"early": (10, missed)}),
                ("2026-01-05", .25, 11, {"early": (10, gap)}),
                ("2026-01-06", .25, 11, {})]
        r = execution_study.compare(rows, "early", 1, .001)
        self.assertEqual(r["excluded"], 1)
        self.assertEqual(r["rules"]["trigger"]["days"], 2)
        self.assertEqual(r["rules"]["trigger"]["accountMean"], 1.2375)
        self.assertEqual(r["rules"]["retest"]["accountMean"], 0)

    def test_volatility_budget(self):
        self.assertIsNone(entry_timing.exposure([1]*20))
        self.assertEqual(entry_timing.exposure([10]*21), .25)
        self.assertLess(entry_timing.exposure([10, 12]*11), .1)

    def test_live_freezes_fills_and_settles_at_next_open(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = breakout.Breakout(Path(folder)/"test.json")
            item = dict(fund="SOXL", day="2026-12-24", step=.5, close=10, seen=1)
            start = market.session(date(2026, 12, 24))[0]
            bars = [(start+i*60, 10+i/10, 12, 9, 10, 10) for i in range(120)]
            engine.watch_window(item, start, start+600, bars)
            self.assertEqual(item["timing"]["wait2"]["price"], 10.2)
            self.assertEqual(item["timing"]["retest"]["price"], 10.5)
            engine.watch_window(item, start, start+8000, bars[:2]+bars[3:])
            self.assertEqual(item["timing"]["wait2"]["price"], 10.2)
            engine.save(item)
            sale = market.session(date(2026, 12, 28))[0]
            with patch.object(market, "fetch", return_value={}), patch.object(market, "candles", return_value=[(sale, 11, 12, 10, 11, 1)]):
                engine.follow("SOXL", sale+120)
            saved = engine.items["SOXL"][item["day"]]
            self.assertAlmostEqual(saved["timing"]["wait2"]["net"], 11/10.2-1-breakout.cost("SOXL"), places=6)

    def test_off_grid_marker_cannot_trigger(self):
        with tempfile.TemporaryDirectory() as folder:
            engine = breakout.Breakout(Path(folder)/"test.json")
            item = dict(fund="SOXL", day="2026-12-24", step=1, close=10)
            engine.watch_window(item, 100, 220, [(100,10,10,9,10,1),(137,12,13,12,12,1)])
            self.assertNotIn("hit", item)


class NightTests(unittest.TestCase):
    def test_sunday_dst_and_winter(self):
        for day, hour in ((date(2026, 3, 9), 0), (date(2026, 11, 2), 1)):
            start, end = nq_nights.window(day)
            self.assertEqual(start % 86400, hour*3600)
            self.assertEqual(end-start, 18000)
            rows = [(start, 50, 51, 4), (end-300, 51, 55, 9), (end, 55, 66, 2)]
            self.assertFalse(nq_nights.extract(rows, 300, end-1, "test"))
            self.assertEqual(nq_nights.extract(rows, 300, end, "test"), {str(day): [50,55,"test"]})
            self.assertFalse(nq_nights.extract(rows[1:], 300, end, "test"))
            self.assertFalse(nq_nights.extract([*rows, rows[1]], 300, end, "test"))

    def test_zero_volume_or_gap_rejected(self):
        start, end = nq_nights.window(date(2026, 12, 29))
        for row in ((end-60, 12, 13, 0), (end-120, 12, 13, 5), (end-60, 12, None, 5)):
            self.assertFalse(nq_nights.extract([(start,11,10,2), row], 60, end, "test"))

    def test_sessions_do_not_reuse_previous_night(self):
        start = market.session(date(2026,12,29))[0]
        p = open_panel.Panel(Path("."))
        p.data = dict(day="2026-12-28", at=start-50)
        self.assertIsNone(p.view(market.market_clock(start-10), start-10))
        p.data["day"] = "2026-12-29"
        self.assertIsNotNone(p.view(market.market_clock(start), start))
        self.assertIsNone(p.view(market.market_clock(start+140), start+140))


class FitTests(unittest.TestCase):
    def test_features_have_fixed_cutoffs(self):
        rows = [(i, i+1) for i in range(1, 201)]
        self.assertIsNone(open_fit.features(rows[1:]))
        x = open_fit.features(rows)
        self.assertAlmostEqual(x[2], 200/195-1)
        self.assertAlmostEqual(x[3], 200/180-1)
        m = open_fit.train(training())
        self.assertEqual(set(open_fit.predict(m,x)), {"past"})
        before = open_fit.predict(m,open_fit.features(rows, [100,102]))
        both = open_fit.predict(m,open_fit.features(rows, [100,102], 300))
        self.assertEqual(set(before), {"past","night"})
        self.assertEqual(before["night"], both["night"])
        self.assertNotIn("night", open_fit.predict(m,open_fit.features(rows, opening=201)))

    def test_purge_overlapping_year_end_labels_and_use_train_only_scaling(self):
        samples = training()
        test = ("2020-01-02", "2020-04-01", [0]*8, .1)
        future = ("2019-12-01", "2020-01-02", [100]*8, 25)
        with patch.object(open_fit,"MINIMUM",5):
            scores, folds = open_fit.walk(samples+[future,test], test[0])
            self.assertEqual(folds["2020"]["n"], len(samples))
            expected = open_fit.predict(open_fit.train(samples),test[2])
            self.assertEqual(scores[test[0]]["both"], expected["both"])
            self.assertLess(folds["2020"]["through"],test[0])

    def test_unresolved_labels_and_nonoverlapping_count(self):
        rows = training()+[("2020-01-02","2020-04-02",[0]*8,.1),
                           ("2020-02-03","2020-05-04",[0]*8,.2),
                           ("2020-05-07",None,[0]*8,None)]
        with patch.object(open_fit,"MINIMUM",5):
            result = open_fit.metrics(open_fit.walk(rows,"2020-05-07")[0])
        self.assertEqual(result["n"],2)
        self.assertEqual(result["nonOverlapping"],1)

    def test_morning_label_excludes_first_half_hour(self):
        rows = [("d","end",[1]*8,.21)]
        first, = open_study.morning_rows(rows,{"d": (100,115)}, {"d": 110})
        self.assertAlmostEqual(first[2][-1],.1)
        self.assertAlmostEqual(first[3],.1)
        self.assertFalse(list(open_study.morning_rows(rows,{},{})))

    def test_portfolio_gate_and_entry_budget_preserve_existing_trades(self):
        days = ["2026-12-21","2026-12-22","2026-12-23"]
        plain = {d: (1,1) for d in days}
        fund = dict(plain)
        fund[days[2]] = (1,2)
        pair = {"SOXL": (plain,fund)}
        opts = dict(first=days[0], fee=0, follow=lambda _: [("buy",0), ("hold",1), ("sell",2)])
        self.assertEqual(bounce_study.account(pair, **opts)[-1][1],1.5)
        reduced = bounce_study.account(pair, entry_scale={days[1]:.5,days[2]:0}, **opts)
        self.assertEqual(reduced[-1][1],1.25)
        gated = bounce_study.account(pair, idle=fund, trend=False, share=0, idle_gate={days[2]:False}, **opts)
        self.assertEqual(gated[-1][1],1.)
        with self.assertRaises(ValueError):
            bounce_study.account(pair,entry_scale={days[1]:1.1},**opts)

    def test_live_no_open_before_session_no_10am_value_early(self):
        d = "2026-12-29"
        stamp = market.session(date.fromisoformat(d))[0]
        days = []
        cursor = date(2026,12,28)
        while len(days)<200:
            if not today.shut(cursor):
                days.append(str(cursor))
            cursor -= timedelta(days=1)
        nights = {d:[100,110,"NQ"]}
        with tempfile.TemporaryDirectory() as folder:
            archive = watch_bars.Archive(Path(folder)/"bars.sqlite3")
            def bar(day, frame, end, close, phase="regular", recorded=None):
                return watch_bars.candle("SOXL",frame,phase,day,end,(0,100,110,90,close,1),"test","feed",recorded or end)
            archive.save([bar(day,"1d",market.session(date.fromisoformat(day))[1],101) for day in days])
            archive.save([bar(d,"5m",stamp+1800,104),bar(d,"1m",stamp-30600,102,"night",stamp-30598)])
            models = dict(SOXLnext=open_fit.train(training()),
                          SOXLhalf=open_fit.train([(a,b,x+[0],y) for a,b,x,y in training()]))
            row = dict(day=d, asOf=stamp, daily=[[d,100]], minutes=[[stamp,100]])
            with archive.db() as conn:
                def view(now):
                    return open_panel.describe(conn,"SOXL",d,now,row,nights,models)
                night = view(stamp-1)
                self.assertTrue(night["complete"])
                self.assertIsNone(night["rows"][0]["opening"])
                self.assertIsNone(night["rows"][0]["overnight"])
                self.assertEqual(set(night["forecast"]["SOXLnext"]),{"past","night"})
                self.assertEqual(set(view(stamp-30601)["forecast"]["SOXLnext"]),{"past"})
                self.assertNotIn("SOXLhalf",view(stamp+1799)["forecast"])
                self.assertIn("half",view(stamp+1800)["forecast"]["SOXLhalf"])
                self.assertEqual(view(stamp+1800)["rows"][0]["half"],4)
                conn.execute("DELETE FROM bars WHERE day=?", (days[7],))
                self.assertFalse(view(stamp+1800)["forecast"])


if __name__ == "__main__":
    unittest.main()
