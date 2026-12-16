# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Combine Linux and optional simulated devices at the handle factory.

Discovery chooses the path. A factory call opens exactly that path and
never substitutes a different device when the selected one disappears.
"""
import os
from typing import Iterator, Optional

from .. import charger, device, identity, mock


def is_mock(path: str) -> bool:
    return mock.is_mock(path)


def node_stamp(path: str) -> tuple[int, ...]:
    """A recreated hidraw node can reuse both the name and the device number."""
    if is_mock(path):
        return ()
    st = os.stat(path)
    return st.st_dev, st.st_ino, st.st_ctime_ns


def simulation_summary() -> str:
    """Describe whether the chosen bus exposes hardware alongside test fixtures."""
    return mock.summary()


def visible(path: str) -> bool:
    """Apply the same bus policy to session records and live handles."""
    return is_mock(path) or not (mock.enabled() and mock.hide_real())


def find_nodes(family: int = device.FAMILY_PAD) -> Iterator[str]:
    """Keep physical nodes first, followed by mock nodes in fixture order."""
    simulated = mock.enabled()
    if not (simulated and mock.hide_real()):
        yield from device.find_nodes(family)
    if simulated:
        yield from mock.nodes(family)


def family_of(path: str) -> Optional[int]:
    """Identify a node's family without opening it or sending a report."""
    if is_mock(path):
        found = mock.locate(path)
        return mock.FAMILIES[found[0]] if found else None
    ids = device.hid_ids(os.path.basename(path))
    if ids is not None and ids[0] == device.VID:
        return ids[1] >> 12
    return None


def _open(path: str, family: int, real_handle):
    if is_mock(path):
        if family_of(path) != family or path not in mock.nodes(family):
            raise device.DeviceNotFound(f"{path} is not an attached mock {device.FAMILY_NAMES[family]}")
        return mock.instance(path)
    if not visible(path):
        raise device.DeviceNotFound("Physical devices are hidden by the mock bus")
    return real_handle(path)


def open_pad(path: str):
    return _open(path, device.FAMILY_PAD, device.Controller)


def open_gpa6_pad(path: str):
    """Reopen a discovered path in GPA6 framing. The caller must requalify the peer."""
    ctrl = open_pad(path)
    try:
        if getattr(ctrl, "unnumbered_legacy", False):
            ctrl.select_gpa6()
        if getattr(ctrl, "dialect", None) != "gpa6":
            raise identity.WrongDevice("Selected interface does not support GPA6")
        return ctrl
    except BaseException:
        ctrl.close()
        raise


def open_dock(path: str):
    return _open(path, device.FAMILY_DOCK, charger.Dock)
