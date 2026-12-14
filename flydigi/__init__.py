# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Native Linux support for Flydigi controllers and accessories."""

from importlib import import_module

__all__ = ["device", "effects", "games"]


def __getattr__(name):
    """Preserve the original package attributes without loading HID for pure imports."""
    if name not in __all__:
        raise AttributeError(name)
    return import_module("." + name, __name__)
