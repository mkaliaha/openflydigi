# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Shared picture-resource serial transport for Apex 5 and Apex 6 screens.

**This is the path that works on a k5**, and the HID picture family in
`screen.py` is not -- see PROTOCOL.md §8b. That one ACKs every packet, echoes
every field, and never changes the display, because on this pad the panel is
driven by a separate Freq chip that the main chip does not forward to. Space
Station's older `upload_pic2screen` branches `deviceCode == "k5"` to here.
The newer Apex 6 engine also uses this transport, with GPA6-specific upgrade
entry in `drivers/screens.py` and `Driver.APEX6` for its newer packet/ACK behavior.

The shape of it, traced through all four of their layers:

    1. convert the frames to the 25604-byte LVGL images of `screen.py`
    2. HID command 31, chipModule = CHIP_SCREEN -- the bootloader tty appears
    3. wait for a USB CDC serial device, VID FFAA PID 5555
    4. talk the UART OTA below at 921600 8N1
    5. the pad syncs for ~15 s and reboots itself

**On command 31, and why this module exists despite the standing rule against
it.** The rule is about *program* images: four bootloader vendors, no recovery,
a dozen independently flashable chips. A picture upload is a different operation
that happens to share the transport, and three things separate them. The picture
base address is **read back from the chip** rather than chosen here, and every
erase and write is `base + offset`, so nothing this module sends can address the
program region -- reaching it needs `ScreenUpgradeType.PROGRAM`, which is not
implemented here and should not be. `PicResetDevice` is a defined way out. And
the factory image ships with Space Station as
`Configs/Controller/k5/default/default_screen_image_<deviceType>.bin`, so a bad
upload has a documented repair rather than only a power cycle.

That is the argument for this one operation. It does not extend to flashing
anything else, and `enter_upgrade_mode` deliberately takes no chip argument.
"""
from dataclasses import dataclass
import glob
import os
import select
import struct
import time
from typing import Callable

from . import blobs
from .application.screens import OtaError, apex6_frame_rate
from .domain.devices import Driver
from .codecs import panel

CMD_SWITCH_USB = 31
CHIP_SCREEN = 4

# Opcodes. Note the enum in `OtaNewUpdater` numbers PicGetVersion 10 and
# PicGetBaseAddr 11, but the state machine fetches the base address *first* --
# read the transitions, not the declaration order.
OP_ERASE = 3
OP_WRITE = 5
OP_PIC_GET_VERSION = 10
OP_PIC_GET_BASE = 11
OP_PIC_RESET = 12

# `ScreenUpgradePicType`. Space Station sends PNG for a single frame and GIF for
# an animation, which is about how many frames there are rather than what the
# user's file was.
PIC_TYPE_GIF = 1
PIC_TYPE_PNG = 2

USB_VID = 0xFFAA
USB_PID = 0x5555
BAUD_ATTR = "B921600"

ERASE_BLOCK = 4096
WRITE_CHUNK = 55

# Their timer ticks every 300 ms and gives up after 60 of them.
REPLY_TIMEOUT = 18.0
PORT_TIMEOUT = 30.0
SWITCH_SETTLE = 5.0            # Space Station's own hard-coded wait

# The length field is a per-opcode constant and **not** the length of what
# follows. Three of the five disagree with their own payloads: PicGetVersion
# says 6 and sends none, EraseSector says 6 and sends 4, WriteData says 64 --
# the whole packet -- and sends 61. Copied rather than computed, because a
# derived length would be right twice and wrong three times.
LENGTH_FIELD = {
    OP_PIC_GET_BASE: 4,
    OP_PIC_GET_VERSION: 6,
    OP_ERASE: 6,
    OP_WRITE: 64,
    OP_PIC_RESET: 8,
}


# -- the checksum ---------------------------------------------------------
#
# A CRC-32 variant of Flydigi's own, and not any standard one. It uses the
# ordinary reflected table but indexes it with bits 8..15 of the running value
# rather than the top byte, and it runs in C# `int` -- 32-bit, signed, with
# division that truncates toward zero where Python's floors. All three of those
# change the answer, so this is written to emulate the arithmetic rather than to
# look like a CRC.

_POLY_TABLE = None


def _table():
    global _POLY_TABLE
    if _POLY_TABLE is None:
        table = []
        for index in range(256):
            value = index
            for _ in range(8):
                value = (value >> 1) ^ (0xEDB88320 if value & 1 else 0)
            table.append(value)
        _POLY_TABLE = table
    return _POLY_TABLE


def _to_signed(value):
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value & 0x80000000 else value


def checksum(data):
    """Flydigi's `AppOtasCrcCal`, faithful to its C# integer semantics."""
    table = _table()
    crc = 0
    for byte in data:
        # `crc / 256` in C#: truncates toward zero, so it is not `crc >> 8` once
        # the value has gone negative.
        quotient = int(crc / 256)
        crc = _to_signed(crc << 8)
        crc = _to_signed(crc ^ _to_signed(table[(quotient ^ byte) & 0xFF]))
    return crc & 0xFFFFFFFF


# -- getting the pad into upgrade mode ------------------------------------


def enter_upgrade_mode(ctrl, wait=0.5, *, before_dispatch=None):
    """HID command 31 for the **screen chip only**. A bootloader tty appears.

    Takes no chip argument on purpose. Command 31 is a one-way door for chips we
    have no flashing protocol for; this module has one for exactly the screen,
    so this function can reach exactly the screen.

    Returns True if the pad acknowledged. A False return is not conclusive: the
    wired Apex 5 can stop answering immediately. Wait for the serial device
    on the original USB port. A wireless receiver can reuse the same HID IDs.
    """
    # The Apex 5 screen has a separate USB identity. Never let an existing
    # bootloader satisfy the wait for a newly switched controller.
    if find_ports():
        raise OtaError("screen bootloader already connected. Disconnect it or recover "
                       "the intended screen with flydigi-screen and an explicit --port")
    if before_dispatch is not None:
        before_dispatch()
    payload = bytes([CHIP_SCREEN])
    try:
        replies = [r[1:] for r in ctrl.send(blobs.build(CMD_SWITCH_USB, payload), wait=wait)
                   if len(r) > 7]
    except OSError:
        return False
    return any(body[2] == CMD_SWITCH_USB for body in replies)


def find_ports(*, usb_root=None, vid=USB_VID, pid=USB_PID):
    """Bootloader ttys, optionally restricted to one physical USB port."""
    from . import evdev
    found = []
    for path in sorted(glob.glob("/sys/class/tty/ttyACM*") + glob.glob("/sys/class/tty/ttyUSB*")):
        root = evdev.usb_device(os.path.join(path, "device"))
        if root is None or (usb_root is not None and root != usb_root):
            continue
        try:
            with open(os.path.join(root, "idVendor")) as stream:
                have_vid = int(stream.read().strip(), 16)
            with open(os.path.join(root, "idProduct")) as stream:
                have_pid = int(stream.read().strip(), 16)
        except (OSError, ValueError):
            continue
        if (have_vid, have_pid) == (vid, pid):
            found.append("/dev/" + os.path.basename(path))
    return found


def open_bootloader(port, *, usb_root=None):
    """Verify a detected or explicitly selected tty again on the open descriptor."""
    from . import evdev
    port = os.path.realpath(port)
    ports = find_ports(usb_root=usb_root)
    if port not in ports:
        raise OtaError("port is not the selected FFAA:5555 screen bootloader")
    if usb_root is not None and len(ports) != 1:
        raise OtaError("multiple screen bootloaders on the selected USB port")
    root = evdev.usb_device(f"/sys/class/tty/{os.path.basename(port)}/device")
    if root is None or (usb_root is not None and root != usb_root):
        raise OtaError("cannot identify the selected bootloader's USB device")
    return OtaLink(port, usb_root=root)


def wait_for_port(usb_root, *, legacy=False, timeout=PORT_TIMEOUT):
    """Require the selected USB device throughout automatic discovery."""
    if not usb_root:
        raise OtaError("automatic screen handover needs a USB root")
    deadline = time.monotonic() + timeout
    while True:
        # Use a single scan. A tty can appear between independent root
        # and global scans. Apex 5 refuses any competing bootloader.
        candidates = find_ports() if legacy else find_ports(usb_root=usb_root)
        if len(candidates) > 1:
            raise OtaError("multiple screen bootloaders. Recover with an explicit --port")
        if candidates:
            path = candidates[0]
            if legacy:
                from . import evdev
                root = evdev.usb_device(f"/sys/class/tty/{os.path.basename(path)}/device")
                if not root:
                    raise OtaError("Cannot verify the screen bootloader's USB path")
                if root != usb_root:
                    raise OtaError(f"Screen bootloader {path} appeared on a different USB port. "
                                   "Verify the intended tty and recover with an explicit --port")
            return path
        if time.monotonic() >= deadline:
            options = "--port" if legacy else "--experimental-apex6 --port"
            raise OtaError("No screen bootloader appeared. No image data was sent. "
                           "Unplug the USB cable and reconnect it to the same port. "
                           f"If the bootloader appears, verify the tty and recover with {options}. "
                           "Otherwise power-cycle the pad and try another USB port.")
        time.sleep(0.5 if legacy else 0.25)


# -- the link -------------------------------------------------------------


class OtaLink:
    """A raw 921600 8N1 tty, opened the way their SerialPort is configured.

    Deliberately termios rather than pyserial: the backend has no dependencies
    and this is not enough serial port to be worth acquiring one.
    """

    TIOCMBIS = 0x5416
    TIOCM_DTR = 0x002
    TIOCM_RTS = 0x004

    def __init__(self, path, *, usb_root=None):
        import fcntl
        import termios
        self.path = path
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if usb_root is not None:
                from . import evdev
                info = os.fstat(self.fd)
                node = info.st_rdev
                root = evdev.usb_device(f"/sys/dev/char/{os.major(node)}:{os.minor(node)}/device")
                if (root != usb_root or os.path.realpath(path) not in find_ports(usb_root=root)
                        or not os.path.samestat(info, os.stat(path))):
                    raise OtaError("screen bootloader changed before opening its serial port")
            self._configure(termios, fcntl)
        except BaseException:
            self.close()
            raise

    def _configure(self, termios, fcntl):
        attrs = termios.tcgetattr(self.fd)
        speed = getattr(termios, BAUD_ATTR)
        attrs[0] = 0                                   # iflag: no translation
        attrs[1] = 0                                   # oflag: no post-processing
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        attrs[3] = 0                                   # lflag: raw, no echo
        attrs[4] = attrs[5] = speed
        attrs[6][termios.VMIN] = 0
        attrs[6][termios.VTIME] = 0
        termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
        termios.tcflush(self.fd, termios.TCIOFLUSH)
        # Their SerialPort sets DtrEnable and RtsEnable; some bootloaders watch
        # these lines, so assert them rather than relying on the driver default.
        fcntl.ioctl(self.fd, self.TIOCMBIS,
                    struct.pack("I", self.TIOCM_DTR | self.TIOCM_RTS))

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def write(self, data):
        pending = memoryview(data)
        deadline = time.monotonic() + REPLY_TIMEOUT
        while pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([], [self.fd], [], remaining)[1]:
                raise OtaError("screen serial write timed out")
            try:
                written = os.write(self.fd, pending)
            except BlockingIOError:
                continue
            if written <= 0:
                raise OtaError("screen serial port stopped accepting data")
            pending = pending[written:]

    def read_reply(self, timeout=REPLY_TIMEOUT):
        """One reply, or None on timeout.

        Replies are short and arrive whole, but a tty can hand them over in
        pieces, so this keeps reading until it has a header's worth or the
        stream goes quiet -- the end-of-session reply is under five bytes and
        would be discarded by a rule that insisted on a full header.
        """
        deadline = time.monotonic() + timeout
        buf = b""
        while time.monotonic() < deadline:
            ready, _, _ = select.select([self.fd], [], [],
                                        max(0.0, deadline - time.monotonic()))
            if not ready:
                continue
            chunk = os.read(self.fd, 64)
            if not chunk:
                continue
            buf += chunk
            # Give a fragmented reply a moment to finish, then take what we have.
            ready, _, _ = select.select([self.fd], [], [], 0.05)
            if ready:
                continue
            return buf
        return None

    def read_chunk(self, timeout=REPLY_TIMEOUT):
        """Read available bytes; the newer protocol parser assembles replies.

        Unlike the legacy quiet-period reader, this does not add 50 ms to every
        acknowledged write in a multi-megabyte animation.
        """
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.fd], [], [], remaining)[0]:
                return None
            try:
                chunk = os.read(self.fd, 64)
            except BlockingIOError:
                continue
            if not chunk:
                raise OtaError("screen serial port disconnected")
            return chunk


def build(opcode, payload=b""):
    return bytes([opcode]) + struct.pack("<H", LENGTH_FIELD[opcode]) + payload


def parse(reply):
    """(result, opcode, payload). A short reply carries only result and opcode."""
    if reply is None or len(reply) < 2:
        return None, None, b""
    if len(reply) < 5:
        return reply[0], reply[1], b""
    return reply[0], reply[1], reply[4:]


# -- the upload -----------------------------------------------------------


def picture_type(frame_count):
    return PIC_TYPE_PNG if frame_count == 1 else PIC_TYPE_GIF


def frame_rate(interval_ms):
    """Their `Math.round(frameInterval / 10)` -- hundredths of a second.

    Not the `/100` the HID start packet uses. The two paths disagree, and this
    is the one that reaches the screen.
    """
    # Picture reserves explicit zero for Apex 5 stock restores. Positive
    # intervals still round to at least one tick.
    if interval_ms == 0:
        return 0
    return max(1, min(255, int(round(interval_ms / 10.0))))


# Success replies have fixed bodies. A rejected command and the final
# reset acknowledgement can be just the result and opcode.
_REPLY_SIZES = {OP_PIC_GET_BASE: 8, OP_PIC_GET_VERSION: 8,
                OP_ERASE: 8, OP_WRITE: 10, OP_PIC_RESET: 2}


@dataclass(frozen=True)
class _PictureTransfer:
    """Serial updater behavior independent of the HID protocol used to enter it."""
    variable_tail: bool
    read_chunks: int
    timeout: float
    attempts: int
    base_delay: float
    frame_rate: Callable[[int], int]


_APEX5 = _PictureTransfer(variable_tail=False, read_chunks=1, timeout=REPLY_TIMEOUT, attempts=1, base_delay=0,
                          frame_rate=frame_rate)
_APEX6 = _PictureTransfer(variable_tail=True, read_chunks=32, timeout=3.0, attempts=4, base_delay=0.2,
                          frame_rate=apex6_frame_rate)


def _read_ack(link, opcode, payload, transfer):
    """Match one command without letting stale replies extend the deadline."""
    # Keep the Apex 5 quiet period. Apex 6 can finish an ACK immediately.
    read = getattr(link, "read_chunk", link.read_reply) if transfer.read_chunks > 1 else link.read_reply
    deadline = time.monotonic() + transfer.timeout
    buffered = b""
    for _ in range(transfer.read_chunks):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        chunk = read(timeout=remaining)
        if not chunk:
            break
        buffered += chunk
        while len(buffered) >= 2:
            result, got = buffered[:2]
            if got not in _REPLY_SIZES:
                # The frame boundary is unknown. Never scan its contents
                # byte by byte for something resembling a successful ACK.
                return None
            if got != opcode and transfer.read_chunks == 1:
                raise OtaError(f"expected a reply for screen opcode {opcode}, got {got}")
            size = 2 if result else _REPLY_SIZES[got]
            if len(buffered) < size:
                break
            reply, buffered = buffered[:size], buffered[size:]
            if got != opcode:
                continue
            result, _, body = parse(reply)
            if result:
                return result, body
            # Both writers declare the length they expect the chip to echo.
            # For a short Apex 5 tail this is still WRITE_CHUNK.
            if opcode in (OP_ERASE, OP_WRITE) and body != payload[:len(body)]:
                continue
            return result, body
    return None


def _exchange_checked(link, opcode, payload, transfer):
    """Check every ACK. Only the newer updater retries identical packets."""
    if transfer.variable_tail and opcode == OP_WRITE:
        packet = struct.pack("<BH", opcode, 3 + len(payload)) + payload
    else:
        packet = build(opcode, payload)
    reset = opcode == OP_PIC_RESET
    attempts = 1 if reset else transfer.attempts
    for _ in range(attempts):
        try:
            link.write(packet)
            ack = _read_ack(link, opcode, payload, transfer)
        except (OSError, OtaError) as exc:
            if reset:
                raise OtaError(f"screen reset completion is uncertain: {exc}") from exc
            raise
        if ack is not None:
            result, body = ack
            if result:
                raise OtaError(f"screen opcode {opcode}: device result {result}")
            return body
    if reset:
        raise OtaError("screen reset acknowledgement missing; completion is uncertain")
    if transfer.attempts == 1:
        raise OtaError(f"no reply matching screen opcode {opcode}")
    raise OtaError(f"no matching screen acknowledgement for opcode {opcode} after {attempts} attempts")


def transfer(link, picture, progress=None):
    """Write a picture set over an open link. Returns the base address used.

    The sequence is `OtaNewUpdater`'s, flattened from its 300 ms timer into
    straight line code -- every step here waits for the reply that step's state
    transition waited for.
    """
    rules = _APEX6 if picture.driver is Driver.APEX6 else _APEX5
    frames = picture.frames
    interval_ms = picture.interval_ms
    restore_default = picture.restore_default
    data = panel.join_frames(frames)

    def exchange(opcode, payload=b""):
        return _exchange_checked(link, opcode, payload, rules)

    erases = (len(data) + ERASE_BLOCK - 1) // ERASE_BLOCK
    writes = (len(data) + WRITE_CHUNK - 1) // WRITE_CHUNK
    total = erases + writes
    done = 0
    # Retire the bootloader reconnect hint before sending any serial command.
    if progress:
        progress(done, total)

    body = exchange(OP_PIC_GET_BASE, bytes([
        picture_type(len(frames)),
        len(frames) & 0xFF,
        rules.frame_rate(interval_ms),
        1 if restore_default else 0,
    ]))
    base, = struct.unpack("<I", body)
    if base % ERASE_BLOCK or base + erases * ERASE_BLOCK > 0x100000000:
        raise OtaError("screen returned an unaligned or overflowing picture address")
    if rules.base_delay:
        time.sleep(rules.base_delay)

    exchange(OP_PIC_GET_VERSION)

    for index in range(erases):
        exchange(OP_ERASE, struct.pack("<I", base + index * ERASE_BLOCK))
        done += 1
        if progress:
            progress(done, total)

    for index in range(writes):
        offset = index * WRITE_CHUNK
        chunk = data[offset:offset + WRITE_CHUNK]
        # Preserve the old Apex 5 writer's 55-byte declaration; the newer
        # engine declares the actual tail length in both length fields.
        declared = len(chunk) if rules.variable_tail else WRITE_CHUNK
        exchange(OP_WRITE, struct.pack("<IH", base + offset, declared) + chunk)
        done += 1
        if progress:
            progress(done, total)

    exchange(OP_PIC_RESET, struct.pack("<II", len(data), checksum(data)))
    return base
