# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Live Apex playback. Each entry point owns its controller and output lifetime."""
import math
import os
import struct
import subprocess
import sys
import time
import wave

from ... import device, ds5_session, gpa6, identity, registry, waveform, xhaptics
from ...runtime.playback import control
from ...drivers import bus
from ...host.commands import RENDERER
from ..gpa6.session import Invocation


def fusion_options(args, parser, root):
    """Keep the original renderer passthrough alongside the profile shorthand."""
    if args.profile is None and args.stream is None:
        if not args.renderer or args.duration is not None or args.no_voice or args.watch:
            parser.error("provide --stream SERIAL with a game profile, or a renderer and its flags")
        return
    if args.options:
        parser.error("pass renderer flags separately from --profile and --stream")
    if not args.stream:
        parser.error("--profile requires --stream SERIAL or --stream silence --duration TIME")
    if args.stream == "silence":
        if not args.duration:
            parser.error("--stream silence requires --duration TIME")
    else:
        # The renderer reports the selected serial as a decimal number.
        args.stream = args.stream.lstrip("0")
        if not args.stream.isascii() or not args.stream.isdecimal():
            parser.error("--stream needs a positive PipeWire serial or silence")

    from flydigi import xhaptics_presets, xhaptics_profiles
    try:
        path, layers = xhaptics_profiles.resolve("default" if args.profile is None else args.profile)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.renderer is None:
        binary = root / "bin" / RENDERER
        if not binary.is_file() or not os.access(binary, os.X_OK):
            parser.error("missing xhaptics-render. Run make -C xhaptics first")
        args.renderer = str(binary)
    args.options = ["-game-profile", str(path), "-stream", args.stream]
    if path.parent.name != "game_profiles":
        args.options.extend(["-dsp-dir", str(xhaptics_presets.directory() / "dsp_profiles")])
    for layer in layers:
        if args.watch or layer.exists():
            args.options.extend(["-settings", str(layer)])
    if args.duration is not None:
        args.options.extend(["-duration", args.duration])
    if args.no_voice:
        args.options.append("-no-voice")
    if args.watch:
        args.options.append("-watch")


def _playback_details(info):
    """Keep the model and outputs visible while the player holds the device."""
    return dict(model=identity.model_name(info["device_type"], info.get("usb_product")),
                features={k: info[k] for k in ("trigger_haptic", "haptic_grip")})


def forza(job: Invocation) -> int:
    args, parser = job.args, job.parser
    if not args.experimental or not ds5_session.full_selector(args.device or ""):
        parser.error("forza-play requires --experimental and --device uid:FULL_UUID")
    if args.reconnect or not 1 <= args.port <= 65535:
        parser.error("forza-play requires a port in 1..65535 and does not support --reconnect")
    ctrl, uid, protocol = job.pad.ctrl, job.pad.uid, job.pad.reader
    from flydigi import xhaptics_presets, xhaptics_racing
    binary = job.context.root / "bin" / RENDERER
    profile = xhaptics_presets.directory() / "racing" / (args.game + ".json")
    command = [str(binary), "forza-monitor", "-motor-stream", "-profile", str(profile),
               "-preset", args.preset, "-port", str(args.port), "-duration", args.duration]
    playback = dict(path=ctrl.path, game=args.game, stream=f"UDP {args.port}")
    selector = "uid:" + uid
    with ds5_session.claim(selector, route=ds5_session.APEX6, playback=playback) as publish, \
            control(selector, args.diagnostics, args.game, playback["stream"],
                    preset=args.preset) as monitor:
        with ctrl.claim():
            info = identity.require_apex6_info(ctrl)
            if protocol.uid() != args.device[4:].lower():
                raise identity.WrongDevice("selected Apex 6 UUID changed before Horizon playback")
        if not info["trigger_haptic"]:
            raise identity.WrongDevice("Horizon UDP playback requires haptic triggers")
        playback.update(_playback_details(info), preset=args.preset)
        publish()
        return xhaptics_racing.play(ctrl, args.device[4:].lower(), command, experimental=args.experimental,
                                   grips=info["haptic_grip"], control=monitor, synchronize=True)


def fusion(job: Invocation) -> int:
    args, parser = job.args, job.parser
    fusion_options(args, parser, job.context.root)
    if args.command == "fusion-play":
        flags = {opt.lstrip("-").split("=", 1)[0] for opt in args.options if opt.startswith("-")}
        if flags & {"trigger-profile", "no-grips", "no-triggers", "triggers"}:
            parser.error("put --triggers PRESET, --no-grips or --no-triggers before the renderer path")
        if args.no_grips and args.no_triggers:
            parser.error("enable at least one Fusion output")
        if args.triggers == "":
            parser.error("--triggers requires a preset")
        if flags & {"lt", "rt", "pressure-stdin", "controls-stdin"}:
            parser.error("live Fusion reads input from the selected controller")
    if args.reconnect:
        parser.error("Fusion sessions do not support --reconnect")
    ctrl, uid = job.pad.ctrl, job.pad.uid
    playback = dict(path=ctrl.path, game=args.profile or "default", stream=args.stream)
    with ds5_session.claim("uid:" + uid, route=ds5_session.APEX6, playback=playback) as publish, \
            control("uid:" + uid, getattr(args, "diagnostics", None),
                    playback["game"], args.stream) as monitor, \
            waveform.rumble_reader(ctrl, experimental=args.experimental, expected_uid=uid) as (fd, info):
        playback.update(_playback_details(info))
        publish()
        command = [args.renderer, *args.options, "-rumble-fd", str(fd)]
        if args.command == "fusion-play":
            grips = info["haptic_grip"] and not args.no_grips
            triggers = info["trigger_haptic"] and not args.no_triggers
            if args.triggers and not triggers:
                raise identity.WrongDevice("selected controller lacks haptic triggers")
            if not (triggers or grips):
                raise identity.WrongDevice("no supported Fusion outputs selected")
            return xhaptics.play(ctrl, uid, command, fd, experimental=args.experimental,
                                 trigger_profile=(args.triggers or "auto") if triggers else None,
                                 grips=grips, control=monitor)
        return subprocess.run(command, pass_fds=(fd,)).returncode


def tone(job: Invocation) -> int:
    args, parser = job.args, job.parser
    values = (args.duration, args.left, args.right, args.amplitude)
    if (not all(math.isfinite(x) for x in values) or not 0 < args.duration <= 3600
            or not 0 <= args.left <= 300 or not 0 <= args.right <= 300
            or not 0 <= args.amplitude <= 1):
        parser.error("use a duration in (0,3600], frequencies in [0,300] and amplitude in [0,1]")
    return _stream(job, duration=args.duration)


def play(job: Invocation) -> int:
    args = job.args
    with wave.open(args.wav, "rb") as source:
        channels = source.getnchannels()
        if source.getframerate() != 48000 or source.getsampwidth() != 2 or channels not in (2, 4):
            raise ValueError("WAV must be 48 kHz, signed 16-bit PCM, with 2 or 4 channels")
        return _stream(job, duration=source.getnframes() / 48000, source=source, channels=channels)


def _stream(job: Invocation, *, duration, source=None, channels=2) -> int:
    args = job.args
    ctrl, target = registry.open_apex6(args.device)
    uid = target.uid
    session = None
    try:
        protocol = gpa6.Protocol(ctrl)
        info = protocol.info()
        print(f"{identity.name_for(info['device_type'], info.get('usb_product'))}: experimental grip output; "
              f"UUID {uid}" + (" [MOCK]" if bus.is_mock(ctrl.path) else ""), file=sys.stderr)
        session = waveform.GripSession(ctrl, experimental=args.experimental, expected_uid=uid, channels=channels)
        session.start()
        start = time.monotonic()
        next_feed = start
        source_frame = 0
        while time.monotonic() - start < duration:
            now = time.monotonic()
            if session is None:
                try:
                    ctrl, resumed = registry.open_apex6("uid:" + uid)
                    if resumed.uid != uid:
                        raise identity.WrongDevice("Controller changed during reconnect")
                    session = waveform.GripSession(ctrl, experimental=args.experimental, expected_uid=uid, channels=channels)
                    session.start()
                    next_feed = now
                    source_frame = int((now - start) * 48000)
                except (OSError, device.DeviceNotFound, device.DeviceBusy, identity.WrongDevice, gpa6.ProtocolError):
                    if ctrl:
                        ctrl.close()
                    ctrl = session = None
                    time.sleep(0.25)
                    continue
            try:
                if now >= next_feed:
                    if now - next_feed > session.max_latency:
                        source_frame = int((now - start) * 48000)
                        next_feed = now
                    offset = source_frame
                    if source:
                        source.setpos(min(source.getnframes(), offset))
                        pcm = source.readframes(384)
                    else:
                        values = (round(32767 * args.amplitude * math.sin(2 * math.pi * hz * (offset + i) / 48000))
                                  for i in range(min(384, max(0, int(duration * 48000) - offset)))
                                  for hz in (args.left, args.right))
                        values = list(values)
                        pcm = struct.pack("<" + "h" * len(values), *values)
                    session.feed(pcm, now)
                    source_frame += 384
                    next_feed += waveform.PERIOD
                session.tick(now)
            except (OSError, gpa6.ReplyTimeout) as exc:
                if not args.reconnect:
                    raise
                print(f"{exc}; waiting for UUID {uid}", file=sys.stderr)
                try:
                    session.stop()
                except (OSError, gpa6.ProtocolError):
                    pass
                ctrl.close()
                ctrl = session = None
                continue
            time.sleep(max(0, min(next_feed, session.next_packet) - time.monotonic()))
        return 0
    finally:
        try:
            if session:
                session.stop()
        finally:
            if ctrl:
                ctrl.close()
