# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Typed reports crossing the HID thread boundary.

Only the GUI port projects these onto Qt signals. Collections in observations
transfer to the recipient and are never reused for subsequent requests.
"""
from __future__ import annotations

from dataclasses import dataclass
from threading import Event
from typing import TYPE_CHECKING, Protocol

from flydigi.domain.devices import Driver
from flydigi.domain.native import EditResult, Snapshot

if TYPE_CHECKING:
    from flydigi.application.restore import Preview
    from flydigi.application.legacy_profiles import EditorBaseline, EditorSnapshot, ResetResult, SwitchCopy, WriteResult
    from .requests import ProfileWrite
    from flydigi.application.dock import Observation as DockObservation
    from flydigi.domain.dock import DockRequest, DockLights, SwitchRequest
    from .requests import LegacyProfileWrite, LegacyReset, LegacySwitchCopy
    from .requests import SettingsReply
    from .requests import VaderRequest
    from ..worker import DeviceWorker


class Report(Protocol):
    def notify(self, port: DeviceWorker) -> None: ...


@dataclass(frozen=True)
class RelaySessions:
    sessions: dict
    error: str

    def notify(self, port: DeviceWorker) -> None:
        port.relay_sessions.emit(self.sessions, self.error)


@dataclass(frozen=True)
class InfoChanged:
    info: dict

    def notify(self, port: DeviceWorker) -> None:
        port.info_changed.emit(self.info)


@dataclass(frozen=True)
class ProfileLoaded:
    raw: int
    value: Snapshot | bytes
    title: str

    def notify(self, port: DeviceWorker) -> None:
        port.profile_loaded.emit(self.raw, self.value, self.title)


@dataclass(frozen=True)
class LibraryFinished:
    driver: Driver
    entries: list
    message: str

    def notify(self, port: DeviceWorker) -> None:
        if self.driver is Driver.APEX6:
            port.library_finished.emit(self.entries, self.message)
        elif self.driver is Driver.VADER5:
            port.vader_library_finished.emit(self.entries, self.message)
        else:
            raise ValueError("Unsupported profile library format.")


@dataclass(frozen=True)
class LibraryRestored:
    selector: str
    snapshot: Snapshot

    def notify(self, port: DeviceWorker) -> None:
        port.library_restored.emit(self.selector, self.snapshot)


@dataclass(frozen=True)
class ProfileWriteFinished:
    request: LegacyProfileWrite
    result: WriteResult | None
    uncertain: bool

    def notify(self, port: DeviceWorker) -> None:
        port.profile_write_finished.emit(self.request, self.result, self.uncertain)


@dataclass(frozen=True)
class VibrationTestFinished:
    def notify(self, port: DeviceWorker) -> None:
        port.vibration_test_finished.emit()


@dataclass(frozen=True)
class VibrationApplied:
    name: str
    sides: str

    def notify(self, port: DeviceWorker) -> None:
        port.vibration_applied.emit(self.name, self.sides)


@dataclass(frozen=True)
class TransportChanged:
    state: dict

    def notify(self, port: DeviceWorker) -> None:
        port.transport_changed.emit(self.state)


@dataclass(frozen=True)
class ThirdPartyWritten:
    confirmed: bool

    def notify(self, port: DeviceWorker) -> None:
        port.third_party_written.emit(self.confirmed)


@dataclass(frozen=True)
class VersionsChanged:
    versions: dict

    def notify(self, port: DeviceWorker) -> None:
        port.versions_changed.emit(self.versions)


@dataclass(frozen=True)
class SettingsFinished:
    reply: SettingsReply

    def notify(self, port: DeviceWorker) -> None:
        port.settings_finished.emit(self.reply)


@dataclass(frozen=True)
class ScreenProgress:
    sent: int
    total: int

    def notify(self, port: DeviceWorker) -> None:
        port.screen_progress.emit(self.sent, self.total)


@dataclass(frozen=True)
class ScreenFinished:
    complete: bool

    def notify(self, port: DeviceWorker) -> None:
        port.screen_finished.emit(self.complete)


@dataclass(frozen=True)
class LightingLoaded:
    blob: bytes
    uid: str
    slot: int

    def notify(self, port: DeviceWorker) -> None:
        port.lighting_loaded.emit(self.blob, self.uid, self.slot)


@dataclass(frozen=True)
class LightingWritten:
    packets: int
    saved: bool
    blob: bytes
    uid: str
    slot: int
    committed: EditorBaseline | None

    def notify(self, port: DeviceWorker) -> None:
        port.lighting_written.emit(self.packets, self.saved, self.blob, self.uid, self.slot, self.committed)


@dataclass(frozen=True)
class LightingWriteFailed:
    blob: bytes
    uid: str
    slot: int

    def notify(self, port: DeviceWorker) -> None:
        port.lighting_write_failed.emit(self.blob, self.uid, self.slot)


@dataclass(frozen=True)
class LegacyLightingUncertain:
    uid: str

    def notify(self, port: DeviceWorker) -> None:
        port.legacy_lighting_uncertain.emit(self.uid)


@dataclass(frozen=True)
class MacroRecordingReady:
    stop: Event

    def notify(self, port: DeviceWorker) -> None:
        port.macro_recording_ready.emit(self.stop)


@dataclass(frozen=True)
class MacroRecorded:
    stop: Event
    steps: list | None
    error: str

    def notify(self, port: DeviceWorker) -> None:
        port.macro_recorded.emit(self.stop, self.steps, self.error)


@dataclass(frozen=True)
class NativeStatus:
    state: tuple[int, ...]

    def notify(self, port: DeviceWorker) -> None:
        port.native_status.emit(self.state)


@dataclass(frozen=True)
class LegacyStatus:
    raw: int

    def notify(self, port: DeviceWorker) -> None:
        port.legacy_status.emit(self.raw)


@dataclass(frozen=True)
class ActiveChanged:
    slot: int

    def notify(self, port: DeviceWorker) -> None:
        port.active_changed.emit(self.slot)


@dataclass(frozen=True)
class SwitchCopyFinished:
    request: LegacySwitchCopy
    result: SwitchCopy | None

    def notify(self, port: DeviceWorker) -> None:
        port.switch_copy_finished.emit(self.request, self.result)


@dataclass(frozen=True)
class ProfileResetFinished:
    request: LegacyReset
    result: ResetResult | None

    def notify(self, port: DeviceWorker) -> None:
        port.profile_reset_finished.emit(self.request, self.result)


@dataclass(frozen=True)
class DevicesChanged:
    entries: list

    def notify(self, port: DeviceWorker) -> None:
        port.devices_changed.emit(self.entries)


@dataclass(frozen=True)
class ScanFinished:
    def notify(self, port: DeviceWorker) -> None:
        port.scan_finished.emit()


@dataclass(frozen=True)
class VaderSnapshotFinished:
    uid: str
    message: str

    def notify(self, port: DeviceWorker) -> None:
        port.vader_snapshot_finished.emit(self.uid, self.message)


@dataclass(frozen=True)
class VaderConfigFinished:
    request: VaderRequest
    observed: Snapshot | Preview | list | tuple[int, ...] | None
    message: str
    reload: bool

    def notify(self, port: DeviceWorker) -> None:
        port.vader_config_finished.emit(self.request, self.observed, self.message, self.reload)


@dataclass(frozen=True)
class VaderRecordingReady:
    request: VaderRequest

    def notify(self, port: DeviceWorker) -> None:
        port.vader_recording_ready.emit(self.request)


@dataclass(frozen=True)
class PadSelected:
    selector: str

    def notify(self, port: DeviceWorker) -> None:
        port.pad_selected.emit(self.selector)


@dataclass(frozen=True)
class PadUnavailable:
    def notify(self, port: DeviceWorker) -> None:
        port.pad_unavailable.emit()


@dataclass(frozen=True)
class BackendChanged:
    code: str
    uid: str

    def notify(self, port: DeviceWorker) -> None:
        port.backend_changed.emit(self.code, self.uid)


@dataclass(frozen=True)
class Apex6LightingLoaded:
    data: bytes
    uid: str
    slot: int

    def notify(self, port: DeviceWorker) -> None:
        port.apex6_lighting_loaded.emit(self.data, self.uid, self.slot)


@dataclass(frozen=True)
class CurrentProfileLoaded:
    request: object
    snapshot: Snapshot | EditorSnapshot | None

    def notify(self, port: DeviceWorker) -> None:
        port.current_profile_loaded.emit(self.request, self.snapshot)


@dataclass(frozen=True)
class Apex6LightingWritten:
    result: EditResult
    uid: str

    def notify(self, port: DeviceWorker) -> None:
        port.apex6_lighting_written.emit(self.result, self.uid)


@dataclass(frozen=True)
class Apex6ProfileWritten:
    request: ProfileWrite
    snapshot: Snapshot

    def notify(self, port: DeviceWorker) -> None:
        port.apex6_profile_written.emit(self.request, self.snapshot)


@dataclass(frozen=True)
class Apex6ProfileWriteFailed:
    request: ProfileWrite

    def notify(self, port: DeviceWorker) -> None:
        port.apex6_profile_write_failed.emit(self.request)


@dataclass(frozen=True)
class Apex6ReloadRequired:
    uid: str
    slot: int

    def notify(self, port: DeviceWorker) -> None:
        port.apex6_reload_required.emit(self.uid, self.slot)


@dataclass(frozen=True)
class ProfileWriteRefused:
    message: str

    def notify(self, port: DeviceWorker) -> None:
        port.profile_write_refused.emit(self.message)


@dataclass(frozen=True)
class ProfileLoadFailed:
    slot: int

    def notify(self, port: DeviceWorker) -> None:
        port.profile_load_failed.emit(self.slot)


@dataclass(frozen=True)
class DockState:
    request: DockRequest
    state: DockObservation

    def notify(self, port: DeviceWorker) -> None:
        state = self.state
        lights = state.lights
        port.dock_state.emit(self.request, {
            "selector": self.request.selector,
            "uid": state.uid,
            "nickname": state.nickname,
            "info": dict(state.switches, device_type=state.device_type, firmware=state.firmware,
                         chip_type=state.chip_type),
            "lighting": dict(mode=lights.mode, period=lights.period, direction=lights.direction,
                             brightness=lights.brightness, colours=lights.colours),
            "status": None if state.docked is None else dict(docked=state.docked, battery=state.battery),
        })


@dataclass(frozen=True)
class DockSwitch:
    request: SwitchRequest
    confirmed: bool

    def notify(self, port: DeviceWorker) -> None:
        port.dock_switch.emit(self.request, self.confirmed)


@dataclass(frozen=True)
class DockProgress:
    request: DockRequest
    fraction: float

    def notify(self, port: DeviceWorker) -> None:
        port.dock_progress.emit(self.request, self.fraction)


@dataclass(frozen=True)
class DockFinished:
    request: DockRequest
    complete: bool
    observed: DockLights | None = None

    def notify(self, port: DeviceWorker) -> None:
        port.dock_finished.emit(self.request, self.complete, self.observed)


@dataclass(frozen=True)
class DockFailed:
    request: DockRequest
    message: str

    def notify(self, port: DeviceWorker) -> None:
        port.dock_failed.emit(self.request, self.message)


@dataclass(frozen=True)
class DockStatus:
    request: DockRequest
    text: str

    def notify(self, port: DeviceWorker) -> None:
        port.dock_status.emit(self.request, self.text)


@dataclass(frozen=True)
class Status:
    text: str

    def notify(self, port: DeviceWorker) -> None:
        port.status.emit(self.text)


@dataclass(frozen=True)
class Failed:
    message: str

    def notify(self, port: DeviceWorker) -> None:
        port.failed.emit(self.message)
