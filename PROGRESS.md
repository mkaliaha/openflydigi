# OpenFlydigi project status

[Hardware](#hardware-support) · [Profiles](#quick-profile-switching) · [Apex 5](#apex-5) ·
[Vader 5 Pro](#vader-5-boundaries) · [Apex 6 and Pro](#apex-6-validation) ·
[xHaptics](#apex-6-game-audio-synthesis) · [Game routes](#adaptive-trigger-routes) ·
[Known limitations](#known-limitations)

## Hardware support

Check the **model, main firmware and operation** before relying on a result.
Firmware replay runs controller code in an emulator. It can verify which
mappings load, but USB delivery, physical output and persistence after a
power cycle need hardware.

| Device | Supported features | Evidence and limits |
|---|---|---|
| Apex 5 | Profiles, lighting, settings, display, adaptive triggers and DualSense | [Hardware and game tests](#apex-5). Firmware replay covers 7.0.4.5. |
| Vader 5 Pro, 7.1.x.x | Experimental legacy profiles, settings and a separate v3.2 macro store | [Receiver discovery and reads](https://github.com/mkaliaha/openflydigi/pull/3) on controller 7.1.4.4 and receiver 0.4.6.7. Writes and playback tested in 7.1.5.4 replay. |
| Vader 5 Pro, 7.2.2.8 | Experimental GPA6 editing and recovery for all four slots | [Firmware replay and simulated receiver](#vader-5-boundaries). Linux configuration needs hardware testing. [Unstable wireless input](docs/research/vader5.md#wireless-input) reported on RF 1.0.4.8. |
| Apex 6, SKU 149 | Experimental GPA6 configuration, wired screen uploads, USB DualSense and trigger-only xHaptics | Simulated. Trigger playback and ordinary rotary grip rumble need physical testing. |
| Apex 6 Pro, SKU 150 | Apex 6 features plus linear grip waveforms | Experimental. [Physical checks](#apex-6-validation) cover specific operations on 9.0.6.8 and 9.0.8.6. |
| Apex 6 Pro Phantom Blade Zero (PBZ), SKU 152 | Experimental GPA6 configuration, Pro haptics when reported and [PBZ stock LCD animation](docs/guides/apex6.md#apex-6-screen-uploads) | Simulated on 9.0.6.8 and 9.0.8.6. [Wired testing on 9.0.4.1](https://github.com/mkaliaha/openflydigi/issues/2) confirmed tone output and reported motor cleanup errors. |
| Apex 6 Pro Zenless Zone Zero (ZZZ), SKU 153 | Experimental GPA6 configuration, Pro haptics when reported and [ZZZ stock LCD animation](docs/guides/apex6.md#apex-6-screen-uploads) | Simulated on 9.0.6.8 and 9.0.8.6. [Hardware confirmation](https://github.com/mkaliaha/openflydigi/issues/21) of firmware, features and format versions is pending. |
| Apex 6 Phainon (154), Endfield Camille (155), [Endfield Arcane (156)](https://github.com/mkaliaha/openflydigi/issues/43) and Apex 6 Pro EVA Ayanami Rei (157) | Shared GPA6 driver and [stock animations](docs/guides/apex6.md#apex-6-screen-uploads) | Simulated profiles and 9.0.8.6 motor replay. Downloads verified offline. Physical tests pending. |
| CD2 dock | Four settings, generated lighting, picture/GIF sampling and [stock animations](docs/guides/controllers.md#restore-cd2-stock-lighting) | Standard CD2 hardware-tested for ordinary effects. All 11 stock mappings verified offline on simulated docks. Physical stock playback and persistence are untested. Nickname writes are unverified. An Apex 6 Pro may need [lighting sync restored after sleep](docs/guides/controllers.md#cd2-charging-dock). |

Other models may appear in discovery. Standard configuration commands
refuse unsupported controllers. See [setup and selection](docs/guides/setup.md)
and the [command directory](docs/reference/commands.md).

[GPA6 Factory Reset](docs/guides/controllers.md#gpa6-factory-reset) has
offline coverage on Apex 6 and Pro 9.0.8.6 and Vader 5 Pro 7.2.2.8.
Physical resets, pairing loss and reconnect timing remain untested on
both firmware versions. Apex 6 Pro 9.0.6.8 has mock coverage only for this
operation. See the [replay results](https://github.com/mkaliaha/openflydigi/issues/20).

The [Orange Pi PC 2 USB experiment](docs/development/orangepi-usb.md)
ran with an Apex 6 Pro on 9.0.8.6 and Apex 5 on 7.0.4.5. Select one pad
for DualSense emulation or receiver pass-through including its vendor
channel. Fedora saw each controller disconnect and return in both modes
after a receiver replug. The Apex 5 receiver also dropped unexpectedly
during pass-through and recovered automatically. A separate two-pad
experiment delivered independent DualSense input with USB audio on the
first pad. This lab setup is outside the desktop packages.

### Quick profile switching

**Back up before trying a change.** Save affects the running slot. Before
saving, the desktop checks that the controller and slot still match the open editor.

| Family | What a slot change does | How to protect edits |
|---|---|---|
| [Apex 5 and legacy Vader](docs/guides/controllers.md#apex-5-device-settings) | Reading another slot can activate it and discard unsaved changes. On Apex 5 even a lighting read can change slots. | Apply the edits you want from both editors, then save. Save commits mapping, macros and lighting together. Reload to follow a switch on the pad, or switch back to keep editing. |
| [Apex 6, Pro and GPA6 Vader](docs/guides/controllers.md#apex-6-and-vader-5-pro-in-the-desktop-app) | A switch can persist an applied change without Save. A Pro on 9.0.6.8 retained a mapping after switching slots and restarting the pad and receiver. | The desktop warns before discarding drafts. Switching creates no backup. To undo a trial, restore a manual backup to the original slot. |

With no pending edits, the GPA6 editor follows the running slot. A draft
stays tied to its original slot. Use **Check again** after switching back. If a
write or switch is unconfirmed, use **Reload from pad** and verify what
persisted. Avoid on-pad remapping during a write. A change after the final
check can still reach storage.

| Switch coverage | Verified result |
|---|---|
| Apex 6 Pro 9.0.8.6 over the receiver | 8/8 quick switches confirmed by [queued A1](docs/protocol/gpa6.md#profile-selection-and-storage). No duplicate replies. All four RAM blocks matched their initial values on return to Profile 1. |
| [Apex 5 and Apex 6 Pro together](docs/research/apex6.md#two-pad-desktop-acceptance) | Both discovery orders, per-pad lighting, reconnect with an unsent edit and a slot change during refresh. |
| [Apex 6, Apex 6 Pro and GPA6 Vader firmware replay](docs/development/testing.md#local-firmware-acceptance) | Slot activation and destination RAM. Physical receiver timing for base Apex 6 and GPA6 Vader remains unverified. |
| [Desktop tests](tests/test_shell.py) | Stale writes and reloads. |

### Apex 5

Hardware tests cover profile reads, edits, saves, backups, restores,
factory resets and copying an XInput profile to the Switch bank.
Command 175 resets **all four XInput profiles and names**. Use the
[single-slot reset](docs/guides/controllers.md#factory-reset) to reset one.

| Apex 5 feature | Hardware result or limitation |
|---|---|
| Profiles | Button mapping, Turbo, inline v3.1 macros, gyro-to-stick, grip vibration, lighting and six adaptive trigger effects work on the pad. |
| Sticks | Presets and circular range work. Custom curve editing is unavailable. The firmware uses the [nine-point bank](docs/protocol/profiles.md#sticks-dead-zones-curves-and-circularity-at-offset-109-j1). |
| [Device settings](docs/guides/controllers.md#apex-5-device-settings) | The effects of report-rate writes and Xbox Home need measurement. Restart remains untested. |
| [Display](docs/guides/screen.md) | The [wired Apex 5 test](PROTOCOL.md#8d-the-serial-path--uart-ota-over-usb-cdc-the-route-that-drives-the-panel) confirmed playback after 14 frames in 11.2 seconds over serial with zero retries. The limit is 255 frames. |
| Game detection | Launch and exit tests use mock hardware. End-to-end Proton detection while Steam stays open and multi-pad daemon routing still need physical checks. |

### Vader 5 boundaries

The [firmware catalog](docs/research/vader5.md#which-space-station-supports-it)
offers the same images for standard, Dragon Ball Z and Elysia Elite editions
within each branch. Cross-edition profile transfers passed on simulated
controllers. The firmware determines the editor and backup format. The first GPA6
release is unknown. Vader has trigger vibration motors and C/Z buttons.
It has no display or force triggers. DualSense emulation is unavailable.

- **[Legacy 7.1.x.x](docs/guides/controllers.md#legacy-71xx)** supports
  desktop backups and `flydigi-mapping backup --packed`
  for v3.2 profiles. The raw 840-byte file omits the separate macro store.
  A packed restore replaces the slot’s recordings, even with an empty store.
  Some v3.1 profiles can have [hidden recordings](docs/protocol/profiles.md#checking-an-empty-macros-page).
  In [7.1.5.4 replay](docs/protocol/profiles.md#vader-5-pro-firmware-replay),
  **Apply and save** activated the macros. A physical single-slot restore
  stalled during macro transfer and still needs a retest. The legacy editor
  has no trigger-motor controls.
- **[GPA6 7.2.2.8](docs/guides/controllers.md#gpa6-7228)** supports
  independent trigger vibration, in-profile macros, switching, backup and
  [guarded recovery](docs/research/vader5.md#guarded-configuration)
  in the desktop and [CLI](docs/reference/vader5-cli.md).
  Portable profiles keep the destination’s global settings. Full recovery
  restores settings on the original controller and slot. The macro recorder
  and vibration test have simulated Linux input and rumble coverage.

**Check actual playback after restoring.** All [483 converted mappings](docs/research/vader5.md#mapping-inventory)
read back exactly on Vader but only 469 activated. The validator
rejects the 14 known failures. The Pro 9.0.8.6 loader accepted 471. Its
support for disabling an output differs from Vader’s. See the [analog zone limits](docs/research/vader5.md#analog-zone-playback)
and [on-pad mapping recovery](docs/guides/controllers.md#local-mapping-on-vader-5-pro-7228).

Hardware checks are still needed for permissions, wired and receiver delivery,
input identification, profile and settings writes, factory restore, macro
persistence, lighting, motion, trigger motors and reconnect. See [GPA6 hardware checks](docs/research/vader5.md#remaining-work-for-issue-13).

### Apex 6 validation

#### Physical checks on the Pro

The table covers **SKU 150 on 9.0.6.8** unless another version is given.
A storage check compares data read from the pad. A guided check also
observes the resulting input or motor response.

| Area | Verified on hardware | Limits |
|---|---|---|
| [Identity and settings](docs/research/apex6.md#apex-6-pro-hardware-findings-2026-11-07) | USB and receiver discovery, snapshots, global writes and restoration, lighting, profile selection, quick switching, stick precision and XInput Home | Report-rate values read back correctly. Actual polling rate is unmeasured. |
| [Stick and trigger curves](docs/research/apex6.md#response-curves) | Inversion, caps, custom midpoints, circular range, dead zones and trigger travel | Physical cutoff positions are uncalibrated. |
| [Button actions](docs/protocol/gpa6.md#richer-button-mappings) and [zones](docs/research/apex6.md#action-zones) | Timed presses, pulses, toggles, chords, Shift, both triggers and all three stick direction modes | One unexpected X event during combined Shift input remains unexplained. |
| [Macros](docs/research/apex6.md#macro-playback) | All four modes, held chords, Shift trigger and stick output, deletion preserving an unrelated action | Other output types need physical checks. |
| [Feedback and scenes](docs/research/apex6.md#motor-feedback) | Grip output and stop, independent rumble bindings, Pistol travel, Rifle frequency, two-sided Sword, Normal and return to vibration | Some scenes have storage coverage only. Status reads can interrupt held rumble. |
| [Gyro](docs/protocol/gpa6.md#gyro-configuration) | Hold and toggle activation, both sticks, LT/RT, inversion and a zero-output curve | Brief inactive movement and one inconsistent inversion result remain unexplained. Gyro mouse, exact curves and writes from the Gyro page need physical checks. |
| [Profile packages](docs/development/apex6.md#restorable-profile-packages-and-library) | Writes, save, reselection, cross-slot reuse and CLI recovery. All four slots, globals and the active slot matched the baseline after restoration. | Use a [full backup](docs/reference/apex6-cli.md#back-up-and-restore) to restore global settings. Screen content is separate. Diagnostic snapshots cannot restore profiles. |
| [Screen](docs/guides/apex6.md#apex-6-screen-uploads) | Wired CLI uploads displayed a still and a two-frame animation. The 137-frame stock upload took about four minutes. | Interrupted transfer recovery has software coverage. The limit is 150 frames. |
| [Turbo shortcuts on 9.0.8.6](docs/research/apex6.md#turbo-button-shortcuts-on-pro-firmware-9086) | 10 Hz rapid fire, M1 remapping and clearing over the receiver | The A–B shortcut did not record a macro. Stick direction shortcuts are untested. |
| [XMUL 1.10 on 9.0.8.6](docs/protocol/gpa6.md#xmul-110-on-pro-firmware-9086) | LB-activated tilt to the left stick, right-stick mouse and an LT zone mapped to B | Requires advertised mapping protocol 110. [Migration restrictions](docs/reference/apex6-cli.md#xmul-110-mappings) apply. |

#### Software coverage

The [firmware suite](docs/development/testing.md#local-firmware-acceptance)
uses the shared 9.0.8.6 image with separate base and Pro motor capabilities.
[Mock and editor tests](tests/test_apex6_gui.py) cover late replies, rollback,
reconnect and draft retention. A successful write acknowledges only the
submitted revision. Unfinished macro drafts block **Save profile**.
**Save lighting** remains available and leaves the macro draft in the app.

### Apex 6 Horizon UDP playback

Forza Horizon 4, 5 and 6 can drive xHaptics from UDP Data Out. Balanced
and Enhanced matched the stock engine in [7,728 replay comparisons](docs/research/horizon-effects.md#mixer-verification-after-the-fixes)
across 923,680 motor ticks. On a Pro, [FH6 Balanced](docs/research/xhaptics.md#fh6-desktop-manual-and-auto-on-the-apex-6-pro)
worked in Manual and Auto. Auto resumed after the pause menu and released
the pad and UDP port on exit.

### Apex 6 game-audio synthesis

**Base Apex 6** uses trigger waveforms only. [Motor selection](docs/research/xhaptics.md#motor-selection-on-the-base-apex-6)
matches the native driver offline. **Apex 6 Pro** adds linear grip output.
The following physical results cover the Pro.

| Test | Result |
|---|---|
| [Onimusha Manual](docs/research/xhaptics.md#onimusha-audio-preset-retest-on-the-apex-6-pro) and [Auto](docs/research/xhaptics.md#onimusha-auto-playback-on-the-apex-6-pro) | Grip and trigger feedback worked in both modes. Auto resumed on the same controller after reconnect, waited for Manual or DualSense to release it and freed the pad on game exit. |
| [FH6 grip playback](docs/research/xhaptics.md#forza-horizon-6-grip-playback) and [combined output](docs/research/xhaptics.md#fh6-combined-trigger-and-grip-playback) | Two 60-second grip-only runs had no drops, underruns or resyncs. Combined audio and rumble also drove the grips and held triggers. |
| [Pressure and attenuation](docs/research/xhaptics.md#apex-6-pro-trigger-pressure-and-grip-attenuation) | LT and RT pressure affected a shared trigger waveform. Both grips recovered after an [induced underrun](docs/research/xhaptics.md#apex-6-pro-grip-recovery-after-an-underrun). [Ctrl+C](docs/research/xhaptics.md#apex-6-pro-combined-playback-interruption) stopped combined playback with readable settings unchanged. |
| [Timing](docs/research/xhaptics.md#apex-6-pro-sustained-fusion-pacing) | A 15-minute synthetic run averaged 8.000 ms between host writes with no drops, underruns or resyncs. [First Fusion writes](docs/research/xhaptics.md#apex-6-pro-waveform-writes) took 79–83 ms from synthetic rumble onset. Physical cutoff latency is unmeasured. |
| [Speech filtering](docs/research/xhaptics.md#synthetic-speech-effects-and-rumble) | Strict softened synthetic speech while rumble pulses stayed clear. Both passes had delivery gaps. A comparison with actual game dialogue remains open. |

Offline, all 39 tested game configs resolved in Manual and Auto. All 15
grip/trigger preset pairs matched the [5.0.2.12 reference](docs/research/xhaptics.md#single-config-game-playback)
within 0.0000212 across 10,875 motor ticks. Every motor enable bit matched.

On [Pro 9.0.8.6](docs/research/apex6.md#native-engine-restoration-investigation),
Stop succeeded and the firmware rejected the subsequent motor replay
commands. In emulation, Stop itself reloaded the saved settings for that
profile. Other profiles and firmware may behave differently.
See the [xHaptics coverage and limits](docs/development/xhaptics.md#coverage-and-limits).

## Adaptive-trigger routes

| Apex 5 route | Evidence |
|---|---|
| Vibration binding | Death Stranding 2 drove the triggers with game rumble. |
| Forza telemetry | Forza Horizon 6 drove the triggers over UDP port 5300. The operator confirmed menu handling on Apex 5. A loopback test with a mock pad verified the 500 ms timeout. |
| DSX listener | [Simulated packets](tests/test_dsx.py) on UDP port 7878. Third-party mods are separate. |
| Memory monitor | Dark Souls: Remastered worked with its matching game configuration. |
| Virtual DualSense | Deathloop worked over USB/IP with haptic audio. The virtual pad and audio stream survived physical-pad sleep and reconnect. |

Both Apex 6 models use USB/IP with independent trigger presets by default
and optional shared Fusion. On Pro 9.0.8.6, [Deathloop](docs/research/apex6.md#trigger-routing-on-pro-firmware-9086)
verified separate presets and raw trigger travel. Pro 9.0.6.8 tests covered
trigger waveforms, stereo grip audio, gyro and FH6 HID rumble through
Steam Input. See [game results by model](docs/development/game-detection.md#dualsense-mode).

## Known limitations

| Area | What to check |
|---|---|
| Selection | [Desktop, daemon and xHaptics Auto](docs/guides/setup.md#which-controller-does-the-app-use) remember different choices. `flydigi-haptics` and `flydigi-run` use the first available Apex 5. [Some probes](docs/guides/setup.md#select-a-device) accept raw paths only. |
| Exclusive sessions | On Apex 6, [window tests](tests/test_apex6_xhaptics_gui.py) confirm that xHaptics and DualSense stay visible while either session holds the pad. Stop the active session before starting the other or changing controller settings. The sidebar behavior needs a hardware check. |
| Speech filtering | Use `-check-voice` on the renderer that plays the session. In a [source build](docs/guides/setup.md#build-the-renderer-from-a-checkout), Manual uses the checkout and Auto uses the installed helper’s copy. |
| DualSense | Start each relay before launching the game. [Mask the physical pad](docs/guides/gaming.md#masking-the-physical-pad-for-games) to avoid duplicates. Disable Steam Input for native DualSense feedback. Each relay exposes its own audio device over USB/IP. The game chooses which devices receive audio. |
| Game data | [Download game data](docs/guides/gaming.md#fetch-game-data) separately. Memory monitors need host permission and build-specific offsets. [Probe again](docs/development/game-detection.md#monitor-bring-up) after game updates. |
| Screen uploads | Use a cable and keep it connected through synchronization. Screen contents cannot be read back. For [bootloader recovery](docs/guides/screen.md#safety-requirements), confirm the tty because both generations share USB IDs. Controller firmware updates are unsupported. |
| Third-party control | Enabling third-party control disables individual Buttons and Macros controls. **Reset all to default** and the profile footer can remain available. |
| Distribution | Flatpak lacks complete host process and relay management. There is no supported Flatpak package. |

## Test coverage

The [test suites](docs/development/testing.md#pull-request-checks) cover
the backend, desktop, renderer, host helper and packaging without physical
controllers. [Offline firmware acceptance](docs/development/testing.md#local-firmware-acceptance)
covers Apex 5 7.0.4.5, Vader 5 Pro 7.1.5.4 and 7.2.2.8, and Apex 6 family
9.0.8.6. See the [documentation index](docs/README.md) for reproduction
instructions and the detailed hardware reports.
