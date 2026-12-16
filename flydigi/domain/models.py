# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Product vocabulary and model capabilities independent of the transport."""
from __future__ import annotations

UID_LEN = 13

# Editions share firmware rules. Keep the reported DeviceType for identity and backups.
APEX5_SKUS = {
    128: "Apex 5",
    129: "Apex 5 EVA",
    133: "Apex 5 Wuchang",
    134: "Apex 5 Castorice",
    135: "Apex 5 Skirk · Void Star",
    136: "Apex 5 Dragon Ball Z",
}
APEX6_PRO_SKUS = {
    150: "Apex 6 Pro",
    152: "Apex 6 Pro Phantom Blade Zero",
    153: "Apex 6 Pro Zenless Zone Zero",
}
APEX6_SKUS = {149: "Apex 6", **APEX6_PRO_SKUS}
SKU_NAMES = {**APEX5_SKUS, **APEX6_SKUS}

# Firmware replay verified a shared transfer index and safe interleaved
# UID and bank reads on these builds. See docs/protocol/profiles.md.
LEGACY_SHARED_PACKET_BUILDS = frozenset(
    {(sku, "7.0.4.5") for sku in APEX5_SKUS} | {(130, "7.1.5.4")}
)

# DeviceType -> DeviceCode, from `FlydigiControllerUtil.GetDeviceCodeById`. One
# entry per SKU rather than per model, which is why a single code owns several
# numbers -- 128 and 129 are the Apex 5 base model and the Eva edition, and
# SDL's own Flydigi driver recognises exactly that pair.
#
# `GetDeviceCodeById` maps neither `K5LZ = 136` nor `F5_DBZ = 144`, and never
# returns `fp1` or `fp2` for anything; those reach the dispatch only through
# `RecognizeDeviceCodeFromProductName`, which derives a code from the product
# string. The entries below marked "by name" are the enum's own names for those
# SKUs rather than something the dispatch produces, and they are here because
# this table exists so a refusal can say *what* it found.
DEVICE_TYPES = {
    24: "k1", 26: "k1", 29: "k1",
    84: "k2", 86: "k2", 87: "k2", 92: "k2", 93: "k2",
    102: "k2", 103: "k2", 104: "k2",
    **dict.fromkeys(APEX5_SKUS, "k5"),
    **dict.fromkeys(APEX6_SKUS, "k6"),
    # `f3` is the plain Vader 3 alone; the three Pro SKUs are their own code.
    28: "f3",
    80: "f3p", 81: "f3p", 88: "f3p",
    85: "f4", 91: "f4",
    130: "f5", 144: "f5", 145: "f5",
    25: "fp1", 30: "fp1", 31: "fp1",                        # by name
    82: "fp2", 83: "fp2", 89: "fp2", 90: "fp2", 94: "fp2",  # by name
    95: "fp3",
    97: "fp3",                                              # by name
    132: "fp4", 146: "fp4", 147: "fp4", 148: "fp4",
}

# As Flydigi's own locales name them, so a refusal reads the way the box does.
# They have no strings for `fp1` or `fp2`; those two names follow the pattern
# and nothing else.
PRODUCT_NAMES = {
    "k1": "Apex 3",
    "k2": "Apex 4",          # not the Apex 2
    "k5": "Apex 5",
    "k6": "Apex 6",
    "f3": "Vader 3",
    "f3p": "Vader 3 Pro",
    "f4": "Vader 4",
    "f5": "Vader 5 Pro",
    "fp1": "Direwolf",
    "fp2": "Direwolf 2",
    "fp3": "Direwolf 3",
    "fp4": "Direwolf 4",
}

# Legacy models. Vader 5 Pro kept its DeviceType across a protocol change,
# so both discovery and the guard on a newly opened handle check firmware.
SUPPORTED = ("k5", "f5")


def firmware_error(found: dict) -> str | None:
    """Return a refusal for unsupported Vader firmware, including missing versions."""
    if found["code"] != "f5":
        return None
    firmware = found["firmware"]
    dialect = found["dialect"]
    # Command 1 yields four dotted nibbles. 7.1.4.4 and 7.1.5.4 speak
    # legacy, 7.2.2.8 speaks GPA6. The exact transition is unknown.
    if dialect == "legacy" and firmware and firmware.startswith("7.1."):
        return None
    version = firmware or "unknown"
    label = " (GPA6)" if dialect == "gpa6" else ""
    return (f"Vader 5 Pro firmware {version}{label} cannot use the legacy driver. "
            "Configuration requires 7.1.x.x firmware.")


# What each model can do, keyed by DeviceCode. **Driving a pad and being able
# to ask it for a particular thing are different questions**, and conflating
# them is a trap with a specific shape: `registry.drivable_pads` filters on
# model and firmware, and the daemon fans the tier-1 vibration bind out to every
# pad it returns. Add a model to SUPPORTED that has no adaptive triggers and
# the daemon starts sending it command 82 at every game launch -- a command
# Flydigi's own software never sends to that pad. So the capability is asked
# for by name rather than inferred from "we support it".
#
# Only entries for models in SUPPORTED are load-bearing today. The Vader 5 line
# is here because the *shape* is what stops the trap, and because these facts
# are known: the whole Vader family are XInput pads with extra buttons, a gyro
# and adjustable sticks, and none of them has ever had adaptive triggers. What
# they have instead is a vibration motor in each trigger, which is the block at
# blob offset 154 that `MappingConfig.trigger_motor` already reads and writes.
#
#   adaptive_triggers -- force triggers: the six live effects, 81 and 82, and
#                        the stored block. `IsSupportForceTrigger`.
#   trigger_motors    -- a motor per trigger, blob offset 154.
#                        `IsSupportTriggerVibration`.
#   screen            -- the 160x80 panel and its upload.
#   factory_profile   -- the odd one out: not hardware, but whether this project
#                        holds that model's factory profile bytes. Restoring a
#                        single slot means *writing* a factory config, since the
#                        firmware's reset resets all four and ignores the slot it
#                        is given -- so it needs the real bytes for the real
#                        model. Writing an Apex 5's to a Vader would install a
#                        key table with nothing on C and Z and call it factory,
#                        so this asks per model rather than per project.
#
#                        **Both models have one now, and they are not equally
#                        good.** The Apex 5's was read off the pad here; the
#                        Vader 5's was translated from the file Space Station
#                        ships, which makes it what their own restore *writes*
#                        rather than what a factory Vader holds. That is a real
#                        difference and it is stated in `factory_config.py`
#                        rather than smoothed over -- but it is also the same
#                        bytes Space Station would send, which is the standard a
#                        restore has to meet and not a lower one.
# Travel at offset 123 is independent of the actuator. Space Station
# writes that window on non-adaptive models and Apex 5 responds to it too.
CAPABILITIES = {
    "k5": {"trigger_travel": True, "adaptive_triggers": True, "trigger_motors": False, "screen": True,
           "factory_profile": True},
    "f5": {"trigger_travel": True, "adaptive_triggers": False, "trigger_motors": True, "screen": False,
           "factory_profile": True},
}


def can(code: str, capability: str) -> bool:
    """Whether this model has `capability`. Unknown models can nothing.

    Deliberately not "unknown means probably yes": a model nobody has listed is
    a model nobody has checked, and the failure this exists to prevent is
    sending a command to a pad that has no such hardware.
    """
    return bool(CAPABILITIES.get(code, {}).get(capability))


def code_for(device_type: int) -> str | None:
    """Flydigi's `DeviceCode` for a `DeviceType`, or None if it is not in the table.

    None is not an error on its own -- Flydigi ship SKUs faster than this table
    is updated, and a number missing from it is an unknown model rather than a
    broken read.
    """
    return DEVICE_TYPES.get(int(device_type))


# Only these CD2 variants (standard and special editions) pass the heartbeat gate.
DOCK_TYPES = {
    0: "Controller Charging Dock 2 Pro",
    1: "Controller Charging Dock 2 Pro EVA .ver",
    2: "Honkai: Star Rail Castorice Controller Charging Dock",
    3: "Genshin Impact Skirk - Void Star Game Controller Charging Dock",
    4: "Elysia Elite Gaming Controller Charging Dock",
}
