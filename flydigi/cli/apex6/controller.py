# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Controller status, global settings, explicit slot selection and snapshots."""
import json
import os
import sys

from ... import gpa6_config
from ...application.settings import SettingChange, set_setting as change_setting
from ...domain.devices import Driver, Operation
from ...domain.settings import GLOBAL_VALUES, validate_global
from ...drivers import bus
from ...drivers.access import verify_handle
from ...drivers.settings import ApexSettings
from .session import Invocation


def info(job: Invocation) -> int:
    ctrl, uid, protocol = job.device.handle, job.device.uid, job.device.protocol
    print(json.dumps({"uid": uid, "info": protocol.info(),
                      "format_versions": protocol.versions(),
                      "experimental": True, "mock": bus.is_mock(ctrl.path)}, indent=2))
    return 0


def settings(job: Invocation) -> int:
    protocol = job.device.protocol
    print(json.dumps(gpa6_config.global_config(protocol.read_ram(1), protocol.versions()[0]), indent=2))
    return 0


def set_setting(job: Invocation) -> int:
    args = job.args
    boolean = type(GLOBAL_VALUES[args.name][0]) is bool
    if boolean:
        if args.value not in ("on", "off"):
            raise ValueError("switch settings require on or off")
        value = args.value == "on"
    else:
        value = int(args.value)
    validate_global(args.name, value)
    ctrl, uid = job.device.handle, job.device.uid
    result = change_setting(SettingChange(uid, args.name, value), ApexSettings(ctrl))
    print(json.dumps(result.observed, indent=2))
    if not result.confirmed:
        print("Setting unconfirmed by controller readback", file=sys.stderr)
        return 1
    return 0


def slot(job: Invocation) -> int:
    args = job.args
    ctrl, uid, protocol = job.device.handle, job.device.uid, job.device.protocol
    with ctrl.claim(timeout=0):
        verify_handle(ctrl, expected_uid=uid, driver=Driver.APEX6, operation=Operation.SWITCH)
        previous = protocol.slot()
        if previous != args.number - 1:
            protocol.select_slot(args.number - 1, previous=previous)
    print(f"Selected profile {args.number}")
    return 0


def snapshot(job: Invocation) -> int:
    args = job.args
    if os.path.lexists(args.output):
        raise FileExistsError(f"output already exists: {args.output}")
    ctrl, uid = job.device.handle, job.device.uid
    data = gpa6_config.snapshot(ctrl, expected_uid=uid)
    data["mock"] = bus.is_mock(ctrl.path)
    gpa6_config.write_snapshot(args.output, data)
    print(f"Saved active slot {data['active_slot'] + 1} RAM to {args.output}"
          + (" [MOCK]" if data["mock"] else ""))
    for name, block in data["blocks"].items():
        if "decode_error" in block:
            print(f"{name}: raw bytes retained; {block['decode_error']}", file=sys.stderr)
    return 0
