# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Keyboard names and focused Qt key capture for GPA6 output editors."""
from __future__ import annotations

from typing import NamedTuple

from PySide6.QtCore import Qt

# USB HID Keyboard/Keypad page (0x07). Use physical positions so a
# non-US layout or Shift doesn't change the usage sent by the controller.
# Qt on Wayland and X11 supplies XKB keycodes (evdev + 8). Synthetic
# events may have no native scan code, so keep a Qt key fallback too.
Key = Qt.Key
_KEYS: dict[int, tuple[str, int | None, int | None]] = {
    # usage: (US key name, XKB keycode, Qt key)
    0: ("No key", None, None),
    40: ("Enter", 36, Key.Key_Return),
    41: ("Escape", 9, Key.Key_Escape),
    42: ("Backspace", 22, Key.Key_Backspace),
    43: ("Tab", 23, Key.Key_Tab),
    44: ("Space", 65, Key.Key_Space),
    45: ("Minus (-)", 20, Key.Key_Minus),
    46: ("Equals (=)", 21, Key.Key_Equal),
    47: ("Left bracket ([)", 34, Key.Key_BracketLeft),
    48: ("Right bracket (])", 35, Key.Key_BracketRight),
    49: ("Backslash (\\)", 51, Key.Key_Backslash),
    50: ("Non-US #", None, None),
    51: ("Semicolon (;)", 47, Key.Key_Semicolon),
    52: ("Apostrophe (')", 48, Key.Key_Apostrophe),
    53: ("Grave (`)", 49, Key.Key_QuoteLeft),
    54: ("Comma (,)", 59, Key.Key_Comma),
    55: ("Period (.)", 60, Key.Key_Period),
    56: ("Slash (/)", 61, Key.Key_Slash),
    57: ("Caps Lock", 66, Key.Key_CapsLock),
    70: ("Print Screen", 107, Key.Key_Print),
    71: ("Scroll Lock", 78, Key.Key_ScrollLock),
    72: ("Pause", 127, Key.Key_Pause),
    73: ("Insert", 118, Key.Key_Insert),
    74: ("Home", 110, Key.Key_Home),
    75: ("Page Up", 112, Key.Key_PageUp),
    76: ("Delete", 119, Key.Key_Delete),
    77: ("End", 115, Key.Key_End),
    78: ("Page Down", 117, Key.Key_PageDown),
    79: ("Right arrow", 114, Key.Key_Right),
    80: ("Left arrow", 113, Key.Key_Left),
    81: ("Down arrow", 116, Key.Key_Down),
    82: ("Up arrow", 111, Key.Key_Up),
    83: ("Num Lock", 77, Key.Key_NumLock),
    84: ("Numpad /", 106, Key.Key_Slash),
    85: ("Numpad *", 63, Key.Key_Asterisk),
    86: ("Numpad -", 82, Key.Key_Minus),
    87: ("Numpad +", 86, Key.Key_Plus),
    88: ("Numpad Enter", 104, Key.Key_Enter),
    99: ("Numpad .", 91, Key.Key_Period),
    100: ("Non-US \\", 94, None),
    101: ("Menu", 135, Key.Key_Menu),
    103: ("Numpad =", 125, Key.Key_Equal),
}
for start, row in ((24, "QWERTYUIOP"), (38, "ASDFGHJKL"), (52, "ZXCVBNM")):
    for scan, letter in enumerate(row, start):
        _KEYS[4 + ord(letter) - ord("A")] = (letter, scan, ord(letter))
for index, digit in enumerate("1234567890"):
    _KEYS[30 + index] = (digit, 10 + index, ord(digit))
for index, scan in enumerate((87, 88, 89, 83, 84, 85, 79, 80, 81, 90)):
    digit = "1234567890"[index]
    _KEYS[89 + index] = ("Numpad " + digit, scan, ord(digit))
for index, scan in enumerate((*range(67, 77), 95, 96, *range(191, 203))):
    usage = 58 + index if index < 12 else 104 + index - 12
    _KEYS[usage] = (f"F{index + 1}", scan, Key.Key_F1 + index)

NAMES = {usage: data[0] for usage, data in sorted(_KEYS.items())}
_SCANS = {scan: usage for usage, (_, scan, _) in _KEYS.items() if scan is not None}
_QT_KEYS = {(key, 84 <= usage <= 99 or usage == 103): usage
            for usage, (_, _, key) in _KEYS.items() if key is not None}
_QT_KEYS[Key.Key_Backtab, False] = 43
_QT_KEYS[Key.Key_Enter, False] = 88
_QT_KEYS[Key.Key_Return, True] = 88


class Modifier(NamedTuple):
    name: str
    mask: int
    scan: int
    fallback: tuple[int, ...] = ()


# Without a scan code, Qt's generic modifier keys cannot distinguish sides.
MODIFIERS = (
    Modifier("Left Ctrl",   0x01, 37, (Key.Key_Control,)),
    Modifier("Left Shift",  0x02, 50, (Key.Key_Shift,)),
    Modifier("Left Alt",    0x04, 64, (Key.Key_Alt,)),
    Modifier("Left Meta",   0x08, 133, (Key.Key_Meta, Key.Key_Super_L)),
    Modifier("Right Ctrl",  0x10, 105),
    Modifier("Right Shift", 0x20, 62),
    Modifier("Right Alt",   0x40, 108, (Key.Key_AltGr,)),
    Modifier("Right Meta",  0x80, 134, (Key.Key_Super_R,)),
)
_MODIFIER_SCANS = {m.scan: m.mask for m in MODIFIERS}
_MODIFIER_KEYS = {key: m.mask for m in MODIFIERS for key in m.fallback}


def key_name(usage: int) -> str:
    return NAMES.get(usage, f"Usage {usage}")


def combination(usage: int, mask: int) -> str:
    parts = [m.name for m in MODIFIERS if mask & m.mask]
    if usage or not parts:
        parts.append(key_name(usage))
    return " + ".join(parts)


def capture_key(key: int, scan: int, keypad: bool) -> dict[str, int]:
    """Translate a single press or release. An empty result is unsupported."""
    # A remapped key's Qt identity can differ from its physical position.
    # Never combine the two or infer presses from the current modifier flags.
    if scan:
        modifier = _MODIFIER_SCANS.get(scan)
        usage = _SCANS.get(scan)
    else:
        modifier = _MODIFIER_KEYS.get(key)
        usage = _QT_KEYS.get((key, keypad))
    if modifier:
        return dict(usage=0, mask=modifier)
    if usage == 41:  # Escape remains assignable in the picker.
        return dict(cancel=True)
    if usage is None:
        return {}
    return dict(usage=usage, mask=0)
