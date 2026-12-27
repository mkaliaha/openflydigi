#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""User directory migration with private XDG roots and no hardware."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flydigi import dsmode, prefs, xhaptics_desktop, xhaptics_diagnostics, xhaptics_profiles
from flydigi.storage import files, gpa6_packages, paths, trigger_tuning


GAME = {"id": 42, "isVibration": True}
OPT_OUT = b'{"games":{"42":{"auto":false}}}'
PAD = "uid:" + "ab" * 13


class UserPaths(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.config = self.home / "config"
        self.state = self.home / "state"
        self.data = self.home / "data"
        env = patch.dict(os.environ, HOME=tmp.name, XDG_CONFIG_HOME=str(self.config),
                         XDG_STATE_HOME=str(self.state), XDG_DATA_HOME=str(self.data))
        env.start()
        self.addCleanup(env.stop)

    def test_fresh_home_and_empty_overrides(self):
        with patch.dict(os.environ, XDG_CONFIG_HOME="", XDG_STATE_HOME="", XDG_DATA_HOME=""):
            self.assertEqual(Path(prefs.Prefs().path), self.home / ".config/openflydigi/games.json")
            self.assertEqual(Path(dsmode.log_path()), self.home / ".local/state/openflydigi/ds5-relay.log")
            self.assertEqual(paths.data_dir(), self.home / ".local/share/openflydigi")
        self.assertEqual(gpa6_packages.folder("apex6", "profiles"),
                         self.data / "openflydigi/apex6/profiles")
        self.assertEqual(trigger_tuning.path(), self.config / "openflydigi/apex5-triggers.json")
        self.assertEqual(xhaptics_profiles.directory(), self.config / "openflydigi/xhaptics")
        self.assertEqual(xhaptics_diagnostics.directory(), self.state / "openflydigi/xhaptics")
        self.assertEqual(list(self.home.iterdir()), [])

    def test_migrate_into_existing_qt_directory(self):
        old = self.config / "flydigi"
        new = self.config / "openflydigi"
        qt = new / "openflydigi.conf"
        files.write_atomic(qt, b"[desktop]\nkeepInTray=true\n")
        profile = b'{"version":1,"name":"Custom","settings":{"autoGain":{"enabled":false}}}'
        previous = {
            "games.json": OPT_OUT, "games.json.lock": b"",
            "apex5-triggers.json": b'{"version":1,"r2_delay_ms":47,"effects":{}}',
            "apex5-triggers.json.lock": b"", "xhaptics/.lock": b"",
            "xhaptics/global.json": profile, "xhaptics/auto.json": json.dumps({PAD: ["42"]}).encode(),
            "xhaptics/racing.json": b"{}", "xhaptics/games/42.json": profile,
            "xhaptics/custom/custom.json": profile, "xhaptics/saved/custom.json": profile,
        }
        for name, raw in previous.items():
            files.write_atomic(old / name, raw)
        self.assertTrue(prefs.Prefs(self.home / "explicit.json").auto(GAME))
        self.assertTrue((old / "games.json").exists())
        settings = prefs.Prefs()
        self.assertIsNone(settings.error)
        self.assertFalse(settings.auto(GAME))
        self.assertFalse(settings.changed())
        self.assertFalse(old.exists())
        self.assertEqual(qt.read_bytes(), b"[desktop]\nkeepInTray=true\n")
        for name, raw in previous.items():
            self.assertEqual((new / name).read_bytes(), raw)
        self.assertEqual(trigger_tuning.load().r2_delay_ms, 47)
        self.assertEqual(xhaptics_desktop.automatic(), {PAD: ["42"]})
        self.assertEqual(xhaptics_profiles.inventory()["saved"], ["Custom"])
        settings.set_primary_pad(PAD)
        settings.save()
        self.assertEqual(prefs.Prefs().primary_pad(), PAD)
        self.assertFalse(old.exists())

    def test_conflicts_and_unrelated_files_survive(self):
        old = self.config / "flydigi"
        new = self.config / "openflydigi"
        files.write_atomic(old / "games.json", b"{}")
        files.write_atomic(new / "games.json", OPT_OUT)
        files.write_atomic(old / "xhaptics/saved/a.json", b"old")
        files.write_atomic(new / "xhaptics/saved/a.json", b"new")
        files.write_atomic(old / "xhaptics/saved/b.json", b"second")
        files.write_atomic(old / "other.json", b"unrelated")
        files.write_atomic(old / "xhaptics/saved/notes.txt", b"keep")
        self.assertEqual(xhaptics_profiles.directory(), new / "xhaptics")
        self.assertFalse(prefs.Prefs().auto(GAME))
        self.assertEqual((old / "games.json").read_bytes(), b"{}")
        self.assertEqual((new / "xhaptics/saved/a.json").read_bytes(), b"new")
        self.assertEqual((old / "xhaptics/saved/a.json").read_bytes(), b"old")
        self.assertEqual((new / "xhaptics/saved/b.json").read_bytes(), b"second")
        self.assertEqual((old / "other.json").read_bytes(), b"unrelated")
        self.assertEqual((old / "xhaptics/saved/notes.txt").read_bytes(), b"keep")

    def test_migration_error_blocks_auto_and_save_until_retry(self):
        old = self.config / "flydigi/games.json"
        files.write_atomic(old, OPT_OUT)
        with patch("os.link", side_effect=PermissionError("read-only")):
            settings = prefs.Prefs()
            self.assertIsInstance(settings.error, PermissionError)
            self.assertFalse(settings.auto(GAME))
            settings.set_primary_pad(PAD)
            with self.assertRaises(PermissionError):
                settings.save()
        self.assertEqual(old.read_bytes(), OPT_OUT)
        self.assertFalse(Path(settings.path).exists())
        recovered = prefs.Prefs()
        self.assertIsNone(recovered.error)
        self.assertFalse(recovered.auto(GAME))
        self.assertIsNone(recovered.primary_pad())

    def test_relay_logs_keep_existing_diagnostics(self):
        old = self.state / "flydigi"
        new = self.state / "openflydigi"
        files.write_atomic(new / "xhaptics/latest.json", b"diagnostics")
        files.write_atomic(old / "ds5-relay.log", b"old log\n")
        name = f"ds5-relay-{PAD[4:]}.log"
        files.write_atomic(old / name, b"controller log")
        files.write_atomic(old / "ds5-relay-not-a-uuid.log", b"other")
        self.assertEqual(dsmode.tail(), ["old log"])
        self.assertEqual(Path(dsmode.log_path(PAD)), new / name)
        self.assertEqual((new / name).read_bytes(), b"controller log")
        self.assertEqual((new / "xhaptics/latest.json").read_bytes(), b"diagnostics")
        self.assertEqual((old / "ds5-relay-not-a-uuid.log").read_bytes(), b"other")

    def test_unavailable_old_log_does_not_block_new_diagnostics(self):
        source = self.state / "flydigi/ds5-relay.log"
        files.write_atomic(source, b"previous")
        with patch("os.link", side_effect=PermissionError("read-only")), self.assertLogs(paths.__name__):
            self.assertEqual(xhaptics_diagnostics.directory(), self.state / "openflydigi/xhaptics")
        self.assertEqual(source.read_bytes(), b"previous")
        self.assertEqual(Path(dsmode.log_path()), self.state / "openflydigi/ds5-relay.log")

    def test_imports_are_read_only_and_concurrent_first_use_keeps_opt_out(self):
        old = self.config / "flydigi/games.json"
        files.write_atomic(old, OPT_OUT)
        command = [sys.executable, "-c", """
from flydigi import dsmode, prefs, xhaptics_profiles
print("ready", flush=True)
input()
settings = prefs.Prefs()
assert settings.error is None and not settings.auto({"id": 42, "isVibration": True})
"""]
        workers = [subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE) for _ in range(3)]
        for worker in workers:
            self.addCleanup(worker.kill)
            self.addCleanup(worker.stdout.close)
            self.addCleanup(worker.stdin.close)
        for worker in workers:
            self.assertEqual(worker.stdout.readline(), b"ready\n")
        self.assertTrue(old.exists())
        for worker in workers:
            worker.stdin.write(b"\n")
            worker.stdin.close()
        for worker in workers:
            self.assertEqual(worker.wait(timeout=10), 0)
        self.assertFalse(old.exists())
        self.assertEqual((self.config / "openflydigi/games.json").read_bytes(), OPT_OUT)


if __name__ == "__main__":
    unittest.main()
