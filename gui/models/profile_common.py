# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Key labels and decoded-value caching shared by legacy profile editors."""

# The pad's own short names are what the protocol uses; these are what the
# shell is silkscreened with, or what a person would call the button.
#
# M5 and M6 are the shoulder pair, not paddles. Space Station labels them LM
# and RM, which is what its k5 hitbox map puts at the top edge of the shell
# either side of the triggers; "M5"/"M6" appear only in the SDK's key ids.
KEY_LABELS = {
    "a": "A", "b": "B", "x": "X", "y": "Y",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "lb": "Left bumper", "rb": "Right bumper",
    "lt": "Left trigger", "rt": "Right trigger",
    "thl": "Left stick click", "thr": "Right stick click",
    "select": "Select", "start": "Start", "home": "Home",
    "m1": "M1", "m2": "M2", "m3": "M3", "m4": "M4",
    "m5": "LM", "m6": "RM",
}


def key_label(key):
    return KEY_LABELS.get(key, key.upper())


def curve_nodes(curve):
    """Coordinates and neighbour bounds for the native response-curve editor."""
    if curve is None:
        return []
    points = [curve["start"], *curve["points"], curve["end"]]
    return [dict(label="Start" if i == 0 else "End" if i == len(points) - 1 else f"Point {i}",
                 x=x, y=y, minimum=points[i - 1][0] if i else 0,
                 maximum=points[i + 1][0] if i + 1 < len(points) else 255)
            for i, (x, y) in enumerate(points)]


def move_coordinate(curve, index, axis, value):
    points = [list(curve["start"]), *map(list, curve["points"]), list(curve["end"])]
    points[index][axis] = value
    return dict(start=points[0], end=points[-1], points=points[1:-1])


def resize_midpoints(curve, count):
    """Keep existing midpoints and evenly space new ones along the last segment."""
    points = list(curve["points"][:count])
    start, end = points[-1] if points else curve["start"], curve["end"]
    missing = count - len(points)
    points.extend(tuple(round(a + (b - a) * i / (missing + 1)) for a, b in zip(start, end))
                  for i in range(1, missing + 1))
    return points


class Decodes:
    """Decode the profile once per edit, rather than once per property read.

    The legacy editor models read fields out of the profile blob, and the
    blob is bytes -- so reading a field means decoding it. That is the right
    shape when a read is a field access. It is the wrong one here: a read from
    QML is an interpreter call wrapping real work, these models are wide, and
    each of them notifies with a single `changed` covering the lot. `MotionModel`
    has twelve properties and every one of them called `config.motion()`, so one
    `changed` -- emitted on every knob move -- cost thirteen decodes of the same
    eight bytes. `KeyMapModel.data` decoded a row before it looked at which role
    was being asked for, and a view sweeping 23 rows across 9 roles decoded the
    key table 207 times for 23 rows' worth of information.

    So each decoder memoises against `ProfileModel.generation`, which moves
    whenever the bytes might have. Reads come through `_decoded`; writers take
    the config from `ProfileModel.edited()`, and *that* is what moves the
    generation. The split is the whole safety argument: a mutator cannot forget
    to invalidate, because the call that hands it something to mutate is the
    call that invalidates.

    There is one way round `edited`, and `refresh` is it: something outside
    these models -- a test, a restore, a caller holding `config` -- can write
    into the blob directly, and `refresh` is what it calls to say so. So every
    `refresh` here drops the cache before it emits. That is not a patch over a
    hole; it is what `refresh` has always meant.

    Cached values are handed out by reference and must be treated as read-only.
    Two mutators here want to edit what they just read, and both take a copy
    first -- see `setEffectParam` and `_editable_macros`.

    Held by each model rather than inherited: PySide6 is particular about what
    may be mixed into a QObject, and a plain attribute costs nothing to be sure
    about.
    """

    def __init__(self, profile):
        self._profile = profile
        self._cache = {}

    def __call__(self, name, decode):
        generation = self._profile.generation
        cached = self._cache.get(name)
        if cached is not None and cached[0] == generation:
            return cached[1]
        value = decode()
        self._cache[name] = (generation, value)
        return value

    def clear(self):
        self._cache.clear()
