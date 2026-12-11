# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Directed stock-effect replay schedules in addition to the curated matrix."""

from collections import defaultdict
import struct

MENU_CUES = {
    "rough": dict(surface=(.7, .2, 0, 0)),
    "curb": dict(strip=(1, 0, 1, 0)),
    "slip": dict(combined=(0, 0, 2.5, 2.5)),
    "puddle": dict(puddle=(.35, 0, .2, 0)),
    "lock": dict(brake=205, slip=(2,) * 4, rotation=(0, 46, 0, 46)),
}
GUARD_CASES = {
    f"shift-guard-{side}-{edge}": (side, delta)
    for side in ("left", "right", "both")
    for edge, delta in (("before", -1), ("exact", 0), ("after", 1))
}
SPLIT_SHIFT = ("cached", "stream", "menu-tick", "no-menu")

CASES = (
    "lock-stalled-before-first-shift-tick", "lock-with-first-shift-tick",
    "quiet-bed-shift", "quiet-bed-control", "handbrake-204-17",
    "rpm-half-to-even-low", "rpm-half-to-even-high", "water-and-expiry-boundaries",
    "clock-wrap-and-zero", "rpm-clamps", *GUARD_CASES,
    "dash-lengths", "dash-finite-fields", "dash-range-edges",
    "abs-slot-speed-before", "abs-slot-speed-exact", "abs-slot-speed-after", "abs-slot-speed-constant",
    "abs-slot-ordinary-acceleration",
    "quiet-menu-slip", "quiet-drive-slip", "quiet-menu-no-slip", "quiet-rpm-guard",
    *("split-shift-" + style for style in SPLIT_SHIFT),
    *("menu-cue-" + cue for cue in MENU_CUES),
    *("race-cue-" + cue for cue in MENU_CUES),
)


def schedule(name, api):
    """Yield (motor time in ns, [(receipt time in ns, Horizon datagram)])."""
    base = 1_000_000_000
    ms = 1_000_000
    receipts = defaultdict(list)
    packet_count = 0
    motor = set()

    def packet(at, fields, game_ms=None):
        nonlocal packet_count
        data = api["datagram"]("cruise", packet_count, update=fields)
        packet_count += 1
        if game_ms is not None:
            data = data[:4] + game_ms.to_bytes(4, "little") + data[8:]
        receipts[at].append((at, data))

    if name == "abs-slot-ordinary-acceleration":
        for i in range(50):
            speed = 4 + .016 * min(13, max(0, i - 12))
            packet(i * 8 * ms, dict(speed=speed, velocity=(0, 0, speed), brake=175 if i == 0 else 0,
                                    slip=(2 if i == 0 else 0,) * 4))
            motor.add(i * 8 * ms)
    elif name.startswith("abs-slot-speed-"):
        interval = {"before": 99, "exact": 100, "after": 101, "constant": 100}[name.removeprefix("abs-slot-speed-")]
        packet(0, dict(speed=4, velocity=(0, 0, 4), brake=175, slip=(2,) * 4))
        speed = 4 if name.endswith("constant") else 23
        packet(interval * ms, dict(speed=speed, velocity=(0, 0, speed)))
        motor.add(0)
        motor.update((interval + 8 * n) * ms for n in range(49))
    elif name.startswith("quiet-menu") or name in ("quiet-drive-slip", "quiet-rpm-guard"):
        quiet = dict(cylinders=4, gear=3, rpm=1200, speed=0, throttle=0, brake=0)
        for i in range(60):
            fields = dict(quiet)
            if name == "quiet-rpm-guard":
                if i >= 3:
                    fields.update(gear=4, throttle=12 if i == 3 else 0, race=int(i != 4))
            elif i == 3:
                fields.update(race=int(name == "quiet-drive-slip"), speed=4)
                if name != "quiet-menu-no-slip":
                    fields.update(combined=(3, 0, 0, 0))
            packet(i * 8 * ms, fields)
            motor.add(i * 8 * ms)
    elif name.startswith("split-shift-"):
        style = name.removeprefix("split-shift-")
        for at, gear, racing, throttle in ((-8, 3, 1, 72), (0, 4, 1, 72), (40, 4, 0, 72),
                                           (48, 4, 1, 72), (80, 5, 1, 72), (216, 5, 1, 0),
                                           (232, 5, 1, 72)):
            if style != "no-menu" or at not in (40, 48):
                packet(at * ms, dict(gear=gear, race=racing, throttle=throttle, brake=140))
        motor.update(t * ms for t in (-8, 0, *range(224, 497, 8)))
        if style == "menu-tick":
            motor.add(40 * ms)
        if style == "stream":
            for t in range(248, 497, 16):
                packet(t * ms, dict(gear=5, throttle=72, brake=140))
    elif name.startswith("dash-"):
        # Isolate bounds and finite-value checks from wheel, speed and gear history.
        template = api["datagram"]("cruise", 0, update=dict(race=0))
        def altered(offset, bits):
            return template[:offset] + struct.pack("<I", bits) + template[offset + 4:]
        if name == "dash-lengths":
            frames = [(template + bytes(8))[:size] for size in range(329)]
        elif name == "dash-finite-fields":
            # Include orientation, speed and the unused float fields between
            # speed and power. These take different paths from checked fields.
            offsets = [*range(8, 116, 4), *range(132, 212, 4), *range(236, 284, 4)]
            frames = [altered(offset, bits) for offset in offsets
                      for bits in (0x7f800000, 0xff800000, 0x7fc00000)]
        else:
            frames = []
            for offset, threshold in ((8, 0), (8, 50000), (256, 2000 / 3.6)):
                bits, = struct.unpack("<I", struct.pack("<f", threshold))
                neighbors = (0x80000001, 0, 1) if bits == 0 else (bits - 1, bits, bits + 1)
                frames.extend(altered(offset, value) for value in neighbors)
        for i, frame in enumerate(frames):
            now = base + i * 8 * ms
            yield now, [(now, frame)]
        return
    elif name in GUARD_CASES:
        side, delta = GUARD_CASES[name]
        pedals = dict(throttle=175 if side != "left" else 0, brake=175 if side != "right" else 0)
        for t in range(-80, 48, 8):
            packet(t * ms, dict(pedals, gear=3 if t < 0 else 4))
            motor.add(t * ms)
        # One delayed completion. Count only the samples actually rendered.
        for t in range(218, 371, 8):
            if t >= 242:
                packet(t * ms + delta, dict(pedals, gear=4))
            motor.add(t * ms + delta)
    elif name == "clock-wrap-and-zero":
        stamps = (0xfffffffe, 0xffffffff, 1, 1, 0x80000001, 0x80000000,
                  0, 4, 3, 5)
        motor.add(-ms)
        for i, stamp in enumerate(stamps):
            packet(i * 8 * ms, {}, game_ms=stamp)
            motor.add(i * 8 * ms)
    elif name == "rpm-clamps":
        for i, fields in enumerate((dict(maxrpm=0, rpm=0), dict(rpm=-1),
                                    dict(rpm=8000), dict(rpm=8001), dict(maxrpm=50000, rpm=47000))):
            packet(i * 8 * ms, fields)
            motor.add(i * 8 * ms)
    elif name.startswith("lock-"):
        brake = dict(api["BRAKE"], throttle=0)
        for t in range(-160, 0, 8):
            packet(t * ms, dict(brake, gear=3))
            motor.add(t * ms)
        packet(0, dict(brake, gear=4))
        packet(100 * ms, dict(gear=4, brake=0, throttle=0))
        if name == "lock-with-first-shift-tick":
            motor.add(0)
        motor.add(220 * ms)
        for t in range(228, 573, 8):
            packet(t * ms, dict(gear=4, brake=0, throttle=0))
            motor.add(t * ms)
    elif name.startswith("quiet-bed"):
        for i in range(110):
            fields = dict(cylinders=4, gear=3 if i < 30 else 4)
            if i < 65:
                fields.update(rpm=1200, speed=0, throttle=12 if name == "quiet-bed-shift" and i == 30 else 0)
            packet(i * 8 * ms, fields)
            motor.add(i * 8 * ms)
    elif "-cue-" in name:
        mode, cue = name.split("-cue-")
        for i in range(52):
            fields = dict(MENU_CUES[cue], race=int(mode == "race")) if i == 2 else {}
            packet(i * 8 * ms, fields)
            motor.add(i * 8 * ms)
    elif name.startswith("rpm-half-to-even-"):
        packet(0, dict(maxrpm=8000, rpm=1879.49402 if name.endswith("low") else 2143.33789))
        motor.add(0)
    elif name == "handbrake-204-17":
        for i, (throttle, handbrake) in enumerate(((203, 17), (204, 16), (204, 17))):
            fields = dict(rpm=1200, maxrpm=8000, speed=.1, velocity=(0, 0, .1),
                          throttle=throttle, handbrake=handbrake)
            packet(i * 8 * ms, fields)
            motor.add(i * 8 * ms)
    elif name == "water-and-expiry-boundaries":
        wet = dict(puddle=(0, 0, -.01, 0))
        for t, fields in ((0, {}), (8, wet), (105, {}), (930, {})):
            packet(t * ms, fields)
            motor.add(t * ms)
        for t in (88, 355, 605):
            motor.update((t * ms - 1, t * ms, t * ms + 1))
        motor.update((96 * ms, 363 * ms))
    else:
        raise ValueError(f"unknown directed case {name}")

    pending = []
    for t in sorted(set(receipts) | motor):
        pending.extend((base + arrival, data) for arrival, data in receipts[t])
        if t in motor:
            yield base + t, pending
            pending = []


def captured_schedule(frames):
    index = 0
    now = frames[0][0]
    while index < len(frames):
        start = index
        while index < len(frames) and frames[index][0] <= now:
            index += 1
        yield now, frames[start:index]
        now += 8_000_000


def observe(ref, name, api, timeline):
    tag = ref.blob(ref.string("test"))
    ticks = []
    labels = [set() for _ in range(6)]
    for now, packets in timeline:
        tick = dict(time=now, packets=[])
        for arrival, raw in packets:
            frame = ref.parse(raw)
            accepted = bool(frame and ref.call(0x1fc560, ref.obj, frame, arrival, tag) & 255)
            tick["packets"].append(dict(time=arrival, packet=api["encoded"](raw), accepted=accepted))
        reports, _ = ref.reports(now)
        tick["reports"] = [api["encoded"](r) for r in reports]
        for values, offset in zip(labels, (0xd58 + 0x148, 0xd58 + 0x700, 0x16c8, 0x1708, 0xa98 + 40, 0xb30 + 40)):
            value = api["text_at"](ref, offset)
            if value:
                values.add(value)
        ticks.append(tick)
    return dict(name=name, labels=[sorted(s) for s in labels], ticks=ticks)
