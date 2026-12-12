# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Which Flydigi device is on the other end, and what it is allowed to be sent.

**`find_device` cannot tell two Flydigi pads apart.** It narrows to the
controller family -- vendor id, the product id's top nibble, and the vendor
collection's report-descriptor prefix -- and any pad that publishes a vendor
node matches all three, so a second one plugged in beside an Apex 5, or instead
of it, opens exactly the same way. Nothing above that layer notices, which would
mean an Apex 5 profile written into another pad's flash with no error anywhere.

**Which pads those are is a shorter list than it looks.** `IsOldProtocol()` is
`VendorId != 0x37D7`, so only the `5a a5` generation carries this vendor id at
all -- Apex 5, Apex 6, Vader 5. Everything older is an XInput device, `045e:028e`
with no HID vendor collection, cabled or on its dongle alike; Windows reaches
those through the HID front end `xusb22` synthesises, and nothing on Linux can
see them. Measured on a Vader 4 Pro.

So the device that would open exactly like an Apex 5 and take an Apex 5 profile
into its flash is a **Vader 5 or an Apex 6**, not a Vader 4. That is why this
gate is not decoration, and why `SUPPORTED` names a code rather than trusting
the transport.
-> docs/research/devices.md

The nibble separates *kinds* of device, never models: it is what keeps the CD2
charging dock -- same vendor, same descriptor prefix -- out of a pad handle, and
it does nothing at all about two pads. That is this module's job and it always
was. See `flydigi/device.py` for the split and `flydigi/charger.py:require` for
the dock's own version of the gate below.

A **command-1 read** gives the model and main firmware. `DeviceType` is a
number per SKU, and Flydigi's own `FlydigiControllerFactory` dispatches on it.
Vader 5 Pro also needs a firmware check because the same model can speak
two different protocols.

`require` is the gate. Call it once per connection before anything writes:

    with device.Controller() as ctrl:
        identity.require(ctrl, "k5")        # raises WrongDevice otherwise
        mapping.write_config(ctrl, ...)

Inventory can identify unsupported pads. Check the guard before reading
configuration too, since a profile read can change the active slot.

**Refusing the wrong pad and choosing the right one are different jobs**, and
this module now does both. `require` is the first: it takes whatever
`find_device` handed over and decides whether it may be written to. The second
is `read_uid`, `read_nickname` and `write_nickname` at the bottom of this file
-- names for a particular pad, so a caller can ask for that one rather than for
whichever node sorted first. What turns those into a selection is
`flydigi/registry.py`; what turns a selection into a device the whole stack
agrees on is its `open_pad`.

The table is `docs/research/devices.md`, which is the same dispatch read
out of the SDK. Codes are Flydigi's, and they do not follow the product names:
`k2` is the Apex **4**, and there is no `k3` or `k4`.
"""
from . import motion
from .device import build, checksum


class WrongDevice(Exception):
    """A device answered, and it is not one this caller is willing to write to."""


class NicknameRefused(Exception):
    """The pad did not acknowledge a nickname write."""


# DeviceType -> DeviceCode, from `FlydigiControllerUtil.GetDeviceCodeById`. One
# entry per SKU rather than per model, which is why a single code owns several
# numbers -- 128 and 129 are the Apex 5 base model and the Eva edition, and
# SDL's own Flydigi driver recognises exactly that pair.
#
# `GetDeviceCodeById` maps neither `K5LZ = 136` nor `F5_DBZ = 144`, and never
# returns `fp1` or `fp2` for anything; those reach the dispatch only through
# `RecognizeDeviceCodeFromProductName`, which derives a code from the product
# string. The entries below marked "by name" are the enum's own names for those
# SKUs rather than something the dispatch produces, and they are here because
# this table exists so a refusal can say *what* it found.
DEVICE_TYPES = {
    24: "k1", 26: "k1", 29: "k1",
    84: "k2", 86: "k2", 87: "k2", 92: "k2", 93: "k2",
    102: "k2", 103: "k2", 104: "k2",
    128: "k5", 129: "k5", 133: "k5", 134: "k5", 135: "k5", 136: "k5",
    149: "k6", 150: "k6", 152: "k6",
    # `f3` is the plain Vader 3 alone; the three Pro SKUs are their own code.
    28: "f3",
    80: "f3p", 81: "f3p", 88: "f3p",
    85: "f4", 91: "f4",
    130: "f5", 144: "f5", 145: "f5",
    25: "fp1", 30: "fp1", 31: "fp1",                        # by name
    82: "fp2", 83: "fp2", 89: "fp2", 90: "fp2", 94: "fp2",  # by name
    95: "fp3",
    97: "fp3",                                              # by name
    132: "fp4", 146: "fp4", 147: "fp4", 148: "fp4",
}

# As Flydigi's own locales name them, so a refusal reads the way the box does.
# They have no strings for `fp1` or `fp2`; those two names follow the pattern
# and nothing else.
PRODUCT_NAMES = {
    "k1": "Apex 3",
    "k2": "Apex 4",          # not the Apex 2
    "k5": "Apex 5",
    "k6": "Apex 6",
    "f3": "Vader 3",
    "f3p": "Vader 3 Pro",
    "f4": "Vader 4",
    "f5": "Vader 5 Pro",
    "fp1": "Direwolf",
    "fp2": "Direwolf 2",
    "fp3": "Direwolf 3",
    "fp4": "Direwolf 4",
}

# Legacy models. Vader 5 Pro kept its DeviceType across a protocol change,
# so both discovery and the guard on a newly opened handle check firmware.
SUPPORTED = ("k5", "f5")


def firmware_error(found):
    """Return a refusal for unsupported Vader firmware, including missing versions."""
    if found["code"] != "f5":
        return None
    firmware = found["firmware"]
    native = found["native"]
    # Command 1 yields four dotted nibbles. 7.1.4.4 and 7.1.5.4 speak
    # legacy, 7.2.2.8 speaks GPA6. The exact transition is unknown.
    if not native and firmware and firmware.startswith("7.1."):
        return None
    version = firmware or "unknown"
    dialect = " (GPA6)" if native else ""
    return (f"Vader 5 Pro firmware {version}{dialect} cannot use the legacy driver. "
            "Configuration requires 7.1.x.x firmware.")


# What each model can do, keyed by DeviceCode. **Driving a pad and being able
# to ask it for a particular thing are different questions**, and conflating
# them is a trap with a specific shape: `registry.drivable_pads` filters on
# model and firmware, and the daemon fans the tier-1 vibration bind out to every
# pad it returns. Add a model to SUPPORTED that has no adaptive triggers and
# the daemon starts sending it command 82 at every game launch -- a command
# Flydigi's own software never sends to that pad. So the capability is asked
# for by name rather than inferred from "we support it".
#
# Only entries for models in SUPPORTED are load-bearing today. The Vader 5 line
# is here because the *shape* is what stops the trap, and because these facts
# are known: the whole Vader family are XInput pads with extra buttons, a gyro
# and adjustable sticks, and none of them has ever had adaptive triggers. What
# they have instead is a vibration motor in each trigger, which is the block at
# blob offset 154 that `MappingConfig.trigger_motor` already reads and writes.
#
#   adaptive_triggers -- force triggers: the six live effects, 81 and 82, and
#                        the stored block. `IsSupportForceTrigger`.
#   trigger_motors    -- a motor per trigger, blob offset 154.
#                        `IsSupportTriggerVibration`.
#   screen            -- the 160x80 panel and its upload.
#   factory_profile   -- the odd one out: not hardware, but whether this project
#                        holds that model's factory profile bytes. Restoring a
#                        single slot means *writing* a factory config, since the
#                        firmware's reset resets all four and ignores the slot it
#                        is given -- so it needs the real bytes for the real
#                        model. Writing an Apex 5's to a Vader would install a
#                        key table with nothing on C and Z and call it factory,
#                        so this asks per model rather than per project.
#
#                        **Both models have one now, and they are not equally
#                        good.** The Apex 5's was read off the pad here; the
#                        Vader 5's was translated from the file Space Station
#                        ships, which makes it what their own restore *writes*
#                        rather than what a factory Vader holds. That is a real
#                        difference and it is stated in `factory_config.py`
#                        rather than smoothed over -- but it is also the same
#                        bytes Space Station would send, which is the standard a
#                        restore has to meet and not a lower one.
CAPABILITIES = {
    "k5": {"adaptive_triggers": True, "trigger_motors": False, "screen": True,
           "factory_profile": True},
    "f5": {"adaptive_triggers": False, "trigger_motors": True, "screen": False,
           "factory_profile": True},
}


def require_capability(ctrl, capability, wait=0.6):
    """Refuse unless the device has the hardware `capability` names.

    `require` answers "is this a pad we drive"; this answers "can it do the
    thing I am about to send". Two pads are driven now and they do not have the
    same hardware, so the first question stopped being enough the moment `f5`
    joined SUPPORTED: a relay streaming trigger effects, or a screen upload,
    would otherwise open a Vader 5 quite happily and write to something that is
    not there. Costs the same one exchange, and is the same shape of refusal.
    """
    found = require(ctrl, wait=wait)
    if not can(found["code"], capability):
        raise WrongDevice(
            f"this is {found['name']}, which has no {capability.replace('_', ' ')}. "
            "The pad answered normally -- it is the right kind of device and the "
            "wrong model for this.")
    return found


def can(code, capability):
    """Whether this model has `capability`. Unknown models can nothing.

    Deliberately not "unknown means probably yes": a model nobody has listed is
    a model nobody has checked, and the failure this exists to prevent is
    sending a command to a pad that has no such hardware.
    """
    return bool(CAPABILITIES.get(code, {}).get(capability))


def code_for(device_type):
    """Flydigi's `DeviceCode` for a `DeviceType`, or None if it is not in the table.

    None is not an error on its own -- Flydigi ship SKUs faster than this table
    is updated, and a number missing from it is an unknown model rather than a
    broken read.
    """
    return DEVICE_TYPES.get(int(device_type))


def name_for(device_type):
    """A product name for an error message. Never raises."""
    code = code_for(device_type)
    if code is None:
        return f"an unrecognised Flydigi device (DeviceType {device_type})"
    from .gpa6 import SKUS
    name = SKUS.get(device_type, PRODUCT_NAMES.get(code, code))
    return f"{name} ({code}, DeviceType {device_type})"


def identify(ctrl, wait=0.6):
    """Use the same command-1 reply for inventory and firmware checks."""
    from . import gpa6
    native = getattr(ctrl, "dialect", None) == "gpa6"
    try:
        if native:
            info = gpa6.Protocol(ctrl).info()
        else:
            info = motion.read_info(ctrl, wait=wait)
            if info is None and getattr(ctrl, "unnumbered_legacy", False):
                # A 2401 receiver can keep its name across the GPA6 change.
                # Keep the handle in its legacy dialect. Only vader5.snapshot
                # and its discovery probe can opt in to further native reads.
                info = ctrl.probe_native_info(wait)
                if info and code_for(info["device_type"]) != "f5":
                    raise WrongDevice("Unexpected native device on the Vader receiver")
                native = True
    except gpa6.ProtocolError as exc:
        raise WrongDevice(str(exc)) from exc
    if not info or "device_type" not in info:
        raise WrongDevice(
            "no reply to the identify read -- press a button to wake the pad, "
            "which leaves the USB bus entirely when it sleeps")
    device_type = info["device_type"]
    if native:
        version = info["firmware"][0]
        firmware = ".".join(str((version >> s) & 15) for s in (12, 8, 4, 0)) if version else None
    else:
        firmware = info.get("main_firmware")
    return {
        "device_type": device_type,
        "code": code_for(device_type),
        "name": name_for(device_type),
        "firmware": firmware,
        "native": native,
        "info": info,
    }


def require(ctrl, *codes, wait=0.6):
    """Refuse to continue unless the device is one of `codes`. Returns identity.

    Defaults to what this project drives, so `require(ctrl)` is the ordinary
    call and naming a code is for a tool that genuinely wants another model.

    Costs one exchange, and belongs once per connection rather than once per
    write -- the device on the far end of an open handle does not change.
    """
    wanted = codes or SUPPORTED
    identity = identify(ctrl, wait=wait)
    error = firmware_error(identity)
    if error:
        raise WrongDevice(error)
    if identity["code"] not in wanted:
        expected = " or ".join(PRODUCT_NAMES.get(c, c) for c in wanted)
        raise WrongDevice(
            f"this is {identity['name']}, and that write is for {expected}. "
            "Flydigi pads share a vendor id and a report descriptor, so the "
            "device was opened normally -- only the identify read tells them "
            "apart.")
    return identity


def require_apex6_info(ctrl):
    """Read the native model and its actuator flags in a single exchange."""
    from . import gpa6
    try:
        info = gpa6.Protocol(ctrl).info()
    except gpa6.ReplyTimeout:
        raise  # the relay retries a sleeping or temporarily busy device
    except gpa6.ProtocolError as exc:
        raise WrongDevice(str(exc)) from exc
    if code_for(info["device_type"]) != "k6":
        raise WrongDevice("selected controller is not an Apex 6")
    return info


# --------------------------------------------------------------------------
# Which pad, rather than which model
# --------------------------------------------------------------------------
#
# `require` above answers "may this be written to". These answer "which one is
# this", which is a different question and the one a desk with two pads on it
# asks. Three names, in increasing order of what they cost and decreasing order
# of how stable they are:
#
#   * **uid** -- thirteen bytes, command 4, one exchange of its own.
#     **Measured**: this pad answered `14 20 6e 7a 1c 00 00 00 00 dc ba 3e 00`,
#     at the offset the SDK predicts. The one to key anything on.
#   * **mac** -- four bytes, free inside the command-1 reply, and **all zero on
#     this pad**. It was meant to be the cheap identifier and it is not one; see
#     `flydigi/motion.py:parse_mac` for the capture. Still read, still offered
#     as a selector, because a pad that does fill it in costs nothing to
#     support and because saying "it is empty here" is worth more than dropping
#     the field.
#   * **nickname** -- whatever the user typed, command 2 to read and 24 to
#     write. Not an identifier the pad guarantees, and the only one a person can
#     read out loud, which is what makes it worth having.
#
# **Reading is settled; writing is not.** Commands 1, 2 and 4 have all been sent
# to the pad on this desk and answered where the SDK said they would. Command 24
# has never been sent by anything here -- see `nickname_packet` for why sending
# Flydigi's own bytes is unlikely to work, and `tools/flydigi-devices name` for
# the one run that settles it.

CMD_READ_UID = 4
CMD_READ_NICKNAME = 2
CMD_WRITE_NICKNAME = 24

UID_LEN = 13
# **26, measured to the byte.** The payload starts at buf[5] in a 32-byte
# packet, which leaves 27 bytes -- but the pad stores `buf[4] - 1` of them,
# one more than the name, whether or not anything was written there. So a
# 27-byte name asks it to read past the end of the packet, and 27 and 28 both
# came back truncated to 26 with the tail lost. Refused rather than truncated
# here: a name silently shortened on the device is worse than a rejected one.
#
# Bytes, not characters. UTF-8 round-trips -- Cyrillic and CJK names were
# written and read back intact -- so a name of eight characters may be 24 bytes.
NICKNAME_MAX = 26


def answers(cmd_id):
    """`Controller.send`'s `until`, for a one-frame reply to `cmd_id`.

    **Worth passing, not optional.** Without an `until` these reads sit out the
    whole timeout, and the vendor node is not quiet while they do: it delivers
    input reports at about 970 Hz, so a 0.6 s wait appends some six hundred
    packets nobody wants and tests each one in Python. Three of those per pad,
    on a bus poll every ten seconds, is most of a second in a hot loop on the
    worker thread -- which the GUI thread then queues behind for the GIL every
    time a QML binding reads a model property. It shows up as the whole window
    dropping frames on a timer, with nothing on screen to blame for it.
    """
    def check(replies):
        # Their `IsAck` is the command byte alone, at data[2] before the report
        # id is put back. Anything else on the node is somebody else's reply.
        reply = replies[-1]
        return (len(reply) > 3 and reply[0] == motion.INPUT_REPORT_ID
                and reply[3] == cmd_id)
    return check


def _ask(ctrl, cmd_id, wait):
    """Send a bare command and return the reply that answers it, or None."""
    buf = build(cmd_id)
    buf[4] = 2
    buf[5] = checksum(buf, 3, 3 + buf[4])
    for reply in ctrl.send(buf, wait=wait, until=answers(cmd_id)):
        # Their `IsAck` is the command byte alone, at data[2] before the report
        # id is put back. Anything else on the node is somebody else's reply.
        if len(reply) > 3 and reply[0] == motion.INPUT_REPORT_ID \
                and reply[3] == cmd_id:
            return reply
    return None


def read_uid(ctrl, wait=0.6):
    """The pad's 13-byte uid as lower-case hex, or None if it does not answer.

    `ReadUidControllerCommandNewXInput`: command 4, payload from data[5] in
    their indexing and so from raw 6 in ours -- which is where every other
    single-frame reply puts its payload.
    """
    if getattr(ctrl, "dialect", None) == "gpa6":
        from .gpa6 import Protocol
        return Protocol(ctrl).uid()
    reply = _ask(ctrl, CMD_READ_UID, wait)
    if reply is None or len(reply) < 6 + UID_LEN:
        return None
    return "".join(f"{b:02x}" for b in reply[6 : 6 + UID_LEN])


def read_nickname(ctrl, wait=0.6):
    """The name stored on the pad, or None when it has never been given one.

    **The payload is at raw 6, like every other single-frame reply**, and this
    took writing a name to find out. It was read from raw 5 first, on the
    strength of `ReadNickNameControllerCommandNewXInput` slicing
    `data.Slice(4, data.Length - 6)` where the charger SDK slices from its own
    data[6] -- and an unnamed pad seemed to agree, answering 0x00 at raw 5,
    which is Flydigi's own test for an erased name. It was the index byte, zero
    for every single-frame reply. Writing "Desk" and reading it back settled it:

        04 5a a5 02 01 00 | 44 a5 73 6b 00 00 ...
                            ^^ raw 6

    So the two SDKs do not disagree after all, and the reference's own
    indexing for this one command is one byte off from every other.

    **A pad that has never been named does not answer with zeroes.** The one
    here shipped with `01 01 09 09 09 64 04 5e` in the field, and Flydigi's
    emptiness test -- first byte neither 0x00 nor 0xFF -- calls that a name, so
    Space Station shows it as one. Their test is kept, and a second one added:
    a field that is not printable text is not a name either. Showing
    `\\x01\\x01\\t\\t\\td\\x04^` in a device picker would be worse than showing
    nothing, and this is what a factory-fresh pad actually contains.
    """
    if getattr(ctrl, "dialect", None) == "gpa6":
        return None  # new global configuration codec, not legacy command 2
    reply = _ask(ctrl, CMD_READ_NICKNAME, wait)
    if reply is None or len(reply) < 8:
        return None
    raw = bytes(reply[6:]).split(b"\x00", 1)[0].split(b"\xff", 1)[0]
    if not raw or raw[0] in (0x00, 0xFF):
        return None
    try:
        name = raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None
    # `str.isprintable` is false for the control bytes a never-named pad holds,
    # and true for every name a person would type, spaces included.
    if not name or not name.isprintable():
        return None
    return name


def nickname_packet(name, reference=False):
    """The command-24 packet for `name`. Raises ValueError if it will not fit.

    **No checksum, and that is measured rather than lazy.** Three things about
    this command came out of writing names to the pad here and reading them
    back, and every one of them contradicts what the SDK suggests:

      * **It is not checksum-validated.** A packet with the checksum slot left
        at zero is acknowledged and stored, where a mapping packet with a bad
        checksum draws no reply at all.
      * **The pad stores `buf[4] - 1` bytes from buf[5]**, which is one more
        than the name. So a checksum written where the framing says -- at
        `3 + buf[4]`, immediately after the name -- is stored *as part of the
        name*: "Desk" with a checksum came back as `44 65 73 6b a5`, and
        without one as `44 65 73 6b`.
      * **Flydigi's builder is broken anyway**, for every name but a one-letter
        one::

            array[4] = (byte)(2 + bytes.Length);
            Array.Copy(bytes, 0, array, 5, bytes.Length);
            array[6] = array.Crc(3, 3 + array[4]);     // <- fixed index

        Index 6 is the right slot only when the name is a single byte. For
        anything longer it overwrites the name's second character: "Desk" sent
        their way is stored by the pad as `44 a5 73 6b`. Space Station's rename
        has never worked past one character, and the pad was never the reason.

    So the packet this builds carries the name and nothing after it.
    `reference=True` still produces their bytes exactly, which is how the above
    was established and how it can be re-checked.
    """
    raw = name.encode("utf-8")
    if not raw:
        raise ValueError("a nickname cannot be empty")
    if len(raw) > NICKNAME_MAX:
        raise ValueError(
            f"{name!r} is {len(raw)} bytes and the packet holds {NICKNAME_MAX}")
    buf = build(CMD_WRITE_NICKNAME)
    buf[4] = 2 + len(raw)
    buf[5 : 5 + len(raw)] = raw
    if reference:
        buf[6] = checksum(buf, 3, 3 + buf[4])
    return buf


def write_nickname(ctrl, name, wait=0.6, reference=False):
    """Name a pad, so a two-pad desk can be talked about. Returns the name.

    Verified by reading it back rather than by the ack, for the reason every
    write in `flydigi/settings.py` is: an ack carries the command id and nothing
    about what it changed. Here it matters more than usual -- the pad
    acknowledges this command whatever is in it, including Flydigi's own
    corrupted form, so the ack is worth nothing at all as evidence.
    """
    buf = nickname_packet(name, reference=reference)
    replies = ctrl.send(buf, wait=wait, until=answers(CMD_WRITE_NICKNAME))
    if not any(len(r) > 3 and r[3] == CMD_WRITE_NICKNAME for r in replies):
        raise NicknameRefused(
            f"the pad did not acknowledge the name {name!r} -- which it does "
            "even for a malformed packet, so silence here means it is not "
            "listening at all.")
    return read_nickname(ctrl, wait=wait)
