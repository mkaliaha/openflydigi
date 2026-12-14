# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Controller status, global settings, explicit slot selection and snapshots."""
import json
import os
import sys

from ...application.settings import SettingChange, set_setting as change_setting
from ...domain.devices import Driver
from ...domain.settings import GLOBAL_VALUES, validate_global
from ...drivers import apex_profiles, bus
from ...storage import packages
from ...drivers.settings import ProfileSettings, read_settings
from .session import Invocation


def info(job: Invocation) -> int:
    ctrl, uid, protocol = job.device.handle, job.device.uid, job.device.protocol
    print(json.dumps({"uid": uid, "info": protocol.info(),
                      "format_versions": protocol.versions(),
                      "experimental": True, "mock": bus.is_mock(ctrl.path)}, indent=2))
    return 0


def settings(job: Invocation) -> int:
    fields = read_settings(job.device.handle, driver=Driver.APEX6, expected_uid=job.device.uid)
    print(json.dumps(fields, indent=2))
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
    port = ProfileSettings(apex_profiles.Apex6(ctrl, uid), expected_slot=job.expected_slot,
                           publish_recovery=job.publish_recovery)
    result = change_setting(SettingChange(uid, args.name, value), port)
    print(json.dumps(result.observed, indent=2))
    if not result.confirmed:
        print("Setting unconfirmed by controller readback", file=sys.stderr)
        return 1
    return 0


def slot(job: Invocation) -> int:
    args = job.args
    publisher = job.catalog.publisher("switch", path=args.recovery)

    def publish(before):
        print(f"Recovery copy: {publisher(before)}", file=sys.stderr, flush=True)

    selected = apex_profiles.switch_slot(
        job.device.handle, args.number - 1, expected_uid=job.device.uid,
        expected_slot=job.expected_slot,
        expected_config=None, publish_recovery=publish)
    print(f"Selected profile {selected.cfg_id + 1}")
    return 0


def snapshot(job: Invocation) -> int:
    args = job.args
    if os.path.lexists(args.output):
        raise FileExistsError(f"output already exists: {args.output}")
    ctrl, uid = job.device.handle, job.device.uid
    data = apex_profiles.snapshot(ctrl, expected_uid=uid)
    data["mock"] = bus.is_mock(ctrl.path)
    packages.publish(args.output, data)
    print(f"Saved active slot {data['active_slot'] + 1} RAM to {args.output}"
          + (" [MOCK]" if data["mock"] else ""))
    for name, block in data["blocks"].items():
        if "decode_error" in block:
            print(f"{name}: raw bytes retained; {block['decode_error']}", file=sys.stderr)
    return 0
