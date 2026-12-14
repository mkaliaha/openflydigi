<!--
SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
SPDX-License-Identifier: GPL-3.0-or-later
-->

# OpenFlydigi desktop development

The desktop app uses PySide6, Qt Quick and KDE Kirigami. Start with
[Runtime](#runtime) to run it, [Tests](#tests) to check a change, or
[Layout](#layout) to trace device reads and writes.

## Runtime

The RPM, DEB and AppImage ship a launcher and supply the desktop dependencies.
Open **OpenFlydigi** from the application menu or launch the AppImage.
The commands below are for running the desktop from a checkout. [Source installation](../docs/guides/from-source.md)

Install matching distribution packages for PySide6, Kirigami 6, Kirigami
Addons (FormCard) and the KDE Qt Quick Controls desktop style. Use one
environment for all four, either the host or a Distrobox. A box keeps
development packages off the host. Mixing a PyPI wheel's bundled Qt with
system Kirigami can break plugin loading, even at the same Qt version.
See [requirements.txt](requirements.txt) for the ABI details.

Run from the checkout root in the chosen environment.

```bash
python3 -m gui
```

From outside an existing box, use `distrobox enter BOX -- python3 -m gui`
with your box name. The same prefix works for the [Qt tests](#tests).
Keep game detection, udev permissions and the systemd user services on the
host. To try the app with real devices hidden, use the
[mock desktop example](../AGENTS.md#mock-desktop).

### Menu entry

From the running source app, choose **Setup → Desktop → Menu entry → Add**.
The CLI equivalent is `tools/apex5-setup install-desktop` in the same environment.
Native setup probes whether `python3` can import PySide6. Check QML plugin availability
by launching the app separately. When setup finds a box name in
`/run/.containerenv`, it skips the probe and generates a command that
re-enters the box. The launcher changes into the checkout and runs
`python3 -m gui` in a login shell. Reinstall after moving the checkout,
renaming the box or changing where the GUI runs.

The application and organisation identifiers and desktop file ID are
`openflydigi`. The display name is OpenFlydigi and the theme icon is
`input-gaming`. Installation removes the old `flydigi-apex5.desktop` entry
(`flydigi.host.environment.STALE_DESKTOP`) to avoid duplicate launchers.

## Import direction

**Keep dependencies one-way from `gui/` to `flydigi/`.** Most backend files
are MIT. The factory profiles in `flydigi/factory_config.py`, the GUI, Qt
tools and Qt tests use GPL-3.0-or-later. See [licensing](../README.md#licensing) and the
[project license](../LICENSE). Keep PySide6 imports in the frontend, Qt
tooling and Qt tests. Setup checks for PySide6 in a subprocess. The core
CLI uses the standard library, with
[additional dependencies for optional features](../docs/guides/setup.md#feature-specific-requirements).

## Toolkit

Use PySide6 and avoid Qt add-ons distributed only under the GPL in the
open-source edition, including Charts, Data Visualization and Virtual
Keyboard. `qml/components/StickSide.qml` plots the nine compiled stick
response points with `QtQuick.Shapes`. This keeps the geometry in the
scene graph and avoids repainting a JavaScript Canvas texture on each
slider step.

`main.py` creates a `QApplication` for the QtWidgets tray
(`QSystemTrayIcon` and `QMenu`). A Plasma Flatpak would also need session
bus access to `org.kde.StatusNotifierWatcher` and the host helper.
Set `QQuickStyle.setStyle("org.kde.desktop")` before creating the first
`QQuickWindow`. The shell and QML tests use the same style.

`build_engine()` adds existing directories from `SYSTEM_QML_PATHS`
(`/usr/lib64/qt6/qml`, `/usr/lib/qt6/qml`, `/usr/lib/qml`) and installs
the i18n shim. Keep `tests/qml_harness.py` in sync.

### Wheel events and model bindings

**Scrolling over an editor must leave controller settings unchanged.**
Check the model value and the page movement with real wheel events in
`tests/qml/tst_wheel.qml`.

- Set `wheelEnabled: false` on bare combo boxes and spin boxes. The desktop
  style enables wheel editing. Use `FormComboBox.qml` and `FormSpinBox.qml`
  to disable it on the controls inside FormCard delegates.
- Place `SliderWheelGuard.qml` inside each settings slider. The desktop
  style handles wheel events in a background `MouseArea` that can emit
  `moved()` regardless of `wheelEnabled`. The guard accepts the event and
  scrolls the nearest `Flickable`. `RangeSlider` passes events through.
- The crop stage allows wheel zoom. A timer settles the change because
  wheel events have no slider release.

Preserve bindings when a control updates its own value. A switch that loses
its `checked` binding can display a rejected device setting after the model
rolls back. `ModelSwitch.qml` uses a `Binding` element to keep following the
model. See `tst_device.qml::test_a_switch_still_follows_the_model_after_it_is_clicked`.
Handlers must also leave `SliderRow.qml`'s `value` binding intact.

## Watching for stalls

Set `FLYDIGI_STALL_WATCHDOG` to dump Python thread stacks during a late GUI
heartbeat. It defaults to off. Specify a threshold in milliseconds, a path
(default threshold 30 ms), or both. With no path, output goes to stderr.
Use a threshold above the 4 ms heartbeat interval.

```bash
FLYDIGI_STALL_WATCHDOG=30:/tmp/stalls.txt python3 -m gui
grep -c '^=== stall:' /tmp/stalls.txt
grep '^=== stall over:' /tmp/stalls.txt
```

Each dump precedes its `=== stall:` label, which reports the heartbeat age
at sampling time. The `=== stall over:` line estimates the full gap when
the heartbeat resumes. Startup can include a dump while QML loads.

`Current thread` identifies the watchdog. Find the GUI thread by
`gui/__main__.py` and inspect its deepest frame. A sample at `qt_app.exec()`
shows the thread inside Qt. Check the render loop and compositor as well
as nearby Python work. A single sample cannot identify the cause. See
[watchdog.py](watchdog.py) for sampling limits.

## Layout

| File | Responsibility |
|---|---|
| `__main__.py`, `main.py` | Entry point, Qt style, QML engine, window and tray startup |
| `app.py` | Construct models, connect coordinators and expose the QML singleton |
| `coordinators/` | Selection, editing, recordings, catalog refresh and relay ownership |
| `navigation_policy.py`, `navigation.py` | Stable routes, selected editors and discard decisions |
| `worker.py`, `jobs/` | GUI submission, one ordered device queue, feature tasks and reports |
| `../flydigi/runtime/gpa6_jobs.py`, `../flydigi/runtime/gpa6_sessions.py` | Shared GPA6 commands and concrete handle lifetimes on the device thread |
| `models/` | State shared by views |
| `qml/` | Window, pages and reusable components |
| `tray.py` | Desktop tray actions |
| `i18n.py`, `watchdog.py` | Kirigami string helpers and optional stall reporting |

### Discovery and polling

QML creates `App`. Tests can call `start(False)` to wire the worker, install
a fake controller, then call `beginPolling()`. Normal startup begins polling
automatically.

1. Discovery runs immediately and every 10 seconds. The worker acknowledges
   the selected UUID before the first device info request.
2. The info timer polls every 30 seconds while connected and every 2 seconds
   while searching. Without a selected pad it requests discovery. Screen
   uploads pause both timers. Hiding the window in the tray or minimizing it
   also pauses both timers. Showing the window refreshes discovery and the
   selected pad. The timers share one outstanding scan. A manual refresh
   during discovery queues one follow-up scan. Running relays and game
   detection continue independently.
3. The selection coordinator publishes connection and generation changes.
   The editing coordinator requests the settings, profile and lighting
   needed for that selection. A reconnect keeps local drafts and verifies
   the device again. A confirmed **Reload from pad** replaces reviewed
   drafts only after the relevant reads succeed.
4. While **Controller** is visible, the window checks the running slot
   every two seconds. A legacy status poll uses 161 and never requests
   a mapping or lighting transfer. A mismatch disables writes and offers
   **Reload from pad**. The worker checks the slot again before writing
   even when the most recent poll matched.
   The GPA6 editor uses [Gpa6Pad](../flydigi/drivers/gpa6_pad.py) to
   check A1 and verify the full UUID. A clean editor follows a shortcut
   with one complete read. A dirty editor stays locked until a full read
   on the original slot matches. Preserve drafts on conflicts.
   A1 alone cannot confirm lighting or motors. A lost write acknowledgement
   requires explicit Reload even if no editor has pending changes.

### Worker lifecycle

`DeviceWorker` lives on the GUI thread. Its slots capture frozen request
data. They assign a sequence number and the current target generation
before submitting to [OrderedQueue](jobs/queue.py) on the HID thread.
Keep GUI models and QML out of queue tasks. Device handles belong to
[DeviceExecutor](jobs/executor.py). The feature modules in `jobs/` invoke
application operations and publish typed reports. Use the same job for
progress, failure and completion. A cancelled recording cannot publish a
new ready state.

A replacement selection retires the previous generation. Returning to the
same UID or submitting the same bytes creates a fresh identity. The GUI
checks ownership when receiving results. The HID thread revokes eligibility
immediately on a disconnected handle and checks cancellation before the
first irreversible operation. Recovery for effects already attempted must
still finish. Tests can connect a queue synchronously for individual traces.
Use `DeviceThread` to exercise actual cross-thread delivery and shutdown.

Immediate controller settings use the [shared operation](../flydigi/application/settings.py).
Keep coalescing and presentation on the GUI side. Each connection owns a
retirement event. Replacing the selection cancels a waiting write, including
one delayed acquiring the claim. Only a matching reply can update the
selection. A failed verification must never replay the edit.

[Gpa6Controller](coordinators/gpa6.py) owns the shortcut, reload, switch,
write and verification decisions for both GPA6 adapters. The
[Gpa6Profile](models/gpa6_profile.py) owns the draft and XMUL editors.
[Layout rules](models/gpa6_layouts.py) provide the input labels, allowed
actions, mapping conversions and optional haptic editor.

Both adapters pass the same [Gpa6Job](jobs/requests.py) to the
[worker dispatcher](../flydigi/runtime/gpa6_jobs.py) for polls, reads, switches, profile,
lighting and global edits. A live review includes global settings,
lighting, mapping and motor records. Global settings write immediately.
Both settings views queue one field at a time against the latest verified
readback. Once there is a profile review, refreshing settings reads all four
blocks and preserves drafts. The value displayed to the user and the
baseline for the next write must come from the same observation. A
foreground read or write excludes another transaction. The [restricted receiver](models/vader5.py) opens
a fresh handle and rechecks the firmware and UUID on each device job.
Lighting and profile writes preserve each other’s drafts. Only an explicit
slot selection can switch profiles.
The [profile library](models/profile_catalog.py) shows the format for
the selected controller. [Local file tasks](jobs/library.py) preserve
both on-disk directories and use the matching decoder. Opening a full
Vader recovery file through Controller can also restore global settings.

Recording and vibration testing use independent stop events. For both
families, the [recorder](../flydigi/macros.py) checks the selected controller
and running profile before capture, while polling and after Stop. A change
between polls can go undetected if the original target returns before the
next check. Losing or replacing the selected pad cancels pending requests
and discards late replies. Opening the dock keeps a write to the same pad
in progress and accepts its verified result, preserving drafts for other
settings. A new node
for the same UUID triggers an active-slot read even if no offline scan
occurred. With a draft, the read must match the reviewed bytes and source
metadata before editing can resume. **Check again** repeats a failed read
or checks whether the original profile has returned after a conflict.
An unconfirmed write still requires a reload. Both backup paths check the displayed
slot when a baseline exists. This controller remains unavailable to the
relay and daemon.
[Configuration limits and replay results](../docs/research/vader5.md#guarded-configuration)

On Apex 5 and legacy Vader 5 Pro, Apply and Save send a frozen `LegacyProfileWrite`.
The worker returns that same object on success or failure. Only the matching
reply can finish the pending write. After verification the submitted bytes
and the acknowledged version tag become the baseline. Edits made while
waiting remain available for the next Apply. Profile selection coalesces
rapid clicks behind one outstanding read because each read selects a slot.
These jobs use [shared legacy operations](../flydigi/application/legacy_profiles.py).
On startup and Reload, `read_editor` resolves the active raw bank on the
worker and returns mapping and lighting in a single snapshot. Only an
explicit picker click asks it to select a destination. Later status checks
guard the selected bank, including after the trigger settling delay and
before replaying each side. The desktop requires an already active,
reviewed source for Switch copy. A CLI copy explicitly selects it.

While a Vader write or slot switch is in progress, the app blocks quit
and controller changes until verification or rollback finishes. Direct
shutdown waits for the worker’s completion event before stopping the
thread, even if the GUI can no longer receive the result.

Shutdown signals cancellation before waiting for file, recording or
controller work. The queue drains dispatched work, including any owed
rollback, and closes the handle on the owning thread before exit.
`DeviceThread.stop()` keeps waiting after the initial ten-second deadline
if necessary. Shutdown also joins setup and relay stop requests. Closing
the window alone leaves independently running relays active.

## Apex 6 routing

The worker opens `k6` explicitly and checks the selected UUID. It routes
profile operations through [the GPA6 job adapter](jobs/gpa6_profile.py)
and rejects GPA6 handles in the legacy `_attempt` path. Keep
`identity.SUPPORTED` limited to the legacy devices.
Do not retry GPA6 writes automatically or redirect an edit to a different
pad or slot after reconnecting.

`Gpa6Controller` compares immutable [snapshots](../flydigi/domain/gpa6_profile.py).
Both editors work on private copies of [Gpa6Config](../flydigi/codecs/gpa6/profiles.py)
with the selected controller’s loader rules. Only the
matching worker reply can advance the baseline with verified bytes.
After an unconfirmed Save the worker rejects queued mutations for the
same UUID until it reads the full active profile. Legacy submodels never
receive GPA6 data. Mapping changes refresh the editors together so layer
and macro choices stay current. `TargetFields` supplies typed outputs and
each Qt model provides its own notifications.

The selected UUID owns the editor session. An explicit switch drains the
old handle's worker replies and clears its editors. A disconnect cancels
outstanding reads and retains unsent drafts for the same controller.
`Gpa6Controller` coalesces current-profile reads and hands the worker an
identity token. The result carries the slot, mapping and lighting together.
Only the matching request can install that snapshot. Picking another slot
or controller retires the request, even on a later return to the same UUID.

### Buttons and analog controls

`Gpa6ButtonsModel` backs the Buttons page. It supports layers,
up to five activators per button, typed output parameters and profile-wide
press timings. Unknown activators and targets remain readable and unchanged
until an explicit button reset.
The GPA6 button table lacks Home and LT/RT sources. The Apex picker omits
C/Z because the Apex has no physical C/Z buttons. Stored entries stay intact.
Turbo intervals use 10 ms steps. Create macros in the selected layer before
binding them to a button.

`Gpa6AnalogModel` supplies Sticks and Triggers with exact response coordinates,
stick flags/presets, and zone editing for each side/layer. Response points apply
across all layers. The plot uses the stored points directly and is labelled as a
preview. Unknown response records disable only response editing. Unsupported
zones remain readable until explicitly cleared.

### Macros

`Gpa6MacrosModel` edits XMUL definitions by layer and ID, independently of
button/zone bindings. It stages a complete draft so changing both halves of a
press/release pair is possible before backend validation. **Update macro** copies
only changed fields into the current mapping. Unsupported stored bodies can be
renamed or given a repeat gap without rebuilding their bytes. Deletion uses the
backend's same-layer reference cleanup. Copying creates an unbound definition.
Drafts count as profile edits for reconnect, survive page navigation and block
the profile footer’s Apply/Save actions until updated or discarded. Lighting
can still save the active slot without the draft. Selection cannot silently abandon a
draft. Explicit reload, profile selection and controller changes discard it.

On Apex 6 and GPA6 Vader, wait for **Stop** or **Stop recording** before
playing the sequence. Recording ends at 32 steps or 30 seconds, whichever
comes first. A press and a release count as two steps. The editor keeps
the first 32 steps in an unbound draft and flags the limit. Check the last
presses and releases before choosing **Update macro**, especially if you
ended on a chord. Changing pads or reloading the profile cancels the recording.

### Vibration and triggers

`Apex6HapticsModel` and its three `Apex6FeedbackModel` children adapt the GPA6
`HapticConfig` without duplicating its codecs or transition rules. Grip controls
apply to both motors, with strength tables selected by the captured capability
flag. Trigger binding/strength and scenes remain independent per side. Scenes
offer three travel levels and frequency for the four repeating presets. Returning
to Normal from a scene resets response/Base zones through the backend. All GPA6
editors refresh together. Mapping and motor bytes enter the staged package before
any notification, so a view never sees half an edit. Unsupported/non-restorable
motor records disable their own controls. Zero trigger feedback strength is shown
explicitly, with a level-1 action that preserves the current mode.

### Gyro and firmware-dependent mappings

`Gpa6GyroModel` uses the XMUL mapping's motion methods for targets,
hold/toggle activation, primary and secondary keys (including LT/RT), inversion,
mouse radius and exact response coordinates. Settings apply across all layers.
Opening the editor preserves absent records, both supported layouts, reserved
bytes and additional activation slots. Mixed activation modes remain explicit.
Gyro and Tilt use the same physical sources as Buttons plus both triggers.
An imported C or Z activation on Apex remains visible as unavailable until
the user replaces it. Both choices are available on Vader 5 Pro.
Choosing an activation mode updates every active slot. Off and the current
target keep the curve and axes. Switching to another enabled target restores
the default curve and axes, except that the right stick retains horizontal
Roll. Unknown records or missing IMU capability disable editing. Unordered
curves disable only curve editing.
`Gpa6CurveEditor.qml` is shared by the analog and gyro views, retaining their
model bindings and wheel-scroll behavior. Storage tests cover mouse output, radius
and nonlinear curves. Physical behavior still needs verification.

`Gpa6MotionMappingModel` adds **Tilt to stick** on Gyro and **Stick to
mouse** on Sticks. The gate is the device's reported mapping protocol
(`codecs.gpa6.blocks.supports_mapping_features`), which allows protocol 110 even
when the loaded profile still uses XMUL 1.9. The backend prepares a 1.10
mapping for these edits. See [XMUL firmware requirements](../docs/protocol/gpa6.md#xmul-110-on-pro-firmware-9086).

### Write transactions

Both GPA6 profile adapters submit [EditorWrite](../flydigi/application/gpa6_profiles.py)
through the family driver. [Gpa6WriteDialog](qml/components/Gpa6WriteDialog.qml)
uses a single-use navigation review for Apply and Save. Invalidate the
review on an editor revision or target change, including a shortcut away
and back. The worker verifies a local recovery copy before any change.
See [recovery files](../docs/guides/controllers.md#gpa6-recovery-files).

**Apply can persist on Apex 6.** Back up the active slot before testing
writes. See [desktop save behavior](../docs/development/desktop.md).

The profile editor submits mapping and supported motor changes against
the last known package. The backend checks the UUID, slot and prior
state, rejects unsupported motor changes before writing, and stops
only the trigger effects being replaced. It verifies each step.
Persistent motor commands use GPA6 area 0. Area 1 is for streaming.

On failure, the backend reverses journaled steps only when the current
state still matches the expected bytes. A save failure leaves verified
RAM in place because the flash result may be unknown. The app allows one
pending GPA6 profile write, keeps edits on failure and ignores replies
for a different pad. Acknowledgements carry the submitted bytes so later
edits remain dirty.

`LightingModel` uses shared colour controls with GPA6 effect parameters.
Lighting submits only its own changes. **Save** queues the whole active slot.
On protocol 110 a lighting save can also migrate the stored XMUL 1.9 mapping
to 1.10. Apex 6 Pro 9.0.8.6 retains the unchanged 1.9 layout.
`Gpa6Controller.written()` merges the verified profile with the submitted
draft. A conversion leaves unsent mapping or motor edits dirty.
Save verifies the entire previously reviewed profile before committing it.
Simultaneous changes to the same domain keep the draft and require a reload.

### Available pages

The [xHaptics page](../docs/development/xhaptics.md#desktop-handoff) manages
host audio settings, manual playback and per-game Auto. The app owns the
launcher independently of the QML page and profile slots. The selected pad
must report haptic triggers or linear grips. Run
`python3 tests/test_apex6_xhaptics_gui.py` for the offscreen editor tests.

The Apex 6 sidebar includes Controller, Device, Buttons, Macros, Sticks,
Gyro, Vibration, Triggers, Lighting, xHaptics on supported pads and DualSense. Screen also requires
`App.screen.reportedPanel`.

On Apex 6 the Triggers page exposes scenes, response curves and zones
independently of the legacy force-effect capability flag. Apex profile packages use `storage.apex6.Library`.
Both screen families call `application.screens.upload_screen` with the submitting
UID and immutable frames. The driver validates the USB handover under a claim.
The Vibration page shares the CLI’s `drivers.feedback.VibrationTest` backend.
The worker ends the test after ten seconds or when the user presses Stop.

## The QML shell

`qml/Main.qml` defines a `Kirigami.ApplicationWindow` with a persistent
drawer. `pageFor()` creates pages with `Component.PreferSynchronous`.
`openSection()` pushes the first page and replaces it on navigation.
`releaseSection()` destroys the outgoing page after a short delay. Store persistent edits in a model.

### Navigation

Register each section once in [SECTIONS](navigation_policy.py). A stable
key selects the page. Display text and drawer indices can change without
changing the route. `Selection.visible` uses capabilities to filter the
drawer. `next_section` keeps a visible route across pad changes and otherwise
returns the device home. Devices and Setup are always reachable.

[Navigation](navigation.py) supplies the selected controller to one
[Gpa6Page](qml/pages/Gpa6Page.qml) for each of the nine GPA6 sections.
Register a shared editor once in [the view bindings](coordinators/gpa6_views.py).
Use a concrete component for an optional capability such as trigger scenes
or a full-device backup. Shared mapping controls depend on
[public editor contracts](models/mapping_editor.py). Replacing a controller
retires its page even when the section key stays the same. Devices keeps
its open library and retires any prompts for the previous controller.

For a destructive action, finish pending text input, cancel deferred
immediate controls and ask navigation for a review. Execute only through
a matching review number, current draft revision and destination selector.
Cancelling or superseding a review invalidates it. Hiding the window keeps
the session alive. Explicit quit, including from the tray, follows the
same review rules as closing the window.

### Status and controls

The Controller page shows the legacy takeover switch only when the backend
reports `third_party_available`. The legacy driver checks the model and
firmware again under the claim before changing the setting. Apex 6 exposes
its GPA6 setting on the Device page.

The drawer header combines battery, connection, active profile and the
device picker. The picker shows a menu only when more than one device is listed.
The picker saves the last explicitly selected, uniquely identified controller
in `desktop/lastPad` in OpenFlydigi’s QSettings. A startup fallback to the
only connected controller leaves this value intact. Hotplug preserves the
current target and its drafts.

**Devices → Game daemon controller** writes `primary_pad` in
`flydigi/games.json` through the same preferences object as the Games page.
Only controllers eligible for the Apex 5 single-pad helpers appear as new
choices. [xHaptics Auto](../docs/development/xhaptics.md#automatic-playback)
has its own per-controller configuration.

The [playback status model](models/playback_status.py) consumes complete
[helper events](../docs/development/xhaptics.md#renderer-listing-and-control-records).
A successful process launch does not confirm capture. A matching stream
serial or a ready Horizon listener triggers device refresh. Older helpers
can still report readiness in human-readable lines. Ignore late events
during stop and retirement.
`App.device.error` feeds a single `Kirigami.InlineMessage` on `pageStack`.
Transient updates use `showPassiveNotification`.

Use [FirmwareNotice](qml/components/FirmwareNotice.qml) beside the relevant
controls for a device quirk with a known workaround. Bind `applies` to the
page’s current model state, describe what the user sees in `symptom` and
give the recovery steps in `workaround`. The notice only displays text.
Keep command dispatch and safety checks in the existing operation paths.
For example, the [Dock page](qml/pages/DockPage.qml) names the affected
pad in its message because the CD2 cannot identify the seated controller.
The selected pad in the desktop may be a different device.

The legacy Buttons page groups rows by the `cluster` role. The six
`KEY_CLUSTERS` groups in `models/profile.py` cover face buttons, D-pad,
shoulders and triggers, sticks, system buttons and paddles. Apex 5 has 23
keys. Vader 5 Pro adds C/Z for a total of 25. This layout avoids reproducing
Flydigi's interface artwork.

Kirigami's `FormTextFieldDelegate` can evaluate `i18ndc(...)` in
`TextMetrics` even for a hidden label. Install `i18n.py` in every engine
to prevent missing-function errors. The shim exposes callable JavaScript
functions including KUIT variants such as `xi18nc`. It substitutes
`%1`, `%2` and subsequent arguments without translating strings.

## Models

QML accesses the models through `App` in module OpenFlydigi 1.0. Every Python
module with a `@QmlElement` must define `QML_IMPORT_NAME = "OpenFlydigi"` and
`QML_IMPORT_MAJOR_VERSION = 1` in its own globals.

| Module under `models/` | State and responsibilities |
|---|---|
| `device.py`, `devices.py` | `DeviceModel` shows connection, battery, status and errors. `DevicesModel` tracks discovery and the separate pad and dock selections behind one picker. |
| `dock.py`, `dock_image.py` | Project the CD2 session, edit the crop and trim, and sample LED colours once per frame and framing revision. |
| `dsmode.py` | `DsModeModel` tracks DualSense mode for a pad. |
| `games.py` | `GameListModel` resolves each game's route. `GameFilterModel` is a `QSortFilterProxyModel` with search text, route filter and total. |
| `lighting.py` | `LightingModel` and `ColourListModel` stage effect parameters and colours. Legacy effects use up to five colours. |
| `profile.py`, `profile_list.py`, `profile_files.py` | Project the edit session and slot contents. Queue scoped profile imports and exports on a separate thread pool. |
| `legacy_controls.py`, `legacy_feedback.py` | Edit buttons, turbo, motion, sticks, triggers and vibration. |
| `profile_common.py`, `gpa6_*.py`, `apex6_haptics.py` | Key labels, curve helpers and the [GPA6 editors](#apex-6-routing). |
| `profile_catalog.py`, `library.py`, `vader5_library.py` | One QML library, local package collections and device-bound backup and restore reviews. |
| `macros.py` | `MacroModel` and `MacroStepsModel` track legacy macros, recording and selected steps. |
| `imaging.py`, `screen_draft.py`, `screen_encoding.py`, `screen.py` | Decode bounded source frames, edit a panel draft and publish the latest complete encode. A drag invalidates upload until the final framing has been encoded. |
| `settings.py`, `setup.py` | `SettingsModel` holds controller-wide settings. `SetupModel` and `SetupChecksModel` expose host integration actions and checklist rows. |

### Model conventions

- Use camelCase Qt properties with a notify signal, or `constant=True` for
  fixed values. Map integer role IDs to byte strings in `roleNames()`.
- Keep QtWidgets and QtQuick out of models. `tests/test_models.py` enforces
  this boundary. QtGui image classes handle decoding and framing. A QML
  `Repeater` draws the dock preview. Convert Python RGB tuples to `#rrggbb`
  at the QML boundary.
- `ProfileModel` binds the selected driver to one editor. `LegacyDraft`
  tracks the packed profile and any separate macro store. `Gpa6Profile`
  includes pending macro edits and tracks lighting separately. Both expose
  cached draft state. `saveNeeded` tracks whether a loaded profile still
  lacks an explicit save acknowledgement.
- `canApply` and `canSaveToFlash` require the open slot to match the
  active slot. A legacy verification read would select an inactive slot,
  and command 166 commits the running profile without a slot ID.

## Tests

```bash
python3 tests/test_models.py           # headless, no engine
python3 tests/test_apex6_gui.py         # GPA6 worker/model integration and failures
python3 tests/test_apex6_firmware_gui.py # firmware compatibility and migration
python3 tests/test_apex6_analog_gui.py  # response/zone fixtures and profile lifecycle
python3 tests/test_apex6_macros_gui.py  # macro fixtures, drafts, bindings and transactions
python3 tests/test_apex6_haptics_gui.py # feedback fixtures, transitions and motor transactions
python3 tests/test_apex6_xhaptics_gui.py # xHaptics editor, playback and Auto settings
python3 tests/test_apex6_gyro_gui.py    # gyro fixtures, activation/curve controls and transactions
python3 tests/test_shell.py            # window smoke test, the way main.py loads it
python3 tests/test_qml.py              # QtQuickTest: real clicks on real delegates
python3 tests/test_qml.py -functions   # list the cases
```

The [PR suite runners](../docs/development/testing.md#pull-request-checks)
check the Qt and KDE dependencies before launching these tests.
Run the individual scripts in the GUI environment. They skip with exit code 0 when
PySide6 is missing. The window and QML suites also need Kirigami,
Kirigami Addons and the KDE desktop style. QtQuickTest needs the QtTest QML
module. Neither a physical display nor a controller is required.

The window suites default to `QT_QPA_PLATFORM=offscreen`,
`QT_QUICK_BACKEND=software` and `QSG_RENDER_LOOP=basic`. Unset conflicting
overrides before comparing runs. Give Qt a writable `XDG_CACHE_HOME` for
preview images and a writable `XDG_RUNTIME_DIR`. For an isolated run in
Bash, use temporary directories scoped to a subshell.

```bash
(
    tmp=$(mktemp -d) || exit 1
    export XDG_RUNTIME_DIR="$tmp" XDG_CONFIG_HOME="$tmp/config" XDG_CACHE_HOME="$tmp/cache"
    python3 tests/test_shell.py && python3 tests/test_qml.py
)
```

To reproduce layout changes, vary logical font DPI in separate processes.
This exercises font metrics independently of the monitor's physical PPI.

```bash
QT_FONT_DPI=80 python3 tests/test_qml.py -input tests/qml/tst_wheel.qml
QT_FONT_DPI=96 python3 tests/test_qml.py -input tests/qml/tst_wheel.qml
```

Scroll a target into the visible viewport before sending a synthetic event.
Verify both the page movement and the unchanged model value.

### Adding tests

Register new scripts in [the suite inventory](../ci/test-suites). Run
`python3 ci/test-suites.py` to check registration. Register new functions in the `main()` tuples in `test_models.py` and
`test_shell.py`. QtQuickTest discovers files under `tests/qml/` automatically.

- Wait for a model property with a notify signal or the matching fixture
  read counter. Finish asynchronous reads before ending the case.
- Stop worker threads during cleanup. Destroying a running `QThread`
  aborts the process.
- Use `createTemporaryObject()` in the QtQuickTest `TestCase` so synthetic
  clicks reach the item in the same offscreen window. Give controls an
  `objectName` and locate delegates with `findChild(page, "name")`.
- For `Kirigami.Dialog`, look up children under `dialog.contentItem`.
  Wait for `visible` or a delegate to appear because `opened` can remain
  false offscreen. Close modal dialogs before clicking behind the overlay.
- From PySide, use `findChild` or `findChildren` to avoid recursively
  traversing QML objects with `QObject.children()`.
- Stub `host_client.stop_relay` in model tests. Exercise the real protocol
  on the host with `python3 tests/test_host_helper.py`. It uses a private
  session bus, temporary install paths and simulated relay owners. Add
  `--distrobox <box-name>` for cross-container testing.

`tests/fake_pad.py` is shared with the backend tests and stays MIT and Qt-free.
The desktop-only device-info and live-trigger-bind commands therefore live in
`tests/qml_harness.py`'s `TestPad` subclass. The harness wraps that in `Pad`, a
`PadProbe` exposing packets received, saved count, bad checksums, reads,
switches, trigger binds and effects, and `failReads` for unanswered config
reads. `Fixture` adds per-family read counters, `seedGames`, `testImage`, and
`shell()`, the real window built through the same path as `main.py`. `Setup` is
the QtQuickTest entry point, and its `qmlEngineAvailable()` installs the import
paths and the i18n shim.

Desktop apply/save semantics and additional QML behavior are documented in
[Desktop implementation notes](../docs/development/desktop.md).

## Static checking

Install Qt 6's declarative development tools, including `qmltyperegistrar`
and `qmllint`. Some distributions name the latter `qmllint-qt6`. Use the
QML import directory reported by the same Qt installation as PySide6.

```bash
tools/generate-qmltypes
qml_dir=$(python3 -c 'from PySide6.QtCore import QLibraryInfo as Q; print(Q.path(Q.LibraryPath.QmlImportsPath))')
qmllint -W 0 -I . -I "$qml_dir" gui/qml/Main.qml gui/qml/*/*.qml
```

The generator writes `OpenFlydigi.qmltypes`, `openflydigimetatypes.json` and `qmldir`
under the gitignored `OpenFlydigi/` directory. Run it on a fresh checkout and
after changing model properties or methods. `-I .` lets qmllint resolve
the module. `-W 0` makes the command fail on any warning.
The generator's `collect()` discovers QObject subclasses in
`gui.models.__all__`, so import and export each new model in
`gui/models/__init__.py`.

The generator reads live `QMetaObject` data and passes it to
`qmltyperegistrar`. This preserves `constant=True` properties that a
source-based `pyside6-metaobjectdump` scan can misclassify as read-only,
causing false warnings about missing notifications. The generator expands
`QStringList` and `QVariantList` to their `QList<T>` spellings so the registrar
records the element type and qmllint understands list operations. It includes
the Qt model base classes for inherited members and records the source module
for each exported class.

The repository root's `pyproject.toml` describes `gui/` to `pyside6-project`
(`build`, `qmllint`, `run`) and declares `requires-python = ">=3.9"`. Its explicit
`files` list covers the GUI Python modules, QML pages and components.
`tests/test_models.py` checks the exported QML types against the decorated
classes and, on Python 3.11 or newer, the project file list against `gui/`.
The optional `pyside6-project` command is unnecessary for launching the
app, running tests or using the static checks above.

## Legacy operation lifetime

Save from either editor checks both mapping and lighting, including a
separate macro transfer when present. Both views consume the verified
result. Preserve newer drafts on either page.
Only passive worker reads opt into a reconnect attempt. A profile read can
activate a slot. The desktop does not retry it or a mutation following
failed readback. A factory reset owns a pending request through readback.
A successful reply advances the verified slot and keeps later draft edits.
An uncertain reset, profile write, lighting Save or Switch source blocks
subsequent legacy writes on that UID. A new read must verify both profile
and lighting before releasing the block. The raw hardware bank is part of
the review even when the profiles in two banks contain identical bytes.
The dock uses independent requests for reads, switch changes and
lighting uploads. A late completion or error cannot update another dock
or disconnect a controller.
