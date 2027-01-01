"""Tests for the research controls. No credentials or market data downloads."""
from datetime import date
from unittest import TestCase
from unittest.mock import patch

import luk_followup as study
import luk_replay as replay


class CashTests(TestCase):
    def setUp(self):
        self.row = dict(priority=True, side=1, mature=True, at=1, symbol="A", volume10=10,
                        day="2026-10-19", status="filled", paid=100, stop=99, dayNet=.01)

    def test_first_rejected_does_not_get_a_hindsight_replacement(self):
        rows = [dict(self.row,at=2),dict(self.row,status="cancelled")]
        result = study.one_at_time(rows, {}, "day")
        self.assertEqual((result["attempts"],result["n"],result["total"]),(1,0,0))

    def test_tie_sensitivity_and_account_cash(self):
        rows = [dict(self.row,symbol="B",volume10=30,dayNet=-.02),self.row]
        self.assertAlmostEqual(study.one_at_time(rows, {}, "day")["total"],25/10000)
        self.assertAlmostEqual(study.one_at_time(rows, {}, "day", by_volume=True)["total"],-50/10000)
        self.assertEqual(study.one_at_time([dict(self.row,side=-1)], {}, "day")["attempts"],0)

    @patch("luk_followup.swing", return_value=(.01,"2026-10-21"))
    def test_skip_overlapping_opportunities_through_exit(self, swing):
        rows = [dict(self.row,day=f"2026-10-{i}",at=i) for i in range(19,22)]
        result = study.one_at_time(rows, {}, "scale")
        self.assertEqual((result["attempts"],result["n"]),(1,1))
        self.assertEqual(swing.call_args.args[-1],3/25)

    def test_opportunity_ranking_does_not_use_next_open(self):
        dates = ["a","b"]
        valid = dict(entry=100, distance=.01, symbol="B", ema9=.10, ema9End="b")
        result = study.cash({"a":[(-.1,"B",valid),(-.2,"A",None)]},"ema9",{},dates)
        self.assertEqual((result["attempts"], result["trades"]),(1,0))


class ExitTests(TestCase):
    def test_index_deterioration_exits_on_next_open_only(self):
        sig = dict(day="a",stop=98,ema9=96,ema21=95)
        path = [("b",100,103,99,102,1,102),("c",101,107,100,106,1,106)]
        q = dict(a=100,b=99,c=103)
        self.assertAlmostEqual(study.exit_path(sig,path,q,"index")[1],.008)
        self.assertAlmostEqual(study.exit_path(sig,path,q,"ema9")[1],.058)
        path[1] = ("c",90,91,89,90,1,90)
        self.assertAlmostEqual(study.exit_path(sig,path,q,"ema9")[1],-.102)

    def test_decompose_partial_vs_protection(self):
        day = "2026-12-16"
        end = study.market.session(date.fromisoformat(day))[1]
        fill = dict(time=end-300,paid=100,stop=99,side=1,ema9=100)
        bars = {end-300:(100,104,99.5,103,10)}
        nxt = [("2026-12-17",101,102,99.5,101,11),("2026-12-18",95,96,94,95,10)]
        def result(mode):
            info={}
            net=replay.path_return(fill,fill,bars,day,nxt,mode,detail=info)
            return round(net,6),info["exitDay"]
        self.assertEqual(result("protect"),(-.002,"2026-12-17"))
        self.assertEqual(result("scale"),(.0025,"2026-12-17"))
        self.assertEqual(result("partial"),(-.04,"2026-12-18"))
        self.assertEqual(result("hold"),(-.052,"2026-12-18"))
