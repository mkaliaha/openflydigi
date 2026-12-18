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
from flydigi import auto_apex6, xhaptics_desktop as desktop, xhaptics_profiles as profiles
from flydigi import games, xhaptics_games as audio, xhaptics_presets as presets  # noqa: E402
from flydigi.storage import files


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
            files.write_atomic(presets.directory() / "dsp_profiles" / module / "test.json",
                                 json.dumps(preset).encode())
        self.default = presets.directory() / "game_profiles/default.json"
        files.write_atomic(self.default, json.dumps(dict(self.config, id="default")).encode())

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
        return dict(gid=gid, isMod=0, enGameName=f"Sample {gid}", processGameName=f"sample{gid}",
                    profilePackagesV1=json.dumps({"realtime-audio": info}))

    def fetch(self, blob, *entries):
        raw = json.dumps(dict(status=0, data=list(entries) or [self.catalog(blob)])).encode()
        with patch.object(audio.downloads, "read", return_value=raw) as get:
            packages = audio.catalog(refresh=True)
        get.assert_called_once_with(f"{games.API_URL}?version={presets.VERSION}", games.MAX_CATALOG,
                                    timeout=30, headers={"appVersion": presets.VERSION,
                                                         "language": "en-US", "Accept-Encoding": "gzip"})
        return packages

    def test_select_and_isolate(self):
        blob = self.archive()
        other = dict(gid=44, isMod=0, enGameName="Other", processGameName="other", profilePackages="{}")
        packages = self.fetch(blob, self.catalog(blob), self.catalog(blob, 43), other)
        self.assertEqual(len(packages), 2)
        with patch.object(audio.downloads, "read") as get:
            for query in ("42", "Sample 42", "SAMPLE42"):
                self.assertEqual(profiles.resolve(query)[0], self.default)
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                profiles.resolve("sample")
            with self.assertRaisesRegex(ValueError, "no xHaptics"):
                profiles.resolve("4")
            get.assert_not_called()
        self.assertFalse((games.DATA_DIR / "gamelist.json").exists())

    def test_aliases_survive_cache_and_respect_other_primary_processes(self):
        blob = self.archive()
        first = dict(self.catalog(blob), processGameNames=["sample42", " Alt.EXE ", "alt", "sample43.exe"])
        second = dict(self.catalog(blob, 43), processGameNames=["sample42", "Sample43"])
        with patch.object(games, "process_index", wraps=games.process_index) as index:
            self.fetch(blob, first, second)
        index.assert_called_once()
        packages = audio.catalog()
        self.assertEqual(packages[0].aliases, ("alt",))
        for alias in ("Alt", "ALT.exe", "sample42", r"C:\Games\alt.EXE", "/games/sample42.exe"):
            self.assertEqual(audio.select(packages, alias).gid, "42")
        self.assertEqual(audio.select(packages, "sample43.exe").gid, "43")
        self.assertEqual(profiles.resolve("alt")[1][-1].name, "42.json")

        # A disabled sibling still owns its primary process.
        engine = auto_apex6.Engine()
        with patch.object(auto_apex6.Scanner, "refresh", return_value={}):
            engine.candidates({"pad": {"42": "audio"}})
        self.assertEqual(engine.index["alt"]["key"], "42")
        self.assertNotIn("sample43", engine.index)
        self.assertNotIn("sample43.exe", engine.index)
        nodes = [{"object.serial": 1, "application.process.binary": r"C:\Games\Alt.exe"},
                 {"object.serial": 2, "application.process.binary": "sample43.exe"},
                 {"object.serial": 3, "application.process.id": 99}]
        with patch.object(auto_apex6.Scanner, "refresh", return_value={99: (engine.index["alt"], 2)}), \
                patch.object(desktop, "playback_nodes", return_value=nodes):
            self.assertEqual(engine.candidates({"pad": {"42": "audio"}}), {("42", "audio"): ["1", "3"]})

    def test_default_custom_revert(self):
        for gain, custom in ((1, False), (.75, True), (1, False)):
            self.config["grip"]["mix"]["grip"]["gain"] = gain
            blob = self.archive()
            package, = self.fetch(blob)
            with patch.object(audio.downloads, "read", return_value=blob):
                self.assertEqual(audio.install(package), ["grip_dsp/test", "trigger_dsp/test"])
            self.assertEqual(package.override.exists(), custom)
            self.assertEqual(profiles.resolve("sample42")[0], package.override if custom else self.default)
            self.assertEqual(json.loads(package.path.read_bytes())["grip"]["mix"]["grip"]["gain"], gain)

    def test_reject_invalid_updates(self):
        original = self.archive()
        package, = self.fetch(original)
        files.write_atomic(package.override, b"previous")
        def reject(blob, message, digest_of=None):
            p, = self.fetch(digest_of or blob)
            with patch.object(audio.downloads, "read", return_value=blob):
                with self.assertRaisesRegex(ValueError, message):
                    audio.install(p)
            self.assertEqual(p.override.read_bytes(), b"previous")

        reject(b"corrupt", "SHA-256", original)
        reject(b"bad zip", "invalid xHaptics")
        reject(self.archive(extra=True), "unexpected xHaptics package contents")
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
        for entries in [(bad,), (entry, entry), (dict(entry, profilePackagesV1=None),)]:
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
        race = dict(gid=3230, isMod=0, enGameName="ForzaHorizon6", processGameName="fh6", isRacingTelemetry=1,
                    profilePackages=json.dumps({"racing-telemetry": item}))
        self.fetch(blob, self.catalog(blob), race)
        return audio.catalog(include_telemetry=True)[1], blob

    def test_racing(self):
        package, blob = self.racing()
        self.assertEqual(package.name, "Forza Horizon 6")
        self.assertEqual(package.path, self.default)
        self.assertTrue(package.url.startswith("https://"))
        self.assertEqual(len(audio.catalog()), 1)
        with patch.object(audio.downloads, "read", return_value=blob):
            self.assertEqual(audio.install_racing(package), ("balanced", "enhanced"))
        previous = package.racing_path.read_bytes()
        self.assertTrue(json.loads(previous)["profiles"]["balanced"]["enable_rpm_haptics"])
        for bad, data in [(package, b"wrong digest"), self.racing(extra=True),
                          self.racing(version=54), self.racing(gid="444")]:
            with patch.object(audio.downloads, "read", return_value=data), self.assertRaises(ValueError):
                audio.install_racing(bad)
            self.assertEqual(package.racing_path.read_bytes(), previous)
            self.assertEqual(package.path, self.default)

    def test_cli(self):
        blob = self.archive()
        entry = dict(self.catalog(blob), processGameNames=["other.exe"])
        catalog = json.dumps(dict(status=0, data=[entry])).encode()
        for flags, replies, expected in [
            (["--xhaptics-list"], [catalog], "Sample 42"),
            (["--xhaptics-game", "sample42"], [catalog, blob], "shared default"),
            (["--xhaptics-game", "other"], [catalog, blob], "shared default"),
        ]:
            with patch("sys.argv", ["fetch-configs", *flags]), patch("sys.stdout", io.StringIO()) as out, \
                    patch("sys.stderr", io.StringIO()) as err, \
                    patch.object(audio.downloads, "read", side_effect=replies):
                from flydigi.cli.fetch_configs import main
                self.assertEqual(main(flags), 0)
            self.assertIn(expected, out.getvalue())
            self.assertEqual(err.getvalue().count(audio.downloads.WARNING), 1)


if __name__ == "__main__":
    unittest.main()
