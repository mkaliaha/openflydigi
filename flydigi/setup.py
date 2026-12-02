# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""System integration: the systemd unit, the udev rules, and what is missing.

`tools/apex5-setup` and the desktop app both read their state from `checks()`,
so the CLI and the app cannot disagree about whether a machine is set up.

Two boundaries run through this file.

**Privilege.** Everything except the udev rules is unprivileged: the unit lives
in ~/.config/systemd/user and `systemctl --user` needs no root at all. Only
writing into /etc does, so that is one idempotent action behind one
authentication prompt rather than a series of them.

**The container.** The app runs in the `apex-dev` distrobox; the daemon must
not. It has to see the host's process table to notice a game starting, and a
Flatpak build -- the shipping target -- gets its own PID namespace and never
will. Today that split is free, because distrobox shares /run/user with the
host: `systemctl --user` inside the container drives the *host's* user manager,
and the service it starts runs in the host's mount namespace. Verified by
starting a transient unit from inside the container and comparing its
/proc/<pid>/ns/mnt to the host's -- they match, and differ from the container's.

The udev half has no such luck. There is no system bus inside the container, so
pkexec cannot reach polkit from in there; `escalation()` routes around it with
host-spawn, which does land on the host.

Starting at login and running now are deliberately separate, because systemd
separates them: `enable` is the login switch, `start` is the button.
"""
import collections
import glob
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile

from . import device, helper_install, host_client, identity, registry, usbip

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SERVICE = "flydigid.service"
UNIT_DIR = os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
    "systemd", "user")
UNIT_PATH = os.path.join(UNIT_DIR, SERVICE)

# Must match QGuiApplication.setDesktopFileName in gui/main.py, or the window
# is not associated with its launcher and appears under a generic icon.
DESKTOP_NAME = "openflydigi.desktop"
DESKTOP_DIR = os.path.join(
    os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"),
    "applications")
DESKTOP_PATH = os.path.join(DESKTOP_DIR, DESKTOP_NAME)

# The name the entry shipped under before the app was called OpenFlydigi.
# Installing removes it, for the same reason STALE_RULES exists below: two
# entries in the menu, both starting the same window, is worse than one.
STALE_DESKTOP = os.path.join(DESKTOP_DIR, "flydigi-apex5.desktop")

# 72, not 99. TAG+="uaccess" only sets a tag; systemd's 73-seat-late.rules is
# what acts on it, so a file numbered above 73 tags devices nobody will look at
# again. These rules were 99- and silently did nothing.
RULES_NAME = "72-flydigi-apex5.rules"
RULES_SOURCE = os.path.join(ROOT, "udev", RULES_NAME)
RULES_TARGET = os.path.join("/etc/udev/rules.d", RULES_NAME)

# The name it shipped under before. Installing removes it, or the two would
# both be present and only one of them would mean anything.
STALE_RULES = os.path.join("/etc/udev/rules.d", "99-flydigi-apex5.rules")

HELPER_SERVICE = "openflydigi-host.service"
HELPER_UNIT = Path(UNIT_DIR) / HELPER_SERVICE
ACTIVATION = Path(DESKTOP_DIR).parent / "dbus-1/services" / (host_client.NAME + ".service")
HELPER_UPDATE = "Reinstall the host helper from Setup or run tools/apex5-setup install-unit."
DAEMON = helper_install.CURRENT / "tools/flydigid"
HELPER = helper_install.CURRENT / "tools/openflydigi-host"
SETUP_CLI = os.path.join(ROOT, "tools", "apex5-setup")

# Where a host interpreter might be. Deliberately not sys.executable: the unit
# runs on the host while this module may be imported inside the container or a
# venv. The host helper uses the host distribution's PyGObject.
# Not a single hardcoded path either -- /usr/bin/python3 is a Fedora fact, not
# a Linux one, and a unit naming an interpreter that is not there fails at
# start with nothing on screen to say why.
HOST_PYTHON_CANDIDATES = ("/usr/bin/python3", "/usr/local/bin/python3",
                          "/bin/python3")

# state values
OK = "ok"
FAIL = "fail"
SKIP = "skip"
UNKNOWN = "unknown"

Check = collections.namedtuple("Check", "id label state detail fix")


# --------------------------------------------------------------------------
# environment

def is_flatpak():
    return bool(os.environ.get("FLATPAK_ID")) or os.path.exists("/.flatpak-info")


def is_container():
    """True inside distrobox/toolbox/podman, which podman marks with this file."""
    return os.path.exists("/run/.containerenv") or os.path.exists("/.dockerenv")


HOST_ROOT = "/run/host"


def host_path(path):
    """Read-side translation for a host path when we are inside a container.

    The container has its own /etc, so reading /etc/udev/rules.d from the
    distrobox reported the rules missing while they were installed on the host
    all along -- and would have sent the app asking for root to fix nothing.
    Both distrobox and Flatpak mount the host root at /run/host.

    Writing needs no equivalent: install_rules() only ever runs on the host,
    under pkexec, where the plain path is the right one.
    """
    if (is_container() or is_flatpak()) and os.path.isdir(os.path.join(HOST_ROOT, "etc")):
        return os.path.join(HOST_ROOT, path.lstrip("/"))
    return path


def host_python():
    """An interpreter that exists on the host, checked rather than assumed.

    From inside a container the candidates are testable through /run/host, so
    this is a real check and not a guess. Falls back to whatever `python3`
    resolves to when running natively.
    """
    for candidate in HOST_PYTHON_CANDIDATES:
        if os.path.exists(host_path(candidate)):
            return candidate
    return shutil.which("python3") or HOST_PYTHON_CANDIDATES[0]


def container_name():
    """The distrobox we are inside, or None.

    podman writes it into /run/.containerenv, so the launcher does not have to
    be told which box the app lives in -- and does not silently keep pointing
    at one that has been renamed or replaced.
    """
    try:
        with open("/run/.containerenv") as fh:
            for line in fh:
                if line.startswith("name="):
                    return line.split("=", 1)[1].strip().strip('"') or None
    except OSError:
        return None
    return None


def escalation(*args):
    """argv that runs `apex5-setup <args>` as root, from wherever we are.

    Flatpak's --host spawn needs the Development portal permission, which is a
    hole worth avoiding; the app should prefer showing this command to running
    it when `is_flatpak()`.
    """
    return escalation_for(SETUP_CLI, *args)


def escalation_for(program, *args):
    """The same, for any program in this checkout.

    Split out for DualSense mode, whose privileged part is the relay itself
    rather than a setup step: it attaches to vhci as root and then drops back to
    the invoking user for the rest of its life. Routing that through
    `apex5-setup` would only add a process between the app and the thing it has
    to signal to stop.
    """
    cmd = ["pkexec", program, *args]
    if is_flatpak() and shutil.which("flatpak-spawn"):
        return ["flatpak-spawn", "--host", *cmd]
    if is_container():
        # Either will do; neither is guaranteed to be installed, and a plain
        # pkexec from in here fails with a bare "no polkit agent" that says
        # nothing about the real reason. The caller reports the manual
        # commands when the escalation cannot run at all.
        for helper in ("host-spawn", "distrobox-host-exec"):
            if shutil.which(helper):
                return [helper, *cmd]
    return cmd


# --------------------------------------------------------------------------
# systemd

def _systemctl(*args):
    """Run `systemctl --user ...`. Returns (rc, stdout); rc is None if absent.

    `systemctl --user is-system-running` reports "offline" from inside the
    container even though every operation below works there, so unit state is
    read per-unit and that summary is not consulted.
    """
    try:
        proc = subprocess.run(("systemctl", "--user") + args,
                              capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None, "Could not reach the systemd user manager"
    return proc.returncode, (proc.stdout or proc.stderr).strip()


def systemctl(*args):
    rc, detail = _systemctl(*args)
    if rc != 0:
        raise RuntimeError(f"systemctl --user {' '.join(args)}: {detail or 'failed'}")


def detector_state(query):
    rc, detail = _systemctl(query, SERVICE)
    if detail in ("active", "enabled"):
        return True
    if detail in ("inactive", "failed", "activating", "deactivating", "disabled"):
        return False
    raise RuntimeError(f"Could not read {SERVICE}: {detail or rc}")


def _unit_arg(value):
    value = str(value).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%').replace('$', '$$')
    return f'"{value}"'


def unit_text(python=None, daemon=None):
    """The game detector unit, using the installed runtime and host interpreter."""
    daemon = daemon or DAEMON
    python = python or host_python()
    return f"""# Generated by flydigi.setup -- edits are overwritten on reinstall.
[Unit]
Description=OpenFlydigi game auto mode
After=graphical-session.target

[Service]
Type=simple
ExecStart={_unit_arg(python)} {_unit_arg(daemon)}
# The supervisor asks each engine to shut down its own helpers.
KillMode=mixed
# The pad leaves the USB bus when it sleeps and the daemon tolerates its
# absence, so a restart here is for crashes, not for an unplugged controller.
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
"""


def helper_unit_text():
    return f"""# Generated by flydigi.setup
[Unit]
Description=OpenFlydigi host helper

[Service]
Type=dbus
BusName={host_client.NAME}
ExecStart={_unit_arg(host_python())} {_unit_arg(HELPER)}
"""


def activation_text():
    return f"""# Generated by flydigi.setup
[D-BUS Service]
Name={host_client.NAME}
Exec={shlex.quote(host_python())} {shlex.quote(str(HELPER))}
SystemdService={HELPER_SERVICE}
"""


def unit_installed():
    try:
        return (Path(UNIT_PATH).read_text() == unit_text()
                and HELPER_UNIT.read_text() == helper_unit_text()
                and ACTIVATION.read_text() == activation_text() and HELPER.is_file())
    except OSError:
        return False


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as temp:
        temp.write(content)
    os.replace(temp.name, path)


def _owned_files():
    if is_flatpak():
        raise RuntimeError("Run the OpenFlydigi host helper installer on the host.")
    for path in (Path(UNIT_PATH), HELPER_UNIT, ACTIVATION):
        if path.exists() and not path.read_text().startswith("# Generated by flydigi.setup"):
            raise RuntimeError(f"Use the installer or package manager that owns {path}.")


def install_unit():
    """Install on the host via the shared home and systemd user manager."""
    with helper_install.locked():
        _owned_files()
        if not HELPER_UNIT.exists():
            try:
                owner = host_client.info()
            except host_client.MissingHelper:
                pass
            else:
                raise RuntimeError(f"A host helper is already installed. {owner}")
        files = {Path(UNIT_PATH): unit_text(), HELPER_UNIT: helper_unit_text(),
                 ACTIVATION: activation_text()}
        before = {path: path.read_text() if path.exists() else None for path in files}
        try:
            with helper_install.install():
                for path, content in files.items():
                    _write(path, content)
                systemctl("daemon-reload")
                systemctl("restart", HELPER_SERVICE)
                host_client.info()
                # Restart an active legacy detector without changing enablement.
                systemctl("try-restart", SERVICE)
        except (OSError, RuntimeError):
            for path, content in before.items():
                if content is None:
                    path.unlink(missing_ok=True)
                else:
                    _write(path, content)
            _systemctl("daemon-reload")
            if before[HELPER_UNIT] is not None:
                _systemctl("restart", HELPER_SERVICE)
            else:
                _systemctl("stop", HELPER_SERVICE)
            raise
    return str(HELPER_UNIT)


def remove_unit():
    with helper_install.locked():
        _owned_files()
        previous = helper_install.runtime()
        if Path(UNIT_PATH).exists():
            systemctl("disable", "--now", SERVICE)
        ACTIVATION.unlink(missing_ok=True)
        if HELPER_UNIT.exists():
            systemctl("stop", HELPER_SERVICE)
        for path in (Path(UNIT_PATH), HELPER_UNIT):
            path.unlink(missing_ok=True)
        systemctl("daemon-reload")
        if previous:
            helper_install.CURRENT.unlink()
            shutil.rmtree(previous)


def is_enabled():
    """The detector's login preference, or None if the helper is unavailable."""
    try:
        return host_client.detection()[1]
    except host_client.HelperError:
        return None


def is_running():
    """Whether the detector is running, or None if the helper is unavailable."""
    try:
        return host_client.detection()[0]
    except host_client.HelperError:
        return None


def set_enabled(enabled):
    return host_client.set_login(enabled)


def set_running(running):
    return host_client.set_detection(running)


# --------------------------------------------------------------------------
# the launcher

def enter_command(box):
    """How the host re-enters this container, for the launcher's Exec line.

    distrobox and toolbox spell it differently and do not share a marker file
    worth trusting: this distrobox has /run/.toolboxenv too, because the image
    it is built from is a toolbox one. What distrobox does leave inside is its
    own helper, so that is what is asked about.
    """
    if shutil.which("distrobox-host-exec") or os.path.exists("/usr/bin/distrobox-enter"):
        return f"distrobox enter -n {box} --"
    return f"toolbox run -c {box}"


def desktop_exec():
    """The command the menu entry runs.

    The entry is written into the shared home but launched by the *host's*
    menu, so when the app lives in a container the command has to re-enter it.
    Entering does not reliably land in a particular directory, so the working
    directory is set explicitly rather than assumed.

    `python3` rather than an absolute path: this half runs inside the container
    (or natively), where PATH is the right answer and the host's interpreter is
    not. Quoted as one argument, which the desktop-entry spec allows; no inner
    double quotes, so nothing needs escaping.
    """
    box = container_name()
    inner = f"cd {ROOT} && exec python3 -m gui"
    if box:
        return f'{enter_command(box)} bash -lc "{inner}"'
    return f'bash -lc "{inner}"'


def desktop_text():
    """The menu entry, generated so it matches this checkout and this box."""
    box = container_name()
    comment = ("Configure a Flydigi controller"
               + (f" (runs in the {box} distrobox)" if box else ""))
    return f"""[Desktop Entry]
# Generated by flydigi.setup -- edits are overwritten on reinstall.
Type=Application
Name=OpenFlydigi
GenericName=Game Controller Settings
Comment={comment}
Exec={desktop_exec()}
Icon=input-gaming
Terminal=false
Categories=Settings;HardwareSettings;Qt;KDE;
Keywords=gamepad;controller;flydigi;apex;trigger;
StartupNotify=true
"""


def desktop_exec_line():
    """The installed entry's Exec line, or "" if there is no entry."""
    try:
        with open(DESKTOP_PATH) as fh:
            for line in fh:
                if line.startswith("Exec="):
                    return line[len("Exec="):].strip()
    except OSError:
        return ""
    return ""


def _named_container(exec_line):
    """The container an Exec line re-enters, or None if it enters none."""
    parts = exec_line.split()
    for flag in ("-n", "-c"):
        if flag in parts:
            index = parts.index(flag) + 1
            if index < len(parts):
                return parts[index]
    return None


def container_exists(name):
    """Whether a container by that name is still around.

    Unknown counts as present: if podman cannot be asked, saying the launcher
    is broken would be a guess, and a false alarm here sends someone to
    reinstall something that works.
    """
    try:
        proc = subprocess.run(("podman", "container", "exists", name),
                              capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return True
    return proc.returncode == 0


def desktop_installed():
    """Whether a menu entry is installed that would still start this checkout.

    Not a byte comparison against what this side would write. The entry differs
    by where it was written from -- inside the container it re-enters the box,
    on the host it does not -- and comparing exactly made the host report a
    perfectly good entry, written from the container, as out of date.

    But the box name is frozen into the entry when it is written, so it is also
    checked: rename or delete the distrobox and the launcher becomes an icon
    that does nothing, which nobody would connect to a container they renamed
    weeks earlier.
    """
    exec_line = desktop_exec_line()
    if not exec_line or ROOT not in exec_line:
        return False
    box = _named_container(exec_line)
    if box is None:
        return True
    here = container_name()
    if here is not None:
        # Inside a container we can answer without podman, which is not in here.
        return box == here
    return container_exists(box)


def desktop_target_runs_the_app():
    """Whether the command this would write can actually start the app.

    Installing the entry from the host, on a machine where the app only runs in
    the distrobox, would write a launcher pointing at a Python that cannot load
    Kirigami -- an icon that does nothing when clicked, with the reason only
    visible to someone who runs it from a terminal. Inside a container the
    entry re-enters that container by name, so it is right by construction.
    """
    if container_name():
        return True
    try:
        subprocess.run((shutil.which("python3") or host_python(),
                        "-c", "import PySide6"),
                       capture_output=True, timeout=30, check=True)
    except (OSError, subprocess.TimeoutExpired, subprocess.CalledProcessError):
        return False
    return True


def install_desktop():
    """Write the menu entry. Unprivileged, and lands in the shared home."""
    if not desktop_target_runs_the_app():
        raise RuntimeError(
            "not installing a launcher that would not start: this is the host, "
            "and its Python has no PySide6. Run this from inside the distrobox "
            "the app runs in, or from the app's own Setup page.")
    os.makedirs(DESKTOP_DIR, exist_ok=True)
    with open(DESKTOP_PATH, "w") as fh:
        fh.write(desktop_text())
    os.chmod(DESKTOP_PATH, 0o755)
    # The entry this one replaces. Unprivileged and in the same directory, so
    # unlike STALE_RULES it needs no escalation and can go here.
    if STALE_DESKTOP != DESKTOP_PATH:
        try:
            os.unlink(STALE_DESKTOP)
        except OSError:
            pass
    # Best effort: KDE notices the file on its own, but a stale mimeinfo cache
    # makes other launchers miss it.
    try:
        subprocess.run(("update-desktop-database", DESKTOP_DIR),
                       capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return DESKTOP_PATH


def remove_desktop():
    for path in (DESKTOP_PATH, STALE_DESKTOP):
        try:
            os.unlink(path)
        except OSError:
            pass


# --------------------------------------------------------------------------
# udev

def effective_rules(text):
    """The lines udev acts on -- comments and blank lines removed.

    Compared this way rather than byte-for-byte because the first thing a byte
    comparison did was report the live rules as stale when the only difference
    was an SPDX header added to the checkout afterwards. Sending someone to an
    authentication prompt to install a comment is how a checklist earns being
    ignored.
    """
    return [line.strip() for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def _rule_lines(path):
    try:
        with open(path) as fh:
            return effective_rules(fh.read())
    except OSError:
        return []


def rules_installed():
    """True when the installed rules do what this checkout's copy would."""
    expected = _rule_lines(RULES_SOURCE)
    return bool(expected) and _rule_lines(host_path(RULES_TARGET)) == expected


def install_rules():
    """Copy the rules into /etc and reload udev. Requires root."""
    with open(RULES_SOURCE, "rb") as fh:
        data = fh.read()
    os.makedirs(os.path.dirname(RULES_TARGET), exist_ok=True)
    with open(RULES_TARGET, "wb") as fh:
        fh.write(data)
    os.chmod(RULES_TARGET, 0o644)
    try:
        os.unlink(STALE_RULES)
    except OSError:
        pass
    for argv in (("udevadm", "control", "--reload"), ("udevadm", "trigger")):
        subprocess.run(argv, capture_output=True, timeout=60)
    return RULES_TARGET


# --------------------------------------------------------------------------
# live access -- what the rules are for, asked of the devices themselves

def _access(key, label, node):
    if not device.is_mock(node):
        try:
            fd = os.open(node, os.O_RDWR)
            os.close(fd)
        except PermissionError:
            return Check(key, label, FAIL, f"{node} needs read/write access", "install-rules")
        except OSError as exc:
            return Check(key, label, UNKNOWN, f"{node}: {exc.strerror}", None)
    return Check(key, label, OK, node, None)


def _screen_readiness(path, bootloader_ready):
    pad = registry.probe(path, registry.KIND_PAD, skip_busy=True)
    label = f"Screen upload · {pad.get('model') or path}"
    key = f"screen:{path}"
    if not pad.get("info"):
        return Check(key, label, UNKNOWN, f"{path}: {pad.get('error') or 'no controller info'}", None)
    if not (pad.get("features", {}).get("screen") or identity.can(pad["code"], "screen")):
        return Check(key, label, SKIP, f"{path}: no supported screen", None)
    if pad.get("connect_type") != "wired":
        return Check(key, label, SKIP, f"{path}: connect this controller by USB cable", None)
    if not bootloader_ready:
        return Check(key, label, FAIL, f"{path}: screen bootloader needs udev access", "install-rules")
    return Check(key, label, OK, f"{path}: wired controller and bootloader rules available", None)


def _dualsense_event_nodes():
    """Event nodes belonging to a DualSense, real or ours.

    The touchpad and motion nodes are the ones systemd leaves at root:input,
    and touchpad-click is reported on the touchpad node -- so an unreadable
    node here is a real, silent breakage rather than a cosmetic one.
    """
    nodes = []
    for path in sorted(glob.glob("/sys/class/input/event*")):
        try:
            with open(os.path.join(path, "device", "name")) as fh:
                name = fh.read().strip()
        except OSError:
            continue
        if name.startswith("Wireless Controller"):
            nodes.append(os.path.join("/dev/input", os.path.basename(path)))
    return nodes


# --------------------------------------------------------------------------
# the checklist

def _rules_check(expected, installed):
    if os.path.exists(host_path(STALE_RULES)):
        detail = "The obsolete 99- rules are still installed."
    elif expected and expected == installed:
        return Check("rules", "udev rules", OK, RULES_TARGET, None)
    elif installed:
        detail = "The installed copy differs from this checkout."
    else:
        detail = "The rules for controller, dock and bootloader access are missing."
    return Check("rules", "udev rules", FAIL, detail, "install-rules")


def checks():
    """Every requirement, in the order a person would fix them.

    A check is SKIP when the hardware it concerns is absent -- an unplugged pad
    is not a misconfigured system, and reporting it as a failure would train
    people to ignore the list.
    """
    out = []

    expected = _rule_lines(RULES_SOURCE)
    installed = _rule_lines(host_path(RULES_TARGET))
    # Older installs can already cover the screen tty while missing a pad PID.
    bootloader_ready = any(line in installed for line in expected
                           if 'ATTRS{idVendor}=="ffaa"' in line and 'ATTRS{idProduct}=="5555"' in line)
    for family, key, label in ((device.FAMILY_PAD, "hidraw", "Controller access"),
                               (device.FAMILY_DOCK, "dock", "Charging dock access")):
        nodes = list(device.find_nodes(family))
        if not nodes:
            out.append(Check(key, label, SKIP, "No device attached or awake", None))
            if family == device.FAMILY_PAD:
                out.append(Check("screen", "Screen uploads", SKIP,
                                 "Connect a screen-equipped controller by USB cable.", None))
        for path in nodes:
            name = device.hid_name(os.path.basename(path)) or path
            access = _access(f"{key}:{path}", f"{label} · {name}", path)
            out.append(access)
            if family == device.FAMILY_PAD and access.state == OK:
                out.append(_screen_readiness(path, bootloader_ready))

    label = "Legacy HID-only DualSense (/dev/uhid)"
    if os.path.exists("/dev/uhid"):
        out.append(_access("uhid", label, "/dev/uhid"))
    else:
        out.append(Check("uhid", label, FAIL, "Load the host uhid module for this route", None))

    # DualSense mode's own requirement. Not loading it here: the relay does
    # that as root at the moment the switch is turned on, so an unloaded module
    # is a normal resting state rather than something to fix in advance. A
    # kernel without one at all is worth saying, since nothing else here would
    # explain a switch that cannot be turned on.
    if usbip.module_loaded():
        out.append(Check("vhci", "USB DualSense (vhci-hcd)", OK,
                         "loaded", None))
    elif usbip.module_available():
        out.append(Check("vhci", "USB DualSense (vhci-hcd)", OK,
                         "in this kernel, not loaded -- DualSense mode loads "
                         "it when you turn it on", None))
    else:
        out.append(Check("vhci", "USB DualSense (vhci-hcd)", FAIL,
                         "Use a host kernel that provides vhci-hcd for USB DualSense", None))

    nodes = _dualsense_event_nodes()
    unreadable = [n for n in nodes if not os.access(n, os.R_OK)]
    if not nodes:
        out.append(Check("input", "DualSense input nodes", SKIP,
                         "no DualSense present -- checked when the relay runs", None))
    elif unreadable:
        out.append(Check("input", "DualSense input nodes", FAIL,
                         "unreadable: " + ", ".join(unreadable), "install-rules"))
    else:
        out.append(Check("input", "DualSense input nodes", OK,
                         f"{len(nodes)} readable", None))

    out.append(_rules_check(expected, installed))

    missing = False
    running = enabled = None
    local = (not is_flatpak() and HELPER_UNIT.is_file()
             and HELPER_UNIT.read_text().startswith("# Generated by flydigi.setup"))
    try:
        owner = host_client.info()
    except host_client.MissingHelper:
        missing = True
        present = local or os.path.exists(UNIT_PATH)
        out.append(Check("unit", "Host helper", FAIL if present else SKIP,
                         "Reinstall to upgrade the existing service." if present else
                         "Install the OpenFlydigi host helper to use game detection.",
                         None if is_flatpak() else "install-unit"))
    except host_client.HelperError as exc:
        out.append(Check("unit", "Host helper", FAIL, str(exc), "install-unit" if local else None))
    else:
        stale = local and not unit_installed()
        out.append(Check("unit", "Host helper", FAIL if stale else OK,
                         "Reinstall to refresh the service files." if stale else
                         f"API {host_client.VERSION}. {owner}", "install-unit" if local else None))
        try:
            running, enabled = host_client.detection()
        except host_client.HelperError as exc:
            out.append(Check("detection", "Apex 5 game detection", FAIL, str(exc), None))

    if desktop_installed():
        out.append(Check("desktop", "Menu entry", OK, DESKTOP_PATH, None))
    elif os.path.exists(DESKTOP_PATH):
        exec_line = desktop_exec_line()
        box = _named_container(exec_line)
        if box is not None and ROOT in exec_line:
            detail = (f"points at the '{box}' container, which is not there any "
                      f"more — reinstall it from where the app runs")
        else:
            detail = "points somewhere else — reinstall it from where the app runs"
        out.append(Check("desktop", "Menu entry", FAIL, detail, "install-desktop"))
    else:
        out.append(Check("desktop", "Menu entry", SKIP,
                         "not installed — start it from a terminal instead",
                         "install-desktop"))

    if enabled is None:
        out.append(Check("enabled", "Game detection at login", SKIP if missing else UNKNOWN,
                         "Helper required" if missing else "Status unavailable", None))
    else:
        out.append(Check("enabled", "Game detection at login", OK if enabled else SKIP,
                         "enabled" if enabled else "off", "enable"))

    if running is None:
        out.append(Check("running", "Game detection now", SKIP if missing else UNKNOWN,
                         "Helper required" if missing else "Status unavailable", None))
    else:
        out.append(Check("running", "Game detection now", OK if running else SKIP,
                         "active" if running else "stopped", "start"))

    return out


def ready():
    """True when nothing is failing. SKIP is a choice, not a fault."""
    results = checks()
    return bool(results) and all(c.state in (OK, SKIP) for c in results)
