# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Drive Apex 5 and experimental Apex 6 160x80 screens.

Offline, no pad needed (needs Pillow except for `check`):

    tools/flydigi-screen check default_screen_image_129.bin
    tools/flydigi-screen preview default_screen_image_129.bin out.png --frame 60
    tools/flydigi-screen convert photo.jpg photo.bin --mode fill

Apex 5 examples. Use a USB cable for uploads.

    tools/flydigi-screen status            # what the screen reports about itself
    tools/flydigi-screen probe             # does this pad know the upload commands?
    tools/flydigi-screen show photo.jpg
    tools/flydigi-screen animate spin.gif --interval 100
    tools/flydigi-screen off / on         # dark when idle, or keep the picture up
    tools/flydigi-screen statusbar on|off

Apex 6 image/GIF uploads use the same commands with --experimental-apex6 and
an explicit --device selector. A wired connection is required. Display-setting
and diagnostic commands remain Apex 5 only.

For show, animate and send, the default serial route uses HID
command 31 to expose the screen bootloader as a serial device. A new Apex 5
upload requires that no other screen bootloader is already connected. `--via hid` sends the SDK's
picture family instead, which on an Apex 5 acknowledges every packet and
changes nothing. Apex 6 also uses serial upload, through its explicit route.

After a successful upload the screen syncs for about 15 seconds and the pad
**reboots itself**; do not cut power during that. If an upload fails, the pad is
possibly still in upgrade mode. Retry with --port PATH instead of --device,
or power-cycle the pad. Check the tty carefully. Both models use FFAA:5555.

`test` is stickier than it sounds: it floods the RGB LEDs as well as the screen,
and `test off` does not undo it. The power switch does.

Command 31 is sent for the **screen chip only**, and `flydigi/screen_ota.py`
explains why that one is not the one-way door the others are. Nothing here will
flash a program image.
"""
import argparse
from contextlib import contextmanager
import sys
import time

from .common import Effect, register, resolve, run
from flydigi import device, gpa6_screen, identity, motion, registry, screen, screen_ota, settings
from flydigi.application.settings import SettingChange, set_setting
from flydigi.drivers.settings import LegacySettings


@contextmanager
def open_pad(args):
    """Keep the original screen target claimed from verification through dispatch."""
    ctrl, selected = registry.open_verified_legacy(getattr(args, "device", None), capability="screen")
    with ctrl, ctrl.claim():
        registry.verify_legacy(ctrl, capability="screen", expected_uid=selected["uid"])
        yield ctrl


def need_pillow(what):
    try:
        from PIL import Image, ImageOps, ImageSequence     # noqa: F401
    except ImportError:
        sys.exit(f"error: {what} needs Pillow. Install python3-pil (Debian/Ubuntu), "
                 "python3-pillow (Fedora) or python3-Pillow (openSUSE).")
    return Image, ImageOps, ImageSequence


def parse_colour(text):
    text = text.lstrip("#")
    if len(text) != 6:
        sys.exit(f"error: {text!r} is not a six-digit hex colour")
    try:
        return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        sys.exit(f"error: {text!r} is not a six-digit hex colour")


def to_screen(page, mode):
    """One image page, resampled to 160x80 with Pillow.

    `screen.fit` does the same thing in pure Python, and the backend keeps it so
    that a caller with no imaging library is not stuck. Here Pillow is already a
    dependency, so use it: Lanczos over a phone photo is both better looking and
    a great deal faster than averaging eleven million source pixels one at a
    time in a Python loop.
    """
    Image, ImageOps, _ = need_pillow("reading images")
    size = (screen.WIDTH, screen.HEIGHT)
    rgb = page.convert("RGB")
    if mode == "stretch":
        return rgb.resize(size, Image.LANCZOS)
    if mode == "fill":
        return ImageOps.fit(rgb, size, Image.LANCZOS)
    inner = rgb.copy()
    inner.thumbnail(size, Image.LANCZOS)
    out = Image.new("RGB", size, (0, 0, 0))
    out.paste(inner, ((size[0] - inner.width) // 2, (size[1] - inner.height) // 2))
    return out


def frames_from_image(path, mode, limit=None):
    """Every frame of an image file, resampled and encoded, plus its interval."""
    Image, _, ImageSequence = need_pillow("reading images")
    frames, durations = [], []
    with Image.open(path) as source:
        for page in ImageSequence.Iterator(source):
            fitted = to_screen(page, mode)
            frames.append(screen.encode_frame(fitted.tobytes()))
            durations.append(page.info.get("duration") or 0)
            if limit and len(frames) >= limit:
                break
    interval = max(durations) if any(durations) else 100
    return frames, interval


_last_percent = -1


def report_progress(done, total):
    """Redraw only when the number changes.

    `\\r` collapses to one line on a terminal and to one line per packet
    everywhere else -- a log, a pipe, a captured run. At a thousand packets a
    frame that is the difference between a progress bar and a wall of text.
    """
    global _last_percent
    percent = done * 100 // total
    if percent == _last_percent and done != total:
        return
    _last_percent = percent
    print(f"\r  {percent:3d}%  {done}/{total} packets", end="", flush=True)
    if done == total:
        print()


def do_check(args):
    """Decode and re-encode every frame of a .bin, byte for byte.

    Points at Flydigi's own `default_screen_image_*.bin` as much as at ours:
    if their files survive this, the format is right rather than merely
    self-consistent.
    """
    data = open(args.file, "rb").read()
    try:
        frames = screen.split_frames(data)
    except screen.ScreenError as exc:
        sys.exit(f"error: {exc}")
    bad = 0
    for index, frame in enumerate(frames):
        try:
            width, height, rgb = screen.decode_frame(frame)
        except screen.ScreenError as exc:
            print(f"  frame {index}: {exc}")
            bad += 1
            continue
        if (width, height) != (screen.WIDTH, screen.HEIGHT):
            print(f"  frame {index}: {width}x{height}, not the Apex 5's screen")
            bad += 1
        if screen.encode_frame(rgb, width, height) != frame:
            print(f"  frame {index}: does not survive a round trip")
            bad += 1
    print(f"{len(frames)} frame(s), {len(data)} bytes: "
          f"{'ok' if not bad else f'{bad} problem(s)'}")
    return 1 if bad else 0


def do_preview(args):
    Image, _, _ = need_pillow("preview")
    frames = screen.split_frames(open(args.file, "rb").read())
    chosen = frames if args.frame is None else [frames[args.frame]]
    sheet = Image.new("RGB", (screen.WIDTH, screen.HEIGHT * len(chosen)))
    for row, frame in enumerate(chosen):
        width, height, rgb = screen.decode_frame(frame)
        sheet.paste(Image.frombytes("RGB", (width, height), rgb), (0, row * height))
    sheet.save(args.out)
    print(f"wrote {args.out} ({len(chosen)} frame(s))")
    return 0


def do_convert(args):
    frames, interval = frames_from_image(args.image, args.mode)
    with open(args.out, "wb") as fh:
        fh.write(screen.join_frames(frames))
    print(f"wrote {args.out}: {len(frames)} frame(s), "
          f"{len(frames) * screen.FRAME_LEN} bytes, interval {interval} ms")
    return 0


def do_probe(args):
    with open_pad(args) as ctrl:
        print("asking each envelope whether this pad knows command 208.")
        print("this announces a frame it never sends -- harmless, but not nothing; "
              "power-cycle or do a real upload afterwards")
        answered = []
        for dialect, bodies in screen.probe(ctrl, wait=args.wait):
            if screen.acked(bodies):
                answered.append(dialect)
                print(f"  {dialect:5s} ACK   {bodies[0][:10].hex(' ')}")
            elif bodies:
                print(f"  {dialect:5s} other traffic only "
                      f"({', '.join(b[:4].hex(' ') for b in bodies[:2])})")
            else:
                print(f"  {dialect:5s} silence")
    if answered:
        print(f"\nthe pad answers 208 in: {', '.join(answered)}")
        print(f"try:  tools/flydigi-screen show IMAGE --dialect {answered[0]}"
              if answered[0] != screen.DEFAULT_DIALECT
              else "try:  tools/flydigi-screen show IMAGE")
    else:
        print("\nno envelope got an answer. On an Apex 5 that is the expected "
              "result rather than a failure -- Space Station uploads to this pad "
              "through the firmware console, not over HID. See flydigi/screen.py.")
    return 0


def do_status(args):
    # Passive inspection remains available when command 4 is unanswered.
    # All screen mutations go through the UID-bound opener above.
    with registry.open_pad(args.device) as ctrl:
        identity.require_capability(ctrl, "screen")
        status = screen.read_screen_status(ctrl, wait=args.wait)
    print(f"display          {'shows your picture' if status['always_on'] else 'dark when idle'}"
          f"{'' if status['always_on_usable'] else '   (not supported)'}")
    print(f"status bar       {'always on' if status['status_bar_always_on'] else 'auto'}"
          f"{'' if status['status_bar_usable'] else '   (not supported)'}")
    return 0


def screen_setting(args, name, value):
    ctrl, selected = registry.open_verified_legacy(args.device, capability="screen")
    with ctrl:
        result = set_setting(SettingChange(selected["uid"], name, value),
                             LegacySettings(ctrl, wait=args.wait))
    if not result.confirmed:
        raise settings.SettingsError("screen setting unconfirmed by controller readback")


def do_power(args):
    """`on` keeps the picture up; `off` lets the panel go dark.

    Named for what you see, not for the wire: the bit behind this is the SDK's
    `OffScreen`, and setting it is what keeps the display *on*.
    """
    on = args.command == "on"
    screen_setting(args, "always_on", on)
    print("display keeps your picture up" if on else
          "display dark when idle -- the logo button wakes the status view briefly")
    return 0


def do_statusbar(args):
    screen_setting(args, "status_bar_always_on", args.state == "on")
    print(f"status bar {'always on' if args.state == 'on' else 'auto'}")
    return 0


def do_test(args):
    with open_pad(args) as ctrl:
        if args.colour == "off":
            ok = screen.test_screen(ctrl, False, faithful=args.faithful, wait=args.wait)
            print("sent -- but on a wired Apex 5 this ACKs without clearing anything.\n"
                  "If the pad is still flooded, its own power switch is the way out."
                  if ok else "no reply")
            return 0 if ok else 1
        colour = parse_colour(args.colour)
        print("this floods the RGB LEDs as well as the screen, and `test off` was "
              "not observed to undo it -- you will need the pad's power switch")
        ok = screen.test_screen(ctrl, True, colour, faithful=args.faithful, wait=args.wait)
        print(f"screen flooded with #{colour[0]:02x}{colour[1]:02x}{colour[2]:02x}"
              if ok else "no reply -- try --faithful for Flydigi's own byte layout")
        return 0 if ok else 1


def upload(args, frames, interval):
    if getattr(args, "experimental_apex6", False):
        return upload_apex6(args, frames, interval)
    frames = screen_ota.validate_frames(frames, interval)
    print(f"{len(frames)} frame(s), {len(frames) * screen.FRAME_LEN} bytes, "
          f"{interval} ms per frame")
    if args.via == "hid":
        return upload_over_hid(args, frames, interval)
    return upload_over_serial(args, frames, interval)


def upload_apex6(args, frames, interval):
    """Shared image preparation with UUID-bound GPA6 entry and serial upload."""
    if args.via != "serial" or args.i_know:
        raise ValueError("Apex 6 requires serial upload over a verified wired connection")
    if (args.device is None) == (args.port is None) or args.device == "" or args.port == "":
        raise ValueError("Apex 6 requires either --device SELECTOR or an explicit recovery --port")
    frames = gpa6_screen.validate_frames(frames, interval)
    print(f"{len(frames)} frame(s), {len(frames) * screen.FRAME_LEN} bytes, {interval} ms per frame")
    print("This replaces the stored screen image; image read-back/automatic rollback is unavailable.")
    ctrl = None
    try:
        uid = None
        if args.device:
            ctrl, target = registry.open_apex6(args.device)
            uid = target.uid
        base = gpa6_screen.upload_picture(ctrl, frames, interval,
            restore_default=args.restore_default, progress=report_progress,
            expected_uid=uid, port=args.port)
    finally:
        if ctrl is not None:
            ctrl.close()
    print(f"Picture reset acknowledged at {base:#010x}. Allow the screen to sync and the controller "
          "to restart before disconnecting it (about 15 seconds on Apex 5).")
    return 0


def upload_over_hid(args, frames, interval):
    """The SDK's picture family. Inert on an Apex 5 -- see flydigi/screen.py.

    Kept to preserve the negative result and the legacy SDK protocol probe.
    """
    period = screen.period_from_interval(interval)
    print(f"over HID, period {period}. On an Apex 5 this ACKs every packet and "
          "changes nothing; the serial path is the one that works")
    try:
        with open_pad(args) as ctrl:
            screen.upload(ctrl, frames, period=period, dialect=args.dialect,
                          wait=args.wait, progress=report_progress)
    except screen.ScreenError as exc:
        print()
        sys.exit(f"error: {exc}")
    print("done")
    return 0


def upload_over_serial(args, frames, interval):
    """Space Station's own route: command 31, then UART OTA to the screen chip."""
    port = args.port
    if port is not None and args.device is not None:
        raise ValueError("recovery --port cannot also select a controller with --device")
    if port is None:
        with open_pad(args) as pad:
            # The one check worth an exchange before a six-minute upload. Measured
            # on the dongle: the pad takes command 31 and switches over, and
            # nothing appears on the PC -- the dongle does not relay the
            # bootloader's CDC device and has no idea there is one. What is left is
            # a pad in upgrade mode, a timeout for a diagnosis, and the power
            # switch for a fix.
            if not args.i_know:
                info = motion.read_info(pad)
                if info is None:
                    sys.exit("error: the pad did not answer a device-info request, "
                             "so whether it is wired could not be established. "
                             "Pass --i-know to send command 31 anyway.")
                if info.get("connect_type") != "wired":
                    sys.exit("error: the pad is on the dongle. It will take command "
                             "31 and switch its screen chip into upgrade mode, and "
                             "then nothing reaches the PC -- the dongle does not "
                             "relay the bootloader's serial device. That strands "
                             "the pad until you power-cycle it at its own switch. "
                             "Plug it in, or pass --i-know to do it anyway.")
            print("switching the screen chip into upgrade mode (command 31) -- a "
                  "bootloader serial interface should appear alongside the pad")
            try:
                screen_ota.enter_upgrade_mode(pad)
            except device.DeviceNotFound as exc:
                sys.exit(f"error: {exc}")
        time.sleep(screen_ota.SWITCH_SETTLE)
        try:
            port = screen_ota.wait_for_port()
        except screen_ota.OtaError as exc:
            sys.exit(f"error: {exc}")
        print(f"found it on {port}")
    try:
        with screen_ota.open_bootloader(port) as link:
            base = screen_ota.upload(link, frames, interval_ms=interval,
                                     restore_default=args.restore_default,
                                     progress=report_progress)
    except (screen_ota.OtaError, OSError) as exc:
        print()
        print(f"error: {exc}")
        print(f"the pad may still be in upgrade mode -- retry with --port {port}, "
              "or power-cycle it at its own switch")
        return 1
    print(f"written at {base:#010x}. The screen syncs for about 15 seconds and "
          "then reboots itself -- do not turn the pad off until it does.")
    return 0


def do_show(args):
    frames, _interval = frames_from_image(args.image, args.mode, limit=1)
    return upload(args, frames, 100)


def do_animate(args):
    limit = gpa6_screen.MAX_FRAMES + 1 if args.experimental_apex6 else 256
    frames, interval = frames_from_image(args.image, args.mode, limit=limit)
    if args.interval is not None:
        interval = args.interval
    return upload(args, frames, interval)


def do_send(args):
    """Upload a .bin as it stands -- Flydigi's own default images included."""
    with open(args.file, "rb") as stream:
        frames = screen.split_frames(stream.read())
    return upload(args, frames, 100 if args.interval is None else args.interval)


def command(argv, context):
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    # Shared options, attached to the subcommands that use them rather than to
    # the top level, so they can be typed where they read: `... test ff8000
    # --wait 1`, not `... --wait 1 test ff8000`.
    pad = argparse.ArgumentParser(add_help=False)
    pad.add_argument("--wait", type=float, default=0.5,
                     help="seconds to wait for each reply (default 0.5)")
    registry.add_device_argument(pad)
    sending = argparse.ArgumentParser(add_help=False, parents=[pad])
    sending.add_argument("--via", choices=("serial", "hid"), default="serial",
                         help="serial is Space Station's own route and the one "
                              "that works on an Apex 5; hid is for other pads")
    sending.add_argument("--port", help="skip the mode switch; the pad is already "
                                        "in upgrade mode on this tty")
    sending.add_argument("--i-know", action="store_true",
                         help="send command 31 without checking for a cable. "
                              "Measured on the dongle: the pad switches to "
                              "upgrade mode and nothing reaches the PC, so this "
                              "strands it until it is power-cycled")
    sending.add_argument("--restore-default", action="store_true",
                         help="tell the screen chip this is the factory image")
    sending.add_argument("--experimental-apex6", action="store_true",
                         help="upload to a wired Apex 6 using --device, or recover with --port")
    sending.add_argument("--dialect", choices=sorted(screen.DIALECTS),
                         default=screen.DEFAULT_DIALECT,
                         help="--via hid only: packet envelope, as reported by `probe`")

    p = sub.add_parser("check", help="verify a .bin round-trips through our codec")
    p.add_argument("file")
    register(p, do_check, Effect.OFFLINE)

    p = sub.add_parser("preview", help="render a .bin back to a PNG")
    p.add_argument("file")
    p.add_argument("out")
    p.add_argument("--frame", type=int, help="one frame instead of all of them")
    register(p, do_preview, Effect.FILE)

    p = sub.add_parser("convert", help="turn an image into a .bin, without a pad")
    p.add_argument("image")
    p.add_argument("out")
    p.add_argument("--mode", choices=("fill", "fit", "stretch"), default="fill")
    register(p, do_convert, Effect.FILE)

    p = sub.add_parser("probe", parents=[pad],
                       help="does this pad know the upload commands?")
    register(p, do_probe, Effect.WRITE)

    p = sub.add_parser("status", parents=[pad],
                       help="what the screen reports about itself")
    register(p, do_status, Effect.INSPECT)

    p = sub.add_parser("on", parents=[pad],
                       help="keep your picture on screen while the pad idles")
    register(p, do_power, Effect.WRITE)
    p = sub.add_parser("off", parents=[pad],
                       help="let the panel go dark -- a real blank, which Space "
                            "Station does not offer")
    register(p, do_power, Effect.WRITE)

    p = sub.add_parser("statusbar", parents=[pad],
                       help="keep the status bar up, or let it time out")
    p.add_argument("state", choices=("on", "off"))
    register(p, do_statusbar, Effect.WRITE)

    p = sub.add_parser("test", parents=[pad], help="flood the screen with a colour")
    p.add_argument("colour", help="rrggbb, or 'off'")
    p.add_argument("--faithful", action="store_true",
                   help="Flydigi's own byte layout, which disagrees with itself")
    register(p, do_test, Effect.WRITE)

    p = sub.add_parser("show", parents=[sending], help="upload one image")
    p.add_argument("image")
    p.add_argument("--mode", choices=("fill", "fit", "stretch"), default="fill")
    register(p, do_show, Effect.WRITE)

    p = sub.add_parser("animate", parents=[sending],
                       help="upload every frame of a GIF")
    p.add_argument("image")
    p.add_argument("--mode", choices=("fill", "fit", "stretch"), default="fill")
    p.add_argument("--interval", type=int, help="milliseconds per frame")
    register(p, do_animate, Effect.WRITE)

    p = sub.add_parser("send", parents=[sending], help="upload a .bin unchanged")
    p.add_argument("file")
    p.add_argument("--interval", type=int, help="milliseconds per frame")
    register(p, do_send, Effect.WRITE)

    args = parser.parse_args(argv)
    resolve(parser, args)
    try:
        return args.handler(args)
    except (ValueError, OSError, settings.SettingsError, screen.ScreenError, screen_ota.OtaError,
            identity.WrongDevice, device.DeviceNotFound, device.DeviceBusy) as exc:
        print(f"error: {exc}", file=sys.stderr)
        if getattr(args, "experimental_apex6", False):
            print("If the screen is already in upgrade mode, retry the complete image with "
                  "--experimental-apex6 --port /dev/ttyACM…; otherwise reconnect by cable.", file=sys.stderr)
        return 1


def main(argv=None, context=None) -> int:
    return run(argv, context, command)
