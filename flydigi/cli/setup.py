# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Check and perform the system setup: udev rules and the daemon's unit.

The desktop app drives the same functions in-process, so this is the CLI half
of one implementation rather than a second one. Run without arguments for the
checklist:

    tools/apex5-setup

Changing udev rules requires administrator access through pkexec on the host.
See flydigi.host.environment.escalation_for for container launch options.
"""
import argparse
import os

from .common import Effect, register, resolve, run
from flydigi import host_client
from flydigi.host import environment, install, probes, readiness

MARK = {readiness.OK: "ok", readiness.FAIL: "FAIL", readiness.SKIP: "--", readiness.UNKNOWN: "?"}


def show(args):
    checks = probes.checks()
    width = max(len(c.label) for c in checks)
    for c in checks:
        print(f"  [{MARK[c.state]:>4}]  {c.label:<{width}}  {c.detail}")
    failed = [c for c in checks if c.state == readiness.FAIL]
    if failed:
        fixes = sorted({c.fix for c in failed if c.fix})
        # Not every failure has a fix here -- a kernel without vhci-hcd is real
        # and is not something this can install -- and printing "Fix with:" with
        # nothing after it made the list look broken rather than the machine.
        line = f"{len(failed)} problem(s)."
        if fixes:
            line += " Fix with: " + ", ".join(f"apex5-setup {f}" for f in fixes)
        print("\n" + line)
        return 1
    print("\nnothing failing")
    return 0


def change_rules(args):
    if os.geteuid() != 0:
        return install.request_rules(capture=False, action=args.cmd,
                                     announce=lambda cmd: print(f"escalating: {cmd}", flush=True)).returncode
    if args.cmd == "remove-rules":
        print(f"Removed {install.remove_rules()} and reloaded udev. "
              "Reconnect your devices or reboot to clear old permissions.")
    elif args.cmd == "use-packaged-rules":
        print(f"Using packaged rules. Saved the local copy as {install.use_packaged_rules()}. "
              "Reconnect your devices. Reboot to clear any access left over from the old rules.")
    else:
        print(f"installed {install.install_rules()}")
    return 0


def command(argv, context):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    for name, handler, help_text in (
            ("sessions", sessions, "list active USB DualSense relays by controller UUID"),
            ("check", show, "report what is set up and what is not (default)"),
            ("install-unit", install_unit, "install the per-user host helper and game detector"),
            ("remove-unit", remove_unit, "stop, disable and delete the unit"),
            ("install-desktop", install_desktop, "add the app to the application menu"),
            ("remove-desktop", remove_desktop, "remove it from the application menu"),
            ("enable", set_enabled, "start the daemon at login"),
            ("disable", set_enabled, "stop starting the daemon at login"),
            ("start", set_running, "start game detection now"),
            ("stop", set_running, "stop game detection and keep the host helper available"),
            ("install-rules", change_rules, "copy the udev rules into /etc (needs root)"),
            ("remove-rules", change_rules, "delete the local OpenFlydigi rules installed from source or AppImage (needs root)"),
            ("use-packaged-rules", change_rules, "back up a stock /etc override and use the RPM or DEB rules (needs root)"),
    ):
        register(sub.add_parser(name, help=help_text), handler, Effect.HOST)
    stop = sub.add_parser("stop-relay", help="stop one USB DualSense relay")
    stop.add_argument("uuid")
    register(stop, stop_relay, Effect.HOST)
    args = ap.parse_args(argv if argv else ["check"])
    resolve(ap, args)
    return args.handler(args)


def sessions(args):
    for uid, record in host_client.sessions().items():
        pad = record.get("pad", {})
        print(uid, pad.get("nickname") or pad.get("model") or "")
    return 0


def stop_relay(args):
    if not host_client.stop_relay(args.uuid):
        raise RuntimeError(f"The relay for {args.uuid} is still running.")
    return 0


def install_unit(args):
    print(f"wrote {install.install_unit()}")
    return 0


def remove_unit(args):
    install.remove_unit()
    print("unit removed")
    return 0


def install_desktop(args):
    try:
        path = install.install_desktop()
    except RuntimeError as exc:
        print(exc)
        return 1
    print(f"wrote {path}")
    print(f"  runs: {environment.desktop_exec()}")
    return 0


def remove_desktop(args):
    install.remove_desktop()
    print("menu entry removed")
    return 0


def set_enabled(args):
    state = host_client.set_login(args.cmd == "enable")
    print("start at login: " + ("on" if state else "off"))
    return 0 if state == (args.cmd == "enable") else 1


def set_running(args):
    state = host_client.set_detection(args.cmd == "start")
    print("daemon: " + ("running" if state else "stopped"))
    return 0 if state == (args.cmd == "start") else 1


def main(argv=None, context=None) -> int:
    return run(argv, context, command, errors=(RuntimeError, ValueError, OSError))
