# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One authorized host operation. Run by filename with host Python -I -S -B.

Keep this file standalone. No application imports, plugin paths, device
protocols or user configuration. The user relay owns USB traffic and verifies
the full physical identity before passing an open node for masking.
"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack, suppress
import errno
import fcntl
import hashlib
import os
from pathlib import Path
import pwd
import re
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
from typing import Iterator, NoReturn

ROOT = Path(__file__).absolute().parents[1]
PACKAGED = ROOT == Path("/usr/libexec/openflydigi")
PYTHON = "/usr/bin/python3"
SYSTEM_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}
VHCI = Path("/sys/devices/platform/vhci_hcd.0")
RULE = "72-flydigi-apex5.rules"
SOURCE = ROOT / "udev" / RULE
LOCAL = Path("/etc/udev/rules.d") / RULE
STALE = LOCAL.with_name("99-flydigi-apex5.rules")
PACKAGE = Path("/usr/lib/udev/rules.d") / RULE
INTERMEDIATE = tuple(Path(base) / "udev/rules.d" / RULE for base in ("/run", "/usr/local/lib"))
CURRENT_SHA256 = "ca049aa656c857fa6c4a1365b4355ee7504e0ad4b8460561612c2620996d062b"
BETA_SHA256 = "36b216d63997ef4708c9a40b63900752a4055bdf1265e042e14bfc883d1e6747"


def _read_rules(path: Path) -> bytes:
    # A portable source tree can change while the prompt is open. Verify
    # the exact bytes that will be installed. Never follow a final symlink.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise RuntimeError("Expected a regular OpenFlydigi rules file.")
        return file.read(65536)


def _rules_data() -> bytes:
    if PACKAGED and (PACKAGE.is_symlink() or not PACKAGE.is_file() or not PACKAGE.samefile(SOURCE)):
        raise RuntimeError("Check the installed package rules.")
    data = _read_rules(PACKAGE if PACKAGED else SOURCE)
    if hashlib.sha256(data).hexdigest() != CURRENT_SHA256:
        raise RuntimeError("The bundled OpenFlydigi rules have changed.")
    return data


def _stock(path: Path) -> bool:
    return (not path.is_symlink() and path.is_file()
            and hashlib.sha256(_read_rules(path)).hexdigest() in (CURRENT_SHA256, BETA_SHA256))


def _udevadm(*args: str) -> None:
    argv = ("udevadm", *args)
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=60, env=SYSTEM_ENV,
                                stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Timed out running {' '.join(argv)}") from exc
    if result.returncode:
        raise RuntimeError(f"{' '.join(argv)}: {result.stderr.strip() or 'failed'}")


def _require_portable() -> None:
    if PACKAGED:
        raise RuntimeError("The host package manager owns this installation.")


def install_rules() -> str:
    _require_portable()
    data = _rules_data()
    LOCAL.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=LOCAL.parent, delete=False) as temp:
        try:
            temp.write(data)
            temp.flush()
            os.fchmod(temp.fileno(), 0o644)
            os.replace(temp.name, LOCAL)
        finally:
            Path(temp.name).unlink(missing_ok=True)
    with suppress(OSError):
        STALE.unlink()
    _udevadm("control", "--reload")
    _udevadm("trigger")
    return str(LOCAL)


@contextmanager
def _move_local_rules() -> Iterator[Path]:
    """Recheck the moved inode and never overwrite a new override on rollback."""
    fd, filename = tempfile.mkstemp(dir=LOCAL.parent, prefix=LOCAL.name + ".", suffix=".bak")
    os.close(fd)
    backup = Path(filename)
    try:
        LOCAL.replace(backup)
    except OSError:
        backup.unlink()
        raise
    try:
        if not _stock(backup):
            raise RuntimeError("The local rules changed during the operation. Review them in Setup.")
        _udevadm("control", "--reload")
        yield backup
    except BaseException as exc:
        try:
            os.link(backup, LOCAL, follow_symlinks=False)
        except OSError as restore:
            raise RuntimeError(f"{exc} Could not restore {LOCAL} from {backup}: {restore}") from exc
        backup.unlink()
        with suppress(OSError, RuntimeError):
            _udevadm("control", "--reload")
        raise


def _shadowed() -> bool:
    return any(os.path.lexists(p) for p in (STALE, *INTERMEDIATE))


def _in_container() -> bool:
    return any(os.path.exists(p) for p in ("/.flatpak-info", "/.dockerenv", "/run/.containerenv"))


def use_packaged_rules() -> str:
    if not PACKAGED or _in_container() or _shadowed() or not _stock(LOCAL):
        raise RuntimeError("Cannot switch to packaged rules. Check the override in Setup on the host.")
    _rules_data()
    with _move_local_rules() as backup:
        if os.path.lexists(LOCAL) or _shadowed():
            raise RuntimeError("The packaged rules did not take effect.")
        _rules_data()
        return str(backup)


def remove_rules() -> str:
    _require_portable()
    if _in_container() and Path("/run/host/etc").is_dir():
        raise RuntimeError("Remove the rules on the host.")
    _rules_data()
    if not _stock(LOCAL):
        raise RuntimeError(f"No unmodified OpenFlydigi rules to remove at {LOCAL}. "
                           "Review any custom file or symlink manually.")
    with _move_local_rules() as backup:
        if os.path.lexists(LOCAL) or not _stock(backup):
            raise RuntimeError("The local rules changed during removal. Review them in Setup.")
        backup.unlink()
    return str(LOCAL)


def _attach(fd: int) -> int:
    if not VHCI.is_dir():
        subprocess.run(("modprobe", "vhci-hcd"), env=SYSTEM_ENV, capture_output=True, timeout=30,
                       stdin=subprocess.DEVNULL)
        if not VHCI.is_dir():
            raise RuntimeError("vhci-hcd is not loaded and modprobe could not load it")
    # Only one local, high-speed device. The kernel arbitrates concurrent starts.
    contested: set[int] = set()
    while True:
        for row in (VHCI / "status").read_text().splitlines()[1:]:
            fields = row.split()
            if len(fields) >= 4 and fields[0] == "hs" and fields[2] == "004":
                port = int(fields[1])
                break
        else:
            raise RuntimeError(f"no free hs port in {VHCI}/status")
        try:
            (VHCI / "attach").write_text(f"{port} {fd} {0x00010002 + port} 3")
            return port
        except OSError as exc:
            if exc.errno != errno.EBUSY or port in contested:
                raise RuntimeError(f"attach failed: {exc}") from exc
            contested.add(port)


NODE_NAME = re.compile(r'(?:input/(?:event|js|mouse)\d+|hidraw\d+|usb/hiddev\d+|bus/usb/\d+/\d+)')


def _devname(device: Path) -> str:
    for line in (device / 'uevent').read_text().splitlines():
        if line.startswith('DEVNAME='):
            return line.removeprefix('DEVNAME=')
    return ''


def _usb_parent(device: Path) -> Path | None:
    return next((p for p in (device, *device.parents) if (p / 'idVendor').is_file()), None)


def _source(source_fd: int) -> tuple[Path, Path]:
    source = os.fstat(source_fd)
    if not stat.S_ISCHR(source.st_mode) or fcntl.fcntl(source_fd, fcntl.F_GETFL) & os.O_PATH:
        raise ValueError('Expected an open gamepad device')
    major, minor = os.major(source.st_rdev), os.minor(source.st_rdev)
    device = Path(f'/sys/dev/char/{major}:{minor}').resolve(strict=True)
    name = _devname(device)
    if not re.fullmatch(r'hidraw\d+|input/event\d+', name):
        raise ValueError('Expected hidraw or evdev from the selected controller')
    path = Path('/dev') / name
    if not os.path.samestat(source, path.stat()):
        raise ValueError('The selected device changed before masking')
    root = _usb_parent(device)
    # Accept only physical Apex transports, including shared receivers.
    if (root is None or (root / 'idVendor').read_text().strip() != '37d7'
            or (root / 'idProduct').read_text().strip() not in ('2501', '2502')
            or any(part.startswith('vhci_hcd') for part in root.parts)):
        raise ValueError('Masking requires a physical Flydigi USB controller')
    return root, path


def _restore(fd: int, mode: int) -> None:
    # chmod only changes the access ACL's mask (and owner/other mode bits).
    # Named user/group entries remain on the inode throughout the session.
    if stat.S_IMODE(os.fstat(fd).st_mode) == 0:
        os.chmod(f'/proc/self/fd/{fd}', mode)


def _restrict(fd: int, held: ExitStack) -> None:
    mode = stat.S_IMODE(os.fstat(fd).st_mode)
    held.callback(_restore, fd, mode)
    os.chmod(f'/proc/self/fd/{fd}', 0)


def _mask(source_fd: int, held: ExitStack) -> None:
    root, source_path = _source(source_fd)
    connection = root.stat()
    names = set()
    # rglob does not follow sysfs links to parent devices or drivers.
    for dev in root.rglob('dev'):
        name = _devname(dev.parent)
        if not NODE_NAME.fullmatch(name) or _usb_parent(dev.parent) != root:
            continue
        major, minor = map(int, dev.read_text().split(':'))
        fd = os.open(Path('/dev') / name, os.O_PATH | os.O_NOFOLLOW)
        held.callback(os.close, fd)
        node = os.fstat(fd)
        if (not stat.S_ISCHR(node.st_mode) or node.st_rdev != os.makedev(major, minor)
                or dev.parent != Path(f'/sys/dev/char/{major}:{minor}').resolve(strict=True)
                or not os.path.samestat(connection, root.stat())):
            raise ValueError('A device node changed while masking')
        _restrict(fd, held)
        names.add(name)
    if (str(source_path.relative_to('/dev')) not in names
            or not any(name.startswith('input/event') for name in names)
            or not any(name.startswith('hidraw') for name in names)
            or not os.path.samestat(connection, root.stat())
            or not os.path.samestat(os.fstat(source_fd), source_path.stat())):
        raise ValueError('The controller disconnected while masking')


def _serve(channel: socket.socket) -> None:
    with ExitStack() as held:
        active = False
        while True:
            command, fds, flags, _ = socket.recv_fds(channel, 16, 1)
            try:
                if not command:
                    return
                if flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC):
                    raise ValueError('Truncated controller mask request')
                if command == b'hide' and len(fds) == 1 and not active:
                    _mask(fds[0], held)
                    active = True
                elif command == b'show' and not fds and active:
                    held.close()
                    active = False
                else:
                    raise ValueError('Invalid controller mask request')
                reply = b'ok'
            except (OSError, ValueError) as exc:
                held.close()
                active = False
                reply = str(exc).encode()[:1024]
            finally:
                for fd in fds:
                    os.close(fd)
            channel.sendall(reply)


def _session(channel: socket.socket, requested: bytes) -> None:
    # A direct sudo start waits for CLI validation after dropping privileges.
    # An abandoned startup must not leave an idle privileged listener.
    channel.settimeout(30)
    try:
        channel.sendall(b"ready")
        request, _, flags, _ = channel.recvmsg(16)
    except (BrokenPipeError, ConnectionResetError):
        return  # --help, a parse error or the user stopped before authorization
    if not request:
        return
    if (flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC)
            or request not in (b"attach", b"attach-mask")
            or request != requested):
        raise ValueError("Invalid USB attachment request")
    with ExitStack() as stack:
        relay, kernel = socket.socketpair()
        stack.enter_context(relay)
        stack.enter_context(kernel)
        port = _attach(kernel.fileno())
        socket.send_fds(channel, [str(port).encode()], [relay.fileno()])
    if request == b"attach-mask":
        channel.settimeout(None)
        _serve(channel)


def _caller() -> pwd.struct_passwd:
    raw = os.environ.get("SUDO_UID") or os.environ.get("PKEXEC_UID", "")
    if not re.fullmatch("[0-9]{1,10}", raw) or not 0 < int(raw) < 0xffffffff:
        raise ValueError("Start this command as a regular user or through sudo.")
    return pwd.getpwuid(int(raw))


def _bootstrap(tool: str, args: list[str]) -> NoReturn:
    """Direct sudo only. Keep the original PID as the unprivileged CLI."""
    user = _caller()
    env = dict(SYSTEM_ENV, HOME=user.pw_dir, USER=user.pw_name, LOGNAME=user.pw_name)
    with ExitStack() as pending:
        # A controller attaching to an existing proxy needs no USB helper.
        if tool == "flydigi-ds5" and "--attach" not in args:
            relay, helper = socket.socketpair(type=socket.SOCK_SEQPACKET)
            pending.enter_context(relay)
            pending.enter_context(helper)
            pid = os.fork()
            if pid == 0:
                relay.close()
                os.setsid()
                _session(helper, b"attach-mask" if "--hide-physical" in args else b"attach")
                sys.exit(0)
            helper.close()
            relay.set_inheritable(True)
            env["OPENFLYDIGI_ATTACH"] = f"{relay.fileno()}:{pid}"
        os.initgroups(user.pw_name, user.pw_gid)
        os.setgid(user.pw_gid)
        os.setuid(user.pw_uid)
        if os.getresuid() != (user.pw_uid,) * 3 or os.getresgid() != (user.pw_gid,) * 3:
            raise RuntimeError("Could not drop privileges")
        os.execve(PYTHON, [PYTHON, "-IB", str(ROOT / "tools" / tool), *args], env)


def main(args: list[str]) -> None:
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode and os.geteuid() == 0):
        raise RuntimeError("Expected isolated host Python running as administrator")
    if args[:1] == ["sudo-relay"]:
        _bootstrap("flydigi-ds5", args[1:])
    if args[:1] == ["sudo-setup"]:
        _bootstrap("apex5-setup", args[1:])
    if args in (["attach"], ["attach-mask"]):
        with socket.socket(fileno=0) as channel:
            if (channel.family != socket.AF_UNIX or channel.type != socket.SOCK_SEQPACKET
                    or channel.getsockname() or channel.getpeername()):
                raise ValueError("Expected a private relay socket")
            _, uid, _ = struct.unpack("iII", channel.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if not uid or os.environ.get("PKEXEC_UID") != str(uid):
                raise ValueError("Unexpected relay user")
            _session(channel, args[0].encode())
    elif args == ["remove-rules"]:
        print(f"Removed {remove_rules()} and reloaded udev. "
              "Reconnect your devices or reboot to clear old permissions.")
    elif args == ["use-packaged-rules"]:
        print(f"Using packaged rules. Saved the local copy as {use_packaged_rules()}. "
              "Reconnect your devices. Reboot to clear any access left over from the old rules.")
    elif args == ["install-rules"]:
        print(f"installed {install_rules()}")
    else:
        raise ValueError("Unknown privileged operation")


if __name__ == "__main__":
    def terminate(signum: int, frame: object) -> NoReturn:
        raise SystemExit(1)

    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, terminate)
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
