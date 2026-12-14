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
