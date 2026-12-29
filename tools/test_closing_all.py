"""Offline checks for closing_all and the optional DuckDB data preparation."""
from dataclasses import replace
from datetime import date, timedelta
from importlib.util import find_spec
import unittest

import closing_all as study
import closing_inputs as inputs


def tape():
    return study.Tape(12,14,10,11,13,20,21,22,22,23,24,"vwap")


def daily():
    d = date(2026,10,1)
    days = [str(d+timedelta(days=i)) for i in range(12)]
    prices = {s:{k:[k,21,22,21,22] for k in days} for s in ("QQQ","SOXL","SOXS")}
    return days,study.Calendar(prices,{})


class WideStudy(unittest.TestCase):
    def test_color_and_confirmation_use_only_the_signal(self):
        b = tape()
        self.assertTrue(b.aligned)
        self.assertTrue(replace(b,entry=1,last=2,leave=1).aligned)
        self.assertFalse(replace(b,vwap=None).aligned)
        self.assertFalse(replace(b,opening=15).aligned)
        self.assertFalse(replace(b,bar_close=12).aligned)
        self.assertTrue(replace(b,bar_close=10).aligned)
        self.assertIsNone(replace(b,bar_open=None).color)

    def test_same_slot_volume_needs_ten_prior_days(self):
        days, cal = daily()
        series = {d:tape() for d in days}
        series[days[-1]] = replace(tape(),volume=15)
        self.assertTrue(cal.high(series,days[-1]))
        self.assertFalse(cal.high(series,days[-2]))
        del series[days[-4]]
        self.assertIsNone(cal.high(series,days[-1]))

    def test_actual_inverse_is_required_and_sold_at_its_own_price(self):
        days,cal = daily()
        signal = {days[0]:tape(), days[1]:replace(tape(),bar_close=10)}
        funds = {"SOXL":signal,"SOXS":{days[1]:replace(tape(),entry=30,leave=25)}}
        rows = study.trade_rows(funds,1,"SOXL","SOXL","SOXS",cal)
        self.assertEqual(rows["pair","close","all"],[(days[1],-1,[(30,25)])])
        self.assertEqual(len(rows["selected","close","all"]),2)
        self.assertEqual(rows["green-long","close","all"],[(days[0],1,[(20,22)])])
        self.assertEqual(rows["red-long","close","all"],[(days[1],-1,[(20,22)])])
        self.assertEqual(rows["opposite","close","all"],[(days[1],-1,[(20,22)])])

    def test_no_next_open_and_same_day_latency_comparison(self):
        days,cal = daily()
        up = {days[0]:tape(),days[1]:replace(tape(),at_1535=None),days[-1]:tape()}
        rows = study.trade_rows({"SOXL":up,"SOXS":up},1,"SOXL","SOXL","SOXS",cal)
        self.assertEqual(len(rows["green-long","next","all"]),2)
        self.assertEqual(rows["green-long","1535-next","recent"],[(days[0],1,[(23,21)])])
        self.assertEqual(rows["green-long","1531-matched","recent"],[(days[0],1,[(20,21)])])
        self.assertEqual(len(rows["pair","close","all"]),3)

    def test_correlated_names_are_one_date_in_the_mean(self):
        stats = study.Direction()
        stats.add("A","2025-02-03",.02)
        stats.add("B","2025-02-03",.02)
        stats.add("A","2025-02-04",-.02)
        r = stats.result()
        self.assertEqual((r["days"],r["trades"],r["symbols"]),(2,3,2))
        self.assertEqual((r["hit"],r["grossWin"],r["grossMean"]),(66.67,50,0))
        self.assertIsNone(r["mean95"])

    def test_merged_clock_has_no_duplicate_or_mixed_session(self):
        old, new = "2026-03-31", study.RECENT
        minute = {"QQQ":{old:tape(), new:tape()}, "TQQQ":{new:tape()}}
        five = {"QQQ":{new:replace(tape(),entry=90)}}
        combined = study.common_clock(minute,five)
        self.assertEqual(list(combined["QQQ"]),[old,new])
        self.assertEqual(combined["QQQ"][old].entry,23)
        self.assertEqual(combined["QQQ"][old].leave,24)
        self.assertEqual(combined["QQQ"][new].entry,90)
        self.assertNotIn(new,combined["TQQQ"])


@unittest.skipUnless(find_spec("duckdb"),"data preparation uses optional DuckDB")
class Preparation(unittest.TestCase):
    def setUp(self):
        self.db = inputs.vwap_data.connection()
        self.addCleanup(self.db.close)
        self.query = """SELECT 'test' AS source,1 step,'XYZ' k,DATE '2026-10-01' d,
            i m,100+i o,102+i h,100+i l,101+i c,10 v FROM range(390) r(i)"""

    def test_bar_grid_excludes_future_prices_from_color_and_vwap(self):
        row = inputs.summarize(self.db,self.query,[])[0]
        self.assertEqual(row[3:7],(455,460,50,100))
        self.assertAlmostEqual(row[7],280.5)
        self.assertEqual(row[8:14],(461,462,489,490,465,485))
        changed = inputs.summarize(self.db,self.query+" WHERE i<360",[])[0]
        self.assertEqual(row[:8],changed[:8])
        self.assertIsNone(changed[8])

    def test_duplicate_or_missing_minutes_do_not_create_signal(self):
        for sql in (self.query+" WHERE i<>357",self.query+" UNION ALL "+self.query+" WHERE i=357"):
            row = inputs.summarize(self.db,sql,[])[0]
            self.assertIsNone(row[3])
            self.assertIsNone(row[7])

    def test_five_minute_and_hourly_prices_are_distinct(self):
        five = self.query.replace("1 step","5 step")
        row = inputs.summarize(self.db,five,[])[0]
        self.assertEqual(row[3:6],(455,456,10))
        self.assertEqual(row[8:11],(465,470,485))
        hour = self.query.replace("1 step","60 step")
        row = inputs.summarize(self.db,hour,[])[0]
        self.assertEqual(row[3:6],(400,401,10))
        self.assertEqual((row[8],row[10]),(460,461))


if __name__=="__main__":
    unittest.main()
