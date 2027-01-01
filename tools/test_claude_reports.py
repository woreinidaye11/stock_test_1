"""Offline tests, no model or network calls."""
from contextlib import closing
from datetime import date
import os
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import claude_alerts
import claude_reports as cr
import claude_runner
import market
import strength
from test_live import at


class ClockTests(unittest.TestCase):
    def test_all_slots_use_the_trading_day(self):
        day = date(2026, 12, 31)
        rows = cr.events(day)
        self.assertEqual([r["kind"] for r in rows],
                         ["morning", "evening", "before", "open"] + ["hour"]*6 + ["tail", "close"])
        self.assertEqual([cr.adelaide(r["slot"]).strftime("%d %H:%M") for r in rows],
                         ["31 11:30", "31 19:30", "01 00:45", "01 01:10", "01 02:10", "01 03:10",
                          "01 04:10", "01 05:10", "01 06:10", "01 07:10", "01 07:24", "01 07:45"])
        self.assertEqual(cr.events(date(2027, 1, 1)), [])
        self.assertEqual(cr.events(date(2027, 1, 2)), [])
        self.assertEqual(len({r["slot"] for r in rows}), len(rows))
        self.assertTrue(all(r["source"] in strength.slots(str(day)) for r in rows[3:]))

    def test_short_session_and_dst(self):
        for day in [date(2026, 12, 24), date(2027, 6, 7), date(2027, 3, 15)]:
            start, end = market.session(day)
            rows = cr.events(day)
            self.assertEqual([r["slot"] for r in rows[2:4]], [start-900, start+600])
            self.assertEqual([r["slot"] for r in rows[-2:]], [end-360, end+900])
            self.assertTrue(all(start <= r["source"] <= r["slot"] < end for r in rows[3:-1]))
            self.assertEqual(cr.with_times({"asOf":start})["asOf"], f"{day} 09:30:00 ET")
            self.assertIn(rows[0], cr.schedule(rows[0]["slot"]))
        self.assertEqual(len(cr.events(date(2026, 12, 24))), 9)


class ReportTests(unittest.TestCase):
    def test_bilingual_text_preserves_the_original_field(self):
        self.assertEqual(cr.report_text("中文\r\n---EN---\r\nEnglish\n"),
                         {"text": "中文", "textEn": "English"})
        self.assertEqual(cr.report_text("只有中文\n"), {"text": "只有中文"})
        self.assertNotIn("textEn", cr.report_text("只有中文\n---EN---\n"))

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.reports = cr.Reports(self.folder)
        self.events = cr.events(date(2026, 12, 31))
        self.first = self.events[0]
        self.now = self.first["slot"] + 12
        self.watch = SimpleNamespace(news=SimpleNamespace(items=[]), briefings=Mock(), strength=Mock(),
                                     snapshot=Mock(return_value=dict(quotes=[])), audit=SimpleNamespace(latest={}))
        self.server = SimpleNamespace(watch=self.watch, screen=SimpleNamespace(bounce={}))
        self.watch.briefings.snapshot.return_value = dict(report=dict(self.first, finished=self.now, rows={}))
        self.watch.strength.snapshot.return_value = {}
        fake = patch.object(claude_runner, "generate", return_value="报告")
        self.generate = fake.start()
        self.addCleanup(fake.stop)

    def enable(self):
        strength.save(self.reports.config, dict(enabled=True, since=self.now-12))

    def test_opt_in_once_across_restart_read_and_disable(self):
        self.reports.step(self.server, self.now)
        self.generate.assert_not_called()
        self.enable()
        with patch.object(cr.time, "time", return_value=self.now+10):
            self.reports.step(self.server, self.now)
        again = cr.Reports(self.folder)
        again.step(self.server, self.now+20)
        for _ in range(3):
            page = again.snapshot(self.now+20)
            self.assertEqual(page["report"]["text"], "报告")
            self.assertEqual(page["upcoming"][0]["kind"], "evening")
            self.assertNotIn("text", page["history"][0])
        strength.save(again.config, {"enabled":False})
        again.step(self.server, self.events[1]["slot"]+220)
        self.assertFalse(again.snapshot(self.now)["enabled"])
        self.generate.assert_called_once()

    def test_missed_slots_never_backfill(self):
        self.enable()
        self.reports.step(self.server, self.now + 330)
        self.assertEqual(self.reports.snapshot(self.now+330)["missed"], [self.first])
        self.generate.assert_not_called()

    def test_late_close_requires_matching_settled_records_and_runs_once(self):
        self.enable()
        event = self.events[-1]
        now = event["slot"] + 6*3600
        self.reports.step(self.server, now)
        self.watch.briefings.snapshot.return_value = dict(report=dict(event, finished=now))
        self.reports.step(self.server, now)
        self.watch.audit.latest = dict(settled=event["day"], sessions=[
            dict(day=event["day"], rows=[dict(symbol="LABU", path=dict(
                exitStudy=dict(entry=211.60, initial=206.99, realized=-.021786, memo="PRIVATE",
                               events=[dict(price=206.99, notes="PRIVATE")])))])])
        self.watch.briefings.snapshot.return_value = dict(report=dict(self.first, finished=now))
        self.reports.step(self.server, now)
        self.generate.assert_not_called()
        self.watch.briefings.snapshot.return_value = dict(report=dict(event, finished=now))
        self.generate.return_value = "中文\n---EN---\nEnglish"
        self.reports.step(self.server, now)
        cr.Reports(self.folder).step(self.server, now+10)
        self.generate.assert_called_once()
        message = self.generate.call_args[0][0]
        self.assertIn("206.99", message)
        self.assertNotIn("PRIVATE", message)
        report = self.reports.snapshot(now)["report"]
        self.assertTrue(report["catchUp"])
        self.assertEqual(report["slot"], event["slot"])
        self.assertEqual(report["started"], now)
        self.assertEqual(report["textEn"], "English")

    def test_wait_for_exact_checkpoint_and_flag_missing(self):
        self.enable()
        for changes in (dict(day="2026-12-30"), dict(slot=self.now-1), dict(kind="evening"),
                        dict(finished=self.now+900)):
            old = dict(self.first, finished=self.now, rows={"stale":123})
            old.update(changes)
            self.watch.briefings.snapshot.return_value = {"report":old}
            self.reports.step(self.server, self.now)
        self.generate.assert_not_called()
        self.reports.step(self.server, self.now + 180)
        text = self.generate.call_args.args[0]
        self.assertIn("本节点快照缺失", text)
        self.assertNotIn("stale", text)

    def test_hourly_inputs_do_not_include_private_board_details(self):
        event = self.events[4]
        now = event["slot"]
        self.watch.snapshot.return_value = dict(mobile="PRIVATE", detail={"token":"PRIVATE"},
                                                quotes=[dict(day=event["day"], symbol="MU", price=10, spark=["PRIVATE"])])
        scan = dict(day=event["day"], slot=event["source"], updated=now-60, examined=now-20,
                    rows=[dict(symbol="MU", watch=True, sector="存储", extra="PRIVATE")],
                    picks=[dict(symbol="MU")], spikes=["MU"], review={"MU":{"surge":{}}})
        self.watch.strength.snapshot.return_value = scan
        self.watch.news.items = [dict(title="OLD", published=now-1, seen=now+1),
                                 dict(title="NEWS", link="url", context="PRIVATE", published=now-8, seen=now)]
        data = cr.collect(self.server, event, now)
        self.assertEqual(data["missingInputs"], [])
        text = cr.prompt(event, now, data)
        for word in ["MU", "存储", "NEWS", "surge", "盘中对照"]:
            self.assertIn(word, text)
        for word in ["PRIVATE", "OLD"]:
            self.assertNotIn(word, text)
        self.assertIsNone(cr.cross_sector(dict(scan, slot=now), event, now))
        self.assertIsNone(cr.cross_sector(dict(scan, day="2026-12-30"), event, now))

    def test_daily_review_includes_pending_and_previous_settlement(self):
        event = self.events[-1]
        now = event["slot"]+50
        self.watch.briefings.snapshot.return_value = dict(report=dict(event, finished=now))
        self.watch.audit.latest = dict(settled=event["day"], warning="缺报", sessions=[
            dict(day=event["day"], rows=[dict(symbol="MU", path=dict(failed={"end":now}), memo="PRIVATE")]),
            dict(day="2026-12-30", rows=[dict(symbol="SKIP"), dict(symbol="LABU", sale=event["day"], net=-.02)])])
        self.watch.strength.snapshot.return_value = dict(day=event["day"], slot=event["slot"], updated=now,
                                                        examined=now, surgeLog=[{"status":"missing"}])
        result = cr.collect(self.server, event, now)
        self.assertFalse(result["missingInputs"])
        text = cr.prompt(event, now, result)
        for key in ["failed", "MU", "LABU", "surgeLog", "缺报"]:
            self.assertIn(key, text)
        for key in ["PRIVATE", "SKIP"]:
            self.assertNotIn(key, text)

    def test_failure_recorded_no_fallback_or_retry(self):
        self.enable()
        self.generate.side_effect = claude_runner.Unavailable("超时")
        self.reports.step(self.server, self.now)
        self.reports.step(self.server, self.now+25)
        self.generate.assert_called_once()
        self.assertEqual(self.reports.snapshot(self.now)["report"]["status"], "failed")
        self.assertFalse((self.reports.root / "ready.json").exists())

    def test_monitor_receives_only_new_non_quiet_slot(self):
        t = at("2026-12-31", "14:40")
        with patch.object(claude_alerts, "DB", self.folder / "db"), closing(sqlite3.connect(":memory:")) as db:
            claude_alerts.initialize(db)
            ready = self.reports.root / "ready.json"
            strength.save(ready, dict(slot=t, finished=t+30, text="PRIVATE"))
            event = claude_alerts.report_event(t+31)
            self.assertEqual(event, {"event":"report","slot":t})
            self.assertEqual(claude_alerts.record(db, [event, event]), [event])
            self.assertIsNone(claude_alerts.report_event(t+151))
            quiet = at("2026-12-31", "20:29")
            strength.save(ready, dict(slot=quiet, finished=quiet+70))
            self.assertIsNone(claude_alerts.report_event(quiet+75))


class RunnerTests(unittest.TestCase):
    @patch.object(claude_runner, "executable", return_value="claude")
    @patch.object(subprocess, "run")
    def test_isolated_stdin_and_sanitized_failures(self, run, _):
        run.return_value = SimpleNamespace(returncode=0, stdout=b'{"subtype":"success","result":"OK"}')
        with patch.dict(os.environ, ANTHROPIC_API_KEY="PRIVATE"):
            self.assertEqual(claude_runner.generate("观察"), "OK")
        args, kw = run.call_args
        self.assertNotIn("观察", args[0])
        self.assertEqual(kw["input"], "观察".encode())
        self.assertNotIn("ANTHROPIC_API_KEY", kw["env"])
        self.assertIn("--safe-mode", args[0])
        self.assertEqual(args[0][args[0].index("--tools")+1], "WebSearch")
        self.assertNotIn("shell", kw)
        run.return_value = SimpleNamespace(returncode=1, stdout=b'{"is_error":true,"result":"PRIVATE"}')
        with self.assertRaises(claude_runner.Unavailable) as failure:
            claude_runner.generate("test")
        self.assertNotIn("PRIVATE", str(failure.exception))
        run.side_effect = subprocess.TimeoutExpired("claude", 1)
        with self.assertRaisesRegex(claude_runner.Unavailable, "超时"):
            claude_runner.generate("test")
