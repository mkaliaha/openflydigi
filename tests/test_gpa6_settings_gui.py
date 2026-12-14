#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop-only Apex settings recovery on the isolated device queue."""
from collections import deque
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.test_apex6_gui import MockBusTests, mock, until
from flydigi.storage import packages
from flydigi.runtime.gpa6_jobs import Read


class SettingsQueueTests(MockBusTests):
    def setUp(self):
        super().setUp()
        self.configure(["k6"], [True])
        self.launch()
        self.pad = mock.instance("mock:pad0")
        self.pad.history = deque()
        self.replies = []
        self.app.thread.worker.settings_finished.connect(
            lambda reply: self.replies.append(reply) if reply.request.change else None)

    def change(self):
        self.app.settings.quickSwitch = False
        until(lambda: self.replies)
        reply, = self.replies
        return reply

    def test_success_reports_its_own_copy_and_failure_never_disconnects_usb(self):
        with patch.object(packages, "publish_bytes", side_effect=OSError("no space")):
            failed = self.change()
        self.assertFalse(failed.confirmed or failed.disconnected)
        self.assertTrue(self.app.device.connected and self.app.settings.quickSwitch)
        self.assertFalse(self.app.profile.reloadRequired)
        self.assertIn("recovery", failed.error.lower())
        self.assertFalse(any(c == 0xa0 for c, _ in self.pad.history))
        self.replies.clear()
        verified = self.change()
        self.assertTrue(verified.confirmed)
        self.assertTrue(Path(verified.recovery_path).is_file())
        self.assertEqual(sum(c == 0xa0 for c, _ in self.pad.history), 1)

    def test_verified_rollback_keeps_authority_and_reports_recovery(self):
        self.pad.faults[0xa0] = deque(["drop"])
        failed = self.change()
        self.assertFalse(failed.confirmed)
        self.assertTrue(Path(failed.recovery_path).is_file())
        self.assertIn(failed.recovery_path, failed.error)
        self.assertEqual(sum(c == 0xa0 for c, _ in self.pad.history), 2)
        self.assertFalse(self.app.profile.reloadRequired)
        self.assertTrue(self.app.settings.loaded and self.app.settings.quickSwitch)

    def test_failed_rollback_blocks_save_until_complete_reread(self):
        self.pad.faults[0xa0] = deque(["drop", "packet_error"])
        failed = self.change()
        self.assertTrue(Path(failed.recovery_path).is_file())
        self.assertIn(failed.recovery_path, failed.error)
        self.assertEqual(self.pad.global_data[6], 0)
        self.assertTrue(self.app.profile.reloadRequired)
        self.assertFalse(self.app.settings.loaded or self.app.profile.canApply or self.app.lighting.canWrite)
        self.app.profile.write(True)
        self.assertFalse(self.app.profile.writing)
        self.assertFalse(self.app.navigation.requestGpa6Write(self.app.profile.gpa6Controller, False, True))
        worker = self.app.thread.worker
        self.assertIn(self.pad.uid, worker.executor._unverified_profiles)
        self.assertFalse(any(c == 0xa7 for c, _ in self.pad.history))

        # Reading the setting alone does not establish a safe Save baseline.
        replies = []
        worker.settings_finished.connect(replies.append)
        self.app.settings.refresh()
        until(lambda: replies)
        self.assertTrue(self.app.profile.reloadRequired)
        self.assertFalse(self.app.settings.loaded)

        read = self.pad.ram
        def wrong_slot(number):
            data = read(number)
            return b"\x01\x02" + data[2:] if number == 1 else data

        complete = []
        worker.gpa6_finished.connect(
            lambda job, observed, *_: complete.append(observed) if isinstance(job.operation, Read) else None)
        with patch.object(self.pad, "ram", wrong_slot):
            self.app.reload()
            until(lambda: complete)
        self.assertEqual(complete, [None])
        self.assertTrue(self.app.profile.reloadRequired)
        self.assertIn(self.pad.uid, worker.executor._unverified_profiles)
        self.app.reload()
        until(lambda: self.app.settings.loaded and self.app.profile.canApply)
        self.assertFalse(self.app.settings.quickSwitch)
        self.assertNotIn(self.pad.uid, worker.executor._unverified_profiles)


if __name__ == "__main__":
    unittest.main()
