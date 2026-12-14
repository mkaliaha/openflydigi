# Architecture

For the CLI, desktop and runtime assessment at `ae4c5ca`, see the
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

See the [migration record](architecture-progress.md) and [controller family review](controller-families.md) for verified phases.
The registry projects discovery as dictionaries for display. Freeze a row
with [observation](../../flydigi/drivers/access.py). A [support decision](../../flydigi/domain/devices.py)
can require more evidence. Only a verified target carries a driver and
complete UID. Relay-only rows let the owner stop a session. They confer
no permission to write to a controller.

Open the selected handle through the [bus](../../flydigi/drivers/bus.py)
and registry. Keep the original identity through reconnect. Hold the claim
from live verification through the last readback and any guarded recovery.
The restricted Vader reader owns the GPA6 probe on the 2401 receiver.
Ordinary legacy handles retain the legacy command restrictions.

CLI and Qt submit [setting changes](../../flydigi/application/settings.py)
in protocol units. The [drivers](../../flydigi/drivers/settings.py)
verify the same target, dispatch once and report observed state. Legacy
reads back individual settings. A GPA6 profile transaction covers all four
RAM blocks even when changing a single field. Both editors serialize
settings against the latest verified profile. Only an independent endpoint
can acquire a fresh review when the page has none. The standalone Apex
global API retains its [settings recovery record](../../flydigi/storage/gpa6_settings.py).
An unverifiable rollback blocks all slots of that UUID until a full read
validates global RAM too.
Check retirement before dispatch. After dispatch, finish verification and
any needed recovery even if the request has retired.

## Command adapters and legacy profiles

[The command inventory](../../flydigi/host/commands.py) identifies the
adapter, script, package name and source-installed host subset. Every
public tool imports a `main(argv, context)`. Each parser leaf registers a
handler and an effect with the [command boundary](../../flydigi/cli/common.py).
Resolve the effect from parsed values before opening a controller. In
particular, an Apex query with `--save` requires permission to persist even
when the data edit is empty. The Steam wrapper preserves its literal
separator and child exit code.

Use [legacy codecs](../../flydigi/codecs/legacy/) for byte layouts and
lossless edits. Keep builders private to an edit. One packed value carries
a profile and any separate macro transfer. The [operation layer](../../flydigi/application/legacy_profiles.py)
distinguishes passive status, selecting reads and browsing with restoration.
[Claimed sessions](../../flydigi/drivers/legacy_sessions.py) bind the
verified target to [LegacyPad](../../flydigi/drivers/legacy_family.py).
This base owns passive status, raw bank selection, reset, Apply and Save.
The concrete variants handle trigger replay and macro activation. Derive
the macro transfer from the actual layout. Before command 166 the family
checks the mapping, macro bytes and lighting against the reviewed bank.
Only the submitted editor contributes new bytes. The paired result lets
both views clear the saved state without discarding later local edits.
Keep [packet transfers](../../flydigi/drivers/legacy_profiles.py)
independent of the UI. The caller
supplies the separately licensed factory data for a reset.

Switch copy normalizes the running source one packet at a time. A lost
acknowledgement permits cleanup only from the old bytes or the expected
step result on the original device and bank. The outcome records source
verification separately from acknowledgement of command 171. Recovery
never saves the normalized source to flash.

## GPA6 profiles

[Gpa6Pad](../../flydigi/drivers/gpa6_pad.py) owns passive status, verified
reads, selection, editor writes, settings and restore. The [capture
reader](../../flydigi/drivers/gpa6_capture.py) uses the adapter's qualified
protocol. It binds the four RAM IDs to their named fields, decodes the
same diagnostics and checks the final fingerprints and UUID. Slot selection
and standalone probes use the same [eligibility checks](../../flydigi/drivers/targets.py).
The restricted receiver still requires the exact Vader build, report
layout and command permissions.

The [common CLI](../../flydigi/cli/gpa6_profiles.py) owns profile commands,
including lazy discovery, scope, consent, publication and verification.
Entry points supply selection, defaults, help, output and additional
commands. Register a new shared command once. Test it on [both entry
points](../../tests/test_gpa6_cli.py), including its behavior before the
first device read and on an unconfirmed reply.

An explicit switch verifies the outgoing backup and rereads all four
blocks before granting selection. Recheck fingerprints, formats, build,
active state and full UID at dispatch. Verify the destination after the
single A2. A passive A1 can trigger a read but cannot unlock a draft.
The [edit session](../../flydigi/domain/sessions.py) distinguishes being
away from a draft, a failed read, an actual conflict and an uncertain
mutation. Only the last case always requires explicit Reload.

The [structural parser](../../flydigi/codecs/gpa6/layout.py) records ranges
in the original XMUL bytes. Keep layout conversion in
[migration](../../flydigi/codecs/gpa6/migration.py), table-driven build
evidence in [rules](../../flydigi/codecs/gpa6/rules.py), and authoring policy
in [edits](../../flydigi/codecs/gpa6/edits.py). Loader acceptance and
predicted playback are separate [inspection results](../../flydigi/codecs/gpa6/inspection.py).
Use issue identities for matching and messages for presentation.

[Build rules](../../flydigi/codecs/gpa6/rules.py) separate CRC verification,
retaining a previously working layout, loader behavior and measured timing.
[Live qualification](../../flydigi/domain/builds.py) additionally requires
exact model, firmware, flags and evidence for a Vader configuration.
The driver checks the full UID and versions under claim. A matching file
or playback rule alone cannot authorize a write.

Define GPA6 action fields, model restrictions and individual playback
warnings in the [target catalog](../../flydigi/codecs/gpa6/targets.py).
Keep interactions between multiple actions in the playback checks.
For local edits, match surviving records before reusing positions so
deleting one record cannot transfer its reserved bytes to another.

[Gpa6Config](../../flydigi/codecs/gpa6/profiles.py) is the common mutable
value. Its portable domains are lighting, mapping and motor records.
[Immutable snapshots](../../flydigi/domain/gpa6_profile.py) separate the
working slot from source metadata. A live review retains global RAM.
A retained factory mapping must match the reviewed bytes before editing.

[Active edit planning](../../flydigi/application/gpa6_profiles.py) checks
a single editor or an explicitly scoped batch against that review.
[Block planning](../../flydigi/domain/gpa6_plan.py) orders the reversible
changes. A lighting Apply leaves XMUL alone. Save also checks any required
mapping migration. Keep the [Apex layout conversion](../../flydigi/application/apex_profiles.py)
and [Vader loader rules](../../flydigi/domain/vader5.py) separate from
the [shared transaction](../../flydigi/drivers/gpa6_write.py). Extend the
[family tests](../../tests/test_gpa6_family.py) for every new variant.

The [GPA6 editor](../../flydigi/drivers/gpa6_editor.py) rechecks the build
and UUID at dispatch, including staged data and recovery.
The [journal](../../flydigi/drivers/journal.py) records an effect only after
the last guard and before transmitting the command. Roll back only from
our exact intermediate bytes. A7 is outside the journal. Never infer flash
contents from a verified RAM rollback or retry an ambiguous A2 or A7.
These checks narrow the opportunity for concurrent changes. The device
offers no atomic compare-and-write across domains.

## Files, screens and CD2

[Local file primitives](../../flydigi/storage/files.py) accept bounded
regular files and portable JSON. [Packages](../../flydigi/storage/packages.py)
add fingerprints and no-overwrite publication. Family codecs validate the
contents. A [GPA6 restore preview](../../flydigi/application/restore.py) binds one
package, restore scope, destination, converted plan and issue identities.
[Gpa6Pad.restore](../../flydigi/drivers/gpa6_pad.py) reopens the source
under the claim and recomputes the plan against live RAM. Only that fresh
plan can run. When recovery is needed, the caller publishes the outgoing
state and the driver rechecks the file before dispatch. The [catalog](../../flydigi/storage/catalog.py)
selects the decoder, scope and recovery location for both front ends. [Legacy backup review](../../flydigi/application/legacy_import.py)
also records the destination store layout. The desktop asks for a decision
when the raw file lacks the separate macro recordings.

[Screen preparation](../../flydigi/application/screens.py) freezes complete
[panel frames](../../flydigi/codecs/panel.py) before upgrade entry. The
[driver](../../flydigi/drivers/screens.py) verifies the claimed HID and saves
its USB path. After command 31 the wired HID can disappear. Accept only the
matching bootloader at that path. An explicit recovery port is a separate
request without a controller selector. Recheck the port and open descriptor
before configuring the serial link. Never replay a picture upload.

[CD2](../../flydigi/domain/cd2.py) owns the switch and effect catalog.
[Picture sampling](../../flydigi/codecs/dock_picture.py) and [frame generation](../../flydigi/codecs/cd2.py)
have no transport dependencies. [Dock operations](../../flydigi/application/dock.py)
distinguish confirmed readback from a submitted write. A returned lighting
header cannot establish the contents of every animation frame.

## Desktop development

[EditSession](../../flydigi/domain/sessions.py) tracks verified domains,
local revisions, pending operations and recovery for controller editors.
Changes in an untouched domain can be adopted independently. Conflicting
changes retain the draft and require review. Treat the whole mapping blob
as one domain. Its variable-length sections can move during conversion.
[DockSession](../../flydigi/domain/dock.py) tracks confirmed switch values,
one pending request per switch and the lighting draft independently.

[App](../../gui/app.py) assembles the views and
[coordinators](../../gui/coordinators). Qt owns presentation, user input,
pending UI state and delivery of results. The [inventory](../../flydigi/runtime/inventory.py)
projects device capabilities. The [job queue](../../gui/jobs) schedules work
and retires selections. [Controller bindings](../../flydigi/runtime/controller.py)
and [GPA6 sessions](../../flydigi/runtime/gpa6_sessions.py) choose the permitted
operations and connection lifetime. Device claims, firmware checks and
wire formats stay in the backend.

Each [library operation](../../flydigi/runtime/library.py) carries its original
request through completion. The GUI filters progress and completion by
generation and operation. Only matching returned bytes can
advance a verified baseline. Controller and dock selections are independent.
A passive poll cannot release an uncertain write. A pending staged write can
be aborted on retirement. Once a mutation has been dispatched, verification
and any required rollback continue on its original target.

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

## Live sessions

[Process matching](../../flydigi/runtime/processes.py) supplies observations.
The Apex 5 [session](../../flydigi/runtime/auto.py) remembers attempted outputs
and cleanup, including partial binds. The [adapter](../../flydigi/runtime/auto_output.py)
verifies identity and capability again before cleanup. Apex 6
[playback](../../flydigi/runtime/auto_playback.py) reconciles each UUID
independently. Add foreground engines to the [registry](../../flydigi/runtime/engines.py).
The [supervisor](../../flydigi/runtime/supervisor.py) owns a process group per
engine, terminates it on shutdown and delays a restart after failure.

[UHID](../../flydigi/runtime/uhid_relay.py) and [USB/IP](../../flydigi/runtime/usbip_relay.py)
own transport resources and hold the session lock until cleanup finishes.
[Workers](../../flydigi/runtime/relay_workers.py) signal failures to the
owner. [Legacy feedback](../../flydigi/runtime/legacy_feedback.py) coalesces
motor levels, expires PCM after 40 ms and preserves ordered trigger edges
up to a limit of 32. On overload retain the last release and final valid
state per side. Legacy reconnect can reapply effects. GPA6 output needs
fresh reports for the newly verified handle.

The [renderer protocol](../../flydigi/codecs/renderer.py) separates versioned
events from binary audio. A [control reader](../../flydigi/runtime/playback.py)
handles diagnostics and classifies exits. Keep JSON and log writes off
the packet path. Fusion has an 8 ms schedule and Horizon acknowledges
each complete record. See [xHaptics](xhaptics.md) for compatibility and
replay checks.

## Installation

The [command inventory](../../flydigi/host/commands.py) maps public names
to scripts and importable adapters. The private source runtime contains the
helper, daemon and the daemon's dependencies. A locally built renderer
and its speech library are optional. The AppImage has its own interpreter
and forwards USB/IP attachment to the host. Native packages install system
files and own their updates. See [distribution](distribution.md).

- [Environment](../../flydigi/host/environment.py) resolves package and
  checkout paths, XDG directories, host bridges and the AppImage mount.
- [Templates](../../flydigi/host/templates.py) render units, activation
  files and menu entries from explicit arguments. Retain the original
  installer ownership marker across upgrades.
- [Probes](../../flydigi/host/probes.py) collect facts. [Readiness](../../flydigi/host/readiness.py)
  turns a snapshot into stable check IDs for both clients.
- [Services](../../flydigi/host/services.py) talks to the user manager.
  [Installation](../../flydigi/host/install.py) owns changes to user files,
  registrations and rules. [Runtime generations](../../flydigi/host/runtime.py)
  keep the last working source installation until activation succeeds.
