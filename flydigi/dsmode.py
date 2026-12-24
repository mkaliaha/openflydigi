# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""DualSense mode as something a switch can turn on and off.

The relay itself is `tools/flydigi-ds5`; this is what a caller needs to
know around it -- whether the machine can run it, whether it is running, and how
to start and stop it. `tools/apex5-setup` and the desktop app share it, the way
they share `flydigi.host.environment`.

**It is a switch, not a per-game route.** Tiers 1-3 need per-game data, which is
why the gamelist exists and why the daemon picks a route per game. This tier
needs none: it presents a DualSense, and any DS5-aware game gets it, including
games Flydigi has never heard of. Each physical pad has its own control,
and `flydigi/prefs.py` no longer offers "ps5" as a per-game choice.

**Privilege.** The user relay requests one local attachment from the isolated
host helper. Only masking keeps that helper alive to restrict and restore the
selected device nodes. Closing the stream returns the port to VDEV_ST_NULL.

That is also why there is no unit and no standing polkit rule. An unattended
attach would mean granting the desktop session permanent permission to emulate
USB devices, which is a local privilege-escalation primitive -- one of those
devices is a keyboard. A user-driven switch costs one authentication and grants
nothing lasting.
"""
from contextlib import ExitStack, contextmanager
import fcntl
import os
import select
import shlex
import signal
import subprocess

from . import ds5_session, pad_mask, usbip
from .host import commands, environment, privilege
from .ds5_usbip import feature_reports

ROOT = environment.ROOT
RELAY = os.path.join(ROOT, "tools", commands.RELAY)

# Where the relay's own output goes. State rather than cache or config: it is
# reproducible only by running the thing again, and it is what a failure has to
# be read out of.
LOG_PATH = os.path.join(
    os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
    "flydigi", "ds5-relay.log")

# Set both SDL hints for the physical gamepad IDs. SDL2 uses the
# GAMECONTROLLER name and SDL3 uses JOYSTICK. The filter applies to every
# matching physical controller. Virtual Sony devices use a different VID/PID.
IGNORE_VALUE = ",".join(ds5_session.LEGACY.products)
IGNORE_VARS = ("SDL_GAMECONTROLLER_IGNORE_DEVICES",   # SDL2
               "SDL_JOYSTICK_IGNORE_DEVICES")         # SDL3


def ignore_devices(route=ds5_session.LEGACY):
    value = ",".join(route.products)
    return " ".join(f"{var}={value}" for var in IGNORE_VARS)


IGNORE_DEVICES = ignore_devices()

STOP_GRACE = 5.0


def log_path(device):
    if not ds5_session.full_selector(device):
        raise ValueError("A relay log needs a full controller UUID")
    return os.path.join(os.path.dirname(LOG_PATH), f"ds5-relay-{device[4:].lower()}.log")


@contextmanager
def attached(server, args, log, *, route=ds5_session.LEGACY):
    """Resolve the target before prompting, then claim it before serving USB."""
    selector = ds5_session.target(args.device, route=route)
    hide = getattr(args, "hide_physical", False)
    with ExitStack() as cleanup:
        stream, port, channel = cleanup.enter_context(privilege.attachment(hide, args.desktop_log))
        log(f"virtual DualSense attached on vhci port {port}")
        with ds5_session.claim(selector, route=route, logged=args.desktop_log, hide_physical=hide) as publish:
            # Close the server, restore the mask and reap its helper before
            # allowing another session to claim the same physical controller.
            with cleanup.pop_all() as session:
                mask = pad_mask.PhysicalMask(channel, log) if hide else None
                if mask:
                    mask.changed = publish
                    session.callback(mask.restore)
                session.callback(server.detach)
                server.attach(stream, port)
                server.device.features = feature_reports(selector)
                server.start()
                yield selector, publish, mask


def relay_argv(haptics=True, motors=True, quiet=True, extra=(), device=None,
               route=ds5_session.LEGACY, hide_physical=False, fusion_triggers=False, adjustable_triggers=False):
    """The relay's own command line, without the escalation in front of it."""
    argv = [RELAY]
    route.validate(device, fusion_triggers=fusion_triggers, adjustable_triggers=adjustable_triggers)
    if device is not None:
        argv += ["--device", device]
    argv.extend(route.arguments)
    if fusion_triggers:
        argv.append("--fusion-triggers")
    if adjustable_triggers:
        argv.append("--adjustable-triggers")
    if hide_physical:
        if not device:
            raise ValueError("Physical masking needs a selected controller")
        argv.append("--hide-physical")
    if haptics:
        argv.append("--haptics")
    if motors:
        argv.append("--motors")
    if quiet:
        argv.append("--quiet")
    return argv + list(extra)


def start_argv(**kwargs):
    """Run the user relay on the host. It requests authorization after parsing."""
    # In an AppImage, RELAY already points inside the desktop's mount.
    # Its shebang selects host Python and the desktop stops relays before exit.
    return environment.on_host(*relay_argv(**kwargs))


def attach_args(device, route):
    return ["--attach", "--device", device, *route.arguments]


def attach_command(device, route):
    """Command to paste in a host terminal, using this installation."""
    launcher = [environment.APPIMAGE, commands.RELAY] if environment.APPIMAGE else [RELAY]
    return shlex.join([*launcher, *attach_args(device, route)])


def restart_controller(device, pid, route, *, motors, fusion_triggers=False, adjustable_triggers=False):
    """Run the replacement on the host. Only the proxy takes the log lock."""
    argv = start_argv(device=device, route=route, motors=motors, fusion_triggers=fusion_triggers,
                      adjustable_triggers=adjustable_triggers, haptics=False,
                      extra=("--attach", "--replace", str(pid), "--desktop-log"))
    with open(log_path(device), "a") as log:
        return subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT)


_DEFAULT_LOG = object()


def start(log=_DEFAULT_LOG, **kwargs):
    """Start the user relay. Returns the Popen.

    Output goes to a file rather than a pipe, and that is not a detail. The
    relay runs for a whole play session and prints a status line every ten
    seconds; a pipe nobody drains fills at about 4 kB and blocks the writer,
    which here is the process serving USB URBs on a 4 ms deadline. A file needs
    no reader while the window is hidden in the tray.

    Truncated per run, so nothing reads a previous session's last words as this
    one's. The caller opens the log and passes it to the user relay.

    The caller keeps the handle to notice an early exit -- a cancelled
    authentication, no pad, no free vhci port -- but must not use it to answer
    "is DS mode on": the process it holds may be a `host-spawn` wrapper rather
    than the relay itself. The live session record identifies the relay.
    """
    device = kwargs.get("device")
    if log is _DEFAULT_LOG:
        log = log_path(device) if device else LOG_PATH
    if device and log == log_path(device):
        kwargs["extra"] = [*kwargs.get("extra", ()), "--desktop-log"]
    argv = start_argv(**kwargs)
    if log:
        os.makedirs(os.path.dirname(log), exist_ok=True)
        handle = open(log, "a")
        try:
            # Two windows may request the same pad while polkit is still open.
            # stdout keeps the lock alive across exec.
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise OSError("A relay is already starting or running for this pad") from None
            handle.truncate(0)
            return subprocess.Popen(argv, stdout=handle,
                                    stderr=subprocess.STDOUT)
        finally:
            handle.close()
    return subprocess.Popen(argv)


def tail(count=40, log=LOG_PATH):
    """The last lines the relay wrote, oldest first. [] when it has not run.

    Small enough to read whole: the file is truncated at every start and the
    relay writes a few lines a minute.
    """
    try:
        with open(log) as handle:
            lines = handle.read().splitlines()
    except OSError:
        return []
    return [line for line in lines if line.strip()][-count:]


def stop_pad(device, grace=STOP_GRACE):
    """Signal the current relay owner of this UUID. Pin the PID across the wait."""
    session = ds5_session.current(device)
    if not session.get("usb"):
        return True

    def selected():
        current = ds5_session.current(device)
        return (current.get("pid"), current.get("start")) == (session["pid"], session["start"])

    return _stop(session["pid"], selected, grace)


def stop_controller(device, pid):
    """Replace only the desktop client shown when the user chose Apply."""
    def selected():
        current = ds5_session.current(device)
        return current.get("restartable") and current.get("client_pid") == pid

    if not _stop(pid, selected, STOP_GRACE, replacing=True):
        raise RuntimeError("The controller client did not stop.")


def _stop(pid, selected, grace, *, replacing=False):
    try:
        fd = os.pidfd_open(pid)
        try:
            if not selected():
                raise ProcessLookupError
            signal.pidfd_send_signal(fd, signal.SIGTERM)
            poll = select.poll()
            poll.register(fd, select.POLLIN)
            return bool(poll.poll(int(grace * 1000)))
        finally:
            os.close(fd)
    except ProcessLookupError:
        if replacing:
            raise ValueError("The controller client changed. Refresh and try again.") from None
        return True
    except OSError:
        return False


def state(device, *, sessions=None):
    """Read the selected UUID's live USB session."""
    session = ds5_session.current(device) if sessions is None else sessions.get(device.lower(), {})
    running = bool(session.get("usb"))
    return {
        **(ds5_session.public_status(session) if running else {}),
        "available": usbip.module_available(),
        "loaded": usbip.module_loaded(),
        "running": running,
        "relay": RELAY,
    }
