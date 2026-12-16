# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Controller status, global settings, and snapshots."""
import json
import os
import sys

from ...application.settings import SettingChange, set_setting as change_setting
from ...domain.devices import Driver
from ...domain.settings import GLOBAL_VALUES, validate_global
from ...drivers import bus, gpa6_capture
from ...storage import packages
from ...drivers.settings import ProfileSettings, read_settings
from .session import Invocation


def info(job: Invocation) -> int:
    pad = job.pad
    with pad.ctrl.claim(timeout=0):
        reader = gpa6_capture.qualify(pad.ctrl, job.driver, expected_uid=pad.uid)
    print(json.dumps({"uid": reader.uid, "info": reader.found["info"], "format_versions": reader.versions,
                      "experimental": True, "mock": bus.is_mock(pad.ctrl.path)}, indent=2))
    return 0


def settings(job: Invocation) -> int:
    # The restricted reader requires a full review. Apex also permits a
    # standalone settings read when an unrelated profile block is damaged.
    if job.driver is Driver.VADER5:
        fields = job.active(verify_global=True).settings()
    else:
        fields = read_settings(job.pad.ctrl, driver=job.driver, expected_uid=job.pad.uid)
    print(json.dumps(fields, indent=2))
    return 0


def set_setting(job: Invocation) -> int:
    args = job.args
    boolean = type(GLOBAL_VALUES[args.name][0]) is bool
    value: int
    if boolean:
        if args.value not in ("on", "off"):
            raise ValueError("switch settings require on or off")
        value = args.value == "on"
    else:
        value = int(args.value)
    validate_global(args.name, value)
    port = ProfileSettings(job.pad, expected_slot=job.expected_slot, publish_recovery=job.publish_recovery)
    result = change_setting(SettingChange(job.pad.uid, args.name, value), port)
    print(json.dumps(result.observed, indent=2))
    if not result.confirmed:
        print("Setting unconfirmed by controller readback", file=sys.stderr)
        return 1
    return 0


def snapshot(job: Invocation) -> int:
    args = job.args
    if os.path.lexists(args.output):
        raise FileExistsError(f"output already exists: {args.output}")
    # A diagnostic file must represent one uninterrupted capture. The
    # editor's automatic retry after a read timeout does not apply here.
    data = gpa6_capture.read(job.pad.ctrl, expected_uid=job.pad.uid, driver=job.driver)
    packages.publish(args.output, data)
    print(f"Saved active slot {data['active_slot'] + 1} RAM to {args.output}"
          + (" [MOCK]" if data["mock"] else ""))
    for name, block in data["blocks"].items():
        if "decode_error" in block:
            print(f"{name}: raw bytes retained; {block['decode_error']}", file=sys.stderr)
    return 0
