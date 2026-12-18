#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""CLI contracts, independent of the installed package and real devices."""
import argparse
from importlib import import_module
import runpy
import json
import os
import signal
import subprocess
import tempfile
from unittest.mock import patch
from io import StringIO
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flydigi.cli.common import Context, Effect, register, resolve, run


class Dispatch(unittest.TestCase):
    def setUp(self):
        self.context = Context(StringIO(), StringIO(), StringIO("yes\n"))

    def test_private_host_only_installs_the_daemon_and_its_live_dependencies(self):
        from flydigi.host import commands
        from flydigi.runtime import auto_output
        from flydigi import xhaptics_desktop

        with patch.object(auto_output, "monitor_config", return_value="sample.json"):
            tools = {Path(auto_output.driver_argv({}, route)[1]).name
                     for route in ("monitor", "telemetry", "bespoke")}
        audio = xhaptics_desktop.command("uid:" + "ab" * 16, "default", "1", True, False)
        tools.add(Path(audio[1]).name)
        self.assertEqual(set(commands.HOST_SCRIPTS), tools | {"flydigid", "openflydigi-host"})
        self.assertEqual(set(commands.dependencies(*commands.SCRIPTS)), set(commands.SCRIPTS))
        self.assertEqual(len(commands.INSTALLED), len(set(commands.INSTALLED)))
        self.assertEqual(set(commands.HOST_ACTIONS.values()), {"apex5-setup", "flydigi-ds5"})

    def test_dualsense_commands_share_usbip_checks_and_dispatch(self):
        from flydigi.cli import ds5_usbip

        for name in ("flydigi-ds5", "flydigi-ds5-usbip"):
            main = runpy.run_path(str(ROOT / "tools" / name))["main"]
            self.assertIs(main, ds5_usbip.main)
            with self.subTest(script=name), patch.object(ds5_usbip, "serve", return_value=0) as serve, \
                    patch("os.geteuid", return_value=1000) as geteuid:
                for args in (["--hide-physical"], ["--experimental-apex6"], ["--fusion-triggers"]):
                    self.assertEqual(main(args, self.context), 2)
                geteuid.assert_not_called()
                self.assertEqual(main(["--dump"], self.context), 1)
                self.assertIn("needs root", self.context.stderr.getvalue())
                serve.assert_not_called()
                geteuid.return_value = 0
                self.assertEqual(main(["--motors", "--haptics"], self.context), 0)
                args, _ = serve.call_args.args
                self.assertTrue(args.motors and args.haptics)
                self.assertFalse(args.experimental_apex6)
                self.assertEqual(main(["--experimental-apex6", "--device", "Desk", "--hide-physical"],
                                      self.context), 0)
                args, _ = serve.call_args.args
                self.assertTrue(args.experimental_apex6 and args.hide_physical)
                self.assertEqual(args.device, "Desk")

    def test_setup_switches_rules_only_on_explicit_request(self):
        from flydigi.cli import setup
        from flydigi.host import install, probes, readiness

        action = "use-packaged-rules"
        row = readiness.Check("rules", "udev rules", readiness.FAIL, "override", action)
        with patch.object(probes, "checks", return_value=[row]), patch("os.geteuid", return_value=1000) as uid, \
                patch.object(install, "request_rules") as request, \
                patch.object(install, "use_packaged_rules", return_value="/etc/test.bak") as switch:
            self.assertEqual(setup.main([], self.context), 1)
            self.assertIn("apex5-setup use-packaged-rules", self.context.stdout.getvalue())
            request.assert_not_called()
            request.return_value.returncode = 126
            self.assertEqual(setup.main([action], self.context), 126)
            self.assertEqual(request.call_args.kwargs["action"], action)
            self.assertFalse(request.call_args.kwargs["capture"])
            switch.assert_not_called()
            uid.return_value = 0
            self.assertEqual(setup.main([action], self.context), 0)
            switch.assert_called_once_with()
            self.assertIn("/etc/test.bak", self.context.stdout.getvalue())

    def test_remove_rules_routes_only_the_named_action(self):
        from flydigi.cli import setup
        from flydigi.host import install

        with patch("os.geteuid", return_value=1000) as uid, patch.object(install, "request_rules") as request, \
                patch.object(install, "remove_rules", return_value="/etc/test.rules") as remove:
            self.assertEqual(setup.main(["remove-rules", "/etc/test.rules"], self.context), 2)
            request.assert_not_called()
            request.return_value.returncode = 126
            self.assertEqual(setup.main(["remove-rules"], self.context), 126)
            self.assertEqual(request.call_args.kwargs["action"], "remove-rules")
            remove.assert_not_called()
            uid.return_value = 0
            self.assertEqual(setup.main(["remove-rules"], self.context), 0)
            remove.assert_called_once_with()
            self.assertIn("Removed /etc/test.rules", self.context.stdout.getvalue())

    def test_incomplete_registration_fails_before_handler(self):
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers()
        sub.add_parser("missing")
        sub.add_parser("unsafe").set_defaults(handler=self.fail)
        register(sub.add_parser("safe"), self.fail, Effect.INSPECT)

        def command(argv, context):
            args = parser.parse_args(argv)
            self.assertIs(resolve(parser, args), Effect.INSPECT)
            self.assertEqual(context.prompt("Confirm? "), "yes")
            return 0

        for name in ("missing", "unsafe"):
            self.assertEqual(run([name], self.context, command), 2)
        self.assertIn("missing command handler", self.context.stderr.getvalue())
        self.assertIn("missing command effect", self.context.stderr.getvalue())
        self.assertEqual(run(["safe"], self.context, command), 0)
        self.assertEqual(self.context.stdout.getvalue(), "Confirm? ")

    def test_every_shipped_parser_leaf_declares_a_handler_and_intent(self):
        from flydigi.host.commands import COMMANDS

        class Parsed(Exception):
            pass

        def capture(parser, *args, **kwargs):
            raise Parsed(parser)

        def leaves(parser):
            for action in parser._actions:
                if isinstance(action, argparse._SubParsersAction):
                    for child in action.choices.values():
                        yield from leaves(child)
                    return
            yield parser

        installed = set()
        for item in COMMANDS:
            with self.subTest(script=item.script):
                self.assertNotIn(item.installed, installed)
                installed.add(item.installed)
                adapter = import_module("flydigi.cli." + item.adapter)
                launcher = runpy.run_path(str(ROOT / "tools" / item.script))
                self.assertIs(launcher["main"], adapter.main)
                if item.script == "flydigi-run":
                    # The Steam wrapper passes everything after -- to the game.
                    self.assertIs(adapter.EFFECT, Effect.LIVE)
                    self.assertEqual(adapter.main([], self.context), 1)
                    continue
                with patch.object(argparse.ArgumentParser, "parse_args", capture), \
                        self.assertRaises(Parsed) as stopped:
                    adapter.main(["--help"], self.context)
                root, = stopped.exception.args
                commands = list(leaves(root))
                self.assertTrue(commands)
                for leaf in commands:
                    handler = leaf.get_default("handler")
                    effect = leaf.get_default("effect")
                    self.assertTrue(callable(handler), leaf.prog)
                    self.assertTrue(isinstance(effect, Effect) or callable(effect), leaf.prog)
                    self.assertNotIn("<lambda>", handler.__qualname__, leaf.prog)
                    self.assertIn("usage:", leaf.format_help())

    def test_failed_live_commands_restore_process_handlers(self):
        from flydigi.cli import ds5_usbip, run as launch
        signals = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
        before = tuple(map(signal.getsignal, signals))
        with patch("os.geteuid", return_value=0), patch.object(ds5_usbip, "serve", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                ds5_usbip.main([], self.context)
            self.assertEqual(tuple(map(signal.getsignal, signals)), before)
        with patch.object(launch, "apply_config"), patch("subprocess.Popen") as proc:
            proc.return_value.wait.return_value = 7
            self.assertEqual(launch.main(["Game", "--", "game"], self.context), 7)
            self.assertEqual(tuple(map(signal.getsignal, signals)), before)

    def test_apex_interruption_after_save_is_not_success(self):
        from types import SimpleNamespace
        from flydigi import registry
        from flydigi.cli import apex6
        from flydigi.mock.apex6 import FakeApex6

        pad = FakeApex6()
        send = pad.send

        def interrupt(report, *args, **kwargs):
            result = send(report, *args, **kwargs)
            if report[3] == 0xA7:
                raise KeyboardInterrupt
            return result

        with patch.object(registry, "open_apex6", return_value=(pad, SimpleNamespace(uid=pad.uid))), \
                patch.object(pad, "send", interrupt):
            self.assertEqual(apex6.main(["--experimental", "save"], self.context), 130)
        self.assertEqual(sum(cmd == 0xA7 for cmd, _ in pad.history), 1)
        self.assertIn("unconfirmed", self.context.stderr.getvalue())
        self.assertNotIn("acknowledged", self.context.stdout.getvalue())
        with patch("flydigi.cli.apex6.playback.tone", side_effect=KeyboardInterrupt):
            self.assertEqual(apex6.main(["--experimental", "tone"], self.context), 0)

    def test_gpa6_mismatched_readback_keeps_json_and_fails(self):
        from types import SimpleNamespace
        from flydigi import registry
        from flydigi.cli import apex6
        from flydigi.mock.apex6 import FakeApex6

        pad = FakeApex6()
        result = SimpleNamespace(confirmed=False, observed={"quick_switch": False})
        with patch.object(registry, "open_apex6", return_value=(pad, SimpleNamespace(uid=pad.uid))), \
                patch("flydigi.cli.gpa6.controller.change_setting", return_value=result) as edit:
            args = ["--experimental", "set-setting", "quick_switch", "on"]
            self.assertEqual(apex6.main(args, self.context), 1)
            edit.assert_called_once()
        self.assertEqual(json.loads(self.context.stdout.getvalue()), result.observed)
        self.assertIn("unconfirmed", self.context.stderr.getvalue())

    def test_only_declared_errors_are_process_failures(self):
        def command(argv, context):
            raise ValueError("unconfirmed")

        with self.assertRaises(ValueError):
            run([], self.context, command)
        self.assertEqual(run([], self.context, command, errors=(ValueError,)), 1)
        self.assertEqual(self.context.stderr.getvalue(), "unconfirmed\n")
        self.assertEqual(self.context.stdout.getvalue(), "")


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        home = self.home.name
        bus = Path(home, "devices.json")
        bus.write_text(json.dumps({"hide_real": True, "devices": [
            {"code": "k5", "nickname": "Desk"}, {"kind": "dock"}]}))
        self.env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=home, XDG_CACHE_HOME=home,
                        XDG_DATA_HOME=home, FLYDIGI_MOCK_BUS=str(bus))
        self.context = Context(StringIO(), StringIO(), StringIO("no\n"))

    def launch(self, name, *args, answer=""):
        return subprocess.run([sys.executable, ROOT / "tools" / name, *args],
                              input=answer, text=True, capture_output=True,
                              cwd=self.home.name, env=self.env, timeout=15)

    def test_isolated_mock_and_prompt(self):
        result = self.launch("flydigi-devices", "name", "New", "--device", "Desk", answer="n\n")
        self.assertEqual(result.returncode, 1, result)
        self.assertTrue(result.stdout.endswith("Go ahead? [y/N] nothing sent\n"), result)
        self.assertEqual(result.stderr, "")
        result = self.launch("flydigi-settings", "quick-switch", "off")
        self.assertEqual(result.returncode, 0, result)
        self.assertIn("quick-switch", result.stdout)
        self.assertEqual(result.stderr, "")
        result = self.launch("flydigi-settings", "sleep", "61")
        self.assertEqual(result.returncode, 2, result)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "bad value: invalid value for sleep_minutes\n")

    def test_mapping_launcher_preflight_and_interrupted_prompt(self):
        for args in (["set", "0", "m1", "m1"], ["show", "8"]):
            result = self.launch("flydigi-mapping", *args)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertNotIn("Traceback", result.stderr)
        result = self.launch("flydigi-mapping", "reset", "0", answer="no\n")
        self.assertIn("Type yes to continue: nothing sent", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_legacy_profile_launcher_on_hidden_bus(self):
        file = Path(self.home.name, "raw.bin")
        result = self.launch("flydigi-mapping", "backup", "0", str(file))
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(file.stat().st_size, 840)
        result = self.launch("flydigi-mapping", "rename", "0", "Test", "--save")
        self.assertEqual(result.returncode, 0, result)
        self.assertIn("saved to flash", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_gpa6_json_stays_on_stdout_and_save_is_opt_in(self):
        bus = Path(self.env["FLYDIGI_MOCK_BUS"])
        bus.write_text(json.dumps({"hide_real": True, "devices": [{"code": "k6"}]}))
        result = self.launch("flydigi-apex6", "info")
        self.assertEqual(result.returncode, 0, result)
        self.assertIs(json.loads(result.stdout)["mock"], True)
        self.assertEqual(result.stderr, "")
        result = self.launch("flydigi-apex6", "light", "--save")
        self.assertEqual(result.returncode, 2, result)
        self.assertIn("require --experimental", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_screen_switch_requires_observed_state(self):
        from flydigi import registry, settings
        from flydigi.cli import screen
        from flydigi.mock.pad import FakePad

        for argv in (["on"], ["statusbar", "on"]):
            pad = FakePad()
            with patch.object(registry, "open_pad", return_value=pad), \
                    patch.object(settings, "set_feature", return_value=True) as write:
                self.assertEqual(screen.main([*argv, "--wait", "0.13"], self.context), 1)
                write.assert_called_once()
                self.assertEqual(write.call_args.args[-1], 0.13)
        self.assertIn("unconfirmed", self.context.stderr.getvalue())

    def test_dock_write_rechecks_claim_and_reports_mismatch(self):
        from flydigi import registry
        from flydigi.cli import charger as cli
        from flydigi.mock.dock import FakeDock

        for swapped in (True, False):
            dock = FakeDock()
            uid = "ff" * 13 if swapped else dock.uid.hex()
            with patch.object(registry, "open_verified_legacy", return_value=(dock, {"uid": uid})), \
                    patch.object(dock, "_switch", return_value=dock._reply(18)) as write:
                self.assertEqual(cli.main(["lighting-sync", "off"], self.context), 1)
                self.assertEqual(write.call_count, int(not swapped))
        self.assertIn("lighting-sync is on", self.context.stdout.getvalue())
        self.assertIn("unconfirmed", self.context.stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
