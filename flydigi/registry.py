# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Every Flydigi device attached, and which one the caller meant.

The bus factory enumerates command interfaces by family and opens one
path at a time. This module handles discovery, selection and ambiguity.
A selected path can move or be reused. Services verify the observed UID
and operation on the open handle under its claim before sending changes.

**What identifies a device.** Three names, cheapest first, and a caller may use
any of them:

    kind   how                              cost              stable
    ----   ------------------------------   ---------------   ---------------
    path   /dev/hidrawN                     free              no -- moves
    mac    command 1, pads only             the probe read    yes
    uid    command 4, pads and docks        one exchange      yes
    name   command 2, pads and docks        one exchange      until renamed

`key()` picks the best available one and writes it in a `uid:`/`mac:`/`path:`
form, which is what belongs in a config file -- `flydigi/prefs.py` stores the
Apex 5 daemon's primary pad that way. The desktop remembers its own selector.

**One probe is one exchange.** A pad's command-1 reply carries its device type,
address, battery, connection and all seven firmware versions at once, and a
dock's heartbeat carries its type, firmware and four switches, so an inventory
of the bus costs one read per device. `deep=True` adds the uid and the nickname,
two more each, and is what a list a person reads should ask for.

A silent interface remains listed for diagnosis. A sleeping controller
that has left the USB bus entirely has no interface to enumerate.
"""
import os

from . import device, identity, motion
from .domain.selectors import key, matches
from .drivers import access, bus, gpa6_capture
from .drivers.access import verify_legacy
from .domain.devices import Driver, Operation, Probe, driver_for, support, valid_uid
from .device import DeviceBusy, DeviceNotFound       # re-exported for callers

KIND_PAD = "pad"
KIND_DOCK = "dock"

# The handle factory owns transport selection.
FAMILIES = {KIND_PAD: device.FAMILY_PAD, KIND_DOCK: device.FAMILY_DOCK}
KINDS = tuple(FAMILIES)

# What to call each kind in a sentence. `device.FAMILY_NAMES` has these too, and
# says "controller" for a pad; a message about a missing one has always said
# "charging dock" rather than "dock", so both stay as they were written.
NOUNS = {KIND_PAD: "controller", KIND_DOCK: "charging dock"}

class Ambiguous(DeviceNotFound):
    """A selector matched more than one device. Never resolved by guessing."""


def _opener(kind):
    return {KIND_DOCK: bus.open_dock, KIND_PAD: bus.open_pad}[kind]


# --------------------------------------------------------------------------
# Looking
# --------------------------------------------------------------------------

def nodes(kind=KIND_PAD):
    """Every command interface of one kind, in node order. No exchanges."""
    return list(bus.find_nodes(FAMILIES[kind]))


def blank(path, kind):
    """The entry for a device nothing has been asked yet.

    Every key the probes below can fill is present and None, so a caller never
    has to test for a missing one -- a UI binding against `entry["battery"]`
    should not need to know whether the probe got that far.
    """
    return {
        "path": path,
        "kind": kind,
        "family": FAMILIES[kind],
        "product": device.hid_name(os.path.basename(path)),
        "mock": bus.is_mock(path),
        "device_type": None,
        "code": None,
        "model": None,
        "uid": None,
        "mac": None,
        "nickname": None,
        "firmware": None,
        "battery": None,
        "battery_steps": motion.MAX_LEVEL,
        "charging": None,
        "connect_type": None,
        "supported": False,
        "info": None,
        "error": None,
    }


def probe_pad(ctrl, entry, deep=False):
    """Fill in a pad's entry. One exchange, or three with `deep`."""
    from . import gpa6
    try:
        found = identity.identify(ctrl)
    except identity.WrongDevice as exc:
        entry["probe"] = (Probe.MALFORMED if exc.__cause__ else Probe.MISSING).value
        entry["error"] = str(exc)
        return entry

    entry["report_layout"] = access.layout(ctrl)
    info = found["info"]
    device_type = found["device_type"]
    code = found["code"]
    entry.update(info=info, device_type=device_type, code=code,
                 model=identity.model_name(device_type, info.get("usb_product")), mac=info["mac"],
                 battery=info["battery_level"], charging=info["charging"],
                 connect_type=info["connect_type"], firmware=found["firmware"])
    if found["dialect"] == "gpa6":
        entry.update(battery_steps=10,
                     dialect="gpa6", experimental=code == "k6",
                     features={k: info[k] for k in gpa6.FEATURES})
        driver = driver_for(access.observation(entry))
        if driver is None:
            entry["error"] = f"Unsupported GPA6 build for {found['name']} on firmware {found['firmware']}"
        elif deep:
            # Shallow discovery always stops at command 1, including on a
            # shared receiver. Publish the UUID and versions together only
            # after that driver's complete diagnostic exchange succeeds.
            try:
                reader = gpa6_capture.qualify(ctrl, driver, found=found)
                entry.update(uid=reader.uid, format_versions=reader.versions)
                if driver is Driver.VADER5:
                    entry["vader5_gpa6"] = True
            except (identity.WrongDevice, gpa6.ProtocolError) as exc:
                entry["error"] = str(exc)
        return entry
    entry["error"] = identity.firmware_error(found)
    if entry["error"]:
        return entry
    entry["supported"] = code in identity.SUPPORTED
    if deep:
        entry["uid"] = identity.read_uid(ctrl)
        entry["nickname"] = identity.read_nickname(ctrl)
    return entry


def probe_dock(dock, entry, deep=False):
    """Fill in a dock's entry. The heartbeat, plus uid and name when deep."""
    from . import charger
    try:
        info = charger.read_info(dock)
    except charger.ProtocolError as exc:
        entry["probe"] = Probe.MALFORMED.value
        entry["error"] = str(exc)
        return entry
    entry["info"] = info
    entry["device_type"] = info["device_type"]
    entry["model"] = charger.name_for(info["device_type"], info.get("usb_product"))
    entry["firmware"] = info["firmware"]
    entry["supported"] = entry["model"] is not None
    if deep:
        try:
            entry["uid"] = charger.read_uid(dock)
            entry["nickname"] = charger.read_nickname(dock)
        except charger.ProtocolError:
            pass
    return entry


def probe(path, kind, deep=False, skip_busy=False):
    """Open one node, ask it what it is, and close it again.

    Never raises for a device's own sake: a node that cannot be opened, is held
    by someone past the claim timeout, or answers nothing at all comes back as
    an entry carrying the reason. Only a caller asking about a path that is not
    there gets an exception, and that comes from the open.
    """
    entry = blank(path, kind)
    try:
        with _opener(kind)(path) as handle:
            if kind == KIND_DOCK:
                entry["report_layout"] = access.layout(handle)
                return probe_dock(handle, entry, deep=deep)
            # Hold one claim for the complete observation. A receiver may
            # identify as GPA6 even when the descriptor looks legacy.
            with handle.claim(timeout=0 if skip_busy else device.CLAIM_TIMEOUT):
                return probe_pad(handle, entry, deep=deep)
    except (OSError, DeviceBusy, DeviceNotFound, ValueError) as exc:
        state = (Probe.BUSY if isinstance(exc, DeviceBusy) else
                 Probe.MALFORMED if isinstance(exc, ValueError) else Probe.MISSING)
        entry.update(error=str(exc), probe=state.value)
        return entry


def list_devices(kinds=KINDS, deep=False, skip_busy=False):
    """Everything attached, of every kind asked for, in node order per kind.

    Costs one exchange per device, three with `deep`. Pads come before docks
    because that is the order `KINDS` is written in and the order a person
    thinks in, not because the bus says anything about it.
    """
    if isinstance(kinds, str):
        kinds = (kinds,)
    found = []
    for kind in kinds:
        for path in nodes(kind):
            found.append(probe(path, kind, deep=deep, skip_busy=skip_busy))
    return found


def list_pads(deep=False):
    return list_devices(KIND_PAD, deep=deep)


def drivable_pads(deep=False, capability=None):
    """Every attached pad this project is willing to write to.

    The fan-out list, for the one thing that acts on all of them at once: the
    daemon's tier-1 vibration bind is a pad-side setting with nothing host-side
    in the loop, so every pad can drive its own triggers from its own rumble
    and there is no reason to pick one. Everything else -- a driver rewriting
    trigger effects at 20 Hz, a relay presenting one DualSense -- holds a
    single pad and chooses it.

    `supported` accounts for both the legacy model and its firmware.

    **`capability` is the second question, and it is not the same one.** "This
    project drives that pad" does not mean "that pad can do the thing you are
    about to send". A caller fanning a command out to every pad has to say
    which hardware the command needs, or the day a model without it joins
    SUPPORTED every one of those callers starts writing to it -- silently,
    since a pad acknowledges the shape of a command it cannot act on. Naming
    the capability is what makes that a filter rather than a bug.
    See `identity.CAPABILITIES`.
    """
    found = [e for e in list_pads(deep=deep) if e["supported"]]
    if capability is None:
        return found
    return [e for e in found if identity.can(e.get("code"), capability)]


def list_docks(deep=True):
    return list_devices(KIND_DOCK, deep=deep)


# --------------------------------------------------------------------------
# Naming
# --------------------------------------------------------------------------

def label(entry):
    """What to call this device on screen or in a line of output.

    The nickname is first because it is the only name the user chose, and the
    whole point of naming a pad is that it wins over "Apex 5" when there are
    two of them.
    """
    return (entry.get("nickname") or entry.get("model")
            or entry.get("product") or entry["path"])


def describe(entry):
    """One line: what it is, what it is called, and what is wrong with it."""
    parts = [entry["path"], label(entry)]
    if entry.get("mock"):
        parts.append("MOCK")
    if entry.get("vader5_gpa6"):
        parts.append("experimental Vader GPA6 configuration")
    if entry.get("experimental"):
        parts.append("experimental grip haptics and configuration"
                     if entry.get("features", {}).get("haptic_grip")
                     else "experimental configuration; no linear grips reported")
    if entry.get("firmware"):
        parts.append(f"fw {entry['firmware']}")
    if entry.get("battery") is not None:
        parts.append(f"battery {entry['battery']}/{entry.get('battery_steps', motion.MAX_LEVEL)}"
                     if not entry.get("charging") else "charging")
    if entry.get("error"):
        parts.append(f"-- {entry['error']}")
    return "  ".join(parts)


def find(selector=None, kinds=KINDS, deep=True, *, skip_busy=False, require_unique=False):
    """The one device `selector` names. Raises rather than picking for you.

    `deep` by default: a selector may be a nickname or a uid, and neither is
    known without asking, so a lookup that did not ask would silently only ever
    match paths and macs.

    **A bare lookup takes the first device rather than refusing.** It is the
    same rule `open_device` follows and the same one `open_dock` always
    had: naming nothing is what every caller that has only ever seen one device
    does, and answering it with "that is ambiguous" would turn plugging in a
    second device into an error in the tools that have not been pointed at one.
    With `require_unique`, reject an ambiguous default and duplicate full
    identities even when a path or nickname singles out a row.
    """
    if selector is not None:
        selector = selector.strip()
        if not selector:
            raise DeviceNotFound("Empty device selector")
    kinds = (kinds,) if isinstance(kinds, str) else tuple(kinds)
    entries = list_devices(kinds, deep=deep, skip_busy=skip_busy)
    found = [e for e in entries if matches(e, selector)]
    if not found:
        raise DeviceNotFound(_nothing_matched(selector, kinds))
    if not selector:
        if require_unique and len(found) > 1:
            raise Ambiguous("Multiple devices found. Select one with --device uid:UID.")
        return found[0]
    if len(found) > 1:
        names = ", ".join(f"{e['path']} ({label(e)})" for e in found)
        raise Ambiguous(
            f"{selector!r} matches more than one device: {names}. Name one of "
            f"them exactly, or use its uid -- `flydigi-devices list` prints "
            f"both.")
    if require_unique and found[0].get("uid") and sum(
            e.get("uid") == found[0]["uid"] for e in entries) > 1:
        raise Ambiguous("Multiple devices have the selected UID.")
    return found[0]


def _nothing_matched(selector, kinds):
    what = " or ".join(NOUNS.get(k, k) for k in kinds)
    if selector:
        return (f"no {what} matches {selector!r} -- "
                f"`flydigi-devices list` prints what is attached")
    if KIND_PAD in kinds:
        return ("no Flydigi controller found -- press a button to wake the "
                "pad, since it leaves the USB bus entirely when it sleeps, or "
                "check the cable")
    return (f"no Flydigi {what} found -- check that it is plugged into the "
            f"host and not just into power")


def kind_of(path):
    """Which kind of device a node is, without opening it. None if unknown.

    From the product id's top nibble, the same partition `find_nodes` makes, so
    a path can be opened with the right handle class without an inventory of
    the bus first.
    """
    family = bus.family_of(path)
    return next((k for k, f in FAMILIES.items() if f == family), None)


def _node_selector(selector):
    """The path a selector names outright, or None if it names something else.

    A node is an exact answer already. Opening it directly rather than looking
    it up keeps `--device /dev/hidraw5` costing nothing, where resolving it
    would mean one exchange with every other device on the bus to confirm what
    the caller had already said.
    """
    text = selector.strip()
    if text.startswith("path:"):
        text = text[len("path:"):].strip()
    if text.startswith("/") or bus.is_mock(text):
        return text
    return None


# --------------------------------------------------------------------------
# Opening
# --------------------------------------------------------------------------

def open_device(selector=None, kinds=KINDS):
    """Open the device `selector` names. Bare, the first one of its kind.

    Bare is deliberately still first-in-node-order rather than an error: one
    device is the ordinary case, every existing caller passes nothing, and
    making them all choose would be this layer charging for a problem they do
    not have.
    """
    kinds = (kinds,) if isinstance(kinds, str) else tuple(kinds)
    if selector is not None and not selector.strip():
        raise DeviceNotFound("Empty device selector")
    if selector is None:
        for kind in kinds:
            for path in nodes(kind):
                return _opener(kind)(path)
        raise DeviceNotFound(_nothing_matched(None, kinds))
    node = _node_selector(selector)
    if node is not None:
        kind = kind_of(node)
        if kind in kinds:
            return _opener(kind)(node)
        if kind is None and len(kinds) == 1:
            # A path that sysfs says nothing about, with only one kind in
            # play -- take the caller at their word and let the open fail with
            # the kernel's own error rather than "no device matches".
            return _opener(kinds[0])(node)
    entry = find(selector, kinds)
    return _opener(entry["kind"])(entry["path"])


# The one sentence every tool's `--device` is described by. Written once so the
# flag cannot come to mean four slightly different things across nine scripts,
# which is what happened to `--uid` and `--device` before this layer existed.
DEVICE_HELP = ("which device: a node path, a uid or a prefix of one, a mac, or "
               "a nickname. `flydigi-devices list` prints all four")


def add_device_argument(parser, help=None):
    """Give an argparse parser the standard `--device`. Returns the parser."""
    parser.add_argument("--device", metavar="SELECTOR", default=None,
                        help=help or DEVICE_HELP)
    return parser


def open_pad(selector=None):
    """One pad, by any of its names. Still ungated -- `identity.require` gates.

    Selection and permission stay apart on purpose. This answers "which device",
    and it can be pointed at a Vader 5 quite deliberately; `identity.require`
    answers "may this be written to" and is the caller's own call to make, once
    per connection.
    """
    return open_device(selector, KIND_PAD)


def require_legacy_uid(uid):
    """Refuse an incomplete discovery result before falling back to its path."""
    if not valid_uid(uid, Driver.LEGACY):
        raise DeviceNotFound("Selected legacy device did not report a full UID")
    return uid


def open_verified_legacy(selector=None, *, kind=KIND_PAD, capability=None, expected_uid=None,
                         require_unique=False):
    """Open one legacy device and return the handle and verified observation.

    Named selectors bind to the full identity discovered at lookup. For a
    direct path or the legacy first-device default the first handle supplies
    the identity. Carry it across prompts and verify again under the claim.
    CD2 writes require unique discovery even for a path and bind its edition.
    """
    if selector is not None and not selector.strip():
        raise DeviceNotFound("Empty device selector")
    node = _node_selector(selector) if selector else None
    if require_unique or (selector and node is None):
        # Discovery must preserve direct node semantics. A missing path
        # cannot be satisfied by a different device with that nickname.
        lookup = f"path:{node}" if node is not None else selector
        entry = find(lookup, kind, require_unique=require_unique)
        uid = require_legacy_uid(entry.get("uid"))
        if expected_uid is not None and expected_uid != uid:
            raise DeviceNotFound(f"Selected {NOUNS[kind]} UID changed")
        expected_uid, selector = uid, entry["path"]
    handle = open_dock(selector) if kind == KIND_DOCK else open_pad(selector)
    try:
        with handle.claim():
            found = verify_legacy(handle, kind=kind, capability=capability,
                                  expected_uid=expected_uid)
            if require_unique and kind == KIND_DOCK and (
                    found["device_type"] != entry["device_type"]
                    or found.get("usb_product") != entry["info"].get("usb_product")):
                raise DeviceNotFound("Selected charging dock edition or USB product changed")
        return handle, found
    except BaseException:
        handle.close()
        raise


def open_verified_capable_pad(selector, capability):
    """Return the chosen handle and the identity observed under its claim."""
    if selector is not None:
        return open_verified_legacy(selector, capability=capability)
    for path in nodes(KIND_PAD):
        try:
            return open_verified_legacy(path, capability=capability)
        except (identity.WrongDevice, DeviceNotFound, DeviceBusy, OSError, ValueError):
            continue
    raise DeviceNotFound(f"no available controller with {capability.replace('_', ' ')}")


def open_capable_pad(selector, capability):
    """Open the selected pad, or the first available pad with this capability."""
    ctrl, _ = open_verified_capable_pad(selector, capability)
    return ctrl


def open_identified_pad(selector, *codes, expected_uid, skip_busy=False):
    """Return one verified handle and its immutable connection identity."""
    if selector is not None and not selector.strip():
        raise DeviceNotFound("Empty device selector")
    if selector and not _node_selector(selector):
        entry = (find(selector, KIND_PAD, skip_busy=True) if skip_busy
                 else find(selector, KIND_PAD, deep=True))
        if not entry.get("uid"):
            raise identity.WrongDevice("Selected controller did not report a UUID")
        if expected_uid is not None and entry["uid"] != expected_uid:
            raise identity.WrongDevice("Selected controller UUID changed during discovery")
        selector, expected_uid = entry["path"], entry["uid"]
    ctrl = open_pad(selector)
    try:
        with ctrl.claim(timeout=0 if skip_busy else device.CLAIM_TIMEOUT):
            target = access.identify_pad(ctrl, *codes, expected_uid=expected_uid)
        return ctrl, target
    except BaseException:
        ctrl.close()
        raise


def open_apex6(selector):
    """The Apex 6 CLI alone requires an unambiguous default Apex 6."""
    expected_uid = None
    if selector is None:
        entries = [e for e in list_pads(deep=True)
                   if e.get("code") == "k6" and e.get("uid") and not e.get("error")]
        if not entries:
            raise DeviceNotFound("no Apex 6 found; use FLYDIGI_MOCK_BUS=pad:k6 to emulate")
        if len(entries) > 1:
            raise Ambiguous("multiple Apex 6 pads found; select one with --device")
        selector, expected_uid = entries[0]["path"], entries[0]["uid"]
    return open_identified_pad(selector, "k6", expected_uid=expected_uid)


def resolve_vader5(selector):
    """Only a restricted deep probe with the full GPA6 UUID can qualify."""
    entry = find(selector, KIND_PAD)
    if not entry.get("vader5_gpa6"):
        raise identity.WrongDevice(entry.get("error") or "select a Vader 5 Pro GPA6 on firmware 7.2.2.8")
    target = access.resolve_target(access.observation(entry), Operation.EDIT)
    if target.driver is not Driver.VADER5:
        raise identity.WrongDevice("Expected a GPA6 Vader 5 Pro")
    return target


def selection_target(entry):
    """Freeze a usable discovery row. Opening its handle still verifies the UID.

    A connection can expose telemetry even if a particular editor cannot
    interpret the payloads. Each operation has its own format guards.
    """
    if entry.get("kind") != KIND_PAD or not entry.get("path") or entry.get("error"):
        return None
    try:
        target = access.resolve_target(access.observation(entry), Operation.CONNECT)
    except identity.WrongDevice:
        return None
    if target.driver is Driver.LEGACY and not entry.get("supported"):
        return None
    if target.driver is Driver.VADER5 and not entry.get("vader5_gpa6"):
        return None
    return target


class PadInventory:
    """Session choices from a single bus scan, independent of the UI.

    A duplicate UUID is ambiguous even if one of its rows is unusable.
    Identity includes the path, transport, build and formats. Changing
    charge level, nickname or the order of the rows doesn't replace it.
    """

    def __init__(self, entries):
        self._rows = {}
        self._pads = {}
        self._first = -1
        for index, entry in enumerate(entries):
            if entry["kind"] != KIND_PAD:
                continue
            self._pads[index] = entry
            if self._first < 0:
                self._first = index
            selector = self._normalize(key(entry))
            self._rows[selector] = -1 if selector in self._rows else index
        self._targets = {row: selection_target(entries[row]) for row in self._rows.values() if row >= 0}

    @staticmethod
    def _normalize(selector):
        return selector.lower() if selector.lower().startswith("uid:") else selector

    def row(self, selector):
        if selector.lower().startswith("uid:"):
            return self._rows.get(self._normalize(selector), -1)
        # A diagnostic row can gain a UUID when its full probe succeeds.
        # Keep its original path or MAC until that unique upgrade.
        found = [i for i, entry in self._pads.items() if matches(entry, selector)]
        return found[0] if len(found) == 1 else -1

    def restore(self, selector, *, startup):
        if not selector:
            return self._first
        row = self.row(selector)
        if startup and row < 0 and self._normalize(selector) not in self._rows:
            # Only an absent preference on initial startup may adopt the
            # sole usable controller. Never retarget an ambiguous or lost one.
            usable = [row for row, target in self._targets.items() if target]
            if len(usable) == 1:
                return usable[0]
        return row

    def target(self, row, driver=None):
        target = self._targets.get(row)
        if driver is not None and target and target.driver is not driver:
            return None
        return target

    def auto_targets(self):
        for row in self._targets:
            target = self.target(row, Driver.LEGACY)
            if target and support(target.observation, Operation.LIVE).available:
                yield row, target


def open_dock(selector=None):
    return open_device(selector, KIND_DOCK)
