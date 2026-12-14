# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""DualSense mode as something a switch can turn on and off.

The relay itself is `tools/flydigi-ds5-usbip`; this is what a caller needs to
know around it -- whether the machine can run it, whether it is running, and how
to start and stop it. `tools/apex5-setup` and the desktop app share it, the way
they share `flydigi.setup`.

**It is a switch, not a per-game route.** Tiers 1-3 need per-game data, which is
why the gamelist exists and why the daemon picks a route per game. This tier
needs none: it presents a DualSense, and any DS5-aware game gets it, including
games Flydigi has never heard of. Each physical pad has its own control,
and `flydigi/prefs.py` no longer offers "ps5" as a per-game choice.

**Privilege.** The relay starts through pkexec and attaches to vhci as root.
When physical masking is requested, a separate helper retains the privileges
to restrict and restore the selected device nodes. The relay drops back to the
invoking user before opening the pad or serving USB requests. The session can
stop it with SIGTERM. Closing the socket returns the vhci port to VDEV_ST_NULL.

That is also why there is no unit and no standing polkit rule. An unattended
attach would mean granting the desktop session permanent permission to emulate
USB devices, which is a local privilege-escalation primitive -- one of those
devices is a keyboard. A user-driven switch costs one authentication and grants
nothing lasting.
"""
from contextlib import ExitStack, contextmanager
import errno
import fcntl
import os
import select
import signal
import subprocess
import time

from . import ds5_session, pad_mask, setup, usbip
from .ds5_usbip import feature_reports

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELAY = os.path.join(ROOT, "tools", "flydigi-ds5-usbip")

# Where the relay's own output goes. State rather than cache or config: it is
# reproducible only by running the thing again, and it is what a failure has to
# be read out of.
LOG_PATH = os.path.join(
    os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
    "flydigi", "ds5-relay.log")

# Set both SDL hints for the physical gamepad IDs. SDL2 uses the
# GAMECONTROLLER name and SDL3 uses JOYSTICK. The filter applies to every
# matching physical controller. Virtual Sony devices use a different VID/PID.
IGNORE_VALUE = "0x37d7/0x2501"
IGNORE_VARS = ("SDL_GAMECONTROLLER_IGNORE_DEVICES",   # SDL2
               "SDL_JOYSTICK_IGNORE_DEVICES")         # SDL3


def ignore_devices(native=False):
    value = IGNORE_VALUE + ",0x37d7/0x2502" if native else IGNORE_VALUE
    return " ".join(f"{var}={value}" for var in IGNORE_VARS)


IGNORE_DEVICES = ignore_devices()

# Both USB/IP relays log host HID writes in `out` and USB audio transfers
# (including silence) in `iso_urbs`. `pad` and `drops` describe the physical
# controller connection. The virtual pad can stay attached across a drop.
STATUS_KEYS = ("reports", "evdev", "motion", "out", "iso_urbs", "loopback",
               "pad", "drops")

STOP_GRACE = 5.0


def drop_privileges():
    """Become the user who invoked pkexec again. Returns the uid, or None.

    Called by the relay once the attach is done. `setuid` from root sets the
    real, effective *and* saved uid, so this is one-way -- which is the point,
    and also what makes the process killable by the session that started it: a
    signal needs the sender's uid to match the target's real or saved uid, and
    a process that merely dropped its effective uid would keep root as the saved
    one and refuse the signal.
    """
    if os.geteuid() != 0:
        return None
    for name in ("PKEXEC_UID", "SUDO_UID"):
        raw = os.environ.get(name)
        if raw and raw.isdigit() and int(raw) != 0:
            uid = int(raw)
            break
    else:
        return None

    import pwd
    entry = pwd.getpwuid(uid)
    # initgroups before setgid before setuid: every one of them needs the
    # privilege the next one gives up, and doing them out of order leaves the
    # process in the invoker's uid with root's supplementary groups.
    os.initgroups(entry.pw_name, entry.pw_gid)
    os.setgid(entry.pw_gid)
    os.setuid(uid)
    os.environ["HOME"] = entry.pw_dir
    os.environ["USER"] = os.environ["LOGNAME"] = entry.pw_name
    return uid


def log_path(device):
    if not ds5_session.full_selector(device):
        raise ValueError("A relay log needs a full controller UUID")
    return os.path.join(os.path.dirname(LOG_PATH), f"ds5-relay-{device[4:].lower()}.log")


@contextmanager
def attached(server, args, log, *, native=False):
    """Attach while privileged, then bind the physical UUID before serving USB."""
    if not usbip.module_loaded() and not usbip.load_module():
        raise RuntimeError("vhci-hcd is not loaded and modprobe could not load it")
    with ExitStack() as cleanup:
        cleanup.callback(server.detach)
        port = server.attach(serve=False)
        log(f"virtual DualSense attached on vhci port {port}")
        hide = getattr(args, 'hide_physical', False)
        with pad_mask.mask_session(hide, log) as mask:
            if not args.stay_root:
                drop_privileges()
            selector = ds5_session.target(args.device)
            with ds5_session.claim(selector, native=native, motors=args.motors,
                                   logged=args.desktop_log, hide_physical=hide,
                                   fusion_triggers=getattr(args, "fusion_triggers", False)) as publish:
                # Once the UUID is ours, keep it through callback-thread
                # termination, socket shutdown and physical mask restoration.
                with ExitStack() as session:
                    if mask:
                        session.callback(mask.restore)
                        mask.changed = publish
                    session.callback(cleanup.close)
                    server.device.features = feature_reports(selector)
                    server.start()
                    yield selector, publish, mask


def relay_argv(haptics=True, motors=True, quiet=True, extra=(), device=None,
               native=False, hide_physical=False, fusion_triggers=False):
    """The relay's own command line, without the escalation in front of it."""
    argv = [RELAY]
    if device is not None:
        if not ds5_session.full_selector(device):
            raise ValueError("Choose an identified controller before starting DualSense mode")
        argv += ["--device", device]
    if native:
        if not device:
            raise ValueError("The experimental Apex 6 relay needs a selected controller")
        argv.append("--experimental-apex6")
    if fusion_triggers:
        if not native:
            raise ValueError("Shared Fusion triggers require the Apex 6 relay")
        argv.append("--fusion-triggers")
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
    """The full command the app runs: pkexec (or host-spawn) plus the relay."""
    return setup.escalation_for(*relay_argv(**kwargs))


RELAY_NAME = os.path.basename(RELAY).encode()


def _is_relay(cmdline):
    """Whether a /proc cmdline belongs to the relay itself.

    Not a substring test for the path, which was the first attempt and is
    wrong in both directions. It matches the `pkexec` in front of the relay --
    so the switch would report "on" while the password dialog was still up and
    nothing had been attached -- and it misses a relay started by a relative
    path, since the recorded name is then relative too.

    What is asked instead: the process is a Python interpreter, and one of its
    arguments is a file called `flydigi-ds5-usbip`. The interpreter is in
    argv[0] because a `#!/usr/bin/env python3` script is exec'd through env,
    which the interpreter then replaces -- so a wrapper carrying the same path
    as an argument never looks like this.
    """
    args = [a for a in cmdline.split(b"\0") if a]
    if len(args) < 2 or not os.path.basename(args[0]).startswith(b"python"):
        return False
    return any(os.path.basename(a) == RELAY_NAME for a in args[1:])


def running_pids():
    """Pids of relays running right now, ours or anyone's.

    Asked of /proc rather than remembered, so the answer survives the app being
    restarted while DS mode is on -- otherwise the switch would come back off
    with a virtual pad still attached, and no way to turn it off from the UI.

    A distrobox shares the host's pid namespace, so this sees the relay whether
    it was started from inside the container or on the host. A Flatpak build
    would not; that is one more thing DS mode will need if the app is ever
    packaged that way.
    """
    out = []
    mine = os.getpid()
    try:
        entries = os.listdir("/proc")
    except OSError:
        return out
    for entry in entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid == mine:
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as handle:
                cmdline = handle.read()
        except OSError:                       # exited, or not ours to read
            continue
        if _is_relay(cmdline):
            out.append(pid)
    return out


def running():
    return bool(running_pids())


def stop(pids=None, grace=STOP_GRACE):
    """Ask every running relay to stop, and make sure it did.

    SIGTERM rather than SIGKILL: the relay puts the pad's motors and triggers
    back on the way out, and killing it outright would leave whatever the game
    last wrote buzzing.
    """
    pids = list(running_pids() if pids is None else pids)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError as exc:
            # ESRCH: already gone. EPERM: still in its privileged phase, which
            # lasts milliseconds -- the wait below then reports the failure
            # rather than this raising out of a worker thread.
            if exc.errno not in (errno.ESRCH, errno.EPERM):
                raise
    deadline = time.monotonic() + grace
    while time.monotonic() < deadline:
        alive = [p for p in pids if _alive(p)]
        if not alive:
            return True
        time.sleep(0.1)
    for pid in [p for p in pids if _alive(p)]:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    return not any(_alive(p) for p in pids)


def _alive(pid):
    """Whether a pid is a process that has not exited yet.

    Read out of /proc rather than tested with `kill(pid, 0)`, because a zombie
    answers that signal: a relay started by this process exits, stays in the
    table until it is reaped, and `kill(pid, 0)` keeps saying yes. That made
    `stop()` wait out its whole grace period and then SIGKILL something that had
    been dead for five seconds. Permission does not enter into it either, which
    matters while the relay is still in its privileged phase.
    """
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:
            # The command name is in parentheses and may contain spaces, so the
            # state field is found by splitting after the LAST ')'.
            fields = handle.read().rsplit(b")", 1)[1].split()
    except (OSError, IndexError):
        return False
    return bool(fields) and fields[0] not in (b"Z", b"X")


_DEFAULT_LOG = object()


def start(log=_DEFAULT_LOG, **kwargs):
    """Start the relay, escalating first. Returns the Popen.

    Output goes to a file rather than a pipe, and that is not a detail. The
    relay runs for a whole play session and prints a status line every ten
    seconds; a pipe nobody drains fills at about 4 kB and blocks the writer,
    which here is the process serving USB URBs on a 4 ms deadline. A file needs
    no reader alive at all, which also means the app can quit without taking the
    pad away from a running game.

    Truncated per run, so nothing reads a previous session's last words as this
    one's. The file is opened by the caller and inherited, so it keeps being
    written after the relay drops back to the invoking user.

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
            # stdout keeps the lock alive across exec and privilege drop.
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


def latest_status(log=LOG_PATH):
    """The most recent counters the relay reported, or {}."""
    for line in reversed(tail(log=log)):
        parsed = parse_status(line)
        if parsed:
            return parsed
    return {}


def parse_status(line):
    """`key=value` pairs out of one of the relay's status lines.

    Returns {} for the lines that carry none, so a caller can feed it every line
    the relay prints without deciding first which kind it is.
    """
    out = {}
    for token in line.replace(",", " ").split():
        key, sep, value = token.partition("=")
        if sep and key in STATUS_KEYS:
            try:
                out[key] = int(value)
            except ValueError:
                pass
    return out


def stop_pad(device, grace=STOP_GRACE, *, include_hid=False):
    """Signal the current relay owner of this UUID. Pin the PID across the wait."""
    session = ds5_session.current(device)
    if not (session.get("usb") or (include_hid and session.get("usb") is False)):
        return True
    pid = session["pid"]
    try:
        fd = os.pidfd_open(pid)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    try:
        current = ds5_session.current(device)
        if (current.get("pid"), current.get("start")) != (pid, session["start"]):
            return True
        signal.pidfd_send_signal(fd, signal.SIGTERM)
        poll = select.poll()
        poll.register(fd, select.POLLIN)
        return bool(poll.poll(int(grace * 1000)))
    except ProcessLookupError:
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


def state(device=None, *, sessions=None):
    """Read the selected UUID's live USB session, or all relay PIDs if omitted."""
    if device is None:
        pids = running_pids()
        details = {}
    else:
        session = ds5_session.current(device) if sessions is None else sessions.get(device, {})
        pids = [session["pid"]] if session.get("usb") else []
        details = {}
        if pids:
            details["motors"] = session["motors"]
            details["logged"] = session["logged"]
            details["hide_physical"] = session.get("hide_physical", False)
            details["fusion_triggers"] = session.get("fusion_triggers", False)
            details["masked"] = session.get("masked", False)
    return {
        **details,
        "available": usbip.module_available(),
        "loaded": usbip.module_loaded(),
        "running": bool(pids),
        "pids": pids,
        "relay": RELAY,
    }
