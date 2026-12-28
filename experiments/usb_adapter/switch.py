#!/usr/bin/python3 -ISB
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Switch one or two lab receivers. All settings and the unit expire on reboot."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import pwd
import signal
import subprocess
import sys
from threading import Event
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from experiments.usb_adapter.passthrough import descriptors, product_id, receiver_path, translate
from flydigi import ds5_session

UNIT = "openflydigi-usb-lab"
SETTINGS = Path("/run", UNIT + ".json")


def selected(settings, mode, second=False):
    if second and mode not in ("pass", "ds5"):
        raise ValueError("--second selects a single receiver")
    pair = [(settings["port"], settings["device"])]
    if second or mode == "dual":
        if not settings.get("second_port") or not settings.get("second_device"):
            raise ValueError("Set both --second-port and --second-device first")
        if (settings["port"] == settings["second_port"]
                or settings["device"].lower() == settings["second_device"].lower()):
            raise ValueError("Choose distinct ports and controller identities")
        pair.append((settings["second_port"], settings["second_device"]))
    return pair[1:] if second else pair


def validate(settings, receivers):
    account = pwd.getpwnam(settings["user"])
    if not account.pw_uid or not account.pw_gid:
        raise ValueError("Choose an ordinary worker account with a private group")
    for port, selector in receivers:
        path = receiver_path(port)
        device, *_ = translate((path / "descriptors").read_bytes())
        route = ds5_session.LEGACY if product_id(device) == 0x2501 else ds5_session.APEX6
        if not route.accepts(selector):
            raise ValueError(f"Expected a matching full controller UID for {port}")


def command(mode, settings, second=False):
    receivers = selected(settings, mode, second)
    port, device = receivers[0]
    common = ["--user", settings["user"], "--port", port]
    if mode == "pass":
        return [sys.executable, "-IBu", str(HERE / "passthrough.py"), *common]
    if mode not in ("ds5", "dual"):
        raise ValueError("Expected ds5, dual or pass")
    args = [sys.executable, "-ISBu", str(HERE / "gadget.py"), *common, "--device", device]
    if mode == "dual":
        args += ["--second-port", receivers[1][0], "--second-device", receivers[1][1]]
    if settings["motors"]:
        args.append("--motors")
    return args


def active():
    return subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode == 0


def status(udc):
    print("Service", "active" if active() else "inactive")
    for item in ("function", "state", "current_speed"):
        print(item, (udc / item).read_text().strip() or "-")


def generation(receivers):
    """A replug on the same port may finish between two polls."""
    try:
        return tuple((receiver_path(port) / "devnum").read_text().strip() for port, _ in receivers)
    except OSError:
        return None


def supervise(mode, settings, second, stop):
    """Unbind a single USB device during receiver sleep in either mode."""
    receivers = selected(settings, mode, second)
    argv = command(mode, settings, second)
    failures = 0
    waiting = False
    while not stop.is_set():
        before = generation(receivers)
        try:
            if not before:
                raise FileNotFoundError("receiver absent")
            validate(settings, receivers)
            for port, _ in receivers:
                descriptors(receiver_path(port))
        except (OSError, ValueError) as exc:
            # Wait through absence and incomplete enumeration. A different
            # receiver layout must never be substituted for the chosen one.
            if not waiting:
                print("Waiting for selected USB receiver(s):", exc)
            waiting = True
            stop.wait(1)
            continue
        if waiting:
            print("Receiver(s) ready")
            failures = 0
            waiting = False
        if stop.is_set() or generation(receivers) != before:
            continue
        started = time.monotonic()
        with subprocess.Popen(argv) as child:
            try:
                while child.poll() is None and not stop.wait(.5):
                    if generation(receivers) != before:
                        break
            finally:
                if child.poll() is None:
                    child.terminate()
                try:
                    child.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    child.kill()
                    raise
        if stop.is_set():
            return
        if generation(receivers) != before or time.monotonic() - started > 10:
            failures = 0
        else:
            failures += 1
            if failures >= 3:
                raise RuntimeError("Adapter failed repeatedly with the same receiver(s)")
        print(f"Adapter exited ({child.returncode}). Rechecking selected port(s)")
        stop.wait(1)


def switch(mode, second=False):
    udc, = Path("/sys/class/udc").iterdir()
    if mode == "status":
        status(udc)
        return
    if mode != "off":
        settings = json.loads(SETTINGS.read_text())
        receivers = selected(settings, mode, second)
        # A previously configured receiver may sleep before the service
        # starts. Never drop a working mode for a missing replacement.
        if active() or generation(receivers):
            validate(settings, receivers)
        if mode != "dual":
            argv = [sys.executable, "-ISBu", str(HERE / "switch.py"), "serve", mode]
            if second:
                argv.append("--second")
        else:
            # Both DS5 relays already recover by UID. Keep the composite
            # gadget bound if only one of its receivers goes to sleep.
            argv = command(mode, settings, second)
    if active():
        subprocess.run(["systemctl", "stop", UNIT], check=True)
        time.sleep(.4)
    if mode == "off":
        status(udc)
        return
    if (udc / "function").read_text().strip():
        raise SystemExit("Another gadget owns the USB port")
    subprocess.run(["udevadm", "settle", "--timeout=5"], check=True)
    subprocess.run(["systemd-run", "--collect", "--service-type=exec", "--unit=" + UNIT,
                    "-p", "KillMode=mixed", "-p", "TimeoutStopSec=10", "-p", "RuntimeMaxSec=45min",
                    *argv], check=True)
    for _ in range(30):
        time.sleep(.2)
        if (udc / "state").read_text().strip() == "configured":
            time.sleep(1)
            break
        if not active() or not generation(receivers):
            break
    status(udc)
    if not active():
        raise SystemExit(f"Startup failed. See journalctl -u {UNIT} -n 25")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    setup = modes.add_parser("setup", help="save receiver and worker selection under /run")
    setup.add_argument("--user", required=True)
    setup.add_argument("--device", required=True)
    setup.add_argument("--port", required=True)
    setup.add_argument("--second-device")
    setup.add_argument("--second-port")
    setup.add_argument("--motors", action="store_true")
    serve = modes.add_parser("serve", help="internal worker for the transient service")
    serve.add_argument("adapter", choices=("pass", "ds5"))
    serve.add_argument("--second", action="store_true")
    for mode in ("ds5", "pass"):
        modes.add_parser(mode).add_argument("--second", action="store_true")
    for mode in ("dual", "off", "status"):
        modes.add_parser(mode)
    args = parser.parse_args()
    if os.getuid() != 0:
        parser.error("run from a trusted root-owned copy as root")
    os.umask(0o077)
    if args.mode == "serve":
        stop = Event()
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        supervise(args.adapter, json.loads(SETTINGS.read_text()), args.second, stop)
        return
    with Path("/run", UNIT + ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.mode == "setup":
            settings = vars(args)
            settings.pop("mode")
            mode = "dual" if args.second_port or args.second_device else "ds5"
            validate(settings, selected(settings, mode))
            temp = SETTINGS.with_suffix(".tmp")
            temp.write_text(json.dumps(settings))
            temp.replace(SETTINGS)
        else:
            switch(args.mode, getattr(args, "second", False))


if __name__ == "__main__":
    main()
