# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Present a physical controller as a virtual USB DualSense through vhci-hcd.

Apex 5 uses native force-trigger commands and rotary grip motors.
Apex 6 and Apex 6 Pro require --experimental-apex6 and --device. Both use
XInput gamepad input and render trigger effects as vibrations. The base model
uses rotary grips. The Pro streams stereo waveforms to its linear grips.

Start the USB/IP relay with sudo to attach the virtual controller. It drops
root before opening the physical pad. Add --motors to play the game's grip
audio and --haptics to meter USB audio channels. Use --hide-physical with
--device to hide the selected physical pad from newly launched games. See the
virtual DualSense sections in docs/guides/gaming.md for model-specific commands and Steam
launch options.

A sleeping or disconnected pad releases its virtual inputs. On reconnect,
Apex 5 reapplies saved trigger effects. Both Apex 6 models start with cleared
feedback and wait for fresh game output. Stop the relay with Ctrl-C or SIGTERM.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import math
import os
import queue
import select
import sys
import threading
import time

from .common import Effect, interrupt_on_stop, register, resolve, run
from flydigi import ds5, dsmode, effects, evdev
from flydigi import haptics as haptics_dsp
from flydigi import motion, registry, relay, usbip
from flydigi.ds5_usbip import EP_HID_IN, DualSense

# The DualSense's interrupt IN endpoint declares bInterval 6, i.e. 32 microframes
# = 4 ms. Offering a report more often than the host polls just wastes work; a
# parked URB is the only thing that can carry one.
POLL_INTERVAL = 0.004

# How many iterations in a row may fail before the relay gives up and takes the
# pad away. Consecutive, so an intermittent fault is ridden out indefinitely
# while a fault that repeats every 4 ms ends the session in under a tenth of a
# second -- with twenty lines in the log saying what it was.
CRASH_LIMIT = 20


def log(msg):
    print(f"[ds5] {msg}", flush=True)


class Haptics:
    """Per-channel peak of the isochronous stream.

    Channel map established by tone probing on real hardware: ch0 headphone,
    ch1 speaker, ch2 left actuator, ch3 right actuator. Measured at the device,
    both actuator channels carry signal and track each other, ch2 often slightly
    stronger; they are summed because the split is by frequency, not by side.
    """

    NAMES = ("ch0 headphone", "ch1 speaker",
             "ch2 left actuator", "ch3 right actuator")

    # A window counts as "active" above this RMS. Chosen well clear of dither
    # and comfortably below anything audible as an effect.
    ACTIVE_RMS = 200

    def __init__(self):
        self.urbs = 0
        self.frames = 0
        self.peaks = [0, 0, 0, 0]
        self._reset_window()

    def _reset_window(self):
        self.sumsq = [0.0, 0.0, 0.0, 0.0]
        self.samples = 0
        self.active = [0, 0, 0, 0]
        self.windows = 0

    def feed(self, data):
        sumsq, peaks, frames = haptics_dsp.channel_energy(data)
        if not frames:
            return
        self.urbs += 1
        self.frames += frames
        self.windows += 1
        self.samples += frames
        for ch in range(4):
            self.sumsq[ch] += sumsq[ch]
            if peaks[ch] > self.peaks[ch]:
                self.peaks[ch] = peaks[ch]
            if (sumsq[ch] / frames) ** 0.5 >= self.ACTIVE_RMS:
                self.active[ch] += 1

    def summary(self):
        """RMS and activity over the window, then reset.

        Peak alone is a trap: a single sample sets it and nothing ever lowers
        it, so a momentary click at stream open looks identical to continuous
        haptics. Activity fraction is what the original hardware measurement
        used -- "ch3 active in 87% of 373 sampled windows".
        """
        if not self.windows:
            return "no isochronous data this window"
        parts = []
        for ch, name in enumerate(self.NAMES):
            rms = (self.sumsq[ch] / max(1, self.samples)) ** 0.5
            pct = 100.0 * self.active[ch] / self.windows
            parts.append(f"{name}: rms={rms:7.1f} active={pct:5.1f}% "
                         f"peak={self.peaks[ch]}")
        out = f"{self.windows} urbs\n       " + "\n       ".join(parts)
        self._reset_window()
        return out


def command(argv, context):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dump", action="store_true",
                    help="print decoded effects, do not drive the Apex 5")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--desktop-log", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--no-motion", action="store_true",
                    help="disable gyro and accelerometer forwarding. Apex 6 independent "
                         "triggers still read raw input for analog travel")
    ap.add_argument("--gyro-scale", type=float, default=1.0)
    registry.add_device_argument(
        ap, help="select the physical pad for input and feedback, required on Apex 6 and Apex 6 Pro")
    ap.add_argument("--accel-scale", type=float, help="override the model's raw accelerometer scale")
    ap.add_argument("--haptics", action="store_true",
                    help="analyse the haptic stream and report peaks per channel")
    ap.add_argument("--motors", action="store_true",
                    help="drive the controller's grip motors from the haptic stream")
    ap.add_argument("--hide-physical", action="store_true",
                    help="hide the selected physical pad from newly launched games during emulation")
    ap.add_argument("--experimental-apex6", action="store_true",
                    help="enable Apex 6/6 Pro trigger vibration and grip rumble, with optional "
                         "haptic audio on linear or rotary grips (requires --device)")
    ap.add_argument("--fusion-triggers", action="store_true",
                    help="use shared Fusion vibration on Apex 6/6 Pro. Default independent Mode 4 "
                         "uses raw travel. Without raw input, active "
                         "triggers may behave as on/off buttons")
    ap.add_argument("--gain", type=float, default=haptics_dsp.USB_GAIN)
    ap.add_argument("--crossover", type=float, default=haptics_dsp.USB_CROSSOVER_HZ)
    ap.add_argument("--gate", type=float, default=haptics_dsp.GATE)
    ap.add_argument("--curve", type=float, default=haptics_dsp.CURVE)
    ap.add_argument("--stay-root", action="store_true",
                    help="do not drop back to the invoking user after the "
                         "attach (for debugging; the relay needs no privilege "
                         "once the port is up)")
    ap.add_argument("--verify", action="store_true",
                    help="read our own virtual pad back from evdev, to prove "
                         "input reaches the OS independently of any game")
    register(ap, execute, Effect.LIVE)
    args = ap.parse_args(argv)
    resolve(ap, args)
    return args.handler(args, ap, context)


def execute(args, ap, context):
    if args.fusion_triggers and not args.experimental_apex6:
        ap.error("--fusion-triggers requires --experimental-apex6")
    if args.hide_physical and not args.device:
        ap.error("--hide-physical requires --device")
    if args.experimental_apex6:
        if not args.device:
            ap.error("--experimental-apex6 requires --device (see flydigi-devices list)")
        if args.dump:
            ap.error("--dump cannot be combined with --experimental-apex6")
        if not 0 <= args.gain <= 4:
            ap.error("Apex 6 audio gain must be finite and between 0 and 4")
        if not math.isfinite(args.gyro_scale) or (args.accel_scale is not None and not math.isfinite(args.accel_scale)):
            ap.error("motion scales must be finite")
    elif args.accel_scale is None:
        args.accel_scale = motion.ACCEL_SCALE

    if os.geteuid() != 0:
        sys.exit("needs root: attaching to vhci is a privileged sysfs write.\n"
                 "  sudo tools/flydigi-ds5-usbip --haptics --motors\n"
                 "Root is given up again as soon as the attach is done, unless "
                 "--stay-root says otherwise.")

    with interrupt_on_stop():
        return serve(args)


def serve(args):
    if args.experimental_apex6:
        from flydigi import ds5_apex6
        try:
            return ds5_apex6.run(args, log, Haptics() if args.haptics else None)
        except (OSError, RuntimeError, ValueError, registry.DeviceNotFound, usbip.UsbIpError) as exc:
            sys.exit(str(exc))

    # Output reports arrive on the server's own thread. Hand them to the main
    # loop rather than touching the Apex 5 from there: a blocking hidraw write
    # inside the serve path would stall every URB behind it, which is the same
    # class of bug as putting device I/O on a GUI thread.
    outbox = queue.Queue()
    haptics = Haptics() if args.haptics else None

    # Include every host HID write, including driver initialization reports.
    out_reports = [0]

    def on_output(data):
        out_reports[0] += 1
        outbox.put(data)

    # Haptic buffers cross to the main loop the same way output reports do.
    # The DSP is a per-sample Python loop over 48 kHz of audio -- running it in
    # the callback would put it on the serve thread and stall every URB behind
    # it, which is what the microphone stall storm already demonstrated.
    #
    # Bounded, and dropping the OLDEST when full. Falling behind and then
    # working through a backlog is what made this feel sluggish and "keep going"
    # after effects ended; stale haptics are worse than none.
    haptic_q = queue.Queue(maxsize=8)

    def on_haptics(data, _packets):
        # Runs on the serve thread, so it does the minimum possible: hand the
        # buffer over and return. Measuring here cost 3.8% of a core inside URB
        # servicing -- not a throughput problem, but jitter injected into the
        # one place that cannot absorb it.
        if haptic_q.full():
            try:
                haptic_q.get_nowait()
            except queue.Empty:
                pass
        haptic_q.put(data)

    device = DualSense(on_output=on_output,
                       on_haptics=on_haptics if (haptics or args.motors) else None)
    server = usbip.Server(device)

    try:
        with dsmode.attached(server, args, log) as (selector, publish, mask):
            serve_pad(args, selector, publish, mask, server, device, haptics, haptic_q, outbox, out_reports)
    except (OSError, RuntimeError, registry.DeviceNotFound, usbip.UsbIpError) as exc:
        sys.exit(str(exc))


def serve_pad(args, selector, publish, mask, server, device, haptics, haptic_q, outbox, out_reports):
    if not mask:
        log(f"games: set {dsmode.IGNORE_DEVICES}")
    # The pad, held loosely: it may leave the bus at any point after this and
    # the relay carries on without it. Refused at startup all the same -- being
    # asked to present a DualSense with no Apex 5 in the machine is a mistake
    # worth reporting, not a disconnection worth waiting out.
    pad = relay.PadLink(want_ctrl=not args.dump, want_motion=not args.no_motion,
                        log=log, pad=selector, identified=publish, mask=mask)
    with ExitStack() as session:
        session.callback(pad.close)
        _serve(session, pad, args, server, device, haptics, haptic_q, outbox, out_reports)


def _serve(session, pad, args, server, device, haptics, haptic_q, outbox, out_reports):
    connected, problem = pad.open()
    if not connected:
        sys.exit(problem)
    log(f"input: {pad.name} ({pad.reader.path})")
    if pad.ctrl is not None:
        log(f"controller: {pad.ctrl.path}")
    elif problem:
        log(problem)
    if pad.ctrl is not None and not args.no_motion:
        log(f"motion stream: {'enabled' if pad.motion_on else 'FAILED to enable'}")

    # Writing rumble means claim() + _drain() + write on the vendor node, and
    # _drain() has to eat whatever the 300 Hz motion stream has queued. Doing
    # that on the main loop cost 36% of wall-clock and produced a 601 ms stall
    # -- while the host was waiting on an input report every 4 ms.
    #
    # So: its own thread, with a single-slot mailbox. Latest value wins; there
    # is no queue, because a superseded motor level is worthless.
    # Two independent sources want these motors: the DS5 output report's
    # motor_left/motor_right (the compatibility path most PC ports use) and the
    # haptic audio stream. A game can use either, and nothing stops it using
    # both. Keep them apart and combine, rather than letting whichever wrote
    # last win -- that silently drops one source's effects.
    #
    # The vendor node is shared with the main loop, so the lock is the pad's
    # own rather than one of this loop's making.
    rumble_src = {"hid": (0, 0), "haptic": (0, 0)}
    # Trigger-effect payloads queue here for the same reason rumble does: each
    # is a claim() + _drain() + write on the vendor node, and a game dumps a
    # burst of them on events like being minimised. Inline on the main loop
    # that produced a 605 ms stall.
    effect_q = queue.Queue()
    rumble_wake = threading.Event()
    rumble_stop = threading.Event()

    def rumble_worker():
        last = None
        generation = -1
        while not rumble_stop.is_set():
            rumble_wake.wait(0.1)
            rumble_wake.clear()
            with pad.lock:
                if rumble_stop.is_set():
                    return
                ctrl = pad.ctrl
                if ctrl is None:
                    # Nothing to write to, and nothing we wrote survives -- a
                    # pad that has left the bus comes back at rest.
                    last = None
                    continue
                if pad.generation != generation:
                    # A pad we have not written to before, whatever its
                    # history. Forget the level we think it is holding.
                    generation = pad.generation
                    last = None
                # Trigger effects are one-shot state changes and must never
                # be gated on rumble: an earlier version drained this queue
                # only when the motor value also changed, so effects were
                # applied at whatever moment rumble happened to move.
                hid, haptic = rumble_src["hid"], rumble_src["haptic"]
                value = haptics_dsp.mix_rumble(hid, haptic)
                try:
                    while not rumble_stop.is_set():
                        try:
                            payload = effect_q.get_nowait()
                        except queue.Empty:
                            break
                        ctrl.send(payload, wait=0.0)
                    # Rumble, by contrast, is a level: resending an unchanged
                    # one is pure cost.
                    if value != last and not rumble_stop.is_set():
                        last = value
                        effects.rumble(ctrl, value[0], value[1], wait=0.0)
                except OSError:
                    # Say so and leave it: the main loop owns these
                    # descriptors and is the only thing allowed to close one
                    # while it is selecting on it.
                    pad.broken = True
            rumble_stop.wait(1.0 / haptics_dsp.RUMBLE_HZ)

    grip_audio = haptics_dsp.UsbRumble(gain=args.gain, crossover=args.crossover,
                                      gate=args.gate, curve=args.curve)
    last_motors = None
    dropped = [0]

    state = ds5.InputState()
    applied = {}
    # The last payload actually sent per trigger, kept so it can be sent again.
    # The pad discards live trigger effects when it sleeps, and a game that set
    # one during a cutscene has no reason to ever set it again -- so without
    # this, a nap silently costs the effects for the rest of the session.
    last_effect = {}
    last_rumble = None
    left_motor = 0
    frames = 0
    motion_frames = 0
    sent = 0
    next_info_poll = 0.0
    next_report = 0.0
    next_dsp = 0.0
    next_status = time.monotonic() + 10.0
    # Where the loop's time actually goes. A stall in any of these delays the
    # input report that should have gone out, because they share a thread.
    spent = {"rumble": 0.0, "motion": 0.0, "dsp": 0.0, "loop_max": 0.0}
    slow_iters = [0]

    # Read back our own virtual pad's evdev node and count events. This splits
    # the problem cleanly: if pressing a button on the Apex 5 moves this counter,
    # then report -> kernel -> hid-playstation -> evdev all works and anything
    # still broken is above the OS (Steam Input, SDL device selection, the game
    # binding the wrong pad). If it stays at zero, the fault is ours.
    loopback = None
    if args.verify:
        time.sleep(1.5)  # let the input nodes appear
        vpath, vname = device.gamepad_node()
        if vpath:
            try:
                loopback = evdev.Reader(vpath)
                session.callback(loopback.close)
                log(f"verify: reading back {vname} ({vpath})")
            except OSError as exc:
                log(f"verify: cannot open {vpath}: {exc}")
        else:
            log("verify: no 054c:0ce6 input node found -- "
                "hid-playstation did not create one")
    loopback_events = 0

    def watched():
        """Everything to select on. Rebuilt whenever the pad comes or goes."""
        return pad.fds() + ([loopback.fileno()] if loopback else [])

    # ExitStack runs these in reverse order. Stop the worker and wait for
    # its last exchange before releasing any handle or the session claim.
    executor = session.enter_context(ThreadPoolExecutor(max_workers=1, thread_name_prefix="feedback"))
    feedback = None
    crashes = 0
    try:
        feedback = executor.submit(rumble_worker)
        relay.build_state(pad.reader, state)
        watch = watched()

        # Check completion outside the per-iteration retry policy.
        while not feedback.done():
            # Nothing below is allowed to take the virtual pad away. A game
            # that loses a USB DualSense mid-session does not merely re-bind:
            # the audio device goes with it, and PS5 haptics are gone for the
            # rest of the run even if the pad comes back. So an unforeseen
            # error is one bad iteration, not the end of the session --
            # bounded, because a fault that repeats every 4 ms is a bug that
            # should be seen rather than a hiccup that should be absorbed.
            try:
                if server.failed:
                    log(f"serve thread died: {server.failed!r}")
                    break

                iter_start = time.monotonic()

                # Has the pad left, or come back? Cheap every iteration, real
                # work once a second. Deliberately before the select, which is
                # what has to stop watching a descriptor that no longer exists.
                if pad.poll(iter_start):
                    watch = watched()
                    if pad.connected:
                        relay.build_state(pad.reader, state)
                        # Send the triggers again: this pad remembers nothing.
                        # Rumble needs no help -- the worker notices the new
                        # generation and rewrites the level it is holding.
                        if pad.has_triggers:
                            for payload in last_effect.values():
                                effect_q.put(payload)
                        rumble_wake.set()
                    else:
                        # Let go of everything, or a pad that vanished
                        # mid-press leaves the game holding that button down.
                        relay.release(state)
                        rumble_src["hid"] = rumble_src["haptic"] = (0, 0)
                        last_motors = None
                        last_rumble = None

                ready, _, _ = select.select(watch, [], [], POLL_INTERVAL)
                after_select = time.monotonic()

                ctrl = pad.ctrl
                if pad.motion_on and ctrl is not None and ctrl.fd in ready:
                    _t0 = time.monotonic()
                    report = pad.read_motion()
                    spent["motion"] += time.monotonic() - _t0
                    if report and report[0] == "motion":
                        _kind, gyro, accel = report
                        state.gyro = [v * args.gyro_scale for v in gyro]
                        state.accel = [v * args.accel_scale for v in accel]
                        state.sensor_timestamp += 188
                        motion_frames += 1
                    elif report and report[0] == "info":
                        info = report[1]
                        level = info["battery_level"]
                        if info["charging"]:
                            state.battery_status = ds5.BATTERY_CHARGING
                            state.battery_charge = 10
                        else:
                            state.battery_charge = min(10, level * 2)
                            state.battery_status = (
                                ds5.BATTERY_FULL if level >= motion.MAX_LEVEL
                                else ds5.BATTERY_DISCHARGING)

                if pad.motion_on and time.time() >= next_info_poll:
                    next_info_poll = time.time() + 30.0
                    pad.request_info()

                reader = pad.reader
                if reader is not None and reader.fileno() in ready:
                    if pad.read_input():
                        relay.build_state(reader, state)
                        frames += 1

                if loopback and loopback.fileno() in ready:
                    if loopback.read():
                        loopback_events += 1

                # Complete whatever URB the host has parked, on our own 4 ms
                # cadence. This double-paces -- the host already polls at 4 ms,
                # so two clocks beat against each other and a report can land up
                # to a full interval late. Answering inline from current state
                # fixes that and is what real hardware does, but it coincided
                # with the game losing the pad, so it stays this way until a
                # bisect says otherwise.
                now = time.monotonic()
                if now >= next_report:
                    next_report = now + POLL_INTERVAL
                    if server.complete_one(EP_HID_IN, state.pack()):
                        sent += 1

                # Drain everything: measure each buffer, but drive the motors
                # only from the newest. Working through a backlog is what made
                # this feel sluggish and keep going after effects ended.
                newest = None
                while not feedback.done():
                    try:
                        buf = haptic_q.get_nowait()
                    except queue.Empty:
                        break
                    if haptics:
                        haptics.feed(buf)
                    if newest is not None:
                        dropped[0] += 1
                    newest = buf
                _t0 = time.monotonic()
                # Compute motor levels at the rate we can actually send them.
                # Every haptic URB arrives ~1100 times a second and the worker
                # writes at 60 Hz, so per-URB DSP was eighteen times more work
                # than could ever reach a motor.
                if args.motors and newest is not None and now >= next_dsp:
                    next_dsp = now + 1.0 / haptics_dsp.RUMBLE_HZ
                    motors = grip_audio.update(newest)
                    if motors != last_motors:
                        last_motors = motors
                        # Post, never write. The worker owns the vendor node.
                        rumble_src["haptic"] = motors
                        rumble_wake.set()
                spent["dsp"] += time.monotonic() - _t0

                while not feedback.done():
                    try:
                        data = outbox.get_nowait()
                    except queue.Empty:
                        break
                    parsed = ds5.parse_output(data)
                    rumble = parsed["rumble"]
                    if rumble:
                        left_motor = rumble[0]
                    if rumble and rumble != last_rumble:
                        last_rumble = rumble
                        if not args.quiet:
                            log(f"rumble {rumble}")
                        # Through the mailbox, never inline: this call site used
                        # the default wait=0.1, so every HID rumble update cost
                        # a 100 ms ACK wait on the thread that owes the host an
                        # input report every 4 ms.
                        rumble_src["hid"] = (rumble[0], rumble[1])
                        rumble_wake.set()
                    # A Vader has no force triggers: translating an effect for
                    # it would produce a command the pad acknowledges and does
                    # nothing with, which is the state this project keeps
                    # mistaking for success. Everything else in this relay --
                    # input, rumble, haptic audio, motion -- works on both pads,
                    # so it is this loop that is skipped and not the session.
                    for effect in (parsed["effects"] if pad.has_triggers else ()):
                        if applied.get(effect.side) == effect.key():
                            continue
                        applied[effect.side] = effect.key()
                        mapped = relay.translate(effect, left_motor)
                        if mapped is None:
                            if not args.quiet:
                                log(f"{effect} -> unmapped, trigger unchanged")
                            continue
                        side, mode, params = mapped
                        if not args.quiet:
                            log(f"{effect} -> mode={mode} params={params}")
                        payload = effects.common_effect_payload(side, mode, params)
                        # Remembered whether or not it can be sent now: an
                        # effect set while the pad is asleep is exactly the one
                        # that has to be waiting for it when it wakes.
                        last_effect[effect.side] = payload
                        if pad.ctrl is not None:
                            effect_q.put(payload)
                            rumble_wake.set()

                _elapsed = time.monotonic() - after_select
                if _elapsed > spent["loop_max"]:
                    spent["loop_max"] = _elapsed
                if _elapsed > 0.010:
                    slow_iters[0] += 1

                if now >= next_status:
                    next_status = now + 10.0
                    line = (f"reports={sent} evdev={frames} motion={motion_frames}"
                            f" out={out_reports[0]} iso_urbs={device.haptic_urbs}"
                            f" pad={1 if pad.connected else 0}"
                            f" drops={pad.drops}")
                    if args.verify:
                        line += f" loopback={loopback_events}"
                    if haptics:
                        line += f"\n       {haptics.summary()}"
                    if args.motors:
                        line += (f"\n       motors={last_motors} "
                                 f"stale_dropped={dropped[0]}")
                    line += (f"\n       time: motion={spent['motion']*1000:.0f}ms "
                             f"dsp={spent['dsp']*1000:.0f}ms "
                             f"worst_iter={spent['loop_max']*1000:.1f}ms "
                             f"over10ms={slow_iters[0]}")
                    spent.update(rumble=0.0, motion=0.0, dsp=0.0, loop_max=0.0)
                    slow_iters[0] = 0
                    if device.stalls:
                        line += f"\n       STALLS {device.stalls}"
                    log(line)
                crashes = 0
            except Exception as exc:            # noqa: BLE001
                crashes += 1
                log(f"iteration failed ({crashes}/{CRASH_LIMIT}): {exc!r}")
                if crashes >= CRASH_LIMIT:
                    raise
                # Whatever went wrong, do not go on selecting on a set of
                # descriptors that may be what went wrong.
                watch = watched()
    except KeyboardInterrupt:
        log("stopping")
    finally:
        rumble_stop.set()
        rumble_wake.set()
        if feedback is not None:
            failure = feedback.exception()
            if failure is not None:
                raise RuntimeError(f"feedback worker failed: {failure}") from failure
        log(f"{sent} reports served, {frames} evdev frames, "
            f"{motion_frames} motion frames, {out_reports[0]} output reports, "
            f"{pad.drops} pad disconnections ridden out")
        if haptics:
            log(f"haptics: {haptics.urbs} URBs, {haptics.frames} frames")
            log(f"peaks: {haptics.summary()}")
        if device.first_iso:
            # The isochronous wire layout was written from the spec and has
            # never been checked against real traffic. If the packet descriptors
            # do not tile the buffer exactly then the unpacking is wrong, and
            # all-zero peaks would be a parsing artefact rather than silence --
            # a distinction worth not guessing at.
            i = device.first_iso
            log(f"first iso URB: packets={i['packets']} data_len={i['data_len']} "
                f"sum(length)={i['sum_length']} contiguous={i['tiles']}")
            for desc in i["descriptors"]:
                log(f"  descriptor (offset,len,actual,status): {desc}")
            if i["sum_length"] != i["data_len"]:
                log("  !! descriptors do not account for the data -- "
                    "unpacking is WRONG, zero peaks mean nothing")
        if device.stalls:
            log(f"stalled endpoints: {device.stalls}")


def main(argv=None, context=None) -> int:
    return run(argv, context, command)
