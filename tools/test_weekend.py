"""Tests for provider isolation, sample coverage and headline grouping."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import market_news as news
from test_market_news import NOW, rss
import weekend


def data(*names):
    return [dict(universe=[dict(name=k) for k in names]),
            [dict(prevDayPx='100',midPx='99',dayNtlVlm='450000') for k in names]]


class WeekendTests(TestCase):
    def test_contract_tape_rejects_open_candles_foreign_names_and_zero_volume(self):
        end=NOW//300*300
        def bar(close,price):
            return dict(t=(close-300)*1000,T=close*1000-1,s="xyz:MU",i="5m",c=price,v="30",n=2)
        rows=[bar(end,98),bar(end-300,100),bar(end-1800,80),bar(end+300,300),
              dict(bar(end-3600,55),v=0),dict(bar(end,65),s="xyz:OTHER")]
        self.assertEqual(weekend.intervals("MU",rows,end),dict(symbol="MU",end=end,five=-2,thirty=22.5))
        self.assertEqual(weekend.intervals("MU",rows+[bar(end-900,100)],end)["fifteen"],-2)
        self.assertIsNone(weekend.intervals("MU",rows[1:],end))
        self.assertIsNone(weekend.tape("OTHER",end))

    def test_themes_need_three_names_and_exclude_leveraged_funds(self):
        rows=weekend.parse(data("xyz:MU","xyz:SNDK","xyz:WDC","xyz:SOXL","xyz:SOXS"))
        info=weekend.summary(NOW,rows)
        self.assertEqual(info["themes"],[dict(name="存储",count=3,total=5,down=3,median=-1)])

    def test_fixed_basket_excludes_other_contracts_and_bad_quotes(self):
        batch = data("xyz:MU", "xyz:SOXL", "other:NVDA", "xyz:GOLD", "xyz:AMD", "xyz:WDC", "xyz:TSM", "xyz:DELL")
        batch[0]["universe"][-1]["isDelisted"] = True
        batch[1][-4]["midPx"] = "nan"
        batch[1][-3]["prevDayPx"] = "0"
        batch[1][-2]["dayNtlVlm"] = "0"
        batch[1][1]["midPx"] = "104"
        sample = weekend.summary(NOW,weekend.parse(batch))
        self.assertEqual(set(sample["rows"]), {"MU", "SOXL"})
        self.assertEqual((sample["count"],sample["down"],sample["median"]), (1,1,-1))
        self.assertFalse(sample["rows"]["SOXL"]["stock"])
        with self.assertRaises(ValueError):
            weekend.parse(data("xyz:BAD"))
        batch[1].pop()
        with self.assertRaises(ValueError):
            weekend.parse(batch)

    def test_half_hour_survives_restart_but_never_crosses_a_close(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/"news.sqlite3"
            w=weekend.Sample(path)
            rows=weekend.parse(data("xyz:MU"))
            w.update((NOW,rows),NOW-10)
            self.assertIsNone(w.view(NOW-10,NOW-20))
            self.assertIsNone(w.view(NOW+1,NOW))
            self.assertTrue(w.view(NOW+421,NOW-1)["stale"])
            w=weekend.Sample(path)
            rows["MU"]["mid"]=108.9
            w.update((NOW+1801,rows),NOW-10)
            s=w.view(NOW+1820,NOW-10)
            self.assertEqual(s["rows"]["MU"]["recent"],10)
            self.assertFalse(s["stale"])
            w.update(None,NOW-10)
            self.assertTrue(w.view(NOW+1830,NOW-10)["stale"])
            w.update((NOW+1900,rows),NOW+10)
            self.assertNotIn("since",w.latest)
            self.assertNotIn("since",weekend.summary(NOW+2200,rows,(NOW,rows)))

    def test_stale_provider_response_is_rejected(self):
        import json
        response=Mock(headers={"Date":"Mon, 28 Dec 2026 07:00:00 GMT"})
        response.read.return_value=json.dumps(data("xyz:MU")).encode()
        with patch("weekend.urllib.request.urlopen") as fetch, patch("weekend.time.time",return_value=NOW):
            fetch.return_value.__enter__.return_value=response
            self.assertIsNone(weekend.fetch())
            response.headers["Date"]="Mon, 28 Dec 2026 08:00:00 GMT"
            self.assertEqual(weekend.fetch()[0],NOW)
            response.headers["Date"]="Mon, 28 Dec 2026 08:00:01 GMT"
            self.assertEqual(weekend.fetch()[0],NOW)
            response.headers["Date"]="Mon, 28 Dec 2026 08:00:05 GMT"
            with self.assertLogs(level="WARNING"):
                self.assertIsNone(weekend.fetch())
            self.assertEqual(json.loads(fetch.call_args.args[0].data), {"type":"metaAndAssetCtxs","dex":"xyz"})

    def test_iran_and_cuba_do_not_displace_each_other(self):
        with TemporaryDirectory() as folder:
            n=news.News(Path(folder)/"headlines.sqlite3")
            view=dict(now=NOW,day="2026-12-24",phase="closed",prices={},close=NOW-90)
            batches=[news.parse(rss("US launches airstrikes on Iran"),NOW),
                     news.parse(rss("Cuba reports strike damage",date="Mon, 28 Dec 2026 07:30:00 GMT"),NOW),
                     news.parse(rss("Iran responds to air strikes",date="Mon, 28 Dec 2026 07:45:00 GMT"),NOW)]
            n.store(batches,view)
            n.weekend.update((NOW,weekend.parse(data("xyz:MU"))),NOW-90)
            with patch("market_news.context",return_value=dict(view)):
                closed=n.snapshot(None,None)
            self.assertEqual([r["region"] for r in closed["items"]],["Iran","Cuba"])
            self.assertEqual(closed["items"][0]["title"],"Iran responds to air strikes")
            self.assertIn("MU",closed["weekend"]["rows"])
            self.assertEqual(closed["prices"],{})
            self.assertTrue(all(not item["atFirst"] for item in closed["items"]))
            with patch("market_news.context",return_value=dict(view,phase="night")):
                self.assertNotIn("weekend",n.snapshot(None,None))
