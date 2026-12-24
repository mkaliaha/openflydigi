#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Self-test for the device guard: is the thing on the other end an Apex 5?

The case that matters is `test_a_vader_is_refused`. Every Flydigi pad shares a
vendor id and a vendor report descriptor, so `find_device` opens all of them
identically -- the identify read is the only thing standing between a Vader 4
Pro and an 840-byte Apex 5 profile in its flash.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flydigi import identity, motion

PASSED = []
FAILED = []


def check(name, condition, detail=""):
    (PASSED if condition else FAILED).append(name)
    if not condition:
        print(f"  FAIL {name} {detail}")


class Pad:
    """Answers command 1 with a chosen DeviceType, and nothing else."""

    def __init__(self, device_type=128, silent=False):
        self.device_type = device_type
        self.silent = silent

    def send(self, buf, wait=0.3, until=None):
        if self.silent or buf[3] != motion.CMD_GET_INFO:
            return []
        body = bytearray(32)
        body[0] = motion.INPUT_REPORT_ID
        body[3] = motion.CMD_GET_INFO
        body[6] = self.device_type
        body[7] = 1
        body[12] = 5
        return [bytes(body)]


def test_the_table_matches_the_sdk_dispatch():
    """Spot-checks against docs/research/devices.md, which is the SDK's own
    dispatch. The names do not follow the products -- k2 is the Apex *4*."""
    check("128 is an Apex 5", identity.code_for(128) == "k5")
    check("129 is an Apex 5 too", identity.code_for(129) == "k5")
    check("85 is a Vader 4", identity.code_for(85) == "f4")
    check("91 is a Vader 4", identity.code_for(91) == "f4")
    check("84 is an Apex 4, not an Apex 2", identity.code_for(84) == "k2")
    check("k2's product name says Apex 4", identity.PRODUCT_NAMES["k2"] == "Apex 4")
    check("an unlisted type is None, not a guess", identity.code_for(200) is None)
    check("127 was never a real DeviceType", identity.code_for(127) is None)
    # 0x59 asserted None here for as long as the table was missing the Fp2
    # SKUs. The enum has carried it all along, as Fp2Wired.
    check("0x59 is Fp2Wired, and now says so", identity.code_for(0x59) == "fp2")

    # The Vader 3 Pro SKUs are their own code, which this table had as plain f3.
    check("28 is a plain Vader 3", identity.code_for(28) == "f3")
    check("80 is a Vader 3 Pro", identity.code_for(80) == "f3p")
    check("88 is a Vader 3 Pro too", identity.code_for(88) == "f3p")

    # Direwolf: `GetDeviceCodeById` returns fp3 and fp4 and never fp1 or fp2,
    # and the whole family used to collapse onto fp1 here.
    check("95 is a Direwolf 3", identity.code_for(95) == "fp3")
    check("132 is a Direwolf 4", identity.code_for(132) == "fp4")
    check("148 is a Direwolf 4", identity.code_for(148) == "fp4")
    check("25 is still a Direwolf 1", identity.code_for(25) == "fp1")
    check("82 is a Direwolf 2", identity.code_for(82) == "fp2")
    check("a Direwolf 4 is named as one",
          identity.name_for(132).startswith("Direwolf 4"), identity.name_for(132))

    # Every code the table produces can be named, or a refusal says "None".
    unnamed = sorted({c for c in identity.DEVICE_TYPES.values()
                      if c not in identity.PRODUCT_NAMES})
    check("every code has a product name", not unnamed, unnamed)


def test_an_apex5_is_accepted():
    got = identity.require(Pad(128))
    check("the guard passes an Apex 5", got["code"] == "k5", str(got))
    check("and says which one", "Apex 5" in got["name"], got["name"])


def test_a_vader_is_refused():
    """The whole point of the module."""
    for device_type in (85, 91):
        try:
            identity.require(Pad(device_type))
            check(f"a Vader ({device_type}) is refused", False)
        except identity.WrongDevice as exc:
            check(f"a Vader ({device_type}) is refused", True)
            check("and the message names it", "Vader 4" in str(exc), str(exc))
            check("and says what was expected", "Apex 5" in str(exc), str(exc))


def test_an_unknown_model_is_refused_rather_than_assumed():
    """A DeviceType Flydigi shipped after this table was written is not an
    invitation to write to it."""
    try:
        identity.require(Pad(200))
        check("an unknown model is refused", False)
    except identity.WrongDevice as exc:
        check("an unknown model is refused", True)
        check("and is named as unrecognised", "unrecognised" in str(exc), str(exc))


def test_a_silent_pad_is_an_error_not_a_pass():
    """A sleeping pad must not read as 'carry on'. It leaves the USB bus when it
    sleeps, so no answer is the normal shape of that failure."""
    try:
        identity.require(Pad(silent=True))
        check("silence does not pass the guard", False)
    except identity.WrongDevice as exc:
        check("silence does not pass the guard", True)
        check("and says to wake the pad", "wake" in str(exc), str(exc))


def test_a_caller_can_ask_for_another_model():
    """The Vader work will want this, and it must not mean editing the guard."""
    got = identity.require(Pad(85), "f4")
    check("a tool can opt into a Vader", got["code"] == "f4", str(got))
    try:
        identity.require(Pad(128), "f4")
        check("and an Apex 5 is then the wrong device", False)
    except identity.WrongDevice:
        check("and an Apex 5 is then the wrong device", True)


# Files that open a pad handle and are allowed not to gate it, each for a
# reason that has to be stated rather than assumed.
UNGATED_BY_DESIGN = {
    # The guard itself. Its docstring's example opens a pad in order to show
    # `require` being called on it.
    "flydigi/identity.py":
        "it is the guard",
    # Answers "which device", deliberately never "may it be written to". The
    # split is documented at registry.open_pad and is the design, not an
    # oversight -- callers take the permission half.
    "flydigi/registry.py":
        "selection is not permission, by design",
}

OPENS_A_PAD = ("bus.open_gpa6_pad(", "registry.open_pad(", "bus.open_pad(", "device.Controller(", " Controller()",
               "Controller(self.path)", "registry.open_device(")


def test_everything_that_opens_a_pad_to_write_takes_the_guard():
    """The defect no unit test of `require` can see: a caller that never calls it.

    Every Flydigi pad of this generation opens identically, so a handle is not
    evidence of anything -- the identify read is. Four call sites had the guard
    and ten did not, and the ones that did not included the screen upload,
    which strands the pad in upgrade mode, and the DualSense relay, which
    writes for a whole play session.

    Finding those took reading every file. This is that reading, kept, so the
    eleventh call site cannot be added quietly. A new opener either gates or
    puts its reason in UNGATED_BY_DESIGN above.
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    offenders = []
    for folder in ("flydigi", "gui", "tools"):
        for dirpath, _dirs, files in os.walk(os.path.join(root, folder)):
            if "__pycache__" in dirpath or "/mock" in dirpath:
                continue
            for name in sorted(files):
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, root)
                if rel in UNGATED_BY_DESIGN:
                    continue
                try:
                    with open(path) as fh:
                        body = fh.read()
                except (OSError, UnicodeDecodeError):
                    continue
                if not any(marker in body for marker in OPENS_A_PAD):
                    continue
                if ("identity.require" in body or "models.require" in body
                        or "registry.verify_legacy(" in body):
                    continue
                # The mask owner gates the selected handle before hiding it.
                # The client wraps a duplicate of that handle and verifies it
                # again on the same path as an ordinary unmasked controller.
                if (rel == "flydigi/runtime/relay_nodes.py"
                        and sum(body.count(marker) for marker in OPENS_A_PAD) == 1
                        and 'registry.open_pad(entry["path"])' in body
                        and "with ctrl.claim(timeout=0):" in body
                        and "verify_handle(ctrl, expected_uid=self.selector[4:], driver=self.route.driver, "
                            "operation=Operation.RELAY)" in body):
                    continue
                if (rel == "flydigi/runtime/relay_client.py"
                        and sum(body.count(marker) for marker in OPENS_A_PAD) == 1
                        and "fd, path = self._get(handles.motion if motion else handles.control)" in body
                        and "return device.Controller(path, fd=fd)" in body):
                    continue
                # Dedicated diagnostic reader never exposes its handle.
                # A normal legacy identity request is invalid on this build.
                if (rel == "flydigi/drivers/vader5.py" and body.count("bus.open_gpa6_pad(") == 1
                        and "return snapshot(ctrl, expected_uid=expected_uid)" in body
                        and "gpa6_capture.read(ctrl, expected_uid=expected_uid, driver=Driver.VADER5" in body):
                    continue
                # The offline receiver adapter alone exercises the raw node
                # against a synthetic bus and the same reviewed UUID.
                if (rel == "tools/firmware_acceptance/receiver.py"
                        and sum(body.count(marker) for marker in OPENS_A_PAD) == 1
                        and "patch.multiple(bus, find_nodes=" in body
                        and "with receiver.attached()" in body
                        and "bus.open_gpa6_pad(target.observation.path)" in body
                        and "vader5.read_config(ctrl, expected_uid=uid)" in body
                        and "vader5.write_config(" in body
                        and "expected_uid=uid, expected_slot=original.cfg_id, expected_config=original" in body):
                    continue
                # The GPA6 CLI binds the restricted handle to the UUID
                # discovered under its model and firmware gate. Only its
                # checked driver may read the profile or authorize writes.
                if (rel == "flydigi/cli/gpa6/session.py"
                        and sum(body.count(marker) for marker in OPENS_A_PAD) == 1):
                    with open(os.path.join(root, "flydigi/cli/gpa6/profiles.py")) as source:
                        dispatch = source.read()
                    with open(os.path.join(root, "flydigi/cli/gpa6/__init__.py")) as source:
                        entry = source.read()
                    with open(os.path.join(root, "flydigi/cli/vader5.py")) as source:
                        vader = source.read()
                    bound = ("if self.driver is Driver.VADER5:", "target = registry.resolve_vader5(self.args.device)",
                             "bus.open_gpa6_pad(target.observation.path)", "pad = self.pad_type(ctrl, target.uid)",
                             "pad.driver is not self.driver", "current = self.pad.read(",
                             "BatchWrite(current.freeze(), wanted.freeze(), save=self.save",
                             "self.pad.write_editor(request, publish_recovery=self.publish_recovery)")
                    checks = ("ProfileSettings(job.pad, baseline=before", "reset_and_read(",
                              "job.pad.switch(destination, expected_slot=job.expected_slot",
                              "job.pad.restore(review, load=reviewed_loader(package)")
                    if ("Commands(Gpa6Vader5)" in vader and "required = self.pad_type.driver is Driver.VADER5" in entry
                            and "required and (expected_slot(args) is None or not consent)" in entry
                            and all(marker in body for marker in bound) and all(marker in dispatch for marker in checks)):
                        continue
                # After AF the old node may be gone. A new handle is
                # restricted to a same-UUID, firmware-qualified snapshot.
                if (rel == "flydigi/runtime/gpa6_reset.py"
                        and sum(body.count(marker) for marker in OPENS_A_PAD) == 1
                        and 'registry.find("uid:" + before.uid, registry.KIND_PAD' in body
                        and 'with bus.open_gpa6_pad(entry["path"]) as ctrl:' in body
                        and "fresh = type(pad)(ctrl, before.uid)" in body
                        and "fresh.snapshot(operation=Operation.FACTORY_RESET)" in body):
                    continue
                # Both desktop editors borrow a verified, selection-scoped handle.
                if (rel == "flydigi/runtime/controller.py"
                        and sum(body.count(marker) for marker in OPENS_A_PAD) == 1
                        and "bus.open_gpa6_pad(selected.observation.path)" in body
                        and "with ctrl.claim(" in body
                        and "gpa6_capture.Connection(ctrl, selected.driver, uid)" in body):
                    with open(os.path.join(root, "flydigi/drivers/gpa6_capture.py")) as source:
                        connection = source.read().split("class Connection:", 1)[-1]
                    if ("qualify(ctrl, driver, expected_uid=uid)" not in connection
                            or "verified_target(ctrl, reader.found, reader.uid" not in connection
                            or "operation=Operation.CONNECT" not in connection):
                        offenders.append(rel)
                        continue
                    with open(os.path.join(root, "flydigi/runtime/gpa6_jobs.py")) as source:
                        dispatch = source.read()
                    checks = ("type(pad) is not PAD_TYPES.get(driver)", "pad.driver is not driver",
                              "pad.uid != uid", "valid_uid(uid, driver)", "session.require_lifetime(op)",
                              "pad.status()", "pad.read(", "pad.switch(", "pad.write_editor(", "reset_and_read(")
                    if all(marker in dispatch for marker in checks):
                        continue
                offenders.append(rel)
    check("every file that opens a pad either gates it or says why not",
          not offenders, ", ".join(offenders))


def main():
    for test in (test_the_table_matches_the_sdk_dispatch,
                 test_everything_that_opens_a_pad_to_write_takes_the_guard,
                 test_an_apex5_is_accepted,
                 test_a_vader_is_refused,
                 test_an_unknown_model_is_refused_rather_than_assumed,
                 test_a_silent_pad_is_an_error_not_a_pass,
                 test_a_caller_can_ask_for_another_model):
        test()
    total = len(PASSED) + len(FAILED)
    print(f"\n{len(PASSED)}/{total} passed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
