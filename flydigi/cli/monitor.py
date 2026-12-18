# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Drive Apex 5 triggers from game memory, using Flydigi's XGameMonitor configs.

Reads the game's memory via /proc/<pid>/mem -- nothing is injected and the game
runs untouched under Proton.

    tools/flydigi-monitor mods/.../configs/sekiro.json
    tools/flydigi-monitor --probe <config>     # resolve + print values only

Needs kernel.yama.ptrace_scope = 0 (check: sysctl kernel.yama.ptrace_scope).
Pointer chains are build-specific: a game update will usually break a config
until Flydigi ships new offsets.
"""
import argparse
import os
import sys
import time

from .common import Effect, register, resolve, run
from flydigi import effects, identity, monitor
from flydigi import registry
from flydigi.device import DeviceNotFound


def log(msg):
    print(f"[monitor] {msg}", flush=True)


class DryRunController:
    def send(self, buf, wait=0.0):
        return []


def check_ptrace_scope():
    try:
        with open("/proc/sys/kernel/yama/ptrace_scope") as fh:
            scope = int(fh.read().strip())
    except OSError:
        return
    if scope != 0:
        log(f"warning: kernel.yama.ptrace_scope={scope}; reading game memory will")
        log("         likely fail. Set it to 0 or grant CAP_SYS_PTRACE.")


def command(argv, context):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config", help="path to an XGameMonitor config json")
    ap.add_argument("--probe", action="store_true",
                    help="print resolved base and define values, no HID writes")
    ap.add_argument("--process", help="override the config's process_name")
    ap.add_argument("--quiet", action="store_true")
    registry.add_device_argument(ap)

    register(ap, execute, Effect.LIVE)
    args = ap.parse_args(argv)
    resolve(ap, args)
    return args.handler(args, ap, context)


def execute(args, ap, context):

    try:
        config = monitor.load_config(args.config)
    except (OSError, ValueError) as exc:
        ap.exit(1, f"Could not read {args.config}: {exc}\n")
    process_name = args.process or config.get("process_name")
    log(f"{config.get('game_name') or '?'} -- process {process_name!r}, "
        f"{len(config.get('vDefines') or [])} defines, "
        f"{len(config.get('vFilters') or [])} filters, "
        f"period {config.get('period')}ms")
    check_ptrace_scope()

    try:
        pid = monitor.find_process(process_name)
    except monitor.ProcessNotFound as exc:
        sys.exit(f"{exc} -- is the game running?")
    log(f"pid {pid}")

    try:
        base, path = monitor.find_module_base(pid, config.get("module_name"))
    except (monitor.ModuleNotFound, OSError) as exc:
        sys.exit(f"could not resolve module base: {exc}")
    log(f"module base 0x{base:X} ({os.path.basename(path)})")

    if args.probe:
        ctrl = DryRunController()
    else:
        try:
            ctrl = registry.open_capable_pad(args.device, "adaptive_triggers")
        except (DeviceNotFound, registry.DeviceBusy, identity.WrongDevice, OSError) as exc:
            sys.exit(str(exc))
        log(f"controller: {ctrl.path}")

    engine = monitor.Engine(config, ctrl, verbose=not args.quiet)

    try:
        with monitor.MemoryReader(pid) as reader:
            while True:
                if not os.path.exists(f"/proc/{pid}"):
                    log("game exited")
                    break
                engine.flush_pending()
                changed = engine.poll(reader, base)
                if changed and not args.probe:
                    engine.evaluate(changed)
                time.sleep(engine.period)
    except PermissionError:
        sys.exit("permission denied reading game memory -- check ptrace_scope")
    except KeyboardInterrupt:
        pass
    finally:
        if not args.probe:
            try:
                result = effects.reset_triggers(ctrl)
                log(f"trigger reset acknowledgements: {result.summary()}")
            finally:
                ctrl.close()


def main(argv=None, context=None) -> int:
    return run(argv, context, command)
