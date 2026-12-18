#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Local profile persistence using a synthetic baseline and DSP references."""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from flydigi import games, xhaptics_games, xhaptics_presets, xhaptics_profiles as profiles  # noqa: E402
from flydigi.storage import files


class ProfileFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for mock in (patch.dict(os.environ, XDG_CONFIG_HOME=str(root / "config")),
                     patch.object(games, "DATA_DIR", root / "data")):
            mock.start()
            self.addCleanup(mock.stop)
        dest = xhaptics_presets.directory()
        self.base = dest / "game_profiles/default.json"
        config = dict(id="default", schemaVersion=3, runtime={"gripActiveHoldSec": 900},
                      voiceVad={"enabled": False})
        for pair in ("grip", "trigger"):
            source = dict(enabled=True, gain=.3, profile=f"{pair}_dsp/test")
            config[pair] = dict(mix={pair: source, "handoverMs": 70, "fusion": {"enabled": False}})
            for name in ("test", "alternate"):
                path = dest / "dsp_profiles" / f"{pair}_dsp" / (name + ".json")
                preset = dict(id=name, module=pair + "_dsp", algorithm="hpss-mapper-v2")
                files.write_atomic(path, json.dumps(preset).encode())
        self.original = json.dumps(config).encode()
        files.write_atomic(self.base, self.original)


class ProfileTests(ProfileFixture):
    def cli(self, *args):
        with patch("sys.argv", ["xhaptics-profiles", *args]), patch("sys.stdout", io.StringIO()) as out:
            from flydigi.cli.xhaptics_profiles import main
            self.assertEqual(main(args), 0)
        if out.getvalue():
            return json.loads(out.getvalue())

    def test_inheritance_and_partial_reset(self):
        self.cli("add", "My Game", "--process", "game.exe")
        self.cli("set", "default", "grip.mix.grip.gain=0.5")
        self.cli("set", "my game", "grip.mix.grip.gain=0.5", "runtime.gripActiveHoldSec=30",
                 "trigger.mix.trigger.profile=trigger_dsp/alternate")
        changes = self.cli("show", "My Game", "--overrides")
        self.assertNotIn("grip", changes)
        self.assertEqual(changes["runtime"], {"gripActiveHoldSec": 30})
        self.cli("set", "default", "grip.mix.grip.gain=0.8")
        self.cli("reset", "My Game", "runtime.gripActiveHoldSec")
        effective = self.cli("show", "My Game")
        self.assertEqual(effective["grip"]["mix"]["grip"]["gain"], .8)
        self.assertEqual(effective["runtime"]["gripActiveHoldSec"], 900)
        self.assertEqual(effective["trigger"]["mix"]["trigger"]["profile"], "trigger_dsp/alternate")
        self.assertEqual(self.cli("list")["custom"], [{"name": "My Game", "process": "game.exe"}])
        self.assertEqual(self.base.read_bytes(), self.original)

    def test_snapshot_restores_effective_settings_and_identity(self):
        self.cli("add", "Custom")
        self.cli("set", "default", "grip.mix.handoverMs=11")
        self.cli("set", "Custom", "grip.mix.grip.gain=0")
        before = self.cli("show", "Custom")
        self.cli("save", "Custom", "Quiet")
        self.cli("reset", "Custom")
        self.cli("reset", "default")
        self.assertEqual(self.cli("show", "Custom", "--overrides"), {})
        self.cli("restore", "Custom", "Quiet")
        self.assertEqual(self.cli("show", "Custom"), before)
        self.assertEqual(self.cli("list")["saved"], ["Quiet"])
        self.assertEqual(self.cli("show", "Custom", "--overrides"),
                         {"grip": {"mix": {"grip": {"gain": 0}, "handoverMs": 11}}})
        self.assertEqual(self.cli("show", "default", "--overrides"), {})

    def test_catalog_uses_stable_id_and_download_then_global_then_game(self):
        package = xhaptics_games.Package("42", "Sample Game", "sample.exe", (), "5", "", "")
        data = json.loads(self.original)
        data["id"] = "42"
        data["runtime"]["gripActiveHoldSec"] = 42
        files.write_atomic(package.override, json.dumps(data).encode())
        with patch.object(xhaptics_games, "catalog", return_value=[package]):
            self.assertEqual(profiles.Profile("sample.exe").show()["runtime"]["gripActiveHoldSec"], 42)
            profiles.Profile("default").set({"runtime.gripActiveHoldSec": 15})
            self.assertEqual(profiles.Profile("Sample Game").show()["runtime"]["gripActiveHoldSec"], 15)
            profiles.Profile("42").set({"runtime.gripActiveHoldSec": 20})
            self.assertEqual(profiles.Profile("sample.exe").show()["runtime"]["gripActiveHoldSec"], 20)
            base, layers = profiles.resolve("Sample Game")
            self.assertEqual(base, package.override)
            self.assertEqual(layers[-1].name, "42.json")
            self.assertEqual(profiles.resolve(str(base)), (base, []))
            self.assertEqual(profiles.inventory()["games"], ["42"])

    def test_invalid_edits_and_corrupt_snapshots_leave_current_settings_intact(self):
        scope = profiles.Profile("default")
        scope.set({"grip.mix.grip.gain": .8})
        before = scope.path.read_bytes()
        for change in ({"grip.mix.grip.gain": True}, {"grip.mix.grip.enabled": False},
                       {"runtime.triggerDuckGripPct": 105}, {"runtime.gripActiveHoldSec": 0},
                       {"voiceVad.enabled": "false"}, {"id": 42}, {"runtime.foo": 1},
                       {"grip.mix.grip.profile": "grip_dsp/../test"}, {"grip.mix.grip.gain": float("nan")}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                scope.set(change)
            self.assertEqual(scope.path.read_bytes(), before)
        scope.save("ok")
        (profiles.directory() / "saved/ok.json").write_text('{"version":2,"settings":{}}')
        with self.assertRaises(ValueError):
            scope.restore("ok")
        self.assertEqual(scope.path.read_bytes(), before)
        with patch("os.replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            scope.reset([])
        self.assertEqual(scope.path.read_bytes(), before)

    def test_global_edit_cannot_break_an_existing_game(self):
        profiles.add("Example")
        profiles.Profile("Example").set({"runtime.triggerMixFullPct": 15})
        scope = profiles.Profile("default")
        with self.assertRaisesRegex(ValueError, "conflict with example"):
            scope.set({"runtime.triggerMixStartPct": 20, "runtime.triggerMixFullPct": 40})
        self.assertFalse(scope.path.exists())

    def test_names_and_isolation(self):
        profiles.add("Example")
        for name in ("example", "default", "42", "../escape", "custom.json", ""):
            with self.assertRaises(ValueError):
                profiles.add(name)
        with self.assertRaises(ValueError):
            profiles.Profile("default").save("../outside")
        self.assertFalse((games.DATA_DIR / "gamelist.json").exists())


if __name__ == "__main__":
    unittest.main()
