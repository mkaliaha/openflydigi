# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Shared setup checks and actions for the CLI and desktop app.

User services and the launcher live in the user's XDG directories.
Installing udev rules under /etc requires elevated privileges. For that
step, escalation_for() runs pkexec through an available host bridge in a
container, or directly when no bridge is selected.

Run the game daemon on the host so it can see game processes. A container
needs access to the host's user manager for systemctl --user to control
those services. Enabling the daemon starts it at login. Starting it runs
it now.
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
from .drivers import bus

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PACKAGE_ROOT = Path("/usr/libexec/openflydigi")
PACKAGED = Path(ROOT) == PACKAGE_ROOT
# An unrelated AppImage (e.g. the terminal) can also export APPIMAGE.
_appdir = os.environ.get("APPDIR")
APPIMAGE = None
if _appdir and Path(ROOT) == Path(_appdir) / PACKAGE_ROOT.relative_to("/"):
    APPIMAGE = os.environ.get("APPIMAGE") or str(Path(_appdir) / "AppRun")
PACKAGE_DESKTOP = "/usr/share/applications/openflydigi.desktop"


def require_source_install():
    if PACKAGED:
        raise RuntimeError("The host package manager owns this installation.")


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
HELPER_UPDATE = "Install the latest OpenFlydigi package." if PACKAGED else "Reinstall the host helper from Setup or run tools/apex5-setup install-unit."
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
    if APPIMAGE:
        action = {"apex5-setup": "setup", "flydigi-ds5-usbip": "relay"}[os.path.basename(program)]
        return [host_python(), "-I", os.path.join(ROOT, "host-action.py"), action, *args]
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


def helper_unit_text(python=None, helper=None):
    return f"""# Generated by flydigi.setup
[Unit]
Description=OpenFlydigi host helper

[Service]
Type=dbus
BusName={host_client.NAME}
ExecStart={_unit_arg(python or host_python())} {_unit_arg(helper or HELPER)}
"""


def activation_text(python=None, helper=None):
    return f"""# Generated by flydigi.setup
[D-BUS Service]
Name={host_client.NAME}
Exec={shlex.quote(python or host_python())} {shlex.quote(str(helper or HELPER))}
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


def _reload_activation():
    # A running dbus-broker may have started before the user's services
    # directory existed. Refresh its activation table after changing the file.
    address = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    bus = f"--address={address}" if address else "--user"
    proc = subprocess.run(["busctl", bus, "--timeout=5s", "call", "org.freedesktop.DBus",
                           "/org/freedesktop/DBus", "org.freedesktop.DBus", "ReloadConfig"],
                          capture_output=True, text=True)
    if proc.returncode:
        raise RuntimeError(f"Could not reload D-Bus service registrations: {proc.stderr.strip()}")


def install_unit():
    """Install on the host via the shared home and systemd user manager."""
    require_source_install()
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
                _reload_activation()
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
            try:
                _reload_activation()
            except (OSError, RuntimeError):
                pass
            if before[HELPER_UNIT] is not None:
                _systemctl("restart", HELPER_SERVICE)
            else:
                _systemctl("stop", HELPER_SERVICE)
            raise
    return str(HELPER_UNIT)


def remove_unit():
    require_source_install()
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
        _reload_activation()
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


def _desktop_command():
    """Quote the checkout for Bash, then encode one desktop Exec argument."""
    if APPIMAGE:
        inner = f"exec {shlex.quote(APPIMAGE)}"
        if os.environ.get("APPIMAGE") and not os.path.ismount(_appdir):
            inner += " --appimage-extract-and-run"
    else:
        inner = f"cd {shlex.quote(ROOT)} && exec python3 -m gui"
    # Desktop files decode backslashes before parsing quoted Exec arguments.
    # A literal percent must also survive desktop field-code expansion.
    escaped = "".join("\\" + c if c in '\\"$`' else c for c in inner)
    escaped = escaped.replace("\\", "\\\\").replace("%", "%%")
    escaped = escaped.replace("\n", "\\n").replace("\r", "\\r")
    return f'bash -lc "{escaped}"'


def desktop_exec():
    """Re-enter a named box before changing directory and launching the GUI."""
    if PACKAGED:
        return "/usr/bin/openflydigi"
    if APPIMAGE:
        return _desktop_command()
    box = container_name()
    command = _desktop_command()
    return f"{enter_command(box)} {command}" if box else command


def desktop_text(command=None):
    """The menu entry, generated so it matches this checkout and this box."""
    box = None if command or APPIMAGE else container_name()
    comment = ("Configure a Flydigi controller"
               + (f" (runs in the {box} distrobox)" if box else ""))
    return f"""[Desktop Entry]
# Generated by flydigi.setup -- edits are overwritten on reinstall.
Type=Application
Name=OpenFlydigi
GenericName=Game Controller Settings
Comment={comment}
Exec={command or desktop_exec()}
Icon=input-gaming
Terminal=false
Categories=Settings;HardwareSettings;Qt;KDE;
Keywords=gamepad;controller;flydigi;apex;trigger;
StartupNotify=true
"""


def desktop_entry_path():
    if PACKAGED and not os.path.lexists(DESKTOP_PATH):
        return PACKAGE_DESKTOP
    return DESKTOP_PATH


def desktop_exec_line():
    """The installed entry's Exec line, or "" if there is no entry."""
    try:
        with open(desktop_entry_path()) as fh:
            for line in fh:
                if line.startswith("Exec="):
                    return line[len("Exec="):].strip()
    except OSError:
        return ""
    return ""


def _named_container(exec_line):
    """The container an Exec line re-enters, or None if it enters none."""
    parts = exec_line.partition("bash -lc ")[0].split()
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
    """Match the checkout command independently of any container prefix.

    The host can also recognise a launcher written inside a named box.
    """
    exec_line = desktop_exec_line()
    if PACKAGED or APPIMAGE:
        return exec_line == desktop_exec()
    if not exec_line.endswith(_desktop_command()):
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
    """Check native PySide6 availability. Named boxes skip the import probe.

    This cannot verify the QML plugins or the launcher's login-shell PATH.
    """
    if APPIMAGE or container_name():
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
    require_source_install()
    if not desktop_target_runs_the_app():
        raise RuntimeError(
            "Cannot install the launcher because python3 could not import PySide6. "
            "Install the GUI dependencies here or run setup where the app runs.")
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
    require_source_install()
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


def installed_rules_path():
    if os.path.lexists(host_path(RULES_TARGET)):
        return RULES_TARGET
    for base in ("/run", "/usr/local/lib", "/usr/lib"):
        path = os.path.join(base, "udev/rules.d", RULES_NAME)
        if os.path.lexists(host_path(path)):
            return path
    return RULES_TARGET


def rules_installed():
    """True when the installed rules do what this checkout's copy would."""
    expected = _rule_lines(RULES_SOURCE)
    return bool(expected) and _rule_lines(host_path(installed_rules_path())) == expected


def install_rules():
    """Copy the rules into /etc and reload udev. Requires root."""
    require_source_install()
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
    if not bus.is_mock(node):
        try:
            fd = os.open(node, os.O_RDWR)
            os.close(fd)
        except PermissionError:
            return Check(key, label, FAIL, f"{node} needs read/write access", "install-rules")
        except OSError as exc:
            return Check(key, label, UNKNOWN, f"{node}: {exc.strerror}", None)
    return Check(key, label, OK, node, None)


def _uhid_check():
    label = "Legacy HID-only DualSense (/dev/uhid)"
    # systemd can create a root-only static node before the driver registers.
    # Only a live misc device can receive the udev seat ACL.
    if not os.path.isdir("/sys/class/misc/uhid"):
        if usbip.module_installed("uhid"):
            return Check("uhid", label, SKIP, "Optional. Load uhid on the host for legacy HID-only mode.", None)
        return Check("uhid", label, FAIL, "No uhid driver found for the running kernel.", None)
    if not os.path.exists("/dev/uhid"):
        return Check("uhid", label, FAIL, "The host driver is active but /dev/uhid is unavailable here.", None)
    return _access("uhid", label, "/dev/uhid")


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
        return Check("rules", "udev rules", OK, installed_rules_path(), None)
    elif installed:
        detail = f"The installed rules at {installed_rules_path()} differ from this version."
    else:
        detail = "The rules for controller, dock and bootloader access are missing."
    return Check("rules", "udev rules", FAIL, detail, None if PACKAGED else "install-rules")


def checks(*, include_uhid=True):
    """Every requirement, in the order a person would fix them.

    A check is SKIP when the hardware it concerns is absent -- an unplugged pad
    is not a misconfigured system, and reporting it as a failure would train
    people to ignore the list.
    """
    out = []

    expected = _rule_lines(RULES_SOURCE)
    installed = _rule_lines(host_path(installed_rules_path()))
    # Older installs can already cover the screen tty while missing a pad PID.
    bootloader_ready = any(line in installed for line in expected
                           if 'ATTRS{idVendor}=="ffaa"' in line and 'ATTRS{idProduct}=="5555"' in line)
    for family, key, label in ((device.FAMILY_PAD, "hidraw", "Controller access"),
                               (device.FAMILY_DOCK, "dock", "Charging dock access")):
        nodes = list(bus.find_nodes(family))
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

    if include_uhid:
        out.append(_uhid_check())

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
        present = local or PACKAGED or os.path.exists(UNIT_PATH)
        if PACKAGED:
            detail = "D-Bus could not activate the packaged host helper."
        elif present:
            detail = "Reinstall to upgrade the existing service."
        else:
            detail = "Install the OpenFlydigi host helper to use game detection."
        out.append(Check("unit", "Host helper", FAIL if present else SKIP, detail,
                         None if PACKAGED or is_flatpak() else "install-unit"))
    except host_client.HelperError as exc:
        out.append(Check("unit", "Host helper", FAIL, str(exc), "install-unit" if local and not PACKAGED else None))
    else:
        stale = local and (PACKAGED or not unit_installed())
        detail = f"API {host_client.VERSION}. {owner}"
        if stale:
            detail = ("A per-user helper overrides the package. Remove it from the source checkout."
                      if PACKAGED else "Reinstall to refresh the service files.")
        out.append(Check("unit", "Host helper", FAIL if stale else OK, detail,
                         "install-unit" if local and not PACKAGED else None))
        try:
            running, enabled = host_client.detection()
        except host_client.HelperError as exc:
            out.append(Check("detection", "Game detection", FAIL, str(exc), None))

    if desktop_installed():
        out.append(Check("desktop", "Menu entry", OK, desktop_entry_path(), None))
    elif PACKAGED:
        out.append(Check("desktop", "Menu entry", FAIL,
                         f"Check the launcher at {desktop_entry_path()}.", None))
    elif os.path.exists(DESKTOP_PATH):
        exec_line = desktop_exec_line()
        box = _named_container(exec_line)
        if box is not None and exec_line.endswith(_desktop_command()):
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

    if PACKAGED:
        out = [c._replace(fix=None, detail=c.detail + ". Reconnect the device and check seat access.")
               if c.fix == "install-rules" else c for c in out]
    return out


def ready():
    """True when nothing is failing. SKIP is a choice, not a fault."""
    results = checks()
    return bool(results) and all(c.state in (OK, SKIP) for c in results)
