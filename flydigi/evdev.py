# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Minimal evdev reader -- no python-evdev dependency.

The Apex 5's interface 0 binds to the kernel's xpad driver, which decodes the
pad into a normal evdev gamepad. That is where we read real input from, rather
than parsing the vendor report stream ourselves.

evdev is event-driven: we block until the pad reports, so there is no polling
loop to add latency or jitter.
"""
import ctypes
import errno
import fcntl
import glob
import os
import select
import stat
import struct

# struct input_event { struct timeval time; __u16 type, code; __s32 value; }
_EVENT_FMT = "llHHi"
EVENT_SIZE = struct.calcsize(_EVENT_FMT)

EV_SYN = 0x00
EV_KEY = 0x01
EV_ABS = 0x03
SYN_REPORT, SYN_DROPPED = 0, 3
KEY_CNT = 0x300

ABS_X, ABS_Y, ABS_Z = 0x00, 0x01, 0x02
ABS_RX, ABS_RY, ABS_RZ = 0x03, 0x04, 0x05
ABS_HAT0X, ABS_HAT0Y = 0x10, 0x11

BTN_SOUTH, BTN_EAST = 0x130, 0x131

# Trap: the directional aliases are positionally WRONG for Xbox-layout pads.
# 0x133/0x134 were originally BTN_X/BTN_Y (a Nintendo-ish layout where X is the
# top button), and the BTN_NORTH/BTN_WEST aliases were bolted on later. xpad
# sends Xbox X -> 0x133 and Xbox Y -> 0x134, so on this controller:
#     0x133 = X = the LEFT face button   (aliased BTN_NORTH)
#     0x134 = Y = the TOP face button    (aliased BTN_WEST)
# Use BTN_X / BTN_Y below and ignore the compass names.
BTN_X, BTN_Y = 0x133, 0x134
BTN_NORTH, BTN_WEST = BTN_X, BTN_Y  # kept for reference; prefer BTN_X / BTN_Y

BTN_TL, BTN_TR = 0x136, 0x137
BTN_SELECT, BTN_START, BTN_MODE = 0x13A, 0x13B, 0x13C
BTN_THUMBL, BTN_THUMBR = 0x13D, 0x13E

_IOC_READ = 2


def _eviocgabs(code):
    # EVIOCGABS(abs) = _IOR('E', 0x40 + abs, struct input_absinfo) -- 6 * __s32
    size = 24
    return (_IOC_READ << 30) | (size << 16) | (ord("E") << 8) | (0x40 + code)


class AbsInfo:
    __slots__ = ("value", "minimum", "maximum", "fuzz", "flat", "resolution")

    def __init__(self, raw):
        (self.value, self.minimum, self.maximum,
         self.fuzz, self.flat, self.resolution) = struct.unpack("6i", raw)

    def normalize(self, value, lo=0.0, hi=1.0):
        """Scale a raw axis value into [lo, hi]."""
        span = self.maximum - self.minimum
        if span <= 0:
            return lo
        frac = (value - self.minimum) / span
        return lo + frac * (hi - lo)


def usb_device(sys_path):
    """The USB device directory a sysfs node hangs off, or None.

    A USB device's own directory is the last ancestor whose name has no colon
    in it -- `3-4` is the device, `3-4:1.1` is one of its interfaces -- so
    walking up until that shape appears identifies the physical thing two
    different subsystems are looking at. Which is the question: an hidraw node
    and an evdev node say nothing about each other, and on a desk with two
    identical pads they must not be paired by luck.
    """
    path = os.path.realpath(sys_path)
    while path and path != "/":
        base = os.path.basename(path)
        if ":" not in base and os.path.exists(os.path.join(path, "idVendor")):
            return path
        path = os.path.dirname(path)
    return None


def usb_device_of_hidraw(hidraw_path):
    """The USB device behind /dev/hidrawN, or None for anything else.

    None for a mock path as much as for a missing one, and deliberately: a
    device that is not on the bus has no bus topology, so a relay pointed at a
    mock pad finds no input node and says so, rather than quietly relaying a
    different pad's sticks.
    """
    node = os.path.basename(str(hidraw_path))
    return usb_device(f"/sys/class/hidraw/{node}/device")


def input_belongs_to(fd, path, root):
    """Check the opened character device's USB parent and current pathname."""
    opened = os.fstat(fd)
    if not root or not stat.S_ISCHR(opened.st_mode):
        return False
    major, minor = os.major(opened.st_rdev), os.minor(opened.st_rdev)
    return (usb_device(f"/sys/dev/char/{major}:{minor}/device") == root
            and os.path.samestat(opened, os.stat(path)))


def find_device(name=None, vendor=None, product=None, axes=False,
                usb_root=None, uniq=None, require_gamepad=False):
    """Return the /dev/input/eventN path of a matching device.

    Numbering shifts as devices come and go, so always resolve by name or
    vendor/product rather than hardcoding a path.

    Pass axes=True to require absolute axes, i.e. to accept only a gamepad. The
    Apex 5 publishes three input nodes -- "Flydigi APEX5 Keyboard", "... Mouse"
    and "Flydigi Apex 5" -- all under the same vendor and product id, and the
    keyboard sorts first. Matching on ids alone therefore relays a device that
    never sends a single gamepad event, which looks exactly like a dead pad.

    Pass `usb_root` -- a USB device directory from `usb_device_of_hidraw` -- to
    accept only nodes belonging to that one physical device. Two Apex 5s share
    a vendor id, a product id and all three node names, so with two attached
    every other filter here matches both, and a relay would read one pad's
    sticks while writing the other pad's triggers.
    """
    for path in sorted(glob.glob("/dev/input/event*"),
                       key=lambda p: int(p.rsplit("event", 1)[1])):
        node = os.path.basename(path)
        base = f"/sys/class/input/{node}/device"
        try:
            with open(f"{base}/name") as fh:
                dev_name = fh.read().strip()
            if uniq:
                with open(f"{base}/uniq") as fh:
                    if fh.read().strip().lower() != uniq:
                        continue
        except OSError:
            continue
        if usb_root and usb_device(base) != usb_root:
            continue
        if name and name.lower() not in dev_name.lower():
            continue
        if vendor or product:
            try:
                with open(f"{base}/id/vendor") as fh:
                    vid = int(fh.read().strip(), 16)
                with open(f"{base}/id/product") as fh:
                    pid = int(fh.read().strip(), 16)
            except OSError:
                continue
            if vendor and vid != vendor:
                continue
            if product and pid != product:
                continue
        if axes:
            # capabilities/abs is a hex bitmask of the absolute axes the device
            # reports; a keyboard or mouse node has none and reads "0".
            try:
                with open(f"{base}/capabilities/abs") as fh:
                    mask = fh.read().strip().replace(" ", "")
            except OSError:
                continue
            if not mask or int(mask, 16) == 0:
                continue
        if require_gamepad:
            # Touchpads and motion sensors can also have absolute axes.
            # sysfs prints capability words most significant first.
            word, bit = divmod(BTN_SOUTH, struct.calcsize("L") * 8)
            try:
                with open(f"{base}/capabilities/key") as fh:
                    words = fh.read().split()
                if len(words) <= word or not int(words[-1 - word], 16) & (1 << bit):
                    continue
            except OSError:
                continue
        return path, dev_name
    return None, None


def find_flydigi_gamepad(usb_root):
    """Pick the gamepad on this USB device. Receiver input PIDs can differ."""
    if not usb_root:
        return None, None
    return find_device(vendor=0x37D7, axes=True, usb_root=usb_root, require_gamepad=True)


class Reader:
    """Reads a gamepad's evdev node and tracks current axis/button state."""

    def __init__(self, path, *, fd=None):
        self.path = path
        self.fd = os.dup(fd) if fd is not None else os.open(path, os.O_RDONLY)
        self.abs = {}
        self.axes = {}
        self.keys = {}
        self.frame_time_us = None
        self._dropped = False
        for code in (ABS_X, ABS_Y, ABS_Z, ABS_RX, ABS_RY, ABS_RZ,
                     ABS_HAT0X, ABS_HAT0Y):
            try:
                buf = bytearray(24)
                fcntl.ioctl(self.fd, _eviocgabs(code), buf, True)
                info = AbsInfo(bytes(buf))
            except OSError:
                continue
            self.abs[code] = info
            self.axes[code] = info.value

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def belongs_to(self, root):
        return input_belongs_to(self.fd, self.path, root)

    def fileno(self):
        return self.fd

    def read(self, on_frame=None):
        """Return whether a frame completed and optionally report each snapshot.

        frame_time_us is the kernel SYN_REPORT timestamp, or None for a
        fresh kernel snapshot taken after an input queue overrun.
        """
        synced = False
        try:
            data = os.read(self.fd, EVENT_SIZE * 64)
        except BlockingIOError:
            return False
        if not data:
            raise OSError(errno.ENODEV, "input device closed")
        for offset in range(0, len(data) - EVENT_SIZE + 1, EVENT_SIZE):
            sec, usec, etype, code, value = struct.unpack_from(
                _EVENT_FMT, data, offset)
            if etype == EV_SYN and code == SYN_DROPPED:
                self._dropped = True
            elif self._dropped:
                if etype == EV_SYN and code == SYN_REPORT:
                    # Events after an overrun cannot reconstruct current state.
                    # Discard the rest of this batch and pending older events
                    # before obtaining a fresh kernel snapshot.
                    self.resync()
                    self._dropped = False
                    self.frame_time_us = None
                    if on_frame:
                        on_frame(self)
                    return True
            elif etype == EV_ABS:
                self.axes[code] = value
            elif etype == EV_KEY:
                self.keys[code] = value
            elif etype == EV_SYN and code == SYN_REPORT:
                synced = True
                self.frame_time_us = sec * 1_000_000 + usec
                if on_frame:
                    on_frame(self)
        return synced

    def resync(self):
        while select.select([self], [], [], 0)[0]:
            try:
                data = os.read(self.fd, EVENT_SIZE * 64)
            except BlockingIOError:
                break
            if not data:
                raise OSError(errno.ENODEV, "input device closed")
        for code in self.abs:
            buf = bytearray(24)
            fcntl.ioctl(self.fd, _eviocgabs(code), buf, True)
            self.abs[code] = AbsInfo(bytes(buf))
            self.axes[code] = self.abs[code].value
        self.refresh_keys()

    def refresh_keys(self):
        """Include buttons already held when the reader opened."""
        size = KEY_CNT // 8
        keys = bytearray(size)
        request = (_IOC_READ << 30) | (size << 16) | (ord('E') << 8) | 0x18
        fcntl.ioctl(self.fd, request, keys, True)
        down = {code for code in range(KEY_CNT) if keys[code // 8] & (1 << (code % 8))}
        self.keys = {code: int(code in down) for code in self.keys.keys() | down}

    def axis(self, code, lo=0.0, hi=1.0, default=0.0):
        info = self.abs.get(code)
        if info is None:
            return default
        return info.normalize(self.axes.get(code, info.value), lo, hi)

    def pressed(self, code):
        return bool(self.keys.get(code))
