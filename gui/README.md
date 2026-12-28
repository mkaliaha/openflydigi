<!--
SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
SPDX-License-Identifier: GPL-3.0-or-later
-->

# OpenFlydigi desktop development

The desktop app uses PySide6, Qt Quick and KDE Kirigami. Start with
[Runtime](#runtime) to run it, [Tests](#tests) to check a change, or
[Layout](#layout) to trace device reads and writes.

## Runtime

Run commands at the checkout root. For installation and device
permissions, see [running from source](../docs/guides/from-source.md).

Install matching distribution packages for PySide6, Kirigami 6, Kirigami
Addons (FormCard) and the KDE Qt Quick Controls desktop style. Use one
environment for all four, either the host or a Distrobox. A box keeps
development packages off the host. Mixing a PyPI wheel's bundled Qt with
system Kirigami can break plugin loading, even at the same Qt version.
See [requirements.txt](requirements.txt) for the ABI details.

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

The application, organisation and desktop file IDs are `openflydigi`.
The display name is OpenFlydigi and the theme icon is `input-gaming`.
Installation removes `flydigi-apex5.desktop` to avoid duplicate launchers.

Desktop autostart uses `$XDG_CONFIG_HOME/autostart/openflydigi-tray.desktop`
and passes `--login-tray` to the GUI. The window starts hidden even when
**Keep OpenFlydigi in the system tray** is off. Opening the window restores
the usual close behavior. A duplicate login launch leaves the window alone.

The first launch listens on a private Unix socket in the user's runtime
directory. Later manual launches on the same display restore and focus the existing
window, even if the tray is disabled. Only the first launch loads
QML, starts the device worker and applies the game detection preference.
Different `FLYDIGI_MOCK_BUS` values keep test desktops separate.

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
(`QSystemTrayIcon` and `QMenu`).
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

QML creates `App` and starts polling. Tests can call `start(False)` to
connect the worker, install a fake controller, then call `beginPolling()`.
[Selection](coordinators/selection.py) restores the UUID and waits for
the worker to acknowledge it before requesting device info.

| Poll | When | What it reads |
|---|---|---|
| Discovery | At startup and every 10 seconds | Devices and running sessions. The timers share one scan. A manual refresh during a scan queues one follow-up. |
| Pad info | Every 30 seconds when connected, every 2 seconds when searching | The selected pad or a discovery scan if none is selected. Manual xHaptics playback suspends pad reads. |
| Running profile | Every 2 seconds on Controller while connected | Legacy status 161 or GPA6 A1. See [slot changes and recovery](../docs/development/desktop.md). |

While another window has focus, including when OpenFlydigi is minimized
or in the tray, the desktop stops sending periodic HID requests. Every two
seconds it checks the Linux node metadata for previously identified devices.
Removing or recreating a node retires the old selection. New devices wait
for identification until the window regains focus. The desktop then refreshes
discovery, battery and the running profile, preserving unsaved edits.
Screen uploads pause polling. Playback, relays and game detection run independently.

The picker remembers the last explicit, unique controller choice in
`desktop/lastPad` in QSettings. Startup can use the only available pad
without replacing that preference. When the current pad is missing, the
picker allows selection of another device even if it is the only one listed.
Opening the dock leaves the pad session intact. If the selected pad or dock
disappears, its editor stays on the same device with the last settings and
local edits read-only. Another connected device can be selected explicitly.
Only a fresh read of the same device restores the editor. Devices and Setup
remain available even with neither device connected. A vanished HID node
during polling is a disconnect. Permission errors and failed writes still surface.

**Devices → Game daemon controller** sets `primary_pad` in
`$XDG_CONFIG_HOME/openflydigi/games.json` for eligible Apex 5 helpers. It shares preferences
with Games. [xHaptics Auto](../docs/development/xhaptics.md#automatic-playback)
uses its own per-controller configuration.

### Worker lifecycle

1. [DeviceWorker](worker.py) runs on the GUI thread. Its slots freeze
   request data, assign a sequence number and capture the target generation.
2. [OrderedQueue](jobs/queue.py) runs on the HID thread.
   [DeviceExecutor](jobs/executor.py) owns the handles. Tasks call
   application operations and publish typed reports. Keep QML and GUI
   models out of queue tasks.
3. Match progress, failure and completion to the original submission.
   Recheck ownership after signals return. Returning to the same UUID or
   submitting equal bytes does not revive a retired request.
4. Replacing the controller retires its generation. A disconnect preserves
   unsent edits for that controller. Verify the new handle and baseline
   before resuming writes, even when only the device node changed.
5. Check cancellation before dispatch, including after waiting for a claim.
   Once a mutation starts, finish verification and any required rollback.
   Only passive reads can opt into a reconnect attempt. Reading a legacy
   profile can select a slot.

The desktop coalesces immediate settings and submits them to the
[shared settings operation](../flydigi/application/settings.py). Legacy
profile writes send a frozen [LegacyProfileWrite](jobs/requests.py) and
return it on success or failure. A factory reset stays pending through
readback. See [desktop save behavior](../docs/development/desktop.md)
for bank checks, recovery and draft retention.

Recording and vibration tests use independent stop events. The
[recorder](../flydigi/macros.py) checks the selected controller and slot
before capture, while polling and after Stop. A switch away and back
between polls can escape detection. Reject late readiness or results for
a cancelled recording.

Unless the window hides in the tray, closing it runs the same shutdown as
**Stop everything and quit**. `DesktopTray` verifies that game detection and
all DualSense sessions have stopped and rechecks the draft before quitting.

Shutdown requests cancellation, drains dispatched work and closes each
handle on the owning thread. `DeviceThread.stop()` continues waiting after
the initial ten-second timeout. Shutdown also waits for pending file,
setup and relay stop requests.

## Apex 6 routing

The worker opens `k6` explicitly and verifies the selected UUID.
`identity.SUPPORTED` covers legacy devices. The legacy `_attempt` path
rejects GPA6 handles.

| Task | Entry point |
|---|---|
| Extend the nine shared Apex and Vader sections | The [GPA6 editor guide](../docs/development/gpa6-desktop.md) covers mappings, macros, motion, feedback and lighting. |
| Handle a profile or settings write | The [transaction guide](../docs/development/gpa6-session.md) traces the review, worker job, verification and recovery. |
| Import, export or restore | The [profile library guide](../docs/development/gpa6-desktop.md#profile-library) describes the two formats and when to invalidate approvals. |
| Upload a screen | Show Screen only when `App.screen.reportedPanel` is true on Apex 6. Both screen families send the submitting UID and immutable frames to [upload_screen](../flydigi/application/screens.py). |
| Test vibration | [Gpa6Live](coordinators/gpa6_live.py) exposes the shared controls. A test lasts ten seconds or until Stop. |

### xHaptics and DualSense

The [relay coordinator](coordinators/relays.py) keeps a DualSense model per selector
and route. The [xHaptics model](models/xhaptics.py) owns manual playback
independently of the QML page. [Playback status](models/playback_status.py)
waits for the requested stream serial or a ready Horizon listener before
refreshing discovery. It accepts [helper events](../docs/development/xhaptics.md#renderer-listing-and-control-records)
and older text messages. Ignore late output during shutdown.

A busy pad can stop reporting its model and actuator flags.
[Discovery](../flydigi/ds5_session.py) associates a running session with its
full identity. The [inventory](../flydigi/runtime/inventory.py) uses that
identity to keep both pages visible for a selected Apex 6 or Pro. The app can still
stop its own playback or the selected relay. If an external player owns
xHaptics, the page shows diagnostics and leaves playback under its control.
Starting another session or editing a controller profile requires a fresh,
eligible target.

The DualSense page stages changes to grip audio and the trigger renderer.
Apex 5 offers adjustable triggers and Apex 6 and Pro offer shared Fusion.
**Apply** replaces the bundled desktop controller client for
the selected UUID and PID. Input pauses briefly while the USB device and
physical mask stay active. An external client manages its own settings.
Physical pad status and report counters come from the attached client's
session record. On Apex 5, **Apply** saves [per-effect settings](../docs/guides/gaming.md#fine-tune-apex-5-triggers)
before replacing the controller client. A failed save or a different client
PID cancels the restart. Replacing the client clears the counters until its first
update. If the controller fails to launch, the desktop points to the log
or terminal and shows how to attach another client. See the
[offscreen session tests](../tests/test_apex6_xhaptics_gui.py).

## The QML shell

[Main.qml](qml/Main.qml) uses a persistent drawer and replaces pages
on navigation. `releaseSection()` delays destruction of the outgoing page.
Store persistent edits in models. Cast `pageStack.currentItem` to
`Kirigami.Page` before reading its title.

### Navigation

Register each section once in [SECTIONS](navigation_policy.py).
Use its stable key for navigation. `Selection.visible` filters by device
kind and features. `next_section` keeps a visible route across pad changes
and returns home when the route disappears or the device kind changes.
Devices and Setup remain available.

[Navigation](navigation.py) supplies the selected controller to each
[Gpa6Page](qml/pages/Gpa6Page.qml). Changing controllers replaces the
page even if its key stays the same. Devices may keep the library open
but must retire old approvals. Before destructive actions, finish pending
input and obtain a review. Execute only if the review number, draft
revision and destination selector still match.

### Status and empty states

- `App.device.error` feeds the `Kirigami.InlineMessage` on `pageStack`.
  Use `showPassiveNotification` for transient updates. Explain failed
  reads and sleeping pads in the visible page.
- Place `PlaceholderMessage` inside the `ListView` of a
  `Kirigami.ScrollablePage`. Kirigami reparents the scrolling area and can
  hide siblings. Check ancestor visibility in tests.
- Bind the legacy Buttons list only for a loaded profile. The
  [cluster role](models/legacy_controls.py) groups 23 Apex 5 keys or 25
  Vader keys including C/Z. `GameFilterModel.total` distinguishes a missing
  catalog from an empty search result.
- Offer legacy takeover on Controller only with `third_party_available`.
  Recheck model and firmware under the claim. Apex 6 exposes the GPA6
  setting on Device.
- Use [FirmwareNotice](qml/components/FirmwareNotice.qml) for known quirks
  with a workaround. Bind `applies` to the current model, describe the
  `symptom` and supply the `workaround`. Keep device actions in the normal
  operation paths. The [Dock page](qml/pages/DockPage.qml) names the
  affected model because the CD2 cannot identify the seated pad.
- Install [i18n.py](i18n.py) in every engine. Kirigami can call
  `i18ndc(...)` from `TextMetrics` even for a hidden label. The shim
  supplies JavaScript functions including KUIT variants and substitutes
  numbered arguments without translating strings.

## Models

QML accesses the models through `App` in module OpenFlydigi 1.0. Every Python
module with a `@QmlElement` must define `QML_IMPORT_NAME = "OpenFlydigi"` and
`QML_IMPORT_MAJOR_VERSION = 1` in its own globals.

| Module under `models/` | State and responsibilities |
|---|---|
| `device.py`, `devices.py` | `DeviceModel` shows connection, battery, status and errors. `DevicesModel` tracks discovery and the separate pad and dock selections behind one picker. |
| `dock.py`, `dock_image.py` | Project the CD2 session, edit the crop and trim, and sample LED colours once per frame and framing revision. |
| `dsmode.py`, `xhaptics.py`, `playback_status.py` | Track DualSense sessions, manual playback, Auto settings and capture readiness. |
| `games.py` | `GameListModel` resolves each game's route. `GameFilterModel` is a `QSortFilterProxyModel` with search text, route filter and total. |
| `lighting.py` | `LightingModel` and `ColourListModel` stage effect parameters and colours. Legacy effects use up to five colours. |
| `profile.py`, `profile_list.py`, `profile_files.py` | Project the edit session and slot contents. Queue scoped profile imports and exports on a separate thread pool. |
| `legacy_controls.py`, `legacy_feedback.py` | Edit buttons, turbo, motion, sticks, triggers and vibration. |
| `profile_common.py`, `gpa6_*.py`, `vader5.py` | Key labels, curve helpers and the [GPA6 editors](../docs/development/gpa6-desktop.md). |
| `profile_catalog.py`, `library.py` | One QML library, local package collections and device-bound backup and restore reviews. |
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
  tracks the mapping, pending macro edits, motors and lighting.

## Tests

Run the [Qt suites](../docs/development/testing.md#pull-request-checks)
in the GUI environment. These commands check the bindings, Kirigami,
FormCard, desktop style and QtTest and provide isolated writable XDG
directories. The suites use mock controllers and run offscreen.

```bash
ci/run-suite models
ci/run-suite shell
ci/run-suite qml
```

For focused checks, run individual scripts. Some exit successfully with
a skip message if PySide6 is missing. See [the full inventory](../ci/test-suites)
for per-editor and firmware cases.

```bash
python3 tests/test_models.py               # model contracts without a QML engine
python3 tests/test_apex6_gui.py            # controller selection and GPA6 jobs
python3 tests/test_apex6_xhaptics_gui.py   # playback, relay ownership and Auto
python3 tests/test_gpa6_session_gui.py     # drafts, verification and recovery
python3 tests/test_shell.py                # complete window and navigation
python3 tests/test_qml.py                  # real events on QML controls
python3 tests/test_qml.py -functions       # list QtQuickTest cases
```

Individual window tests default to `QT_QPA_PLATFORM=offscreen`,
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
`python3 ci/test-suites.py` to check registration. Register new functions
in the `main()` tuples in `test_models.py` and `test_shell.py`. QtQuickTest
discovers files under `tests/qml/` automatically.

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
- Stub `host_client.stop_relay` and `dsmode.restart_controller` in model tests.
  Run `python3 tests/test_host_helper.py` on the host to exercise the protocol
  with a private session bus, temporary install paths and simulated relay owners. Add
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
