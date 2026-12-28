"""Exercise scan, chart and signal history using only local synthetic bars."""
from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import journal
import market
import overnight
import screener
import setups
import today
from test_live import daily_bars


DAY = "2026-12-24"
OPEN, CLOSE = market.session(date.fromisoformat(DAY))


def window(start=OPEN, width=1, reverse=False):
    bars = [[start+i*60, 100, 101, 99, 100, 100] for i in range(30)]
    bars[-width-1][1:] = [100, 101, 98, 99, 100]
    for b in bars[-width:]:
        b[1:] = [99, 103, 98, 102, 200]
    if reverse:
        bars = [[t, 200-o, 200-l, 200-h, 200-c, v] for t, o, h, l, c, v in bars]
    return bars


class AnalysisTests(unittest.TestCase):
    def test_aligned_closed_candles_in_both_directions(self):
        for width in (1, 5):
            for reverse, side in ((False, "long"), (True, "short")):
                bars = window(width=width, reverse=reverse)
                end = OPEN+1800
                key = str(width)
                self.assertFalse(setups.readings(bars, end-1)[key].get("side"))
                result = setups.readings(bars+[[end, 1, 2, 1, 1, 5000]], end+1)[key]
                self.assertEqual((result["side"], result["ratio"], result["end"]), (side, 2, end))
                self.assertEqual(result["stop"], 102 if reverse else 98)
                self.assertEqual(result["low"]["path"][-1][0], end-60)
                self.assertTrue(any(r["width"] == width for r in setups.events(bars, OPEN, end)))
                self.assertFalse(list(setups.events(bars, end, end+120)))

    def test_latest_tied_anchor_and_volume_weight(self):
        bars = [[0, 9, 10, 7, 10, 1], [60, 9, 10, 7, 10, 1], [120, 12, 13, 11, 12, 3]]
        line = setups.anchored(bars, 3)
        self.assertEqual(line["start"], 60)
        self.assertAlmostEqual(line["value"], 11.25)

    def test_missing_data_and_small_volume_do_not_confirm(self):
        bars = window()
        bars[-1][5] = 149
        result = setups.readings(bars, OPEN+1800)["1"]
        self.assertEqual(result["turn"], "long")
        self.assertIsNone(result["side"])
        bars[1][5] = 0
        self.assertEqual(setups.readings(bars, OPEN+1800)["1"]["reason"], "volume")
        bars[1][0] -= 60
        self.assertEqual(setups.readings(bars, OPEN+1800)["1"]["reason"], "gap")

    def test_a_minute_lost_by_the_source_is_estimated(self):
        bars = window()
        whole = setups.readings(bars, OPEN+1800)["1"]
        for damage in ("volume", "minute"):
            broken = [list(b) for b in bars]
            if damage == "volume":
                broken[12][5] = 0
            else:
                del broken[12]
                broken.insert(0, [OPEN-60, 100, 101, 99, 100, 100])        # the window still has thirty minutes
            result = setups.readings(broken, OPEN+1800)["1"]
            self.assertEqual((result["side"], result["ratio"]), (whole["side"], whole["ratio"]))
            self.assertTrue(any(s["width"] == 1 for s in setups.events(broken, OPEN, OPEN+1800)))
        # The newest minutes may still be filled, the opening has no equal and a second lost minute is a real gap.
        for i in (27, 28, 29, 0, 2):
            broken = [list(b) for b in bars]
            broken[i][5] = 0
            self.assertEqual(setups.readings(broken, OPEN+1800)["1"]["reason"], "volume")
        two = [b for i, b in enumerate(bars) if i not in (12, 13)]
        self.assertEqual(setups.readings([[OPEN-120+i*60, 100, 101, 99, 100, 100] for i in range(2)]+two, OPEN+1800)["1"]["reason"], "gap")
        silent = [[*b[:5], 0] for b in bars]
        self.assertEqual(setups.mend(silent), silent)

    def test_shared_daily_side_and_trend(self):
        bars = daily_bars()
        row = screener.summarize("XYZ", bars, CLOSE)
        self.assertEqual(row["side"], "long")
        self.assertEqual(row["signal"], "look")
        bars = [(str(i), p, p+5, p-5, p, 2_000_000)
                for i,p in enumerate([160-i*.75 for i in range(150)]+[40,41,42,43,44])]
        bars[-1] = ("154", 46, 54, 42, 44, 2_000_000)
        row = screener.summarize("XYZ", bars, CLOSE)
        self.assertEqual((row["side"],row["troughAge"]), ("short",4))
        self.assertTrue(row["bearTrend"])
        self.assertIsNone(row["signal"])

    def test_theme_benchmark_excludes_etfs_and_insufficient_groups(self):
        rows = [dict(symbol=n, change=v, five=v*2, turnoverRatio=1)
                for n,v in zip(["MU","SNDK","WDC","AAPL","SOXS"], [4,3,-1,-2,40])]
        group, = setups.ranking(rows)
        self.assertEqual((group["name"],group["relative"],group["weekly"],group["up"]), ("存储",1,2,2))
        self.assertEqual(group["members"], ["MU","SNDK","WDC"])
        self.assertEqual(setups.ranking(rows[:2]), [])

    def test_two_funds_do_not_qualify_original_breadth(self):
        bars = [(DAY, 90, 100, 80, 95, 500_000)]
        def read(name, clock):
            return dict(symbol=name, signal="look", asOf=CLOSE, price=95, gain=50, half=40, adr=5, change=1,
                        five=2, turnoverRatio=1, _recent={DAY: (bars[0][2], bars[0][3], True)})
        with tempfile.TemporaryDirectory() as folder, patch.object(today, "NAMES", ["AAA"]), \
                patch("time.time", return_value=CLOSE+6*3600):
            screen = screener.Screener(Path(folder)/"screen.json")
            screen.read = read
            with patch.object(screen, "dips", return_value=None):
                screen.batch()
            last = screen.latest
            self.assertEqual(len(last["funds"]), 2)
            self.assertEqual(last["strategy"]["plan"]["count"], 1)
            self.assertFalse(last["strategy"]["plan"]["candidates"])
            self.assertNotIn("_recent", last["funds"][0])
            self.assertEqual(last["strategy"]["strongest"], [dict(symbol="AAA", close=95, gain=40)])

    def test_sip_request_rejects_recent_or_oversized_intervals(self):
        with patch.object(overnight, "enabled", return_value=True):
            self.assertEqual(overnight.history("MU", OPEN, CLOSE, OPEN+600), [])
            with self.assertRaises(ValueError):
                overnight.history("MU", OPEN, OPEN+86400, OPEN+99999)


class JournalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)/"signals.sqlite3"
        self.book = journal.Journal(self.path)

    def test_trigger_bar_is_excluded_and_gap_loss_retained_after_recovery(self):
        bars = window()
        end = OPEN+1800
        self.book.minutes("A", DAY, "regular", bars, end, OPEN)
        event, = self.book.report(frame="1m")["rows"]
        self.assertIsNone(event["movement"])
        self.assertIsNone(event["stopAt"])
        bars.extend([[end+i*60, 102, 110, 101, 106, 100] for i in range(30)])
        bars[30] = [end, 96, 102, 94, 101, 100]
        for _ in range(2):
            self.book.minutes("A", DAY, "regular", bars, end+1800, end)
        saved = journal.Journal(self.path).report(frame="1m",outcome="stopped")
        item, = saved["rows"]
        self.assertEqual((item["stopPrice"],item["stopAt"], item["seen"]), (96, end+60, 30))
        self.assertAlmostEqual(item["best"],100*(110/102-1))
        self.assertAlmostEqual(item["worst"],100*(94/102-1))
        self.assertEqual(saved["stats"]["positive"], 1)
        self.assertEqual(self.book.report("replay")["stats"]["total"], 0)

    def test_short_price_path_uses_following_five_sessions_and_handles_gap(self):
        dates = [DAY, "2026-12-28","2026-12-29","2026-12-30","2026-12-31","2027-01-04"]
        bars = [(d, 100, 102, 96, 100, 1) for d in dates]
        bars[1] = (dates[1], 104, 106, 99, 103, 1)
        bars[-1] = (dates[-1], 101, 105, 93, 104, 1)
        self.book.days("B", bars, {DAY:"short"})
        self.book.days("B", bars, {DAY:"short"})
        event, = self.book.report(side="short",outcome="negative")["rows"]
        self.assertEqual((event["complete"],event["stopPrice"]), (1,104))
        self.assertAlmostEqual(event["movement"], -4)
        self.assertAlmostEqual(event["best"], 7)
        self.assertAlmostEqual(event["worst"], -6)

    def test_missing_minutes_remain_incomplete_until_same_source_fills_gap(self):
        bars = window()
        bars.extend([[OPEN+i*60,100,105,99,101,1] for i in range(30,60)])
        for values, source in ((bars[:31]+bars[32:],"Yahoo Finance"),(bars,"Alpaca SIP")):
            self.book.minutes("C",DAY,"regular",values,OPEN+3600,OPEN,"replay",source)
            self.assertEqual(self.book.report("replay","1m")["stats"]["done"],0)
        self.book.minutes("C",DAY,"regular",bars,OPEN+3600,OPEN,"replay")
        self.assertEqual(self.book.report("replay","1m")["stats"]["done"],1)
        with self.assertRaises(ValueError):
            self.book.report(outcome=";")

    def test_late_or_closed_data_cannot_seed_live_minute_history(self):
        bars = window()
        row = dict(day=DAY, asOf=OPEN+1800, symbol="NVDA", minutes=bars)
        for t in (OPEN+2000, CLOSE+3600):
            self.book.watch(row,t)
        self.assertFalse(self.book.report()["rows"])
        self.book.watch(row,OPEN+1801)
        self.assertEqual(len(self.book.report(frame="1m", phase="regular")["rows"]),1)

    def test_delayed_overnight_stays_in_replay(self):
        start = OPEN-48600
        bars = window(start)
        row = dict(day=DAY, asOf=start-1000, symbol="MU", minutes=[],
                   extra={"night":dict(day=DAY, source="Alpaca BOATS", asOf=bars[-1][0], minutes=bars)})
        self.book.watch(row, start+2800)
        self.assertFalse(self.book.report()["rows"])
        self.assertEqual(len(self.book.report("replay","1m",phase="night")["rows"]),1)


if __name__ == "__main__":
    unittest.main()
