#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Hardware-free acceptance tests for the experimental GPA6 milestone."""
from collections import deque
import io
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flydigi.cli import apex6
from flydigi.cli.common import Context
from tests.apex6_cli import invoke
from flydigi import device, gpa6, identity, mock, registry, waveform, xhaptics, xhaptics_racing
from flydigi.codecs.gpa6 import profile as gpa6_profile
from flydigi.domain.models import APEX6_PRO_SKUS
from flydigi.drivers import legacy_profiles
from flydigi.mock.apex6 import FakeApex6, build_pad


def pcm(frames, channels=2):
    return b"".join(struct.pack("<" + "h" * channels, *frame) for frame in frames)


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class ProtocolTests(unittest.TestCase):
    def test_native_encoder_fixtures(self):
        fixtures = json.loads((ROOT / "tests/fixtures/apex6-encoder.json").read_text())
        self.assertEqual(len(fixtures["packets"]), 48)
        for case in fixtures["quantizers"]:
            self.assertEqual(gpa6.quantize(case["input"]), case["output"])
        for case in fixtures["packets"]:
            self.assertEqual(gpa6.waveform(*case["channels"], enabled=case["enabled"],
                                          selector=case["selector"]).hex(), case["frame"])

    def test_nonfinite_samples(self):
        for value in (float("nan"), float("inf"), -float("inf")):
            with self.assertRaises(ValueError):
                gpa6.quantize(value)

    def test_disabled_and_uneven_columns(self):
        result = gpa6.waveform([1] * 8, [-1, 1], [0.5], enabled=(False, True, True))
        self.assertEqual(result[5:11], bytes((128, 0, 191, 128, 255, 128)))
        self.assertEqual(result[11:29], bytes([128] * 18))

    def test_descriptor_framing(self):
        for rid, size in ((0, 32), (3, 32), (7, 63), (1, 64)):
            with self.subTest(rid=rid, size=size):
                descriptor = bytes.fromhex("06 a0 ff 09 01 a1 01")
                if rid:
                    descriptor += bytes((0x85, rid))
                descriptor += bytes((0x75, 8, 0x95, size, 0x91, 2, 0x81, 2, 0xc0))
                layout = gpa6.report_layout(descriptor)
                self.assertEqual(layout, gpa6.ReportLayout(rid, size, (rid,)))
                pad = FakeApex6(layout=layout)
                p = gpa6.Protocol(pad)
                self.assertEqual(p.uid(), pad.uid)
                self.assertEqual(len(layout.wrap(gpa6.waveform())), size + 1)
                with waveform.GripSession(pad, experimental=True):
                    pass

    def test_descriptor_rejects_unsafe_layouts(self):
        for descriptor in (b"", bytes.fromhex("06 a0"), bytes.fromhex("fe 00 00"),
                           bytes.fromhex("06 a0 ff 09 01 a1 01 75 08 95 1f 91 02 81 02 c0"),
                           bytes.fromhex("06 a0 ff 09 01 a1 01 75 08 95 20 85 03 91 02 85 04 91 02 81 02 c0")):
            with self.assertRaises(gpa6.ProtocolError):
                gpa6.report_layout(descriptor)

    def test_hidraw_read_keeps_numbered_64_byte_reports(self):
        ctrl = object.__new__(device.Controller)
        ctrl.fd, ctrl.path, ctrl.dialect = 123, "/dev/fake-apex6", "gpa6"
        ctrl._threads, ctrl._depth = threading.RLock(), 0
        ctrl.report_layout = gpa6.ReportLayout(3, 64, (4,))
        body = bytearray(64)
        body[:5] = bytes.fromhex("5a a5 04 01 00")
        body[5:21] = bytes(range(16))
        body[63] = sum(body[2:63]) & 255
        reply = b"\x04" + body
        with patch.object(ctrl, "_drain"), patch.object(ctrl, "_flock"), \
                patch("flydigi.device.fcntl.flock"), \
                patch("flydigi.device.os.write", return_value=65) as write, \
                patch("flydigi.device.os.read", return_value=reply) as read, \
                patch("flydigi.device.select.select", return_value=([123], [], [])):
            self.assertEqual(gpa6.Protocol(ctrl).uid(), bytes(range(16)).hex())
            read.assert_called_once_with(123, 65)
            self.assertEqual(write.call_args.args[1][:4], bytes.fromhex("03 5a a5 04"))
            with self.assertRaises(gpa6.ProtocolError):
                ctrl.send(device.build(0xa4))
            write.return_value = 12
            with self.assertRaisesRegex(OSError, "short HID"):
                gpa6.Protocol(ctrl).write(0x57)
            self.assertEqual(ctrl._depth, 0)

    def test_real_handle_thread_claim_timeout(self):
        ctrl = object.__new__(device.Controller)
        ctrl.fd, ctrl.path = 123, "/dev/fake-apex6"
        ctrl._threads, ctrl._depth = threading.RLock(), 0
        errors = []
        def contender():
            try:
                with ctrl.claim(timeout=0):
                    pass
            except device.DeviceBusy:
                errors.append(True)
        with patch.object(ctrl, "_flock"), patch("flydigi.device.fcntl.flock"):
            with ctrl.claim():
                thread = threading.Thread(target=contender)
                thread.start()
                thread.join(1)
                self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [True])

    def test_request_and_compact_error_ack(self):
        self.assertEqual(gpa6.frame(0x53, bytes.fromhex("01 12 02 40 00")),
                         bytes.fromhex("5a a5 53 07 01 12 02 40 00") + bytes(22) + b"\xaf")
        self.assertEqual(gpa6._payload(bytes.fromhex("5a a5 53 01 00 00 54"), 0x53, 1), b"\x00")
        with self.assertRaises(gpa6.ProtocolError):
            gpa6._payload(bytes.fromhex("5a a5 53 00 00 02 55"), 0x53, 1)

    def test_descriptor_globals_and_collection_order(self):
        # A non-vendor collection precedes the command interface; global push
        # and pop restore the output size after a differently sized input.
        descriptor = bytes.fromhex(
            "05 01 09 05 a1 01 85 01 75 08 95 04 81 02 c0 "
            "06 a0 ff 09 01 a1 01 85 03 75 08 95 20 "
            "a4 85 04 95 40 81 02 b4 91 02 c0")
        self.assertEqual(gpa6.report_layout(descriptor), gpa6.ReportLayout(3, 32, (4,)))

    def test_skus_and_runtime_features(self):
        for sku in gpa6.SKUS:
            for flags in (0, 0x7f, 0x80, 0xff):
                pad = FakeApex6(sku, features=flags)
                self.assertEqual(identity.require(pad, "k6")["code"], "k6")
                self.assertEqual(gpa6.Protocol(pad).info()["haptic_grip"], bool(flags & 128))
                self.assertEqual(len(identity.read_uid(pad)), 32)
                self.assertTrue(identity.name_for(sku).startswith(gpa6.SKUS[sku]))
                with self.assertRaises(identity.WrongDevice):
                    identity.require(pad)
                with self.assertRaises(identity.WrongDevice):
                    identity.require_capability(pad, "adaptive_triggers")

    def test_pro_9086_switch_during_staging_and_stale_save_follow_the_active_slot(self):
        pad = FakeApex6(auto_advance=False)
        pad.main_firmware = 0x9086
        p = gpa6.Protocol(pad)
        original = p.read_ram(5)
        wanted = gpa6_profile.timing(original, double_ms=367)

        def switch():
            state = pad.config_state()
            self.assertEqual(p.ask(0xa2, 11, b"\x01"), b"\x01" + state[1:])
            self.assertEqual(p.slot(), 0)
            self.assertEqual(p.ram_info(5)[0], 0)
            pad.run_tasks()
            self.assertEqual(p.slot(), 1)

        # A physical switch after the final check changes where the commit
        # lands. The mismatched ACK arrives after the mutation.
        with self.assertRaisesRegex(gpa6.ProtocolError, "slot mismatch"):
            p.write_ram(5, wanted, expected=p.ram_info(5), before_commit=switch)
        self.assertEqual(p.read_ram(5), wanted)
        self.assertEqual(pad.configs[0][5], original)
        self.assertEqual(p.ask(0xa7, 1, b"\x01\x00"), b"\x00")
        self.assertEqual(pad.stored_configs[1][5], original)
        pad.run_tasks()
        self.assertEqual(pad.stored_configs[1][5], wanted)
        pad.power_cycle()
        self.assertEqual((p.slot(), p.read_ram(5)), (1, wanted))

    def test_pro_9086_active_overrides_follow_switch_but_only_saved_modes_persist(self):
        pad = FakeApex6()
        pad.main_firmware = 0x9086
        p = gpa6.Protocol(pad)
        original = p.read_ram(6)
        p.grip_stream(True, triggers=True)
        live = bytes.fromhex("02 0300400000000000000000 0300400000000000000000 0240 0240") + bytes(5)
        self.assertEqual(p.read_ram(6), original[:32] + live)
        p.configure_trigger(0, 2, b"\x00\x40\x06")
        changed = p.read_ram(6)
        self.assertNotEqual(changed[:32], original[:32])
        self.assertEqual(changed[32:], live)
        p.ask(0xa2, 11, b"\x01")
        self.assertEqual(p.read_ram(6), original[:32] + live)
        self.assertEqual(pad.trigger_runtime[0], (3, b"\x00\x40"))
        self.assertEqual(pad.runtime[16], (2, b"\x40\x00"))
        p.ask(0xa2, 11, b"\x00")
        self.assertEqual(p.read_ram(6), changed)
        p.save_slot(0)
        pad.power_cycle()
        self.assertEqual(p.read_ram(6), changed[:32] + original[32:])
        self.assertEqual(pad.trigger_runtime[0], (2, b"\x00\x40\x06"))

    def test_apex_motor_refusals_are_specific_to_runtime_and_firmware(self):
        cases = [(150, 0x7010, False, False)]
        for sku in gpa6.SKUS:
            cases.extend([(sku, 0x9041, True, False), (sku, 0x9068, True, True), (sku, 0x9086, True, True)])
        for sku, firmware, refuses_grip, refuses_trigger in cases:
            with self.subTest(sku=sku, firmware=firmware):
                pad = FakeApex6(sku)
                pad.main_firmware = firmware
                p = gpa6.Protocol(pad)
                binding = bytes((0, 64, 6))
                p.configure_trigger(2, 2, binding)
                before = bytes(pad.maps[0])
                p.grip_stream(True, triggers=True, linear_grips=sku in APEX6_PRO_SKUS)
                for side in (0, 1):
                    if refuses_trigger:
                        with self.assertRaisesRegex(gpa6.CommandRejected, "error 1"):
                            p.mode(side, 2, binding)
                        self.assertEqual(pad.trigger_runtime[side], (3, b"\x00\x40"))
                    else:
                        p.mode(side, 2, binding)
                    if sku not in APEX6_PRO_SKUS:
                        continue
                    if refuses_grip:
                        with self.assertRaisesRegex(gpa6.CommandRejected, "error 1"):
                            p.mode(side + 16, 1, b"\x40")
                        if firmware in (0x9068, 0x9086):
                            with self.assertRaisesRegex(gpa6.CommandRejected, "error 1"):
                                p.mode(side + 16, 1, b"\x40\x00")
                        self.assertEqual(pad.runtime[side + 16], (2, b"\x40\x00"))
                    else:
                        p.mode(side + 16, 1, b"\x40")
                self.assertEqual(bytes(pad.maps[0]), before)

    def test_pro_9086_stop_reloads_current_saved_settings_for_addressed_sides(self):
        pad = FakeApex6()
        pad.main_firmware = 0x9086
        p = gpa6.Protocol(pad)
        p.grip_stream(True, triggers=True)
        preset = bytes.fromhex("00 20 55 20")
        p.mode(2, 4, preset)
        scene, binding = bytes(range(10)), bytes((0, 64, 1))
        p.configure_trigger(0, 1, scene)
        p.configure_trigger(1, 2, binding)
        for target, mode, params in ((0, 1, scene), (2, 1, scene), (2, 2, binding), (18, 1, b"\x40")):
            with self.assertRaisesRegex(gpa6.CommandRejected, "error 1"):
                p.mode(target, mode, params)
        self.assertEqual(pad.trigger_runtime, {0: (4, preset), 1: (4, preset)})
        self.assertEqual(pad.runtime, {16: (2, b"\x40\x00"), 17: (2, b"\x40\x00")})
        p.mode(0, 0)
        p.mode(16, 0)
        self.assertEqual(pad.trigger_runtime, {0: (1, scene), 1: (4, preset)})
        self.assertEqual(pad.runtime, {16: (1, b"\x4b"), 17: (2, b"\x40\x00")})
        live = p.read_ram(6)[32:]
        self.assertEqual(live[1:12], bytes(11))
        self.assertEqual(live[12:23], b"\x04" + preset + bytes(6))
        self.assertEqual(live[23:27], b"\0\0\x02\x40")
        p.grip_stream(False)
        self.assertEqual(p.read_ram(6)[32:], b"\x02" + bytes(31))
        self.assertEqual(pad.trigger_runtime, {0: (1, scene), 1: (2, binding)})
        self.assertEqual(pad.runtime, {16: (1, b"\x4b"), 17: (1, b"\x3c")})

    def test_legacy_writes_refused(self):
        pad = FakeApex6()
        with self.assertRaises(ValueError):
            legacy_profiles.apply_config(pad, 0)
        with self.assertRaises(ValueError):
            identity.write_nickname(pad, "unsafe")
        self.assertFalse(pad.history)
        self.assertNotIn("k6", identity.SUPPORTED)

    def test_format_versions_are_not_legacy_profile_versions(self):
        pad = FakeApex6(versions=(65535, 65535, 65535))
        with waveform.GripSession(pad, experimental=True) as session:
            self.assertEqual(session.versions, (65535,) * 3)
        self.assertFalse(any(c in (164, 165, 166, 167, 175) for c, _ in pad.history))

    def test_bad_identity_and_slot_reads(self):
        for command in (1, 4, 7, 0xa1):
            for fault in ("drop", "malformed"):
                pad = FakeApex6()
                pad.faults[command] = deque([fault])
                with self.assertRaises((gpa6.ProtocolError, identity.WrongDevice)):
                    waveform.GripSession(pad, experimental=True).start()
                self.assertFalse(any(c == 0x53 for c, _ in pad.history))
                self.assertIsNone(pad._grip_session)

    def test_mapping_chunk_slot_and_length_checked(self):
        class BadMap(FakeApex6):
            def _reply(self, command, payload, v21=False):
                if command == 0xa3:
                    payload = bytearray(payload)
                    payload[self.bad_offset] ^= 1
                return super()._reply(command, payload, v21)
        for offset in range(8):
            pad = BadMap()
            pad.bad_offset = offset
            with self.assertRaises(gpa6.ProtocolError):
                gpa6.Protocol(pad).motor_map()
            self.assertFalse(any(c == 0x53 for c, _ in pad.history))

    def test_native_lifecycle_fixtures(self):
        fixtures = json.loads((ROOT / "tests/fixtures/apex6-lifecycle.json").read_text())
        for case in fixtures["lifecycle"]:
            with self.subTest(case=case):
                pad = FakeApex6(features=0xf7 if case["linear_grips"] else 0x77)
                if case["fail_write"]:
                    pad.faults[0x53] = deque([None] * (case["fail_write"] - 1) + ["write_error"])
                with patch.object(pad, "send", wraps=pad.send) as send:
                    try:
                        gpa6.Protocol(pad).grip_stream(case["action"] == "setup",
                                                       linear_grips=case["linear_grips"])
                        success = True
                    except OSError:
                        success = False
                self.assertEqual(success, case["success"])
                self.assertEqual([call.args[0][1:].hex() for call in send.call_args_list],
                                 case["frames"])
                self.assertTrue(all(call.kwargs["wait"] == 0 for call in send.call_args_list))

    def test_native_motor_decoder_fixtures(self):
        fixtures = json.loads((ROOT / "tests/fixtures/apex6-lifecycle.json").read_text())
        for case in fixtures["motor_maps"]:
            with self.subTest(mapping=case["mapping"]):
                raw = bytes.fromhex(case["mapping"])
                if case["entries"] is None:
                    with self.assertRaises(gpa6.ProtocolError):
                        gpa6.motor_restore(raw)
                else:
                    self.assertEqual(gpa6.motor_restore(raw), [
                        (e["target"], e["mode"], bytes.fromhex(e["params"])) for e in case["entries"]])

    def test_explicit_motor_configuration_still_checks_ack(self):
        for fault in ("drop", "error", "packet_error", "malformed"):
            pad = FakeApex6()
            pad.faults[0x53] = deque([fault])
            with self.assertRaises(gpa6.ProtocolError):
                gpa6.Protocol(pad).mode(0x12, 0)

    def test_complete_gpa6_restore_fixtures(self):
        fixtures = json.loads((ROOT / "tests/fixtures/apex6-lifecycle.json").read_text())["restore"]
        for case in fixtures["cases"]:
            with self.subTest(case=case):
                pad = FakeApex6()
                pad.maps[0][:] = bytes.fromhex(fixtures["mapping"])
                writes, reads = [], []
                send = pad.send

                def transfer(report, wait=0, until=None):
                    writes.append(report[1:].hex())
                    if len(writes) == case["fail_write"]:
                        raise OSError("HID write failed")
                    if wait:
                        reads.append({"command": report[3], "timeout_ms": round(wait * 1000)})
                        if len(reads) == case["fail_read"]:
                            return []
                    if report[3] == 0xa3:
                        index, width = report[7], case["chunk_size"]
                        chunk = pad.maps[0][index * width:(index + 1) * width]
                        payload = struct.pack("<4BH2B", 0, 0, 6, 0, 64, index, len(chunk)) + chunk
                        return [pad._reply(0xa3, payload, v21=True)]
                    return send(report, wait=wait, until=until)

                with patch.object(pad, "send", side_effect=transfer):
                    try:
                        gpa6.Protocol(pad).restore_motors(linear_grips=case["linear_grips"])
                        success = True
                    except (OSError, gpa6.ProtocolError):
                        success = False
                self.assertEqual(success, case["success"])
                self.assertEqual(writes, case["frames"])
                self.assertEqual(reads, case["reads"])


class RumbleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        directory = patch("flydigi.ds5_session._directory", return_value=Path(tmp.name))
        directory.start()
        self.addCleanup(directory.stop)
        self.pad = FakeApex6()
        self.pad.fd, writer = os.pipe()
        self.addCleanup(os.close, writer)
        self.addCleanup(os.close, self.pad.fd)
        # Keep the fake hidraw opener local to waveform. tempfile also uses os.open.
        opener = patch.object(waveform, "os", wraps=os)
        device_os = opener.start()
        self.addCleanup(opener.stop)
        device_os.O_RDONLY, device_os.O_NONBLOCK = os.O_RDONLY, os.O_NONBLOCK
        self.open = device_os.open
        self.open.side_effect = lambda *a: os.dup(self.pad.fd)
        self.commands = []
        self.status = {
            1: "5aa5fc0801010101000008",
            3: "5aa5fc080103010100000a",
            2: "5aa5fc08010201001f0027",
        }
        send = self.pad.send

        def respond(report, **kwargs):
            if report[3] != 0xfc:
                return send(report, **kwargs)
            op = report[5]
            self.commands.append(report)
            status = bytes.fromhex(self.status[op])
            return [bytes.fromhex("5aa5fc0b00613a00ff01000000a2"), status]

        self.pad.send = respond

    def reader(self):
        return waveform.rumble_reader(self.pad, experimental=True, expected_uid=self.pad.uid)

    def test_reporting_lifetime(self):
        with self.assertRaisesRegex(OSError, "worker failed"):
            with self.reader() as (fd, _):
                self.open.assert_called_once_with(self.pad.path, os.O_RDONLY | os.O_NONBLOCK)
                self.assertNotEqual(fd, self.pad.fd)
                os.fstat(fd)
                with self.assertRaises(device.DeviceBusy), self.reader():
                    self.fail("allowed two readers")
                self.assertEqual(len(self.commands), 2)
                raise OSError("worker failed")
        self.assertEqual(self.commands, [bytes.fromhex(h) + bytes(26) for h in
                                         ("005aa5fc030100", "005aa5fc030302", "005aa5fc030201")])
        with self.assertRaises(OSError):
            os.fstat(fd)

    def test_cli_passes_only_the_reader_and_stops_on_worker_exit(self):
        options = ["-stream", "silence", "-duration", "5s", "-fusion", "preset", "-profile", "grip"]
        argv = ["--experimental", "fusion-preview", "renderer", *options]
        with patch("subprocess.run") as run:
            run.return_value.returncode = 1
            self.assertEqual(invoke(self.pad, *argv), 1)
        fd, = run.call_args.kwargs["pass_fds"]
        self.assertNotEqual(fd, self.pad.fd)
        run.assert_called_once_with(["renderer", *options, "-rumble-fd", str(fd)], pass_fds=(fd,))
        self.assertEqual([c[5] for c in self.commands], [1, 3, 2])

    def test_cli_fusion_game_profile(self):
        from flydigi import games, xhaptics_presets

        with tempfile.TemporaryDirectory() as tmp, patch.object(games, "DATA_DIR", Path(tmp)), \
                patch.dict(os.environ, XDG_CONFIG_HOME=tmp):
            preset = xhaptics_presets.directory() / "game_profiles/default.json"
            preset.parent.mkdir(parents=True)
            preset.write_text("{}")
            custom = Path(tmp) / "custom.json"
            custom.write_text("{}")
            from flydigi import xhaptics_profiles
            xhaptics_profiles.add("Example")
            for flags, expected in (
                (["--stream", "42"], ["-game-profile", str(preset), "-stream", "42"]),
                (["--profile", "default", "--stream", "silence", "--duration", "3s", "--no-voice", "--watch"],
                 ["-game-profile", str(preset), "-stream", "silence", "-settings",
                  str(Path(tmp) / "openflydigi/xhaptics/global.json"), "-duration", "3s", "-no-voice", "-watch"]),
                (["--profile", "Example", "--stream", "9", "--watch"],
                 ["-game-profile", str(preset), "-stream", "9",
                  "-settings", str(Path(tmp) / "openflydigi/xhaptics/global.json"),
                  "-settings", str(Path(tmp) / "openflydigi/xhaptics/custom/example.json"), "-watch"]),
                (["--profile", str(custom), "--stream", "9"],
                 ["-game-profile", str(custom), "-stream", "9", "-dsp-dir", str(preset.parents[1] / "dsp_profiles")]),
            ):
                self.commands.clear()
                argv = ["--experimental", "fusion-preview", *flags, "renderer"]
                with self.subTest(flags=flags), \
                        patch("subprocess.run") as run:
                    run.return_value.returncode = 0
                    self.assertEqual(invoke(self.pad, *argv), 0)
                    fd, = run.call_args.kwargs["pass_fds"]
                    run.assert_called_once_with(["renderer", *expected, "-rumble-fd", str(fd)], pass_fds=(fd,))
                    self.assertEqual([c[5] for c in self.commands], [1, 3, 2])

    def test_cli_fusion_shortcut_and_missing_profile(self):
        from flydigi import games, xhaptics_presets

        argv = ["--experimental", "fusion-play", "--profile", "default", "--stream", "0042"]
        with tempfile.TemporaryDirectory() as tmp, patch.object(games, "DATA_DIR", Path(tmp)), \
                patch.dict(os.environ, XDG_CONFIG_HOME=tmp), patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit):
                invoke(self.pad, *argv, root=Path(tmp))
            self.assertFalse(self.commands)
            preset = xhaptics_presets.directory() / "game_profiles/default.json"
            preset.parent.mkdir(parents=True)
            preset.write_text("{}")
            renderer = Path(tmp) / "bin/xhaptics-render"
            renderer.parent.mkdir()
            renderer.symlink_to(sys.executable)
            with patch.object(xhaptics, "play", return_value=0) as play:
                self.assertEqual(invoke(self.pad, *argv, root=Path(tmp)), 0)
                command = play.call_args.args[2]
                self.assertEqual(command[:-2], [str(renderer), "-game-profile", str(preset), "-stream", "42"])
                self.assertEqual(play.call_args.kwargs["control"].stream, "42")
                self.assertEqual(play.call_args.kwargs["trigger_profile"], "auto")
                self.assertTrue(play.call_args.kwargs["grips"])

    def test_bad_status_stops_partial_start(self):
        for invalid in ("5aa5fc080103010100000b", "5aa5fc0801030100000009", "5aa5fc08"):
            self.commands.clear()
            self.status[3] = invalid
            with self.assertRaises(gpa6.ProtocolError), self.reader():
                self.fail("started without confirmation")
            self.assertEqual([c[5] for c in self.commands], [1, 3, 2])

    def test_reader_selection_and_cleanup(self):
        with self.assertRaises(ValueError), waveform.rumble_reader(self.pad, expected_uid=self.pad.uid):
            self.fail()
        with self.assertRaises(identity.WrongDevice), waveform.rumble_reader(
                self.pad, experimental=True, expected_uid="other"):
            self.fail()
        with patch.object(self.pad, "features", 0), self.assertRaises(identity.WrongDevice), self.reader():
            self.fail()
        self.open.assert_not_called()
        with self.assertRaises(identity.WrongDevice), self.reader() as (fd, _):
            self.pad.uid = "11" * 16
        self.assertEqual([c[5] for c in self.commands], [1, 3])
        with self.assertRaises(OSError):
            os.fstat(fd)

    def test_cli_fusion_play_routes_grips_and_restores(self):
        # Grips sleep, wake, then sleep again without sending idle packets.
        code = ("import os,struct,sys\nassert sys.argv[-1] == '-controls-stdin'\n"
                "assert os.read(0, 3) == bytes([0, 0, 0])\n"
                "for mask in (0,12,12,12,12,0):\n"
                " os.write(1,struct.pack('<4sB24f', b'XH01', mask, *([0,.5,-.25]*8)))")
        argv = ["--experimental", "fusion-play", "--no-triggers", sys.executable, "-c", code]
        original = self.pad.runtime.copy()
        with patch("sys.stderr", io.StringIO()), patch.object(xhaptics, "controller_input") as source:
            axes = source.return_value.__enter__.return_value
            axes.fileno.return_value = self.pad.fd
            axes.axis.return_value = 0
            axes.pressed.return_value = False
            axes.axes = {}
            self.assertEqual(invoke(self.pad, *argv), 0)
        self.assertEqual([c[5] for c in self.commands], [1, 3, 2])
        self.assertEqual(self.pad.runtime, original)
        self.assertEqual(self.pad.frame_count, 4)
        for frame in self.pad.frames:
            self.assertEqual(frame[5:29], bytes((128, gpa6.quantize(.5), gpa6.quantize(-.25))) * 8)

    def test_fusion_diagnostics_capture_and_restore(self):
        from flydigi import xhaptics_diagnostics as diag

        sample = dict(input=.75, gripPeak=.5, triggerPeak=0, voice=True)
        code = ("import os,struct,sys\n"
                "assert os.environ['OPENFLYDIGI_XHAPTICS_STATS'] == '1'\n"
                "print('Capturing test', file=sys.stderr)\n"
                f"print('XH_STATS {json.dumps(sample)}', file=sys.stderr)\n"
                "os.write(1,struct.pack('<4sB24f', b'XH01', 12, *([0,.5,-.25]*8))*3)\n"
                "print('Reloaded profile', file=sys.stderr)")
        argv = ["--experimental", "fusion-play", "--diagnostics", "Auto",
                "--no-triggers", sys.executable, "-c", code]
        with tempfile.TemporaryDirectory() as state, patch.dict(os.environ, XDG_STATE_HOME=state), \
                patch("sys.stderr", io.StringIO()) as stderr, patch.object(xhaptics, "controller_input") as source:
            axes = source.return_value.__enter__.return_value
            axes.fileno.return_value = self.pad.fd
            axes.axis.return_value = 0
            axes.pressed.return_value = False
            axes.axes = {}
            self.assertEqual(invoke(self.pad, *argv), 0)
            self.assertIn("Capturing test", stderr.getvalue())
            self.assertNotIn("XH_STATS", stderr.getvalue())
            data = diag.latest("uid:" + self.pad.uid)
            self.assertEqual((data["status"], data["mode"], data["packets"]), ("Stopped", "Auto", 3))
            self.assertTrue(data["grips"])
            self.assertFalse(data["triggers"])
            for key, value in sample.items():
                self.assertEqual(data[key], value)
            self.assertIn("Reloaded profile", data["log"])
            self.assertIn("Fusion packets=3", data["log"])
            self.assertEqual(next(diag.directory().glob("*.log")).read_text().strip(), data["log"])
            self.assertEqual(diag.latest("uid:" + "ab"*16), {})
            self.assertEqual(diag.latest("../other"), {})

    def test_diagnostics_rotation_failure_and_stale_status(self):
        from flydigi import xhaptics_diagnostics as diag
        key = "uid:" + self.pad.uid
        with tempfile.TemporaryDirectory() as state, patch.dict(os.environ, XDG_STATE_HOME=state):
            with self.assertRaisesRegex(ValueError, "bad output"), diag.record(key, "Manual", "test", "12") as log:
                log.handler.maxBytes = 180
                for i in range(10):
                    log.event(f"Reload {i} " + "x" * 100)
                log.publish()
                self.assertEqual(diag.latest(key)["status"], "Running")
                os.utime(log.path, (1, 1))
                self.assertEqual(diag.latest(key)["status"], "Interrupted")
                raise ValueError("bad output")
            self.assertEqual(len(list(diag.directory().glob("*.log.*"))), 3)
            self.assertEqual(diag.latest(key)["status"], "Failed")
            self.assertIn("bad output", diag.latest(key)["log"])
            with patch.object(diag, "directory", return_value=log.path / "bad"), patch("sys.stderr", io.StringIO()):
                with diag.record(key, "Manual", "test", "12") as unavailable:
                    self.assertIsNone(unavailable)

    def test_cli_fusion_defaults_and_overrides_by_capability(self):
        for sku, features, options, preset, grips in (
                (149, 0x77, [], "auto", False),
                (150, 0xf7, [], "auto", True),
                (150, 0xf7, ["--no-grips"], "auto", False),
                (150, 0x77, [], "auto", False),
                (149, 0xf7, ["--triggers", "punch"], "punch", True)):
            with self.subTest(sku=sku, features=features, options=options):
                self.pad.device_type, self.pad.features = sku, features
                self.pad.frames.clear()
                self.pad.history.clear()
                self.commands.clear()
                flag = "-controls-stdin" if grips else "-pressure-stdin"
                packet = bytes([0, 255, 1] if grips else [0, 255])
                code = ("import os,struct,sys\n"
                        f"assert sys.argv[-3:] == ['-trigger-profile', '{preset}', '{flag}']\n"
                        f"assert ('-no-grips' in sys.argv) == {not grips}\n"
                        f"assert os.read(0, {len(packet)}) == {packet!r}\n"
                        f"os.write(1,struct.pack('<4sB24f', b'XH01', {14 if grips else 2}, *([.25,.25,-.25]*8))*3)")
                argv = ["--experimental", "fusion-play", *options,
                        sys.executable, "-c", code, "-routing-profile", "default"]
                original = self.pad.runtime.copy(), self.pad.trigger_runtime.copy()
                with patch("sys.stderr", io.StringIO()), patch.object(xhaptics, "controller_input") as source:
                    axes = source.return_value.__enter__.return_value
                    axes.fileno.return_value = self.pad.fd
                    axes.axis.side_effect = [0, 1]
                    self.assertEqual(invoke(self.pad, *argv), 0)
                    source.assert_called_once_with(self.pad)
                self.assertEqual([frame[4] for frame in self.pad.frames], [0x9d if grips else 0x85] * 3)
                if not grips:
                    for frame in self.pad.frames:
                        self.assertEqual(frame[5:29], bytes((gpa6.quantize(.25), 128, 128)) * 8)
                modes = [payload for c, payload in self.pad.history if c == 0x53]
                if not features & 128:
                    self.assertEqual([m[1] for m in modes], [2, 2, 0, 1])
                elif not grips:
                    self.assertEqual(modes[1], bytes((1, 18, 0)))
                self.assertEqual((self.pad.runtime, self.pad.trigger_runtime), original)
                self.assertEqual([c[5] for c in self.commands], [1, 3, 2])

    def test_rotary_pad_rejects_grip_only_request_and_mismatched_renderer(self):
        self.pad.features = 0x77

        argv = ["--experimental", "fusion-play", "--no-triggers", "renderer"]
        with self.assertRaises(identity.WrongDevice):
            invoke(self.pad, *argv)
        session = xhaptics.FusionSession(self.pad, experimental=True, stream_triggers=True, stream_grips=False)
        worker = unittest.mock.Mock()
        worker.stdout.fileno.return_value = 1
        data = struct.pack("<4sB24f", b"XH01", 15, *([.25] * 24))
        with patch("select.select", return_value=([1], [], [])), patch("os.read", return_value=data), \
                self.assertRaisesRegex(ValueError, "unrequested grip"):
            xhaptics.pump(session, worker)
        self.assertFalse(any(c in (0x53, 0x57) for c, _ in self.pad.history))

    def test_cli_fusion_play_failed_worker_never_switches_modes(self):
        argv = ["--experimental", "fusion-play", "--no-triggers", sys.executable, "-c", "exit(7)"]
        with patch("sys.stderr", io.StringIO()), patch.object(xhaptics, "controller_input") as source:
            axes = source.return_value.__enter__.return_value
            axes.fileno.return_value = self.pad.fd
            axes.axis.return_value = 0
            axes.pressed.return_value = False
            axes.axes = {}
            self.assertEqual(invoke(self.pad, *argv), 7)
        self.assertEqual([c[5] for c in self.commands], [1, 3, 2])
        self.assertFalse(any(c in (0x53, 0x57) for c, _ in self.pad.history))


class RacingPlaybackTests(unittest.TestCase):
    def setUp(self):
        self.pad = FakeApex6()
        self.session = xhaptics_racing.RacingSession(
            self.pad, experimental=True, expected_uid=self.pad.uid,
            stream_triggers=True, stream_grips=True)

    def test_wait_play_pause_resume(self):
        original = self.pad.trigger_runtime.copy(), self.pad.runtime.copy()
        self.session.deliver(bytes(25))
        self.assertFalse(self.pad.history)
        for selector in (0x9c, 0x9d, 0x9e):
            self.session.deliver(bytes([selector]) + bytes(range(24)))
            self.assertEqual(self.pad.trigger_runtime[0], (3, bytes([6, 64])))
            command, payload = self.pad.history[-1]
            self.assertEqual((command, payload[0], payload[1::3]), (0x57, selector, bytes(range(0, 24, 3))))
            self.assertEqual(payload[1:], bytes(range(24)))
            self.assertEqual(self.pad.runtime[16], (2, bytes([64, 0])))
            self.session.deliver(bytes([1]) + bytes(24))
            self.assertTrue(self.session.active)
            self.session.deliver(bytes(25))
            self.assertEqual((self.pad.trigger_runtime, self.pad.runtime), original)
        self.assertEqual(self.pad.frame_count, 3)

    def test_waiting_and_rearming_owned_controller(self):
        session = self.session
        session.deliver(xhaptics_racing.WAITING)
        self.assertFalse(session.driving)
        self.assertFalse(self.pad.history)
        session.deliver(xhaptics_racing.REALTIME)
        session.deliver(bytes([0x80]) + bytes([128]) * 24)
        reports = list(self.pad.history)
        session.deliver(xhaptics_racing.WAITING)
        self.assertFalse(session.driving)
        self.assertTrue(session.active)
        self.assertEqual(list(self.pad.history), reports)
        session.deliver(xhaptics_racing.NATIVE_WATER)
        self.assertTrue(session.driving)
        self.assertEqual(self.pad.runtime[16], (1, b"\x40"))
        session.deliver(xhaptics_racing.REALTIME)
        self.assertEqual(self.pad.runtime[16], (2, b"\x40\x00"))
        # Both UUID checks belong to startup. Re-arming a running stream
        # leaves the timing-sensitive audio path free of control reads.
        self.assertEqual([cmd for cmd, _ in reports].count(4), 2)
        self.assertNotIn(4, [cmd for cmd, _ in list(self.pad.history)[len(reports):]])
        session.stop()

    def test_gpa6_water_restores_individual_rotary_grip_gains(self):
        pad = FakeApex6(features=0x77)
        original = pad.runtime.copy()
        session = xhaptics_racing.RacingSession(pad, experimental=True, expected_uid=pad.uid)
        session.deliver(xhaptics_racing.REALTIME)
        session.deliver(xhaptics_racing.NATIVE_WATER)
        self.assertEqual(pad.runtime[16], (1, b"\x40"))
        self.assertEqual(pad.runtime[17], (1, b"\x40"))
        session.deliver(xhaptics_racing.REALTIME)
        session.stop()
        self.assertEqual(pad.runtime, original)

    def test_cli_racing_diagnostics_follow_controller_outputs(self):
        from flydigi import ds5_session, xhaptics_diagnostics as diag

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            renderer = root / "bin/xhaptics-render"
            renderer.parent.mkdir()
            renderer.write_text(f"#!{sys.executable}\n"
                                "import os, sys\n"
                                "mask = 0x85 if '-rotary-grips' in sys.argv else 0x9d\n"
                                "os.write(1, bytes([mask]) + bytes([130,128,128]) * 8)\n"
                                "assert os.read(0, 1) == bytes([1])\n")
            renderer.chmod(0o755)
            for kind, features, grips in ((149, 0x77, False), (150, 0xf7, True)):
                pad = FakeApex6(kind, features=features)
                selector = "uid:" + pad.uid
                argv = ["--device", selector, "--experimental", "forza-play",
                        "--game", "3230", "--preset", "balanced", "--diagnostics", "Manual"]
                with self.subTest(grips=grips), patch("sys.stderr", io.StringIO()), \
                        patch.dict(os.environ, XDG_STATE_HOME=tmp, XDG_DATA_HOME=tmp), \
                        patch.object(ds5_session, "_directory", return_value=root / "claims"):
                    self.assertEqual(invoke(pad, *argv, root=root), 0)
                    self.assertEqual([frame[4] for frame in pad.frames], [0x9d if grips else 0x85])
                    self.assertIn(f"Outputs · grips={grips} triggers=True", diag.latest(selector)["log"])

    def test_reject_bad_control_and_wrong_device(self):
        for record in (b"", bytes(8), bytes([0x9f]) + bytes(24), bytes([0x98]) + bytes(24)):
            with self.assertRaises(ValueError):
                self.session.deliver(record)
        self.pad.uid = "11" * 16
        with self.assertRaises(identity.WrongDevice):
            self.session.deliver(bytes([0x9d]) + bytes(24))
        self.assertFalse(any(c in (0x53, 0x57) for c, _ in self.pad.history))

    def test_error_restores_motor_modes(self):
        original = self.pad.trigger_runtime.copy(), self.pad.runtime.copy()
        command = [sys.executable, "-c", "import os; os.write(1, bytes([157])*25)"]
        with patch.object(xhaptics_racing.RacingSession, "deliver", autospec=True) as deliver:
            def fail_after_setup(session, record):
                session.start()
                raise OSError("test write error")
            deliver.side_effect = fail_after_setup
            with self.assertRaisesRegex(OSError, "test write error"):
                xhaptics_racing.play(self.pad, self.pad.uid, command, experimental=True, grips=True)
        self.assertEqual((self.pad.trigger_runtime, self.pad.runtime), original)
        self.assertIsNone(self.pad._grip_session)

    def test_sender_acknowledges_after_writing_a_whole_tick(self):
        # The child will send its second tick only after both records from
        # the first have reached the simulated controller.
        code = """
import os
mode = bytes([2]) + bytes(24)
wave = bytes([0x84]) + bytes([130,128,128]) * 8
os.write(1, mode + wave)
assert os.read(0, 1) == b'\\x01'
assert os.read(0, 1) == b'\\x01'
os.write(1, wave)
assert os.read(0, 1) == b'\\x01'
"""
        command = [sys.executable, "-c", code]
        self.assertEqual(xhaptics_racing.play(self.pad, self.pad.uid, command,
                                             experimental=True, grips=True, synchronize=True), 0)
        self.assertEqual(self.pad.frame_count, 2)

    def test_truncated_record_does_not_arm(self):
        command = [sys.executable, "-c", "import os; os.write(1, b'x')"]
        with self.assertRaisesRegex(ValueError, "truncated"):
            xhaptics_racing.play(self.pad, self.pad.uid, command, experimental=True, grips=True)
        self.assertFalse(self.pad.history)


class FusionPlaybackTests(unittest.TestCase):
    def setUp(self):
        self.pad, self.clock = FakeApex6(), Clock()
        self.session = xhaptics.FusionSession(self.pad, experimental=True, clock=self.clock)

    def test_reapply_configured_outputs_after_gap(self):
        for features, triggers, grips, mask in (
                (0x9f, True, False, 2), (0x9f, True, True, 13),
                (0x9f, False, True, 12), (0x77, True, False, 1)):
            with self.subTest(features=features, triggers=triggers, grips=grips):
                pad = FakeApex6(features=features)
                clock = Clock()
                with xhaptics.FusionSession(pad, experimental=True, clock=clock,
                                           stream_triggers=triggers, stream_grips=grips) as s:
                    setup = [pair for pair in pad.history if pair[0] == 0x53]
                    self.assertEqual(len(setup), 2 if features == 0x9f else 1)
                    s._feed_routed([(m, .25, 0, 0) for m in (0, mask, 0, mask, mask)
                                    for _ in range(8)])
                    pad.history.clear()
                    for now, expected in ((.1, False), (.2, True), (.24, False)):
                        clock.now = now
                        self.assertEqual(s.tick(), expected)
                    self.assertEqual([cmd for cmd, _ in pad.history], [0x57])
                    pad.history.clear()
                    clock.now = .25
                    self.assertTrue(s.tick())
                    self.assertEqual(list(pad.history)[:-1], setup)
                    self.assertEqual(pad.history[-1][0], 0x57)
                    pad.history.clear()
                    clock.now = s.next_packet
                    self.assertTrue(s.tick())
                    self.assertEqual([cmd for cmd, _ in pad.history], [0x57])

    def test_rearm_uses_write_completion_and_cleans_up_on_failure(self):
        original = self.pad.runtime.copy(), self.pad.trigger_runtime.copy()
        with self.session as s:
            s.feed_motor([(.25, 0)] * 24)
            send = self.pad.send
            def slow_write(*args, **kwargs):
                self.clock.now += .010
                return send(*args, **kwargs)

            with patch.object(self.pad, "send", side_effect=slow_write):
                self.assertTrue(s.tick())
            self.pad.history.clear()
            self.clock.now = .059999999
            self.assertTrue(s.tick())
            self.assertEqual([cmd for cmd, _ in self.pad.history], [0x57])
            self.clock.now += .1
            self.pad.faults[0x53] = deque(["write_error"])
            with self.assertRaises(OSError):
                s.tick()
            self.assertFalse(s.active)
            self.assertEqual(self.pad.frame_count, 2)
            self.assertEqual((self.pad.runtime, self.pad.trigger_runtime), original)

    def test_priming_starvation_and_restart(self):
        with self.session as s:
            for count in (10, 11, 2):
                s.feed_motor([(0.25, 0)] * count)
                self.clock.now = s.next_packet
                self.assertFalse(s.tick())
            self.assertEqual((s.sent, s.underruns), (0, 0))
            s.feed_motor([(0, 0)] * 4)
            for _ in range(3):
                self.clock.now = s.next_packet
                self.assertTrue(s.tick())
                self.assertAlmostEqual(s.next_packet - self.clock.now, .008)
            for _ in range(3):
                self.clock.now = s.next_packet
                self.assertFalse(s.tick())
                self.assertAlmostEqual(s.next_packet - self.clock.now, .001)
            self.assertEqual((s.sent, s.underruns, len(s.queue)), (3, 1, 3))
            self.clock.now += .5
            s.feed_motor([(0, .5)] * 5)
            self.assertTrue(s.tick())
            self.assertEqual(self.pad.frames[-1][5:14], bytes([128]) * 9)
            self.assertEqual(s.dropped, 0)
            self.assertAlmostEqual(s.next_packet - self.clock.now, .008)

    def test_resync_drops_whole_packets_after_producer_cap(self):
        with self.session as s:
            s.feed_motor([(-1, 0)] * 173 + [(1, 0)] * 32)
            self.assertEqual((s.dropped, len(s.queue)), (5, 200))
            self.assertTrue(s.tick())
            self.assertEqual((s.dropped, s.resyncs, len(s.queue)), (173, 1, 24))
            self.assertEqual(self.pad.frames[-1][6:29:3], bytes([255]) * 8)
            self.clock.now += .1
            self.assertTrue(s.tick())
            self.assertFalse(s.tick())
            self.assertEqual((s.dropped, len(s.queue)), (173, 16))

    def test_routed_packets_fragmentation_masks_and_cleanup(self):
        original = self.pad.runtime.copy(), self.pad.trigger_runtime.copy()
        session = xhaptics.FusionSession(self.pad, experimental=True, stream_triggers=True)
        worker = unittest.mock.Mock()
        worker.stdout.fileno.return_value = 1
        worker.wait.return_value = 0
        data = b"".join(struct.pack("<4sB24f", b"XH01", mask, *([.25, .5, -.5] * 8))
                        for mask in (13, 14, 15, 4, 8, 0))
        chunks = [data[:4], data[4:105], data[105:], b""]
        with patch("select.select", return_value=([1], [], [])), patch("os.read", side_effect=chunks):
            self.assertEqual(xhaptics.pump(session, worker), 0)
        self.assertEqual((self.pad.runtime, self.pad.trigger_runtime), original)
        self.assertEqual([frame[4] for frame in self.pad.frames], [0x9c, 0x9d, 0x9e, 0x88, 0x90])
        self.assertEqual((session.sent, session.idle), (5, 1))
        for frame in self.pad.frames:
            expected = bytes(gpa6.quantize(x) if frame[4] & bit else 128
                             for bit, x in ((4, .25), (8, .5), (16, -.5)))
            self.assertEqual(frame[5:29], expected * 8)

    def test_trigger_stream_rejects_bad_worker_and_cleans_up_on_interrupt(self):
        record = struct.pack("<4sB24f", b"XH01", 15, *([.25] * 24))
        for chunks, error in (([bytes(101)], ValueError), ([record[:99], b""], ValueError),
                              ([record[:4] + b"\x10" + record[5:]], ValueError),
                              ([record[:5] + struct.pack("<f", float("nan")) + record[9:]], ValueError),
                              ([record * 3, KeyboardInterrupt()], KeyboardInterrupt)):
            pad = FakeApex6()
            original = pad.runtime.copy(), pad.trigger_runtime.copy()
            session = xhaptics.FusionSession(pad, experimental=True, stream_triggers=True)
            worker = unittest.mock.Mock()
            worker.stdout.fileno.return_value = 1
            with patch("select.select", return_value=([1], [], [])), patch("os.read", side_effect=chunks):
                with self.assertRaises(error):
                    xhaptics.pump(session, worker)
            self.assertEqual((pad.runtime, pad.trigger_runtime), original)
            self.assertEqual(pad.frame_count, int(error is KeyboardInterrupt))
            if error is ValueError:
                self.assertFalse(any(c == 0x53 for c, _ in pad.history))

    def test_trigger_capability_and_input_identity(self):
        self.pad.features &= ~0x10
        with self.assertRaises(identity.WrongDevice):
            xhaptics.FusionSession(self.pad, experimental=True, stream_triggers=True).start()
        self.assertFalse(any(c == 0x53 for c, _ in self.pad.history))
        with patch.object(xhaptics.evdev, "usb_device_of_hidraw", return_value="/usb/pad"), \
                patch.object(xhaptics.evdev, "find_device", return_value=("event9", "pad")) as find, \
                patch.object(xhaptics.evdev, "Reader") as reader:
            axes = reader.return_value.__enter__.return_value
            axes.belongs_to.return_value = False
            with self.assertRaises(identity.WrongDevice), xhaptics.controller_input(self.pad):
                self.fail("accepted input from another USB device")
            find.assert_called_once_with(usb_root="/usb/pad", axes=True, require_gamepad=True)
            axes.belongs_to.return_value = True
            axes.abs = {}
            with self.assertRaises(identity.WrongDevice), xhaptics.controller_input(self.pad):
                self.fail("accepted missing axes")

    def test_grip_activity_thresholds_and_coalesced_tap(self):
        ev = xhaptics.evdev
        pad = unittest.mock.Mock()
        pad.axes = {}
        pad.pressed.return_value = False
        pad.axis.side_effect = lambda code, *args: pad.axes.get(code, 0)
        self.assertFalse(xhaptics._active(pad, (29, 29)))
        for pair in ((30, 0), (0, 30)):
            self.assertTrue(xhaptics._active(pad, pair))
        for code, threshold in ((ev.ABS_X, 7849), (ev.ABS_Y, 7849),
                                (ev.ABS_RX, 8689), (ev.ABS_RY, 8689),
                                (ev.ABS_HAT0X, 1), (ev.ABS_HAT0Y, 1)):
            for sign in (-1, 1):
                pad.axes = {code: sign * (threshold - 1)}
                self.assertFalse(xhaptics._active(pad, (0, 0)))
                pad.axes = {code: sign * threshold}
                self.assertTrue(xhaptics._active(pad, (0, 0)))
        pad.axes = {}
        controls = xhaptics._Controls(True)
        with patch("os.write") as write:
            controls.update(pad)
            controls.send(2)
            pad.pressed.side_effect = lambda code: code == ev.BTN_SOUTH
            controls.update(pad)
            self.assertEqual(controls.pending, bytes((0, 0, 1)))
            pad.pressed.side_effect = None
            controls.update(pad)
            controls.update(pad)
            controls.send(2)
            write.assert_called_with(2, bytes((0, 0, 2)))
            self.assertEqual(controls.pending, controls.sent)
            pad.axes = {ev.ABS_Z: 29/255}
            controls.update(pad)
            self.assertEqual(controls.pending, bytes((29, 0, 0)))

    def test_trigger_pressure_updates_and_input_disconnect(self):
        axes = unittest.mock.Mock()
        axes.read.side_effect = lambda on_frame: on_frame(axes)
        axes.axis.side_effect = [-.1, 1.1, .5, 0, OSError("input disconnected")]
        worker = unittest.mock.Mock()
        worker.stdout.fileno.return_value = 1
        worker.stdin.fileno.return_value = 2
        session = xhaptics.FusionSession(self.pad, experimental=True, stream_triggers=True)
        record = struct.pack("<4sB24f", b"XH01", 14, *([.25] * 24))
        events = [([], [2], []), ([axes], [], []), ([1], [2], []), ([axes], [], [])]
        original = self.pad.runtime.copy(), self.pad.trigger_runtime.copy()
        with patch("select.select", side_effect=events), patch("os.set_blocking"), \
                patch("os.read", return_value=record * 3), patch("os.write") as write:
            with self.assertRaisesRegex(OSError, "input disconnected"):
                xhaptics.pump(session, worker, axes)
        self.assertEqual(write.call_args_list, [unittest.mock.call(2, bytes((0, 255, 1))),
                                               unittest.mock.call(2, bytes((128, 0, 1)))])
        self.assertEqual(self.pad.frame_count, 1)
        self.assertEqual((self.pad.runtime, self.pad.trigger_runtime), original)

    def test_fragmented_worker_and_failures(self):
        data = struct.pack("<4sB24f", b"XH01", 12, *([0, .125, -.5] * 8)) * 4
        for chunks, error in (([data[:3], data[3:100], data[100:], b""], None),
                              ([data[:81], b""], ValueError),
                              ([data[:4] + bytes([13]) + data[5:]], ValueError),
                              ([data], OSError)):
            pad = FakeApex6()
            original = pad.runtime.copy()
            if error is OSError:
                pad.faults[0x57] = deque(["write_error"])
            session = xhaptics.FusionSession(pad, experimental=True)
            worker = unittest.mock.Mock()
            worker.stdout.fileno.return_value = 1
            worker.wait.return_value = 0
            with patch("select.select", return_value=([1], [], [])), patch("os.read", side_effect=chunks):
                if error:
                    with self.assertRaises(error):
                        xhaptics.pump(session, worker)
                else:
                    self.assertEqual(xhaptics.pump(session, worker), 0)
                    self.assertEqual(pad.frame_count, 4)
                    self.assertEqual(pad.frames[-1][5:8], bytes((128, gpa6.quantize(.125), gpa6.quantize(-.5))))
            self.assertEqual(pad.runtime, original)
            self.assertIsNone(getattr(pad, "_grip_session", None))


class AudioTests(unittest.TestCase):
    def test_chunk_boundaries_and_channel_isolation(self):
        data = pcm([(int(20000 * math.sin(i / 30)), 0) for i in range(4800)])
        reference = waveform.StereoResampler().feed(data)
        resampler = waveform.StereoResampler()
        result = []
        for i in range(0, len(data), 37):
            result.extend(resampler.feed(data[i:i + 37]))
        self.assertEqual(result, reference)
        self.assertEqual(len(result), 100)
        self.assertTrue(all(r == 0 for _, r in result))

    def test_dualsense_uses_only_haptic_channels(self):
        resampler = waveform.StereoResampler(channels=4)
        result = resampler.feed(pcm([(30000, -30000, 0, 16000)] * 4800, 4))
        self.assertTrue(all(l == 0 for l, _ in result))
        self.assertAlmostEqual(result[-1][1], 16000 / 32768, places=5)

    def test_filter_passband_and_alias_rejection(self):
        amplitudes = {}
        for hz in (100, 1000, 10000):
            data = pcm([(round(16000 * math.sin(2 * math.pi * hz * i / 48000)), 0)
                        for i in range(9600)])
            result = waveform.StereoResampler().feed(data)[30:]
            amplitudes[hz] = math.sqrt(sum(l * l for l, _ in result) / len(result))
        self.assertGreater(amplitudes[100], 0.33)
        self.assertLess(amplitudes[1000], 0.001)
        self.assertLess(amplitudes[10000], 0.001)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.pad = FakeApex6()
        self.clock = Clock()
        self.original = self.pad.runtime.copy()

    def session(self, **kwargs):
        return waveform.GripSession(self.pad, experimental=True, clock=self.clock, **kwargs)

    def test_opt_in_and_haptic_capability(self):
        with self.assertRaises(identity.WrongDevice):
            waveform.GripSession(self.pad)
        self.pad.features = 0x7f
        with self.assertRaises(identity.WrongDevice):
            self.session().start()
        self.assertFalse(any(c == 0x53 for c, _ in self.pad.history))

    def test_setup_refuses_a_replacement_or_missing_peer_after_passive_reads(self):
        for fault, error in (("replaced", identity.WrongDevice), ("timeout", gpa6.ReplyTimeout)):
            with self.subTest(fault=fault):
                pad = FakeApex6(device_type=150, versions=(25, 110, 10))
                pad.main_firmware = 0x9086
                session = waveform.GripSession(pad, experimental=True, expected_uid=pad.uid)
                send = pad.send

                def change_peer(report, **kwargs):
                    result = send(report, **kwargs)
                    if report[3] == 0xa1:
                        if fault == "replaced":
                            pad.uid = "ff" * 16
                        else:
                            pad.faults[4] = deque(["drop"])
                    return result

                with patch.object(pad, "send", change_peer), self.assertRaises(error):
                    session.start()
                self.assertEqual([cmd for cmd, _ in pad.history], [1, 4, 7, 0xa1, 4])
                self.assertIsNone(pad._grip_session)
                self.assertFalse(session.active)

    def test_unknown_motor_layout_prevents_replay_after_stop(self):
        for offset, value in ((0, 3), (1, 3), (12, 255), (23, 3), (25, 255)):
            pad = FakeApex6()
            pad.maps[0][offset] = value
            session = waveform.GripSession(pad, experimental=True).start()
            pad.history.clear()
            with self.assertRaises(gpa6.ProtocolError):
                session.stop()
            self.assertEqual([p for c, p in pad.history if c == 0x53],
                             [bytes.fromhex("010200"), bytes.fromhex("011200")])
            self.assertIsNone(pad._grip_session)

    def test_motor_rate_hops_preserve_stereo_and_clock(self):
        with self.session() as session:
            frames = [(i / 32, -i / 32) for i in range(32)]
            for block in (frames[:10], frames[10:21], frames[21:]):
                session.feed_motor(block)
            for i in range(4):
                self.clock.now = i * .008
                self.assertTrue(session.tick())
                self.assertEqual(self.pad.frames[-1][5:29], bytes(
                    b for l, r in frames[i*8:i*8+8]
                    for b in (128, gpa6.quantize(l), gpa6.quantize(r))))
            self.assertEqual(session.underruns, 0)
            with self.assertRaises(ValueError):
                session.feed_motor([(float("nan"), 0)])
        self.assertEqual(self.pad.runtime, self.original)

    def test_order_pacing_underrun_and_restore(self):
        with self.session() as session:
            session.feed(pcm([(10000, -5000)] * 768))
            queued = list(session.queue)
            self.assertTrue(session.tick())
            self.assertFalse(session.tick())
            self.clock.now = .008
            self.assertTrue(session.tick())
            frames = list(self.pad.frames)
            for i, (_, left, right) in enumerate(queued):
                frame = frames[i // 8]
                self.assertEqual(frame[5 + i % 8 * 3:8 + i % 8 * 3],
                                 bytes((128, gpa6.quantize(left), gpa6.quantize(right))))
            self.clock.now = .016
            session.tick()
            self.assertEqual(session.underruns, 8)
            self.assertEqual(self.pad.frames[-1][5:29], bytes([128] * 24))
        self.assertEqual(self.pad.runtime, self.original)
        self.assertEqual(len(self.pad.frames), 3)  # no extra shutdown waveform
        session.stop()

    def test_latency_and_queue_are_bounded(self):
        with self.session() as session:
            session.feed(pcm([(10000, 0)] * 48000))
            self.assertLessEqual(len(session.queue), 40)
            self.assertGreater(session.dropped, 900)
            self.clock.now = .2
            session.tick()
            self.assertEqual(len(self.pad.frames), 1)
            self.assertEqual(self.pad.frames[-1][5:29], bytes([128] * 24))
            self.assertFalse(session.tick())

    def test_stream_only_writes_waveforms_for_45_seconds(self):
        with self.session() as session:
            self.pad.history.clear()
            packet = pcm([(6400, -6400)] * 384)
            with patch.object(self.pad, "send", wraps=self.pad.send) as send:
                for i in range(5625):
                    self.clock.now = i * waveform.PERIOD
                    session.feed(packet)
                    self.assertTrue(session.tick())
                self.assertEqual(send.call_count, 5625)
                self.assertTrue(all(c.args[0][3] == 0x57 and c.kwargs["wait"] == 0
                                    for c in send.call_args_list))
            self.assertEqual((session.sent, session.dropped, session.underruns), (5625, 0, 0))

    def test_passive_check_ignores_data_and_detects_hangup(self):
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        handle = object.__new__(device.Controller)
        handle.fd, handle.path = read_fd, "/dev/hidraw-test"
        try:
            os.write(write_fd, b"x")
            handle.check_connected()
            self.assertEqual(os.read(read_fd, 1), b"x")
        finally:
            os.close(write_fd)
        with self.assertRaises(OSError):
            handle.check_connected()

    def test_audio_gap_clears_filter_and_partial_pcm(self):
        with self.session() as session:
            session.feed(pcm([(10000, 0)] * 384) + b"\x01")
            self.clock.now = .2
            session.feed(pcm([(0, 0)] * 384))
            session.tick()
            self.assertEqual(self.pad.frames[-1][5:29], bytes([128] * 24))

    def test_stop_after_profile_change_uses_current_map(self):
        session = self.session().start()
        self.pad.maps[2][23:27] = bytes((0, 0, 1, 22))
        self.pad.change_profile(2)
        session.stop()
        self.assertEqual(self.pad.runtime, {16: (0, b""), 17: (1, b"\x16")})

    def test_session_uses_gpa6_sequence_and_rereads_same_slot(self):
        with patch.object(self.pad, "send", wraps=self.pad.send) as send:
            session = self.session().start()
        self.assertFalse(any(c == 0xa3 for c, _ in self.pad.history))
        modes = [c for c in send.call_args_list if c.args[0][3] == 0x53]
        self.assertEqual([c.args[0][5:8].hex() for c in modes], ["010200", "011202"])
        self.assertEqual([c.kwargs["wait"] for c in modes], [0, 0])
        # Change every motor entry without changing the slot. Cleanup must
        # replay these fresh values, including the GPA6 trigger modes.
        self.pad.maps[0][1:12] = bytes([1]) + bytes(range(10))
        self.pad.maps[0][12:16] = bytes((2, 0, 64, 6))
        self.pad.maps[0][23:27] = bytes((0, 0, 1, 22))
        self.pad.history.clear()
        with patch.object(self.pad, "send", wraps=self.pad.send) as send:
            session.stop()
        history = list(self.pad.history)
        self.assertEqual([c for c, _ in history], [4, 0x53, 0x53, 0xa1] + [0xa3] * 4 + [0x53] * 4)
        self.assertEqual([p for c, p in history if c == 0xa3],
                         [bytes((0, 6, i, 20)) for i in range(4)])
        self.assertEqual([c.kwargs["wait"] for c in send.call_args_list], [0.6, 0, 0] + [1.5] * 5 + [0] * 4)
        self.assertEqual(self.pad.trigger_runtime, {0: (1, bytes(range(10))), 1: (2, bytes((0, 64, 6)))})
        self.assertEqual(self.pad.runtime, {16: (0, b""), 17: (1, b"\x16")})
        self.assertFalse(self.pad.frames)

    def test_partial_setup_write_failure_cleans_up(self):
        for faults in (("write_error", None), (None, "write_error")):
            with self.subTest(faults=faults):
                self.pad.faults[0x53] = deque(faults)
                with self.assertRaises(OSError):
                    self.session().start()
                self.assertEqual(self.pad.runtime, self.original)
                self.assertIsNone(self.pad._grip_session)

    def test_setup_ignores_mode_acks(self):
        for fault in ("error", "packet_error", "drop", "malformed"):
            with self.subTest(fault=fault):
                self.pad.faults[0x53] = deque([fault, fault])
                with self.session() as session:
                    self.assertTrue(session.active)
                self.assertEqual(self.pad.runtime, self.original)

    def test_exception_cleanup(self):
        with self.assertRaisesRegex(RuntimeError, "test exception"):
            with self.session():
                raise RuntimeError("test exception")
        self.assertEqual(self.pad.runtime, self.original)

    def test_stop_attempts_both_writes_but_skips_restore_on_write_failure(self):
        for faults in (("write_error", None), (None, "write_error")):
            with self.subTest(faults=faults):
                session = self.session().start()
                self.pad.history.clear()
                self.pad.faults[0x53] = deque(faults)
                with self.assertRaisesRegex(OSError, "HID write failure"):
                    session.stop()
                self.assertEqual(list(self.pad.history), [
                    (4, b""), (0x53, bytes.fromhex("010200")), (0x53, bytes.fromhex("011200"))])
                self.assertIsNone(self.pad._grip_session)

    def test_cleanup_replay_stops_at_first_write_failure(self):
        session = self.session().start()
        write = session.protocol.write
        def fail_left(command, payload=b""):
            if command == 0x53 and payload[1] == 0x10:
                raise OSError("short HID report write")
            return write(command, payload)
        with patch.object(session.protocol, "write", side_effect=fail_left), \
                self.assertRaisesRegex(OSError, "short HID report write"):
            session.stop()
        self.assertEqual(self.pad.runtime[16], (0, b""))
        self.assertEqual(self.pad.runtime[17], (0, b""))
        self.assertIsNone(self.pad._grip_session)

    def test_pro_9086_gpa6_cleanup_restores_on_stop_despite_refused_replay(self):
        capture = json.loads((ROOT / "tests/fixtures/apex6-hardware.json").read_text())
        self.pad.main_firmware = 0x9086
        self.pad.maps[0][:] = bytes.fromhex(capture["ram"]["6"]["hex"])
        self.pad.change_profile(0)
        session = self.session(stream_triggers=True).start()
        before = bytes(self.pad.maps[self.pad.slot])
        self.assertEqual(self.pad.trigger_runtime[0][0], 3)
        self.assertEqual(self.pad.runtime[16][0], 2)
        replies = []
        original = self.pad.send
        def observe(report, **kwargs):
            result = original(report, **kwargs)
            if report[3] == 0x53:
                self.assertEqual(kwargs["wait"], 0)
                replies.extend(result)
            return result
        self.pad.history.clear()
        with patch.object(self.pad, "send", side_effect=observe):
            session.stop()
        self.assertEqual([payload.hex() for cmd, payload in self.pad.history if cmd == 0x53],
                         ["010200", "011200", "010002004006", "010102004006", "01100140", "01110140"])
        success = bytes.fromhex("5aa553010000") + bytes(25) + b"\x54"
        refusal = bytes.fromhex("5aa553000001") + bytes(25) + b"\x54"
        self.assertEqual(replies, [success] * 2 + [refusal] * 4)
        self.assertEqual(self.pad.trigger_runtime, {0: (2, b"\x00\x40\x06"), 1: (2, b"\x00\x40\x06")})
        self.assertEqual(self.pad.runtime, {16: (1, b"\x40"), 17: (1, b"\x40")})
        self.assertEqual(bytes(self.pad.maps[self.pad.slot]), before)
        self.assertFalse(any(cmd in (0xa2, 0xa4, 0xa7) for cmd, _ in self.pad.history))
        self.assertFalse(session.active)
        self.assertIsNone(self.pad._grip_session)

    def test_cleanup_needs_no_mode_acks(self):
        for faults in (("drop", None, None, None, None, None), ("drop",) * 6):
            with self.subTest(faults=faults):
                session = self.session().start()
                self.pad.faults[0x53] = deque(faults)
                session.stop()
                self.assertEqual(self.pad.runtime, self.original)
                self.assertIsNone(self.pad._grip_session)

    def test_cleanup_does_not_require_valid_or_present_mode_ack(self):
        for fault in ("error", "packet_error", "malformed", "drop"):
            with self.subTest(fault=fault):
                session = self.session().start()
                self.pad.faults[0x53] = deque([fault] * 6)
                session.stop()
                self.assertFalse(session.active)
                self.assertIsNone(self.pad._grip_session)

    def test_disconnect_during_cleanup_remains_retryable(self):
        session = self.session().start()
        self.pad.faults[0x53] = deque(["disconnect"])
        with self.assertRaises(OSError):
            session.stop()
        self.assertIsNone(self.pad._grip_session)
        self.assertFalse(session.active)

    def test_cleanup_read_failure_prevents_replay_and_is_not_retried(self):
        for fault in ("malformed", "error", "drop"):
            for command in (0xa1, 0xa3):
                with self.subTest(fault=fault, command=command):
                    session = self.session().start()
                    self.pad.history.clear()
                    self.pad.faults[command] = deque([fault])
                    with self.assertRaises(gpa6.ProtocolError):
                        session.stop()
                    self.assertEqual(sum(c == command for c, _ in self.pad.history), 1)
                    self.assertEqual(sum(c == 0x53 for c, _ in self.pad.history), 2)
                    self.assertIsNone(self.pad._grip_session)

    def test_fatal_tick_error_is_not_masked_by_cleanup_timeout(self):
        session = self.session().start()
        self.pad.faults[0xa1] = deque(["drop"])
        with patch.object(session, "_write_due", side_effect=gpa6.ProtocolError("bad frame")), \
                self.assertRaises(gpa6.ProtocolError) as caught:
            session.tick()
        self.assertNotIsInstance(caught.exception, gpa6.ReplyTimeout)
        self.assertEqual(self.pad.runtime, {16: (0, b""), 17: (0, b"")})
        self.assertIsNone(self.pad._grip_session)

    def test_profile_change_restores_new_profile(self):
        session = self.session().start()
        self.pad.maps[1][23:27] = bytes((1, 33, 0, 0))
        self.pad.change_profile(1)
        # Some transports may signal a lost stream via a write failure.
        self.pad.faults[0x57] = deque(["write_error"])
        with self.assertRaises(OSError):
            session.tick()
        self.assertEqual(self.pad.runtime, {16: (1, b"!"), 17: (0, b"")})

    def test_disconnect_and_reconnect_use_fresh_state(self):
        session = self.session().start()
        uid = session.uid
        self.pad.present = False
        with self.assertRaises(OSError):
            session.tick()
        self.assertFalse(session.active)
        self.assertIsNone(self.pad._grip_session)
        self.pad.present = True
        self.pad.maps[0][24] = 42
        with self.session(expected_uid=uid) as resumed:
            resumed.tick()
            self.assertFalse(resumed.queue)
        self.assertEqual(self.pad.runtime[16], (1, b"*"))

    def test_replacement_uid_receives_no_writes(self):
        with self.assertRaises(identity.WrongDevice):
            self.session(expected_uid="ff" * 16).start()
        self.assertFalse(any(c == 0x53 for c, _ in self.pad.history))
        session = self.session().start()
        self.pad.uid = "ff" * 16
        self.pad.history.clear()
        with self.assertRaises(identity.WrongDevice):
            session.stop()
        self.assertEqual([c for c, _ in self.pad.history], [4])
        self.assertIsNone(self.pad._grip_session)

    def test_output_contention(self):
        with self.session():
            with self.assertRaises(device.DeviceBusy):
                self.session().start()
            errors = []
            def other_thread():
                try:
                    self.session().start()
                except device.DeviceBusy:
                    errors.append(True)
            thread = threading.Thread(target=other_thread)
            thread.start()
            thread.join(1)
            self.assertEqual(errors, [True])

    def test_emulator_rejects_waveform_without_setup(self):
        with self.assertRaises(ValueError):
            self.pad.send(self.pad.report_layout.wrap(gpa6.waveform(left=[1] * 8)))


class IntegrationTests(unittest.TestCase):
    def test_edition_discovery_preserves_reported_capabilities(self):
        for sku, model in ((150, "Apex 6 Pro"), (152, "Apex 6 Pro Phantom Blade Zero"),
                           (153, "Apex 6 Pro Zenless Zone Zero"),
                           (154, "Apex 6 Honkai: Star Rail Phainon"),
                           (155, "Apex 6 Arknights: Endfield Camille"),
                           (156, "Apex 6 Arknights: Endfield Arcane"),
                           (157, "Apex 6 Pro EVA Ayanami Rei")):
            with self.subTest(sku=sku):
                spec = dict(code="k6", device_type=sku, firmware="9.0.8.6", features=0x1f, versions=[22, 19, 10])
                pad = build_pad("mock:pad0", 0, spec)
                entry = registry.probe_pad(pad, registry.blank(pad.path, "pad"), deep=True)
                self.assertIsNone(entry["error"])
                self.assertEqual((entry["code"], entry["dialect"], entry["device_type"]), ("k6", "gpa6", sku))
                self.assertEqual(entry["model"], model)
                self.assertEqual(registry.label(entry), model)
                self.assertEqual((entry["uid"], entry["firmware"]), (pad.uid, "9.0.8.6"))
                self.assertEqual(entry["format_versions"], (22, 19, 10))
                self.assertTrue(entry["features"]["trigger_haptic"])
                self.assertFalse(entry["features"]["haptic_grip"])
                with self.assertRaises(identity.WrongDevice):
                    xhaptics.FusionSession(pad, experimental=True, stream_grips=True).start()
                self.assertFalse(any(cmd == 0x53 for cmd, _ in pad.history))

    def test_unlisted_edition_routes_fusion_by_reported_grips(self):
        for flags in (0x1f, 0x9f):
            pad = FakeApex6(201, usb_product=0x2502, features=flags)
            with xhaptics.FusionSession(pad, experimental=True, expected_uid=pad.uid,
                                        stream_triggers=True, stream_grips=bool(flags & 128)) as session:
                self.assertEqual(session.info["device_type"], 201)
                self.assertEqual(session.info["haptic_grip"], bool(flags & 128))
                self.assertEqual(any(cmd == 0x53 and payload[1] == 0x12 for cmd, payload in pad.history),
                                 bool(flags & 128))

    def test_mock_json_apex_firmware_defaults_and_overrides(self):
        devices = [
            {"code": "k6", "device_type": 150, "firmware": "9.0.6.8"},
            {"code": "k6", "device_type": 150, "firmware": "9.0.8.6"},
            {"code": "k6", "device_type": 150, "firmware": "9.0.8.6",
             "versions": [22, 19, 10], "features": 0x7f},
            {"code": "k6", "firmware": "9.0.8.6"},
            {"code": "k6", "device_type": 152, "firmware": "9.0.4.1"},
        ]
        with tempfile.TemporaryDirectory() as temp:
            bus = Path(temp) / "bus.json"
            bus.write_text(json.dumps({"devices": devices, "hide_real": True}))
            mock.reset()
            self.addCleanup(mock.reset)
            with patch.dict(os.environ, {mock.ENV: str(bus)}):
                protocols = [gpa6.Protocol(mock.instance(f"mock:pad{i}")) for i in range(len(devices))]
                info = [p.info() for p in protocols]
                self.assertEqual([i["firmware"][0] for i in info], [0x9068, 0x9086, 0x9086, 0x9086, 0x9041])
                self.assertEqual([i["features_raw"] for i in info], [0x9f, 0x9f, 0x7f, 0x1f, 0x9f])
                self.assertEqual([p.versions() for p in protocols], [(22, 19, 10), (25, 110, 10)] * 2 + [(22, 19, 10)])
                capture = json.loads((ROOT / "tests/fixtures/apex6-hardware.json").read_text())
                for p in protocols[:2]:
                    self.assertEqual(p.motor_map()[1].hex(), capture["ram"]["6"]["hex"])
                self.assertEqual(info[3]["device_type"], 149)
                self.assertEqual(protocols[3].motor_map(), protocols[1].motor_map())

    def test_cli_tone_succeeds_when_firmware_refuses_saved_mode_replay(self):
        pad = FakeApex6()
        pad.faults[0x53] = deque([None] * 4 + ["packet_error"] * 4)
        argv = ["--device", pad.path, "--experimental",
                "tone", "--duration", "0.01", "--amplitude", "0"]
        stderr = io.StringIO()
        with patch("sys.stderr", stderr), \
                patch("flydigi.registry.open_pad", return_value=pad):
            self.assertEqual(apex6.command(argv, Context()), 0)
        self.assertNotIn("cleanup", stderr.getvalue())
        self.assertEqual(pad.runtime, {16: (0, b""), 17: (0, b"")})
        self.assertIsNone(pad._grip_session)

    def test_cli_reconnects_after_stream_write_failure(self):
        for faults, reconnect in ((["write_error"], True), (["write_error", "drop"], True),
                                  (["write_error"], False)):
            with self.subTest(faults=faults, reconnect=reconnect):

                pad, clock, sessions = FakeApex6(), Clock(), []
                original = pad.runtime.copy()
                class Session(waveform.GripSession):
                    def __init__(self, ctrl, **kwargs):
                        super().__init__(ctrl, clock=clock, **kwargs)

                    def start(self):
                        super().start()
                        if not sessions:
                            pad.faults[0x57] = deque(faults[:1])
                            if len(faults) == 2:
                                pad.faults[0xa1] = deque(faults[1:])
                        sessions.append(self)
                        return self

                def sleep(seconds):
                    clock.now += seconds

                argv = ["--device", pad.path, "--experimental"]
                if reconnect:
                    argv.append("--reconnect")
                argv.extend(["tone", "--duration", "0.05"])
                stderr = io.StringIO()
                with patch("sys.stderr", stderr), \
                        patch("flydigi.registry.open_pad", return_value=pad), \
                        patch("flydigi.registry.find", return_value={"path": pad.path, "uid": pad.uid}) as find, \
                        patch("flydigi.waveform.GripSession", Session), \
                        patch("time.monotonic", clock), patch("time.sleep", sleep):
                    if reconnect:
                        self.assertEqual(apex6.command(argv, Context()), 0)
                        self.assertEqual(len(sessions), 2)
                        self.assertEqual(sessions[-1].uid, pad.uid)
                        self.assertGreater(sessions[-1].sent, 0)
                        find.assert_called_once_with("uid:" + pad.uid, registry.KIND_PAD, deep=True)
                        self.assertIn("waiting for UUID " + pad.uid, stderr.getvalue())
                    else:
                        with self.assertRaises(OSError):
                            apex6.command(argv, Context())
                        find.assert_not_called()
                        self.assertEqual(len(sessions), 1)
                self.assertEqual(pad.runtime, original)
                self.assertIsNone(pad._grip_session)

    def test_selection_rechecks_uuid_after_node_reuse(self):
        pad = FakeApex6(uid="bb" * 16)
        entry = {"path": pad.path, "uid": "aa" * 16}
        with patch("flydigi.registry.find", return_value=entry), \
                patch("flydigi.registry.open_pad", return_value=pad), \
                patch.object(pad, "close", wraps=pad.close) as close:
            with self.assertRaisesRegex(identity.WrongDevice, "UUID changed"):
                registry.open_apex6("uid:" + "aa" * 16)
            close.assert_called_once_with()
        self.assertFalse(any(c == 0x53 for c, _ in pad.history))

    def test_mixed_bus_discovery_and_legacy_filters(self):
        with patch.dict(os.environ, FLYDIGI_MOCK_BUS="pad:k5,pad:k6,pad:f5"):
            mock.reset()
            try:
                with patch("flydigi.device.find_nodes", return_value=[]):
                    entries = registry.list_pads(deep=True)
                    self.assertEqual([e["code"] for e in entries], ["k5", "k6", "f5"])
                    self.assertEqual([e["code"] for e in registry.drivable_pads()], ["k5", "f5"])
                    entry = entries[1]
                    self.assertEqual(len(entry["uid"]), 32)
                    with registry.open_pad("uid:" + entry["uid"]) as ctrl:
                        self.assertEqual(ctrl.dialect, "gpa6")
            finally:
                mock.reset()

    def test_cli_info_opt_in_and_tone(self):
        env = dict(os.environ, FLYDIGI_MOCK_BUS="pad:k6")
        cmd = [sys.executable, str(ROOT / "tools/flydigi-apex6"), "--device", "mock:pad0"]
        info = subprocess.run(cmd + ["info"], env=env, capture_output=True, text=True)
        self.assertEqual(info.returncode, 0, info.stderr)
        self.assertEqual(len(json.loads(info.stdout)["uid"]), 32)
        refused = subprocess.run(cmd + ["tone"], env=env, capture_output=True, text=True)
        self.assertNotEqual(refused.returncode, 0)
        tone = subprocess.run(cmd + ["--experimental", "tone", "--duration", "0.03"],
                              env=env, capture_output=True, text=True)
        self.assertEqual(tone.returncode, 0, tone.stderr)
        self.assertIn("[MOCK]", tone.stderr)

    def test_cli_wav_and_default_selection_on_isolated_bus(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "haptics.wav"
            with wave.open(str(source), "wb") as out:
                out.setparams((4, 2, 48000, 0, "NONE", "not compressed"))
                out.writeframes(pcm([(0, 0, 5000, -5000)] * 1440, 4))
            bus = Path(directory) / "bus.json"
            bus.write_text(json.dumps({"hide_real": True, "devices": [
                {"kind": "pad", "code": "k5"}, {"kind": "pad", "code": "k6"}]}))
            result = subprocess.run([sys.executable, str(ROOT / "tools/flydigi-apex6"),
                                     "--experimental", "play", str(source)],
                                    env=dict(os.environ, FLYDIGI_MOCK_BUS=str(bus)),
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Apex 6", result.stderr)


if __name__ == "__main__":
    unittest.main()
