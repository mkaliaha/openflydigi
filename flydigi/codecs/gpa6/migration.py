# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Upgrade compatible older layouts and reverse unused changes in local drafts."""
import struct

from ...domain import controls
from . import gyro, layout, targets
from .blocks import can_retain_mapping, mapping_header, require_mapping_features, supports_mapping_features
from .inspection import activation_issues
from .rules import APEX
from .profile import MappingConfig
from .wire import ProtocolError


def _writable_layout(blob, protocol_version, *, build=APEX):
    header = mapping_header(blob, protocol_version=protocol_version, build=build)
    if supports_mapping_features(protocol_version) and header["version"] != "1.10":
        return upgrade_to_110(blob)
    return bytes(blob)


def requires_slot_review(protocol_version):
    """Save can also persist a mapping alongside a lighting-only change."""
    return supports_mapping_features(protocol_version) or targets.has_restrictions(APEX.loader)


def mapping_for_write(blob, protocol_version, *, retain_for=None):
    """Check the final Apex mapping, including old and retained layouts.

    Only provide retain_for for the current controller's own eligible mapping.
    The layout exception preserves bytes without bypassing target restrictions.
    """
    retained = retain_for is not None and can_retain_mapping(retain_for, protocol_version, blob)
    candidate = bytes(blob) if retained else _writable_layout(blob, protocol_version)
    if requires_slot_review(protocol_version):
        warnings = [issue.message for issue in activation_issues(candidate)]
        if warnings:
            version = mapping_header(candidate)["version"]
            raise ProtocolError(f"XMUL {version} mapping refused: " + ", ".join(dict.fromkeys(warnings)))
    else:
        layout.parse(candidate)
    return candidate


def trigger_migration_conflicts(config):
    """Identify old trigger zones the vendor's 1.10 migration refuses."""
    conflicts = set()
    if mapping_header(config.blob)["version"] == "1.10":
        return conflicts
    for side in controls.SIDES:
        layers = [layer for layer in config.layer_ids() if config.trigger_zones(side, layer=layer)]
        if layers:
            curve = config.response_curve("trigger", side)
            if (curve["start"] != (0, 0) or curve["end"] != (255, 255)
                    or any(x != y for x, y in curve["points"])):
                conflicts.update((side, layer) for layer in layers)
    return conflicts


def zone_migration_conflicts(config):
    """Find old sections that need repair before the 1.10 loader can use them."""
    if mapping_header(config.blob)["version"] == "1.10":
        return set()
    conflicts = {("trigger", side, layer, "curve") for side, layer in trigger_migration_conflicts(config)}
    parsed = layout.parse(config.blob)
    data, sections, macros = parsed.data, parsed.zones, parsed.macros
    for (layer, control, side), (start, end) in sections.items():
        if not data[start]:
            continue
        header, stride = (2, 6) if control == "trigger" else (3, 7)
        try:
            layout.check_zone_targets(data[start + header:end], data[start + header - 1], stride, macros[layer])
        except ProtocolError:
            conflicts.add((control, side, layer, "zone"))
    return conflicts


def upgrade_to_110(blob):
    """Convert an older XMUL layout offline. Device writes must use mapping_for_write.

    The Vader 5 factory profile can be 1.8 on protocol 110. Keep the Apex
    version checks separate from the byte conversion used for firmware replay.
    """
    if mapping_header(blob)["version"] == "1.10":
        raise ProtocolError("expected an older XMUL mapping for conversion")
    # Flydigi requires an identity response curve on a trigger with zones.
    conflicts = trigger_migration_conflicts(MappingConfig(blob))
    if conflicts:
        side, layer = min(conflicts)
        raise ProtocolError(f"cannot migrate {side} trigger zones with a custom response curve "
                            f"on layer {layer}. Clear the zones or reset the trigger curve first.")
    parsed = layout.parse(blob)
    data, layers, extensions = parsed.data, parsed.layers, parsed.extensions
    result = bytearray(data)
    struct.pack_into("<I", result, 4, 10)
    ids = [layer[0] for layer in layers]
    if ids != list(range(len(ids))):
        # Older editors could add Shift 3 directly. Keep each binding and
        # reference at its original ID, supplying empty intervening layers.
        tail = extensions[0][1] if extensions else len(data)
        starts = [layer[1] for layer in layers] + [tail]
        records = {layer: data[a:b] for layer, a, b in zip(ids, starts, starts[1:])}
        result[24] = max(ids) + 1
        result[28:tail] = b"".join(records.get(i, bytes([i]) + bytes(11)) for i in range(result[24]))
    if not extensions:
        result.extend(b"\xff\0")
    if error := layout.legacy_extension_error(extensions):
        raise ProtocolError(error)
    if not any(kind == 32 for kind, _, _ in extensions):
        result[-2:-2] = b"\x20\x02\x00\x00"  # empty profile title and macro-name list
    return layout.pack(result)


def mapping_feature_config(blob, protocol_version, cfg_id=None, *, build=APEX):
    """Stage an edit using the connected controller's advertised mapping protocol."""
    require_mapping_features(protocol_version)
    return MappingConfig(_writable_layout(blob, protocol_version, build=build), cfg_id)


def _inactive_slots(blob):
    """Index unused slots by section and exact active bytes, even if sections move."""
    slots = {}
    parsed = layout.parse(blob)
    data, zones, extensions = parsed.data, parsed.zones, parsed.extensions
    v110 = mapping_header(data)["version"] == "1.10"
    for key, (start, stop) in zones.items():
        if key[1] == "stick" and data[start]:
            used = start + 3 + data[start + 2] * 7
            slots[key, bytes(data[start:used])] = slice(used, stop)
    for kind, start, stop in extensions:
        start += 2
        if kind == 5:
            try:
                start += gyro.offsets(data[start:stop])[0]
            except ProtocolError:
                continue  # Apex can retain an unrecognized, read-only gyro record.
        elif v110 and kind in (33, 34):
            start += 4 if kind == 33 else 2
        elif kind not in (1, 2, 3, 4) or stop - start != (12 if kind <= 2 else 11):
            continue
        used = start + 5 + data[start + 4] * 2
        # The two reserved bytes in a full curve are outside its midpoint slots.
        slots[kind, bytes(data[start:used])] = slice(used, start + 9)
    return data, slots


def restore_draft_layout(config, baseline, *, rules=APEX):
    """Recover unused slots and undo a migration when the draft returns to baseline."""
    expected = baseline.blob
    if config.blob == expected:
        return
    if mapping_header(config.blob)["version"] == "1.10" and mapping_header(expected)["version"] != "1.10":
        try:
            expected = upgrade_to_110(expected)
        except ProtocolError:
            # A repaired draft can be writable even though its baseline cannot migrate.
            return
    original, old_slots = _inactive_slots(expected)
    data, slots = _inactive_slots(config.blob)
    result = bytearray(data)
    # Low-level setters retain unused bytes. Only the draft can tell
    # which midpoints or zones were temporarily added and removed.
    for key, region in slots.items():
        if key in old_slots:
            result[region] = original[old_slots[key]]
    if result != data:
        config.blob[:] = layout.pack(result)
    if rules.requires_original_grip_layout and len(config.blob) > len(expected):
        # On Vader, Off then On can materialize a missing full-strength grip.
        explicit = MappingConfig(expected)
        for side in controls.SIDES:
            if config.vibration_curve("grip", side)["present"]:
                explicit._set_vibration_curve("grip", side, explicit=True)
        expected = explicit.blob
    if config.blob == expected:
        config.blob[:] = baseline.blob
