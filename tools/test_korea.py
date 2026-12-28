"""Offline checks for cross-market observations and the two ETF directions."""
from datetime import datetime
import unittest
from unittest.mock import patch

import korea
import korea_study
import setups


STAMP = "2026-12-28T09:38:30+09:00"
NOW = int(datetime.fromisoformat(STAMP).timestamp())


def item(code, delta):
    return dict(itemCode=code, stockExchangeType=dict(code="KS",zoneId="Asia/Seoul"),
                localTradedAt=STAMP, marketStatus="OPEN", openPrice="980",
                lowPrice="970", highPrice="1,025", closePrice=str(1000+delta),
                compareToPreviousClosePrice=str(delta))


def sample():
    return {k: korea.quote(item(k, v), NOW) for k,v in zip(korea.NAMES,(-18,-12,-9))}


class ContextTests(unittest.TestCase):
    def test_either_fund_is_sufficient(self):
        cases = [("SOXL","short","SOXS"),("SOXS","long","SOXS"),
                 ("SOXS","short","SOXL"),("SOXL","long","SOXL")]
        for code, side, focus in cases:
            result = setups.chip_context([dict(symbol=code,side=side,confirmed=True)])
            self.assertEqual(result["focus"],focus)
            self.assertEqual(len(result["signals"]),1)

    def test_neutral_conflicting_and_agreeing_funds(self):
        bull = dict(symbol="SOXL",side="long")
        inverse = dict(symbol="SOXS",side="long")
        self.assertEqual(setups.chip_context([dict(symbol="SOXS",side=None)])["state"],"none")
        self.assertEqual(setups.chip_context([bull,inverse])["state"],"mixed")
        self.assertIsNone(setups.chip_context([bull,inverse])["focus"])
        self.assertEqual(setups.chip_context([bull,dict(inverse,side="short")])["state"],"up")

    def test_korean_gap_price_rebound_and_relative_are_distinct(self):
        data = korea.evaluate(sample(),NOW)
        self.assertEqual((data["state"],data["direction"]),("open","weaker"))
        hynix = data["rows"][0]
        self.assertEqual((hynix["gap"],hynix["change"],hynix["relative"]),(-2,-1.8,-.9))
        self.assertGreater(hynix["rebound"],0)
        self.assertAlmostEqual(data["meanRelative"],-.6)

    def test_bad_market_clock_and_prices_are_rejected(self):
        source = item("005930", -8)
        for value in [dict(source,localTradedAt="2026-12-28T09:40:00+09:00"),
                      dict(source,localTradedAt="2026-12-28T09:38:30"),
                      dict(source,closePrice="NaN"), dict(source,lowPrice="1,006")]:
            with self.assertRaises(ValueError):
                korea.quote(value,NOW)

    def test_incomplete_or_stale_feeds_cannot_confirm(self):
        quotes = sample()
        self.assertNotIn("direction",korea.evaluate({}, NOW))
        self.assertNotIn("direction",korea.evaluate(quotes, NOW+121))
        self.assertNotIn("direction",korea.evaluate(quotes, NOW, failed=True))
        quotes["KOSPI"]["asOf"] -= 61
        self.assertNotIn("direction",korea.evaluate(quotes,NOW))
        quotes["KOSPI"]["asOf"] += 61
        quotes["000660"]["status"]="HALTED"
        self.assertNotIn("direction",korea.evaluate(quotes,NOW))

    def test_last_good_data_survives_failed_update(self):
        feed=korea.KoreaFeed()
        with patch("time.time",return_value=NOW), patch.object(korea,"fetch",side_effect=[
                dict(datas=[item("000660",-18),item("005930",-12)], pollingInterval=7000),
                dict(datas=[item("KOSPI",-9)], pollingInterval=8200), dict(datas=[]), dict(datas=[])]):
            feed.update()
            self.assertEqual(feed.minimum, 9)
            with self.assertRaises(ValueError):
                feed.update()
            self.assertEqual(len(feed.snapshot()["rows"]),3)
        self.assertEqual(korea.delay(NOW),30)
        self.assertGreater(korea.delay(NOW-86400),30)

    def test_only_matching_sessions_and_prior_dates_count(self):
        series = {name: {"2026-12-24":dict(previous="2026-12-23",gap=-2,session=1),
                         "2026-12-23":dict(previous="2026-12-22",gap=-1,session=2)}
                  for name in korea_study.KOREA+korea_study.US}
        series["^KS11"]["2026-12-24"]["gap"]=-1
        series["SOXX"]["2026-12-23"]["previous"]="2026-12-21"
        result=korea_study.compare(series)
        self.assertEqual(result["all"]["count"],1)
        self.assertEqual(result["matched"]["results"]["SOXX"]["session"]["mean"],1)
        series["005930.KS"]["2026-12-24"]["gap"]=0
        self.assertEqual(korea_study.compare(series)["matched"]["count"],0)

    def test_viewer_accelerates_trading_only_and_keeps_backoff(self):
        feed = korea.KoreaFeed()
        feed.quotes = sample()
        with patch("time.time",return_value=NOW), patch("time.sleep") as sleep, \
                patch("time.monotonic",return_value=10), feed.updates.subscribe():
            feed.wait(0)
            sleep.assert_called_once_with(7)
            feed.wait(1)
            sleep.assert_called_with(60)
            feed.minimum = 11
            feed.wait(0)
            sleep.assert_called_with(11)
            feed.quotes["000660"]["status"] = "CLOSE"
            feed.wait(0)
            sleep.assert_called_with(30)


if __name__ == "__main__":
    unittest.main()
