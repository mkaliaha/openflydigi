#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Verify game package selection and refresh without using Flydigi data."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from flydigi import xhaptics_profiles as profiles
from flydigi import games, xhaptics_games as audio, xhaptics_presets as presets  # noqa: E402


class GamePackages(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        config = patch.object(profiles, "directory", return_value=Path(tmp.name, "config"))
        config.start()
        self.addCleanup(config.stop)
        data = patch.object(games, "DATA_DIR", Path(tmp.name))
        data.start()
        self.addCleanup(data.stop)
        self.config = dict(id="42", schemaVersion=3, runtime={})
        for pair in ("grip", "trigger"):
            module = f"{pair}_dsp"
            source = dict(enabled=True, gain=1, profile=f"{module}/test")
            self.config[pair] = dict(mix={pair: source, "handoverMs": 70, "fusion": {"enabled": False}})
            preset = dict(id="test", module=module, algorithm="hpss-mapper-v2")
            games.write_download(presets.directory() / "dsp_profiles" / module / "test.json",
                                 json.dumps(preset).encode())
        self.default = presets.directory() / "game_profiles/default.json"
        games.write_download(self.default, json.dumps(dict(self.config, id="default")).encode())

    def archive(self, extra=False):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("config.json", json.dumps(self.config))
            if extra:
                archive.writestr("../extra", "bad")
        return buf.getvalue()

    def catalog(self, blob, gid=42):
        digest = hashlib.sha256(blob).hexdigest()
        info = dict(revision="5", sha256=digest, downloadUrl=f"{audio.CDN}{gid}/{digest}/game.zip")
        return dict(gid=gid, enGameName=f"Sample {gid}", processGameName=f"sample{gid}",
                    profilePackagesV1=json.dumps({"realtime-audio": info}))

    def fetch(self, blob, *entries):
        raw = json.dumps(dict(status=0, data=list(entries) or [self.catalog(blob)])).encode()
        with patch("urllib.request.urlopen", return_value=io.BytesIO(raw)) as get:
            packages = audio.catalog(refresh=True)
        get.assert_called_once_with(audio.CATALOG, timeout=30)
        return packages

    def test_select_and_isolate(self):
        blob = self.archive()
        packages = self.fetch(blob, self.catalog(blob), self.catalog(blob, 43), {"profilePackages": "{}"})
        self.assertEqual(len(packages), 2)
        with patch("urllib.request.urlopen") as get:
            for query in ("42", "Sample 42", "SAMPLE42"):
                self.assertEqual(profiles.resolve(query)[0], self.default)
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                profiles.resolve("sample")
            with self.assertRaisesRegex(ValueError, "no xHaptics"):
                profiles.resolve("4")
            get.assert_not_called()
        self.assertFalse((games.DATA_DIR / "gamelist.json").exists())

    def test_default_custom_revert(self):
        for gain, custom in ((1, False), (.75, True), (1, False)):
            self.config["grip"]["mix"]["grip"]["gain"] = gain
            blob = self.archive()
            package, = self.fetch(blob)
            with patch("urllib.request.urlopen", return_value=io.BytesIO(blob)):
                self.assertEqual(audio.install(package), ["grip_dsp/test", "trigger_dsp/test"])
            self.assertEqual(package.override.exists(), custom)
            self.assertEqual(profiles.resolve("sample42")[0], package.override if custom else self.default)
            self.assertEqual(json.loads(package.path.read_bytes())["grip"]["mix"]["grip"]["gain"], gain)

    def test_reject_invalid_updates(self):
        original = self.archive()
        package, = self.fetch(original)
        games.write_download(package.override, b"previous")
        def reject(blob, message, digest_of=None):
            p, = self.fetch(digest_of or blob)
            with patch("urllib.request.urlopen", return_value=io.BytesIO(blob)):
                with self.assertRaisesRegex(ValueError, message):
                    audio.install(p)
            self.assertEqual(p.override.read_bytes(), b"previous")

        reject(b"corrupt", "SHA-256", original)
        reject(b"bad zip", "invalid xHaptics")
        reject(self.archive(extra=True), "single bounded")
        self.config["id"] = "23"
        reject(self.archive(), "wrong schema")
        self.config["id"] = "42"
        source = self.config["trigger"]["mix"]["trigger"]
        source["profile"] = "trigger_dsp/../../test"
        reject(self.archive(), "invalid trigger_dsp")
        source["profile"] = "trigger_dsp/unknown"
        reject(self.archive(), "missing trigger_dsp")
        source["gain"] = -1
        reject(self.archive(), "invalid mix")

    def test_bad_catalog_keeps_previous(self):
        blob = self.archive()
        entry = self.catalog(blob)
        previous = self.fetch(blob)
        bad = dict(entry, profilePackagesV1=entry["profilePackagesV1"].replace("https:", "file:"))
        for entries in [(bad,), (entry, entry), ({"profilePackages": "{}"},)]:
            with self.assertRaises(ValueError):
                self.fetch(blob, *entries)
            self.assertEqual(audio.catalog(), previous)

    def racing(self, *, extra=False, version=53, gid="3230"):
        paths = {name: {"file": f"profiles/{name}.json"} for name in ("balanced", "enhanced")}
        slot = dict(defaultProfileId="balanced", profiles=paths)
        manifest = dict(schemaVersion=1, revision="7", gameId=gid, backend="racing-telemetry",
                        adapter=dict(implementation="forza-horizon-v1"), slots=dict(telemetry=slot))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("manifest.json", json.dumps(manifest))
            for name, info in paths.items():
                config = dict(version=version, settings=dict(enable_rpm_haptics=name == "balanced"))
                algorithm = dict(implementation="forza-haptics-v1", config=config)
                archive.writestr(info["file"], json.dumps(dict(schemaVersion=1, algorithm=algorithm)))
            if extra:
                archive.writestr("../extra", "bad")
        blob = buf.getvalue()
        item = dict(revision="7", sha256=hashlib.sha256(blob).hexdigest(),
                    downloadUrl="http://api-web.cdn.flydigi.com/pcspacegame/2026/08/27/" + "a"*32 + ".zip")
        race = dict(gid=3230, enGameName="ForzaHorizon6", isRacingTelemetry=1,
                    profilePackages=json.dumps({"racing-telemetry": item}))
        self.fetch(blob, self.catalog(blob), race)
        return audio.catalog(include_telemetry=True)[1], blob

    def test_racing(self):
        package, blob = self.racing()
        self.assertEqual(package.name, "Forza Horizon 6")
        self.assertEqual(package.path, self.default)
        self.assertTrue(package.url.startswith("https://"))
        self.assertEqual(len(audio.catalog()), 1)
        with patch.object(audio, "_download", return_value=blob):
            self.assertEqual(audio.install_racing(package), ("balanced", "enhanced"))
        previous = package.racing_path.read_bytes()
        self.assertTrue(json.loads(previous)["profiles"]["balanced"]["enable_rpm_haptics"])
        for bad, data in [(package, b"wrong digest"), self.racing(extra=True),
                          self.racing(version=54), self.racing(gid="444")]:
            with patch.object(audio, "_download", return_value=data), self.assertRaises(ValueError):
                audio.install_racing(bad)
            self.assertEqual(package.racing_path.read_bytes(), previous)
            self.assertEqual(package.path, self.default)

    def test_cli(self):
        blob = self.archive()
        catalog = json.dumps(dict(status=0, data=[self.catalog(blob)])).encode()
        for flags, replies, expected in [
            (["--xhaptics-list"], [catalog], "Sample 42"),
            (["--xhaptics-game", "sample42"], [catalog, blob], "shared default"),
        ]:
            with patch("sys.argv", ["fetch-configs", *flags]), patch("sys.stdout", io.StringIO()) as out, \
                    patch("urllib.request.urlopen", side_effect=[io.BytesIO(b) for b in replies]):
                from flydigi.cli.fetch_configs import main
                self.assertEqual(main(flags), 0)
            self.assertIn(expected, out.getvalue())


if __name__ == "__main__":
    unittest.main()
