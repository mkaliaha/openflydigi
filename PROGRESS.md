# OpenFlydigi project status

This document records current implementation status, validation level, known
limitations, and planned work. It does not repeat the wire protocol or the
reverse-engineering record.

Detailed evidence lives in [PROTOCOL.md](PROTOCOL.md) and
[docs/](docs/). User setup and command examples are in
[README.md](README.md).

## Status labels

| Label | Meaning |
|---|---|
| Hardware-validated | Exercised on the named physical device |
| Game-validated | Exercised in a real game through the complete route |
| Simulated | Covered by mocks or protocol tests, without the target hardware |
| Experimental | Implemented from protocol evidence but not tested on the target hardware |
| Partial | Some required user-facing or end-to-end path is missing |
| Unsupported | Intentionally unavailable or refused |

## Hardware support

| Hardware | Status | Scope |
|---|---|---|
| Flydigi Apex 5 | Hardware-validated | Reference controller. Profiles, mappings, macros, sticks, gyro-to-stick, vibration, adaptive triggers, lighting, settings, display, game routes, and virtual-DualSense relays are implemented. |
| Flydigi Vader 5 Pro | Experimental and partial | Identity, capability gating, profiles, mappings, sticks, gyro, vibration, lighting, settings, v3.2 macro-store handling, and a derived factory profile are implemented. No Vader 5 hardware has been tested. |
| Flydigi Apex 6 / Apex 6 Pro | Experimental, with selected Pro hardware checks | GPA6 identity and snapshots, global settings, simple remapping, timing fields, lighting and profile selection/save verified on Pro firmware 9.0.6.8. Stick/trigger response editing has independent codec, fake-pad, hardware write/read-back and guided physical-input coverage. Native vibration and scene settings have storage and selected physical acceptance. Macro editing has independent codec, fake-pad, hardware storage and selected guided playback checks. The Pro passed in-game grip audio, trigger waveform and gyro checks. Native-engine fixtures cover game-trigger conversion, grip setup, stop and fresh motor-RAM replay. Exact live-mode restoration remains unverified. The desktop settings, profile, button/Shift, analog, macro, feedback, gyro and lighting editors have fake-controller coverage. The app and CLI support the profile library and wired screen uploads. The desktop can enable the experimental USB relay per pad. See [findings](docs/findings-apex6.md). |
| Flydigi CD2 dock | Hardware-validated with one noted gap | Device identity, four settings, generated lighting, and picture/GIF sampling are hardware-validated. Nickname read/write is implemented, but nickname writing is not hardware-verified. |
| Other Flydigi hardware | Unsupported | It may be discovered by the shared transport. Normal configuration commands refuse unsupported models; explicitly ungated developer bench tools are outside that guarantee. |

### Vader 5 boundaries

The Vader 5 must remain labeled experimental until these paths are verified:

- real device discovery and permissions;
- profile and settings reads/writes on hardware;
- v3.2 commands 172/173/174 and the separate macro store;
- the derived factory profile and per-slot restore;
- the physical evdev input-node name and product identifier;
- the virtual-DualSense relay, SDL ignore identifier, rumble, motion, and
  haptic-audio behavior;
- the trigger-motor configuration block.

Known capability differences are enforced:

- no ForceAdapt force triggers;
- no 160×80 display;
- a vibration motor in each trigger instead of force resistance;
- C and Z input buttons;
- protocol v3.2 macros in a separate store.

The Triggers, Screen, and Games pages are hidden when their required capability
is absent. The trigger-motor configuration backend exists, but no page exposes
it.

### Apex 6 configuration gaps

The CLI and backend now edit stick deadzones, response curves, inversion and
output shape, plus trigger travel and nonlinear response curves. The new XMUL
profile object reuses existing profile method names and UI units while retaining
exact native coordinates. Four hardware write/read-back/restoration cases and
seven guided physical checks passed. The latter exercised left-side controls
against the unchanged right side: inversion, output caps, custom midpoints,
circular output, inner/outer deadzones and trigger travel. Exact cutoff positions
were not measured with calibrated physical input. Every test restored the
original slot and all four configuration RAM blocks.
Existing settings/remapping/lighting acceptance results are recorded separately
in the findings; A4 edits can persist even without explicit save.

Richer button activators and Shift-layer creation now have a lossless backend and
CLI: all seven activator types, up to five actions per source, typed action
targets and validated existing layer/macro references. Independent native
encoder fixtures cover both XMUL versions; fake-pad tests cover guarded writes,
rollback and restoration. Physical acceptance is recorded separately in the findings.
Seven hardware storage/restoration cases and six guided physical phases passed:
single/long/double press, press/release pulses, toggle, simultaneous actions,
hold Shift and toggle Shift. Every phase restored all original configuration
bytes and the active profile. Other typed target effects remain unverified.

Trigger/stick action-zone editing now also has a shared profile API and CLI,
with four travel zones per trigger, eight radius/direction zones per stick,
three angle modes and per-layer selection. Nineteen focused tests include 88
independent complete-profile vendor-encoder comparisons and guarded fake-pad
writes. Seven hardware storage/restoration cases passed. Guided physical checks
verified both trigger ranges, stick 4-way/8-way/overlapping modes, radius ranges
and Shift-layer activation. An unexpected X event in the initial combined Shift
phase did not recur in isolated or controlled combined follow-ups. The user
reported possibly misunderstanding that step's instructions; the cause remains
unconfirmed and documented. All nine physical phases restored the original
profile and configuration bytes; every test session exited cleanly.

Native vibration and trigger-scene settings now have a backend/CLI matching the
web controls: paired grip strength, independent trigger-bound feedback, twelve
scenes, travel/frequency levels and mode-conflict handling. Independent vendor
fixtures cover 160 vibration edits and 60 scene parameter combinations. Fourteen
vibration and seventeen scene/transition hardware cases verified read-back and
restoration on Pro 9.0.6.8. A read-only status timeout interrupted one snapshot;
a fresh snapshot confirmed the original state, and remaining cases used bounded
read retries. Guided checks confirmed steady grip output and stopping, native
trigger binding, Pistol travel, Rifle frequency, both-trigger Sword, Normal mode
and switching a scene back to vibration. An A-gated comparison confirmed trigger
feedback follows its own movement while the rumble request stays constant.
Active-playback status reads caused rearming and now wait until idle; evdev
overrun recovery was also fixed. All sessions exited and original settings were
restored exactly. The desktop Vibration and Triggers pages expose these settings.
The findings record the physical limits and diagnostic observations.

Macro editing now has a lossless backend and CLI. The profile object reuses
`macros`, `macro`, `set_macro`, `set_macros`, `clear_macro` and `macro_limits`,
plus the existing delay/event step conventions and typed action codec. Native
IDs, layers and four playback modes stay explicit. It supports names, copying,
atomic create-and-bind, and deletion with matching binding/zone cleanup.
Twenty-three focused tests include 43 independent full-profile encoder fixtures;
eight hardware storage cases passed with all original RAM blocks restored.
Six guided playback checks also passed: once, immediate-stop loop,
finish-current-sequence loop, held chord, Shift-layer trigger/stick output and
deletion preserving an unrelated action. All phases restored the original slot
and four RAM blocks. The desktop Macros editor has fixture and mock coverage.
Physical behavior of other typed targets remains unverified.

Gyro configuration now has a backend/CLI with shared motion method names,
target/activation IDs and button names. Native curves, LT/RT activation,
secondary keys, inversion and mouse radius remain explicit; incompatible legacy
sensitivity fields are not exposed. Sixteen focused tests include 104 independent
vendor encoder fixtures. All 29 backend scripts, 772 GUI model checks and REUSE
lint pass. Six Pro 9.0.6.8 hardware storage cases verified exact read-back and
restoration; one pre-commit status timeout was cleaned up before resuming only
unfinished cases. Eight guided movement phases covered hold/toggle activation,
both stick targets, LT/RT activation, direction inversion and the zero-output
curve. Both sessions exited with exact restoration. Two brief inactive
excursions and one mixed horizontal inversion trial remain documented without
assigning a cause; the focused left-release repeat passed. Mouse output and
precise nonlinear response remain physically unverified.

Restorable profile packages and a named local library now have a reusable
backend and CLI. Packages retain mapping, lighting and motor bytes, including
macros, gyro, zones and reserved data. Restore targets the active slot with
compatibility checks, automatic CLI recovery copies, ordered writes, complete
read-back and exact-state rollback. Unsupported motor-byte changes are refused;
globals and diagnostic snapshots are outside the restore format. Thirty focused
tests include 395 independent vendor-encoded profiles, failure/rollback and
read-timeout coverage. All 30 backend scripts, 772 model checks and REUSE lint
pass. Seven hardware cases cover individual/combined domains, save/reselection,
cross-slot reuse and CLI recovery. A UUID read timeout before cleanup writing
was recovered with a separately verified baseline restore; only unfinished
cases resumed. Final snapshots match all four original slots and globals, with
the original active slot restored. No new physical-output claim is made.

Screen image/GIF upload now reuses the existing codec and serial transport,
with GPA6 upgrade entry and an explicit CLI opt-in. Thirty focused tests cover
independent vendor packet fixtures, identity/wired/USB-port selection, ACKs,
partial writes, bounded retries and interrupted-upload recovery. All 31 backend
scripts and 772 GUI model checks pass. LCD animation/status flags remain
documentation only by user choice. On Pro 9.0.6.8, wired CLI uploads of a still,
two-frame animation and the 137-frame official stock resource passed, with
user-confirmed display output. The stock animation is restored and final
identity/profile/configuration snapshots match the baseline exactly. Recovery
after an interrupted transfer is software-tested only; GUI wiring is pending.

The GUI foundation now routes Apex 6 explicitly through its native backend.
The existing Controller, Device, Buttons, Macros, Sticks, Gyro, Vibration, Triggers
and Lighting pages handle active-profile reads,
slot selection/save, all supported global fields and all six lighting effects.
Read-back, UUID/slot guards, stale-edit refusal, dirty reconnect preservation and
late acknowledgements are covered by fake-controller tests. The native Buttons
editor now supports four layers, seven activator types, up to five actions per
button, typed outputs and profile-wide long/double-press timings. The GUI edits
match 50 complete independent vendor fixtures. Apply/save uses the package
transaction's full prior-state checks; edits made during a write remain dirty,
and lighting replies cannot confirm unsent mappings. Window and
interaction checks cover native pages and returning to Apex 5. Native Sticks and
Triggers now edit exact response endpoints and zero to two interior points,
stick presets/circular range/inversion, and per-layer trigger travel or stick
direction/radius zones. Zone targets reuse the button output fields. The curve
plot previews stored points; it is not a measured firmware response. Unsupported
data remains preserved, and explicit zone clearing is scoped to one side/layer.
GUI edits match 24 response and 88 zone vendor fixtures. The editors share the
existing profile transaction and dirty/reconnect handling. Native Macros now
supports creating, copying, naming and deleting definitions per layer, all four
playback modes, typed outputs and step/timing editing. Complete draft sequences
are validated before entering the profile; pending drafts survive navigation
and reconnect and block Apply/Save. Unknown bodies remain readable and preserved
during metadata-only edits. Deletion cleans matching same-layer bindings.
GUI edits match all 43 independent macro fixtures. Live recording captures
the selected pad into a new macro draft. Native Vibration edits paired grip levels and independent trigger
feedback, while Triggers adds the 12 native scenes and travel/frequency controls.
The editors use the existing haptics backend and share the guarded profile
transaction for mapping and motor changes. Scene/feedback conflicts and Normal's
response/Base-zone reset update every native view; Shift zones stay intact.
All 160 vibration fixtures and 60 scene combinations match, with both sides
checked. Model/worker tests cover failed-write rollback, stale state, newer edits
after acknowledgements and motor-only reconnect preservation. Unknown motor
records remain read-only and zero feedback strength is explicit.
Native Gyro now edits targets, hold/toggle activation, primary/secondary keys,
inversion, mouse radius and the native response curve through the existing
mapping API. Hidden activation slots and both record layouts are preserved;
mixed activation modes are explicit. Unsupported records are read-only and a
malformed curve disables only curve editing. Sticks, Triggers and Gyro share
the same curve controls. All 104 complete vendor gyro fixtures match GUI edits;
worker checks cover guarded Apply/Save, rollback, stale context, late replies
and reconnect/reload. Physical testing of edits made in the Gyro page is pending. Mouse
output/radius and precise nonlinear curves retain their existing physical limits.
The desktop includes profile backup/restore and wired screen uploads. Apex 6 remains
outside the legacy backend allowlist and selecting it does not change the
daemon's legacy pad preference.

### Apex 6 game-audio synthesis

The offline Go renderer converts stereo 48 kHz PCM to limited 1 kHz grip
samples. Across all five grip and three trigger presets, 7,160 stereo frames
matched the xHaptics 5.0.2.12 reference routines within 0.000007 after
limiting. Block lengths and source sequence numbers matched across a gap in
the audio. A separate comparison of 306 synthetic HPSS/Fusion block pairs
and 3,053 routed ticks matched every mixed sample, output amplitude and
channel enable. The renderer can preview either trigger held at a fixed
pressure. Fusion waveform generation, source handover, live capture and
controller delivery are pending. [Renderer and comparison commands](docs/xhaptics-engine.md#render-a-recording)

## Feature status

This table covers Apex 5, Vader 5 and CD2. The preceding section records
[Apex 6 support and validation](#apex-6-configuration-gaps).

| Feature | Apex 5 | Vader 5 | CD2 | Notes |
|---|---|---|---|---|
| Device discovery and identity | Hardware-validated | Experimental | Hardware-validated | Legacy configuration supports `k5` and `f5`; `k6` discovery is separate from opt-in grip output. Selection is separate from model/capability permission. |
| UID, nickname, and registry selection | Hardware-validated | Simulated | Hardware-validated except nickname write | Standard selectors accept node, UID/prefix, MAC, or nickname. Dock nickname writing is implemented but not hardware-verified. Not every tool uses the registry selector. |
| Multiple devices in desktop/daemon | Desktop verified with Apex 6 Pro | Simulated | Simulated plus one real dock | Both desktop enumeration orders, reconnect and per-pad lighting passed on an Apex 5 and Apex 6 Pro. Multi-pad daemon routing has mock coverage. [Physical results](docs/findings-apex6.md#two-pad-desktop-acceptance) |
| Profile read/write/apply/save | Hardware-validated | Experimental | Not applicable | Reading a profile switches the running slot. Unsaved changes are volatile. CLI `apply` skips stored force-trigger engagement on models without adaptive triggers. |
| Profile backup/restore | Hardware-validated | Partial | Not applicable | Desktop packed backup includes a v3.2 macro store. The CLI raw-blob format does not. |
| Single-slot factory restore | Hardware-validated | Experimental | Not applicable | Writes the model-specific factory profile and saves it. It is not command 175. |
| All-slot reset | Hardware-validated | Unverified | Not applicable | Command 175 resets every profile and name, ignoring the requested slot. |
| Switch-bank copy | Hardware-validated | Unverified | Not applicable | Command 171 copies the active XInput profile into the matching Switch slot. |
| Button mapping and turbo | Hardware-validated | Experimental | Not applicable | Vader includes C and Z as sources. |
| Macros | Hardware-validated, v3.1 | Experimental, v3.2 | Not applicable | Recording, building, editing, binding, and clearing are implemented. |
| Stick configuration | Hardware-validated | Experimental | Not applicable | Preset curves and circular range are implemented. Custom-curve UI is pending. |
| Gyro-to-stick mapping | Hardware-validated | Experimental | Not applicable | Runs on the controller and works without a host process. |
| Grip vibration | Hardware-validated | Experimental | Not applicable | Vader trigger-motor interaction is unknown. |
| Adaptive trigger effects | Hardware- and game-validated | Unsupported | Not applicable | Six live effects, stored effects, and vibration binding are implemented for Apex 5. |
| Vader trigger motors | Not present | Partial | Not applicable | Stored block parsing/writing exists; editor and live-behavior verification do not. |
| Lighting | Hardware-validated | Experimental | Hardware-validated | Controller and dock lighting use uploaded/generated frames. |
| Apex display | Hardware-validated | Not present | Not applicable | Serial bootloader upload works when wired; about 25 seconds per frame. |
| Device settings | Hardware-validated except restart | Experimental | Hardware-validated | Restart command exists but has not been sent to hardware. |
| Per-game daemon | Game-validated for Apex routes | Unsupported for adaptive-trigger routes | Not applicable | Tier-1 vibration bind can fan out to compatible pads; other routes use the selected pad. |
| Virtual DualSense over uhid | Game-validated | Experimental, incomplete validation | Not applicable | No haptic-audio endpoint. |
| Virtual DualSense over USB/IP | Game-validated | Experimental, incomplete validation | Not applicable | Supports haptic audio through `vhci-hcd`. |
| Sleep/reconnect during DualSense mode | Game-validated | Unverified | Not applicable | On Apex 5, the virtual pad and game audio stream survive physical-pad sleep and reconnect. |
| Desktop application | Hardware-validated on Apex/CD2 | Experimental | Hardware-validated | Device-specific pages are capability-filtered. |
| System setup | Hardware-validated for Apex/CD2 | Partial | Hardware-validated | Current udev and SDL identifiers are Apex/CD2-specific; Vader setup is not validated. |

## Adaptive-trigger routes

The current fetched game list is external data, not a repository constant.
Route availability and counts may change when it is refreshed.

| Route | Mechanism | Apex 5 validation |
|---|---|---|
| Vibration bind | Pad-side command 82, driven by game rumble | Game-validated in Death Stranding 2 |
| Forza telemetry | UDP Data Out on port 5300 into the rule engine | Game-validated in Forza |
| DSX listener | DSX-compatible UDP on port 7878 | Simulated by `tests/test_dsx.py`; used by third-party mods |
| Memory monitor | Reads a game process using Flydigi monitor configs | Game-validated in Dark Souls: Remastered |
| Virtual DualSense over uhid | DS5 reports and adaptive-effect translation | Game-validated in Deathloop |
| Virtual DualSense over USB/IP | DS5 USB device, effect translation, and haptic audio | Game-validated in Deathloop |
| Third-party game mods | Game-side mod sends DSX packets | Interoperates through the DSX listener; mods are not shipped or supported |

DualSense emulation is enabled per physical controller. Apex 5 supports USB/IP
and a HID-only uhid fallback. The base Apex 6 and Apex 6 Pro support USB/IP.
On Pro firmware `9.0.6.8`, hardware checks covered left/right trigger routing,
in-game trigger waveforms, stereo grip audio, all three gyro axes and in-game
gyro. Forza Horizon 6 verified HID grip rumble through Steam Input. Physical
playback on the base model remains unverified. [Game results by model](docs/findings-games.md#dualsense-mode) · [Apex 6 hardware findings](docs/findings-apex6.md#implemented-usb-dualsense-integration)

## Known limitations

| Area | Limitation | Current behavior or mitigation |
|---|---|---|
| Fresh clone | Game data is not tracked | Run `tools/fetch-configs` before the daemon, auto policy, Steam wrapper, Forza route, or a populated Games page. |
| Device selector | The registry selector is not universal | Multi-device runtime tools listed in README support it. Apex-specific `flydigi-haptics` and `flydigi-run` currently open the first controller-family node and only then apply an Apex capability gate. A Vader sorting first can therefore block a later Apex. `flydigi_cmd.py` accepts only a raw path; probes vary. |
| Vader 5 | No target hardware has been tested | Treat all Vader behavior as experimental. Do not infer support from mock results alone. |
| Vader DualSense | Input discovery and launch identifiers remain Apex-specific/unverified | Do not publish the Apex `37d7:2501` ignore option as a confirmed Vader value. |
| Vader macros | Commands and layout are transcribed but unverified | The app displays an experimental warning on v3.2 profiles. |
| Vader CLI backup | Raw profile backup omits the separate macro store | Use the desktop packed backup for complete v3.2 data. |
| Trigger motors | Stored configuration exists without a UI or live test | Build and validate a Vader-only editor before calling the feature supported. |
| DualSense enumeration | With an Apex 5 and a Pro masked, SDL2 listed two virtual DualSense pads and rumble reached each selected pad. | [Mask a physical pad before launching the game](README.md#masking-the-physical-pad-for-games). |
| DualSense startup | Games usually open the controller audio stream once | Start DualSense mode before starting the game. |
| Steam Input | It can present an Xbox controller to the game. | Disable Steam Input for titles using native DualSense feedback. |
| Physical-pad sleep | The Apex 5 leaves the USB bus entirely | Session relays and the daemon re-resolve nodes. Short commands may report no device until a button wakes it. |
| Apex 5 profile edits | Working-memory changes are discarded on sleep, profile change, or power loss | Use `--save` or **Apply and save** to keep an edit. |
| Apex 6 profile edits | An applied mapping survived a slot change and controller/receiver restart on Pro firmware 9.0.6.8 without explicit Save | To undo a trial, reapply the original values or restore a profile package to the original active slot. |
| Apex 5 display | Wired serial uploads take about 25 seconds per frame | Keep animations short and review the time estimate before starting. |
| Apex 6 display | The Screen page and CLI accept up to 150 frames over USB. The 137-frame stock upload took about four minutes on Pro firmware 9.0.6.8. | Use the Screen page or `flydigi-screen` with `--experimental-apex6` and the selected pad's UUID. Leave the pad connected during synchronization. |
| Memory monitor | Container boundaries prevent the required host process read | Run the route on the host with `ptrace_scope = 0`. |
| Game configs | Monitor pointer chains are build-specific | Run `--probe` after game updates. |
| Flatpak | Host process and relay management are incomplete | No supported Flatpak package exists yet. |
| PySide project metadata | `pyproject.toml` omits current GUI models, pages, components, and `gui/i18n.py` | Do not treat `pyside6-project build` or PyPI packaging as supported until the manifest is synchronized and packaging metadata is defined. |
| Multiple virtual DualSense devices | Each emulated pad has its own gamepad and USB audio device. A game controls which audio sinks receive haptics. | Enable each pad before launching the game. |
| Third-party control | Buttons/Macros editing controls are disabled selectively, not as a whole-page invariant | Buttons Reset All and shared profile footer behavior still need alignment if full lockout is required. |

## Current test state

The hardware-free test suite includes the following checks.

- 31 backend `tests/test_*.py` scripts.
- 8 Qt-dependent Python scripts: `test_models.py`, `test_shell.py`,
  `test_qml.py`, `test_apex6_gui.py`, `test_apex6_analog_gui.py`,
  `test_apex6_macros_gui.py`, `test_apex6_haptics_gui.py`, and `test_apex6_gyro_gui.py`.
- 17 QML files under `tests/qml/tst_*.qml`.

Run the [discovered backend set](README.md#tests) rather than maintaining a
hand-written filename list. All 31 backend scripts are hardware-free. The
documented loop continues after failures and returns nonzero if any script
fails.

Run Qt checks in an environment where distribution PySide6 and Kirigami are
installed:

~~~bash
python3 tests/test_models.py
python3 tests/test_apex6_gui.py
python3 tests/test_apex6_analog_gui.py
python3 tests/test_apex6_macros_gui.py
python3 tests/test_apex6_haptics_gui.py
python3 tests/test_apex6_gyro_gui.py
python3 tests/test_shell.py
python3 tests/test_qml.py
tools/generate-qmltypes
qmllint-qt6 -I . -I /usr/lib64/qt6/qml gui/qml/Main.qml gui/qml/*/*.qml
reuse lint
~~~

See [gui/README.md](gui/README.md) for distribution-specific Qt setup.

## Roadmap

| Priority | Work | Completion criterion |
|---|---|---|
| P0 | Complete CLI v3.2 backup/restore | `flydigi-mapping backup` uses packed profile + macro-store data and remains compatible with legacy raw files |
| P0 | Resolve selector gaps in Apex-specific tools | `flydigi-haptics` and `flydigi-run` find the first compatible Apex rather than failing when a Vader sorts first; probes either select explicitly or document their exact gate |
| P1 | Extend experimental Apex 6 support | Complete the remaining configuration codecs, validate the ordinary Apex 6 on hardware, and verify the Fusion waveform and handover from native rumble before connecting the Go output to paced reports. |
| P1 | Validate Vader 5 on hardware | Identity, permissions, profile/settings I/O, macros, factory restore, lighting, motion, rumble, and reconnect paths have recorded results |
| P1 | Generalize and validate Vader DualSense mode | Real evdev discovery, model-specific ignore ID, udev access, input, gyro, rumble, and haptic audio pass end to end |
| P1 | Add the Vader trigger-motor page | Editor matches the stored block and has hardware verification, including live-rumble interaction |
| P1 | Make third-party-control lockout internally consistent | Buttons/Macros actions and shared footer follow the documented policy and QML tests cover it |
| P1 | Synchronize PySide project metadata | The manifest covers every required Python/QML file and a clean `pyside6-project build` succeeds |
| P2 | Add custom stick-curve editing | UI exposes the two interior points and compiles the measured nine-point bank |
| P2 | Add stick diagnostics and grip-vibration test | Circularity, center offset, and vibration checks are available without bench probes |
| P2 | Cache profile titles safely | Cache is keyed by device UID, slot, and version tag without changing the active profile |
| P2 | Implement and validate cooperative command 28 lock | Write path is measured and failure/recovery behavior is documented |
| P2 | Validate controller restart command 29 | Hardware result is recorded before the desktop app exposes it |
| P2 | Tighten daemon process matching | Reduce confidence-zero cmdline false positives without regressing supported Proton launches |

## Safety invariants

These constraints should remain true through future changes:

- A configuration write is preceded by identity/capability validation unless
  the tool is explicitly documented as an ungated bench tool.
- Command 175 is always described as an all-profile reset.
- Both models check for a wired connection before entering the screen
  bootloader. On Apex 5, `--i-know` skips this check and can strand a wireless
  pad until it is power-cycled. The Apex 6 serial route rejects the override.
- Firmware update for controller program chips is not implemented.
- A profile save commits the currently running slot; the UI refuses to imply
  that another slot can be saved in place.
- Stored trigger effects are engaged only after the profile write/apply
  sequence finishes.
- A lost physical controller does not detach the virtual DualSense or leave
  buttons held.
- Proprietary Flydigi code, assets, configs, and mod archives remain untracked.

## Architecture

| Path | Responsibility |
|---|---|
| `flydigi/` | Dependency-free transport, protocol, profiles, effects, relays, setup, registry, and mocks |
| `gui/` | PySide6/Kirigami desktop application |
| `tools/` | Runtime commands, setup utilities, probes, simulators, and generators |
| `tests/` | Backend, Qt model/shell, and QML tests |
| `udev/` | Device-access rules |
| `pipewire/` | Retained negative-result experiment; not installed |
| `docs/` | Long-form findings and design evidence |

The public repository does not contain `gamelist.json`, `configs/`, `mods/`,
`decompiled/`, `bundle/`, `asar/`, `bin/`, or research scratch data. The first
three are fetched on demand; the rest are local analysis artifacts.

## Detailed documentation

| Document | Subject |
|---|---|
| [PROTOCOL.md](PROTOCOL.md) | Wire protocol and verification status |
| [docs/findings-profile-blob.md](docs/findings-profile-blob.md) | Profile layout, mappings, sticks, gyro, triggers, and macros |
| [docs/device-settings.md](docs/device-settings.md) | Settings, battery, vibration bind, lighting data, and command inventory |
| [docs/findings-steam.md](docs/findings-steam.md) | Locking, Steam interaction, and third-party takeover |
| [docs/findings-games.md](docs/findings-games.md) | Game detection, routes, and game validation |
| [docs/findings-haptics.md](docs/findings-haptics.md) | Virtual DualSense and haptic audio |
| [docs/findings-screen.md](docs/findings-screen.md) | Display upload paths, safety gates, and settings |
| [docs/findings-other-devices.md](docs/findings-other-devices.md) | Device codes, other controllers, and dock findings |
| [docs/findings-desktop-app.md](docs/findings-desktop-app.md) | Desktop state and apply/save behavior |
| [gui/README.md](gui/README.md) | GUI development, QML tests, and static checking |
| [docs/third-party-mods.md](docs/third-party-mods.md) | Unsupported third-party-mod route |

Licensing and third-party notices are summarized in
[README.md](README.md#licensing), [LICENSE](LICENSE), and [NOTICE](NOTICE).
