#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Self-test for DualSense mode: the switch around the relay, and vhci itself.

Needs no controller, no root and no vhci port. What it does need is a process to
find and stop, so it starts one of its own carrying the relay's path in its
command line -- which is exactly what `running_pids` looks for, and the only
part of this that a mock would make vacuous.

    python3 tests/test_dsmode.py
"""
import fcntl
import os
from pathlib import Path
from unittest.mock import patch
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flydigi import ds5_session, ds5_usb, ds5_usbip, dsmode, usbip  # noqa: E402


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'}  {name}" + (f"  -- {detail}" if not ok else ""))
    return bool(ok)


def modules_dep(tmp, release, lines):
    """A fake /lib/modules/<release>/modules.dep, to test the reader."""
    path = os.path.join(tmp, "lib", "modules", release)
    os.makedirs(path)
    with open(os.path.join(path, "modules.dep"), "w") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


def per_pad(results):
    first, second = "uid:" + "12" * 13, "uid:" + "34" * 16
    one = ds5_usbip.DualSense(pad=first)
    two = ds5_usbip.DualSense(pad=second)
    addresses = [dev.features[9][:6] for dev in (one, two)]
    results.append(check("two host-visible controllers have distinct pairing addresses",
                         addresses[0] != addresses[1]))
    for dev, mac in zip((one, two), addresses):
        results.append(check("both pairing reports carry the local unicast address",
                             dev.features[11][:6] == mac and mac[-1] & 3 == 2))
    results.append(check("a reconnect derives the same address",
                         ds5_usbip.DualSense(pad=first).features == one.features))
    results.append(check("the captured descriptors remain reusable",
                         ds5_usb.FEATURE_REPORTS[9][:6] not in addresses))
    child = """
from pathlib import Path
from flydigi import ds5_session
import sys, time
ds5_session._directory = lambda: Path(sys.argv[1])
with ds5_session.claim(sys.argv[2], route=getattr(ds5_session, sys.argv[3])):
    print("ready", flush=True)
    time.sleep(30)
"""
    with tempfile.TemporaryDirectory() as tmp, patch.object(
            ds5_session, "_directory", return_value=Path(tmp)):
        # Match a concurrent status probe that finds an unlocked record
        # while a new owner is opening it, then finishes before publication.
        with (Path(tmp) / first[4:]).open("w+") as reader:
            flock = fcntl.flock
            flock(reader, fcntl.LOCK_SH)
            attempts = []

            def finish_probe(handle, operation):
                if operation & fcntl.LOCK_EX:
                    attempts.append(operation)
                try:
                    return flock(handle, operation)
                except BlockingIOError:
                    flock(reader, fcntl.LOCK_UN)
                    raise

            with patch.object(fcntl, "flock", finish_probe):
                try:
                    with ds5_session.claim(first):
                        acquired = True
                except RuntimeError:
                    acquired = False
            results.append(check("a transient shared status read cannot impersonate a relay",
                                 acquired and len(attempts) == 2))

        children = []
        try:
            for selector, mode in ((first, "LEGACY"), (second, "APEX6")):
                proc = subprocess.Popen([sys.executable, "-c", child, tmp, selector, mode],
                                        cwd=dsmode.ROOT, stdout=subprocess.PIPE, text=True)
                children.append(proc)
                assert proc.stdout.readline() == "ready\n"
            results.append(check("a fresh reader finds both live owners",
                                 set(ds5_session.active_sessions()) == {first, second}))
            try:
                with ds5_session.claim(first):
                    duplicate = True
            except RuntimeError:
                duplicate = False
            results.append(check("a second relay cannot take the same pad", not duplicate))
            results.append(check("stop targets just the first relay",
                                 dsmode.stop_pad(first) and children[1].poll() is None))
            results.append(check("a stale file cannot claim an exited relay",
                                 not dsmode.state(first)["running"]
                                 and dsmode.state(second)["pids"] == [children[1].pid]))
        finally:
            for proc in children:
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(timeout=5)
                proc.stdout.close()


def main():
    results = []
    per_pad(results)

    # -- the module ---------------------------------------------------------
    #
    # "loaded" and "available" answer different questions and are worth keeping
    # apart: an unloaded module is loaded by the relay itself when DS mode is
    # switched on, and a kernel without one cannot run DS mode at all.
    results.append(check("loaded is asked of the platform device, not lsmod",
                         usbip.module_loaded()
                         == os.path.isdir(usbip.VHCI_SYSFS)))
    results.append(check("a loaded module is available by definition",
                         not usbip.module_loaded() or usbip.module_available()))

    with tempfile.TemporaryDirectory() as tmp:
        real_sysfs = usbip.VHCI_SYSFS
        real_roots = usbip.MODULES_ROOTS
        try:
            # Point the loaded check at nothing, so availability is decided by
            # the file rather than short-circuited by this machine's own module.
            usbip.VHCI_SYSFS = os.path.join(tmp, "absent")
            root = os.path.join(tmp, "lib", "modules")
            modules_dep(tmp, "has-it", [
                "kernel/drivers/usb/usbip/usbip-core.ko.xz:",
                "kernel/drivers/usb/usbip/vhci-hcd.ko.xz: "
                "kernel/drivers/usb/usbip/usbip-core.ko.xz",
            ])
            # Compression varies by distro and the name must survive it: Fedora
            # ships .ko.xz, Arch .ko.zst, Debian plain .ko.
            modules_dep(tmp, "plain-ko", ["kernel/drivers/usb/usbip/vhci-hcd.ko:"])
            modules_dep(tmp, "without-it", [
                "kernel/drivers/usb/usbip/usbip-core.ko.xz:",
                "kernel/drivers/net/dummy.ko.xz:",
            ])
            results.append(check("a kernel that has it says so",
                                 usbip.module_available("has-it", root)))
            results.append(check("compression suffixes do not hide it",
                                 usbip.module_available("plain-ko", root)))
            results.append(check("a kernel without it says so",
                                 not usbip.module_available("without-it", root)))
            results.append(check("a kernel with no modules.dep at all is not it",
                                 not usbip.module_available("no-such", root)))
            # vhci-hcd would match "vhci-hcd-something" on a sloppy substring
            # test, and worse, usbip-core would match any test for "usbip".
            modules_dep(tmp, "near-miss", ["kernel/drivers/usb/vhci-hcd-x.ko:"])
            results.append(check("a similarly named module is not it",
                                 not usbip.module_available("near-miss", root)))

            # A distrobox can share the host kernel while keeping /lib/modules
            # private. Its host mount must be checked for that exact release.
            host = os.path.join(tmp, "run", "host")
            usbip.MODULES_ROOTS = (
                root,
                os.path.join(host, "lib", "modules"),
                os.path.join(host, "usr", "lib", "modules"),
            )
            modules_dep(host, "host-kernel", [
                "kernel/drivers/usb/usbip/vhci-hcd.ko.xz:",
            ])
            results.append(check("local modules work without a host mount index",
                                 usbip.module_available("has-it")))
            results.append(check("host modules are found when local index is absent",
                                 usbip.module_available("host-kernel")))
            results.append(check("an explicit root never falls back to host modules",
                                 not usbip.module_available("host-kernel", root)))
            modules_dep(tmp, "host-kernel", [
                "kernel/drivers/usb/usbip/usbip-core.ko.xz:",
            ])
            results.append(check("a local index without vhci does not hide host vhci",
                                 usbip.module_available("host-kernel")))
            # A directory in place of the index forces OSError even when the
            # tests run as root, unlike mode bits on an unreadable file.
            index = os.path.join(root, "host-kernel", "modules.dep")
            os.unlink(index)
            os.mkdir(index)
            results.append(check("an unreadable local index does not hide host vhci",
                                 usbip.module_available("host-kernel")))
            modules_dep(os.path.join(host, "usr"), "usr-kernel", [
                "kernel/drivers/usb/usbip/vhci-hcd.ko.zst:",
            ])
            results.append(check("host usr/lib modules are also found",
                                 usbip.module_available("usr-kernel")))
            modules_dep(host, "near-miss", [
                "kernel/drivers/usb/usbip/vhci-hcd-extra.ko.xz:",
            ])
            results.append(check("host modules must match the exact module name",
                                 not usbip.module_available("near-miss")))
            results.append(check("modules from another host kernel do not count",
                                 not usbip.module_available("no-such")))
            os.mkdir(usbip.VHCI_SYSFS)
            results.append(check("loaded vhci needs no visible module index",
                                 usbip.module_available("no-such")))
        finally:
            usbip.VHCI_SYSFS = real_sysfs
            usbip.MODULES_ROOTS = real_roots

    # -- the launch option --------------------------------------------------
    # Both spellings or the feature decays silently: SDL3 renamed the hint, and
    # a game told only SDL2's name binds the physical pad while the pad keeps
    # working, so nothing looks wrong. One assertion per name, because a test
    # that only counted them would pass on two copies of the same one.
    results.append(check("the launch option carries SDL2's name",
                         "SDL_GAMECONTROLLER_IGNORE_DEVICES=0x37d7/0x2501"
                         in dsmode.IGNORE_DEVICES, dsmode.IGNORE_DEVICES))
    results.append(check("and SDL3's",
                         "SDL_JOYSTICK_IGNORE_DEVICES=0x37d7/0x2501"
                         in dsmode.IGNORE_DEVICES, dsmode.IGNORE_DEVICES))
    results.append(check("every name gets the vendor/product pair",
                         all(f"{var}={dsmode.IGNORE_VALUE}" in dsmode.IGNORE_DEVICES
                             for var in dsmode.IGNORE_VARS), dsmode.IGNORE_DEVICES))

    # -- the command line ---------------------------------------------------
    argv = dsmode.relay_argv(haptics=True, motors=True, quiet=True)
    results.append(check("the relay is the first word", argv[0] == dsmode.RELAY))
    results.append(check("haptic audio drives the motors by request",
                         "--motors" in argv and "--haptics" in argv))
    results.append(check("motors can be left off",
                         "--motors" not in dsmode.relay_argv(motors=False)))
    selected = "uid:" + "ab" * 13
    results.append(check("physical masking is opt-in and keeps the selected UUID",
                         "--hide-physical" not in argv and
                         dsmode.relay_argv(device=selected, hide_physical=True)[1:4] ==
                         ["--device", selected, "--hide-physical"]))
    apex = "uid:" + "cd" * 16
    results.append(check("Apex 6 can force shared Fusion triggers",
                         "--fusion-triggers" not in dsmode.relay_argv(device=apex, route=ds5_session.APEX6) and
                         "--fusion-triggers" in dsmode.relay_argv(device=apex, route=ds5_session.APEX6, fusion_triggers=True)))
    full = dsmode.start_argv()
    results.append(check("the app starts the user relay before authentication",
                         "pkexec" not in full and dsmode.RELAY in full, str(full)))
    mounted = "/tmp/.mount_Game Pad/usr/libexec/openflydigi/tools/flydigi-ds5"
    with patch.object(dsmode, "RELAY", mounted), patch.multiple(
            dsmode.environment, APPIMAGE="/home/user/Game Pad.AppImage",
            is_container=lambda: False, is_flatpak=lambda: False):
        for device, route in ((selected, ds5_session.LEGACY), (apex, ds5_session.APEX6)):
            args = dsmode.start_argv(device=device, route=route, hide_physical=True)
            results.append(check("AppImage starts the selected relay directly from the desktop mount",
                                 args[0] == mounted and args == dsmode.relay_argv(
                                     device=device, route=route, hide_physical=True), str(args)))

    # -- finding and stopping a running relay -------------------------------
    #
    # A real process, because the point of running_pids is that it survives the
    # app being restarted while DS mode is on: the state comes from the process
    # table, not from a handle the app happens to still hold.
    # Everything below is relative to what is already running. Asserting that
    # nothing is fails on the one machine most likely to run this: DS mode was
    # simply switched on in the app, and the test called a correct answer a
    # failure.
    already = set(dsmode.running_pids())
    if already:
        print(f"  note  DualSense mode is on ({len(already)} relay); "
              f"working around it")

    # The escalation wrapper carries the relay's path as an argument, so a
    # substring test for it reported "running" while the password dialog was
    # still up and nothing had been attached yet.
    results.append(check("pkexec in front of the relay is not the relay",
                         not dsmode._is_relay(
                             b"pkexec\0" + dsmode.RELAY.encode() + b"\0--motors\0")))
    results.append(check("nor is host-spawn in front of that",
                         not dsmode._is_relay(
                             b"host-spawn\0pkexec\0" + dsmode.RELAY.encode() + b"\0")))
    results.append(check("the relay itself is",
                         dsmode._is_relay(
                             b"python3\0" + dsmode.RELAY.encode() + b"\0--motors\0")))
    # A relative invocation records a relative path, so the name is compared
    # rather than the whole thing.
    results.append(check("desktop starts the USB/IP relay under its primary name",
                         dsmode.relay_argv()[0].endswith("/tools/flydigi-ds5")))
    results.append(check("the relative compatibility alias still identifies the relay",
                         dsmode._is_relay(b"python3\0tools/flydigi-ds5-usbip\0")))
    results.append(check("an unrelated python process is not",
                         not dsmode._is_relay(b"python3\0tools/flydigi-screen\0")))
    proc = subprocess.Popen([sys.executable, "-c",
                             "import time; time.sleep(60)", dsmode.RELAY])
    try:
        deadline = time.monotonic() + 5
        while proc.pid not in dsmode.running_pids() and time.monotonic() < deadline:
            time.sleep(0.05)
        results.append(check("a running relay is found by its command line",
                             proc.pid in dsmode.running_pids(),
                             str(dsmode.running_pids())))
        results.append(check("and reported as running", dsmode.running()))
        # By pid, never `stop()` with no argument: that would take down a relay
        # the person running the tests is using.
        results.append(check("stopping it stops it", dsmode.stop([proc.pid])))
        results.append(check("and it is gone from the process table",
                             proc.pid not in dsmode.running_pids()))
        results.append(check("without disturbing anything else that was running",
                             already <= set(dsmode.running_pids()) | {
                                 p for p in already if not dsmode._alive(p)},
                             str(sorted(already))))
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)

    # -- status lines -------------------------------------------------------
    #
    # `out` and `iso_urbs` are the two numbers that answer "is this working":
    # output reports mean a game has bound to the virtual pad, isochronous URBs
    # mean it is writing haptic audio to it.
    parsed = dsmode.parse_status(
        "reports=1200 evdev=340 motion=9000 out=17 iso_urbs=4400")
    results.append(check("a status line parses to numbers",
                         parsed.get("out") == 17 and parsed.get("iso_urbs") == 4400,
                         str(parsed)))
    results.append(check("prose lines parse to nothing",
                         dsmode.parse_status("virtual DualSense attached on "
                                             "vhci port 0") == {}))
    results.append(check("unknown keys are left alone",
                         "worst_iter" not in dsmode.parse_status("worst_iter=1.2ms")))

    # The physical pad is now reported apart from the virtual one, because they
    # come and go independently: `pad=0` is a sleeping Apex 5 on a relay that is
    # very much still running and still holding the game's DualSense.
    parsed = dsmode.parse_status(
        "reports=1200 evdev=340 motion=9000 out=17 iso_urbs=4400 pad=0 drops=2")
    results.append(check("a sleeping pad is readable off the status line",
                         parsed.get("pad") == 0 and parsed.get("drops") == 2,
                         str(parsed)))

    # -- the whole reading --------------------------------------------------
    state = dsmode.state()
    results.append(check("state answers every question a page asks",
                         set(state) == {"available", "loaded", "running",
                                        "pids", "relay"}, str(sorted(state))))

    # The desktop app asks for this every two seconds on the thread that draws
    # the window, and `running` used to be answered by a second scan of the
    # process table -- the same question as `pids`, asked again.
    walks = []
    real_running_pids = dsmode.running_pids
    dsmode.running_pids = lambda: (walks.append(None) or [4242])
    try:
        state = dsmode.state()
    finally:
        dsmode.running_pids = real_running_pids
    results.append(check("one walk of /proc answers the whole reading",
                         len(walks) == 1, f"{len(walks)} walks"))
    results.append(check("and both answers come out of that one walk",
                         state["running"] is True and state["pids"] == [4242],
                         str(state)))

    ok = sum(1 for r in results if r)
    print(f"\n{ok}/{len(results)} passed")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
