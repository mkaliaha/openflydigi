# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Temporarily deny new opens of one physical Apex's Linux device nodes.

The relay opens and verifies its handles before sending one to the helper.
Only the helper retains root. It derives every pathname from kernel sysfs,
keeps the original inodes open for restoration, and restores them on socket
EOF even when the unprivileged relay is killed. No persistent udev rules.
"""
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import re
import signal
import socket
import stat
import subprocess
import sys


NODE_NAME = re.compile(r'(?:input/(?:event|js|mouse)\d+|hidraw\d+|usb/hiddev\d+|bus/usb/\d+/\d+)')


def _devname(device):
    for line in (device / 'uevent').read_text().splitlines():
        if line.startswith('DEVNAME='):
            return line.removeprefix('DEVNAME=')
    return ''


def _usb_parent(device):
    return next((p for p in (device, *device.parents) if (p / 'idVendor').is_file()), None)


def _source(source_fd):
    source = os.fstat(source_fd)
    if not stat.S_ISCHR(source.st_mode):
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
    # Match the USB controller family used by device.find_nodes. Docks and
    # coolers have different product families under the same vendor ID.
    if (root is None or (root / 'idVendor').read_text().strip() != '37d7'
            or int((root / 'idProduct').read_text(), 16) >> 12 != 2):
        raise ValueError('Masking requires a physical Flydigi USB controller')
    return root, path


def _restore(fd, mode):
    # chmod only changes the access ACL's mask (and owner/other mode bits).
    # Named user/group entries remain on the inode throughout the session.
    if stat.S_IMODE(os.fstat(fd).st_mode) == 0:
        os.chmod(f'/proc/self/fd/{fd}', mode)


def _restrict(fd, held):
    mode = stat.S_IMODE(os.fstat(fd).st_mode)
    held.callback(_restore, fd, mode)
    os.chmod(f'/proc/self/fd/{fd}', 0)


def _mask(source_fd, held):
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


def _serve(channel):
    with ExitStack() as held:
        while True:
            command, fds, flags, _ = socket.recv_fds(channel, 16, 1)
            try:
                if not command:
                    return
                held.close()
                if command == b'hide' and len(fds) == 1 and not flags & socket.MSG_CTRUNC:
                    _mask(fds[0], held)
                elif command != b'show' or fds:
                    raise ValueError('Invalid controller mask request')
                reply = b'ok'
            except (OSError, ValueError) as exc:
                held.close()
                reply = str(exc).encode()[:1024]
            finally:
                for fd in fds:
                    os.close(fd)
            channel.sendall(reply)


class PhysicalMask:
    def __init__(self, channel, log):
        self.channel = channel
        self.log = log
        self.active = False
        self.changed = None

    def hide(self, fd):
        if not self.active:
            socket.send_fds(self.channel, [b'hide'], [fd])
            self._confirm()
            self.active = True
            if self.changed:
                self.changed(masked=True)
            self.log('Physical controller masked for new opens')

    def restore(self):
        if self.active:
            self.channel.sendall(b'show')
            self._confirm()
            self.active = False
            if self.changed:
                self.changed(masked=False)

    def _confirm(self):
        reply = self.channel.recv(1024)
        if reply != b'ok':
            raise RuntimeError('Physical controller mask: ' + (reply.decode() or 'helper exited'))


@contextmanager
def mask_session(enabled, log):
    if not enabled:
        yield None
        return
    if os.geteuid() != 0:
        raise RuntimeError('Start the relay through sudo or pkexec to hide a physical controller')
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    with parent, child:
        proc = subprocess.Popen([sys.executable, '-I', __file__, str(child.fileno())],
                                pass_fds=(child.fileno(),), start_new_session=True)
        child.close()
        try:
            yield PhysicalMask(parent, log)
        finally:
            parent.close()
            if proc.wait() != 0:
                raise RuntimeError('Physical controller mask helper failed during cleanup')


if __name__ == '__main__':
    def terminate(signum, frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, terminate)
    signal.signal(signal.SIGHUP, terminate)
    with socket.socket(fileno=int(sys.argv[1])) as channel:
        _serve(channel)
