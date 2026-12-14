# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Predicted button, macro and analog zone playback on measured XMUL loaders."""
from dataclasses import dataclass, field, replace

from ...domain import controls
from . import layout
from . import macros as macro_codec
from .actions import BUTTONS, decode_activators, decode_target, encode_target
from .layout import DIRECTIONS
from .issues import Handling, Issue, freeze
from .rules import APEX_PRO_9086, TriggerSamples
from .wire import ProtocolError


PULSE_MS = 19
_PULSES = ("pulse_press", "pulse_release", "timing_single")
CONSUMER_IDS = (*range(13), *range(100, 113))


@dataclass(frozen=True)
class _Problem:
    """One local prediction. Only the stable cause and values identify it."""
    code: str
    message: str = field(compare=False)
    parameters: tuple = ()
    position: tuple[int, ...] = ()

    def at(self, label, index):
        return replace(self, message=f"{label} {index}. {self.message}", position=(index - 1,))

    def issue(self, where, values, label):
        return Issue(self.code, where + self.position, values + self.parameters, Handling.REVIEW,
                     f"{label}. {self.message}")


def _repeated_activators(activators, previous):
    """Vader 7.2.2.8 and Pro 9.0.8.6 misplay repeated toggles and timed actions.

    Check one source in one layer. Keep existing bindings readable and let
    the editor remove one duplicate at a time. Check target limits separately.
    """
    for kind, label in (("toggle", "Toggle"), ("timing_single", "Single press"),
                        ("timing_long", "Long press"), ("timing_double", "Double press")):
        current = [action for action in activators or () if action["type"] == kind]
        # Surviving duplicates must be an ordered subsequence. The first
        # target is significant, so replacing or swapping it is a new hazard.
        old = (action for action in previous or () if action["type"] == kind)
        if len(current) > 1 and not all(action in old for action in current):
            reason = ("Repeated toggles can leave an output held." if kind == "toggle"
                      else "Only the first output plays.")
            yield _Problem("repeated_activator",
                           f"Use only one {label} action per button in this layer. {reason}", (kind,))


def _target_problem(target):
    """Silent outputs in the two measured engines. Keep the wire codec lossless."""
    if isinstance(target, str):
        return None
    if target["type"] == "btn_consumer" and target["consumer_id"] not in CONSUMER_IDS:
        return _Problem("silent_consumer", f"Consumer key ID {target['consumer_id']} produces no output. "
                        "Choose an ID from 0–12 or 100–112.")
    if target["type"] == "btn_keyboard" and not target["key_id"] and not target.get("modifier"):
        return _Problem("silent_keyboard", "Keyboard usage 0 without a modifier produces no output. "
                        "Choose a key or set a modifier.")
    return None


def target_playback_warning(target):
    problem = _target_problem(target)
    return problem.message if problem else ""


def _button_problems(activators, layer, previous=()):
    """Compare complete actions once each, so imported problems can be repaired separately."""
    yield from _repeated_activators(activators, previous)
    old = list(previous or ())
    for index, action in enumerate(activators or (), 1):
        if action in old:
            old.remove(action)
            continue
        when, target = action["type"], action["target"]
        if isinstance(target, str):
            continue
        problem = _target_problem(target)
        if target["type"] == "turbo_gamepad" and when in _PULSES:
            problem = _Problem("turbo_latched", "Turbo can keep running after release. Use While held, "
                               "Long press, Double press or Toggle.")
        if target["type"] in ("layer_hold", "layer_toggle") and (layer or not target["layer_id"]):
            problem = _Problem("shift_direction", "Shift actions only work from Base to another layer.")
        elif target["type"] == "layer_toggle" and when == "pulse_release":
            problem = _Problem("shift_reentered", "Toggle Shift re-enters Shift after release on every press. "
                               "Use While held with Toggle Shift to alternate layers.")
        if problem:
            yield problem.at("Action", index)


def button_edit_error(activators, *, previous, layer=0):
    problem = next(_button_problems(activators, layer, previous), None)
    return problem.message if problem else ""


def _pulse_problem(macro):
    """A pulse stops hold and immediate-loop macros even if the source stays down."""
    steps = macro["steps"]
    if not steps or macro["type"] not in ("press_loop_immediate", "press_hold"):
        return None
    if steps[0]["delay"] >= PULSE_MS:
        code, effect = "pulse_before_start", "ends before the first step can play"
    # Hold can include explicit releases. A complete tap inside the pulse
    # plays at its full length, unless another output is still held.
    elif (sum(step["delay"] for step in steps) > PULSE_MS
          or (macro["type"] == "press_hold" and
              sum(1 if step["event"] == controls.MACRO_PRESS else -1 for step in steps) > 0)):
        code, effect = "pulse_interrupted", "cuts the output short"
    else:
        return None
    return _Problem(code, f"The {PULSE_MS} ms pulse {effect}. Use While held or choose Once on press "
                    "to finish the sequence.", (macro["macro_id"], PULSE_MS))


def macro_binding_warnings(config, macro, *, layer, rules=APEX_PRO_9086):
    """Show affected bindings while editing the definition, even before a commit."""
    if not rules.measured:
        return []
    warning = _pulse_problem(macro)
    entries = layout.parse(config.blob).layer(layer).entries
    names = {value: key.upper() for key, value in BUTTONS.items()}
    definitions = None
    bindings = []
    for source, _, _, raw in entries:
        actions = decode_activators(raw)
        uses = [a for a in actions if a["target"].get("macro_id") == macro["macro_id"]]
        if not uses:
            continue
        if warning and any(a["type"] in _PULSES for a in uses):
            bindings.append(f"{names[source]}. {warning.message}")
        if len(actions) > 1:
            if definitions is None:
                definitions = {m["macro_id"]: m for m in config.macros(layer=layer)}
                definitions[macro["macro_id"]] = macro
            for issue in _chord_problems(actions, definitions, layer, rules):
                bindings.append(f"{names[source]}. {issue.message}")
    return bindings


def _key_chord_problems(targets):
    keys, consumer = set(), set()
    for target in targets:
        if target["type"] == "btn_keyboard" and target["key_id"] not in (0, 255):
            keys.add(target["key_id"])
        elif target["type"] == "btn_consumer" and target["consumer_id"] in CONSUMER_IDS:
            consumer.add(target["consumer_id"])
    if len(keys) > 3:
        yield _Problem("keyboard_chord", "The controller can emit only 3 keyboard keys at a time.")
    if len(consumer) > 1:
        yield _Problem("consumer_chord", "The controller can emit only one consumer key at a time.")


def _output_intervals(action, definitions, rules):
    """Half-open intervals for one activation and its first macro sequence."""
    when, target = action["type"], action["target"]
    start = rules.long_press_ms if when == "timing_long" else 0
    stop = PULSE_MS if when in _PULSES else float("inf")
    if target["type"] != "macro":
        yield start, stop, target
        return
    macro = definitions.get(target["macro_id"])
    if not macro:
        # Without the definition only the simultaneous starts are known.
        yield start, start + 1, target
        return
    if not macro["steps"]:
        return
    # Once and finish-current-loop continue past a pulse. A final release
    # at tick 300 still occupies a playback slot when Long press starts.
    steps = macro["steps"]
    mode = macro["type"]
    if mode == "press_once" or (mode == "press_loop_wait" and when in _PULSES):
        stop = start + sum(step["delay"] for step in steps) + 1
    yield start, stop, target
    down = {}
    tick = start
    for step in steps:
        tick += step["delay"]
        if tick >= stop:
            break
        key = step.get("target")
        if not isinstance(key, dict) or key["type"] not in ("btn_keyboard", "btn_consumer"):
            continue
        token = (key["type"], key.get("key_id", key.get("consumer_id")), key.get("modifier", 0))
        if step["event"] == controls.MACRO_PRESS:
            down[token] = (tick, key)
        elif token in down:
            yield down.pop(token)[0], tick, key
    for pressed, key in down.values():
        yield pressed, stop, key


def _release_macro_problem(actions, definitions):
    """A button can start five macros, but only four can play at once."""
    # Each source has at most five actions. For an overlap all five must
    # refer to distinct, nonempty definitions. Check the first sequence
    # only, without assuming a particular physical hold duration.
    starts = {a["target"]["macro_id"]: a["type"] for a in actions if a["target"]["type"] == "macro"}
    if len(starts) != 5 or not {"pulse_release", "timing_single"}.intersection(starts.values()):
        return None
    deadlines = []
    for macro_id, when in starts.items():
        macro = definitions.get(macro_id)
        if not macro or not macro["steps"]:
            return None
        if when in ("pulse_release", "timing_single"):
            continue
        if when not in ("simple", "pulse_press"):
            return None
        if macro["type"] in ("press_once", "press_loop_wait"):
            # The final step still occupies a playback slot at this tick.
            deadlines.append(sum(step["delay"] for step in macro["steps"]))
        elif when == "pulse_press" and macro["type"] in ("press_loop_immediate", "press_hold"):
            deadlines.append(PULSE_MS - 1)
        else:
            return None  # Hold and immediate loops stop before the release action.
    last_tick = min(deadlines, default=0)
    if last_tick <= 0:
        return None
    return _Problem("macro_release_overlap", f"Releasing after {last_tick} ms or less can skip a release action. "
                    "Only 4 macros can play at the same time.", (last_tick,))


def _shift_chord_problem(actions):
    """Entering Shift immediately interrupts other Base actions on that button."""
    shifts, outputs = set(), []
    for action in actions:
        target = action["target"]
        if target["type"] in ("layer_hold", "layer_toggle"):
            if target["layer_id"] and action["type"] in ("simple", "pulse_press", "toggle"):
                shifts.add(target["type"])
        elif target.get("id") != "none":
            outputs.append(action["type"])
    if not shifts or not outputs:
        return None
    if "layer_toggle" in shifts and "toggle" in outputs:
        return _Problem("toggle_interference", "Toggle Shift can leave another Toggle on this button "
                        "active after two presses. Use separate buttons.")
    return _Problem("shift_interference", "Switching to Shift immediately can skip or cut short other "
                    "actions on this button. For tap and hold, pair Single press with Long press → Hold Shift.")


def _chord_problems(activators, definitions, layer, rules):
    """Check one source at output starts. Releases at the same tick take effect first."""
    if not activators or len(activators) < 2:
        return []
    actions = [dict(a, target=dict(type="btn_gamepad", id=a["target"])) if isinstance(a["target"], str) else a
               for a in activators]
    # Double and Long are alternatives. A latched output can overlap
    # both the initial press and the separate release phase.
    warnings = []
    if not layer and (warning := _shift_chord_problem(actions)):
        warnings.append(warning)
    for phase in (("simple", "pulse_press", "timing_double", "toggle"),
                  ("simple", "pulse_press", "timing_long", "toggle"),
                  ("pulse_release", "timing_single", "toggle")):
        intervals = [interval for a in actions if a["type"] in phase
                     for interval in _output_intervals(a, definitions, rules)]
        for tick in sorted({start for start, _, _ in intervals}):
            active = [t for start, stop, t in intervals if start <= tick < stop]
            warnings.extend(_key_chord_problems(active))
            for kind, field, limit, label in (("turbo_gamepad", "button_id", 2, "Turbo buttons"),
                                              ("macro", "macro_id", 4, "macros")):
                if len({t[field] for t in active if t["type"] == kind}) > limit:
                    warnings.append(_Problem("output_limit", f"Only {limit} {label} can play at the same time.",
                                             (kind, limit)))
    if warning := _release_macro_problem(actions, definitions):
        warnings.append(warning)
    return list(dict.fromkeys(warnings))


def _gesture_problem(when, target):
    if target["type"] == "layer_hold" and target["layer_id"]:
        if when in ("toggle", "pulse_press"):
            return _Problem("hold_follows_press", "Hold Shift follows the physical hold. "
                            "Use While held with Toggle Shift to alternate layers.")
        if when in ("pulse_release", "timing_single"):
            return _Problem("hold_alternates", "Hold Shift alternates layers after release. "
                            "Use While held for a temporary change.")
    if target["type"] == "layer_toggle" and target["layer_id"]:
        if when == "toggle":
            return _Problem("toggle_skips", "Toggle with Toggle Shift can skip a press. "
                            "Use While held with Toggle Shift to alternate layers on every press.")
        if when == "timing_single":
            return _Problem("single_reenters", "Single press can re-enter Shift after release on every tap. "
                            "Use While held with Toggle Shift to alternate layers on every press.")
        if when in ("timing_long", "timing_double"):
            gesture = "Long press" if when == "timing_long" else "Double press"
            return _Problem("gesture_reenters", f"Repeating {gesture} can re-enter the same Shift layer. "
                            "Tap once briefly to return to Base or use While held with Toggle Shift "
                            "to alternate layers on every press.", (when,))
    return None


def _binding_problems(activators, definitions, layer, rules):
    yield from _button_problems(activators, layer)
    for action in activators or ():
        target = action["target"]
        if isinstance(target, str):
            continue
        when = action["type"]
        if not layer and (problem := _gesture_problem(when, target)):
            yield problem
        if when in _PULSES and target["type"] == "macro":
            macro = definitions.get(target["macro_id"])
            if macro and (problem := _pulse_problem(macro)):
                yield replace(problem, message=f"Macro {macro['macro_id']}. {problem.message}")
    yield from _chord_problems(activators, definitions, layer, rules)


def button_issues(activators, *, layer, source, macros, rules):
    """Include just the referenced definitions in the review of this binding."""
    if not rules.measured:
        return
    definitions = {m["macro_id"]: m for m in macros}
    problems = dict.fromkeys(_binding_problems(activators, definitions, layer, rules))
    if not problems:
        return
    referenced = {action["target"]["macro_id"] for action in activators
                  if isinstance(action["target"], dict) and action["target"]["type"] == "macro"}
    dependencies = tuple((key, _timeline(definitions[key])) for key in sorted(referenced) if key in definitions)
    values = (freeze(activators), dependencies)
    for problem in problems:
        yield problem.issue(("binding", layer, source), values, f"Layer {layer} {source.upper()}")


def button_playback_warnings(activators, *, layer=0, macros=(), rules=APEX_PRO_9086):
    """Include advisory limits for a single source, without banning working chords."""
    if not rules.measured:
        return []
    definitions = {m["macro_id"]: m for m in macros}
    return [p.message for p in dict.fromkeys(_binding_problems(activators, definitions, layer, rules))]


def _macro_problems(steps, mode):
    """Inspect an existing timeline or a draft, including a new recording."""
    warnings, down, released = [], {}, {}
    repeated = False
    when = 0
    for index, step in enumerate(steps, 1):
        when += step["delay"]
        try:
            raw = encode_target(macro_codec.step_target(step))
        except ValueError:
            continue  # Opaque steps have their own validation and remain readable.
        target = decode_target(raw)
        warning = _target_problem(target)
        if warning and step["event"] == controls.MACRO_PRESS:
            warnings.append(warning.at("Step", index))
        # A trigger release carries a different value. A stick returns to
        # centre on either a Release event or a centred Press.
        kind = target["type"]
        stick = kind in macro_codec.STICKS
        trigger = kind in ("simulate_linear_left", "simulate_linear_right")
        key = kind if stick or trigger else raw
        if trigger:
            if step["event"] == controls.MACRO_PRESS and not target["linear_value"]:
                warnings.append(_Problem("zero_trigger", "A zero trigger press produces no movement at rest. "
                                         "Choose a nonzero trigger position to pull it.").at("Step", index))
            elif step["event"] == controls.MACRO_RELEASE and target["linear_value"]:
                warnings.append(_Problem("trigger_release", "Release ignores the trigger position "
                                         "and restores physical input.").at("Step", index))
        if macro_codec.nonzero_release(step["event"], target):
            warnings.append(_Problem("stick_release", macro_codec.STICK_RELEASE_WARNING).at("Step", index))
        if macro_codec.is_press(step["event"], target):
            if key in down and not stick:
                repeated = True
            if released.get(key) == when:
                warnings.append(_Problem("instant_repress", "Release and the next press occur at the same time. "
                                         "Add a delay before the next press to play two distinct taps.").at("Step", index))
            down.setdefault(key, (when, target))
        elif key in down:
            released[key] = when
            if down.pop(key)[0] == when:
                warnings.append(_Problem("instant_release", "Press and release occur at the same time. "
                                         "Add a delay before release so the tap can play.").at("Step", index))
        # Firmware emits the state after all events at this timestamp.
        if index == len(steps) or steps[index]["delay"]:
            warnings.extend(_key_chord_problems(t for _, t in down.values()))
    if len(steps) == macro_codec.LIMITS.steps and mode in macro_codec.MODES:
        if mode == "press_hold" and repeated:
            warnings.append(_Problem("hold_combined", "Hold combines repeated presses into one hold. "
                                     "Add releases between taps."))
        elif mode != "press_hold" and down:
            warnings.append(_Problem("truncated_recording", "The recording ends without all releases. "
                                     "Presses at the final timestamp can be skipped. "
                                     "Shorten the sequence to make room for releases."))
    return dict.fromkeys(warnings)


def _timeline(macro):
    """A user-provided name is presentation metadata, independent of playback."""
    return macro["type"], macro["interval"], freeze(macro["steps"])


def macro_issues(macro, *, layer):
    problems = _macro_problems(macro["steps"], macro["type"])
    if problems:
        key = macro["macro_id"]
        values = _timeline(macro)
        for problem in problems:
            yield problem.issue(("macro", layer, key), values, f"Layer {layer} macro {key}")


def macro_playback_warnings(steps, *, mode=None):
    return [problem.message for problem in _macro_problems(steps, mode)]


def _collapsed_window(curve):
    # Both measured engines bypass the entire response in this case.
    # Equal points within a wider window still produce a step.
    return curve and curve["start"][0] == curve["end"][0]


def trigger_zone_limits(curve, *, rules):
    """Return rising start bounds and the highest safe stop below rest."""
    if not curve or _collapsed_window(curve):
        return 6, 250, -1
    # At equal x coordinates the last node wins, including at rest.
    # Before a nonzero first x, Vader holds the first output. Pro
    # releases at a physical zero even with a raised response.
    nodes = [curve["start"], *curve["points"], curve["end"]]
    rest = next((y for x, y in reversed(nodes) if x == 0), nodes[0][1]) if rules.samples is TriggerSamples.SCALED else 0
    # Release needs strictly more than 20 native units beyond the edge.
    # A rest coordinate of 255 expands to 1023, just past 250 * 4 + 20.
    return rest + 6, max(y for _, y in nodes) - 5, 250 if rest == 255 else rest - 6


def _trigger_samples(curve, rules):
    """Sample a noncollapsed response from physical rest to full travel."""
    # Both engines compare 10-bit values. The Vader's 8-bit samples and
    # both images' curve nodes expand 255 to full travel, not 1020.
    def native(value):
        return 1023 if value == 255 else value * 4

    nodes = [(native(x), native(y)) for x, y in (curve["start"], *curve["points"], curve["end"])]
    index = 0
    scaled = rules.samples is TriggerSamples.SCALED
    for sample in range(256 if scaled else 1024):
        pos = native(sample) if scaled else sample
        # The Pro tests the dead zone before selecting a segment, even
        # when several points share the first input coordinate.
        if not scaled and pos <= nodes[0][0]:
            yield 0
            continue
        while index + 1 < len(nodes) and pos >= nodes[index + 1][0]:
            index += 1
        x, y = nodes[index]
        if pos > x and index + 1 < len(nodes):
            end, out = nodes[index + 1]
            # Firmware stores a signed 16.16 slope truncated towards zero
            # before applying the input distance (Vader 0x0802d6ac).
            slope = (abs(out - y) << 16) // (end - x)
            y += ((pos - x) * (slope if out >= y else -slope)) >> 16
        yield y


def _trigger_pull_warning(samples, low, high):
    """Advise on two complete sweeps with this zone alone, never block an edit."""
    # The firmware keeps one filtered position per trigger. An inactive
    # trigger skips outputs below 24 (Vader 0x0802d066, Pro 0x0802990a).
    # In particular, resting at zero need not rearm the rising edge.
    position = 0
    active = False
    for pull in range(2):
        hit = False
        for direction in (range(1, len(samples)), range(len(samples) - 2, -1, -1)):
            for i in direction:
                y = samples[i]
                if not active and (i == 0 or y < 24):
                    continue
                # Hysteresis follows movement outside a 20-unit band
                # (Vader 0x0802d104, Pro 0x080299a8).
                if y > position + 20:
                    position = y - 20
                elif y < position - 20:
                    position = y + 20
                active = low <= position <= high
                if active:
                    if pull:
                        return None
                    hit = True
        if not hit:
            if pull:
                return _Problem("cannot_rearm", "This zone may stop triggering after a full pull. "
                        "Widen the zone or reduce the jump in the curve.")
            return _Problem("gradual_squeeze", "A gradual squeeze and release may skip this zone even when a quick pull works. "
                    "Widen the zone or reduce the jump in the curve.")


def _trigger_zone_warning(curve, zone, *, rules, advice, descending=False):
    """Separate possible entry from repeatable playback on a full pull."""
    low, high = zone["start"] * 4, zone["stop"] * 4
    margin = 5 * 4
    crossed = reverse_entry = False
    samples = _trigger_samples(curve, rules)
    if advice:
        samples = list(samples)
    for i, y in enumerate(samples):
        if not i:
            continue
        rising = low + margin <= y <= high + margin
        falling = y > margin and low - margin <= y <= high - margin
        if descending:
            direct, reverse, beyond = falling, rising, margin < y < low - margin
        else:
            direct, reverse, beyond = rising, falling, y > high + margin
        crossed = crossed or beyond
        reverse_entry = reverse_entry or reverse
        if direct or (crossed and reverse_entry):
            return _trigger_pull_warning(samples, low, high) if advice else None
    if descending:
        # A first pull after loading may enter from zero, but subsequent
        # pulls start above the zone and need a repeatable entry.
        return _Problem("descending_skip", "This zone cannot activate reliably. The trigger curve skips its range. "
                "Widen the zone or reduce the jump in the curve.")
    return _Problem("skipped_interval", "This zone never activates. The trigger curve skips its range. "
            "Widen the zone or reduce the jump in the curve.")


def _zone_problem(control, zone, angle_mode=None, *, curve=None, rules=APEX_PRO_9086, advice=True):
    """These zones load successfully but misplay on Vader 7.2.2.8 and Pro 9.0.8.6."""
    if _collapsed_window(curve):
        curve = None
    if zone["start"] > 250:
        return _Problem("start_too_high", "This zone never activates. Set the zone start to 250 or less.")
    if control == "stick" and zone["dir"] in DIRECTIONS[4:] and angle_mode != "8way":
        return _Problem("diagonal_mode", "Diagonal zones require 8 directions (8way). Change the direction mode first.")
    if control == "trigger":
        minimum, maximum, stop = trigger_zone_limits(curve, rules=rules)
        if zone["stop"] <= stop:
            return _trigger_zone_warning(curve, zone, rules=rules, advice=advice, descending=True)
        if zone["start"] < 6:
            return _Problem("start_too_low", "The output can stay held after release. Set the trigger zone start to 6–250.")
        if not curve:
            return None
        if minimum > maximum and stop <= 6:
            return _Problem("empty_range", "The trigger curve leaves no room to press and release this output. "
                    "Lower the output at rest or raise the peak before setting the range.")
        if zone["start"] < minimum:
            suggestion = (f"raise the zone start to {minimum} or higher" if minimum <= maximum
                          else f"end the zone at {stop} or less for a descending response")
            return _Problem("rest_too_high", "The output can stay held after release. Lower the trigger response at rest "
                    f"to {zone['start'] - 6} or less, or {suggestion}.", (minimum,) if minimum <= maximum else (stop,))
        if zone["start"] > maximum:
            return _Problem("peak_too_low", "This zone never activates. Raise the trigger curve output to at least "
                    f"{zone['start'] + 5} or lower the zone start to {maximum} or less.", (maximum,))
        return _trigger_zone_warning(curve, zone, rules=rules, advice=advice)
    if control == "stick" and curve and advice and zone["dir"] in DIRECTIONS[:4]:
        nodes = [curve["start"], *curve["points"], curve["end"]]
        peak = max(y for _, y in nodes)
        if zone["start"] and peak < min(255, zone["start"] + 6):
            # Oblique travel may still activate a cardinal zone.
            return _Problem("angle_only", "This curve may only reach the zone at an angle. Raise the output or lower the zone start.")
    return None


def zone_playback_warning(control, zone, angle_mode=None, *, curve=None, rules=APEX_PRO_9086, advice=True):
    problem = _zone_problem(control, zone, angle_mode, curve=curve, rules=rules, advice=advice)
    return problem.message if problem else ""


def _zone_issues(config, *, rules, advice):
    for layer in config.layer_ids():
        for side in controls.SIDES:
            stick = config.stick_zones(side, layer=layer)
            for control, zones in (("trigger", config.trigger_zones(side, layer=layer)),
                                   ("stick", stick["zones"] if stick else [])):
                if not zones:
                    continue
                try:
                    curve = config.response_curve(control, side)
                except ProtocolError:
                    curve = None  # An opaque curve must not prevent diagnostics or zone removal.
                for index, zone in enumerate(zones):
                    warning = _zone_problem(control, zone, stick["angle_mode"] if control == "stick" else None,
                                                    curve=curve, rules=rules, advice=advice)
                    label = f"Layer {layer} {side} {control}"
                    if "dir" in zone:
                        label += f" {zone['dir']}"
                    label += f" {zone['start']}–{zone['stop']}. "
                    where = ("zone", layer, side, control, index)
                    if warning:
                        yield Issue(warning.code, where, (freeze(zone), *warning.parameters),
                                    Handling.REPAIR, label + warning.message)
                    if problem := _target_problem(zone["target"]):
                        # A silent target may be kept during a separate range repair.
                        yield Issue(problem.code, where, (freeze(zone["target"]),),
                                    Handling.REPAIR, label + problem.message)


def zone_issues(config, *, previous=None, rules=APEX_PRO_9086):
    """Match each old problem once, using typed values independent of display text."""
    if not rules.measured:
        return
    old = []
    if previous is not None:
        old = [issue.repair_identity for issue in _zone_issues(previous, rules=rules, advice=False)]
    for issue in _zone_issues(config, rules=rules, advice=previous is None):
        if issue.repair_identity in old:
            old.remove(issue.repair_identity)
        else:
            yield issue


def zone_playback_warnings(config, *, previous=None, rules=APEX_PRO_9086):
    return [issue.message for issue in zone_issues(config, previous=previous, rules=rules)]
