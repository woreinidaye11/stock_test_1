import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import claude_reports
import daily_review
import exit_desk
import exit_rules
import runner_study as study
import strength


DAY = "2026-12-31"
OPEN, END = exit_rules.session(DAY)
NEXT = "2027-01-04"
AFTER, CLOSE = exit_rules.session(NEXT)


def signal(**data):
    return dict(dict(symbol="MU",source="scan",day=DAY,hit=OPEN,ref=100,side="long",
                     path={"exitStudy":{"initial":99}}), **data)


class RunnerTests(TestCase):
    def test_initial_stop_and_direction_are_immutable(self):
        self.assertIsNone(study.create(100,105,1,OPEN,"manual"))
        self.assertIsNone(study.create(100,float('nan'),1,OPEN,"manual"))
        b=study.create(100,106,-1,OPEN,"manual")
        self.assertEqual(b["targets"],[40,None])
        study.advance(b,{OPEN:(101,102,39,68)},[],OPEN+299)
        self.assertEqual(b["cursor"],OPEN)
        study.advance(b,{OPEN:(101,102,39,68)},[],OPEN+300)
        self.assertIn("ten",b["legs"][0])
        self.assertNotIn("twenty",b["legs"][1])
        self.assertFalse(b.get("armed"))
        self.assertEqual(b["initial"],106)

    def test_gap_stops_before_favorable_excursion(self):
        b=study.create(100,99,1,OPEN,"manual")
        study.advance(b,{OPEN+300:(100,140,99.5,130)},[],END)
        self.assertEqual(b["gap"],DAY)
        self.assertEqual(b["cursor"],OPEN)
        study.advance(b,{OPEN:(96,130,95,105)},[],END)
        for leg in b["legs"]:
            self.assertEqual(leg["current"],-4)
            self.assertEqual(leg["peak"],0)
            self.assertNotIn("ten",leg)
        self.assertNotIn("gap",b)
        snapshot=copy.deepcopy(b)
        study.advance(b,{},[],CLOSE,daily=True)
        self.assertEqual(b,snapshot)

    def test_previous_close_only_after_three_R_and_contiguous_history(self):
        b=study.create(100,99,1,END-300,"signal")
        study.advance(b,{END-300:(101,105,100,104)},[],END)
        self.assertEqual(b["cursor"],AFTER)
        self.assertTrue(b["armed"])
        self.assertEqual(b["legs"][0]["stop"],99)
        prior=[(d,100,101,99,100) for d in reversed(strength.days_before(DAY)[1:])]
        bars=prior+[(DAY,100,105,100,104),(NEXT,102,131,102,125)]
        study.advance(b,{},bars,CLOSE-1,daily=True)
        self.assertEqual(b["sessions"],1)
        study.advance(b,{},bars[:-3]+bars[-2:],CLOSE,daily=True)
        self.assertEqual(b["gap"],NEXT)
        study.advance(b,{},bars,CLOSE,daily=True)
        self.assertEqual(b["sessions"],2)
        self.assertEqual(b["legs"][0]["stop"],100.8)
        self.assertGreater(b["legs"][0]["stop"],b["legs"][1]["stop"])
        self.assertEqual(b["legs"][1]["twenty"],CLOSE)
        self.assertEqual(b["legs"][0]["current"],25)

    def test_expiry_after_25_complete_sessions(self):
        b=study.create(100,99,1,END-300,"signal")
        b["sessions"]=24
        study.advance(b,{END-300:(100,102,99.5,101)},[],END)
        self.assertEqual(b["legs"][0]["state"],"end")
        self.assertFalse(study.active(b))

    def test_limit_stop_counts_but_ambiguous_breakouts_do_not(self):
        bars={OPEN:(102,150,98,100)}
        x=signal()
        study.seed(x,bars,[])
        self.assertEqual(x["runner"]["legs"][0]["current"],-1)
        self.assertEqual(x["runner"]["legs"][0]["peak"],0)
        y=signal(source="breakout")
        study.seed(y,bars,[])
        self.assertTrue(y["ambiguousStop"])
        self.assertNotIn("runner",y)
        for row in [signal(late=True), signal(ref=None),signal(hit=None),signal(stop=102)]:
            self.assertIsNone(study.terms(row))

    def test_diagnosis_requires_evidence_after_the_entry(self):
        d=signal(net=-.01, daily={"bias":"down"})
        d["path"]["first"]=dict(end=OPEN,doubleLoss=True)
        self.assertEqual(study.diagnose(d)["flags"],["selection"])
        d["path"]["entryCheck"]=dict(end=OPEN+600,doubleLoss=True)
        self.assertEqual(study.diagnose(d)["flags"],["selection","timing"])
        self.assertEqual(study.diagnose(dict(d,at=OPEN+300,state="stopped"))["timing"],"stop")
        self.assertFalse(study.diagnose(dict(d,hit=None))["flags"])
        self.assertEqual(study.diagnose(dict(d,late=True))["state"],"late")
        self.assertFalse(study.diagnose(signal())["flags"])

    def test_early_exit_needs_an_observable_close_and_no_intervening_stop(self):
        row=signal(sold=102,net=.02,sale=NEXT,saleClose=104)
        self.assertFalse(study.diagnose(row)["flags"])
        b=row["runner"]=study.create(100,99,1,AFTER,"model")
        study.advance(b,{},[(NEXT,102,105,101,104)],CLOSE,daily=True)
        self.assertEqual(study.diagnose(row)["flags"],["early"])
        b["legs"][0].update(state="stopped",end=CLOSE)
        self.assertFalse(study.diagnose(row)["flags"])

    def test_cached_daily_follow_and_claude_privacy(self):
        with TemporaryDirectory() as folder:
            book=daily_review.Book(Path(folder))
            book.merge(signal(sale=NEXT,sold=101,net=.01,size=999),END)
            r=next(iter(book.sessions[DAY]["rows"].values()))
            r["runner"]=study.create(100,99,1,AFTER,"model")
            book.follow(Mock(rows={"MU":dict(asOf=CLOSE,daily=[(NEXT,101,106,100,105)])}),NEXT,CLOSE)
            self.assertEqual(r["saleClose"],105)
            self.assertEqual(r["runner"]["sessions"],1)
            view=claude_reports.audit_data(dict(sessions=[dict(day=DAY,rows=[r,dict(r,source="note")])]),NEXT)
            record,=view["sessions"][0]["rows"]
            self.assertNotIn("size",record)
            self.assertEqual(record["runner"]["legs"][0]["current"],5)
            self.assertNotIn("entry",record["runner"])

    def test_manual_shadow_continues_when_original_is_closed(self):
        with TemporaryDirectory() as folder:
            desk=exit_desk.Desk(Path(folder),Mock())
            plan=dict(id="one",symbol="MU",mode="trend",cursor=OPEN,entry=100,sign=1,initial=99,
                      stop=101,events=[],targets=[],left=0,size=5,runner=study.create(100,99,1,OPEN,"manual"))
            desk.save([plan])
            desk.process({"MU":dict(bars={OPEN:(100,101,99.5,101)},days=[],stamp=OPEN+300,quote={})},[],OPEN+300)
            saved=exit_desk.Desk(Path(folder),Mock()).items[0]
            self.assertEqual((saved["left"],saved["stop"],saved["cursor"]),(0,101,OPEN))
            self.assertEqual(saved["runner"]["legs"][0]["current"],1)
