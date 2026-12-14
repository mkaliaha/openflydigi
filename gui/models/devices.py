# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Every Flydigi device attached, and which one the window is showing.

The app drove "the pad" for its whole life: one worker, one handle, whichever
node sorted first. That is right for one pad and wrong for two, and it is wrong
in a way nothing on screen could show -- the header said "Apex 5 connected" and
meant "an Apex 5 connected".

This is the list behind the picker. It holds an entry per device from
`flydigi/registry.py`, remembers which pad and which dock are selected, and
turns a selection into the one thing the rest of the app needs: a **selector**,
the stable name a device can be reopened by after it has slept and come back
under a different node number.

**Two selections, one picker.** A pad and a dock are not alternatives -- the
Lighting page belongs to a pad and the Dock page to a dock -- so choosing a dock
must not make the pad pages go blank, and choosing a pad must not forget which
of two docks was being worked on. So `currentIndex` is what the picker moves and
what decides which pages the window offers, while `pad` and `dock` each remember
the last device of their kind. Selecting one of a kind is what changes that
kind's selector, and nothing else.

The picker remembers its last explicit controller in desktop settings.
The Apex 5 game engine uses a separate preference for its single-pad routes.
xHaptics Auto stores a separate list of enabled games for each native UUID.

Nothing here opens a device. Enumerating costs an exchange per device and
blocks; `gui/worker.py` does it on its thread and hands the result here.
"""
from PySide6.QtCore import (Property, QAbstractListModel, QModelIndex, QSettings, Qt, QUrl,
                            Signal, Slot)
from PySide6.QtQml import QmlElement

from flydigi import ds5_session, factory_config, identity, prefs, registry
from flydigi.domain.devices import Operation, support
from flydigi.drivers.access import observation, resolve_target

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

# One per kind, since the sidebar's icon and the picker's have to agree and
# there is no third place to put them.
ICONS = {registry.KIND_PAD: "input-gaming",
         registry.KIND_DOCK: "battery-full-charging"}


def detail(entry):
    """The second line of a picker row: what it is, and what is wrong with it.

    Never the nickname, which is the first line. This is what distinguishes two
    devices that a person has not named -- so it leads with the model and the
    node, which are the only things two identical pads do not share.
    """
    parts = [entry.get("model") or entry.get("product") or "unrecognised"]
    if entry.get("mock"):
        parts.append("mock")
    parts.append(entry["path"])
    if entry.get("error"):
        parts.append(entry["error"])
    elif entry.get("vader5_gpa6"):
        parts.append("experimental GPA6 configuration")
    elif entry.get("code") == "k6" and entry.get("dialect") == "gpa6":
        parts.append("experimental configuration")
    elif not entry.get("supported"):
        parts.append("not driven by this app")
    return " · ".join(parts)


def _supports_dualsense(entry):
    return support(observation(entry), Operation.RELAY).available


@QmlElement
class DevicesModel(QAbstractListModel):
    """The attached devices, as a list a picker and a page can both bind to.

    **A row is decoded when the bus reports, not when a delegate reads.** The
    entries the worker hands over are raw probe results; a label is a fallback
    chain through four fields, a detail line is a list joined together, and a
    selector picks the best of three names. `data` did all three per read, and
    the picker in the sidebar header reads them on every page. `_set_entries` is
    the one place `_entries` is assigned and it rebuilds the decoded rows in the
    same breath, so nothing can put an entry in without the row following it.
    """

    LabelRole = Qt.UserRole + 1
    DetailRole = Qt.UserRole + 2
    KindRole = Qt.UserRole + 3
    PathRole = Qt.UserRole + 4
    SelectorRole = Qt.UserRole + 5
    IconRole = Qt.UserRole + 6
    MockRole = Qt.UserRole + 7
    SupportedRole = Qt.UserRole + 8
    BatteryRole = Qt.UserRole + 9
    ChargingRole = Qt.UserRole + 10
    FirmwareRole = Qt.UserRole + 11
    NicknameRole = Qt.UserRole + 12
    ModelRole = Qt.UserRole + 13
    UidRole = Qt.UserRole + 14
    ErrorRole = Qt.UserRole + 15
    CodeRole = Qt.UserRole + 16
    BatteryStepsRole = Qt.UserRole + 17
    Vader5Gpa6Role = Qt.UserRole + 18

    # Which roles each field of a probe entry feeds, so a poll that found one
    # number different can say which number rather than replacing the row. The
    # derived roles are the reason this is not one field to one role: a label
    # falls back through four fields, a detail line reads six.
    #
    # A field that reaches no role at all is listed with an empty tuple, so
    # that a field this table has never heard of is distinguishable from one it
    # has decided about -- see `_moved_roles`, which treats the unknown as
    # every role. `family` and `device_type` are identity the label never
    # shows, `code` feeds `model` upstream in `flydigi/registry.py` and its own
    # role here, since a pad's key list and its capabilities both depend on it,
    # `info` is the raw reply the entry was built from, and `connect_type` is
    # read from the pad's own model rather than from here.
    FIELD_ROLES = {
        "path": (PathRole, LabelRole, DetailRole, SelectorRole),
        "kind": (KindRole, IconRole),
        "product": (LabelRole, DetailRole, ModelRole),
        "model": (LabelRole, DetailRole, ModelRole),
        "nickname": (NicknameRole, LabelRole),
        "uid": (UidRole, SelectorRole),
        "mac": (SelectorRole,),
        "mock": (MockRole, DetailRole),
        "supported": (SupportedRole, DetailRole),
        "vader5_gpa6": (Vader5Gpa6Role, DetailRole),
        "error": (ErrorRole, DetailRole),
        "battery": (BatteryRole,),
        "battery_steps": (BatteryStepsRole,),
        "charging": (ChargingRole,),
        "firmware": (FirmwareRole,),
        "family": (),
        "device_type": (),
        "code": (CodeRole,),
        "connect_type": (),
        "info": (),
    }

    countChanged = Signal()
    currentChanged = Signal()
    padChanged = Signal()
    daemonPadsChanged = Signal()
    preferenceFailed = Signal(str)
    preferencesSaved = Signal(object)
    relayTargetChanged = Signal()
    dockChanged = Signal()
    # Asking the worker to look at the bus, since enumerating blocks.
    refreshRequested = Signal()
    snapshotRequested = Signal(str, str, str)  # node, full UUID, destination
    snapshotChanged = Signal()
    # A device was selected: the worker drops whatever handle it held.
    padSelected = Signal(str)
    dockSelected = Signal(str)

    def __init__(self, parent=None, settings=None, desktop=None):
        super().__init__(parent)
        self._entries = []
        # One decoded row per entry, keyed by role, plus the three tallies the
        # page and the sidebar bind to. Both are filled in by `_set_entries`.
        self._rows = []
        self._pad_count = 0
        self._dock_count = 0
        self._has_mock = False
        self._current = -1
        # The worker may drive only a present pad with a unique UUID. Keep its
        # target separate from the wanted pad, which survives an unplug.
        self._available_pad = ""
        self._snapshot_pending = ""
        self._snapshot_message = ""
        self._dock = ""
        self._available_dock = ""
        self._prefs = settings if settings is not None else prefs.Prefs()
        self._desktop = desktop if desktop is not None else QSettings("openflydigi", "openflydigi")
        saved = self._desktop.value("desktop/lastPad", "", type=str)
        self._pad = saved if ds5_session.full_selector(saved) else ""
        self._first_scan = True
        self._daemon_pads = self._daemon_choices()

    # -- the list ----------------------------------------------------------

    def roleNames(self):
        return {
            self.LabelRole: b"label", self.DetailRole: b"detail",
            self.KindRole: b"kind", self.PathRole: b"path",
            self.SelectorRole: b"selector", self.IconRole: b"iconName",
            self.MockRole: b"mock", self.SupportedRole: b"supported",
            self.Vader5Gpa6Role: b"vader5Gpa6",
            self.BatteryRole: b"battery", self.ChargingRole: b"charging",
            self.BatteryStepsRole: b"batterySteps",
            self.FirmwareRole: b"firmware", self.NicknameRole: b"nickname",
            self.ModelRole: b"model", self.UidRole: b"uid",
            self.ErrorRole: b"error",
        }

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._entries)

    def _decode(self, entry):
        """One probe result, as the fields a delegate and a page will ask for."""
        return {
            self.LabelRole: registry.label(entry),
            self.DetailRole: detail(entry),
            self.KindRole: entry["kind"],
            self.PathRole: entry["path"],
            self.SelectorRole: registry.key(entry),
            self.IconRole: ICONS.get(entry["kind"], "network-card"),
            self.MockRole: bool(entry.get("mock")),
            self.Vader5Gpa6Role: bool(entry.get("vader5_gpa6")),
            self.SupportedRole: bool(entry.get("supported") or
                                     (entry.get("code") == "k6" and entry.get("dialect") == "gpa6")),
            self.BatteryRole: (-1 if entry.get("battery") is None
                               else int(entry["battery"])),
            self.BatteryStepsRole: int(entry.get("battery_steps", 5)),
            self.ChargingRole: bool(entry.get("charging")),
            self.FirmwareRole: entry.get("firmware") or "",
            self.NicknameRole: entry.get("nickname") or "",
            self.ModelRole: entry.get("model") or entry.get("product") or "",
            self.UidRole: entry.get("uid") or "",
            self.ErrorRole: entry.get("error") or "",
            self.CodeRole: entry.get("code") or "",
        }

    def _set_entries(self, entries):
        """Take a new list of probe results, decoding as they land.

        The only assignment to `_entries` there is. Everything derived from the
        list -- the rows, and the three tallies below -- is rebuilt here, so a
        caller cannot leave one of them describing the previous bus.
        """
        self._entries = entries
        self._rows = [self._decode(entry) for entry in entries]
        self._pad_count = sum(1 for e in entries
                              if e["kind"] == registry.KIND_PAD)
        self._dock_count = sum(1 for e in entries
                               if e["kind"] == registry.KIND_DOCK)
        self._has_mock = any(e.get("mock") for e in entries)

    def data(self, index, role=Qt.DisplayRole):
        row = index.row()
        if not 0 <= row < len(self._rows):
            return None
        return self._rows[row].get(self.LabelRole if role == Qt.DisplayRole
                                   else role)

    @Property(int, notify=countChanged)
    def count(self):
        return len(self._entries)

    # -- what the worker hands back ----------------------------------------

    @Slot(list)
    def devicesReceived(self, entries):
        """Replace the list, keeping the selection pointed at the same device.

        By selector, not by row. A pad that sleeps and returns lands on a
        different node and may sort somewhere else entirely, and a picker that
        held its row number would silently be showing a different device.

        A device that is gone leaves the selection alone rather than clearing
        it: `pad` and `dock` are what the app reopens by, and forgetting the
        pad because it dozed off during a config edit would lose the edit.

        **An unchanged bus is not news, and saying it was cost the whole window
        its frame rate.** This arrives every ten seconds whether or not anything
        moved, and a reset destroys and rebuilds every delegate attached to the
        model -- including the picker in the sidebar header, which is on screen
        on *every* page. The result was a hitch across the entire application
        twice a minute, with nothing on the page responsible for it and no way
        to tell from the symptom which page was at fault.

        A probe of an idle bus is deep-equal to the last one: the fields are
        identity, firmware, nickname, and a battery level that is a 0..5 integer
        moving a few times an hour. So the common case compares equal and
        returns.

        **And when it does not compare equal, that is usually still the same
        devices.** The battery level is the field that moves on its own, and it
        moves without anything being plugged in or unplugged -- so treating an
        unequal probe as a new list put the whole window through the rebuild
        this guard exists to prevent, just a few times an hour instead of twice
        a minute. A row set that has not changed does not need a reset: the same
        devices in the same order are updated in place with `dataChanged`, which
        leaves every delegate where it is, and a reset is kept for a bus that
        really has gained or lost something.
        """
        entries = list(entries)
        if entries == self._entries:
            # An empty first scan ends startup too. A later hotplug must
            # wait for the remembered controller instead of adopting another.
            self._first_scan = False
            return
        previous = self._current_view()
        if self._same_devices(entries):
            self._update_in_place(entries)
        else:
            self.beginResetModel()
            self._set_entries(entries)
            self.endResetModel()
            self.countChanged.emit()
        self._reselect(previous[1])
        self._first_scan = False
        choices = self._daemon_choices()
        if choices != self._daemon_pads:
            self._daemon_pads = choices
            self.daemonPadsChanged.emit()
        self.relayTargetChanged.emit()
        if self._current_view() != previous:
            self.currentChanged.emit()

    def _current_view(self):
        """The picker properties sharing currentChanged, before a bus update."""
        return (self._current, self.currentKind, self.currentLabel, self.currentCode,
                self.capabilities, self.currentVader5Gpa6)

    def _same_devices(self, entries):
        """Whether this is the same devices in the same order as now.

        By selector and kind, which is what `registry.key` exists to be: the
        stable name a device keeps across a sleep. A pad that answers carries a
        uid -- `gui/worker.py` probes deep -- so its key is `uid:…` and moving
        to another hidraw node does not change it. That is the point: the
        picker keeps its row and its selection through a sleep.

        A device that does *not* answer has no uid and falls back to its node,
        so an unresponsive pad that moves does read as a different device and
        takes the reset path. That is also right -- there is nothing else to
        identify it by.
        """
        if len(entries) != len(self._entries):
            return False
        return all(registry.key(now) == row[self.SelectorRole]
                   and now["kind"] == row[self.KindRole]
                   for now, row in zip(entries, self._rows))

    def _update_in_place(self, entries):
        """Same devices, different readings. Say which readings.

        `count` cannot have moved -- the lists are the same length -- but
        `dockCount`, `padCount` and `hasMock` are notified by `countChanged`
        and by nothing else, so they are compared across the swap rather than
        assumed unchanged. A device changing kind under a stable selector is
        not something the bus does; a binding that quietly went stale would be
        very hard to see, and the comparison is three integers.
        """
        previous = self._entries
        tallies = (self._pad_count, self._dock_count, self._has_mock)
        self._set_entries(entries)
        for row, (was, now) in enumerate(zip(previous, entries)):
            roles = self._moved_roles(was, now)
            if not roles:
                # Something moved in a field no role reads -- the raw info
                # blob, most often. Nothing on screen is describing it.
                continue
            index = self.index(row, 0)
            self.dataChanged.emit(index, index, sorted(roles))
        if tallies != (self._pad_count, self._dock_count, self._has_mock):
            self.countChanged.emit()

    def _moved_roles(self, was, now):
        """Which roles differ between two readings of one device."""
        roles = set()
        for field in set(was) | set(now):
            if was.get(field) == now.get(field):
                continue
            fed = self.FIELD_ROLES.get(field)
            if fed is None:
                # A field this model has never been told about. Reporting every
                # role costs one row's worth of reads; reporting none would
                # leave a delegate showing something the bus has stopped
                # saying.
                return set(self.roleNames())
            roles.update(fed)
        return roles

    def _reselect(self, previous_kind):
        pad_row = (self._row_for(self._pad, registry.KIND_PAD) if self._pad
                   else self._row_for_kind(registry.KIND_PAD))
        # An absent preference may fall back to the sole usable controller
        # at startup. An ambiguous UUID or a later hotplug must never retarget it.
        if (self._first_scan and self._pad and pad_row < 0
                and not any(row[self.KindRole] == registry.KIND_PAD
                            and row[self.SelectorRole].lower() == self._pad.lower()
                            for row in self._rows)):
            usable = [i for i in range(len(self._rows)) if self._selectable_pad(i)]
            if len(usable) == 1:
                pad_row = usable[0]
        self._adopt_dock()
        dock_row = self._row_for(self._dock, registry.KIND_DOCK)
        if dock_row >= 0 and (previous_kind == registry.KIND_DOCK
                              or (pad_row < 0 and not self._pad)):
            self._current = dock_row
        else:
            self._current = pad_row
        self._set_pad(pad_row)

    def _adopt_dock(self):
        """Point the dock pages at a dock nobody has explicitly chosen.

        The daemon has no dock preference. Opening the window with only a
        dock attached should load the dock page as soon as discovery ends.
        """
        wanted = self._dock
        if not any(row[self.KindRole] == registry.KIND_DOCK and row[self.SelectorRole] == wanted
                   for row in self._rows):
            first = self._row_for_kind(registry.KIND_DOCK)
            if first >= 0:
                wanted = self._rows[first][self.SelectorRole]
        self._set_dock(wanted)

    def _set_dock(self, wanted, *, explicit=False):
        """Keep the pick through an unplug, never its authorization to write."""
        row = self._row_for(wanted, registry.KIND_DOCK)
        available = ""
        if row >= 0 and support(observation(self._entries[row]), Operation.SETTING).available:
            available = wanted
        changed = wanted != self._dock
        self._dock = wanted
        if explicit or available != self._available_dock:
            self._available_dock = available
            self.dockSelected.emit(available)
        if changed:
            self.dockChanged.emit()

    def _row_for(self, selector, kind):
        selector = selector.strip()
        if not selector:
            return -1
        matches = [row for row, entry in enumerate(self._entries)
                   if entry["kind"] == kind and registry.matches(entry, selector)]
        return matches[0] if len(matches) == 1 else -1

    def _row_for_kind(self, kind):
        for row, decoded in enumerate(self._rows):
            if decoded[self.KindRole] == kind:
                return row
        return -1

    # -- the selection -----------------------------------------------------

    @Property(int, notify=currentChanged)
    def currentIndex(self):
        return self._current

    @currentIndex.setter
    def currentIndex(self, row):
        self.select(int(row))

    def _selectable_pad(self, row):
        entry = self._entries[row]
        decoded = self._rows[row]
        selector = decoded[self.SelectorRole]
        return (decoded[self.KindRole] == registry.KIND_PAD
                and (decoded[self.SupportedRole] or decoded[self.Vader5Gpa6Role])
                and not entry.get("error") and not entry.get("relay_only")
                and ds5_session.full_selector(selector)
                and self._row_for(selector, registry.KIND_PAD) == row)

    def replacement_pad(self, row):
        """Return the controller selector this choice would replace ours with."""
        if 0 <= row < len(self._rows):
            entry = self._rows[row]
            if entry[self.KindRole] != registry.KIND_DOCK and entry[self.SelectorRole] != self._pad:
                return entry[self.SelectorRole]
        return ""

    def selectable_pad_row(self, selector):
        """A confirmation can outlive a bus refresh or a change of node."""
        if not ds5_session.full_selector(selector):
            return -1
        row = self._row_for(selector, registry.KIND_PAD)
        # A unique relay row still offers Stop. _set_pad keeps it out of
        # the worker's write targets and the saved desktop preference.
        if row >= 0 and (self._entries[row].get("relay_only") or self._selectable_pad(row)):
            return row
        return -1

    def _set_pad(self, row, explicit=False):
        """Keep the desired selector across an absence and publish the usable UUID."""
        target = ""
        if row >= 0:
            decoded = self._rows[row]
            selector = decoded[self.SelectorRole]
            if self._pad != selector and (decoded[self.UidRole] or explicit or not self._pad):
                self._pad = selector
                self.padChanged.emit()
            if (decoded[self.UidRole] and not decoded[self.Vader5Gpa6Role]
                    and not self._entries[row].get("relay_only")
                    and self._row_for(selector, registry.KIND_PAD) == row):
                target = selector
            if explicit and self._selectable_pad(row):
                self._desktop.setValue("desktop/lastPad", selector)
        if explicit or target != self._available_pad:
            self._available_pad = target
            self.padSelected.emit(target)

    def _daemon_choices(self):
        choices = [{"selector": "", "label": "Automatic · First available Apex 5"}]
        saved = self._prefs.primary_pad()
        for row, entry in enumerate(self._entries):
            if (not entry.get("supported") or not identity.can(entry.get("code"), "adaptive_triggers")
                    or not self._selectable_pad(row)):
                continue
            choices.append({"selector": registry.key(entry),
                            "label": f"{registry.label(entry)} · {entry['uid']}"})
        # A saved device can be offline. Never silently replace its selector,
        # including a manually configured name or UID prefix.
        if saved and not any(item["selector"] == saved for item in choices):
            choices.append({"selector": saved, "label": f"Saved selection · {saved}"})
        return choices

    @Property("QVariantList", notify=daemonPadsChanged)
    def daemonPads(self):
        return self._daemon_pads

    @Property(int, notify=daemonPadsChanged)
    def daemonPadIndex(self):
        saved = self._prefs.primary_pad() or ""
        return next(i for i, item in enumerate(self._daemon_pads) if item["selector"] == saved)

    @Slot(str)
    def setDaemonPad(self, selector):
        """Choose the Apex 5 engine's target without touching the open editor."""
        previous = self._prefs.primary_pad()
        if selector == (previous or ""):
            return
        if not any(item["selector"] == selector for item in self._daemon_pads):
            return
        self._prefs.set_primary_pad(selector)
        try:
            changed = self._prefs.save()
        except OSError as exc:
            self.preferenceFailed.emit(f"Could not save the game daemon controller. {exc}")
        else:
            self.preferencesSaved.emit(changed)
        self.refreshDaemonPads()

    def refreshDaemonPads(self):
        self._daemon_pads = self._daemon_choices()
        self.daemonPadsChanged.emit()

    def relay_target(self):
        row = self._row_for(self._pad, registry.KIND_PAD)
        if row < 0 or self.currentIsDock or self._rows[row][self.Vader5Gpa6Role]:
            return "", "", False
        entry = self._entries[row]
        if not ds5_session.full_selector(registry.key(entry)):
            return "", "", False
        can_start = _supports_dualsense(entry) and not entry.get("relay_only")
        return registry.key(entry), entry.get("code"), can_start

    def vader5_target(self):
        """Track the selected, unique GPA6 Vader even while viewing a dock."""
        row = self._row_for(self._pad, registry.KIND_PAD)
        if row < 0 or not self._rows[row][self.Vader5Gpa6Role] or not self._selectable_pad(row):
            return None
        observed = observation(self._entries[row])
        if not support(observed, Operation.SETTING).available:
            return None
        target = resolve_target(observed, Operation.SETTING)
        return target.observation.path, target.uid

    @Property(str, notify=padChanged)
    def pad(self):
        """The selector for the pad every pad page is showing."""
        return self._pad

    @Property(str, notify=dockChanged)
    def dock(self):
        """The selector for the dock the dock pages are showing."""
        return self._dock

    @Property(str, notify=currentChanged)
    def currentKind(self):
        if 0 <= self._current < len(self._rows):
            return self._rows[self._current][self.KindRole]
        # An empty bus shows the pad pages: they are what the app is for, and
        # they already say "looking for a controller" when there is none. A
        # window that offered nothing but a device list until something was
        # plugged in would be a worse answer to the same state.
        return registry.KIND_PAD

    @Property(bool, notify=currentChanged)
    def currentIsDock(self):
        return self.currentKind == registry.KIND_DOCK

    @Property(bool, notify=currentChanged)
    def currentVader5Gpa6(self):
        return (0 <= self._current < len(self._rows)
                and self._rows[self._current][self.Vader5Gpa6Role])

    @Property(str, notify=currentChanged)
    def currentCode(self):
        """The DeviceCode of the pad on screen, or "" when none is.

        What the profile pages need in order to know which buttons the pad in
        front of them has -- an Apex 5 has no C and no Z, and every Vader
        declares both. Deliberately the *pad* rather than `_current`, which
        follows a dock too: choosing a dock must not blank the key list of the
        pad whose pages are still built.
        """
        # `_row_for` on the pad selector, not `_row_for_kind`, which answers
        # "the first pad on the bus" -- a different device the moment there are
        # two, and the wrong answer for a question about the selected one.
        row = self._row_for(self._pad, registry.KIND_PAD)
        if not 0 <= row < len(self._rows):
            return ""
        return self._rows[row][self.CodeRole]

    @Property("QVariantMap", notify=currentChanged)
    def capabilities(self):
        """Presentation for the selected controller, including an owned relay.

        An exclusive relay can retain Stop while its controller is busy.
        Workers always recheck eligibility before sending output.
        """
        row = self._row_for(self._pad, registry.KIND_PAD)
        if row < 0 or self._rows[row][self.Vader5Gpa6Role]:
            return {}
        entry = self._entries[row]
        caps = dict(identity.CAPABILITIES.get(entry.get("code"), {}))
        # A running relay can own the HID interface. Keep its Stop control visible.
        if entry.get("code") == "k6":
            for key in ("trigger_haptic", "haptic_grip"):
                caps[key] = bool(entry.get("features", {}).get(key))
            caps["playback"] = entry.get("playback", {})
        caps["dualsense_relay"] = bool(_supports_dualsense(entry) or entry.get("relay_only"))
        presets = factory_config.FACTORY_LIGHTING.get(entry.get("device_type"), ())
        caps["factory_lighting_slots"] = [i for i, preset in enumerate(presets) if preset is not None]
        return caps

    @Property(bool, notify=currentChanged)
    def adaptiveTriggers(self):
        return bool(self.capabilities.get("adaptive_triggers"))

    @Property(bool, notify=currentChanged)
    def triggerTravel(self):
        return bool(self.capabilities.get("trigger_travel"))

    @Property(str, notify=currentChanged)
    def currentLabel(self):
        if 0 <= self._current < len(self._rows):
            return self._rows[self._current][self.LabelRole]
        return ""

    @Property(int, notify=countChanged)
    def dockCount(self):
        """How many docks are attached, which is what puts the pages on offer."""
        return self._dock_count

    @Property(int, notify=countChanged)
    def padCount(self):
        return self._pad_count

    @Property(bool, notify=countChanged)
    def hasMock(self):
        """Whether anything on this bus is a fake, so a view can say so."""
        return self._has_mock

    # -- what QML calls ----------------------------------------------------

    @Slot()
    def refresh(self):
        self.refreshRequested.emit()

    @Property(bool, notify=snapshotChanged)
    def snapshotBusy(self):
        return bool(self._snapshot_pending)

    @Property(str, notify=snapshotChanged)
    def snapshotMessage(self):
        return self._snapshot_message

    @Slot(str, QUrl)
    def exportSnapshot(self, uid, url):
        """Resolve the card's original UUID again after the file dialog closes."""
        if self._snapshot_pending:
            return
        row = self._row_for("uid:" + uid, registry.KIND_PAD)
        if (len(uid) != 32 or row < 0 or not self._rows[row][self.Vader5Gpa6Role]
                or self._entries[row].get("relay_only")):
            self._snapshot_message = "Cannot identify the original Vader 5 Pro. Refresh the device list."
        elif not url.toLocalFile():
            self._snapshot_message = "Choose a local file for the snapshot."
        else:
            self._snapshot_pending = uid
            self._snapshot_message = f"Reading the active profile from Vader 5 Pro {uid}…"
            self.snapshotRequested.emit(self._rows[row][self.PathRole], uid, url.toLocalFile())
        self.snapshotChanged.emit()

    @Slot(str, str)
    def snapshotFinished(self, uid, message):
        if uid and uid == self._snapshot_pending:
            self._snapshot_pending = ""
            self._snapshot_message = f"Vader 5 Pro {uid} · {message}"
            self.snapshotChanged.emit()

    @Slot(int)
    def select(self, row):
        if not 0 <= row < len(self._entries):
            return
        changed = row != self._current
        self._current = row
        decoded = self._rows[row]
        if decoded[self.KindRole] == registry.KIND_DOCK:
            self._set_dock(decoded[self.SelectorRole], explicit=True)
        else:
            self._set_pad(row, explicit=True)
        self.relayTargetChanged.emit()
        if changed:
            self.currentChanged.emit()

    @Slot(int, result="QVariant")
    def entry(self, row):
        """One row as a plain dict, for a details panel."""
        if 0 <= row < len(self._entries):
            return dict(self._entries[row])
        return {}
