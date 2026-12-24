#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Private sockets, simulated vhci and isolated helper launch. Never run pkexec."""
from contextlib import contextmanager, nullcontext
import errno
import os
from pathlib import Path
import runpy
import socket
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from flydigi import ds5_session, dsmode, pad_mask, registry, usbip
from flydigi.host import commands, environment, privilege, probes, templates
from tools import privileged


# Exercise the isolated entry point across exec. Simulate elevation and
# the kernel endpoint. All descriptors and peer credentials are real.
CHILD = """
import os, runpy, socket, struct, sys
assert sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
helper, action, *options = sys.argv[1:]
main = runpy.run_path(helper)['main']
assert os.geteuid() != 0
os.environ['PKEXEC_UID'] = str(os.getuid() + int('mismatch' in options))
os.geteuid = lambda: 0
assert not any(k.startswith(('flydigi', 'gui', 'sitecustomize')) for k in sys.modules)
def attach(fd):
    with socket.socket(fileno=os.dup(fd)) as kernel:
        kernel.sendall(struct.pack('>IIIII', 2, 44, 65541, 0, 0) + bytes(28))
    return 3
main.__globals__['_attach'] = attach
main([action])
"""


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("OPENFLYDIGI_ATTACH", None)

    @contextmanager
    def helper(self, mask, *, code=CHILD, desktop=True):
        real = subprocess.Popen
        processes = []

        def start(argv, **kwargs):
            script = Path(argv[-2])
            if environment.APPIMAGE:
                self.assertEqual(script.read_bytes(), Path(privileged.__file__).read_bytes())
            else:
                self.assertEqual(script, ROOT / "tools" / commands.PRIVILEGED)
            self.assertEqual(argv, ["pkexec", "/usr/bin/python3", "-I", "-S", "-B",
                                    str(script), "attach-mask" if mask else "attach"])
            self.assertNotIn("pass_fds", kwargs)
            proc = real([*argv[1:5], "-c", code, *argv[5:]], **kwargs)
            processes.append(proc)
            return proc

        with patch.object(subprocess, "Popen", side_effect=start) as launch:
            try:
                with privilege.attachment(mask, desktop) as result:
                    yield processes[0], result
            finally:
                launch.assert_called_once()
                self.assertIsNotNone(processes[0].returncode)

    def test_isolated_helper_exits_before_unmasked_relay(self):
        with self.helper(False) as (proc, (stream, port, channel)):
            self.assertEqual(proc.poll(), 0)
            self.assertEqual(channel.fileno(), -1)
            self.assertEqual(port, 3)
            self.assertFalse(stream.get_inheritable())
            self.assertEqual(len(stream.recv(48)), 48)
        self.assertEqual(stream.fileno(), -1)

    def test_mask_is_opt_in_and_cannot_reattach(self):
        with self.helper(True, desktop=False) as (proc, (stream, port, channel)):
            self.assertIsNone(proc.poll())
            self.assertEqual(port, 3)
            self.assertEqual(len(stream.recv(48)), 48)
            channel.sendall(b"attach")
            self.assertIn(b"Invalid", channel.recv(128))
            mask = pad_mask.PhysicalMask(channel, lambda _: None)
            with tempfile.TemporaryFile() as f, self.assertRaisesRegex(RuntimeError, "open gamepad"):
                mask.hide(f.fileno())
        self.assertEqual(proc.poll(), 0)

    def test_appimage_copy_is_removed_before_serving(self):
        with patch.object(environment, "APPIMAGE", "/tmp/Game Pad.AppImage"):
            for mask in (False, True):
                with self.helper(mask) as (proc, _):
                    self.assertFalse(Path(proc.args[-2]).parents[1].exists())

    def test_unresolved_target_never_requests_authorization(self):
        with patch.object(registry, "list_devices", return_value=[]), \
                patch.object(privilege, "attachment", side_effect=AssertionError):
            for device in (None, "MissingPad", "uid:" + "ab" * 16):
                with self.subTest(device=device), self.assertRaises(registry.DeviceNotFound):
                    with dsmode.attached(Mock(), Mock(device=device), print):
                        self.fail("no controller to serve")

    def test_cancellation_and_helper_failure(self):
        for status in (126, 127):
            with self.assertRaises(SystemExit) as caught, self.helper(False, code=f"raise SystemExit({status})"):
                self.fail("authorization was cancelled")
            self.assertEqual(caught.exception.code, status)
        with self.assertRaisesRegex(RuntimeError, "did not return"), self.helper(
                False, code="import socket; s=socket.socket(fileno=0); s.send(b'ready'); s.recv(16)"):
            self.fail("missing endpoint")

    def test_peer_must_belong_to_invoking_user(self):
        relay, helper = socket.socketpair(type=socket.SOCK_SEQPACKET)
        with relay, helper:
            proc = subprocess.run([sys.executable, "-ISB", "-c", CHILD, privileged.__file__, "attach", "mismatch"],
                                  stdin=helper.fileno(), capture_output=True, text=True, timeout=5)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("Unexpected relay user", proc.stderr)

    def test_sudo_inheritance_reaps_child_and_never_prompts(self):
        relay, helper = socket.socketpair(type=socket.SOCK_SEQPACKET)
        with relay, helper:
            proc = subprocess.Popen([sys.executable, "-ISB", "-c", CHILD, privileged.__file__, "attach"],
                                    stdin=helper.fileno())
            helper.close()
            os.environ["OPENFLYDIGI_ATTACH"] = f"{relay.detach()}:{proc.pid}"
            with patch.object(privilege, "command", side_effect=AssertionError), \
                    privilege.attachment(False, False) as (stream, port, _):
                self.assertEqual(port, 3)
                with self.assertRaises(ChildProcessError):
                    os.waitpid(proc.pid, os.WNOHANG)
                self.assertEqual(len(stream.recv(48)), 48)
            proc.wait()

    def test_full_session_owns_usb_and_releases_lock_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            selector = "uid:" + "ab" * 13
            args = Mock(hide_physical=False, device=selector, desktop_log=False, motors=True, fusion_triggers=False)
            server = usbip.Server(usbip.Device())
            kernel = []

            def attach(fd):
                kernel.append(socket.socket(fileno=os.dup(fd)))
                return 3

            @contextmanager
            def channel(*args):
                import threading
                user, admin = socket.socketpair(type=socket.SOCK_SEQPACKET)
                with user, admin:
                    thread = threading.Thread(target=privileged._session, args=(admin, b"attach"))
                    thread.start()
                    yield user, lambda: thread.join(2) or int(thread.is_alive())

            with patch.object(privilege, "_channel", channel), patch.object(privileged, "_attach", attach), \
                    patch.object(ds5_session, "_directory", return_value=directory):
                with self.assertRaisesRegex(RuntimeError, "startup failure"):
                    with dsmode.attached(server, args, lambda _: None):
                        self.assertEqual(ds5_session.current(selector)["pid"], os.getpid())
                        self.assertEqual(server.devid, 65541)
                        kernel[0].settimeout(2)
                        kernel[0].sendall(struct.pack(">IIIII", 2, 44, server.devid, 0, 0) + bytes(28))
                        reply = kernel[0].recv(48)
                        self.assertEqual(struct.unpack_from(">III", reply), (4, 44, server.devid))
                        raise RuntimeError("startup failure")
                self.assertFalse(ds5_session.current(selector))
                self.assertTrue(server.worker.done.is_set())
                with kernel[0]:
                    self.assertEqual(kernel[0].recv(1), b"")


class HelperTests(unittest.TestCase):
    def test_catalogue_and_rules_match(self):
        self.assertEqual(privileged.ROOT, ROOT)
        self.assertEqual(privileged.RULE, templates.RULES_NAME)
        self.assertEqual(privileged.BETA_SHA256, probes._BETA_RULES_SHA256)
        self.assertEqual(privileged._rules_data(), Path(environment.RULES_SOURCE).read_bytes())
        self.assertEqual(privileged.LOCAL, Path(environment.RULES_TARGET))
        self.assertEqual(privileged.PACKAGE, Path(environment.PACKAGE_RULES))
        self.assertEqual(privileged.INTERMEDIATE, tuple(map(Path, environment.INTERMEDIATE_RULES)))
        self.assertEqual(privileged.VHCI, Path(usbip.VHCI_SYSFS))
        with self.assertRaises(ValueError), privilege.command("sh"):
            self.fail("arbitrary operation")

    def test_isolated_launchers_delegate_before_importing_the_application(self):
        def check(name, arg, *expected):
            script = ROOT / "tools" / name
            self.assertTrue(script.read_text().startswith("#!/usr/bin/python3 -ISB\n"))
            with patch.object(os, "geteuid", return_value=0), \
                    patch.object(os, "execv", side_effect=SystemExit) as execute, \
                    patch.object(sys, "argv", [str(script), arg]), self.assertRaises(SystemExit):
                runpy.run_path(str(script), run_name="__main__")
            execute.assert_called_once_with("/usr/bin/python3", ["/usr/bin/python3", "-I", "-S", "-B",
                                                                 privileged.__file__, *expected])

        for name in commands.RELAYS:
            check(name, "--help", "sudo-relay", "--help")
        check(commands.SETUP, "--help", "sudo-setup", "--help")
        for action in commands.RULE_ACTIONS:
            check(commands.SETUP, action, action)

    def test_no_relay_without_invoker(self):
        for uid in ("", "0", "-1", "4294967295", "name"):
            with patch.dict(os.environ, SUDO_UID=uid, PKEXEC_UID=""), self.assertRaises(ValueError):
                privileged._caller()

    def test_direct_sudo_drops_all_credentials_before_exec(self):
        user = Mock(pw_uid=1001, pw_gid=1002, pw_name="tester", pw_dir="/home/tester")
        calls = []
        with patch.object(privileged, "_caller", return_value=user), patch.object(os, "fork", return_value=789) as fork, \
                patch.object(os, "initgroups", side_effect=lambda *v: calls.append(v)), \
                patch.object(os, "setgid", side_effect=lambda gid: calls.append(gid)), \
                patch.object(os, "setuid", side_effect=lambda uid: calls.append(uid)), \
                patch.object(os, "getresuid", return_value=(1001,) * 3), \
                patch.object(os, "getresgid", return_value=(1002,) * 3), \
                patch.object(os, "execve", side_effect=SystemExit) as execute:
            for mode in ("--attach", "--motors"):
                calls.clear()
                with self.assertRaises(SystemExit):
                    privileged._bootstrap(commands.RELAY, [mode])
                self.assertEqual(calls, [("tester", 1002), 1002, 1001])
                _, argv, env = execute.call_args.args
                self.assertEqual(argv[-2:], [dsmode.RELAY, mode])
                self.assertNotIn("PYTHONPATH", env)
                if mode == "--attach":
                    fork.assert_not_called()
                    self.assertNotIn("OPENFLYDIGI_ATTACH", env)
                else:
                    self.assertTrue(env["OPENFLYDIGI_ATTACH"].endswith(":789"))

    def test_fixed_vhci_parameters_contention_and_no_port(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(privileged, "VHCI", Path(tmp)), \
                patch.object(subprocess, "run") as run:
            status = Path(tmp, "status")
            status.write_text("hub port sta spd\nss 0000 004 0\nhs 0001 006 3\nhs 0002 004 0\n")
            self.assertEqual(privileged._attach(11), 2)
            self.assertEqual(Path(tmp, "attach").read_text(), "2 11 65540 3")
            run.assert_not_called()
            with patch.object(Path, "write_text", side_effect=[OSError(errno.EBUSY, "busy"), 1]), \
                    patch.object(Path, "read_text", side_effect=["hub\nhs 1 004 0", "hub\nhs 4 004 0"]):
                self.assertEqual(privileged._attach(12), 4)
            status.write_text("hub\nss 0 004 0\n")
            with self.assertRaisesRegex(RuntimeError, "no free hs port"):
                privileged._attach(11)
            with patch.object(privileged, "VHCI", Path(tmp, "absent")), self.assertRaisesRegex(RuntimeError, "modprobe"):
                privileged._attach(11)
            run.assert_called_once_with(("modprobe", "vhci-hcd"), env=privileged.SYSTEM_ENV,
                                        capture_output=True, timeout=30, stdin=subprocess.DEVNULL)

    def test_bad_request_never_attaches(self):
        for request in (b"attach-mask", b"attach" + bytes(64), b"install-rules", b""):
            relay, helper = socket.socketpair(type=socket.SOCK_SEQPACKET)
            with relay, helper, patch.object(privileged, "_attach") as attach:
                if request:
                    relay.sendall(request)
                else:
                    relay.shutdown(socket.SHUT_WR)
                with self.assertRaises(ValueError) if request else nullcontext():
                    privileged._session(helper, b"attach")
                attach.assert_not_called()


if __name__ == "__main__":
    unittest.main()
