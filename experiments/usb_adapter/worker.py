#!/usr/bin/python3 -ISB
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Unprivileged USB report and PCM transport."""
import argparse
from contextlib import ExitStack, contextmanager
import errno
import os
from pathlib import Path
import select
import signal
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from experiments.usb_adapter.audio import Capture
from flydigi import ds5_session, ds5_usbip, dsmode
from flydigi.runtime.relay_protocol import listen
from flydigi.runtime.relay_proxy import ControllerPort
from flydigi.runtime.usbip_relay import _latest_input, _peer_closed


class Input:
    """The host polls at 4 ms. Always queue the newest snapshot for that poll."""
    def __init__(self):
        self.neutral = ds5_usbip.neutral_report()
        self.last = self.neutral
        self.expires = 0.0
        self.sent = 0
        self.sensor = 0
        self.changes = 0

    def update(self, report, now):
        if not report:
            self.expires = 0
            return
        if report[1:7] != self.last[1:7] or report[8:11] != self.last[8:11]:
            self.changes += 1
        self.last = report
        self.expires = now + .100

    def frame(self, now):
        frame = bytearray(self.last if now < self.expires else self.neutral)
        if now < self.expires:
            self.sensor, = struct.unpack_from("<I", frame, 28)
        else:
            struct.pack_into("<I", frame, 28, self.sensor)
        frame[7] = self.sent & 255
        return bytes(frame)


@contextmanager
def controller(port, selector, motors):
    if not selector:
        yield None
        return
    route = ds5_session.APEX6 if ds5_session.APEX6.accepts(selector) else ds5_session.LEGACY
    with ds5_session.claim(selector, route=route) as publish, listen(ds5_session.endpoint(selector, ".usb")) as sock:
        argv = [sys.executable, "-ISB", dsmode.RELAY, *dsmode.attach_args(selector, route)]
        if motors:
            argv.append("--motors")
        child = subprocess.Popen(argv)
        try:
            if not select.select([sock], [], [], 5)[0]:
                raise RuntimeError(f"Controller failed to attach (status={child.poll()})")
            pid = port.accept(sock)
            if pid != child.pid:
                raise RuntimeError("Unexpected controller peer")
            publish.applied("client_pid", pid)
            yield port.peer
        finally:
            port.end_output()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.terminate()
                try:
                    child.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
            finally:
                port.close()


def stream(args, state):
    port = ControllerPort()
    source = Input()
    with ExitStack() as stack:
        peer = stack.enter_context(controller(port, args.device, args.motors))
        capture = None
        watch = [args.hid]
        if peer is not None:
            watch.append(peer)
        if args.card:
            capture = Capture(args.card)
            stack.callback(capture.close)
            watch.append(capture.fd)
        received = frames = 0
        check_at = log_at = 0.0
        try:
            while True:
                now = time.monotonic()
                if now >= check_at:
                    if state.read_text().strip() != "configured":
                        return
                    check_at = now + .1
                if now >= log_at:
                    print(f"IN={source.sent} changes={source.changes} OUT={received} "
                          f"PCM={frames} restarts={capture.xruns if capture else 0}")
                    log_at = now + 5
                ready, write, _ = select.select(watch, [args.hid], [], .1)
                if peer in ready:
                    report = _latest_input(peer)
                    if report == b"" or _peer_closed(peer):
                        raise RuntimeError("Controller relay stopped")
                    if report is not None:
                        source.update(report, time.monotonic())
                if args.hid in ready:
                    data = os.read(args.hid, 64)
                    if data and data[0] == 2:
                        port.on_output(data)
                        received += 1
                if write:
                    try:
                        if os.write(args.hid, source.frame(time.monotonic())) != 64:
                            raise RuntimeError("Short HID report write")
                        source.sent += 1
                    except BlockingIOError:
                        pass
                if capture and capture.fd in ready:
                    pcm = capture.read()
                    if pcm:
                        port.on_haptics(pcm, [(0, len(pcm), 0, 0)])
                        frames += len(pcm) // 8
        except OSError as exc:
            if exc.errno not in (errno.ESHUTDOWN, errno.ENODEV) or state.read_text().strip() == "configured":
                raise
        finally:
            print(f"Session ended IN={source.sent} OUT={received} PCM={frames}")


def run(args):
    if os.getuid() == 0:
        raise RuntimeError("Run the USB worker as an ordinary user")
    state = Path("/sys/class/udc") / args.udc / "state"
    while True:
        print("Waiting for host")
        while state.read_text().strip() != "configured":
            time.sleep(.1)
        print("Host configured")
        stream(args, state)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("hid", type=int)
    parser.add_argument("udc")
    parser.add_argument("--card")
    parser.add_argument("--device")
    parser.add_argument("--motors", action="store_true")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
        run(parser.parse_args())
    except KeyboardInterrupt:
        pass
