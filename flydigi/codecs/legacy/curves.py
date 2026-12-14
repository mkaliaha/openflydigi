# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Legacy stick and trigger response curves over an owned profile buffer."""
from .layout import (
    CURVE_ENTRY, JOYSTICK_EXTRA_ENTRY, OFF_JOYSTICK_CURVE, OFF_JOYSTICK_EXTRA,
    OFF_TRIGGER_CURVE, side_index,
)
from .framing import ProtocolError
from ...domain.controls import BANK_POINTS, CURVE_CUSTOM, CURVE_DEFAULT, STICK_PRESETS


# JoystickCircularityType.
SHAPE_RECTANGLE, SHAPE_CIRCULAR = 0, 1


# A stick's `center` byte is forced to exactly this when the stick is mapped to
# something that is not a stick -- keyboard, mouse or d-pad. So 127 there is a
# sentinel meaning "not a joystick", not a dead zone of 127, and a UI that draws
# it as a number is drawing a lie. Space Station's own renderer guards the same
# way, treating anything over 100 as zero.
CENTER_NOT_A_STICK = 127

# `center` and `edge` each carry two opposite controls in one byte, and the sign
# picks which. They position the curve's start and end nodes, and the sign says
# which axis the node slides along:
#
#   center > 0  start node moves along x   input below it produces nothing
#                                          -- a dead zone
#   center < 0  start node moves up y      the smallest input already produces
#                                          `-center` -- Space Station calls this
#                                          "Offset", and it exists to cancel a
#                                          *game's* dead zone rather than add one
#   edge   > 0  end node pulls in along x  full output before full travel
#   edge   < 0  end node drops along y     full travel only reaches 100+edge,
#                                          i.e. an output ceiling
#
# So there is no such thing as a negative dead zone; the field simply is not a
# dead-zone field. Both halves are wanted. We write only the positive one,
# because the SDK's reader folds a byte over 127 to `127 - byte` while every one
# of its writers emits a plain two's-complement cast -- so the two disagree, and
# -20 written as 236 reads back as -109. Positive values encode identically
# under both readings; the rest is refused rather than guessed at.
BIPOLAR_MAX = 100


def stick_nodes(center=0, edge=0, point1=(63, 63), point2=(127, 127)):
    """The four-node polyline a stick curve really is, in percent.

    `center` and `edge` position the two ends, and the sign picks which axis the
    node slides along -- see BIPOLAR_MAX. `point1` and `point2` are the interior
    breakpoints, stored on the blob's 0..127 scale and used here as percent.

    Straight segments, not a Bezier: Space Station's editor draws three `<line>`
    elements and samples them with a plain lerp.

    The interior points' x is remapped into whatever span the two ends leave,
    which is what Flydigi's `CalculatePoint` does:
    `center + (100 - center) * x / 100`. Without it the nodes stop being ordered
    as soon as the dead zone passes the first breakpoint -- a dead zone of 60
    puts the start node at x=60 while point1 sits at x=49.6, the segment between
    them runs backwards, and the lerp inverts: the curve comes out at *full*
    output exactly where it should be silent. With no dead zone the remap is the
    identity, so this changes nothing for the common case.
    """
    start = (center, 0) if center > 0 else (0, -center)
    end = (100 - edge, 100) if edge > 0 else (100, 100 + edge)
    scale = 100.0 / 127.0
    span = end[0] - start[0]

    if span <= 0:
        # Nothing left for the curve to happen across, so the breakpoints have
        # nowhere to be: what remains is a step from silent to full. Keeping
        # them would leave their y values stranded on a vertical segment and
        # answer for the whole travel.
        return [start, end]

    def interior(point):
        return (start[0] + span * (point[0] * scale) / 100.0, point[1] * scale)

    return [start, interior(point1), interior(point2), end]


def _along(nodes, x):
    """Where the polyline is at `x`, extrapolating past either end."""
    for index in range(len(nodes) - 1):
        (x0, y0), (x1, y1) = nodes[index], nodes[index + 1]
        # The last segment catches everything to its right, and the first
        # catches everything to its left, so a curve whose start node has been
        # pushed inward still has a value at x=0.
        if x <= x1 or index == len(nodes) - 2:
            if x0 == x1:
                # A vertical segment is a step, so which side of it x falls on
                # is the whole answer. Returning y1 unconditionally made a dead
                # zone of 100 report full output across the entire travel.
                return y0 if x < x0 else y1
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return nodes[-1][1]


def stick_bank(center=0, edge=0, point1=(63, 63), point2=(127, 127)):
    """Compile a stick curve into the nine points the pad actually plays.

    **This is the whole reason a stick UI cannot just write the fields it edits.**
    The pad has no curve evaluator: it plays the nine-point bank at offset 790
    and ignores the polyline at 109 entirely, which is confirmed on hardware --
    flattening the bank silences the stick, while flattening the polyline changes
    nothing at all. So `center`, `edge` and the two points are the *source form*,
    and this is the compiler that turns them into something the firmware acts on.
    Writing them without this is a slider that moves and does nothing.

    Nine samples at evenly spaced travel, biased by 50: the stored byte is
    `output_percent + 50`, so 50 is no output and 150 is full.

    Truncation, not rounding, and that is checked against the hardware rather
    than assumed: an untouched Apex 5 holds `50 62 75 87 100 112 125 137 150`,
    which this reproduces exactly. Space Station's own JavaScript rounds, and
    would write `50 63 75 88 ...` for the same curve -- so their app and the
    factory firmware disagree by a unit on four of the nine points. Matching the
    pad is what keeps "reset to default" from showing up as a change.
    """
    nodes = stick_nodes(center, edge, point1, point2)
    bank = []
    for index in range(BANK_POINTS):
        value = _along(nodes, 100.0 * index / (BANK_POINTS - 1))
        bank.append(int(max(-50, min(100, value))) + 50)
    return bank


# -- travel and sensitivity curves ------------------------------------
#
# Sticks and triggers share one 7-byte struct -- `type, zero, p1.x, p1.y,
# p2.x, p2.y, end` -- but not one scale. A stick's curve runs to 127 and a
# trigger's to 255, confirmed on hardware: the factory blob holds
# `0 0 63 63 127 127 127` per stick and `0 0 0 0 255 255 255` per trigger.
# Both are the identity line on their own scale, so a pad out of the box has
# no curve at all. A single "0-100%" control mapped to bytes would cover
# half the range on one of them.


def _curve(blob, base):
    return {
        "type": blob[base],
        "zero": blob[base + 1],
        "point1": (blob[base + 2], blob[base + 3]),
        "point2": (blob[base + 4], blob[base + 5]),
        "end": blob[base + 6],
    }


def trigger_curve(blob, side):
    """(type, zero, point1, point2, end) -- where the trigger's travel maps."""
    return _curve(blob, OFF_TRIGGER_CURVE + side_index(side) * CURVE_ENTRY)


def set_trigger_curve(blob, side, zero=None, end=None, mirror_points=True):
    """Move the trigger's travel window.

    `zero` is where the trigger starts registering and `end` where it reads
    full -- Space Station calls the pair "Stroke Setting" and offers them as
    one range slider.

    The two control points are mirrored onto the window by default, because
    that is the only combination Flydigi's own software produces:
    `ControllerRepository` sets `Point1 = (Start, Start)` and
    `Point2 = (End, End)` from the same two numbers, and the factory blob
    agrees -- `0 0 0 0 255 255 255` is exactly zero, (zero, zero),
    (end, end), end. Writing zero and end alone, which this used to do,
    leaves the points where they were and produces a blob no vendor tool
    would ever emit, with breakpoints stranded outside the window they are
    supposed to bound. `mirror_points=False` is for a caller deliberately
    shaping the curve rather than moving its ends.

    The pad reads the pair as a window, so they are sorted rather than left
    inverted. They are allowed to be equal: Space Station's range slider
    passes neither `pushable` nor `allowCross`, so dragging one handle onto
    the other is reachable and nothing downstream rejects it.
    """
    base = OFF_TRIGGER_CURVE + side_index(side) * CURVE_ENTRY
    if zero is not None:
        blob[base + 1] = max(0, min(255, int(zero)))
    if end is not None:
        blob[base + 6] = max(0, min(255, int(end)))
    if blob[base + 1] > blob[base + 6]:
        blob[base + 1], blob[base + 6] = (
            blob[base + 6], blob[base + 1])
    if mirror_points:
        low, high = blob[base + 1], blob[base + 6]
        blob[base + 2] = blob[base + 3] = low
        blob[base + 4] = blob[base + 5] = high

# -- joystick curves ---------------------------------------------------
#
# Two blocks describe one stick. The core block at 109 is the four-node
# polyline Space Station draws -- start, two breakpoints, end -- and the
# extra block at 790 is the same curve resampled to nine evenly spaced
# points, which is what a v3.1 pad actually plays. Flydigi writes both from
# one source and never reconciles them, so this reads both and says when
# they disagree rather than picking a winner.


def joystick_curve(blob, side):
    """The core curve block for one stick.

    `center` is reported raw. Above 100 it is not a number at all: the
    firmware stores exactly 127 there when the stick is mapped to keyboard,
    mouse or d-pad, so `is_stick` says whether the rest means anything.

    `end` is read-only -- see `set_joystick_curve`.
    """
    base = OFF_JOYSTICK_CURVE + side_index(side) * CURVE_ENTRY
    curve = _curve(blob, base)
    curve["center"] = curve.pop("zero")
    curve["is_stick"] = curve["center"] <= BIPOLAR_MAX
    return curve


def joystick_shape(blob, side):
    """The 9-point bank, circularity and edge for one stick.

    Returns None on a protocol older than 3.1, where the block does not
    exist. `bank` values are biased by 50, so 50 is no output and 150 is
    full; a straight line is evenly spaced between them. 0xFF means that
    point was never written -- unlike the core block, whose 7 bytes are
    always emitted in full, this one is pre-filled with 0xFF and only as
    many points as the host had are overwritten.
    """
    base = OFF_JOYSTICK_EXTRA + side_index(side) * JOYSTICK_EXTRA_ENTRY
    if len(blob) < base + JOYSTICK_EXTRA_ENTRY:
        return None
    return {
        "type": blob[base],
        "bank": list(blob[base + 1 : base + 1 + BANK_POINTS]),
        "circular": blob[base + 10] == SHAPE_CIRCULAR,
        "edge": blob[base + 11],
    }


def set_joystick_curve(blob, side, curve_type=None, center=None,
                       point1=None, point2=None):
    """Edit the core curve. `end` is deliberately not settable.

    Nothing in Flydigi's application ever assigns the core `end` byte -- the
    UI's "Edge" slider writes the *extra* block's trailing byte instead, a
    different protobuf field -- and their reader corrupts it above 127 by
    folding it to `127 - value` and casting straight back. The factory value
    is 127 on both sticks. So it is carried through untouched rather than
    exposed as a control whose stock value we would have to guess.

    Setting the type writes it into both blocks. The SDK regenerates the
    extra block's copy from this one on every write, so a blob where they
    disagree is a state no vendor tool produces.
    """
    base = OFF_JOYSTICK_CURVE + side_index(side) * CURVE_ENTRY
    if curve_type is not None:
        curve_type = int(curve_type)
        if not CURVE_DEFAULT <= curve_type <= CURVE_CUSTOM:
            raise ValueError(f"no sensitivity curve type {curve_type}")
        blob[base] = curve_type
        extra = OFF_JOYSTICK_EXTRA + side_index(side) * JOYSTICK_EXTRA_ENTRY
        if len(blob) >= extra + JOYSTICK_EXTRA_ENTRY:
            blob[extra] = curve_type
    if center is not None:
        blob[base + 1] = _bipolar("center", center)
    for offset, point in ((base + 2, point1), (base + 4, point2)):
        if point is not None:
            x, y = point
            blob[offset] = max(0, min(127, int(x)))
            blob[offset + 1] = max(0, min(127, int(y)))


def set_joystick_shape(blob, side, bank=None, circular=None, edge=None):
    """Edit the 9-point bank, circularity and the outer node.

    `edge` is an outer dead zone only while it is positive -- see
    BIPOLAR_MAX for what its other half means and why we refuse it.
    """
    base = OFF_JOYSTICK_EXTRA + side_index(side) * JOYSTICK_EXTRA_ENTRY
    if len(blob) < base + JOYSTICK_EXTRA_ENTRY:
        raise ProtocolError(
            "this profile has no joystick extra block -- protocol 3.1 only")
    if bank is not None:
        bank = list(bank)
        # Exactly nine. Flydigi's writer loops over however many points it
        # was given with no bound, so a tenth lands on `isRound`, an
        # eleventh on `edge`, and a thirteenth starts overwriting the other
        # stick. Refusing is cheaper than reproducing that.
        if len(bank) != BANK_POINTS:
            raise ValueError(
                f"the bank is exactly {BANK_POINTS} points, got {len(bank)}")
        blob[base + 1 : base + 1 + BANK_POINTS] = bytes(
            max(0, min(150, int(v))) for v in bank)
    if circular is not None:
        blob[base + 10] = SHAPE_CIRCULAR if circular else SHAPE_RECTANGLE
    if edge is not None:
        blob[base + 11] = _bipolar("edge", edge)


def stick(blob, side):
    """Everything about one stick, both blocks, as one dict."""
    curve = joystick_curve(blob, side)
    shape = joystick_shape(blob, side) or {}
    return {
        "type": curve["type"],
        "center": curve["center"],
        "is_stick": curve["is_stick"],
        "point1": curve["point1"],
        "point2": curve["point2"],
        "end": curve["end"],
        "bank": shape.get("bank", []),
        "circular": shape.get("circular", False),
        "edge": shape.get("edge", 0),
    }


def set_stick(blob, side, curve_type=None, center=None, edge=None,
              point1=None, point2=None, circular=None):
    """Edit a stick and recompile the bank from the result.

    The one entry point a UI should use. Both blocks are written: the bank
    because it is the only part of the curve the pad plays, and the polyline
    because it is the source form -- Space Station reads it back to redraw
    its own editor, and a profile carrying a bank with no matching polyline
    would open there showing a curve nobody drew.

    Editing any node moves the type to Custom, which is what Space Station
    does: a curve that no longer matches a preset must not go on claiming to
    be one. Pass `curve_type` to pick a preset instead, and its points are
    applied for you.
    """
    if curve_type is not None:
        curve_type = int(curve_type)
        if curve_type not in STICK_PRESETS:
            raise ValueError(f"no sensitivity curve preset {curve_type}")
        if curve_type != CURVE_CUSTOM:
            # Selecting a preset is selecting its whole shape, ends included
            # -- which is why Space Station zeroes both when you pick one.
            point1, point2 = STICK_PRESETS[curve_type]
            center = 0 if center is None else center
            edge = 0 if edge is None else edge

    # The two dead zones eat the same travel, so they cannot add up to more
    # than there is -- Space Station cross-clamps them the same way. Without
    # it, 60 and 60 leave the curve no span at all to rise across, and what
    # the pad gets is a step instead of a curve. Whichever is being set now
    # gives way, so moving one slider never silently moves the other.
    current = stick(blob, side)
    if center is not None:
        held = current["edge"] if current["edge"] <= BIPOLAR_MAX else 0
        center = min(int(center), BIPOLAR_MAX - held)
    if edge is not None:
        held = current["center"] if current["is_stick"] else 0
        edge = min(int(edge), BIPOLAR_MAX - held)

    set_joystick_curve(blob, side, curve_type=curve_type, center=center,
                            point1=point1, point2=point2)
    if edge is not None or circular is not None:
        set_joystick_shape(blob, side, circular=circular, edge=edge)
    if curve_type is None and (center is not None or edge is not None
                               or point1 is not None or point2 is not None):
        set_joystick_curve(blob, side, curve_type=CURVE_CUSTOM)

    current = stick(blob, side)
    set_joystick_shape(blob, side, bank=stick_bank(
        center=current["center"] if current["is_stick"] else 0,
        edge=current["edge"] if current["edge"] <= BIPOLAR_MAX else 0,
        point1=current["point1"], point2=current["point2"]))


def _bipolar(what, value):
    """Range-check one of the two signed-looking fields. See BIPOLAR_MAX."""
    value = int(value)
    if not 0 <= value <= BIPOLAR_MAX:
        raise ValueError(
            f"{what} must be 0..{BIPOLAR_MAX}; the negative half is refused "
            "because Flydigi's own reader and writer disagree about how to "
            "encode it, so a negative value does not survive their round trip")
    return value
