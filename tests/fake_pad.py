# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""The fake Apex 5, under the name the tests have always imported it by.

It lives in `flydigi/mock/pad.py` now. It moved because the mock bus needs it at
*runtime* -- the desktop app and the tools have to be runnable against several
devices, and there is one pad on this desk -- and a library cannot import its
own test suite. Nothing about it changed in the move except that it grew the
identity commands.

Kept as a module rather than as a sed across the tests: `from tests.fake_pad
import FakePad` says what the test means, and the tests are where a fake is
*supposed* to be reached from.
"""
from flydigi.mock.pad import (       # noqa: F401  -- re-exported on purpose
    BLOB_LEN,
    PACKAGE_COUNT,
    PROTO_V31,
    UNCHECKSUMMED,
    FakePad,
    FakeScreenChip,
    blank_blob,
)


def bind_worker(worker, pad):
    """Supply an already identified controller to an isolated desktop worker."""
    from flydigi import identity
    from flydigi.domain.devices import selected_driver
    from flydigi.runtime.controller import Binding

    code = identity.code_for(pad.device_type)
    binding = Binding(pad, selected_driver(code), code, pad.uid)
    io = worker.executor
    io._selector = "uid:" + binding.uid
    io._binding = binding
    io._ctrl, io._code, io._uid = binding.ctrl, binding.code, binding.uid
    return pad


def editor_snapshot(blob, *, uid="", raw=0):
    """Complete an editor refresh without a worker or a physical controller."""
    from flydigi.application.legacy_profiles import EditorSnapshot, Lighting, ProfileSnapshot
    from flydigi.codecs import legacy
    from flydigi.domain.devices import Driver, Observation, ResolvedTarget
    target = ResolvedTarget(Observation("pad", "mock:pad0", uid=uid), Driver.LEGACY, uid)
    title = legacy.unpack_config(blob, raw).title
    return EditorSnapshot(ProfileSnapshot(target, raw, bytes(blob), title),
                          Lighting(raw, bytes(FakePad().led_blob)))
