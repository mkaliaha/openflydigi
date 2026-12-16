# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Configuration envelopes, stored layout descriptors and global and lighting fields."""
import binascii
import struct

from ...domain.settings import GLOBAL_VALUES
from . import rules, wire


RAM_BLOCKS = {1: "global", 4: "lighting", 5: "mapping", 6: "motors"}
# Command 7 describes the device's mapping protocol. Updated controllers can
# still contain the exact XMUL 1.9 bytes saved by their previous firmware.
MAPPING_LAYOUTS = {18: (8,), 19: (9,), 110: (9, 10)}


def supports_mapping_features(protocol_version):
    """The device advertises its writable layout separately from the stored profile."""
    return 10 in MAPPING_LAYOUTS.get(protocol_version, ())


def require_mapping_features(protocol_version):
    if not supports_mapping_features(protocol_version):
        raise wire.ProtocolError("these mappings require Apex 6 mapping protocol 110")


def can_retain_mapping(info, protocol_version, blob):
    """Apex 6 firmware 9.0.8.6 can save and replay its original 1.9 bytes on protocol 110.

    A local Turbo clear can leave an extra button bound to itself. That
    binding loads on 1.9 and fails activation if converted to 1.10.
    """
    retained = rules.from_info(info).retained_mapping
    return (retained is not None and protocol_version == retained[0]
            and mapping_header(blob)["version"] == retained[1])


def wrap_blob(data):
    if len(data) + 4 > wire.MAX_RAM_SIZE:
        raise ValueError("configuration exceeds supported RAM size")
    return struct.pack("<HH", len(data) + 4, binascii.crc_hqx(data, 0xffff)) + bytes(data)


def unwrap_blob(data, magic):
    """XMUL/LGHT may be bare or prefixed by total length and CCITT CRC16."""
    if data.startswith(magic):
        return data
    if len(data) < 4 or data[4:8] != magic:
        raise wire.ProtocolError(f"missing {magic.decode()} magic")
    length, crc = struct.unpack_from("<HH", data)
    if length != len(data) or binascii.crc_hqx(data[4:], 0xffff) != crc:
        raise wire.ProtocolError("configuration envelope length/CRC16 mismatch")
    return data[4:]


def mapping_header(data, *, protocol_version=None, build=rules.APEX):
    """Inspect the stored XMUL header and optionally check the device protocol."""
    data = unwrap_blob(data, b"XMUL")
    if len(data) < 28:
        raise wire.ProtocolError("truncated XMUL header")
    version = struct.unpack_from("<I", data, 4)[0]
    if version not in (8, 9, 10):
        raise wire.ProtocolError(f"unsupported XMUL version {version}")
    if protocol_version is not None:
        if protocol_version not in MAPPING_LAYOUTS:
            raise wire.ProtocolError("unsupported mapping protocol version")
        factory = build.factory_mapping
        if version not in MAPPING_LAYOUTS[protocol_version] and factory != (protocol_version, f"1.{version}"):
            raise wire.ProtocolError("mapping header and source protocol version disagree")
    if data[8] != 1 or data[20] != 0:
        raise wire.ProtocolError("unsupported XMUL slot count/ID")
    long_ms, double_ms = struct.unpack_from("<HH", data, 12)
    return {"version": f"1.{version}", "layer_count": data[24],
            "long_press_ms": long_ms, "double_press_ms": double_ms,
            "decoded_scope": "header only"}


def lighting_config(data):
    """Decode LGHT v2, including both checksums and the six known base modes.

    This is a strict reader: unknown tails/flags are left opaque in snapshots
    instead of being silently discarded by a future configuration writer.
    """
    data = unwrap_blob(data, b"LGHT")
    if len(data) < 14:
        raise wire.ProtocolError("truncated LGHT header")
    version, length, checksum = struct.unpack_from("<HIH", data, 4)
    if version != 2:
        raise wire.ProtocolError(f"unsupported LGHT version {version}")
    if checksum != sum(data[:10]) & 0xffff or len(data) != length + 14:
        raise wire.ProtocolError("LGHT header checksum/length mismatch")
    payload = data[12:-2]
    if struct.unpack_from("<H", data, len(data) - 2)[0] != sum(payload) & 0xffff:
        raise wire.ProtocolError("LGHT data checksum mismatch")
    if not payload:
        raise wire.ProtocolError("missing LGHT mode")
    mode = payload[0]
    if mode == 0:
        end, config = 1, None
    elif mode == 1 and len(payload) >= 5:
        end = 5
        config = {"color": dict(zip(("r", "g", "b"), payload[1:4])),
                  "brightness": payload[4]}
    elif mode in (2, 3) and len(payload) >= 4:
        count = payload[3]
        end = 4 + 3 * count
        if count > 8 or len(payload) < end:
            raise wire.ProtocolError("invalid LGHT color count/length")
        config = {"brightness": payload[1], "speed": payload[2],
                  "colors": [dict(zip(("r", "g", "b"), payload[i:i + 3]))
                             for i in range(4, end, 3)]}
    elif mode in (4, 5) and len(payload) >= 3:
        end, config = 3, {"brightness": payload[1], "speed": payload[2]}
    else:
        raise wire.ProtocolError("unknown or truncated LGHT mode")
    if len(payload) not in (end, end + 1) or (len(payload) > end and payload[end] > 1):
        raise wire.ProtocolError("unsupported LGHT trailing data/flags")
    return {"version": version, "base": {"mode": mode, "config": config},
            "vibration": bool(payload[end]) if len(payload) > end else False}


def global_config(data, version, *, slot=None):
    """Inspect the shared settings in the 80-byte v22/v25 global payload."""
    if version not in (22, 25) or len(data) != 82:
        raise wire.ProtocolError("unsupported global format version/length")
    if slot is not None and data[:2] != bytes((1, slot)):
        raise wire.ReloadRequired("Global settings do not belong to the active slot")
    p = data[2:82]  # web core tn strips the two-byte RAM prefix
    return {"display_name": p[7:39].split(b"\0", 1)[0].decode("utf-8", "replace"),
            "sleep_time": p[3], "quick_switch": p[4] == 1,
            "stick_center_auto_adjust": p[39] == 1, "local_mapping": p[40] == 1,
            "usb_report_rate_hz": struct.unpack_from("<H", p, 41)[0],
            "stick_resolution": p[43], "allow_third_party": p[47] == 1,
            "xinput_home": p[52] == 1}


# Command A0 field ID and its offset within the 80-byte global payload.
_GLOBAL_LAYOUT = {
    "sleep_time": (32, 3),
    "quick_switch": (20, 4),
    "stick_center_auto_adjust": (25, 39),
    "local_mapping": (23, 40),
    "usb_report_rate_hz": (33, 41),
    "stick_resolution": (34, 43),
    "allow_third_party": (37, 47),
    "xinput_home": (38, 52),
}
GLOBAL_FIELDS = {name: (field, offset, GLOBAL_VALUES[name])
                 for name, (field, offset) in _GLOBAL_LAYOUT.items()}


def global_field(name):
    """Return the A0 field and its slice in the complete RAM 1 block."""
    command, offset, _ = GLOBAL_FIELDS[name]
    start = offset + 2
    return command, slice(start, start + (2 if name == "usb_report_rate_hz" else 1))


def restorable_global(data, name):
    """Return exact A0 rollback bytes from a format-checked global block.

    The display decoder projects unknown switch bytes to False. Never use
    such a projection as evidence that a write can be reverted.
    """
    _, region = global_field(name)
    raw = bytes(data[region])
    if len(raw) != region.stop - region.start or int.from_bytes(raw, "little") not in GLOBAL_VALUES[name]:
        raise wire.ProtocolError(f"unsupported value of {name} in global settings")
    return raw


def encode_lighting(config):
    """Build LGHT v2 using the same six modes as the vendor client."""
    mode = config["base"]["mode"]
    values = config["base"].get("config")
    if type(mode) is not int or mode not in range(6):
        raise ValueError("lighting mode must be 0..5")
    def byte(value, maximum=100):
        if type(value) is not int or not 0 <= value <= maximum:
            raise ValueError(f"lighting value must be 0..{maximum}")
        return value
    payload = bytearray([mode])
    if mode == 1:
        payload.extend(byte(values["color"][key], 255) for key in ("r", "g", "b"))
        payload.append(byte(values["brightness"]))
    elif mode in (2, 3):
        colors = values["colors"]
        if not 1 <= len(colors) <= 8:
            raise ValueError("lighting requires 1..8 colors")
        payload.extend((byte(values["brightness"]), byte(values["speed"]), len(colors)))
        for color in colors:
            payload.extend(byte(color[key], 255) for key in ("r", "g", "b"))
    elif mode in (4, 5):
        payload.extend((byte(values["brightness"]), byte(values["speed"])))
    vibration = config.get("vibration", False)
    if type(vibration) is not bool:
        raise ValueError("lighting vibration must be boolean")
    payload.append(int(vibration))
    header = b"LGHT" + struct.pack("<HI", 2, len(payload))
    return wrap_blob(header + struct.pack("<H", sum(header) & 0xffff)
                     + payload + struct.pack("<H", sum(payload) & 0xffff))


def inspect_block(ram_id, data, versions):
    if ram_id == 1:
        return global_config(data, versions[0])
    if ram_id == 5:
        return mapping_header(data)
    if ram_id == 4:
        return lighting_config(data)
    return {"layout": 2, "decoded_scope": "grips only",
            "grips": {side: {"mode": mode, "params_hex": params.hex()}
                      for side, (_, mode, params) in
                      zip(("left", "right"), wire.grip_restore(data))}}
