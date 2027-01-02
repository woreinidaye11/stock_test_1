"""Conflict headlines, display, privacy, deduplication and phone quiet hours."""
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import claude_reports
import conflict_news as conflict
import courier
import market_news
import phone
import quiet_hours


NOW = int(datetime(2027,1,1,17,30,tzinfo=timezone.utc).timestamp())  # Saturday 04:00 Adelaide
ONE = "The U.S. and Israel have launched new strikes against Iran"
TWO = "US, Israel launch airstrikes against Iran in major escalation of conflict"
BACKGROUND = "Iran's new policy dates back to February US-Israeli attacks"


def report(title=ONE,source="NPR",seen=NOW,published=None):
    return dict(title=title,source=source,published=seen-60 if published is None else published,
                seen=seen,link="https://news.google.com/rss/articles/"+source,topic="conflict")


def confirmed():
    return conflict.collect([report(),report(TWO,"Reuters")],NOW)


class Classification(TestCase):
    def test_direction_and_target(self):
        self.assertEqual(conflict.identify(ONE),("US","Israel","Iran"))
        self.assertEqual(conflict.identify("Iran fires missiles at Israel"),("Iran",None,"Israel"))
        self.assertEqual(conflict.identify("Russia launched air strikes on Kyiv"),("Russia",None,"Ukraine"))
        self.assertEqual(conflict.identify("US struck Iran in missile attack"),("US",None,"Iran"))
        self.assertEqual(market_news.topic("China invades Taiwan"),"conflict")

    def test_warnings_hypotheticals_and_background_stay_out(self):
        for title in ("What happens if the US strikes Iran", "Will Israel strike Tehran?",
                      "US weighs new strikes against Iran", "US strikes Iran in training drill",
                      "Iran is considering a response to US strikes", "Iran war live updates",
                      "US attacked Iran last year", "Iran denies US strikes Iran", BACKGROUND,
                      "US workers strike after job cuts", "US, Israel launch fresh strikes on Iran, Axios reporter says"):
            self.assertIsNone(conflict.identify(title),title)

    def test_syndication_same_publisher_and_different_attacks_cannot_confirm(self):
        for other in (report(TWO),report(ONE,"BBC"),report("Iran strikes Israel","BBC"),
                      report(TWO,"Reuters",published=NOW-24000),report(TWO,"Reuters",seen=NOW+5)):
            events=conflict.collect([report(),other],NOW)
            self.assertFalse(any(e["corroborated"] for e in events))
        e,=conflict.collect([report(source="CNBC"),report(TWO,"NBC News")],NOW)
        self.assertIsNone(conflict.notification(e,NOW))

    def test_first_detection_time_and_corroboration_are_different(self):
        articles=[report(),report(TWO,"Reuters",NOW+30),report(BACKGROUND,"BBC",NOW+60)]
        e,=conflict.collect(articles,NOW+60)
        self.assertEqual((e["published"],e["seen"],e["corroborated"]),(NOW-60,NOW,NOW+30))
        self.assertIsNone(conflict.notification(e,NOW+29))
        self.assertIsNone(conflict.notification(e,NOW+7*3600))
        self.assertIn("延迟",conflict.notification(e,NOW+3600)["text"])
        self.assertFalse(conflict.collect(articles,NOW+86400))
        new,=conflict.collect(articles+[report(seen=NOW+90000)],NOW+90000)
        self.assertIsNone(new["corroborated"])

    def test_queue_never_includes_untrusted_headline_content(self):
        event,=conflict.collect([report(ONE+" malicious text"),report(TWO,"Reuters")],NOW)
        msg=conflict.notification(event,NOW)
        self.assertIn("以色列",msg["text"])
        self.assertFalse(msg["act"])
        self.assertNotIn("malicious",str(msg))
        self.assertNotIn("https://",str(msg))


class ConflictPhone(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.local=Path(tmp.name)
        self.path=self.local/"market-news.sqlite3"
        self.desk=courier.Courier(self.local)
        self.view=dict(day="2026-12-31",phase="closed",prices={},close=NOW-60000,now=NOW)
        phone.switch(self.local,True)
        self.assertTrue(quiet_hours.quiet(NOW))

    def test_global_switch_and_explicit_opt_in(self):
        self.desk.conflicts(confirmed(),NOW)
        self.assertFalse(self.desk.phone.rows)
        phone.switch(self.local,True,"conflict24h")
        phone.switch(self.local,False)
        self.desk.conflicts(confirmed(),NOW)
        self.assertFalse(self.desk.phone.rows)

    def test_no_stock_session_needed_and_only_conflicts_can_wake_at_four(self):
        phone.switch(self.local,True,"conflict24h")
        self.desk.conflicts(confirmed(),NOW)
        self.assertTrue(self.desk.wake.is_set())
        p=self.desk.phone
        p.say("regular",dict(text="normal"),NOW+3600,NOW,"hour")
        self.assertEqual([r["state"] for r in p.rows],["new","muted"])
        p.line=dict(ident="mock",started=NOW-200)
        self.desk.read=lambda:dict(clock=self.view)
        with patch.object(p.box,"heard",return_value=NOW):
            self.desk.step(NOW)
        got=p.box.take(NOW)
        self.assertEqual(got["kind"],"push")
        self.assertIn("伊朗",got["text"])
        self.assertIsNone(p.box.take(NOW))

    def test_restart_backfill_and_newer_background_news(self):
        phone.switch(self.local,True,"conflict24h")
        def ingest(desk,batches,now):
            n=market_news.News(self.path)
            n.on_events=desk.conflicts
            n.store(batches,dict(self.view,now=now))
            return n
        first=ingest(self.desk,[[report()]],NOW)
        self.assertIsNone(first.events[0]["corroborated"])
        self.assertFalse(self.desk.phone.rows)
        second=ingest(self.desk,[[report(TWO,"Reuters",NOW+90)]],NOW+90)
        self.assertEqual(second.events[0]["corroborated"],NOW+90)
        again=courier.Courier(self.local)
        third=ingest(again,[[report(BACKGROUND,"AP",NOW+120),report("US strikes Iran","BBC",NOW+120)]],NOW+120)
        self.assertEqual(len(again.phone.rows),1)
        self.assertEqual(third.events[0]["seen"],NOW)
        self.assertIn("伊朗",third.events[0]["zh"])
        self.assertEqual(third.items[0]["title"],BACKGROUND)
        self.assertEqual(len(third.events[0]["sources"]),3)
        with patch("market_news.context",return_value=dict(self.view,now=NOW+30)):
            self.assertFalse(third.snapshot(None,None)["events"])
        with patch("market_news.context",return_value=dict(self.view,now=NOW+121)):
            self.assertEqual(third.snapshot(None,None)["events"],third.events)

    def test_full_outage_no_stale_push_and_deactivation(self):
        phone.switch(self.local,True,"conflict24h")
        n=market_news.News(self.path)
        n.store([[report(),report(TWO,"Reuters")]],self.view)
        n.on_events=self.desk.conflicts
        n.store([None],dict(self.view,now=NOW+1))
        self.assertFalse(self.desk.phone.rows)
        n.store([[]],dict(self.view,now=NOW+2))
        self.assertEqual(len(self.desk.phone.rows),1)
        phone.switch(self.local,False,"conflict24h")
        with patch.object(self.desk.phone,"open") as launch:
            self.desk.phone.step(NOW+3,False)
            launch.assert_not_called()
        self.assertEqual(self.desk.phone.rows[0]["state"],"off")

    def test_scheduled_summary_preserves_first_reports(self):
        event=confirmed()[0]
        out=claude_reports.closing_summary(dict(conflicts=[event]))
        self.assertEqual(out["conflicts"],[event])
