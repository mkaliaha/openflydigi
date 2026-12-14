# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Evidence required from the archived test process. No emulator dependency."""

from .images import DIGESTS


LEGACY_CASE = "Vader 5 Pro 7.1.5.4 legacy"
APEX5_CASE = "Apex 5 7.0.4.5 legacy profiles, inline macros and adaptive triggers"
RECEIVER_CASE = "Vader 5 Pro 7.2.2.8 simulated 2401"
APEX_CASE = "Apex 6 and Pro 9.0.8.6 simulated boards"
PROFILE_CASE = "Paired GPA6 command handlers, deferred slot storage and motor records"
NATIVE_CASE = "GPA6 dispatcher, mapping, playback, persistence and recovery"
PARITY_CASE = "GPA6 mock replies, active RAM and deferred storage against both pinned images"
REQUIRED = (LEGACY_CASE, APEX5_CASE, RECEIVER_CASE, APEX_CASE, PROFILE_CASE, NATIVE_CASE, PARITY_CASE)


def validate(record):
    if (not isinstance(record, dict) or record.get("schema") != 1
            or record.get("physical_hardware") is not False
            or record.get("images") != DIGESTS or record.get("passed") != list(REQUIRED)
            or not all(isinstance(record.get(key), str) and record[key].strip()
                       for key in ("python", "unicorn"))):
        raise ValueError("Incomplete or incompatible firmware acceptance record")
