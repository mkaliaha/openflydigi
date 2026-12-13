#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Vader 7.2.2.8 storage transitions observed with the firmware dispatcher."""
from collections import deque
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from flydigi import gpa6, gpa6_config, gpa6_profile
from flydigi.mock.apex6 import FakeVader5


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.pad = FakeVader5(auto_advance=False)
        self.protocol = gpa6.Protocol(self.pad)
        self.initial = self.read()

    def read(self):
        return {ram: self.protocol.read_ram(ram) for ram in (1, 4, 5, 6)}

    def edit(self):
        p = self.protocol
        p.set_global(32, bytes([8]))
        p.configure_trigger(0, 0)
        light = gpa6_config.encode_lighting({"base": {"mode": 0}})
        p.write_ram(4, light, expected=p.ram_info(4))
        profile = gpa6_profile.MappingConfig(gpa6_profile.upgrade_to_110(p.read_ram(5)))
        profile.set_activators("c", [{"type": "simple", "target": "x"}])
        p.write_ram(5, profile.blob, expected=p.ram_info(5))
        changed = self.read()
        self.assertTrue(all(changed[k] != self.initial[k] for k in changed))
        return changed

    def test_apply_and_unprocessed_save_or_switch_are_volatile(self):
        for action in ("apply", "save", "switch"):
            with self.subTest(action=action):
                self.edit()
                self.pad.run_tasks()
                if action == "save":
                    self.protocol.save_slot(0)
                elif action == "switch":
                    self.protocol.ask(0xa2, 11, bytes([2]))
                self.pad.power_cycle()
                self.pad.run_tasks()
                self.assertEqual(self.read(), self.initial)

    def test_save_task_keeps_all_domains_and_only_the_persistent_motor_half(self):
        changed = self.edit()
        self.pad.maps[0][-4:] = b"temp"
        self.protocol.save_slot(0)
        self.pad.run_tasks()
        self.pad.power_cycle()
        self.assertEqual(self.read(), changed)
        self.assertEqual(self.pad.trigger_runtime[0], (0, b""))
        self.assertEqual(self.pad.trigger_runtime[1], (2, bytes((0, 64, 1))))

    def test_switch_flushes_outgoing_data_but_not_the_new_slot_index(self):
        changed = self.edit()
        before = self.pad.config_state()
        ack = self.protocol.ask(0xa2, 11, bytes([2]))
        self.assertEqual(ack, bytes([2]) + before[1:])
        self.assertEqual(self.protocol.slot(), 0)
        self.pad.run_tasks()
        self.assertEqual(self.protocol.slot(), 2)
        self.assertEqual(self.protocol.read_ram(1)[2:], changed[1][2:])
        for ram in (4, 5, 6):
            self.assertEqual(self.protocol.read_ram(ram), self.initial[ram])
        self.pad.power_cycle()
        self.assertEqual(self.protocol.slot(), 0)
        self.assertEqual(self.read(), changed)

    def test_save_and_next_switch_persist_the_active_slot(self):
        self.protocol.ask(0xa2, 11, bytes([1]))
        self.pad.run_tasks()
        self.protocol.save_slot(1)
        self.pad.run_tasks()
        self.pad.power_cycle()
        self.assertEqual(self.protocol.slot(), 1)
        self.protocol.ask(0xa2, 11, bytes([2]))
        self.protocol.ask(0xa2, 11, bytes([3]))
        self.pad.run_tasks()
        self.assertEqual(self.protocol.slot(), 3)
        self.pad.power_cycle()
        self.assertEqual(self.protocol.slot(), 2)

    def test_pending_save_runs_after_switches_when_both_are_queued(self):
        self.protocol.save_slot(0)
        self.protocol.ask(0xa2, 11, bytes([1]))
        # A2 compares against the still-active slot, ignoring this request.
        self.protocol.ask(0xa2, 11, bytes([0]))
        self.pad.run_tasks()
        self.assertEqual(self.protocol.slot(), 1)
        self.pad.power_cycle()
        self.assertEqual(self.protocol.slot(), 1)

    def test_changed_then_reverted_mapping_still_creates_a_stored_record(self):
        p = self.protocol
        crc = p.config_state()[1]
        for data in (gpa6_profile.timing(self.initial[5], double_ms=480), self.initial[5]):
            p.write_ram(5, data, expected=p.ram_info(5))
        p.ask(0xa2, 11, bytes([1]))
        self.pad.run_tasks()
        self.assertEqual(p.config_state()[1], crc)

    def test_default_dispatch_runs_tasks_even_with_lost_replies(self):
        self.pad.auto_advance = True
        changed = self.edit()
        self.pad.faults[0xa7] = deque(["drop"])
        with self.assertRaises(gpa6.ReplyTimeout):
            self.protocol.save_slot(0)
        self.pad.power_cycle()
        self.assertEqual(self.read(), changed)
        self.pad.faults[0xa2] = deque(["drop"])
        with self.assertRaises(gpa6.ReplyTimeout):
            self.protocol.select_slot(3)
        self.assertEqual(self.protocol.slot(), 3)


if __name__ == "__main__":
    unittest.main()
