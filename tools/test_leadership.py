import unittest

import claude_reports
import leadership as lab
import strength


def stock(k, d=-3, m=15, **extra):
    return dict(symbol=k, sector="科技", price=100, stock=True, change=d, previous=1, position=.25,
                week=d, month=m, **extra)


class LeadershipTests(unittest.TestCase):
    def test_turns_need_qqq_breadth_and_previous_direction(self):
        self.assertEqual(lab.turning(34,60,-1,1),"turnDown")
        self.assertEqual(lab.turning(70,30,1,-1),"turnUp")
        self.assertEqual(lab.turning(70,30,1,1),"strong")
        self.assertEqual(lab.turning(25,24,-1,1),"weak")
        self.assertEqual(lab.turning(70,25,-1,-1),"divergent")
        self.assertEqual(lab.turning(70,25,None,-1),"unknown")

    def test_backfill_refuses_gaps_different_adjustments_and_today_close(self):
        days=strength.days_before("2026-12-31")
        prices=dict.fromkeys(days,100)
        prices[days[0]]=200
        rows=[dict(symbol="MU",price=94,close=100,month=-6)]
        lab.supplement(rows,days,lambda _:prices)
        self.assertEqual(rows[0]["offHigh"],-6)
        self.assertTrue(rows[0]["below9"])
        self.assertTrue(rows[0]["reconstructed"])
        for day,value in [(days[1],99),(days[3],None),(days[-1],50)]:
            row=dict(symbol="MU",price=94,close=100,month=-6)
            lab.supplement([row],days,lambda _:{**prices,day:value})
            self.assertNotIn("peakAgo",row)

    def test_failure_needs_recent_leaders_and_peer_confirmation(self):
        rows=[stock(k) for k in ("MU","SNDK","WDC","STX","SIMO")]
        self.assertEqual(lab.group("存储",rows,5,-.8)["state"],"topWatch")
        for r in rows:
            r.update(peakAgo=3,below9=True)
        self.assertEqual(lab.group("存储",rows,5,-.8)["state"],"breakdown")
        self.assertEqual(lab.group("存储",rows,5,-3.1)["state"],"mixed")
        self.assertEqual(lab.group("存储",rows[:2],5,-.8)["state"],"unknown")
        for r in rows:
            r["peakAgo"]=9
        self.assertEqual(lab.group("存储",rows,5,-.8)["state"],"weak")
        self.assertFalse(lab.failure(stock("X",m=-20)))

    def test_lagged_names_and_thin_scans_cannot_produce_a_turn(self):
        rows=[stock("x"+str(i),-3+i/10,-4) for i in range(25)]
        rows.append(dict(symbol="QQQ",stock=False,price=660,previous=1,change=-1,week=-1,month=0))
        rows.append(stock("delayed",12,lag=True))
        report=dict(day="2026-12-31",slot=100,updated=200,rows=rows,requested=27)
        seen=dict(day="2026-12-30",updated=99,kind="补扫",leadership=dict(strong=[
            dict(symbol="delayed"),dict(symbol="x0")]))
        r=lab.evaluate(report,seen)
        self.assertEqual(r["market"]["stocks"],25)
        self.assertEqual(r["market"]["state"],"turnDown")
        self.assertEqual(len(r["weak"]),2)
        self.assertEqual(r["follow"]["rows"][1]["edge"],-2)
        self.assertTrue(r["follow"]["backfill"])
        self.assertIsNone(r["follow"]["rows"][0]["edge"])
        self.assertNotIn("follow",lab.evaluate(report,dict(seen,updated=201)))
        report["requested"]=1000
        self.assertEqual(lab.evaluate(report)["market"]["state"],"unknown")
        report["leadership"]=r
        out=claude_reports.cross_sector(report,dict(day=report["day"],source=100,kind="hour"),200)
        self.assertEqual(out["leadership"]["market"],r["market"])
        self.assertNotIn("rows",out["leadership"])

    def test_independent_ranks_and_industry_cap(self):
        qqq=dict(change=0,week=0,month=0)
        rows=[stock(k,i,i*2) for k,i in zip("abcdef",[3,1,4,-2,-6,-3])]
        rows.append(dict(stock("other",2),sector="其他"))
        high,low=lab.ranks(rows,qqq,{"科技":0,"其他":3})
        self.assertEqual([r["symbol"] for r in high],["c","a"])
        self.assertEqual([r["symbol"] for r in low],["e","f"])
        self.assertEqual(lab.ranks(rows,dict(qqq,week=None),{"科技":0}),([],[]))
