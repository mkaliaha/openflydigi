# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Exercise the shared 2401 receiver path against replay-vader5's in-memory firmware.

The descriptor, receiver name, reply readiness and timing are synthetic. Only
the command dispatcher and explicitly advanced tasks run in the emulator.
"""
from collections import Counter, deque
from contextlib import contextmanager
from io import BytesIO
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from flydigi import device, evdev, registry
from flydigi.application import gpa6_edit
from flydigi.application.restore import preview
from flydigi.domain.devices import Driver
from flydigi.drivers import bus, gpa6_live, vader5
from flydigi.storage import vader5 as packages


NODE = "mock:receiver-2401"
DESCRIPTOR = bytes.fromhex("06 a0 ff 09 01 a1 01 75 08 95 20 91 02 81 02 c0")
READS = {1, 4, 7, 16, 0xa1, 0xa3}
WRITES = {0xa0, 0xa4, 0xa7, 0x53}


class Receiver:
    def __init__(self, firmware):
        self.firmware = firmware
        self.pending = deque()
        self.commands = Counter()
        self.recovered = False
        self.now = 0.0

    def write(self, fd, data):
        assert fd is self and data[:3] == b"\x00\x5a\xa5"
        command = data[3]
        assert len(data) in (32, 33)
        if len(data) == 32:
            # The named Vader starts with legacy discovery before GPA6 fallback.
            assert command in (1, 16)
        if command not in READS:
            assert self.recovered and command in WRITES, f"unexpected command {command:#x}"
        self.commands[len(data), command] += 1
        self.pending.extend(self.firmware.send(data.ljust(33, b"\0")))
        return len(data)

    def select(self, readers, writers, errors, timeout):
        assert readers == [self] and not writers and not errors
        if self.pending:
            return readers, [], []
        self.now += timeout
        return [], [], []

    @contextmanager
    def attached(self):
        # Replace module references, never the process-wide os/select APIs.
        # No node enumeration, descriptor lookup, or open can fall through.
        def open_node(path, flags):
            assert path == NODE
            return self

        def register(fd, events):
            assert fd is self and events == 0

        # The synthetic descriptor remains connected for this entire claim.
        poller = SimpleNamespace(register=register, poll=lambda timeout: [])
        files = SimpleNamespace(path=os.path, O_RDWR=os.O_RDWR, O_NONBLOCK=os.O_NONBLOCK,
                                open=open_node, close=lambda fd: None, write=self.write,
                                read=lambda fd, size: self.pending.popleft())
        locks = SimpleNamespace(LOCK_UN=8, LOCK_EX=2, LOCK_NB=4, flock=lambda fd, op: None,
                                ioctl=lambda fd, op, data: struct.pack("=IHH", 3, device.VID, 0x2401))
        clock = SimpleNamespace(time=lambda: self.now, monotonic=lambda: self.now)
        with patch.multiple(device, create=True, os=files, fcntl=locks, time=clock,
                            select=SimpleNamespace(select=self.select, poll=lambda: poller),
                            hid_ids=lambda node: (device.VID, 0x2401),
                            hid_name=lambda node: "Flydigi Vader 5 Pro",
                            open=lambda path, mode: BytesIO(DESCRIPTOR)), \
                patch.multiple(bus, find_nodes=lambda family: [NODE], open_pad=device.Controller):
            yield


def check_recording(ctrl, uid, slot):
    """Deliver 17 X taps via synthetic evdev input on the qualified receiver."""
    read_fd, write_fd = os.pipe()
    try:
        for i in range(34):
            stamp = divmod(i * 75000, 1000000)
            os.write(write_fd, struct.pack(evdev._EVENT_FMT, *stamp, evdev.EV_KEY, evdev.BTN_X, 1 - i % 2))
            os.write(write_fd, struct.pack(evdev._EVENT_FMT, *stamp, evdev.EV_SYN, evdev.SYN_REPORT, 0))
        with patch.object(evdev, "usb_device_of_hidraw", return_value="/usb/receiver"), \
                patch.object(evdev, "find_device", return_value=(f"/proc/self/fd/{read_fd}", "gamepad")), \
                patch.object(evdev, "input_belongs_to", return_value=True):
            steps = gpa6_live.record(ctrl, driver=Driver.VADER5, expected_uid=uid, expected_slot=slot,
                                     stop=Event(), seconds=.5)
        assert [(s["key"], s["event"]) for s in steps] == [("x", 1), ("x", 0)] * 16
    finally:
        os.close(read_fd)
        os.close(write_fd)


def run(firmware) -> None:
    """Compare numbered and unnumbered GPA6 snapshots, then save and restore all four RAM blocks."""
    if not __debug__:
        raise RuntimeError("Firmware acceptance requires Python assertions")
    uid = firmware.boot().uid()
    direct = vader5.snapshot(firmware, expected_uid=uid)
    receiver = Receiver(firmware)
    with receiver.attached(), TemporaryDirectory() as directory:
        target = registry.resolve_vader5("uid:" + uid)
        assert target.driver is Driver.VADER5 and target.uid == uid
        assert target.observation.report_layout == (0, 32, (0,))
        assert receiver.commands[32, 1] and receiver.commands[33, 1]
        with bus.open_gpa6_pad(target.observation.path) as ctrl:
            assert not ctrl.unnumbered_legacy and ctrl.dialect == "gpa6"
            assert vader5.snapshot(ctrl, expected_uid=uid)["blocks"] == direct["blocks"]
            original = vader5.read_config(ctrl, expected_uid=uid)
            check_recording(ctrl, uid, original.cfg_id)
            assert not firmware.store
            wanted = gpa6_edit.edited(original, {
                "settings": {"sleep_time": 42}, "lighting": {"mode": 0},
                "vibration": {"right": {"enabled": False}},
                "bindings": [{"source": "c", "activators": [{"type": "simple", "target": "x"}]}],
            })
            assert all(original.blocks()[ram] != wanted.blocks()[ram] for ram in (1, 4, 5, 6))

            def publish(path, expected, before):
                assert before.matches_snapshot(expected)
                packages.publish_recovery(path, before)
                receiver.recovered = True

            def reload(expected, output):
                receiver.recovered = False
                assert firmware.activate() == [0] and firmware.step(1 << 16) == output
                firmware.call(0x22e34)  # Run the deferred storage task after A7.
                firmware.boot(reload=True)
                observed = vader5.read_config(ctrl, expected_uid=uid)
                assert observed.matches_snapshot(expected) and firmware.step(1 << 16) == output
                return observed

            source = Path(directory) / "original.json"
            applied = vader5.write_config(
                ctrl, wanted, expected_uid=uid, expected_slot=original.cfg_id, expected_config=original,
                publish_recovery=lambda before: publish(source, original, before), save=True)
            assert applied.matches_snapshot(wanted)
            current = reload(wanted, 4)  # Physical C now emits X.
            review = preview(packages.load_package(source), current.freeze(), save=True)
            recovery = Path(directory) / "edited.json"
            verified = vader5.Gpa6Vader5(ctrl, uid).restore(
                review, load=packages.load_package, publish_recovery=lambda before: publish(recovery, current, before))
            assert verified.same_baseline(original.freeze())
            reload(original, 0)
            assert packages.load_config(recovery).matches_snapshot(wanted)
            assert receiver.commands[33, 0xa7] == 2 and not receiver.pending
    print("Vader 7.2.2.8 simulated 2401: discovery, four-block edit, C to X, Save, reload and restore passed")
