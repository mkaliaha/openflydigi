# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Shared field constraints for the two adaptive-trigger rule formats."""
from __future__ import annotations

import operator
from threading import TIMEOUT_MAX

MAX_CONFIG = 4 << 20
COMPARISONS = {"=": operator.eq, "!=": operator.ne, "<": operator.lt,
               ">": operator.gt, "<=": operator.le, ">=": operator.ge}


def valid_duration(value: object, *, milliseconds: bool = False) -> bool:
    limit = TIMEOUT_MAX * 1000 if milliseconds else TIMEOUT_MAX
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= limit


def validate_effect(spec: object, params_key: str) -> None:
    if not isinstance(spec, dict):
        raise ValueError("expected a trigger effect")
    params = spec.get(params_key, [])
    if (not isinstance(params, list)
            or any(type(v) is not int or not 0 <= v <= 255 for v in (spec.get("mode", 0), *params))):
        raise ValueError("expected a trigger mode and parameters in byte range")
