# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""All Apex command leaves bind a handler and declare their effects here."""
from __future__ import annotations

import argparse
from operator import attrgetter

from ... import registry, xhaptics_games
from ...codecs.gpa6 import actions as native_actions, gyro as gyro_codec, layout, macros as macro_codec
from ...codecs.gpa6.feedback import SCENES
from ...codecs.gpa6.lighting import MODES
from ...domain.settings import GLOBAL_VALUES
from ...domain.devices import Driver
from ..common import Effect, register
from ..library import register_offline
from ..gpa6_options import write_options
from . import apply, bindings, controller, feedback, library, motion, playback, profile
from .session import ProfileOptions


CURVE = ("curve_start", "curve_end", "point", "clear_points")
AXES = ("invert_x", "invert_y")
SOURCE_NOTE = "C and Z are stored IDs with no physical Apex buttons."


def motion_mapping_options(parser, *, tilt):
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Experimental Apex 6 / 6 Pro settings, profiles, snapshots and grip output.")
    registry.add_device_argument(parser)
    parser.add_argument("--experimental", "--yes", action="store_true",
                        help="enable Apex 6 configuration writes or grip output")
    parser.add_argument("--reconnect", action="store_true", help="resume only the same UUID after unplug/sleep")
    sub = parser.add_subparsers(dest="command", required=True)

    def leaf(name, handler, effect, **kwargs):
        item = sub.add_parser(name, **kwargs)
        register(item, handler, effect)
        if effect in (Effect.WRITE, Effect.SAVE, Effect.SELECT) or callable(effect):
            write_options(item)
        return item

    leaf("info", controller.info, Effect.INSPECT, help="read identity, capabilities and format versions")
    leaf("settings", controller.settings, Effect.INSPECT, help="read global controller settings")
    leaf("profile", profile.describe, Effect.INSPECT,
         help="read active profile buttons, timings and response curves")
    apply.register_commands(leaf)
    _motion(leaf)
    _macros(leaf)
    _feedback(leaf)
    _edits(leaf)
    _analog(leaf)
    _library(leaf, sub)
    _playback(leaf)
    return parser


def _motion(leaf):
    tilt_options = ProfileOptions((*CURVE, *AXES, "state", "axis_x", "axis_y", "output", "activation",
                                   "clear_activation", "default_activation"))
    mouse_options = ProfileOptions((*CURVE, "state", "source", "suspend_native_output"))
    gyro_options = ProfileOptions((*CURVE, *AXES, "target", "enable", "key", "key2", "mouse_window_radius"))
    motion_mapping_options(leaf("tilt-stick", motion.mapping, tilt_options,
                           help="map accelerometer tilt to a stick (XMUL 1.10)"), tilt=True)
    motion_mapping_options(leaf("stick-mouse", motion.mapping, mouse_options,
                           help="map a stick to mouse movement (XMUL 1.10)"), tilt=False)
    output = leaf("zone-output", motion.mapping, ProfileOptions(("state",)),
                  help="read or set native control output for a layer's zones (XMUL 1.10)")
    output.add_argument("control", choices=("stick", "trigger"))
    output.add_argument("side", choices=("left", "right"))
    output.add_argument("state", nargs="?", choices=("default", "keep", "suppress"))
    output.add_argument("--layer", type=int, choices=range(4), default=0)
    output.add_argument("--save", action="store_true")
    gyro = leaf("gyro", motion.gyro, gyro_options,
                help="read or edit profile-wide gyro configuration", epilog=SOURCE_NOTE)
    gyro.add_argument("target", nargs="?", choices=("off", "left", "right", "mouse"),
                      help="target changes select the web's default curve for that target")
    gyro.add_argument("--enable", choices=("hold", "click", "toggle"), help="click/toggle toggles activation")
    gyro.add_argument("--key", choices=tuple(gyro_codec.KEYS), help="primary activation button")
    gyro.add_argument("--key2", choices=(*gyro_codec.KEYS, "none"),
                      help="secondary activation button; none removes it")
    for flag in ("invert-x", "invert-y"):
        gyro.add_argument("--" + flag, choices=("on", "off"))
    gyro.add_argument("--mouse-window-radius", type=int, help="mouse deadzone, native 0..255 scale")
    gyro.add_argument("--curve-start", type=int, nargs=2, metavar=("X", "Y"),
                      help="absolute input/output start, 0..255")
    gyro.add_argument("--curve-end", type=int, nargs=2, metavar=("X", "Y"), help="absolute input/output end, 0..255")
    gyro_points = gyro.add_mutually_exclusive_group()
    gyro_points.add_argument("--point", type=int, nargs=2, action="append", metavar=("X", "Y"),
                             help="replace up to two midpoints, 0..255")
    gyro_points.add_argument("--clear-points", action="store_true")
    gyro.add_argument("--save", action="store_true", help="also explicitly save; edits may already persist")


def _macros(leaf):
    macro_options = ProfileOptions(("step", "steps_file", "copy_from", "mode", "interval",
                                    "name", "bind", "empty", "clear"))
    macros = leaf("macros", bindings.macro, Effect.INSPECT, help="list macro definitions in one layer")
    macros.add_argument("--layer", type=int, choices=range(4), default=0)
    macro = leaf("macro", bindings.macro, macro_options,
                 help="read, create, edit or delete a native macro definition")
    macro.add_argument("id", type=int, choices=range(256), metavar="ID")
    macro.add_argument("--layer", type=int, choices=range(4), default=0)
    body = macro.add_mutually_exclusive_group()
    body.add_argument("--step", nargs=3, action="append", metavar=("DELAY_MS", "EVENT", "TARGET"),
                      help="replace steps; repeat up to 32 times; EVENT is press/release, TARGET is a button or native JSON")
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
    macro.add_argument("--bind", choices=tuple(native_actions.BUTTONS),
                       help="replace this button's activators with the macro binding. " + SOURCE_NOTE)
    macro.add_argument("--save", action="store_true", help="also explicitly save; edits may already persist")


def _feedback(leaf):
    vibration = leaf("vibration", feedback.vibration, ProfileOptions(("enabled", "level")),
                     help="read/edit native grip vibration or trigger-bound feedback")
    vibration.add_argument("target", choices=("grips", "left", "right"), nargs="?")
    vibration.add_argument("--enabled", choices=("on", "off"))
    vibration.add_argument("--level", type=int, choices=range(1, 6))
    vibration.add_argument("--save", action="store_true", help="also explicitly save; edits may already persist")
    vibration_test = leaf("vibration-test", feedback.vibration_test, Effect.LIVE,
                          help="hold either trigger to test ordinary rumble; Ctrl-C stops")
    vibration_test.add_argument("--duration", type=float, default=60,
                                help="maximum test time in seconds (default 60)")
    scene = leaf("trigger-scene", feedback.scene, ProfileOptions(("scene", "travel", "frequency")),
                 help="read/select native trigger haptic scenes")
    scene.add_argument("side", choices=("left", "right", "both"), nargs="?", default="both")
    scene.add_argument("--scene", choices=("normal", *SCENES),
                       help="normal resets selected base trigger curves/zones when leaving haptics, like web Pro mode")
    scene.add_argument("--travel", type=int, choices=range(1, 4))
    scene.add_argument("--frequency", type=int, choices=range(1, 4), help="looping scenes only")
    scene.add_argument("--save", action="store_true")


def _edits(leaf):
    setting = leaf("set-setting", controller.set_setting, Effect.WRITE, help="apply and verify one global setting")
    setting.add_argument("name", choices=tuple(GLOBAL_VALUES))
    setting.add_argument("value", help="integer, or on/off for a switch")
    slot = leaf("slot", controller.slot, Effect.SELECT, help="back up then switch profiles, which may save pending edits")
    slot.add_argument("number", type=int, choices=range(1, 5))
    slot.add_argument("--directory", help="library directory for the automatic recovery copy")
    leaf("save", profile.save, Effect.SAVE, help="save the active profile's current settings")
    remap = leaf("map", profile.remap, ProfileOptions(),
                 help="replace one button's activators with a simple button mapping", epilog=SOURCE_NOTE)
    remap.add_argument("source", choices=tuple(native_actions.BUTTONS))
    remap.add_argument("target", choices=(*native_actions.BUTTONS, "default"))
    remap.add_argument("--layer", type=int, choices=range(4), default=0)
    remap.add_argument("--save", action="store_true",
                       help="also send explicit profile save; applied edits may already persist")
    bind = leaf("bind", bindings.bind, ProfileOptions(("action", "clear")),
                help="read or replace one button's full activator list", epilog=SOURCE_NOTE)
    bind.add_argument("source", choices=tuple(native_actions.BUTTONS))
    bind.add_argument("--layer", type=int, choices=range(4), default=0)
    actions = bind.add_mutually_exclusive_group()
    actions.add_argument("--action", nargs=2, action="append", metavar=("TYPE", "TARGET"),
                         help="repeat up to five times; TYPE: " + ", ".join(native_actions.ACTIVATORS)
                         + "; TARGET: button/none, layer-hold:N, layer-toggle:N, or native target JSON")
    actions.add_argument("--clear", action="store_true",
                         help="remove the override, restoring inherited/default behavior")
    bind.add_argument("--save", action="store_true")
    layer_add = leaf("layer-add", bindings.bind, ProfileOptions(), help="create an empty Shift layer if absent")
    layer_add.add_argument("number", type=int, choices=range(1, 4))
    layer_add.add_argument("--save", action="store_true")
    timing = leaf("timing", profile.timing, ProfileOptions(),
                  help="set profile long/double-press timing in milliseconds")
    timing.add_argument("--long-ms", type=int)
    timing.add_argument("--double-ms", type=int)
    timing.add_argument("--save", action="store_true")


def _analog(leaf):
    for command in ("trigger-zones", "stick-zones"):
        zones = leaf(command, bindings.zones, ProfileOptions(("zone", "mode", "clear")),
                     help="read or replace one control's action zones")
        zones.add_argument("side", choices=("left", "right"))
        zones.add_argument("--layer", type=int, choices=range(4), default=0)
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
    for command in ("stick", "trigger"):
        controls = (("preset", "center", "edge", "circular", *AXES) if command == "stick"
                    else ("zero", "end"))
        response = leaf(command, motion.response, ProfileOptions((*CURVE, *controls)),
                        help=f"read or edit one {command}'s response")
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
    light_options = ProfileOptions(("mode", "color", "brightness", "speed", "vibration"))
    light = leaf("light", feedback.light, light_options, help="read or edit the active profile's lighting")
    light.add_argument("--mode", choices=MODES)
    light.add_argument("--color", nargs="+",
                       help="one RRGGBB color for solid, up to eight for breathing or gradient")
    light.add_argument("--brightness", type=int, help="brightness for any mode except off")
    light.add_argument("--speed", type=int, help="speed for any mode except off or solid")
    light.add_argument("--vibration", choices=("on", "off"))
    light.add_argument("--save", action="store_true")


def _library(leaf, sub):
    snapshot = leaf("snapshot", controller.snapshot, Effect.INSPECT,
                    help="export active RAM to a new JSON file (no restore support)")
    snapshot.add_argument("output", help="new snapshot file; existing files are never overwritten")
    backup = leaf("backup", library.backup, Effect.INSPECT, help="export a restorable active-profile package")
    backup.add_argument("output", help="new JSON file; existing files are never overwritten")
    backup.add_argument("--name", help="local profile name")
    backup_scope = backup.add_mutually_exclusive_group()
    backup_scope.add_argument("--full", action="store_true", help="include global settings for this exact pad and slot")
    backup_scope.add_argument("--profile-only", action="store_true", help="portable profile (default)")
    restore = leaf("restore", library.restore, ProfileOptions(), help="restore a profile package to the active slot")
    restore.add_argument("input")
    restore_scope = restore.add_mutually_exclusive_group()
    restore_scope.add_argument("--full", action="store_true", help="restore an entire backup including global settings")
    restore_scope.add_argument("--profile-only", action="store_true", help="extract only the profile from a backup")
    restore.add_argument("--save", action="store_true", help="also explicitly save; writes may already persist")
    restore.add_argument("--slot", type=int, choices=range(4),
                         help="require this active slot (0..3); never switches slots")
    restore.add_argument("--directory", help="library directory for the automatic recovery copy")
    packages = sub.add_parser("library", help="local named profile packages (offline except backup/restore)")
    packages.add_argument("--directory", help="defaults to $XDG_DATA_HOME/openflydigi/apex6/profiles")
    library_sub = packages.add_subparsers(dest="library_command", required=True)
    register_offline(library_sub, Driver.APEX6, arguments=attrgetter("args"))
    item = library_sub.add_parser("restore")
    register(item, library.restore, ProfileOptions())
    write_options(item)
    item.add_argument("id", help="library entry ID from list")
    item.add_argument("--save", action="store_true")
    item.add_argument("--slot", type=int, choices=range(4), help="require this active slot (0..3)")
    item = library_sub.add_parser("backup")
    register(item, library.backup, Effect.INSPECT)
    item.add_argument("--name", help="local profile name")


def _playback(leaf):
    tone = leaf("tone", playback.tone, Effect.LIVE, help="play a quiet stereo test tone")
    tone.add_argument("--duration", type=float, default=2)
    tone.add_argument("--left", type=float, default=80, help="left frequency in Hz; 0 disables")
    tone.add_argument("--right", type=float, default=120, help="right frequency in Hz; 0 disables")
    tone.add_argument("--amplitude", type=float, default=0.15)
    play = leaf("play", playback.play, Effect.LIVE,
                help="play 48 kHz s16 PCM WAV; stereo or four-channel DualSense capture")
    play.add_argument("wav")
    racing = leaf("forza-play", playback.forza, Effect.LIVE,
                  help="experimental Horizon Data Out haptic triggers and optional linear grips on Apex 6")
    racing.add_argument("--game", choices=xhaptics_games.HORIZON_GAMES, required=True,
                        help="Horizon 4, 5 or 6 game ID")
    racing.add_argument("--preset", choices=xhaptics_games.RACING_PRESETS, default="balanced")
    racing.add_argument("--diagnostics", choices=("Manual", "Auto"), help="save UDP session statistics and logs")
    racing.add_argument("--port", type=int, default=5300)
    racing.add_argument("--duration", default="60s", help="time including waiting for the game")
    for name, help_text in (("fusion-preview", "report game rumble to xhaptics-render (stdout only)"),
                            ("fusion-play", "play Fusion on supported triggers and linear grips")):
        fusion = leaf(name, playback.fusion, Effect.LIVE, help=help_text)
        if name == "fusion-play":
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
