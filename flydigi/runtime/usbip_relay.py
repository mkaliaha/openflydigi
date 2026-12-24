# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Own one USB/IP device and its optional physical mask independently of any client."""
from contextlib import ExitStack
import select
import socket
import struct
import time

from .. import ds5_session, ds5_usbip, dsmode, usbip
from .relay_nodes import MaskedPad
from .relay_protocol import REPORT_INTERVAL, listen
from .relay_proxy import ControllerPort
from .relay_workers import Wakeup

CLIENT_GRACE = 3.0  # Leave time for the launcher to reap its child within STOP_GRACE.


def serve(args, log, *, route, launch=None):
    """The launcher may supply an initial client. Exiting it never releases USB."""
    port = ControllerPort()
    device = ds5_usbip.DualSense(on_output=port.on_output, on_haptics=port.on_haptics)
    server = usbip.Server(device)
    with Wakeup() as wake:
        server.worker.on_exit = wake.notify
        with dsmode.attached(server, args, log, route=route) as (selector, publish, mask), ExitStack() as stack:
            server.worker.check()
            monitor = None
            if mask:
                nodes = MaskedPad(selector, route, mask, publish, log)
                monitor = stack.enter_context(nodes.watch(port.nodes_changed, wake))
            path = ds5_session.endpoint(selector, ".usb")
            listener = stack.enter_context(listen(path))
            log(f"DualSense proxy for {selector} listening on {path}")
            child = None
            if launch:
                try:
                    child = stack.enter_context(launch(selector))
                except OSError as exc:
                    publish.applied("controller_error", f"Could not start the controller client. {exc}")
                    log(f"Could not launch the controller: {exc}. Waiting for a client.")
            stack.callback(port.close)
            stack.callback(_release_controller, port, log)
            try:
                _poll(server, wake.fd, port, listener, monitor, publish, log, child)
            except KeyboardInterrupt:
                log("stopping DualSense proxy")
            finally:
                if device.stalls:
                    log(f"stalled endpoints: {device.stalls}")


def _release_controller(port, log):
    # The current client may be an independent process. Keep the UUID and
    # mask until it has reset the pad and closed its end of the connection.
    if port.peer is not None:
        port.end_output()
        if not _peer_closed(port.peer, CLIENT_GRACE):
            log("Controller did not finish cleanup in time. Releasing USB.")


def _peer_closed(peer, timeout=0):
    # SOCK_SEQPACKET permits empty packets. Only a hangup releases ownership.
    poll = select.poll()
    poll.register(peer, select.POLLRDHUP)
    return bool(poll.poll(round(timeout * 1000)))


def _latest_input(peer):
    """Reports are snapshots. Discard superseded positions after a scheduling delay."""
    report = None
    try:
        # Bound each turn so a continuously writing client cannot starve Stop.
        for _ in range(64):
            report = peer.recv(ds5_usbip.INPUT_REPORT_LEN + 1, socket.MSG_DONTWAIT)
            if len(report) != ds5_usbip.INPUT_REPORT_LEN or report[0] != 1:
                return b""
        peer.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
        return None  # More queued. Finish draining on the next turn.
    except BlockingIOError:
        return report
    except OSError:
        return b""


def _poll(server, wake_fd, port, listener, monitor, publish, log, child=None):
    # Clients supply timed input reports. While idle or after a stalled client
    # release held buttons and keep responding to host polls at 4 ms intervals.
    neutral = ds5_usbip.neutral_report()
    sequence = 0
    last_sensor = 0
    sensor_offset = None
    due = 0.0
    pending = None
    expires = 0.0
    next_check = 0.0
    replaced = False
    while True:
        server.worker.check()
        if monitor:
            monitor.check()
        now = time.monotonic()
        if now >= next_check:
            if child is not None and child.poll() is not None:
                log(f"Initial controller exited ({child.returncode}). The USB proxy is still running.")
                if child.returncode and not replaced:
                    publish.applied("controller_error", f"Controller client exited with status {child.returncode}.")
                child = None
            next_check = now + .25
        peer = port.peer
        watch = [wake_fd, listener]
        if peer is not None:
            watch.append(peer)
        ready, _, _ = select.select(watch, [], [], max(0, due - time.monotonic()))
        if wake_fd in ready:
            server.worker.check()
            if monitor:
                monitor.check()
            return
        if peer in ready:
            pending = _latest_input(peer)
            # A closed socket can still have input queued. Drop that state
            # before accepting a replacement from the same poll.
            if _peer_closed(peer):
                port.close()
                publish.applied("client_pid", 0)
                log("Controller detached. Waiting for another client.")
                pending = None
            elif pending == b"" and not port.draining:
                port.end_output()
        if listener in ready:
            pid = port.accept(listener)
            if pid is not None:
                sensor_offset = None
                replaced = child is not None and pid != child.pid
                publish.applied("controller_error", "")
                publish.applied("client_pid", pid)
                log(f"Controller attached (PID {pid})")
        now = time.monotonic()
        if peer in ready:
            expires = now + .100
        elif now < due:
            continue
        if now >= expires or port.draining:
            pending = None
        due = now + REPORT_INTERVAL
        frame = bytearray(pending or neutral)
        frame[7] = sequence
        # Idle frames hold the delivered clock. A new source can start at
        # zero or use its own epoch. Preserve its deltas, including wrap.
        sensor = last_sensor
        if pending:
            stamp, = struct.unpack_from("<I", frame, 28)
            if sensor_offset is None:
                sensor_offset = last_sensor - stamp
            sensor = (stamp + sensor_offset) & 0xffffffff
        struct.pack_into("<I", frame, 28, sensor)
        if server.complete_one(ds5_usbip.EP_HID_IN, bytes(frame)):
            sequence = (sequence + 1) & 255
            last_sensor = sensor
            if pending:
                due = expires
                pending = None
