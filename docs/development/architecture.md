# Architecture

For the CLI, desktop and runtime assessment at `4d28e2c`, see the
[architecture review](architecture-review.md). The [migration plan](architecture-plan.md)
describes the proposed boundaries, implementation order and acceptance tests.

## Repository layout

| Path | Responsibility |
|---|---|
| `flydigi/` | Python transport, protocol, profiles, effects, relays, setup, registry and mocks |
| `xhaptics/` | Live and offline Go renderer, mixer and motor routing |
| `gui/` | PySide6/Kirigami desktop application |
| `tools/` | Runtime commands, setup utilities, probes, simulators, and generators |
| `tests/` | Backend, Qt model/shell, and QML tests |
| `udev/` | Device-access rules |
| `pipewire/` | Retained negative-result experiment; not installed |
| `docs/` | [Guides, reference, development and research](../README.md) |

## Selection and settings

See the [migration record](architecture-progress.md) for verified phases.
The registry projects discovery as dictionaries for display. Freeze a row
with [observation](../../flydigi/drivers/access.py). A [support decision](../../flydigi/domain/devices.py)
can require more evidence. Only a verified target carries a driver and
complete UID. Relay-only rows let the owner stop a session. They confer
no permission to write to a controller.

Open the selected handle through the [bus](../../flydigi/drivers/bus.py)
and registry. Keep the original identity through reconnect. Hold the claim
from live verification through the last readback and any guarded recovery.
The restricted Vader reader owns its native 2401 probe. Ordinary legacy
handles retain the legacy command restrictions.

CLI and Qt submit [setting changes](../../flydigi/application/settings.py)
in protocol units. The [drivers](../../flydigi/drivers/settings.py)
verify the same target, dispatch once and report observed state. Legacy
reads back individual settings. Apex verifies the global block and guards
rollback. Vader requires the reviewed profile and recovery publication.
Check retirement before dispatch. After dispatch, finish verification and
any needed recovery even if the request has retired.

## Desktop development

Development setup, QML architecture, type generation, and static checks are in
[gui/README.md](../../gui/README.md). The current `pyproject.toml` is PySide tooling
metadata, not a complete installable-package definition. Keep its explicit file list
in sync when adding or moving GUI modules and QML files.

## Host helper API

The session bus name is `org.openflydigi.HostHelper` at
`/org/openflydigi/HostHelper`. `GetInfo` on the interface of the same name
returns the API version and the owner's update instructions. Version 1 uses
`org.openflydigi.HostHelper1` for `GetGameDetection`, `SetGameDetection`,
`SetStartAtLogin`, `ListRelays` and `StopRelay`. The tray uses the additional
`ListEmulationSessions` and `StopEmulation` methods for both relay types.

Both listing methods project the same [public session fields](../../flydigi/ds5_session.py)
as the [local fallback](../../flydigi/host_client.py). Version 1 defaults
absent optional flags, including `fusion_triggers`, to false. The private
start time stays with the ownership record used to verify a PID before stop.

## Shared preferences

The [games preference store](../../flydigi/storage/preferences.py) locks a
stable sidecar, reads the current document, applies only the pending field
edits and publishes a complete file atomically. [Prefs](../../flydigi/prefs.py)
tracks a batch separately from its last published snapshot. A failed
publication discards that batch. The caller receives the IDs of all changed
games, including concurrent edits, or a request to refresh every row when
recovering from an invalid document.
