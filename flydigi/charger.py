# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""The CD2 charging dock.

Same `5a a5` envelope as the pad and a different report id, so the transport is
`device.Controller` with one byte changed:

    [0] report id 0x00 -- the dock declares no report ids at all
    [1] 0x5A
    [2] 0xA5
    [3] command id
    [4] length, counting bytes [3] and [4] themselves
    [5..] payload
    [3 + length] checksum, the 8-bit sum over [3, 3 + length)

Replies carry no report-id byte, so they start at the magic:

    [0] 0x5A  [1] 0xA5  [2] command id  [3] length  [4..] payload

**The reply checksum sits one slot earlier than a request's** -- at
`[2 + length]`, over `[2, 2 + length)`. Verified against every read this module
makes: heartbeat, uid, nickname, LED config, and the unsolicited status report.
The command-97 ack is the one exception seen, putting it at `[3 + length]`.
The Windows SDK matches the command byte. For lighting writes we also
check each acknowledgement against the Web Space Station framing rules
and confirm the header by reading it back.

**162 LEDs in a wedge**, 16 rows of 14, 15, 16, 15, 14, 13 ... down to 3.

Sizes and pacing, all from the SDK: a command is a 32-byte buffer, a data pack
is 64, packs carry 50 payload bytes each, and every pack waits for its own ack
before the next goes out -- there is no inter-packet delay anywhere in
Flydigi's stack, and no blind streaming either.

Measured on the dock here (firmware 0.0.3.9, DeviceType 0): a short output
report is accepted. 32-, 64- and 65-byte writes of the same heartbeat all drew
identical replies, so Linux hidraw not zero-padding the way hidapi-on-Windows
does costs nothing.

-> docs/research/devices.md
"""
import os

from . import device, motion
from .device import DeviceBusy, DeviceNotFound      # re-exported for callers
from .domain.models import DOCK_TYPES, is_cd2
from .domain import cd2
from .codecs import cd2 as lighting

PACKET_LEN = 32
PACK_PACKET_LEN = 64
REPORT_ID_OUT = 0x00

CMD_HEARTBEAT = 1
CMD_READ_NICKNAME = 2
CMD_READ_UID = 4
CMD_READ_LED = 20
CMD_WRITE_RGB_START = 22
CMD_WRITE_RGB_PACK = 23
CMD_WRITE_NICKNAME = 24
CMD_WRITE_LED_START = 97
CMD_WRITE_LED_PACK = 98

# Built but deliberately not wrapped. 175 resets the mapping config -- and
# Space Station's own "restore defaults" does not send it, it re-uploads the
# shipped default file instead, so what the firmware does with a bare 175 is
# unmeasured. 224 is firmware upgrade mode and 254 rewrites the device type;
# both are one-way trips on a device with no recovery documented, and the
# argument in docs/research/devices.md against aiming 31 at the pad's
# program chips applies here unchanged.
CMD_RESET_MAPPING = 175
CMD_UPGRADE_MODE = 224
CMD_WRITE_DEVICE_TYPE = 254

# Unsolicited, about once a second, and the only report the dock sends on its
# own. `ChargerProtocol.ParseData` singles it out and forwards it to a raw-data
# listener rather than treating it as an ack.
REPORT_STATUS = 239


class ProtocolError(Exception):
    pass


class WrongDock(Exception):
    """Something answered on a dock node, and it is not a CD2."""


def name_for(device_type, usb_product=None):
    if not is_cd2(device_type, usb_product):
        return None
    return DOCK_TYPES.get(device_type, f"Charging Dock 2 Pro (DeviceType {device_type})")


def require(dock, wait=0.5):
    """Refuse a dock this module does not know how to drive. Returns its info.

    One heartbeat, the same shape as `identity.require` for a pad, and for the
    same reason: writes are gated, reads are not. Call it once per connection
    before anything writes.

    Two layers, and the first is the stronger one. A gen-1 dock almost
    certainly cannot get past it: all sixteen charger commands are built
    `isNewProtocol: true` and not one uses the legacy default, so unlike the
    controller SDK -- where most command factories carry an XInput and a DInput
    twin beside the NewXInput one -- the charger SDK has no legacy dialect at
    all. A dock old enough to predate `5a a5` has nothing to answer with, and
    `read_info` raises before this gets a device type to look at. A new
    edition also needs the CD2 USB identity on this handle. The product
    string is only for diagnostics, since artwork can change that name.
    """
    info = read_info(dock, wait=wait)
    if not is_cd2(info["device_type"], info.get("usb_product")):
        name = device.hid_name(os.path.basename(dock.path)) or "unnamed"
        raise WrongDock(
            f"the device on {dock.path} ({name}) reports charger type "
            f"{info['device_type']}, which is not a CD2 -- refusing to write "
            f"to it. Flydigi's own SDK would treat it as one; this does not.")
    return info


def build(cmd_id, payload=b"", size=PACKET_LEN):
    buf = bytearray(size)
    buf[0] = REPORT_ID_OUT
    buf[1] = device.MAGIC1
    buf[2] = device.MAGIC2
    buf[3] = cmd_id
    buf[4] = 2 + len(payload)
    buf[5:5 + len(payload)] = payload
    buf[3 + buf[4]] = sum(buf[3:3 + buf[4]]) & 0xFF
    return buf


class Dock(device.Controller):
    """Open handle to the dock's command interface.

    Everything about holding the node -- the advisory `flock`, the re-entrant
    claim, draining stale replies -- is `device.Controller`'s and is right here
    unchanged. Only the node it opens and the packet it builds differ.

    The registry supplies an explicit path through the bus factory.
    """

    def command(self, cmd_id, payload=b"", wait=0.5, size=PACKET_LEN):
        return self.send(build(cmd_id, payload, size), wait=wait,
                         until=lambda seen: any(reply_for(r, cmd_id)
                                                for r in seen))


def reply_for(data, cmd_id):
    """True when `data` is this dock answering `cmd_id`.

    Match the magic and command byte. Lighting writes check the body separately.
    """
    return (len(data) > 3 and data[0] == device.MAGIC1
            and data[1] == device.MAGIC2 and data[2] == cmd_id)


def _ask(dock, cmd_id, what, *, minimum, wait):
    for data in dock.command(cmd_id, wait=wait):
        if not reply_for(data, cmd_id):
            continue
        # The command and length count towards the declared length. Ignore
        # HID padding so that a short reply cannot appear to report type 0.
        end = 2 + data[3]
        if end < minimum or end > len(data):
            raise ProtocolError(f"Truncated {what} reply")
        return data[:end]
    raise ProtocolError(f"no reply to the {what} read")


# --------------------------------------------------------------------------
# What the dock says about itself
# --------------------------------------------------------------------------

def read_info(dock, wait=0.5):
    """Heartbeat: the device type, firmware and the four switch states.

    Offsets are `HeartBeatCommand.ParseAckData`'s. Firmware is two bytes of
    packed nibbles, and Flydigi treat an all-zero version as "not reported".
    """
    data = _ask(dock, CMD_HEARTBEAT, "heartbeat", minimum=22, wait=wait)
    for switch in cd2.SWITCHES:
        if data[switch.offset] not in (0, 1):
            raise ProtocolError(f"invalid {switch.cli} flag in the dock heartbeat")
    version = (f"{data[16] >> 4}.{data[16] & 0xF}."
               f"{data[17] >> 4}.{data[17] & 0xF}")
    info = {
        "device_type": data[6],
        "chip_type": data[15] & 0xF,
        "firmware": None if set(version) <= {"0", "."} else version,
        **{switch.name: data[switch.offset] == 1 for switch in cd2.SWITCHES},
    }
    if getattr(dock, "usb_product", None) is not None:
        info["usb_product"] = dock.usb_product
    return info


def read_uid(dock, wait=0.5):
    data = _ask(dock, CMD_READ_UID, "uid", minimum=19, wait=wait)
    return "".join(f"{b:02x}" for b in data[6:19])


def read_nickname(dock, wait=0.5):
    """The stored nickname, or None when the dock has never been given one.

    `data[3] > 4` is Flydigi's own test for "there is a name here", and the
    first byte being 0x00 or 0xff is their test for an erased one.

    **The length is one shorter than Flydigi take.** They slice
    `data[6 : 6 + data[3] - 3]`, and the framing says that runs onto the
    checksum: the unset reply measured here is `5a a5 02 04 01 00 07`, so a
    length byte of 4 covers a two-byte payload with the checksum at `[2 +
    length]`. A name of n bytes therefore makes the length `4 + n` and puts the
    checksum at `[6 + n]` -- immediately after it. Taking `data[3] - 3` bytes
    from 6 takes the name and then the checksum, which shows up as one
    replacement character on the end of every name. Differing from the
    reference only where it is demonstrably wrong is the same call
    `motion.version_at_least` makes.
    """
    data = _ask(dock, CMD_READ_NICKNAME, "nickname", minimum=6, wait=wait)
    if data[3] <= 4:
        return None
    raw = data[6:6 + data[3] - 4]
    if not raw or raw[0] in (0x00, 0xFF):
        return None
    return raw.decode("utf-8", "replace").strip()


def write_nickname(dock, name, wait=0.5):
    """Name a dock, so two of them can be told apart by eye. Returns the name.

    Command 24, and **Flydigi's own builder for it is broken in both SDKs** --
    byte for byte the same code in `Flydigi.ChargerSdk` and
    `Flydigi.ControllerSdk`, putting the checksum at a fixed index 6 rather
    than at `3 + length`, which is only the same slot for a one-byte name. Here
    the packet comes from `build`, which puts it where the framing says; see
    `flydigi/identity.py:nickname_packet` for the same note on the pad's side
    and for the flag that sends their bytes instead.

    Never sent to hardware. The dock on this desk has no name, which is also
    why `read_nickname`'s set-name path is inferred rather than measured.
    """
    raw = name.encode("utf-8")
    if not raw:
        raise ValueError("a nickname cannot be empty")
    if len(raw) > PACKET_LEN - 6:
        raise ValueError(
            f"{name!r} is {len(raw)} bytes and the packet holds "
            f"{PACKET_LEN - 6}")
    replies = dock.send(build(CMD_WRITE_NICKNAME, raw), wait=wait,
                        until=lambda seen: reply_for(seen[-1], CMD_WRITE_NICKNAME))
    if not any(reply_for(r, CMD_WRITE_NICKNAME) for r in replies):
        raise ProtocolError(f"the dock did not acknowledge the name {name!r}")
    return read_nickname(dock, wait=wait)


def parse_status(data):
    """The unsolicited `239` report: whether a pad is docked, and its battery.

    Offsets are the service layer's (`ChargerRepository`'s raw-data handler).
    Measured with nothing in the dock, `docked` reads false, which fits; the
    battery byte has not been seen with a pad actually seated.
    """
    if not reply_for(data, REPORT_STATUS) or not 9 <= 2 + data[3] <= len(data):
        return None
    return {"docked": bool(data[7]), "battery": data[8]}


def describe_battery(level):
    """A docked pad's charge, in the pad's own steps rather than as a bare byte.

    The byte in report 239 is a *controller's* battery, reported by the dock, so
    it is read the way the controller's own is: `flydigi/motion.py` decodes
    command 1's battery nibble as 0..5 with **6 meaning charging**, and Space
    Station draws exactly that domain. A number printed on its own reads as a
    percentage or as one of eight steps, and this project has already had that
    bug once -- the app reported a full pad as five-eighths for months.

    **The scale is inferred, and the inference is the honest part.** Nothing has
    ever seen this byte with a pad actually seated: measured here with the dock
    empty it reads 0, and `docked` reads false, which fits and settles nothing.
    A seated pad is by definition charging, so 6 is what it is expected to say,
    which is precisely the value a bare number would render as "battery 6" --
    one more than full.
    """
    level = int(level)
    if level >= motion.CHARGING_LEVEL:
        return "charging"
    return f"{level}/{motion.MAX_LEVEL}"


def read_status(dock, wait=1.5):
    """Wait for one status report. The dock sends them about once a second."""
    # The frame this waits for is 239, not the heartbeat's own reply, so
    # `Dock.command`'s predicate is the wrong one and this sends directly.
    for data in dock.send(build(CMD_HEARTBEAT), wait=wait,
                          until=lambda seen: parse_status(seen[-1]) is not None):
        parsed = parse_status(data)
        if parsed is not None:
            return parsed
    return None


# --------------------------------------------------------------------------
# The four switches
# --------------------------------------------------------------------------

def set_switch(dock, change: cd2.SwitchChange, wait=0.5):
    """Send only the chosen flag. Acknowledgement is separate from readback."""
    switch = cd2.SWITCH_BY_NAME[change.name]
    replies = dock.command(switch.command, bytes((int(change.value),)), wait=wait)
    if not any(reply_for(r, switch.command) for r in replies):
        raise ProtocolError(f"the dock did not acknowledge {switch.cli}")


# --------------------------------------------------------------------------
# Lighting
# --------------------------------------------------------------------------

def read_led_config(dock, wait=0.5):
    """Read the header. Note the field order differs from the write's.

    A read answers mode, brightness, period, direction, count; a write
    serialises frame count, period, brightness, mode, direction, count. The
    transposition is Flydigi's and is easy to get backwards.
    """
    data = _ask(dock, CMD_READ_LED, "LED config", minimum=9, wait=wait)
    count = data[8]
    colours = []
    if 0 < count < 10:
        if len(data) < 9 + 3 * count:
            raise ProtocolError("Truncated LED palette")
        colours = [(data[9 + i * 3], data[9 + i * 3 + 1], data[9 + i * 3 + 2])
                   for i in range(count)]
    return lighting.LedConfig(mode=data[4], brightness=data[5], period=data[6],
                              direction=data[7], colours=colours,
                              use_colour_count=count)


def _acknowledges_led(reply, command, head=None):
    """Check status and, when present, the packet count and index.

    Web Space Station accepts two checksum positions. Command 97 has
    actually been seen using the later one. Keep support for short zero
    status replies until command 98 is captured across firmware versions.
    """
    if not reply_for(reply, command):
        return False
    for end in (2 + reply[3], 3 + reply[3]):
        if end >= len(reply) or reply[end] != sum(reply[2:end]) & 0xFF:
            continue
        payload = reply[4:end]
        if payload == b"\x00" or (head is not None and payload == head[:4] + b"\x00"):
            return True
    return False


def write_led_config(dock, blob, wait=1.0, progress=None, *, before_start=None):
    """Upload a whole LED config: one start packet, then the data in packs.

    `before_start` may refuse the upload after encoding, under the claim.
    Once started, never cancel the stream and leave partial frame memory.

    `progress` is called with a fraction from 0 to 1 as the packs go out. It
    exists because this is 487 packets and several seconds for an ordinary
    effect -- long enough that a window with no progress bar reads as hung, and
    long enough that a person needs to know it is not.

    **The frame count in the header must match the frames actually sent.**
    Measured here: a header claiming zero frames, with none supplied, left the
    dock cycling whatever was already in its frame memory -- fragments of the
    previous animation, then noise, then flat white. The buffer is not cleared
    by a config write, so a short write shows as corruption rather than as
    nothing happening.

    One deliberate divergence from the Windows SDK. They advertise
    `len(blob) // 50 + 1` packs while sending `ceil(len(blob) / 50)`, which
    agree except when the blob divides by 50 exactly -- and there they promise
    the dock one more pack than they send. This sends the true count. Their
    arithmetic is reachable: a Custom animation of 4 frames is 1950 bytes, 39
    packs against an advertised 40.
    """
    if (not isinstance(blob, bytes) or len(blob) < 6 or not blob[0]
            or len(blob) != 6 + 3 * blob[5] + 3 * cd2.LED_COUNT * blob[0]):
        raise ProtocolError("Incomplete dock LED transfer")
    packs = [blob[i:i + cd2.PACK_BYTES] for i in range(0, len(blob), cd2.PACK_BYTES)]
    total = len(packs)

    with dock.claim():
        start = bytes((10, 0, 0, (total >> 8) & 0xFF, total & 0xFF))
        if before_start is not None:
            before_start()
        if not any(_acknowledges_led(r, CMD_WRITE_LED_START)
                   for r in dock.command(CMD_WRITE_LED_START, start, wait=wait)):
            raise ProtocolError("the dock did not acknowledge the LED write")

        for index, pack in enumerate(packs):
            head = bytes(((total >> 8) & 0xFF, total & 0xFF,
                          (index >> 8) & 0xFF, index & 0xFF, len(pack)))
            try:
                replies = dock.command(CMD_WRITE_LED_PACK, head + pack,
                                       wait=wait, size=PACK_PACKET_LEN)
                if not any(_acknowledges_led(r, CMD_WRITE_LED_PACK, head) for r in replies):
                    raise ProtocolError("missing or mismatched acknowledgement")
            except (OSError, ProtocolError) as exc:
                raise ProtocolError(
                    f"Failed at pack {index} of {total} ({exc}). The dock may hold a partial "
                    "animation. Reconnect and upload the whole animation again.") from exc
            if progress is not None:
                progress((index + 1) / total)
    return total
