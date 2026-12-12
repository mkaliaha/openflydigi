# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Read-only GPA6 diagnostics for the Vader 5 Pro 7.2.2.8 firmware image.

This is separate from the legacy 7.1 driver and from the Apex 6 editors.
Command 7 advertises mapping protocol 110 even with factory XMUL 1.8 in RAM.
"""
from . import device, gpa6, gpa6_actions, gpa6_config, gpa6_haptics, gpa6_profile, identity


def matches(found):
    info = found["info"]
    return (found["native"] and info["device_type"] == 130
            and info["firmware"][0] == 0x7228 and info["features_raw"] == 0x27)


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


def reader(ctrl, found):
    """Check command 1 before asking for the native UUID and format versions."""
    if not matches(found):
        raise identity.WrongDevice("Vader 5 Pro GPA6 snapshots require DeviceType 130 on 7.2.2.8")
    protocol = gpa6.Protocol(_ReadOnly(ctrl))
    uid = protocol.uid()
    # Keep the entire wire UUID for selection, including the three padding
    # bytes. A legacy selector for the same physical controller is shorter.
    if len(uid) != 32 or not uid.endswith("000000") or not int(uid, 16):
        raise identity.WrongDevice("unexpected Vader 5 Pro GPA6 UUID")
    versions = protocol.versions()
    if versions != (22, 110, 10):
        raise gpa6.ProtocolError(f"unsupported Vader 5 Pro GPA6 formats {versions}")
    return protocol, uid, versions


def inspect_mapping(data):
    """Flag known loader failures even if the A3 bytes and CRC are valid.

    These warnings apply only to the 7.2.2.8 onboard XMUL 1.10 loader.
    Raw inputs during third-party takeover are independent of this mapping.
    """
    result = gpa6_profile.describe(data)
    if result["version"] != "1.10":
        return result
    config = gpa6_profile.MappingConfig(data)
    warnings = []
    extra = {name for name, number in gpa6_actions.BUTTONS.items() if number >= 14}

    def check(location, target):
        if target["type"] in ("btn_gamepad", "turbo_gamepad"):
            output = target.get("id", target.get("button_id"))
            if output == "none" or output in extra:
                warnings.append(f"{location} uses unsupported onboard output {output}")

    for layer in result["layers"]:
        number = layer["id"]
        for source in layer["overrides"]:
            actions = config.activators(source, layer=number)
            if not actions:
                warnings.append(f"Layer {number} {source} has an empty override")
            for action in actions:
                check(f"Layer {number} {source}", action["target"])
        if isinstance(layer["macros"], list):
            for macro in layer["macros"]:
                for step in macro["steps"]:
                    target = step.get("target", {"type": "btn_gamepad", "id": step.get("key")})
                    check(f"Layer {number} macro {macro['macro_id']}", target)
        for side, zones in layer["trigger_zones"].items():
            for zone in zones:
                check(f"Layer {number} {side} trigger", zone["target"])
        for side, stick in layer["stick_zones"].items():
            for zone in stick["zones"] if stick else ():
                check(f"Layer {number} {side} stick", zone["target"])
    if warnings:
        result["activation_warnings"] = list(dict.fromkeys(warnings))
    return result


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
