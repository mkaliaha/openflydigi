#!/usr/bin/python3 -ISB
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Bind the experimental gamepad to one Linux UDC for the worker's lifetime."""
import argparse
from contextlib import ExitStack, contextmanager
import fcntl
import os
from pathlib import Path
import pwd
import signal
import stat
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from flydigi import ds5_session, ds5_usb, ds5_usbip
from experiments.usb_adapter.passthrough import product_id, receiver_path, translate

GADGET = Path("/sys/kernel/config/usb_gadget/openflydigi")
# linux/usb/g_hid.h, _IOW('g', 0x42, struct usb_hidg_report), arm64 and x86_64.
HID_REPORT = struct.Struct("=BBH64s4x")
WRITE_GET_REPORT = 0x40006742 | (HID_REPORT.size << 16)


def feature_table(identity):
    for rid, body in ds5_usbip.feature_reports(identity).items():
        data = bytes([rid]) + body
        if len(data) > 64:
            raise ValueError(f"Oversize feature {rid:#x}")
        yield HID_REPORT.pack(rid, 0, len(data), data)


def attributes(path, **values):
    for key, value in values.items():
        (path / key).write_bytes(value if isinstance(value, bytes) else str(value).encode())


def create(stack, path, **values):
    path.mkdir()
    stack.callback(path.rmdir)
    attributes(path, **values)
    return path


def link(stack, config, function):
    path = config / function.name
    path.symlink_to(function)
    stack.callback(path.unlink)


def sound_cards():
    return {f.parent.name[4:]: f.read_text().strip() for f in Path("/proc/asound").glob("card[0-9]*/id")}


def hid_node(function):
    major, minor = map(int, (function / "dev").read_text().split(":"))
    path = Path(f"/dev/hidg{minor}")
    for _ in range(100):
        if path.exists() and path.is_char_device() and path.stat().st_rdev == os.makedev(major, minor):
            return path
        time.sleep(.005)
    raise RuntimeError(f"No character device for {major}:{minor}")


@contextmanager
def receiver_access(port, account, selector):
    """Lend just the vendor interface on headless systems without logind ACLs."""
    path = receiver_path(port)
    device, *_ = translate((path / "descriptors").read_bytes())
    route = ds5_session.LEGACY if product_id(device) == 0x2501 else ds5_session.APEX6
    if not route.accepts(selector):
        raise ValueError(f"Wrong receiver type at {port}")
    node, = path.glob(f"*:1.2/0003:37D7:{product_id(device):04X}.*/hidraw/hidraw*")
    dev = os.makedev(*map(int, (node / "dev").read_text().split(":")))
    fd = os.open("/dev/" + node.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISCHR(info.st_mode) or info.st_rdev != dev:
            raise RuntimeError("Receiver changed while opening")
        # Preserve any existing seat or udev policy. Keep the original inode
        # open across the session so cleanup cannot modify a replacement.
        if (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (0, 0, 0o600):
            yield
            return
        os.fchown(fd, -1, account.pw_gid)
        try:
            os.fchmod(fd, 0o660)
            yield
        finally:
            os.fchmod(fd, 0o600)
            os.fchown(fd, -1, 0)
    finally:
        os.close(fd)


class ReceiverAccess:
    """Keep the per-node grant current while the existing relay handles sleep."""

    def __init__(self, port, account, selector):
        self.port = port
        self.account = account
        self.selector = selector
        self.lease = ExitStack()
        self.number = None

    def refresh(self):
        try:
            number = (receiver_path(self.port) / "devnum").read_text().strip()
        except OSError:
            number = None
        if self.number == number:
            return
        self.lease.close()
        self.number = None
        if number is None:
            print(f"{self.port} disconnected. Keeping the controller interface active")
            return
        try:
            self.lease.enter_context(receiver_access(self.port, self.account, self.selector))
        except (OSError, ValueError):
            # udev may not have published the HID interface yet. Never
            # substitute a different vendor or receiver layout.
            return
        self.number = number
        print(f"{self.port} ready, USB device {number}")


@contextmanager
def dualsense(udc, identities, audio):
    with ExitStack() as stack:
        g = create(stack, GADGET, idVendor=ds5_usb.VENDOR_ID, idProduct=ds5_usb.PRODUCT_ID,
                   bcdDevice="0x0100", bcdUSB="0x0200")
        create(stack, g / "strings/0x409", manufacturer=ds5_usb.STRINGS[1], product=ds5_usb.STRINGS[2])
        config = create(stack, g / "configs/c.1", bmAttributes="0xc0", MaxPower=500)
        before = sound_cards()
        if audio:
            # From the gadget's perspective capture is host OUT (FL FR RL RR).
            uac = create(stack, g / "functions/uac2.ds5", c_chmask=0x33, p_chmask=3,
                         c_sync="adaptive", c_hs_bint=4, p_hs_bint=4, req_number=8,
                         p_mute_present=0, p_volume_present=0, c_mute_present=0, c_volume_present=0,
                         c_srate=48000, p_srate=48000, c_ssize=2, p_ssize=2)
            link(stack, config, uac)
        functions = []
        for i in range(len(identities)):
            hid = create(stack, g / f"functions/hid.ds5_{i}", protocol=0, subclass=0, interval=5,
                         report_length=64, report_desc=ds5_usb.REPORT_DESC)
            link(stack, config, hid)
            functions.append(hid)
        attributes(g, UDC=udc.name)
        stack.callback(attributes, g, UDC="\n")
        fds = []
        for hid, identity in zip(functions, identities, strict=True):
            fd = os.open(hid_node(hid), os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
            stack.callback(os.close, fd)
            for report in feature_table(identity):
                fcntl.ioctl(fd, WRITE_GET_REPORT, report)
            fds.append(fd)
        card = None
        if audio:
            cards = sound_cards()
            new = {n for n in cards.keys() - before.keys() if cards[n] == "UAC2Gadget"}
            if len(new) != 1:
                raise RuntimeError(f"Unable to identify gadget sound card: {cards}")
            card = new.pop()
            print(f"ALSA card {card}: {cards[card]}", flush=True)
        yield fds, card


def stop_workers(workers):
    for worker in workers:
        if worker.poll() is None:
            worker.terminate()
    deadline = time.monotonic() + 6
    for worker in workers:
        try:
            worker.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            os.killpg(worker.pid, signal.SIGKILL)
            worker.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user", required=True, help="ordinary account for the gamepad and ALSA worker")
    parser.add_argument("--device", help="full OpenFlydigi uid: selector (omit for a neutral probe)")
    parser.add_argument("--port", help="grant temporary vendor HID access on this Pi USB port")
    parser.add_argument("--second-device")
    parser.add_argument("--second-port")
    parser.add_argument("--hid-only", action="store_true")
    parser.add_argument("--motors", action="store_true", help="send haptic audio to the selected controller")
    args = parser.parse_args()
    if args.motors and (args.hid_only or not args.device):
        parser.error("--motors requires a selected controller and USB audio")
    if args.port and not args.device:
        parser.error("--port requires a selected controller")
    if args.second_port or args.second_device:
        if not (args.port and args.device and args.second_port and args.second_device):
            parser.error("two controllers require both ports and both selectors")
        if args.port == args.second_port or args.device.lower() == args.second_device.lower():
            parser.error("the two controllers must be distinct")
    if os.getuid() != 0:
        parser.error("run the gadget setup as root")
    account = pwd.getpwnam(args.user)
    if not account.pw_uid:
        parser.error("choose a non-root worker")
    if args.device:
        if not all(ds5_session.full_selector(s) for s in (args.device, args.second_device) if s):
            parser.error("--device requires a full controller UUID")
    subprocess.run(["/usr/sbin/modprobe", "libcomposite"], check=True)
    udcs = list(Path("/sys/class/udc").iterdir())
    if len(udcs) != 1 or (udcs[0] / "function").read_text().strip():
        parser.error("expected one free USB device controller")
    udc = udcs[0]
    devices = [args.device]
    if args.second_device:
        devices.append(args.second_device)
    identities = [device.lower() if device else "openflydigi-probe-" + Path("/etc/machine-id").read_text().strip()
                  for device in devices]
    with ExitStack() as stack:
        access = []
        for port, device in zip((args.port, args.second_port), (args.device, args.second_device)):
            if port:
                grant = ReceiverAccess(port, account, device)
                stack.callback(grant.lease.close)
                grant.refresh()
                access.append(grant)
        fds, card = stack.enter_context(dualsense(udc, identities, not args.hid_only))
        workers: list[subprocess.Popen[bytes]] = []
        stack.callback(stop_workers, workers)
        for i, (device, fd) in enumerate(zip(devices, fds, strict=True)):
            argv = [sys.executable, "-ISBu", str(Path(__file__).with_name("worker.py")), str(fd), udc.name]
            if i == 0 and card is not None:
                argv += ["--card", card]
                if args.motors:
                    argv.append("--motors")
            if device:
                argv += ["--device", device.lower()]
            workers.append(subprocess.Popen(
                argv, pass_fds=(fd,), user=account.pw_uid, group=account.pw_gid,
                extra_groups=os.getgrouplist(account.pw_name, account.pw_gid),
                cwd=ROOT, start_new_session=True,
                env={"HOME": account.pw_dir, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}))
        # A partial startup must also release both relays and the whole gadget.
        signal.signal(signal.SIGTERM, signal.default_int_handler)
        try:
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
            while True:
                for worker in workers:
                    if (code := worker.poll()) is not None:
                        return code
                for grant in access:
                    grant.refresh()
                time.sleep(.4)
        except KeyboardInterrupt:
            return 0
        finally:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)


if __name__ == "__main__":
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
    raise SystemExit(main())
