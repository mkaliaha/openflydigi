# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Lossless XMUL curve field encoding and display samples."""
from ...domain import controls
from .wire import ProtocolError


def integer(value, maximum, name):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(f"{name} must be an integer in 0..{maximum}")
    return value


def point(value, maximum=255):
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        raise ValueError("a curve point requires two coordinates")
    return tuple(integer(v, maximum, "curve coordinate") for v in value)


def kind(control, side):
    if control not in ("stick", "trigger") or side not in controls.SIDES:
        raise ValueError("response control must be stick/trigger and side left/right")
    return (1 if control == "stick" else 3) + controls.SIDES.index(side)


def decode_curve(raw):
    if raw[4] > 2:
        raise ProtocolError("unsupported response midpoint count")
    return {"start": tuple(raw[:2]), "end": tuple(raw[2:4]),
            "points": [tuple(raw[i:i + 2]) for i in range(5, 5 + raw[4] * 2, 2)]}


def patch_curve(raw, *, start=None, end=None, points=None):
    result = bytearray(raw)
    if start is not None:
        result[:2] = point(start)
    if end is not None:
        result[2:4] = point(end)
    if points is not None:
        if not isinstance(points, (tuple, list)):
            raise ValueError("curve midpoints must be a sequence of coordinate pairs")
        points = list(points)
        if len(points) > 2:
            raise ValueError("a response curve supports at most two midpoints")
        result[4] = len(points)
        for index, midpoint in enumerate(points):
            result[5 + index * 2:7 + index * 2] = point(midpoint)
        # Unused slots and reserved bytes belong to the original profile.
    curve = decode_curve(result)
    nodes = [curve["start"], *curve["points"], curve["end"]]
    if any(a[0] > b[0] for a, b in zip(nodes, nodes[1:])):
        raise ValueError("response points must be ordered within the input window")
    return result


def preview_bank(curve):
    """Nine interpolated display samples in the legacy UI's 50..150 scale.

    XMUL stores the points themselves, never this bank. This is a preview of
    their polyline, not a measurement of the firmware's response.
    """
    nodes = [curve["start"], *curve["points"], curve["end"]]
    if any(a[0] > b[0] for a, b in zip(nodes, nodes[1:])):
        return []
    values = []
    for index in range(controls.BANK_POINTS):
        x = 255 * index / (controls.BANK_POINTS - 1)
        y = nodes[0][1]
        for (x0, y0), (x1, y1) in zip(nodes, nodes[1:]):
            if x < x0:
                break
            if x >= x1:
                y = y1
            else:
                y = y0 + (y1 - y0) * (x - x0) / (x1 - x0)
                break
        values.append(50 + int(y * 100 / 255))
    return values
