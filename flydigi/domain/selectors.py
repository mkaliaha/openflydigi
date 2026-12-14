# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Pure matching for registry entries, picker rows and persistent selections."""
from __future__ import annotations

from .models import UID_LEN

# How a stored selector says which sort of name it is. A bare selector is
# matched against all of them; these exist so a config file can be unambiguous,
# and so `path:` can be written down while still reading as the guess it is.
PREFIXES = ("uid", "mac", "name", "path")


def is_hex(text: str) -> bool:
    return bool(text) and all(c in "0123456789abcdefABCDEF" for c in text)


def key(entry: dict) -> str:
    """The most stable name this device has, in `kind:value` form.

    What goes in a config file. A `path:` key is deliberately still produced
    for a device that answered nothing -- it is a worse name and it is the only
    one there is, and a caller that stores it gets the behaviour it would have
    had anyway rather than nothing at all.
    """
    if entry.get("uid"):
        return f"uid:{entry['uid']}"
    if entry.get("mac"):
        return f"mac:{entry['mac']}"
    return f"path:{entry['path']}"


def _normalise_mac(text: str) -> str:
    return text.replace(":", "").replace("-", "").lower()


def matches(entry: dict, selector: str | None) -> bool:
    """Whether `selector` names this device.

    A selector may be typed (`uid:`, `mac:`, `name:`, `path:`) or bare. Bare is
    tried against every name, because a person copying a uid out of a listing
    should not also have to say which column it came from -- and the four
    spaces do not collide: a node path starts with a slash, a mac has colons or
    is eight hex digits, a uid is twenty-six, and a nickname is neither.

    A uid or mac may be given as a **prefix**, since nobody types twenty-six hex
    digits. A nickname must match in full, case-insensitively: prefix-matching
    names would make "Desk" ambiguous the moment a "Desk 2" appeared, which is
    exactly when a second pad shows up.
    """
    if selector is None:
        return True
    selector = selector.strip()
    if not selector:
        return False
    kind, separator, value = selector.partition(":")
    if separator and kind in PREFIXES:
        if not value.strip():
            return False
        selector, typed = value.strip(), kind
    else:
        typed = None

    if typed in (None, "path") and entry["path"] == selector:
        return True
    if typed == "path":
        return False

    uid = (entry.get("uid") or "").lower()
    # A full legacy UID cannot select a native UUID with the same prefix.
    if typed in (None, "uid") and len(selector) in (2 * UID_LEN, 32) and is_hex(selector):
        return uid == selector.lower()
    if typed in (None, "uid") and uid and uid.startswith(selector.lower()):
        return True
    if typed == "uid":
        return False

    mac = _normalise_mac(entry.get("mac") or "")
    wanted = _normalise_mac(selector)
    if typed in (None, "mac") and mac and wanted and mac.startswith(wanted):
        return True
    if typed == "mac":
        return False

    nickname = (entry.get("nickname") or "").lower()
    return bool(nickname) and nickname == selector.lower()
