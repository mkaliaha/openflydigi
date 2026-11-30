# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Apex 5 game trigger commands translated by xHaptics Engine 5.0.1.4.

The native TriggerUpdate normalizer (RVA 229890) accepts legacy modes 2/3.
The controller backend (1fd0e0) sends the four transformed bytes to GPA6
runtime mode 4. Other legacy modes clear the addressed trigger (1fd1d0).
"""


def native_mode(mode, params):
    """Return the GPA6 runtime mode and parameters for an Apex 5 relay effect.

    The legacy relay supplies at least four parameter bytes for enabled modes.
    A short enabled command is malformed in the vendor normalizer.
    """
    if mode not in (2, 3):
        return 0, b""
    if len(params) < 4:
        raise ValueError("legacy trigger modes 2 and 3 require four parameter bytes")
    # The native reader validates the optional fifth byte but ignores its value.
    p0, p1, p2, p3 = bytes(params[:5])[:4]
    if mode == 2:
        return 4, bytes((0, p2, p3, p0))
    width = max(1, p1)
    return 4, bytes((1, p2, width, width))
