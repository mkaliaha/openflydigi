# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Flydigi controller transport over Linux hidraw.

Packet framing (verified on Apex 5, wired and dongle):
    [0] report id 0x03
    [1] 0x5A
    [2] 0xA5
    [3] command id
    [4] payload length
    [5..] payload          -- 32 bytes total

Replies arrive on report 0x04. After stripping the report-id byte,
data[2] is the echoed command id and data[5] is the success flag.

Several processes drive this pad at once -- the desktop app polls it, a
per-game driver rewrites trigger effects as often as every 50 ms, and the
config editor streams whole profiles -- so an exchange is not just a write.
See `Controller.claim`.
"""
from __future__ import annotations

import contextlib
import fcntl
import glob
import os
import select
import struct
import threading
import time

from . import gpa6
from .domain.models import APEX5_PRODUCT, CD2_PRODUCT, PAD_PRODUCTS, VADER5_PRODUCT

# Keep the existing transport imports for effects, mapping and screen
# until their packet builders move into codecs.
from .codecs.legacy.framing import (
    MAGIC1, MAGIC2, PACKET_LEN, REPORT_ID_OUT, ack_ok, acked, build, checksum, checksummed,
)

VID = 0x37D7

# On the unnumbered 2401 interface the receiver can suppress a duplicate
# request. Retry only the known reads (including slot-addressed reads) and
# the indexed transfer headers/data for mapping, lighting and macros.
# A lost ACK can mean a command already took effect. Settings, restarts,
# selection (162), flash commits (166/171), reset (175) and unknown commands
# must go out once, even when the caller supplied a reply predicate.
_RECEIVER_READS = frozenset((1, 2, 3, 4, 16, 161, 163, 167, 172))
_RECEIVER_TRANSFERS = frozenset((164, 165, 168, 169, 173, 174))

# Vendor collection: usage page 0xffa0. Identical on wired and dongle.
VENDOR_DESC_PREFIX = b"\x06\xa0\xff"

# **The vendor id and the descriptor prefix do not identify a pad.** The CD2
# charging dock is 37d7 too, and its report descriptor also begins 06 a0 ff, so
# for as long as this matched on those two alone it would hand a caller the
# dock. Measured here: with the pad asleep -- which takes it off the USB bus
# entirely, leaving no pad node at all -- `find_device()` returned the dock's
# /dev/hidraw7, and every ungated tool would have written pad packets at it.
#
# The sort order is a second, narrower way in rather than the main one. hidraw
# hands out the lowest free minor, so a pad that sleeps and returns reclaims
# the minors it freed and lands *below* a dock plugged in after it -- observed
# twice this session. What it takes to lose the race is the dock being attached
# first, or the string sort putting "hidraw10" before "hidraw7".
#
# What tells them apart is the product id's top nibble, which is what Flydigi
# key on as well: `ControllerHidManager` takes `pid >> 12 == 2`,
# `ChargerHidManager` takes `pid >> 12 == 6` and `CoolerHidManager` takes
# `pid & 0xff00 == 0x1000`. The three sets are disjoint, which is why Space
# Station never had this problem. Their controller test carries a third clause,
# `pid >> 8 != 8`, that cannot fire once the nibble is 2; it is not reproduced.
#
# Discovery also lists unsupported controllers. Only a verified USB product
# on the opened handle can supply family evidence for an unlisted edition.
FAMILY_PAD = 2
FAMILY_DOCK = 6
# `CoolerHidManager` tests `pid & 0xff00 == 0x1000`, which is this nibble with
# an 8-bit model space under it. Named so a message can say what was looked
# for; nothing here drives one.
FAMILY_COOLER = 1

FAMILY_NAMES = {FAMILY_PAD: "controller", FAMILY_DOCK: "charging dock",
                FAMILY_COOLER: "cooler"}

CMD_GET_INFO = 0x01
CMD_RUMBLE = 0x12
CMD_SET_FORCE_TRIGGER = 81
CMD_SET_FORCE_TRIGGER_GRIP = 82
# Historical SDK command numbers. Current Apex 6 framing and payloads live in
# gpa6.py; these constants do not make the legacy packet builder compatible.
CMD_K6_TRIGGER_MODE = 83
CMD_K6_TRIGGER_WAVEFORM = 85
CMD_K6_TRIGGER_REALTIME = 87

SIDE_LEFT = 1
SIDE_RIGHT = 2
# **The pad ignores this one.** It is in Flydigi's `ForceTriggerSide` enum, and a
# trigger command carrying it ACKs and does nothing -- measured at full
# resistance with rumble pulses marking the phases, twice, against per-side
# commands that worked every time in between. Their own SDK never produces it
# either: `SetForceTriggerConfigImpl` takes a left config and a right config and
# sends two commands. So send one command per trigger; everything in this
# repository does, which is why the trap went unnoticed for so long.
SIDE_BOTH = 3

# How long to wait for another process to finish its exchange. Generous on
# purpose: the longest thing anyone here holds the pad for is a config write,
# which streams up to 42 packets and waits for an ACK on each. A lock is
# released by the kernel when its holder's file closes, crash included, so
# waiting cannot be waiting on a corpse.
CLAIM_TIMEOUT = 5.0
CLAIM_POLL = 0.002


class DeviceNotFound(Exception):
    pass


class DeviceBusy(Exception):
    """Another process held the pad for longer than we were willing to wait."""


def hid_ids(node):
    """(vendor, product) for a hidraw node, or None if it declares neither.

    From `HID_ID=<bus>:<vendor>:<product>` in the node's uevent, all three
    zero-padded to eight hex digits.
    """
    try:
        with open(f"/sys/class/hidraw/{node}/device/uevent") as fh:
            for line in fh:
                if line.startswith("HID_ID="):
                    parts = line.strip().split("=", 1)[1].split(":")
                    if len(parts) == 3:
                        return int(parts[1], 16), int(parts[2], 16)
    except (OSError, ValueError):
        return None
    return None


def _usb_product(fd, ids):
    """Match sysfs against the opened hidraw handle, including relay-passed fds."""
    if not ids or ids[0] != VID or (ids[1] not in PAD_PRODUCTS and ids[1] != CD2_PRODUCT):
        return None
    # Linux HIDIOCGRAWINFO, struct hidraw_devinfo (bus, vendor, product).
    try:
        bus, vendor, product = struct.unpack("=IHH", fcntl.ioctl(fd, 0x80084803, bytes(8)))
    except OSError:
        return None  # Known DeviceTypes still work without USB evidence.
    if (vendor, product) != ids:
        raise DeviceNotFound("HID identity changed while opening controller")
    return product if bus == 0x03 else None  # BUS_USB


def hid_name(node):
    """`HID_NAME` for a hidraw node, or "". The product string, as the kernel
    saw it -- "Flydigi APEX5 Wireless", "flydigi Flydigi CD2"."""
    try:
        with open(f"/sys/class/hidraw/{node}/device/uevent") as fh:
            for line in fh:
                if line.startswith("HID_NAME="):
                    return line.strip().split("=", 1)[1]
    except OSError:
        pass
    return ""


def find_nodes(family=FAMILY_PAD):
    """Every Flydigi command interface of one device family, in node order.

    The family nibble picks the kind of device. The descriptor prefix then
    picks the vendor collection, and is applied **to pads only** -- which is
    where the reference applies it and where it is needed: a pad publishes a
    keyboard/mouse node under the same ids, and only its second interface
    carries `06 a0 ff`. `ChargerHidManager.FindSpecialHidDevice` tests the
    vendor id and the nibble and nothing else, so requiring a usage page of a
    dock would be this project inventing a condition Flydigi do not have, and
    would silently hide any dock that ordered its collections differently.
    """
    for path in sorted(glob.glob("/dev/hidraw*")):
        node = os.path.basename(path)
        ids = hid_ids(node)
        if ids is None or ids[0] != VID or (ids[1] >> 12) != family:
            continue
        if family != FAMILY_PAD:
            yield path
            continue
        try:
            with open(f"/sys/class/hidraw/{node}/device/report_descriptor", "rb") as fh:
                descriptor = fh.read()
                if ids[1] in gpa6.PRODUCT_IDS:
                    try:
                        gpa6.report_layout(descriptor)
                    except gpa6.ProtocolError:
                        continue
                    yield path
                elif descriptor[:3] == VENDOR_DESC_PREFIX:
                    yield path
        except OSError:
            continue


class Controller:
    """Open handle to the vendor interface.

    The node stays open to anyone -- Steam Input holds it too -- and nothing
    here tries to prevent that. What `claim` prevents is our own processes
    talking over each other; see below.
    """

    dialect = "legacy"
    unnumbered_legacy = False

    def __init__(self, path: str, *, fd: int | None = None):
        self.path = path
        node = os.path.basename(self.path)
        ids = hid_ids(node)
        if ids and ids[0] == VID and ids[1] in gpa6.PRODUCT_IDS:
            with open(f"/sys/class/hidraw/{node}/device/report_descriptor", "rb") as fh:
                descriptor = fh.read()
            # A named 2401 can carry either protocol. Keep the actual HID
            # layout so discovery or an explicit GPA6 open can bind it once.
            if ids[1] == VADER5_PRODUCT and "vader" in hid_name(node).lower():
                self._receiver_layout = gpa6.report_layout(descriptor, unnumbered_size=PACKET_LEN)
                self.unnumbered_legacy = True
            else:
                self.report_layout = gpa6.report_layout(descriptor)
                self.dialect = "gpa6"
        self.fd = os.dup(fd) if fd is not None else os.open(self.path, os.O_RDWR | os.O_NONBLOCK)
        try:
            self.usb_product = _usb_product(self.fd, ids)
            if self.usb_product == APEX5_PRODUCT:
                with open(f"/sys/class/hidraw/{node}/device/report_descriptor", "rb") as fh:
                    if fh.read(3) != VENDOR_DESC_PREFIX:
                        raise DeviceNotFound("Expected an Apex 5 vendor interface")
        except (DeviceNotFound, OSError):
            self.close()
            raise
        # flock is per *open file description*, so two Controllers in one
        # process already exclude each other -- but two threads sharing one
        # Controller would not. This covers that case; between them the pair
        # is exclusive whichever way the caller is arranged.
        self._threads = threading.RLock()
        self._depth = 0

    def check_connected(self):
        """Check this open handle without writing to the pad or consuming input."""
        if self.fd is None:
            raise OSError("controller closed")
        poll = select.poll()
        # ERR, HUP and NVAL are returned even with no requested events.
        # A reused /dev/hidrawN path cannot make the old handle live again.
        poll.register(self.fd, 0)
        if poll.poll(0):
            raise OSError(f"controller disconnected: {self.path}")

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @contextlib.contextmanager
    def claim(self, timeout=CLAIM_TIMEOUT):
        """Hold the pad for one exchange, excluding our own other processes.

        `send` takes this for a single packet, which is enough for the effect
        commands. Wrap a *sequence* in it by hand -- a config write is a
        header, up to 42 packets and a save, and half of one interleaved with
        anything else is the failure worth preventing.

        The lock is `flock(2)`, which is advisory: it binds only processes that
        ask for it. That is the right kind of lock here rather than a
        limitation to apologise for. Everything in this project goes through
        this class, so our own processes are covered; Steam and SDL hold the
        same node, will not take the lock, and **must not be excluded** -- the
        vendor interface keeps working with Steam Input on, which is what lets
        trigger effects run in games Steam has taken the pad for. A lock that
        shut them out would break a working configuration to fix nothing.

        What it does not cover: Steam's own writes can still land between ours.
        Harmless for effects, which the next frame overwrites, and a risk only
        for a config write -- a rare, deliberate action, not something a game
        triggers.

        Re-entrant, so a claimed sequence can call `send` freely.
        """
        if not self._threads.acquire(timeout=timeout):
            raise DeviceBusy(f"another thread is using {self.path}")
        try:
            if self._depth == 0:
                self._flock(timeout)
            self._depth += 1
            try:
                yield self
            finally:
                self._depth -= 1
                if self._depth == 0:
                    fcntl.flock(self.fd, fcntl.LOCK_UN)
        finally:
            self._threads.release()

    def _flock(self, timeout):
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise DeviceBusy(
                        f"another process has held {self.path} for more than "
                        f"{timeout:g}s") from None
                time.sleep(CLAIM_POLL)

    def _drain(self):
        """Throw away replies that arrived before we asked anything.

        Replies are broadcast to every reader of the node, so a poll by the
        desktop app lands in a driver's buffer and vice versa. Read under the
        claim, so anything already waiting provably belongs to an exchange that
        is over -- and `ack_ok` matches on the command byte alone, which would
        otherwise be happy to accept it.
        """
        while True:
            ready, _, _ = select.select([self.fd], [], [], 0)
            if not ready:
                return
            try:
                if not os.read(self.fd, 65 if self.dialect == "gpa6" else 64):
                    return
            except BlockingIOError:
                return

    def send(self, buf, wait=0.3, until=None, *, before_retry=None, single_attempt=False):
        """Write a packet and collect replies for `wait` seconds.

        `until` is a predicate on the replies so far; when it returns true the
        collection stops early. Without it this always waits the full `wait`,
        which is right when the answer may arrive in several packets and no
        caller can say how many -- a config read streams 42 of them.

        It is wrong for a long stream of one-for-one exchanges. A screen frame
        is over a thousand packets, each acked by exactly one reply, and waiting
        out the timeout on every one of them turns a two-second upload into nine
        minutes. Pass `until` there and the wait becomes a ceiling rather than a
        cost.
        """
        if not self.unnumbered_legacy:
            return self._send_report(buf, wait, until)
        if len(buf) != PACKET_LEN or buf[:3] != bytes((REPORT_ID_OUT, MAGIC1, MAGIC2)):
            raise ValueError("Expected a 32-byte legacy vendor command")
        report = b"\0" + bytes(buf[1:])
        command = report[3]
        retryable = command in _RECEIVER_READS or command in _RECEIVER_TRANSFERS
        # A dropped status check ends the pair. Retry the complete
        # verification sequence on transfers that require it.
        attempts = 3 if retryable and not single_attempt and until is not None and wait > 0 else 1
        with self.claim():
            for attempt in range(attempts):
                # Reads and headers can select a slot. Data packets target
                # whichever slot is active at dispatch, including on retry.
                if attempt and before_retry is not None:
                    before_retry()
                replies = self._send_report(report, wait, until)
                if replies:
                    return replies
                # PR #3 measured suppression of consecutive identical reads.
                # A different read lets a retry through even across handles.
                if attempt == 0 and attempts > 1 and command in _RECEIVER_READS:
                    separator = checksummed(1 if command == 16 else 16)
                    self._send_report(b"\0" + separator[1:], 0.25, bool)
        return []

    def select_gpa6(self):
        """Bind an ambiguous receiver to native GPA6 framing for this open only."""
        if not self.unnumbered_legacy:
            raise ValueError("Expected an unnumbered Vader receiver")
        self.report_layout = self._receiver_layout
        self.unnumbered_legacy = False
        self.dialect = "gpa6"

    def _send_report(self, buf, wait, until):
        if self.dialect == "gpa6":
            if (len(buf) != self.report_layout.output_size + 1
                    or buf[0] != self.report_layout.output_id
                    or buf[1:3] != b"\x5a\xa5"):
                raise gpa6.ProtocolError("legacy packets are refused on GPA6 devices")
        with self.claim():
            # Apex 6 firmware 9.0.6.8 suppresses identical control requests
            # repeated within 100 ms. Pace only exact repeats; waveform frames
            # (0x57) must keep their 8 ms cadence, including repeated silence.
            # For acknowledged requests, count from the previous reply so
            # receiver latency cannot shorten the firmware's quiet interval.
            if self.dialect == "gpa6" and buf[3] != 0x57:
                previous, sent_at = getattr(self, "_gpa6_last_control", (None, 0))
                if previous == bytes(buf):
                    delay = 0.100 - (time.monotonic() - sent_at)
                    if delay > 0:
                        time.sleep(delay)
            self._drain()
            if os.write(self.fd, bytes(buf)) != len(buf):
                raise OSError("short HID report write")
            if self.dialect == "gpa6" and buf[3] != 0x57:
                self._gpa6_last_control = bytes(buf), time.monotonic()
            replies = []
            deadline = time.time() + wait
            while time.time() < deadline:
                ready, _, _ = select.select(
                    [self.fd], [], [], max(0.0, deadline - time.time()))
                if not ready:
                    continue
                data = os.read(self.fd, 65 if self.dialect == "gpa6" else 64)
                if self.unnumbered_legacy:
                    if len(data) != PACKET_LEN or data[:3] != buf[1:4]:
                        continue
                    data = b"\x04" + data  # existing legacy parsers include the report ID
                if data:
                    if self.dialect == "gpa6" and buf[3] != 0x57:
                        reply = self.report_layout.unwrap(data)
                        if reply[:3] == bytes((0x5a, 0xa5, buf[3])):
                            self._gpa6_last_control = bytes(buf), time.monotonic()
                    replies.append(data)
                    if until is not None and until(replies):
                        break
            return replies

    def command(self, cmd_id, payload=b"", wait=0.3, until=None):
        return self.send(build(cmd_id, payload), wait=wait, until=until)

    ack_ok = staticmethod(ack_ok)
