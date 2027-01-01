"""Check hourly delivery offline. Never start a real Claude process."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import hourly
import strength


class PhoneTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.worker = hourly.Hourly(Path(folder.name))
        self.day = "2026-12-31"
        self.slots = list(strength.slots(self.day))
        self.slot = self.slots[1]
        self.report = dict(day=self.day, slot=self.slot, kind="盘中", updated=self.slot+32,
                           rows=[dict(stock=True, symbol=s, lag=False, change=v, stamp=self.slot)
                                 for s, v in [("HBM", 13.05), ("AB", -4), ("PRIVATE secret", 25)]],
                           picks=[dict(symbol="HBM", reason="PRIVATE")])
        self.scanner = Mock()
        self.scanner.snapshot.return_value = self.report
        self.send = patch.object(hourly, "send", return_value="requested").start()
        self.addCleanup(patch.stopall)

    def enable(self, overnight=True):
        strength.save(self.worker.config, dict(enabled=True, hourly=True, hourlySince=self.slots[0]-10,
                                               overnight=overnight))

    def test_once_per_slot_including_after_restart(self):
        self.worker.step(self.scanner, self.slot+60)
        self.send.assert_not_called()
        self.enable()
        self.worker.step(self.scanner, self.slot+60)
        hourly.Hourly(self.worker.root.parent).step(self.scanner, self.slot+80)
        self.send.assert_called_once()
        msg = self.send.call_args.args[1]
        self.assertIn("HBM +13.1%", msg)
        self.assertIn("AB -4.0%", msg)
        self.assertNotIn("PRIVATE", msg)
        self.assertEqual(self.worker.status()["last"]["state"], "requested")

    def test_no_backlog_silent_slots_and_no_stale_report(self):
        self.enable(False)
        self.worker.step(self.scanner, self.slot+1200)
        for slot in self.slots[-2:]:
            self.worker.step(self.scanner, slot+45)
        self.worker.step(self.scanner, self.slots[2]+360)
        self.send.assert_not_called()
        self.assertEqual(self.worker.status()["last"]["state"], "muted")
        self.enable()
        self.worker.step(self.scanner, self.slots[3]+370)
        self.send.assert_called_once()
        self.assertIn("缺少", self.send.call_args.args[1])
        self.assertNotIn("HBM", self.send.call_args.args[1])

    def test_no_confirmation_from_model_text(self):
        self.assertEqual(hourly.delivery_status("KANTU_MOBILE_OK"), "unverified")
        self.assertEqual(hourly.delivery_status("PushNotification(test) Not sent because active"), "suppressed")
        self.assertEqual(hourly.delivery_status("PushNotification(test) Terminal and mobile notification sent."), "requested")

    def test_new_movers_have_no_sector_cap_and_exclude_late_quotes(self):
        quotes = [dict(symbol=str(i), sector="same", change=i, stock=True) for i in range(-4,5)]
        self.assertEqual(strength.movers(quotes+[dict(symbol="LATE",change=50,lag=True,stock=True)]),
                         {"up": ["4","3","2"], "down": ["-4","-3","-2"]})


class DeliveryTests(TestCase):
    @patch("hourly.claude_runner.executable", return_value="claude")
    @patch("hourly.time.sleep")
    @patch("hourly.subprocess.run")
    def test_only_owned_background_session_is_stopped(self, run, sleep, exe):
        run.side_effect = [SimpleNamespace(returncode=0,stdout="claude attach 123abc45"),
                           SimpleNamespace(stdout="PushNotification(HBM) Terminal and mobile notification sent."),
                           SimpleNamespace(returncode=0)]
        with TemporaryDirectory() as folder:
            self.assertEqual(hourly.send(Path(folder), "HBM"), "requested")
        self.assertEqual(run.call_args.args[0], ["claude", "stop", "123abc45"])
        self.assertIn("--remote-control", run.call_args_list[0].args[0])
        self.assertIn("Bash(sleep 125)", run.call_args_list[0].args[0])
