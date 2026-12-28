#!/usr/bin/python3 -IB
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One full-speed Apex 5 or Apex 6 receiver to a high-speed MUSB bridge."""
import argparse
from contextlib import ExitStack, suppress
import fcntl
import os
from pathlib import Path
import pwd
import re
import signal
import struct
import subprocess
import threading
from typing import cast

# linux/usb/raw_gadget.h, arm64. The ioctl size excludes the payload.
INIT, RUN, FETCH = 0x41015500, 0x5501, 0x80085502
EP0_WRITE, EP0_READ, EP_ENABLE = 0x40085503, 0xc0085504, 0x40095505
EP_WRITE, EP_READ, CONFIGURE, STALL = 0x40085507, 0xc0085508, 0x5509, 0x550c
HEADER = struct.Struct("=HHI")
SETUP = struct.Struct("<BBHHH")
# Full speed addresses in interface order, with packet size and interval in ms.
LAYOUTS: dict[int, tuple[tuple[tuple[int, int, int], ...], ...]] = {
    0x2501: (((0x81, 64, 1), (2, 64, 4)), ((0x82, 64, 1),), ((0x83, 64, 1), (3, 64, 4))),
    0x2502: (((0x81, 32, 1), (5, 32, 1)), ((0x82, 64, 1),),
             ((0x83, 64, 1), (6, 64, 2)), ((0x84, 64, 1),)),
}
REMAP = {5: 1, 6: 3}


def require(condition):
    if not condition:
        raise ValueError("Expected a supported Apex 5 or Apex 6 receiver in XInput mode")


def product_id(device):
    require(len(device) == 18)
    vendor, pid = struct.unpack_from("<HH", device, 8)
    require(vendor == 0x37d7 and pid in LAYOUTS)
    return pid


def translate(raw):
    """Validate the specific receiver topology before detaching its drivers."""
    device, config = bytearray(raw[:18]), bytearray(raw[18:])
    pid = product_id(device)
    apex5 = pid == 0x2501
    layouts = LAYOUTS[pid]
    require(device[:2] == b"\x12\x01" and device[7] == (64 if apex5 else 8)
            and device[14:] == bytes([1, 2, 0, 1] if apex5 else [0, 2, 3, 1]))
    device[7] = 64
    length = 105 if apex5 else 131
    require(len(config) == length and config[:7] == bytes([9, 2, length, 0, len(layouts), 1, 0]))
    pos = 9
    endpoints, classes = {}, {}
    for i, layout in enumerate(layouts):
        cls = [255, 0x5d, 1] if i == 0 else [3, int(apex5 and i == 1), 0]
        require(config[pos:pos+9] == bytes([9, 4, i, 0, len(layout), *cls, 0]))
        pos += 9
        size = (16 if apex5 else 17) if i == 0 else 9
        require(config[pos:pos+2] == bytes([size, 0x21]))
        if i == 0:
            # The XUSB class descriptor duplicates both endpoint addresses.
            out = layout[1][0]
            require(config[pos+6] == 0x81 and config[pos+size-4] == out)
            config[pos+size-4] = REMAP.get(out, out)
        else:
            require(config[pos+5:pos+7] == b"\x01\x22")
        classes[i] = bytes(config[pos:pos+size])
        pos += size
        for address, packet, interval in layout:
            require(config[pos:pos+7] == bytes([7, 5, address, 3, packet, 0, interval]))
            config[pos+2] = REMAP.get(address, address)
            config[pos+6] = {1: 4, 2: 5, 4: 6}[interval]
            endpoints[address] = bytes(config[pos:pos+7])
            pos += 7
    require(pos == len(config))
    return bytes(device), bytes(config), classes, endpoints


def receiver_path(port):
    if not re.fullmatch(r"[0-9]+-[0-9]+(?:\.[0-9]+)*", port):
        raise ValueError("Specify a single USB port such as 8-1")
    return Path("/sys/bus/usb/devices") / port


def descriptors(path):
    require((path / "speed").read_text().strip() == "12")
    device, config, classes, endpoints = translate((path / "descriptors").read_bytes())
    pid = product_id(device)
    table = {(0x80, 0x100, 0): device, (0x80, 0x200, 0): config,
             (0x80, 0x300, 0): bytes([4, 3, 9, 4])}
    for number, name in zip(device[14:17], ("manufacturer", "product", "serial")):
        if not number:
            continue
        data = (path / name).read_text().rstrip("\n").encode("utf-16le")
        table[0x80, 0x300 + number, 0x409] = bytes([len(data)+2, 3]) + data
    for i, data in classes.items():
        table[0x81, 0x2100, i] = data
        if i:
            report, = path.glob(f"*:1.{i}/0003:37D7:{pid:04X}.*/report_descriptor")
            body = report.read_bytes()
            require(len(body) == int.from_bytes(data[-2:], "little"))
            table[0x81, 0x2200, i] = body
    return table, endpoints


def send(fd: int, op: int, ep: int, data: bytes, zero: bool = False) -> None:
    buf = bytearray(HEADER.pack(ep, int(zero), len(data)) + data)
    if fcntl.ioctl(fd, op, buf, True) != len(data):
        raise OSError("Short USB gadget write")


def receive(fd: int, op: int, ep: int, size: int) -> bytes:
    buf = bytearray(HEADER.pack(ep, 0, size) + bytes(size))
    # Mutable-buffer ioctl returns the transfer count, unlike the bytes overload.
    count = cast(int, fcntl.ioctl(fd, op, buf, True))
    if not 0 <= count <= size:
        raise OSError("Invalid USB gadget read length")
    return bytes(buf[HEADER.size:HEADER.size+count])


class Bridge:
    def __init__(self, fd, handle, table, endpoints):
        self.fd, self.handle = fd, handle
        self.table, self.endpoints = table, endpoints
        self.stopping = threading.Event()
        self.failure_lock = threading.Lock()
        self.locks = []
        self.configured = False
        self.counts = dict.fromkeys(endpoints, 0)

    def transfer(self, lock, address, ep, size):
        import usb1
        try:
            while not self.stopping.is_set():
                if address & 128:
                    with lock:
                        if self.stopping.is_set():
                            return
                        try:
                            data = self.handle.interruptRead(address, size, timeout=100)
                        except usb1.USBErrorTimeout:
                            continue
                    send(self.fd, EP_WRITE, ep, data)
                else:
                    data = receive(self.fd, EP_READ, ep, size)
                    with lock:
                        if self.stopping.is_set():
                            return
                        if self.handle.interruptWrite(address, data, timeout=250) != len(data):
                            raise OSError("Short receiver write")
                self.counts[address] += 1
        except Exception as exc:
            self.stop_transfer(address, exc)

    def stop_transfer(self, address, error):
        # A single unplug can wake every endpoint at once. Interrupt FETCH
        # only once so a second signal cannot interrupt interface cleanup.
        with self.failure_lock:
            if self.stopping.is_set():
                return
            self.stopping.set()
            print(f"Transfer stopped on endpoint {address:#x}: {error}")
            os.kill(os.getpid(), signal.SIGUSR1)

    def configure(self):
        for address, desc in self.endpoints.items():
            ep = fcntl.ioctl(self.fd, EP_ENABLE, bytearray(desc + bytes(2)))
            lock = threading.Lock()
            self.locks.append(lock)
            threading.Thread(target=self.transfer, args=(lock, address, ep, desc[4]), daemon=True).start()
        fcntl.ioctl(self.fd, CONFIGURE)
        self.configured = True
        print("Receiver configured")

    def control(self, kind, request, value, index, length):
        data = None
        if request == 6:
            data = self.table.get((kind, value, index))
        elif kind == 0 and request == 9 and value == 1 and not index and not length:
            if not self.configured:
                self.configure()
            data = b""
        elif kind == 0x80 and request == 8:
            data = bytes([self.configured])
        elif kind in (0x80, 0x81, 0x82) and request == 0:
            data = bytes(2)
        elif kind == 0x81 and request == 10 and (0x81, 0x2100, index) in self.table:
            data = bytes(1)
        elif kind == 1 and request == 11 and value == 0 and (0x81, 0x2100, index) in self.table and not length:
            data = b""
        elif kind == 0x21 and request == 10 and (0x81, 0x2200, index) in self.table and not length:
            data = b""  # SET_IDLE, receiver supplies its own report cadence.
        elif (self.configured and (kind, request, value, index, length) == (0x21, 9, 0x203, 1, 2)
              and product_id(self.table[0x80, 0x100, 0]) == 0x2501):
            # The Apex 5 keyboard uses SET_REPORT for its two-byte LED report.
            import usb1
            body = receive(self.fd, EP0_READ, 0, length)
            if len(body) == length and body[0] == 3:
                with suppress(usb1.USBErrorPipe, usb1.USBErrorTimeout):
                    self.handle.controlWrite(kind, request, value, index, body, timeout=250)
            return
        elif self.configured and (kind, request, value, index, length) == (0xc1, 1, 0x100, 0, 20):
            # xpad requests a 20-byte status during attach. Preserve a short
            # physical reply and let the host handle it as on a direct cable.
            import usb1
            try:
                data = self.handle.controlRead(kind, request, value, index, length, timeout=250)
            except (usb1.USBErrorPipe, usb1.USBErrorTimeout):
                pass
        if data is None:
            print(f"Unsupported control {kind:02x}/{request:02x}/{value:04x}/{index:04x}/{length}")
            fcntl.ioctl(self.fd, STALL)
        elif kind & 128:
            send(self.fd, EP0_WRITE, 0, data[:length], len(data) < length and len(data) % 64 == 0)
        else:
            receive(self.fd, EP0_READ, 0, 0)

    def run(self):
        try:
            fcntl.ioctl(self.fd, RUN)
            while True:
                buf = bytearray(struct.pack("=II8x", 0, 8))
                fcntl.ioctl(self.fd, FETCH, buf)
                event, size = struct.unpack_from("=II", buf)
                if event == 2 and size == SETUP.size:
                    self.control(*SETUP.unpack_from(buf, 8))
                elif event in (5, 6) and self.configured:
                    print("USB reset or disconnect")
                    return
        finally:
            self.stopping.set()
            signal.signal(signal.SIGUSR1, signal.SIG_IGN)
            # Drain bounded libusb calls before closing the shared handle.
            # Blocked gadget ioctls are released by process exit.
            for lock in self.locks:
                with lock:
                    pass
            print("Packets", self.counts)


def failed(*_):
    # The endpoint already logged the cause. The supervisor checks whether
    # the receiver disappeared or the same device needs a bounded retry.
    raise SystemExit(1)


def main():
    import usb1

    def release(interface):
        # A physical unplug has already released every interface.
        with suppress(usb1.USBErrorNoDevice):
            handle.releaseInterface(interface)

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--user", required=True)
    args = parser.parse_args()
    account = pwd.getpwnam(args.user)
    if os.getuid() != 0 or account.pw_uid == 0:
        parser.error("start as root and select a non-root worker")
    path = receiver_path(args.port)
    table, endpoints = descriptors(path)
    pid = product_id(table[0x80, 0x100, 0])
    bus, number = (int((path / name).read_text()) for name in ("busnum", "devnum"))
    subprocess.run(["/usr/sbin/modprobe", "raw_gadget"], check=True)
    udc, = Path("/sys/class/udc").iterdir()
    if (udc / "function").read_text().strip():
        parser.error("USB device controller in use")
    with ExitStack() as stack:
        fd = os.open("/dev/raw-gadget", os.O_RDWR | os.O_CLOEXEC)
        stack.callback(os.close, fd)
        fcntl.ioctl(fd, INIT, struct.pack("=128s128sB", b"musb-hdrc", udc.name.encode(), 3))
        ctx = stack.enter_context(usb1.USBContext())
        device, = (d for d in ctx.getDeviceList(skip_on_error=True)
                   if (d.getBusNumber(), d.getDeviceAddress(), d.getVendorID(), d.getProductID())
                   == (bus, number, 0x37d7, pid))
        handle = device.open()
        stack.callback(handle.close)
        handle.setAutoDetachKernelDriver(True)
        for i in range(len(LAYOUTS[pid])):
            handle.claimInterface(i)
            stack.callback(release, i)
        os.setgroups([])
        os.setgid(account.pw_gid)
        os.setuid(account.pw_uid)
        signal.signal(signal.SIGUSR1, failed)
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        try:
            Bridge(fd, handle, table, endpoints).run()
        except usb1.USBErrorNoDevice:
            print("Receiver disconnected during control transfer")
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
