#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Exercise the two game clients through the same offline HTTP transport."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flydigi import downloads, forza, game_mods, games, monitor, xhaptics_games as audio, xhaptics_presets as presets
from flydigi.cli import fetch_configs
from flydigi.cli.common import Context
from flydigi.storage import files


def reply(data, status=200, *, transferred=None, error=0):
    """curl writes decoded bytes to stdout and the transfer summary to stderr."""
    size = len(data) if transferred is None else transferred
    report = f"{status} {size}" if not error else f"curl: ({error}) failed\n{status} {size}"
    process = MagicMock(stdout=io.BytesIO(data), stderr=io.BytesIO(report.encode()))
    process.wait.return_value = error
    return process


def catalog(*entries):
    return json.dumps(dict(status=0, data=entries)).encode()


def archive(**members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for key, value in members.items():
            z.writestr(key, value)
    return buffer.getvalue()


MOD = "http://api-web.cdn.flydigi.com/pcspacegame/2026/01/01/" + "a" * 32 + ".zip"
FH5 = dict(id=3, gid=268, isMod=1, enGameName="Forza Horizon 5", processGameName="ForzaHorizon5",
           modName="ForzaDualSense.exe", modDownLoadUrl=MOD)
MONITOR = dict(id=4, gid=42, isMod=1, enGameName="Example", processGameName="example.exe",
               modName="XGameMonitor.exe", modDownLoadUrl="https://tencent-android.cdn.flydigi.com/PC/MOD/1/ok.zip")
DIGEST = "b" * 64
AUDIO = dict(id=5, gid=7, isMod=0, enGameName="", gameName="Audio", processGameName="audio", isRealtimeAudio=1,
             profilePackagesV1={"realtime-audio": dict(revision="1", sha256=DIGEST,
                                       downloadUrl=f"{audio.CDN}7/{DIGEST}/audio.zip")})


class Downloads(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for mock in (patch.object(games, "DATA_DIR", self.root),
                     patch.object(games, "SOURCE_DIR", self.root / "source")):
            mock.start()
            self.addCleanup(mock.stop)
        transport = patch.object(downloads.subprocess, "Popen")
        self.get = transport.start()
        self.addCleanup(transport.stop)
        self.desktop = self.root / "gamelist.json"
        self.engine = presets.directory() / "catalog.json"

    def cli(self, *args, answer=""):
        self.ctx = Context(root=self.root, stdin=io.StringIO(answer), stdout=io.StringIO(), stderr=io.StringIO())
        return fetch_configs.main(args, self.ctx)

    def test_all_mods_requires_confirmation_before_any_download(self):
        for answer in ("", "\n", "no\n", "y\n"):
            with self.subTest(answer=answer):
                self.assertEqual(self.cli("--all-mods", answer=answer), 1)
                self.assertIn(downloads.WARNING, self.ctx.stderr.getvalue())
                self.assertIn("unverified third-party executables", self.ctx.stderr.getvalue())
                self.assertIn("Type yes", self.ctx.stdout.getvalue())
                self.assertIn("cancelled", self.ctx.stderr.getvalue())
        with patch.object(Context, "prompt", side_effect=KeyboardInterrupt):
            self.assertEqual(self.cli("--monitor-configs", "--all-mods"), 1)
        self.get.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_warn_once_per_online_command_and_skip_local_import(self):
        self.assertIn("Flydigi", downloads.WARNING)
        self.assertIn("safe", downloads.WARNING)
        self.assertIn("checksum", downloads.WARNING)
        for flags, data in [((), catalog(MONITOR)), (("--xhaptics-list",), catalog(AUDIO))]:
            self.get.side_effect = [reply(data)]
            self.assertEqual(self.cli(*flags), 0)
            self.assertEqual(self.ctx.stderr.getvalue().count(downloads.WARNING), 1)
            self.assertNotIn(downloads.WARNING, self.ctx.stdout.getvalue())
        with patch.object(presets, "fetch", return_value=self.root):
            self.assertEqual(self.cli("--xhaptics"), 0)
            self.assertIn(downloads.WARNING, self.ctx.stderr.getvalue())
            self.assertEqual(self.cli("--xhaptics", "local.exe"), 0)
            self.assertNotIn(downloads.WARNING, self.ctx.stderr.getvalue())

    def test_request_views_and_offline_caches_are_independent(self):
        # A disabled game can still carry package metadata.
        engine = catalog(AUDIO, dict(AUDIO, gid=9, isRealtimeAudio=0))
        desktop = catalog(FH5, MONITOR)
        self.get.side_effect = [reply(desktop, transferred=80), reply(engine), reply(catalog(MONITOR))]
        self.assertEqual(games.fetch_gamelist(), [FH5, MONITOR])
        self.assertFalse(self.engine.exists())
        self.assertEqual(self.cli("--xhaptics-list"), 0)
        self.assertEqual(self.desktop.read_bytes(), desktop)
        self.assertEqual(games.fetch_gamelist(), [MONITOR])
        self.assertEqual(self.engine.read_bytes(), engine)
        self.assertEqual(games.load(), [MONITOR])
        self.assertEqual([p.name for p in audio.catalog()], ["Audio"])
        requests = [c.args[0] for c in self.get.call_args_list]
        self.assertEqual(len(requests), 3)
        for req, version, app, lang in zip(requests, ("0", presets.VERSION, "0"),
                                          (games.DESKTOP_VERSION, presets.VERSION, games.DESKTOP_VERSION),
                                          ("en", "en-US", "en")):
            self.assertEqual(req[-1], games.API_URL + "?version=" + version)
            self.assertIn(f"appVersion: {app}", req)
            self.assertIn(f"language: {lang}", req)
            self.assertIn("Accept-Encoding: gzip", req)
            self.assertIn("--compressed", req)

    def test_failed_updates_keep_both_caches(self):
        self.get.side_effect = [reply(catalog(MONITOR)), reply(catalog(AUDIO))]
        games.fetch_gamelist()
        audio.catalog(refresh=True)
        unknown = dict(MONITOR, processGameNames="invalid")
        invalid = [b"{", b'{"data":[]}', b'{"status":1,"data":[]}', catalog(),
                   catalog(MONITOR, MONITOR), catalog(unknown),
                   catalog(dict(MONITOR, processGameNames=["example", None])),
                   catalog(dict(MONITOR, processGameNames=[False])),
                   catalog(dict(MONITOR, isVibration=True, vibParams="bad")),
                   catalog(dict(MONITOR, id=False)), b'{"status":0,"data":[],"data":[]}']
        for raw in invalid:
            with self.subTest(raw=raw):
                self.get.side_effect = [reply(raw)]
                with self.assertRaises(ValueError):
                    games.fetch_gamelist()
        racing = dict(FH5, isMod=0, isRacingTelemetry=1, profilePackages={"racing-telemetry": {}})
        for raw in (catalog(AUDIO, racing), catalog(dict(AUDIO, processGameNames=[None]))):
            self.get.side_effect = [reply(raw)]
            with self.assertRaises(ValueError):
                audio.catalog(refresh=True)
        self.assertEqual(self.desktop.read_bytes(), catalog(MONITOR))
        self.assertEqual(self.engine.read_bytes(), catalog(AUDIO))

    def test_failed_atomic_replace_preserves_original_and_removes_temporary_file(self):
        files.write_atomic(self.desktop, catalog(MONITOR))
        with patch.object(files.os, "replace", side_effect=OSError("rename failed")):
            with self.assertRaisesRegex(OSError, "rename failed"):
                files.write_atomic(self.desktop, catalog(FH5))
        self.assertEqual(list(self.root.iterdir()), [self.desktop])
        self.assertEqual(games.load(), [MONITOR])

    def test_swapped_responses_keep_old_caches_readable_offline(self):
        # A previous headerless Engine download may contain desktop routes.
        old_engine = catalog(MONITOR, AUDIO)
        files.write_atomic(self.desktop, catalog(FH5))
        files.write_atomic(self.engine, old_engine)
        self.get.side_effect = [reply(catalog(AUDIO)), reply(old_engine)]
        with self.assertRaisesRegex(ValueError, "Space Station"):
            games.fetch_gamelist()
        with self.assertRaisesRegex(ValueError, "Flydigi Engine"):
            audio.catalog(refresh=True)
        self.assertEqual(games.load(), [FH5])
        self.assertEqual(self.engine.read_bytes(), old_engine)
        self.assertEqual([p.gid for p in audio.catalog()], ["7"])
        self.engine.unlink()
        self.assertEqual(audio.catalog(), [])
        self.assertEqual(self.get.call_count, 2)

    def test_transport_limits_and_redirects(self):
        for url in ("http://api.flydigi.com/list", "file:///tmp/archive.zip",
                    "https://api.flydigi.com.example.org/list", "https://api.flydigi.com@other.org/list"):
            with self.assertRaises(ValueError):
                downloads.read(url, 100)
        self.get.assert_not_called()
        oversized = reply(b"x" * 200, transferred=20)
        for response in [oversized, reply(b"x", transferred=101), reply(b"x", error=18),
                         reply(b"x", status=206), reply(b"x", status=302), reply(b"x", status=301)]:
            self.get.return_value = response
            with self.assertRaises(ValueError):
                downloads.read(games.API_URL, 100)
        self.assertEqual(oversized.stdout.tell(), 101)
        oversized.kill.assert_called_once()
        cmd = self.get.call_args.args[0]
        self.assertEqual(cmd[:2], ["curl", "--disable"])
        self.assertEqual(cmd[cmd.index("--proto") + 1], "=https")
        self.assertEqual(cmd[cmd.index("--max-filesize") + 1], "100")
        self.assertIn("--globoff", cmd)
        self.assertFalse({"--location", "-L", "--insecure", "-k"} & set(cmd))

    def test_slow_transfers_have_no_total_deadline_and_stalls_preserve_cache(self):
        files.write_atomic(self.desktop, catalog(MONITOR))
        self.get.return_value = reply(catalog(FH5), error=28)
        with self.assertRaisesRegex(ValueError, r"curl: \(28\)"):
            games.fetch_gamelist(timeout=7)
        self.assertEqual(games.load(), [MONITOR])
        cmd = self.get.call_args.args[0]
        self.assertFalse({"--max-time", "-m"} & set(cmd))
        self.assertEqual(cmd[cmd.index("--connect-timeout") + 1], "7")
        self.assertEqual(cmd[cmd.index("--speed-time") + 1], "7")
        self.assertEqual(cmd[cmd.index("--speed-limit") + 1], "1")

    def test_range_requires_partial_response(self):
        from flydigi import screen_stock
        self.get.side_effect = [reply(b"abc"), reply(b"abc", status=206)]
        with self.assertRaisesRegex(ValueError, "HTTP status 200"):
            downloads.read(screen_stock.INSTALLER, 3, partial=True)
        self.assertEqual(downloads.read(screen_stock.INSTALLER, 3, partial=True), b"abc")
        cmd = self.get.call_args.args[0]
        self.assertEqual(cmd[cmd.index("--range") + 1], "0-2")
        self.assertNotIn("--compressed", cmd)

    def test_missing_curl_leaves_cached_lists_usable(self):
        files.write_atomic(self.desktop, catalog(MONITOR))
        files.write_atomic(self.engine, catalog(AUDIO))
        self.get.side_effect = FileNotFoundError()
        self.assertEqual(self.cli(), 1)
        self.assertIn("Install curl", self.ctx.stderr.getvalue())
        self.assertEqual(self.cli("--xhaptics-list"), 1)
        self.assertIn("Install curl", self.ctx.stderr.getvalue())
        self.assertEqual(games.load(), [MONITOR])
        self.assertEqual([p.gid for p in audio.catalog()], ["7"])
        self.assertEqual(self.get.call_count, 2)

    def test_desktop_cli_checks_and_installs_only_json(self):
        rules = (Path(__file__).parent / "fixtures/synthetic-forza.json").read_bytes()
        config = b'\xef\xbb\xbf{"process_name":"Example","vDefines":[{"offset":[0,1]}],"vFilters":[],}'
        self.get.side_effect = [
            reply(catalog(FH5, MONITOR)), reply(archive(**{"x/config.default.json": rules})),
            reply(archive(**{"mod/configs/example.json": config, "mod/helper.exe": b"unused"}))]
        self.assertEqual(self.cli("--monitor-configs"), 0)
        self.assertNotIn("Type yes", self.ctx.stdout.getvalue())
        self.assertEqual(self.ctx.stderr.getvalue().count(downloads.WARNING), 1)
        self.assertEqual((self.root / "configs/forza.json").read_bytes(), rules)
        self.assertEqual((self.root / "configs/monitor/example.json").read_bytes(), config)
        self.assertFalse(list(self.root.rglob("*.exe")))
        self.assertFalse(self.engine.exists())
        self.assertEqual([c.args[0][-1] for c in self.get.call_args_list[1:]],
                         [MOD.replace("http:", "https:"), MONITOR["modDownLoadUrl"]])

    def test_combined_download_reuses_each_archive(self):
        rules = (Path(__file__).parent / "fixtures/synthetic-forza.json").read_bytes()
        config = b'{"process_name":"example.exe","vDefines":[{"offset":[1]}],"vFilters":[]}'
        forza = archive(**{"config.default.json": rules})
        monitor = archive(**{"x/configs/Example.json": config})
        self.get.side_effect = [reply(catalog(FH5, MONITOR)), reply(forza), reply(monitor)]
        with patch.multiple(game_mods.environment, PACKAGED=False, APPIMAGE=False):
            self.assertEqual(self.cli("--monitor-configs", "--all-mods", answer="yes\n"), 0)
        self.assertEqual(self.get.call_count, 3)
        self.assertEqual((self.root / "mods/003_Forza_Horizon_5.zip").read_bytes(), forza)
        self.assertEqual((self.root / "mods/004_Example.zip").read_bytes(), monitor)
        self.assertEqual((self.root / "configs/forza.json").read_bytes(), rules)
        self.assertEqual((self.root / "configs/monitor/Example.json").read_bytes(), config)

    def test_installed_downloads_use_user_data_and_continue_after_failure(self):
        payload = archive(data="ok")
        for packaged, appimage in [(True, None), (False, "/tmp/OpenFlydigi.AppImage")]:
            dest = self.root / ("package" if packaged else "appimage")
            with self.subTest(dest=dest), patch.object(games, "DATA_DIR", dest), \
                    patch.multiple(game_mods.environment, PACKAGED=packaged, APPIMAGE=appimage):
                self.get.side_effect = [reply(catalog(FH5, MONITOR)), reply(b"broken"), reply(payload)]
                self.assertEqual(self.cli("--all-mods", answer="yes\n"), 1)
                self.assertIn("Forza Horizon 5", self.ctx.stdout.getvalue())
                self.assertNotIn("Forza mod not listed", self.ctx.stdout.getvalue())
                self.assertIn(f"1 archives -> {dest / 'mods'}", self.ctx.stdout.getvalue())
                self.assertEqual((dest / "mods/004_Example.zip").read_bytes(), payload)
                self.assertFalse((self.root / "mods").exists())

    def test_default_fetch_uses_only_horizon_5_for_shared_rules(self):
        other = dict(FH5, id=6, gid=3230, enGameName="Forza Horizon 6", modDownLoadUrl=MONITOR["modDownLoadUrl"])
        config = (Path(__file__).parent / "fixtures/synthetic-forza.json").read_bytes()
        self.get.side_effect = [reply(catalog(other, MONITOR, FH5)), reply(archive(**{"config.default.json": config}))]
        self.assertEqual(self.cli(), 0)
        self.assertEqual(self.get.call_count, 2)
        self.assertEqual(self.get.call_args.args[0][-1], MOD.replace("http:", "https:"))
        self.assertEqual((self.root / "configs/forza.json").read_bytes(), config)

    def test_mismatched_monitor_process_keeps_previous_config(self):
        path = self.root / "configs/monitor/example.json"
        files.write_atomic(path, b"old")
        wrong = b'{"process_name":"other","vDefines":[{"offset":[1]}],"vFilters":[]}'
        self.get.side_effect = [reply(archive(**{"x/configs/example.json": wrong}))]
        with self.assertRaisesRegex(ValueError, "mismatched"):
            game_mods.fetch(MONITOR)
        self.assertEqual(path.read_bytes(), b"old")

    def test_monitor_match_type_from_download_to_playback(self):
        defines = [dict(name="speed", offset=[0]), dict(name="gear", offset=[1])]
        items = [dict(use_define="speed", op=">", value=0), dict(use_define="gear", op="=", value=2)]
        for mode, expected in [({}, False), (dict(match_type="and"), False), (dict(match_type="or"), True)]:
            with self.subTest(mode=mode):
                rule = dict(vCondition=dict(items=items, **mode))
                config = dict(process_name="example", vDefines=defines, vFilters=[rule])
                self.get.return_value = reply(archive(**{"x/configs/example.json": json.dumps(config)}))
                path = game_mods.fetch(MONITOR)
                engine = monitor.Engine(monitor.load_config(path), None)
                for speed, gear, match in [(1, 1, expected), (0, 2, expected), (1, 2, True), (0, 1, False)]:
                    engine.values = dict(speed=speed, gear=gear)
                    self.assertEqual(engine.evaluate(["speed", "gear"]), match)

    def test_bad_monitor_rules_keep_working_config(self):
        member = "mod/configs/example.json"
        define = dict(name="ammo", offset=[0, 1])
        item = dict(use_define="ammo", op="=", value=0)
        effect = dict(right=dict(mode=1, param=[10, 20]))
        rule = dict(priority=1, vCondition=dict(items=[item]), trigger=effect,
                    trigger_after=dict(duration=50, trigger=dict(left=None, use_default=True)))
        config = dict(process_name="example", period=50, vDefines=[define], vFilters=[rule])
        previous = json.dumps(config).encode()
        self.get.return_value = reply(archive(**{member: previous}))
        path = game_mods.fetch(MONITOR)
        for change in (dict(period="100"), dict(period=-1), dict(module_name=1),
                       dict(vDefines=[dict(define, offset=["1"])]),
                       dict(vFilters=[dict(rule, priority="2")]),
                       dict(vFilters=[dict(rule, vCondition=dict(items=[item], match_type="xor"))]),
                       dict(vFilters=[dict(rule, vCondition=dict(items=[item], match_type=None))]),
                       dict(vFilters=[dict(rule, vCondition=dict(items=[dict(item, value="bad")]))]),
                       dict(vFilters=[dict(rule, vCondition=dict(items=[None]))]),
                       dict(vFilters=[dict(rule, vCondition=dict(items=[dict(item, op="in", values=1)]))]),
                       dict(vFilters=[dict(rule, vCondition=dict(items=[dict(item, modNum="1")]))]),
                       dict(vFilters=[dict(rule, trigger_after=dict(duration="5", trigger=effect))]),
                       dict(vFilters=[dict(rule, trigger=dict(left=dict(param=["bad"])))]),
                       dict(trigger_default=dict(use_default=True))):
            with self.subTest(change=change):
                raw = json.dumps(dict(config, **change))
                local = self.root / "local.json"
                local.write_text(raw)
                with self.assertRaises(ValueError):
                    monitor.load_config(local)
                self.get.return_value = reply(archive(**{member: raw}))
                with self.assertRaises(ValueError):
                    game_mods.fetch(MONITOR)
                self.assertEqual(path.read_bytes(), previous)

    def test_bad_forza_rules_keep_working_config(self):
        member = "config.default.json"
        previous = (Path(__file__).parent / "fixtures/synthetic-forza.json").read_bytes()
        self.get.return_value = reply(archive(**{member: previous}))
        path = game_mods.fetch(FH5)
        action = json.loads(previous)["actions"][0]
        trigger = action["trigger"]
        for change in (dict(trigger=dict(trigger, side=1)), dict(trigger=dict(trigger, mode="2")),
                       dict(trigger=dict(trigger, params=[3, None])), dict(duration="4"),
                       dict(afterTrigger=dict(trigger, side="unknown")), dict(condition=4),
                       dict(filters=[dict(key=[], changed=True)]),
                       dict(filters=[dict(key="Gear", op="=", value="invalid")])):
            with self.subTest(change=change):
                raw = json.dumps(dict(actions=[dict(action, **change)]))
                local = self.root / "local.json"
                local.write_text(raw)
                with self.assertRaises(ValueError):
                    forza.load_config(local)
                self.get.return_value = reply(archive(**{member: raw}))
                with self.assertRaises(ValueError):
                    game_mods.fetch(FH5)
                self.assertEqual(path.read_bytes(), previous)

    def test_invalid_archive_cannot_replace_rules(self):
        path = self.root / "configs/forza.json"
        files.write_atomic(path, b"old")
        name = "config.default.json"
        for data in [b"broken", archive(other="bad"), archive(**{name: "{"}),
                     archive(**{name: "{}", "x/" + name: "{}"}), archive(**{name: "{}"}),
                     archive(**{name: " " * (game_mods.MAX_CONFIG + 1)})]:
            self.get.side_effect = [reply(data)]
            with self.assertRaises(ValueError):
                game_mods.fetch(FH5)
            self.assertEqual(path.read_bytes(), b"old")
        for url in ["file:///tmp/other.zip", MOD + "?x", MOD.replace("flydigi.com", "flydigi.com.other")]:
            with self.assertRaises(ValueError):
                game_mods.fetch(dict(FH5, modDownLoadUrl=url))
        self.assertEqual(self.get.call_count, 6)

    def test_partial_downloads_are_reported_and_retried(self):
        self.get.side_effect = [reply(catalog(MONITOR)), reply(archive(**{"mod/configs/example.json": "{}"}))]
        self.assertEqual(self.cli("--monitor-configs"), 1)
        self.assertFalse((self.root / "configs").exists())
        mod = self.root / "mods/004_Example.zip"
        files.write_atomic(mod, b"partial")
        blob = archive(data="ok")
        with patch.multiple(game_mods.environment, PACKAGED=False, APPIMAGE=False):
            self.get.side_effect = [reply(catalog(MONITOR)), reply(blob, error=18)]
            self.assertEqual(self.cli("--all-mods", answer="yes\n"), 1)
            self.assertEqual(mod.read_bytes(), b"partial")
            self.get.side_effect = [reply(catalog(MONITOR)), reply(blob), reply(catalog(MONITOR))]
            self.assertEqual(self.cli("--all-mods", answer="yes\n"), 0)
            self.assertEqual(self.cli("--all-mods", answer="yes\n"), 0)
            self.assertEqual(mod.read_bytes(), blob)


if __name__ == "__main__":
    unittest.main()
