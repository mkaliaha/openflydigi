# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""All Apex command leaves bind a handler and declare their effects here."""
from __future__ import annotations

import argparse
from functools import partial

from ...codecs.gpa6 import actions as gpa6_actions, gyro as gyro_codec, layout, macros as macro_codec
from ...codecs.gpa6.feedback import SCENES
from ...codecs.gpa6.lighting import MODES
from ...domain.settings import GLOBAL_VALUES
from ..common import Effect, register
from ..gpa6_profiles import register_profiles
from ..gpa6_options import device_selector, write_options
from . import bindings, controller, feedback, motion, playback, profile
from .session import Invocation, ProfileOptions


CURVE = ("curve_start", "curve_end", "point", "clear_points")
AXES = ("invert_x", "invert_y")
SOURCE_NOTE = "C and Z are stored IDs with no physical Apex buttons."


class _Command(argparse.ArgumentParser):
    """Declare every handler and effect up front, build only the requested options.

    argparse passes the remaining tokens to the chosen parser's parse_known_args.
    Let it select the command, including when a selector looks like a command.
    Direct help/usage requests should see the same options as a parsed command.
    """

    def __init__(self, *, configure=None, **kwargs):
        self._configure = configure
        super().__init__(**kwargs)

    def _ensure_options(self):
        if self._configure is not None:
            self._configure(self)
            self._configure = None

    def parse_known_args(self, args=None, namespace=None):
        self._ensure_options()
        return super().parse_known_args(args, namespace)

    def format_help(self):
        self._ensure_options()
        return super().format_help()

    def format_usage(self):
        self._ensure_options()
        return super().format_usage()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(allow_abbrev=False,
        description="Experimental Apex 6 / 6 Pro settings, profiles, snapshots and grip output.")
    device_selector(parser)
    parser.add_argument("--experimental", "--yes", action="store_true",
                        help="enable Apex 6 configuration writes or grip output")
    parser.add_argument("--reconnect", action="store_true", help="resume only the same UUID after unplug/sleep")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Command)

    def leaf(name, handler, effect, options=None, **kwargs):
        def configure(item):
            if effect in (Effect.WRITE, Effect.SAVE, Effect.SELECT) or callable(effect):
                write_options(item)
            if options is not None:
                options(item)

        item = sub.add_parser(name, allow_abbrev=False, configure=configure, **kwargs)
        register(item, handler, effect)

    leaf("info", controller.info, Effect.INSPECT, help="read identity, capabilities and format versions")
    leaf("settings", controller.settings, Effect.INSPECT, help="read global controller settings")
    leaf("profile", profile.describe, Effect.INSPECT,
         help="read active profile buttons, timings and response curves")
    register_profiles(sub, Invocation)

    tilt_options = ProfileOptions((*CURVE, *AXES, "state", "axis_x", "axis_y", "output", "activation",
                                   "clear_activation", "default_activation"))
    mouse_options = ProfileOptions((*CURVE, "state", "source", "suspend_native_output"))
    gyro_options = ProfileOptions((*CURVE, *AXES, "target", "enable", "key", "key2", "mouse_window_radius"))
    macro_options = ProfileOptions(("step", "steps_file", "copy_from", "mode", "interval",
                                    "name", "bind", "empty", "clear"))
    light_options = ProfileOptions(("mode", "color", "brightness", "speed", "vibration"))
    leaf("tilt-stick", motion.mapping, tilt_options, partial(_motion_mapping, tilt=True),
         help="map accelerometer tilt to a stick (XMUL 1.10)")
    leaf("stick-mouse", motion.mapping, mouse_options, partial(_motion_mapping, tilt=False),
         help="map a stick to mouse movement (XMUL 1.10)")
    leaf("zone-output", motion.mapping, ProfileOptions(("state",)), _zone_output,
         help="read or set native control output for a layer's zones (XMUL 1.10)")
    leaf("gyro", motion.gyro, gyro_options, _gyro,
         help="read or edit profile-wide gyro configuration", epilog=SOURCE_NOTE)
    leaf("macros", bindings.macro, Effect.INSPECT, _layer, help="list macro definitions in one layer")
    leaf("macro", bindings.macro, macro_options, _macro,
         help="read, create, edit or delete a GPA6 macro definition")
    leaf("vibration", feedback.vibration, ProfileOptions(("enabled", "level")), _vibration,
         help="read/edit GPA6 grip vibration or trigger-bound feedback")
    leaf("vibration-test", feedback.vibration_test, Effect.LIVE, _vibration_test,
         help="hold either trigger to test ordinary rumble; Ctrl-C stops")
    leaf("trigger-scene", feedback.scene, ProfileOptions(("scene", "travel", "frequency")), _scene,
         help="read/select GPA6 trigger haptic scenes")
    leaf("set-setting", controller.set_setting, Effect.WRITE, _setting, help="apply and verify one global setting")
    leaf("map", profile.remap, ProfileOptions(), _remap,
         help="replace one button's activators with a simple button mapping", epilog=SOURCE_NOTE)
    leaf("bind", bindings.bind, ProfileOptions(("action", "clear")), _bind,
         help="read or replace one button's full activator list", epilog=SOURCE_NOTE)
    leaf("layer-add", bindings.bind, ProfileOptions(), _layer_add, help="create an empty Shift layer if absent")
    leaf("timing", profile.timing, ProfileOptions(), _timing,
         help="set profile long/double-press timing in milliseconds")
    for command in ("trigger-zones", "stick-zones"):
        leaf(command, bindings.zones, ProfileOptions(("zone", "mode", "clear")), partial(_zones, command=command),
             help="read or replace one control's action zones")
    for command in ("stick", "trigger"):
        controls = (("preset", "center", "edge", "circular", *AXES) if command == "stick"
                    else ("zero", "end"))
        leaf(command, motion.response, ProfileOptions((*CURVE, *controls)), partial(_response, command=command),
             help=f"read or edit one {command}'s response")
    leaf("light", feedback.light, light_options, _light, help="read or edit the active profile's lighting")
    leaf("snapshot", controller.snapshot, Effect.INSPECT, _snapshot,
         help="export active RAM to a new JSON file (no restore support)")
    leaf("tone", playback.tone, Effect.LIVE, _tone, help="play a quiet stereo test tone")
    leaf("play", playback.play, Effect.LIVE, _play,
         help="play 48 kHz s16 PCM WAV; stereo or four-channel DualSense capture")
    leaf("forza-play", playback.forza, Effect.LIVE, _racing,
         help="experimental Horizon Data Out haptic triggers and optional linear grips on Apex 6")
    leaf("fusion-preview", playback.fusion, Effect.LIVE, partial(_fusion, play=False),
         help="report game rumble to xhaptics-render (stdout only)")
    leaf("fusion-play", playback.fusion, Effect.LIVE, partial(_fusion, play=True),
         help="play Fusion on supported triggers and linear grips")
    return parser


def _layer(parser):
    parser.add_argument("--layer", type=int, choices=range(4), default=0)


def _motion_mapping(parser, *, tilt):
    parser.add_argument("state", nargs="?", choices=("on", "off"), help="enable or remove the mapping")
    if tilt:
        parser.add_argument("--axis-x", choices=layout.TILT_AXES)
        parser.add_argument("--axis-y", choices=layout.TILT_AXES)
        parser.add_argument("--output", choices=layout.TILT_OUTPUTS)
        parser.add_argument("--invert-x", choices=("on", "off"))
        parser.add_argument("--invert-y", choices=("on", "off"))
        keys = parser.add_mutually_exclusive_group()
        keys.add_argument("--activation", nargs=2, action="append", metavar=("MODE", "BUTTON"),
                          help="replace activation buttons, e.g. --activation hold lt (up to two). "
                               "C and Z are stored IDs with no physical Apex buttons")
        keys.add_argument("--clear-activation", action="store_true", help="store an empty activation list")
        keys.add_argument("--default-activation", action="store_true", help="use firmware activation defaults")
    else:
        parser.add_argument("--source", choices=layout.MOUSE_SOURCES)
        parser.add_argument("--suspend-native-output", choices=("on", "off"))
    parser.add_argument("--curve-start", type=int, nargs=2, metavar=("X", "Y"))
    parser.add_argument("--curve-end", type=int, nargs=2, metavar=("X", "Y"))
    points = parser.add_mutually_exclusive_group()
    points.add_argument("--point", type=int, nargs=2, action="append", metavar=("X", "Y"))
    points.add_argument("--clear-points", action="store_true")
    parser.add_argument("--save", action="store_true")


def _zone_output(output):
    output.add_argument("control", choices=("stick", "trigger"))
    output.add_argument("side", choices=("left", "right"))
    output.add_argument("state", nargs="?", choices=("default", "keep", "suppress"))
    _layer(output)
    output.add_argument("--save", action="store_true")


def _gyro(gyro):
    gyro.add_argument("target", nargs="?", choices=("off", "left", "right", "mouse"),
                      help="target changes select the web's default curve for that target")
    gyro.add_argument("--enable", choices=("hold", "click", "toggle"), help="click/toggle toggles activation")
    gyro.add_argument("--key", choices=tuple(gyro_codec.KEYS), help="primary activation button")
    gyro.add_argument("--key2", choices=(*gyro_codec.KEYS, "none"),
                      help="secondary activation button; none removes it")
    for flag in ("invert-x", "invert-y"):
        gyro.add_argument("--" + flag, choices=("on", "off"))
    gyro.add_argument("--mouse-window-radius", type=int, help="mouse deadzone, raw 0..255 scale")
    gyro.add_argument("--curve-start", type=int, nargs=2, metavar=("X", "Y"),
                      help="absolute input/output start, 0..255")
    gyro.add_argument("--curve-end", type=int, nargs=2, metavar=("X", "Y"), help="absolute input/output end, 0..255")
    gyro_points = gyro.add_mutually_exclusive_group()
    gyro_points.add_argument("--point", type=int, nargs=2, action="append", metavar=("X", "Y"),
                             help="replace up to two midpoints, 0..255")
    gyro_points.add_argument("--clear-points", action="store_true")
    gyro.add_argument("--save", action="store_true", help="also explicitly save; edits may already persist")


def _macro(macro):
    macro.add_argument("id", type=int, choices=range(256), metavar="ID")
    _layer(macro)
    body = macro.add_mutually_exclusive_group()
    body.add_argument("--step", nargs=3, action="append", metavar=("DELAY_MS", "EVENT", "TARGET"),
                      help="replace steps; repeat up to 32 times; EVENT is press/release, TARGET is a button or GPA6 JSON")
    body.add_argument("--steps-file",
                      help="JSON list of delay/event/key-or-target steps, using the existing recorder format")
    body.add_argument("--empty", action="store_true", help="create an empty macro or clear its steps")
    body.add_argument("--copy-from", type=int, choices=range(256), metavar="ID",
                      help="copy a definition in this layer to a new ID")
    body.add_argument("--clear", action="store_true",
                      help="delete the macro and its same-layer button/zone bindings")
    macro.add_argument("--mode", choices=macro_codec.MODES)
    macro.add_argument("--interval", type=int, help="repeat interval in milliseconds, 0..10000")
    macro.add_argument("--name", help="v1.9 macro name; an empty string clears it")
    macro.add_argument("--bind", choices=tuple(gpa6_actions.BUTTONS),
                       help="replace this button's activators with the macro binding. " + SOURCE_NOTE)
    macro.add_argument("--save", action="store_true", help="also explicitly save; edits may already persist")


def _vibration(vibration):
    vibration.add_argument("target", choices=("grips", "left", "right"), nargs="?")
    vibration.add_argument("--enabled", choices=("on", "off"))
    vibration.add_argument("--level", type=int, choices=range(1, 6))
    vibration.add_argument("--save", action="store_true", help="also explicitly save; edits may already persist")


def _vibration_test(vibration_test):
    vibration_test.add_argument("--duration", type=float, default=60,
                                help="maximum test time in seconds (default 60)")


def _scene(scene):
    scene.add_argument("side", choices=("left", "right", "both"), nargs="?", default="both")
    scene.add_argument("--scene", choices=("normal", *SCENES),
                       help="normal resets selected base trigger curves/zones when leaving haptics, like web Pro mode")
    scene.add_argument("--travel", type=int, choices=range(1, 4))
    scene.add_argument("--frequency", type=int, choices=range(1, 4), help="looping scenes only")
    scene.add_argument("--save", action="store_true")


def _setting(setting):
    setting.add_argument("name", choices=tuple(GLOBAL_VALUES))
    setting.add_argument("value", help="integer, or on/off for a switch")


def _remap(remap):
    remap.add_argument("source", choices=tuple(gpa6_actions.BUTTONS))
    remap.add_argument("target", choices=(*gpa6_actions.BUTTONS, "default"))
    _layer(remap)
    remap.add_argument("--save", action="store_true",
                       help="also send explicit profile save; applied edits may already persist")


def _bind(bind):
    bind.add_argument("source", choices=tuple(gpa6_actions.BUTTONS))
    _layer(bind)
    actions = bind.add_mutually_exclusive_group()
    actions.add_argument("--action", nargs=2, action="append", metavar=("TYPE", "TARGET"),
                         help="repeat up to five times; TYPE: " + ", ".join(gpa6_actions.ACTIVATORS)
                         + "; TARGET: button/none, layer-hold:N, layer-toggle:N, or GPA6 target JSON")
    actions.add_argument("--clear", action="store_true",
                         help="remove the override, restoring inherited/default behavior")
    bind.add_argument("--save", action="store_true")


def _layer_add(layer_add):
    layer_add.add_argument("number", type=int, choices=range(1, 4))
    layer_add.add_argument("--save", action="store_true")


def _timing(timing):
    timing.add_argument("--long-ms", type=int)
    timing.add_argument("--double-ms", type=int)
    timing.add_argument("--save", action="store_true")


def _zones(zones, *, command):
    zones.add_argument("side", choices=("left", "right"))
    _layer(zones)
    changes = zones.add_mutually_exclusive_group()
    fields = ("DIR", "START", "STOP", "TARGET") if command == "stick-zones" else ("START", "STOP", "TARGET")
    changes.add_argument("--zone", nargs=len(fields), action="append", metavar=fields,
                         help="replace all zones; repeat up to " + ("eight" if command == "stick-zones" else "four")
                         + " times; ranges use 0..255; targets match bind")
    changes.add_argument("--clear", action="store_true", help="remove this side/layer's zone section")
    zones.add_argument("--save", action="store_true")
    if command == "stick-zones":
        zones.add_argument("--mode", choices=layout.ANGLE_MODES,
                           help="preserve existing angle mode by default; new sections use 4way")


def _response(response, *, command):
    response.add_argument("side", choices=("left", "right"))
    response.add_argument("--curve-start", type=int, nargs=2, metavar=("X", "Y"),
                          help="absolute input/output start, 0..255")
    response.add_argument("--curve-end", type=int, nargs=2, metavar=("X", "Y"),
                          help="absolute input/output end, 0..255")
    response.add_argument("--point", type=int, nargs=2, action="append", metavar=("X", "Y"),
                          help="replace midpoints; repeat at most twice, 0..255")
    response.add_argument("--clear-points", action="store_true")
    response.add_argument("--save", action="store_true")
    if command == "stick":
        response.add_argument("--preset", choices=("default", "instant", "delay", "custom"),
                              help="shared curve presets; custom keeps the current shape")
        response.add_argument("--center", type=int, help="inner deadzone, 0..100 percent")
        response.add_argument("--edge", type=int, help="outer deadzone, 0..100 percent")
        for flag in ("circular", "invert-x", "invert-y"):
            response.add_argument("--" + flag, choices=("on", "off"))
    else:
        response.add_argument("--zero", type=int, help="start of linear travel window, 0..255")
        response.add_argument("--end", type=int, help="end of linear travel window, 0..255")


def _light(light):
    light.add_argument("--mode", choices=MODES)
    light.add_argument("--color", nargs="+",
                       help="one RRGGBB color for solid, up to eight for breathing or gradient")
    light.add_argument("--brightness", type=int, help="brightness for any mode except off")
    light.add_argument("--speed", type=int, help="speed for any mode except off or solid")
    light.add_argument("--vibration", choices=("on", "off"))
    light.add_argument("--save", action="store_true")


def _snapshot(snapshot):
    snapshot.add_argument("output", help="new snapshot file; existing files are never overwritten")


def _tone(tone):
    tone.add_argument("--duration", type=float, default=2)
    tone.add_argument("--left", type=float, default=80, help="left frequency in Hz; 0 disables")
    tone.add_argument("--right", type=float, default=120, help="right frequency in Hz; 0 disables")
    tone.add_argument("--amplitude", type=float, default=0.15)


def _play(play):
    play.add_argument("wav")


def _racing(racing):
    from ... import xhaptics_games

    racing.add_argument("--game", choices=xhaptics_games.HORIZON_GAMES, required=True,
                        help="Horizon 4, 5 or 6 game ID")
    racing.add_argument("--preset", choices=xhaptics_games.RACING_PRESETS, default="balanced")
    racing.add_argument("--diagnostics", choices=("Manual", "Auto"), help="save UDP session statistics and logs")
    racing.add_argument("--port", type=int, default=5300)
    racing.add_argument("--duration", default="60s", help="time including waiting for the game")


def _fusion(fusion, *, play):
    if play:
        fusion.add_argument("--diagnostics", choices=("Manual", "Auto"),
                            help="save session statistics and rotating logs")
        triggers = fusion.add_mutually_exclusive_group()
        triggers.add_argument("--triggers", metavar="PRESET", help="override the game profile’s trigger preset")
        triggers.add_argument("--no-triggers", action="store_true", help="disable trigger playback")
        fusion.add_argument("--no-grips", action="store_true", help="disable linear grip playback")
    fusion.add_argument("--profile", metavar="NAME_OR_JSON",
                        help="game profile name or file (default with --stream: default)")
    fusion.add_argument("--stream", help="PipeWire playback serial or silence for a timed test")
    fusion.add_argument("--duration", metavar="TIME", help="stop after a duration such as 30s")
    fusion.add_argument("--watch", action="store_true",
                        help="reload the game profile and presets during playback")
    fusion.add_argument("--no-voice", action="store_true", help="skip the profile's speech filter")
    fusion.add_argument("renderer", nargs="?",
                        help="renderer path (defaults to bin/xhaptics-render with --stream)")
    fusion.add_argument("options", nargs=argparse.REMAINDER,
                        help="renderer flags including -profile, -fusion and -stream")
