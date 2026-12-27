#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Exercise actual D-Bus clients and relay locks on a private session bus.

Run on the host. Pass --distrobox apex-dev to run the second client there.
Only the detector's systemd commands are replaced in this isolated session.
"""
from contextlib import ExitStack
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from flydigi import ds5_session, dsmode, host_client
from flydigi.host import environment, services, templates

BOX = None
FIRST, SECOND = "uid:" + "12" * 13, "uid:" + "34" * 16


def serve(directory, *, short_idle=False):
    import runpy
    if short_idle:
        from flydigi.host import service
        service.IDLE_MS = 500
    ds5_session._directory = lambda: directory
    active = "inactive"

    def systemctl(command, service=None):
        nonlocal active
        if command == "daemon-reload":
            return 0, ""
        assert service == templates.SERVICE
        if short_idle and command == "is-active":
            time.sleep(0.75)
        if command == "is-active":
            return 0, active
        if command in ("start", "stop"):
            active = "active" if command == "start" else "inactive"
        else:
            raise ValueError(command)
        return 0, ""

    services._systemctl = systemctl
    runpy.run_path(str(ROOT / "tools/openflydigi-host"), run_name="__main__")


def claim(directory, selector):
    ds5_session._directory = lambda: directory
    route = ds5_session.LEGACY if selector == FIRST else ds5_session.APEX6
    with ds5_session.claim(selector, route=route) as proxy, ds5_session.controller(
            selector, route=route, motors=True, fusion_triggers=route == ds5_session.APEX6,
            adjustable_triggers=route == ds5_session.LEGACY) as publish:
        proxy.applied("client_pid", os.getpid())
        publish(dict(model="Apex 5" if selector == FIRST else "Apex 6 Pro", nickname="Desk"))
        publish.applied("stats", dict(reports=123, pad=0, iso_urbs=456))
        print("ready", flush=True)
        time.sleep(60)


class HostHelperTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        # apex-dev and the host share /run/user/$UID, independent of /tmp.
        self.directory = Path(stack.enter_context(tempfile.TemporaryDirectory(
            dir=os.environ.get("XDG_RUNTIME_DIR"))))
        self.address = "unix:path=" + str(self.directory / "bus")
        self.env = os.environ.copy()
        self.data = self.directory / "data"
        self.config = self.directory / "config"
        (self.data / "dbus-1/services").mkdir(parents=True)
        stack.enter_context(patch.dict(os.environ, XDG_DATA_HOME=str(self.data),
                                      XDG_CONFIG_HOME=str(self.config)))
        bus = self.process("dbus-daemon", "--session", "--nofork", "--print-address=1",
                           "--address=" + self.address)
        self.assertIn(self.address, bus.stdout.readline())
        stack.enter_context(patch.dict(os.environ, DBUS_SESSION_BUS_ADDRESS=self.address))

    def process(self, *args):
        p = subprocess.Popen(args, cwd=ROOT, stdout=subprocess.PIPE, text=True)
        def finish():
            if p.poll() is None:
                p.terminate()
            p.wait(timeout=5)
            p.stdout.close()
        self.addCleanup(finish)
        return p

    def wait_for_helper(self, service):
        deadline = time.monotonic() + 5
        while True:
            try:
                host_client.info()
                return
            except host_client.MissingHelper:
                if service:
                    self.assertIsNone(service.poll())
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.025)

    def test_sessions_wait_for_slow_dbus_activation(self):
        # A cold start in the emulated Arch guest can take over three seconds.
        command = shlex.join([sys.executable, str(Path(__file__).resolve()), "serve",
                              str(self.directory), "slow-start"])
        activation = self.data / "dbus-1/services" / templates.ACTIVATION_NAME
        activation.write_text(f"[D-BUS Service]\nName={host_client.NAME}\nExec={command}\n")
        with patch.object(ds5_session, "_directory", return_value=self.directory), ds5_session.claim(FIRST):
            self.assertEqual(host_client.sessions()[FIRST]["pid"], os.getpid())

    def test_bus_timeout_identifies_the_call_without_repeating_it(self):
        timeout = subprocess.CompletedProcess([], 1, "", "Call failed: Connection timed out\n")
        with patch.object(subprocess, "run", return_value=timeout) as run:
            with self.assertRaisesRegex(host_client.HelperError, "timed out.*StopRelay"):
                host_client.stop_relay(FIRST)
            run.assert_called_once()

    def test_idle_helper_finishes_the_request_before_exiting(self):
        service = self.process(sys.executable, __file__, "serve", self.directory, "short-idle")
        self.wait_for_helper(service)
        self.assertEqual(host_client.detection(), [False, False])
        self.assertEqual(host_client.sessions(), {})
        self.assertEqual(service.wait(timeout=3), 0)
        with self.assertRaises(host_client.MissingHelper):
            host_client.info()

    def test_legacy_client_only_clears_the_old_default_target_link(self):
        units = self.config / "systemd/user"
        legacy = units / "default.target.wants" / templates.SERVICE
        custom = units / "custom.target.wants" / templates.SERVICE
        for link in (legacy, custom):
            link.parent.mkdir(parents=True)
            link.symlink_to(units / templates.SERVICE)
        (units / templates.SERVICE).write_text(templates.unit_text("python3", "flydigid"))
        service = self.process(sys.executable, __file__, "serve", self.directory)
        self.wait_for_helper(service)
        self.assertEqual(host_client.detection(), [False, True])
        self.assertFalse(host_client.set_login(False))
        self.assertFalse(legacy.is_symlink())
        self.assertTrue(custom.is_symlink())
        self.assertEqual(host_client.detection(), [False, False])

    def test_waiting_proxy_reports_a_failed_controller_until_replacement(self):
        service = self.process(sys.executable, __file__, "serve", self.directory)
        self.wait_for_helper(service)
        with patch.object(ds5_session, "_directory", return_value=self.directory), ds5_session.claim(FIRST) as proxy:
            self.assertNotIn("controller_error", host_client.sessions()[FIRST])
            proxy.applied("controller_error", "Controller exited with status 1.")
            self.assertEqual(host_client.sessions()[FIRST]["controller_error"], "Controller exited with status 1.")
            proxy.applied("client_pid", os.getpid())
            self.assertNotIn("controller_error", host_client.sessions()[FIRST])

    def test_two_clients_share_the_helper(self):
        with self.assertRaises(host_client.MissingHelper):
            host_client.info()
        service = None
        if BOX:
            unit = "openflydigi-test-" + self.directory.name + ".service"
            subprocess.run(["distrobox", "enter", BOX, "--", "systemd-run", "--user", "--collect",
                            "--unit=" + unit, "--setenv=DBUS_SESSION_BUS_ADDRESS=" + self.address,
                            "/usr/bin/python3", str(Path(__file__).resolve()), "serve", self.directory],
                           env=self.env, check=True, timeout=15)
            self.addCleanup(subprocess.run, ["systemctl", "--user", "stop", unit],
                            env=self.env, capture_output=True, timeout=15)
        else:
            service = self.process(sys.executable, __file__, "serve", self.directory)
        self.wait_for_helper(service)
        duplicate = subprocess.run([sys.executable, ROOT / "tools/openflydigi-host"],
                                   capture_output=True, text=True, timeout=5)
        self.assertNotEqual(duplicate.returncode, 0)
        self.assertIn("already owns", duplicate.stderr)
        first = self.process(sys.executable, __file__, "claim", self.directory, FIRST)
        second = self.process(sys.executable, __file__, "claim", self.directory, SECOND)
        for child in (first, second):
            self.assertEqual(child.stdout.readline(), "ready\n")

        sessions = host_client.sessions()
        self.assertEqual(set(sessions), {FIRST, SECOND})
        self.assertTrue(all(session["usb"] for session in sessions.values()))
        self.assertEqual(sessions[FIRST]["pad"]["nickname"], "Desk")
        self.assertFalse(dsmode.state(FIRST, sessions=sessions)["fusion_triggers"])
        self.assertTrue(dsmode.state(SECOND, sessions=sessions)["fusion_triggers"])
        self.assertEqual(sessions[FIRST]["stats"], dict(reports=123, pad=0, iso_urbs=456))
        self.assertEqual(sessions[FIRST]["client_pid"], first.pid)
        self.assertTrue(sessions[FIRST]["adjustable_triggers"])
        self.assertNotIn("adjustable_triggers", sessions[SECOND])
        with patch.object(host_client, "_call", side_effect=host_client.MissingHelper), \
                patch.object(ds5_session, "_directory", return_value=self.directory), \
                patch.object(environment, "is_flatpak", return_value=False):
            self.assertEqual(host_client.sessions(), sessions)
        with self.assertRaisesRegex(host_client.HelperError, "desktop autostart"):
            host_client.set_login(True)
        self.assertEqual(host_client.detection(), [False, False])
        self.assertTrue(host_client.set_detection(True))

        def client(*args):
            cmd = ["python3", "tools/apex5-setup", *args]
            if BOX:
                cmd = ["distrobox", "enter", BOX, "--", "env",
                       "DBUS_SESSION_BUS_ADDRESS=" + self.address, *cmd]
            return subprocess.check_output(cmd, cwd=ROOT,
                                           env=self.env if BOX else None, text=True, timeout=25)

        self.assertIn("stopped", client("stop"))
        self.assertEqual(host_client.detection(), [False, False])
        summary = client("sessions")
        self.assertIn(FIRST + " Desk", summary)
        self.assertIn("triggers=OpenFlydigi adjustable triggers (experimental)", summary)
        client("stop-relay", FIRST)
        first.wait(timeout=1)
        self.assertIsNone(second.poll())
        self.assertEqual(set(host_client.sessions()), {SECOND})
        self.assertTrue(host_client.stop_relay(FIRST))
        with self.assertRaises(ValueError):
            host_client.stop_relay("")
        with self.assertRaisesRegex(host_client.HelperError, "UUID"):
            host_client._call(host_client.INTERFACE, "StopRelay", "s", str(second.pid))
        self.assertTrue(host_client.stop_relay(SECOND))
        self.assertEqual(host_client.sessions(), {})

    def test_install_upgrade_and_remove(self):
        # The private bus really activates the installed host Python. Only
        # systemctl is stubbed so no operation can touch the desktop's units.
        commands = self.directory / "commands"
        commands.mkdir()
        stub = commands / "systemctl"
        stub.write_text('#!/bin/sh\necho "$@" >> "$XDG_CONFIG_HOME/systemctl.log"\n'
                        'if [ "$2" = restart ] && [ -f "$XDG_CONFIG_HOME/fail" ]; then exit 1; fi\n')
        stub.chmod(0o755)
        home = self.directory / "user home"
        home.mkdir()
        env = ["HOME=" + str(home), "DBUS_SESSION_BUS_ADDRESS=" + self.address, "XDG_DATA_HOME=" + str(self.data),
               "XDG_CONFIG_HOME=" + str(self.config), "PATH=" + str(commands) + ":/usr/bin"]

        def cli(command):
            cmd = ["env", *env, "/usr/bin/python3", "tools/apex5-setup", command]
            if BOX:
                cmd = ["distrobox", "enter", BOX, "--", *cmd]
            return subprocess.check_output(cmd, cwd=ROOT, env=self.env, text=True, timeout=25)

        unit_dir = self.config / "systemd/user"
        unit_dir.mkdir(parents=True)
        worker = unit_dir / templates.SERVICE
        worker.write_text("# Generated by flydigi.setup -- legacy unit\n")
        login = unit_dir / "default.target.wants" / templates.SERVICE
        login.parent.mkdir()
        login.symlink_to(worker)
        # Preserve a user's newer downloads when importing an older checkout.
        game_list = self.data / "openflydigi/gamelist.json"
        game_list.parent.mkdir()
        game_list.write_text('{"data": []}')

        cli("install-unit")
        self.assertIn("Reinstall", host_client.info())
        current = home / ".local/lib/openflydigi/current"
        old = current.resolve(strict=True)
        self.assertTrue((current / "tools/flydigid").is_file())
        self.assertTrue((current / "tools/flydigi-apex6").is_file())
        for name in ("xhaptics-render", "libonnxruntime.so.1"):
            if (ROOT / "bin" / name).is_file():
                self.assertTrue((current / "bin" / name).is_file())
        self.assertIn(str(current), worker.read_text())
        self.assertNotIn(str(ROOT), worker.read_text())
        subprocess.run(["systemd-analyze", "--user", "verify", str(worker),
                        str(unit_dir / templates.HELPER_SERVICE)], check=True, timeout=15)
        self.assertTrue(login.exists())
        cli("install-unit")
        self.assertNotEqual(current.resolve(), old)
        self.assertFalse(old.exists())
        self.assertTrue(login.exists())
        actions = (self.config / "systemctl.log").read_text().splitlines()
        self.assertFalse(any(action.startswith(("--user start ", "--user enable ",
                                                "--user disable ")) for action in actions))
        self.assertEqual(game_list.read_text(), '{"data": []}')
        working = current.resolve()
        (self.config / "fail").touch()
        with self.assertRaises(subprocess.CalledProcessError):
            cli("install-unit")
        self.assertEqual(current.resolve(), working)
        self.assertTrue(login.exists())
        self.assertEqual(list(working.parent.glob("runtime-*")), [working])
        (self.config / "fail").unlink()
        cli("remove-unit")
        self.assertFalse(current.exists())
        self.assertFalse(worker.exists())
        self.assertFalse(list((self.data / "dbus-1/services").glob("*.service")))
        self.assertTrue(game_list.exists())

    def test_older_helper_omits_optional_session_fields(self):
        record = {"usb": True, "pid": 42, "motors": True, "logged": False}
        reply = {FIRST: {key: {"data": value} for key, value in record.items()}}
        with patch.object(host_client, "_call", return_value=[reply]):
            session = host_client.sessions()[FIRST]
        self.assertFalse(session["fusion_triggers"])
        self.assertFalse(session["restartable"])
        self.assertNotIn("client_pid", session)
        self.assertEqual(session["pid"], 42)
        with patch.object(ds5_session, "current", return_value=record):
            self.assertEqual(dsmode.state(FIRST), dsmode.state(FIRST.upper(), sessions={FIRST: session}))

    def test_older_helper_requires_matching_apex5_owner_and_client(self):
        record = dict(usb=True, pid=42, client_pid=65, adjustable_triggers=True, restartable=True)
        for pid, client, flatpak, matches in ((42, None, False, True), (42, 65, False, True),
                                              (43, 65, False, False), (42, 66, False, False),
                                              (42, 0, False, False), (42, 65, True, False)):
            fields = {"usb": {"data": True}, "pid": {"data": pid}}
            if client is not None:
                fields["client_pid"] = {"data": client}
            with patch.object(host_client, "_call", return_value=[{FIRST: fields}]), \
                    patch.object(environment, "is_flatpak", return_value=flatpak), \
                    patch.object(ds5_session, "current", return_value=record) as local:
                session = host_client.sessions()[FIRST]
                self.assertEqual("adjustable_triggers" in session, matches)
                self.assertEqual(session["restartable"], matches)
                if flatpak:
                    local.assert_not_called()

    def test_public_v1_status_hides_process_metadata_and_defaults_older_fields(self):
        record = {"usb": True, "pid": 42, "start": 900, "pad": {"model": "Desk", "nickname": None}}
        expected = dict(usb=True, pid=42, native=False, motors=False, logged=False,
                        hide_physical=False, masked=False, fusion_triggers=False,
                        restartable=False, stats={}, pad={"model": "Desk"})
        self.assertEqual(ds5_session.public_status(record), expected)
        with patch.object(ds5_session, "current", return_value=record):
            self.assertEqual(dsmode.state(FIRST), dsmode.state(FIRST, sessions={FIRST: expected}))

    def test_missing_helper_never_falls_back_to_local_sessions_in_flatpak(self):
        with patch.object(host_client, "_call", side_effect=host_client.MissingHelper), \
                patch.object(environment, "is_flatpak", return_value=True), \
                patch.object(ds5_session, "active_sessions") as active, patch.object(dsmode, "stop_pad") as stop:
            with self.assertRaises(host_client.MissingHelper):
                host_client.sessions()
            with self.assertRaises(host_client.MissingHelper):
                host_client.stop_relay(FIRST)
            active.assert_not_called()
            stop.assert_not_called()

    def test_incompatible_version_reports_owners_instructions(self):
        with patch.object(host_client, "_call", return_value=[2, "Update via the package manager."]):
            with self.assertRaisesRegex(host_client.HelperError, "API 2.*package manager"):
                host_client.info()


if __name__ == "__main__":
    if sys.argv[1:2] == ["serve"]:
        if "slow-start" in sys.argv:
            time.sleep(3.5)
        serve(Path(sys.argv[2]), short_idle="short-idle" in sys.argv)
    elif sys.argv[1:2] == ["claim"]:
        claim(Path(sys.argv[2]), sys.argv[3])
    else:
        if "--distrobox" in sys.argv:
            index = sys.argv.index("--distrobox")
            BOX = sys.argv.pop(index + 1)
            sys.argv.pop(index)
        unittest.main()
