# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""GPA6 identification, diagnostics and mapping checks for the Vader 5 Pro 7.2.2.8 firmware image.

This is separate from the legacy 7.1 driver and from the Apex 6 editors.
Command 7 advertises mapping protocol 110 even with factory XMUL 1.8 in RAM.
"""
from . import device, gpa6, gpa6_config, gpa6_haptics, gpa6_profile, identity


VERSIONS = (22, 110, 10)
DEVICE_TYPE = 130
MAIN_FIRMWARE = 0x7228
FEATURES = 0x27


def matches(found):
    info = found["info"]
    return (found["native"] and info["device_type"] == DEVICE_TYPE
            and info["firmware"][0] == MAIN_FIRMWARE and info["features_raw"] == FEATURES)


class _ReadOnly:
    """Keep the original handle's dialect and restrict both paths to diagnostic reads."""

    dialect = "gpa6"

    def __init__(self, ctrl):
        self.claim = ctrl.claim
        if getattr(ctrl, "unnumbered_legacy", False):
            # Controller validated these unnumbered reports at open. Its low-level
            # read adds a synthetic 04 input ID for the legacy packet parsers.
            self.report_layout = gpa6.ReportLayout(0, device.PACKET_LEN, (4,))
            self._send = ctrl._send_report
        else:
            self.report_layout = ctrl.report_layout
            self._send = ctrl.send

    def send(self, report, wait, until=None):
        if report[3] not in (1, 4, 7, 0xa1, 0xa3):
            raise gpa6.ProtocolError("Vader 5 Pro GPA6 only allows diagnostic reads")
        return self._send(report, wait=wait, until=until)


def valid_uid(uid):
    return (isinstance(uid, str) and len(uid) == 32 and uid.endswith("000000")
            and all(c in "0123456789abcdef" for c in uid) and int(uid, 16) != 0)


def reader(ctrl, found):
    """Check command 1 before asking for the native UUID and format versions."""
    if not matches(found):
        raise identity.WrongDevice("Vader 5 Pro GPA6 snapshots require DeviceType 130 on 7.2.2.8")
    protocol = gpa6.Protocol(_ReadOnly(ctrl))
    uid = protocol.uid()
    # Keep the entire wire UUID for selection, including the three padding
    # bytes. A legacy selector for the same physical controller is shorter.
    if not valid_uid(uid):
        raise identity.WrongDevice("unexpected Vader 5 Pro GPA6 UUID")
    versions = protocol.versions()
    if versions != VERSIONS:
        raise gpa6.ProtocolError(f"unsupported Vader 5 Pro GPA6 formats {versions}")
    return protocol, uid, versions


def inspect_mapping(data):
    """Separate loader failures from accepted mappings with playback quirks."""
    return gpa6_profile.describe(data, allow_disable=False, press_limits=True)


def _decode(ram_id, data, versions):
    if ram_id == 5:
        return inspect_mapping(data)
    result = gpa6_config.inspect_block(ram_id, data, versions)
    if ram_id == 6:
        motors = gpa6_haptics.MotorConfig(data)
        result["decoded_scope"] = "persistent grip and trigger motors"
        result["triggers"] = {}
        for side in ("left", "right"):
            trigger = motors.trigger(side)
            result["triggers"][side] = {"mode": trigger["mode"], "params_hex": trigger["params"].hex()}
    return result


def snapshot(ctrl, *, expected_uid):
    """Capture only active RAM. Never change slots, apply, save or restore."""
    with ctrl.claim(timeout=0):
        found = identity.identify(ctrl)
        protocol, uid, versions = reader(ctrl, found)
        if uid != expected_uid:
            raise identity.WrongDevice("selected Vader 5 Pro UUID changed before snapshot")
        data = gpa6_config._read_snapshot(protocol, uid, found["info"], versions,
                                          schema="openflydigi.vader5.snapshot.v1", decode=_decode)
        final = protocol.info()
        if any(final[key] != found["info"][key] for key in ("device_type", "firmware", "features_raw")):
            raise identity.WrongDevice("Vader 5 Pro identity or firmware changed during snapshot")
        if any(not block["length"] for block in data["blocks"].values()):
            raise gpa6.ProtocolError("empty Vader 5 Pro configuration block")
        data["mock"] = device.is_mock(getattr(ctrl, "path", ""))
        return data
