"""The discovery layer never authorizes an order or fabricates a missed observation."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import market
import multiframe
import strength as s


DAY = "2026-12-29"
OPEN, CLOSE = market.session(date.fromisoformat(DAY))


def stock(symbol, closes, sector="医疗健康", turnover=100_000_000, lag=False, equity=True):
    days = s.days_before(DAY)
    row = s.changes(dict(zip(days, reversed(closes))), days)
    return dict(row, symbol=symbol, sector=sector, turnover=turnover, stock=equity, lag=lag)


def snapshot(day, slot, price, kind=None):
    prices = [250.86,234.82,price] if day==DAY else [250.86,price]
    rows = [stock("MRNA",prices, turnover=2_975_899_172)]
    ranking = s.rank(rows, [])
    return dict(ranking, rows=rows, day=day, slot=slot, updated=slot+20, started=slot,
                requested=1, missing=[], warnings=[], late=0, kind=kind or s.slots(day)[slot])


class Times(unittest.TestCase):
    def test_open_hourly_last_and_settle(self):
        times = s.slots(DAY)
        self.assertEqual(list(times),[OPEN+300,*range(OPEN+3600, CLOSE, 3600),CLOSE-600,CLOSE+900])
        self.assertEqual(s.schedule(OPEN+299)[0],"2026-12-28")
        self.assertEqual(s.schedule(OPEN+300),(DAY,OPEN+300,OPEN+3600))
        self.assertEqual(s.schedule(CLOSE-600),(DAY,CLOSE-600,CLOSE+900))
        self.assertEqual(s.schedule(CLOSE+899)[1],CLOSE-600)

    def test_half_day_holiday_weekend_and_dst(self):
        start, close = market.session(date(2026,12,24))
        self.assertEqual(len(s.slots("2026-12-24")),6)
        self.assertEqual(s.slots("2026-12-24")[close-600],"尾盘")
        self.assertEqual(s.slots("2026-12-25"),{})
        self.assertEqual(s.schedule(close+48*3600),("2026-12-24",close+900,market.session(date(2026,12,28))[0]+300))
        summer = min(s.slots("2026-07-14"))
        self.assertEqual(summer%86400,(13*60+35)*60)
        self.assertEqual((start+300)%86400,(14*60+35)*60)


class Selection(unittest.TestCase):
    def test_mrna_three_sessions_even_outside_watchlist(self):
        for prices, reason in (([250.86,234.82],"高额急跌"),([250.86,234.82,251],"跌后回升"),
                               ([250.86,234.82,251,261],"回升延续")):
            rows=[stock("MRNA",prices,turnover=2_975_899_172),
                  stock("A",[10,9],"科技"), stock("B",[12,11],"金融")]
            output=s.rank(rows,[])
            self.assertIn(dict(symbol="MRNA",reason=reason),output["picks"])
        self.assertEqual(multiframe.sector("MRNA"),"XBI")

    def test_missing_middle_day_and_minimum(self):
        self.assertTrue(stock("A",[100,98])["drop"])
        self.assertFalse(stock("A",[100,98.01])["drop"])
        self.assertTrue(stock("A",[100,99,98,97])["drop"])
        self.assertFalse(stock("A",[100,None,98,97])["drop"])
        days=s.days_before(DAY)
        self.assertIsNone(s.changes({days[0]:97,days[2]:100},days))

    def test_intraday_recovery_does_not_require_a_previous_red_day(self):
        rows=[dict(stock("A",[99,100,103]),low=98),dict(stock("B",[100,101]),low=98.01),
              dict(stock("C",[100,99]),low=97)]
        out=s.rank(rows,[])
        self.assertEqual(out["recovered"],["A"])
        self.assertEqual(rows[0]["dayLow"],-2)
        self.assertIn(dict(symbol="A",reason="盘中翻红"),out["picks"])

    def test_sector_median_subtracts_peers_and_excludes_stale_and_funds(self):
        rows=[stock(c,[100,x]) for c,x in zip("ABCDE",[98,100,101,104,105])]
        rows.extend([stock("OLD",[100,155],lag=True),stock("QQQ",[100,103],equity=False)])
        out=s.rank(rows,[])
        self.assertEqual(out["stockCount"],5)
        self.assertEqual(out["sectors"][0]["leader"],"E")
        self.assertEqual(out["sectors"][0]["selloff"],"A")
        self.assertEqual(rows[4]["edge"],4)
        self.assertEqual(rows[4]["vsQQQ"],2)
        self.assertEqual(out["leaders"],["E","D","C"])
        self.assertEqual(out["drops"],1)

    def test_deduplicate_and_keep_unpicked_issues_searchable(self):
        rows = [stock("A"+str(i),[100,96,110+i],str(i//4)) for i in range(20)]
        rows.append(stock("NEW",[100,155],"小样本",1))
        output=s.rank(rows,[])
        names = [p["symbol"] for p in output["picks"]]
        self.assertEqual(len(set(names)),6)
        self.assertNotIn("NEW",names)
        self.assertEqual(output["leaders"][0],"NEW")
        self.assertIsNone(rows[-1]["peer"])
        self.assertLessEqual(len(s.shortlist(dict(output,rows=rows))),s.CHECK)

    def test_stamp_validation_and_regular_quote_only(self):
        days=s.days_before(DAY)
        meta=dict(currency="USD", exchangeTimezoneName="America/New_York", symbol="MRNA", instrumentType="EQUITY",
                  regularMarketTime=OPEN+300, regularMarketPrice=251, postMarketPrice=399)
        daily=dict(meta=meta,timestamp=[OPEN-86400,OPEN],indicators=dict(quote=[dict(close=[234.82,None])]))
        def read(now):
            return s.quote(dict(symbol="MRNA",response=[daily]),days,now,{"MRNA":["Health Care",100]})
        self.assertEqual(read(OPEN+300)["price"],251)
        self.assertFalse(read(OPEN+420)["lag"])
        self.assertTrue(read(OPEN+421)["lag"])
        self.assertIsNone(read(OPEN+100))
        meta["regularMarketTime"]=OPEN-86400
        self.assertIsNone(read(OPEN+300))

    def test_previous_close_reclaim_delayed_then_cancelled(self):
        bars = {t:(235,236,228.25,234.82,10) for t in range(OPEN-86400,CLOSE-86400,300)}
        for k in range(12):
            bars[OPEN+k*300]=(235,235.2,234,234.7,100)
        bars[OPEN+3300]=(240,244,240,243.28,100)
        bars[OPEN+3600]=(243.28,245.29,243,244.56,100)
        def check(seconds):
            return s.inspect_bars(dict(close=234.82,priorDrop=True), bars, DAY, OPEN+seconds)
        self.assertEqual(check(3599)["state"],"reclaim")
        self.assertEqual(check(3600)["state"],"delay")
        self.assertEqual(check(3899)["plan"]["target"],244.69)
        after=check(3900)
        self.assertEqual(after["state"],"cancelled")
        self.assertNotIn("net",after)
        self.assertEqual(after["decision"],OPEN+3600)
        del bars[OPEN-86400]
        self.assertEqual(check(3900)["state"],"priorMissing")
        del bars[OPEN]
        self.assertEqual(check(3900)["state"],"missing")


class Archive(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.job=s.Scanner(self.root,Mock())
        self.watch=SimpleNamespace(lock=threading.RLock(),names=["MRNA"])

    def test_reboot_history_missing_open_and_carry(self):
        previous="2026-12-28"
        close=max(s.slots(previous))
        self.job.record(snapshot(previous,close,234.82))
        late=snapshot(DAY,OPEN+300,251,"补扫")
        late["updated"]=OPEN+1800
        self.job.record(late)
        restart=s.Scanner(self.root,Mock())
        now=restart.brief(OPEN+2000)
        self.assertEqual(now["missed"],[OPEN+300])
        self.assertEqual(now["carry"][0]["move"],6.89)
        self.assertEqual(now["rows"][0]["price"],251)
        self.assertEqual(restart.snapshot(OPEN+2000,close)["rows"][0]["price"],234.82)
        self.assertNotIn("rows",restart.snapshot(OPEN+2000,-1))
        self.assertTrue(restart.snapshot(OPEN+3600)["behind"])

    def test_scan_once_and_only_refresh_minutes_between_slots(self):
        with patch.object(s,"scan",return_value=snapshot(DAY,OPEN+300,251)) as scan, \
             patch.object(s,"examine",return_value=dict(slot=OPEN+300,examined=OPEN+350,review={},surgeLog=[])) as check:
            self.job.step(self.watch,OPEN+300)
            self.job.step(self.watch,OPEN+360)
            self.job.step(self.watch,OPEN+636)
            self.assertEqual(scan.call_count,1)
            self.assertEqual(check.call_count,2)
        self.assertEqual(len(self.job.log),1)

    def test_first_sighting_not_replaced_by_later_loser(self):
        one = snapshot(DAY,OPEN+300,251)
        two = snapshot(DAY,OPEN+3600,257)
        close = snapshot(DAY,CLOSE+900,230)
        self.job.record(one)
        self.job.record(two)
        self.job.record(close)
        summary = self.job.brief(CLOSE+950)
        self.assertEqual(len(summary["firstSeen"]),1)
        result = summary["firstSeen"][0]
        self.assertEqual((result["price"],result["move"],result["since"]),(251,-8.367,OPEN+320))
        close["rows"][0]["lag"] = True
        self.assertIsNone(s.first_seen(close,self.job.log)[0]["move"])

    def test_saved_minute_snapshot_does_not_leak_later_checks(self):
        record=snapshot(DAY,OPEN+300,251)
        record["checks"]=dict(slot=OPEN+300,examined=OPEN+350,review={})
        self.job.record(record)
        self.job.detail=dict(record["checks"],examined=OPEN+650)
        self.assertEqual(self.job.snapshot(OPEN+700)["examined"],OPEN+650)
        self.assertEqual(self.job.snapshot(OPEN+700,OPEN+300)["examined"],OPEN+350)

    def test_candle_change_volume_ratio_and_missing_quarter(self):
        bars = {OPEN+i*300:(100,103,99,101,100) for i in range(6)}
        bars[OPEN+1800]=(101,103,99,102,200)
        self.assertNotIn("quarter",s.inspect_bars(dict(priorDrop=False),bars,DAY,OPEN+300))
        r=s.inspect_bars(dict(priorDrop=False),bars,DAY,OPEN+2100)
        self.assertEqual((r["volume"],r["quarter"],r["quarterEnd"]),(2,1,OPEN+1800))

    def test_failed_quote_batch_never_publishes_fake_empty_board(self):
        original=snapshot(DAY,OPEN+300,251)
        self.job.record(original)
        with patch.object(s,"pool",return_value=({"A":["",0]},[])),patch.object(s,"batches",return_value=[]):
            with self.assertRaises(market.FeedError):
                self.job.step(self.watch,OPEN+3600)
        self.assertEqual(self.job.latest["slot"],OPEN+300)


if __name__=="__main__":
    unittest.main()
