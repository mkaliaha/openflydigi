# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""User side of a single authenticated host operation."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
from typing import Callable, Iterator

from . import commands, environment, templates


@contextmanager
def command(action: str) -> Iterator[list[str]]:
    """Only the helper and fixed rules data need to cross an AppImage mount."""
    if action not in (*commands.RULE_ACTIONS, "attach", "attach-mask"):
        raise ValueError(f"Unknown privileged operation: {action}")
    root = Path(environment.ROOT)
    script = root / "tools" / commands.PRIVILEGED
    with ExitStack() as stack:
        if environment.APPIMAGE:
            # Distrobox shares home with the host, but can have a private /tmp.
            base = Path.home() if environment.is_container() or environment.is_flatpak() else None
            work = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=base, prefix=".openflydigi-host-")))
            (work / "tools").mkdir()
            script = shutil.copyfile(script, work / "tools" / commands.PRIVILEGED)
            if action in commands.RULE_ACTIONS:
                (work / "udev").mkdir()
                shutil.copyfile(environment.RULES_SOURCE, work / "udev" / templates.RULES_NAME)
        argv = ["pkexec", "/usr/bin/python3", "-I", "-S", "-B", str(script), action]
        yield environment.on_host(*argv) if action in commands.RULE_ACTIONS else argv


@contextmanager
def _channel(action: str, desktop_log: bool, launch: ExitStack) -> Iterator[tuple[socket.socket, Callable[[], int]]]:
    inherited = os.environ.pop("OPENFLYDIGI_ATTACH", "")
    if inherited:
        # The sudo bootstrap forked the helper before exec. Reap it like
        # pkexec, without authenticating a second time.
        fd, pid = map(int, inherited.split(":"))
        if fd < 3 or pid <= 0:
            raise ValueError("Invalid inherited USB channel")
        with socket.socket(fileno=fd) as peer:
            peer.set_inheritable(False)
            yield peer, lambda: os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
        return

    argv = launch.enter_context(command(action))
    peer, child = socket.socketpair(type=socket.SOCK_SEQPACKET)
    with peer:
        # pkexec closes descriptors >= 3. Use stdin for the entire private
        # control protocol. The USB stream itself travels via SCM_RIGHTS.
        with child:
            proc = subprocess.Popen(argv, stdin=child.fileno(), stdout=subprocess.DEVNULL,
                                    stderr=subprocess.PIPE if desktop_log else None)

        def wait() -> int:
            _, err = proc.communicate()
            if err:
                print(err.decode(errors="replace").strip(), flush=True)
            return proc.returncode

        yield peer, wait


def _receive(peer: socket.socket, action: str) -> tuple[socket.socket, int]:
    if peer.recv(16) != b"ready":
        raise RuntimeError("USB attachment helper did not start")
    peer.sendall(action.encode())
    reply, fds, flags, _ = socket.recv_fds(peer, 16, 1)
    try:
        if (len(fds) != 1 or flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC)
                or not reply.isdigit() or int(reply) > 65535):
            raise RuntimeError("USB attachment helper did not return a port and socket")
        stream = socket.socket(fileno=fds[0])
        fds.clear()
        stream.set_inheritable(False)
        if stream.family != socket.AF_UNIX or stream.type != socket.SOCK_STREAM:
            stream.close()
            raise RuntimeError("Expected a local USB stream")
        return stream, int(reply)
    finally:
        for fd in fds:
            os.close(fd)


@contextmanager
def attachment(mask: bool, desktop_log: bool) -> Iterator[tuple[socket.socket, int, socket.socket]]:
    """Keep the mask channel until restoration. Otherwise reap before serving."""
    action = "attach-mask" if mask else "attach"
    with ExitStack() as launch, _channel(action, desktop_log, launch) as (peer, wait):
        try:
            stream, port = _receive(peer, action)
        except BaseException:
            peer.close()
            status = wait()
            if status in (126, 127):
                raise SystemExit(status) from None
            raise
        with stream:
            if not mask:
                peer.close()
                if wait():
                    raise RuntimeError("USB attachment helper failed")
            try:
                # The helper has loaded its script. Remove the AppImage copy
                # now so even a killed relay leaves no files after startup.
                launch.close()
                yield stream, port, peer
            finally:
                if mask:
                    peer.close()
                    if wait():
                        raise RuntimeError("Physical controller mask helper failed during cleanup")
