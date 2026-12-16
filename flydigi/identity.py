# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Which Flydigi device is on the other end, and what it is allowed to be sent.

Family detection prevents confusing a dock with a controller. Different
controller models and firmware generations can share a family, product ID
and even a receiver name. Always identify the handle used for an operation.
See docs/research/devices.md for the model table and historical protocols.

A **command-1 read** gives the model and main firmware. `DeviceType` is a
number per SKU, and Flydigi's own `FlydigiControllerFactory` dispatches on it.
Vader 5 Pro also needs a firmware check because the same model can speak
two different protocols.

Inventory can identify unsupported pads. Use the verified access layer
before reading configuration or writing, since even reading an inactive
legacy slot may activate it. The model check here is only one part of that
decision. The access layer also checks identity, framing and current support.
"""
from . import motion
from .domain.builds import firmware_name
from .domain.models import (
    CAPABILITIES, DEVICE_TYPES, PRODUCT_NAMES, SKU_NAMES, SUPPORTED, UID_LEN, can, code_for, firmware_error,
)
from .codecs.legacy.framing import build, checksum


class WrongDevice(Exception):
    """A device answered, and it is not one this caller is willing to write to."""


class NicknameRefused(Exception):
    """The pad did not acknowledge a nickname write."""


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


def model_name(device_type):
    """Use the edition name where known, keeping the family code for capabilities."""
    return SKU_NAMES.get(device_type) or PRODUCT_NAMES.get(code_for(device_type))


def name_for(device_type):
    """A product name for an error message. Never raises."""
    code = code_for(device_type)
    if code is None:
        return f"an unrecognised Flydigi device (DeviceType {device_type})"
    name = model_name(device_type) or code
    return f"{name} ({code}, DeviceType {device_type})"


def identify(ctrl, wait=0.6):
    """Use the same command-1 reply for inventory and firmware checks."""
    from . import gpa6
    dialect = getattr(ctrl, "dialect", "legacy")
    if dialect not in ("legacy", "gpa6"):
        raise WrongDevice("Unknown controller protocol")
    try:
        if dialect == "gpa6":
            info = gpa6.Protocol(ctrl).info()
        else:
            info = motion.read_info(ctrl, wait=wait)
            if info is None and getattr(ctrl, "unnumbered_legacy", False):
                # A 2401 receiver can keep its name across the GPA6 change.
                # Keep the handle in its legacy dialect. The dedicated Vader
                # driver can opt in to further GPA6 requests.
                info = ctrl.probe_gpa6_info(wait)
                if info and code_for(info["device_type"]) != "f5":
                    raise WrongDevice("Unexpected GPA6 device on the Vader receiver")
                dialect = "gpa6"
    except gpa6.ProtocolError as exc:
        raise WrongDevice(str(exc)) from exc
    if not info or "device_type" not in info:
        raise WrongDevice(
            "no reply to the identify read -- press a button to wake the pad, "
            "which leaves the USB bus entirely when it sleeps")
    device_type = info["device_type"]
    if dialect == "gpa6":
        version = info["firmware"][0]
        firmware = firmware_name(version) if version else None
    else:
        firmware = info.get("main_firmware")
    return {
        "device_type": device_type,
        "code": code_for(device_type),
        "name": name_for(device_type),
        "firmware": firmware,
        "dialect": dialect,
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
    """Read the GPA6 model and its actuator flags in a single exchange."""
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
# Command 24 was checked with ASCII, Cyrillic and CJK names. See
# nickname_packet for the vendor checksum variant and readback behavior.

CMD_READ_UID = 4
CMD_READ_NICKNAME = 2
CMD_WRITE_NICKNAME = 24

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


def _ask(ctrl, cmd_id, wait, *, single_attempt=False):
    """Send a bare command and return the reply that answers it, or None."""
    buf = build(cmd_id)
    buf[4] = 2
    buf[5] = checksum(buf, 3, 3 + buf[4])
    options = {"single_attempt": True} if single_attempt and getattr(ctrl, "unnumbered_legacy", False) else {}
    for reply in ctrl.send(buf, wait=wait, until=answers(cmd_id), **options):
        # Their `IsAck` is the command byte alone, at data[2] before the report
        # id is put back. Anything else on the node is somebody else's reply.
        if len(reply) > 3 and reply[0] == motion.INPUT_REPORT_ID \
                and reply[3] == cmd_id:
            return reply
    return None


def read_uid(ctrl, wait=0.6, *, single_attempt=False):
    """The pad's 13-byte uid as lower-case hex, or None if it does not answer.

    `ReadUidControllerCommandNewXInput`: command 4, payload from data[5] in
    their indexing and so from raw 6 in ours -- which is where every other
    single-frame reply puts its payload.
    """
    if getattr(ctrl, "dialect", None) == "gpa6":
        from .gpa6 import Protocol
        return Protocol(ctrl).uid()
    reply = _ask(ctrl, CMD_READ_UID, wait, single_attempt=single_attempt)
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
