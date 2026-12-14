# OpenFlydigi project status

See [setup](docs/guides/setup.md) and the [command directory](docs/reference/commands.md). This guide separates
physical results from simulated coverage and lists the remaining work.

[Hardware](#hardware-support) · [Apex 6 validation](#apex-6-validation) ·
[Horizon UDP](#apex-6-horizon-udp-playback) · [Game audio and rumble](#apex-6-game-audio-synthesis) ·
[Feature matrix](#feature-status) · [Game routes](#adaptive-trigger-routes) ·
[Known limitations](#known-limitations) · [Roadmap](#roadmap)

## Status labels

Read maturity and test coverage separately. Experimental and partial describe
the scope of support. Hardware, game and simulated results describe the evidence
for an individual operation. A successful read does not validate writes.

| Label | Meaning |
|---|---|
| Hardware-validated | Exercised on the named physical device |
| Game-validated | Exercised in a real game through the complete route |
| Simulated | Covered by mocks or protocol tests, without the target hardware |
| Experimental | Support is still evolving. Check the specific model, firmware, transport and operation for test results. |
| Partial | Some required user-facing or end-to-end path is missing |
| Unsupported | Intentionally unavailable or refused |

## Hardware support

| Hardware | Status | Scope |
|---|---|---|
| Flydigi Apex 5 | Hardware-validated | Reference controller. Profiles, mappings, macros, sticks, gyro-to-stick, vibration, adaptive triggers, lighting, settings, display, game routes, and virtual-DualSense relays are implemented. |
| Flydigi Vader 5 Pro | Experimental and partial | Legacy 7.1.x.x supports profiles, settings and the v3.2 macro store. GPA6 7.2.2.8 supports [four-slot configuration and restore](docs/research/vader5.md#guarded-configuration) on DeviceType 130 in emulation. A contributor verified legacy detection and reads on a 2.4 GHz receiver in [PR #3](https://github.com/mkaliaha/openflydigi/pull/3). Physical writes remain unverified. |
| Flydigi Apex 6 / Apex 6 Pro | Experimental | Native profiles, settings, screen uploads and USB DualSense emulation. [Physical results](#apex-6-validation) cover the Pro. The base model still needs hardware testing. |
| Flydigi CD2 dock | Hardware-validated with exceptions | Device identity, four settings, generated lighting, and picture/GIF sampling are hardware-validated. An Apex 6 Pro may need [lighting sync restored after sleep](docs/guides/controllers.md#cd2-charging-dock). Nickname writing is unverified. |
| Other Flydigi hardware | Unsupported | It may be discovered by the shared transport. Normal configuration commands refuse unsupported models; explicitly ungated developer bench tools are outside that guarantee. |

The [local firmware acceptance suite](docs/development/testing.md#local-firmware-acceptance)
passed with [Apex 5 7.0.4.5](docs/protocol/profiles.md#apex-5-firmware-replay),
Vader 5 Pro 7.1.5.4 and 7.2.2.8, and the shared Apex 6 family 9.0.8.6
image. It exercises application operations against the emulated handlers,
including Apex 5 inline macros and adaptive triggers, a simulated 2401
receiver and separate base and Pro motor capabilities. These results count
as simulated coverage.

### Quick profile switching

A physical Apex 5 on 7.0.4.5 reported quick switching enabled and Profile 3
running. During the smoke test the desktop had stayed on Profile 1 until
the app restarted. The desktop regression
tests reproduce the stale selection with simulated controllers.
[Firmware replay](docs/protocol/profiles.md#apex-5-firmware-replay) corrected
an assumption in the original architecture plan. Apex 5 stores lighting per
profile. Reading slot 1 lighting can switch the entire controller to slot 1.
The combined Reload and stale-write guards have mock and firmware coverage.
Physical confirmation of the updated desktop behavior is pending.

The [offscreen desktop tests](tests/test_shell.py) verified that Apex 6 Pro
Phantom Blade Zero 9.0.4.1, Apex 6 Pro 9.0.8.6 and Vader 5 Pro 7.2.2.8 mocks all follow a
hardware switch automatically with a clean editor. The Controller page
used A1 and A3 without sending a switch or Save. [Model tests](tests/test_apex6_gui.py)
cover retained drafts, refusing stale saves through either editor and
verifying a recovery copy before a manual switch. The new recording and
vibration checks used simulated devices. Physical retests remain open.

The [controller family pass](docs/development/controller-families.md)
also exercises base Apex 6 SKU 149 in [mock session tests](tests/test_gpa6_session_gui.py).
Dirty GPA6 editors recheck their original bytes after a shortcut back.
On legacy firmware a Save checks mapping, macros and lighting together.
These changes have mock and firmware coverage. They do not extend the
physical validation matrix.

### Vader 5 boundaries

The legacy driver requires 7.1.x.x. On [GPA6 7.2.2.8](docs/research/vader5.md),
the desktop and [CLI](docs/reference/vader5-cli.md) support all four slots.
Each write or switch requires a verified recovery file for the original
controller and slot. Portable profiles preserve destination settings.
The emulator verified rollback, slot selection, cross-slot macro playback,
queued Save and recovery after reload. The desktop recorder and vibration
test used synthetic Linux gamepad input and rumble. No physical Vader was available.
Of 483 web conversions, all read back exactly but only 469 activated.
The validator refused all 14 known failures. Switching slots can persist a
pending edit. [Issue #13](https://github.com/mkaliaha/openflydigi/issues/13)
still needs [hardware checks](docs/research/vader5.md#remaining-work-for-issue-13).
The exact firmware transition remains unknown.

The Vader 5 must remain labeled experimental until these paths are verified:

- access with the receiver udev rule on a restricted system;
- profile and settings writes on hardware;
- physical v3.2 macro transfers, playback and persistence after reconnect;
- the derived factory profile and per-slot restore;
- the physical evdev input-node name and product identifier;
- the trigger-motor configuration block.

Known capability differences are enforced:

- no ForceAdapt force triggers;
- no 160×80 display;
- a vibration motor in each trigger instead of force resistance;
- C and Z input buttons;
- a separate v3.2 macro store on 7.1.x.x and macros inside XMUL on 7.2.2.8.

The Triggers, Screen, and Games pages are hidden when their required capability
is absent. The GPA6 editor offers separate left and right trigger vibration.
The legacy trigger motor block has no editor.

#### Issue #13 desktop and firmware review

The IDs in this review refer to the original research history. The
six commits in `354edec..ae4c5ca` contain the same changes. Use `ae4c5ca`
to inspect the complete Vader tree before the architecture migration.

The 2026-12-13 review of `63d0729` led to the following fixes, verified
with firmware replay and mock desktop tests.

- **Local mapping.** XMUL 1.8 accepted two self-bindings. The editor now
  lets users fix them one at a time before applying. Replay verified the
  upgrade and byte-exact restore. XMUL 1.10 refused self-bindings on all
  eight extra buttons. The reader now offers a tested
  [on-pad recovery sequence](docs/guides/controllers.md#local-mapping-on-vader-5-pro-7228)
  when the shortcuts are enabled and explain all activation failures.
- **Desktop edits.** Failed switches and settings follow the confirmed
  values. A rejected recording reports its validation error. Controller
  selection asks before discarding Vader or Apex 6 drafts.
- **Recovery.** An unconfirmed profile switch or Save invalidates the
  running marker and blocks further writes to the profile and lighting.
  The Qt worker recovered from dropped A2 and A7 replies on emulated Vader
  firmware. Mock tests cover both Apex 6 models.
- **Legacy test.** The sleeping-pad test now waits for the failed read
  and simulates the shell’s wake-up poll before checking recovery.

The follow-up review of `0586541` reproduced a local remap during Apply
and just before Save. The [guarded writer](docs/research/vader5.md#guarded-configuration)
now stops at either boundary. The desktop checks reconnects and backup
slots, protects legacy drafts, cancels uncertain queued switches and
supports staged trigger-zone repairs. Linux macro recording retains
batched taps. The Vader rumble test checks UUID and slot before each
effect. Vader 7.2.2.8 and Pro SKU 150 on 9.0.8.6 share the
[measured press limits](docs/research/vader5.md#onboard-inputs-and-outputs).
The GPA6 mocks use measured checksums, Vader save and switch behavior,
and firmware-specific Pro motor replies.

The review of `00df157` on 2026-12-13 found nine more cases. Regression
tests now cover all nine.

- **Analog playback.** A trigger zone starting at 0–5 could leave a
  button held after release. Starts above 250 did nothing on either
  control. Diagonal stick zones did nothing in either four-way mode.
  The editors now check new assignments and flag affected stored zones.
  See the [firmware replay](docs/research/vader5.md#analog-zone-playback).
- **Local mapping.** A shortcut assigning the same button as a pending
  edit could be rolled back even though the app never sent the A4 commit.
  A shortcut after the last mapping read could also be persisted by A2
  without being in the outgoing backup. The writer now records a commit
  only at transmission and checks the outgoing mapping before and after A2.
- **Migration.** Adding a new zone to an old custom trigger curve, or
  changing the curve of a zoned trigger, could create a false migration
  conflict. Two legacy zero-width zones could block each other's repair.
  The editor now converts before new edits and stages necessary repairs
  before conversion.
- **Desktop state.** Updating a macro after reverting a step could blank
  the step list. The previous controller's editor stayed active during
  selection. Rejected vibration changes left the slider at the requested
  value. An unsupported controller could prevent startup selection of the
  only usable pad when the remembered pad was absent. The desktop now
  refreshes equivalent macro edits, disables the previous pad's controls
  during selection, restores refused slider values and counts usable pads
  for startup selection.

#### Issue #13 follow-up at `764a8f0`

The 2026-12-13 review found 17 cases in the Vader flow, including
shared editors, and a separate Apex 6 reconnect race also present on
`354edecd`. Desktop checks use mock controllers. The [firmware replay](docs/research/vader5.md)
uses Vader 5 Pro 7.2.2.8 and, for shared playback checks, Apex 6 Pro
9.0.8.6. Physical Vader verification is still open.

| Finding | Reproduction | Correction |
|---|---|---|
| 1 | Typing 42 minutes could immediately write 4 across all profiles. | Commit complete keyboard input and keep step controls immediate. |
| 2 | An inactive slot reported a zero checksum after a switch. | Superseded by the healthy factory and zero-CRC round trips below. |
| 3 | A stored stick Release with nonzero coordinates centered correctly but blocked the whole slot. | Validate stored timelines using the measured rule or the older web rule and preserve their original bytes. |
| 4 | A zone start of 75 became 250 and a Turbo interval of 150 ms became 500 ms. | Validate the completed number before updating the draft. |
| 5 | Undoing all mapping edits still upgraded XMUL 1.8 on a motor-only Apply. | Restore the original layout when the draft equals the converted baseline, including implicit grip defaults. |
| 6 | On release or Single press with Toggle Shift left Shift active. | Refuse those combinations in new bindings and recommend While held with Toggle Shift. |
| 7 | Switching to eight directions displayed Up for a Right zone. | Reapply the selected direction when the list changes. |
| 8 | A refused midpoint count survived reload and switching profiles. | Display the count the model accepted. |
| 9 | A stored 0–90 zone skipped by a stepped curve could reject either endpoint change. | Offer a validated joint range repair that keeps the assigned output. |
| 10 | Legacy retries added 2.05 seconds per snapshot on a simulated native-only 2401 receiver. | Recheck selected controllers directly in native framing after discovery. |
| 11 | The UI showed Stop recording before opening the input device. | Allow cancellation during setup and announce capture after verifying the open reader. |
| 12 | Named macro copies looked identical in the binding picker. | Include the macro ID. |
| 13 | Mixed activators and macros lost simultaneous outputs silently. | Check overlapping Turbo, macro, keyboard and consumer actions on one source. |
| 14 | Adjacent taps with a zero gap merged into one hold. | Warn about a release and new press at the same timestamp. |
| 15 | Trigger macro steps defaulted to zero and a nonzero Release produced no movement. | Default new trigger presses to full travel and flag ineffective positions. |
| 16 | Returning from the dock cleared an inactive lighting palette and the chosen new macro ID. | Retain editor state on an identical automatic read. |
| 17 | Reset guidance suggested that Shift inherited Base overrides. | Document native fallback and per-layer zones on the tested images. |
| Apex 6 | Editing after reconnect but before the status reply lost the new draft. | Check the draft revision and pending writes again when the slot arrives. |

The trigger sweep also found a narrow zone that a direct pull could
activate even though a gradual squeeze and release missed it. The editor
warns about this case and allows the mapping.

The [desktop tests](tests/test_shell.py) send keyboard events through
the KDE controls. The [model tests](tests/test_apex6_gui.py) delay status
and capture replies. A separate local run completed 32 reloads in one
window with no QML warnings. The two firmware images agreed with the
zone checks in all 384 sweep cases.

#### Issue #13 follow-up at `ae97780`

The [desktop tests](tests/test_shell.py) and [model tests](tests/test_apex6_gui.py)
cover the following repairs with isolated mock controllers.

- A picker or slider held across a slot change could edit the new profile.
  Replacing the snapshot cancels those gestures. Polling also uses A1's
  mapping and global checksums to detect same-slot changes. A conflicting
  draft survives a read-only mismatch and can be verified again.
- Rejected Turbo intervals, trigger thresholds, macro IDs and delays
  could submit the previous value. The controls now block the affected
  actions. Arrow steps use the typed number, including for immediate
  sleep-time writes.
- Returning to the original strength could flatten the factory grip curves
  or leave rounded trigger points. The editor starts from the confirmed
  curves and preserves unrelated edits.
- Multiple incompatible legacy macros can be repaired individually before
  applying. Retiming and copying a stored stick Release preserve its
  coordinates and reserved bytes. Refused additions retain the selection.
  Discarding a recording clears the update prompt. Stick-to-mouse errors
  appear on Sticks.

The [firmware replay](docs/research/vader5.md) checks fixed-point interpolation
for narrow trigger zones and the timing of overlapping macros on release.
The outgoing A2 check now permits an inactive zero checksum. Both a clean
factory profile and a stored, edited mapping with CRC16 zero switched back
exactly. Vader reuses each full read-back between consecutive writes and
still checks all four RAM fingerprints at dispatch. A7 acknowledges a
queued Save. Physical Vader output and flash persistence remain unverified.

#### Issue #13 follow-up at `6034526`

- On Apex 6, clicking Apply or Save after typing a rejected number could
  write the previous value. Both native editors now check the completed
  entry. Window and tray quit also resolve local edits before capturing
  the draft revision, so the first discard prompt remains usable.
- Switching away from a Vader profile could strand a draft even after
  returning to identical settings. **Check again** compares the original
  identity, active slot and all four blocks. An uncertain write still
  requires a reload.
- Vader now accepts reachable inverted trigger zones that release above
  the range. The CLI can reset a conflicting old curve before migration
  and keep the zones. [Offline replay](docs/research/vader5.md#analog-zone-playback)
  also covers the upper release boundary. Both measured engines re-enter
  Shift on repeated Long or Double press with Toggle Shift. The editors
  explain how to exit or alternate layers.
- The staged Vader writer reuses the full check's active slot result,
  avoiding duplicate-request pacing while retaining the final RAM checks.
  These results use mock controllers and firmware replay.

#### Issue #13 follow-up at `72df3c0`

- A collapsed input window could hide a held trigger output or reject a
  working zone. The editors use the measured linear response in that case
  and account for the Pro's initial dead zone. [Repeated pulls](docs/research/vader5.md#analog-zone-playback)
  can miss a zone that fired once. The desktop suggests repeatable ranges
  and both editors warn about those misses while allowing partial pulls.
- An immediate Shift on Base can interrupt a second action on that button
  or leave a Toggle active. The editors suggest a timed alternative.
  Moving or copying an existing stick Release now keeps its original bytes.
- Sidebar Reload resolves typed draft values before asking to discard
  them and cancels pending immediate settings. A Vader slot change cancels
  the focused number before disabling the editor. Number fields follow
  the KDE theme and **Update macro** accepts a first typed edit or correction.
- When a Vader write or switch stops before dispatch, **Check again** can
  recover the draft after a full match. An uncertain send still requires
  reload. Reordering identity and slot reads avoids repeated-command delays
  and keeps the final checks. Verification used mock controllers and offline
  playback. Physical Vader behavior remains unverified.

#### Issue #13 follow-up at `38dd1af`

- Vader can open, back up and switch away from a [Space Station recording](docs/protocol/gpa6.md#macro-editor)
  that reached 32 events mid-chord. New and edited timelines still require
  valid Press and Release sequences. Disconnecting while staging a mapping
  or lighting change keeps drafts available for verification if no mutation
  was attempted.
- Undoing an added midpoint or stick zone restores the unused bytes on
  Vader and Apex 6. This avoids marking an unchanged profile dirty or
  migrating its mapping. Finishing an Apex Apply no longer replaces the
  next number being typed.
- Reselecting the gyro target or turning it off preserves both axes.
  Returning to Right stick keeps Roll. New trigger bindings default to
  full pressure. Zero remains selectable and can cancel a physical pull.
- Apex 5 Auto remembers a recognized native Vader as ineligible until
  rediscovery. The [Vader mock](docs/research/vader5.md#configuration-and-persistence)
  uses the measured factory settings and firmware identity. It reproduces
  the risk of a late slot switch during a write. Verification used the
  offline editor, firmware replay and mock controllers.

#### Issue #13 controller and editor verification

- Apex checks the active mapping again before committing a staged write.
  An on-pad remap during staging survives even if it matches the proposal.
  Rollback starts with the commit attempt. Mapping-only writes leave unchanged
  trigger modes running. An edit after the last check can still race the commit.
- Pro 9.0.8.6 preserves its working XMUL 1.9 bytes on unrelated saves and
  same-slot recovery. Converting a local Turbo clear to 1.10 can prevent it
  from loading. Lighting Save now reports the verified profile to the editor
  so a new on-pad mapping cannot silently become a stale baseline.
- One pending Apex reload owns the profile and lighting result. Changing
  controllers, choosing another slot or disconnecting retires that request.
  Sleep edits follow the selected pad. Replacing a profile closes its colour
  dialog. Switching lighting modes retains draft palettes, and all eight
  swatches wrap at narrow widths. Apex activation choices exclude Vader C/Z.
- The macro editor accepts matched Hold releases and copies full Space Station
  recordings intact. Skipped final presses and merged holds get advice while
  Save stays available. Repeated gestures distinguish alternating Hold Shift
  from persistent output. Vader trigger zones can move both endpoints across
  the resting value together without enabling an unsafe intermediate range.
- The Pro mock exposes the delay between switch or save acknowledgement and
  execution. Runtime motor bytes and their checksum follow playback across
  slot changes until Stop. See the [Pro replay results](docs/research/apex6.md#profile-and-motor-state-in-pro-9086-replay).

Further checks against the same editor and firmware found these issues in
ordinary editing and during longer reads and saves.

- The [Apex CLI](docs/reference/apex6-cli.md#edit-the-active-profile) checks
  the layer before saving. Mapping queries with `--save` follow the same
  conversion rules as a standalone Save. Lighting reports incompatible
  options before writing and keeps the first palette colour for Solid.
- Changing Shift mode, stick side or trigger side keeps the chosen layer,
  coordinates or pressure, including zero. Turning tilt or stick mouse off
  and back on restores the original record within the draft. Applying a
  removal or replacing the profile ends that draft.
- A queued recorder waits for the selected input to open. Both GPA6 editors
  keep the first 32 steps and show when the limit ends recording. Copy
  preserves stored events even when a Space Station recording starts with
  a release. Both firmware images played the copy like the original.
- Switching controllers keeps the displayed resolution in sync. Clicking
  another setting no longer cancels a submitted sleep interval. During an
  Apex reconnect the old lighting controls wait for the active profile,
  so a reply for another slot cannot erase a newly accepted edit.
- On Apex 6 Pro 9.0.6.8 and 9.0.8.6, existing A1 replies also check the
  reviewed mapping during verification and Save. A local remap during
  motor read-back previously produced a stale success in 9.0.8.6 replay.
  The editor now requests a reload and withholds Save if it sees the
  change before dispatch. The Vader 7.2.2.8 and Pro 9.0.8.6 mocks retain
  the A3 transfer across a slot switch so interrupted reads exercise the
  same reload path as firmware.

Offline checks used the Space Station 5.0.3.10 editor, 483 mapping vectors
and `tools/replay-vader5`. The desktop saved and reloaded mappings, copied
three macro timelines and switched through all four slots on both Vader
7.2.2.8 and Pro 9.0.8.6 firmware handlers. Transport, storage and scheduling
were simulated. Physical flash completion, timing and actuator output remain
unverified.

### Apex 6 validation

The [native CLI](docs/reference/apex6-cli.md) and [desktop editors](gui/README.md#apex-6-routing)
use the GPA6 backend. The legacy configuration allowlist remains `k5` and
`f5`. The [desktop picker, Apex 5 daemon and xHaptics Auto](docs/guides/setup.md#which-controller-does-the-app-use)
remember their selections independently.

**An applied mapping can persist without Save.** On Pro firmware 9.0.6.8,
switching slots and restarting the pad and receiver left the edit in place.
Back up the active profile before testing. The diagnostic snapshot also
records global settings, but only a profile package supports restore.

#### Physical checks on the Pro

The results below cover firmware 9.0.6.8 unless specified. Storage checks
compare the bytes read back from the device and verify restoration. Guided
checks measure or observe physical output. A successful storage check alone
cannot establish what the user feels or what a game receives.

| Area | Verified | Limits |
|---|---|---|
| [Identity and settings](docs/research/apex6.md#apex-6-pro-hardware-findings-2026-11-07) | USB and receiver discovery, snapshots, global writes and restoration, lighting, remapping, profile selection and save, quick switching, stick precision and XInput Home | Report-rate values read back correctly. The actual polling rate remains unmeasured. |
| [Stick and trigger response](docs/research/apex6.md#response-curves) | Four storage cases and seven guided checks covered inversion, caps, custom midpoints, circular output, deadzones and trigger travel against an unchanged right side. | Exact physical cutoff positions remain uncalibrated. |
| [Button actions](docs/protocol/gpa6.md#richer-button-mappings) | Seven storage cases and six guided phases covered single, long and double presses, press/release pulses, toggles, simultaneous actions and hold/toggle Shift. | Other typed outputs need physical checks. |
| [Turbo button shortcuts](docs/research/apex6.md#turbo-button-shortcuts-on-pro-firmware-9086) | Pro 9.0.8.6 over the receiver verified 10 Hz rapid fire, M1 remapping and clearing. | Neither A–B attempt created a macro. Stick direction shortcuts remain untested. |
| [Action zones](docs/research/apex6.md#action-zones) | Seven storage cases and nine physical phases covered both triggers, all three stick direction modes, radius ranges and Shift activation. | An unexpected X event during combined Shift input did not recur in focused repeats. Its cause is unknown. |
| [Feedback and scenes](docs/research/apex6.md#motor-feedback) | 14 vibration and 17 scene/transition storage cases. Guided checks covered grip output and stop, independent trigger binding under constant rumble, Pistol travel, Rifle frequency, two-sided Sword, Normal and switching back to vibration. | Some scenes have storage coverage only. The test defers status reads until idle to avoid rearming output. |
| [Macros](docs/research/apex6.md#macro-playback) | Eight storage cases and six playback checks covered all four modes, held chords, Shift trigger/stick output and deletion preserving an unrelated action. | Other target types remain unverified on hardware. |
| [Gyro](docs/protocol/gpa6.md#gyro-configuration) | Six storage cases and eight movement phases covered hold/toggle, both sticks, LT/RT, inversion and a zero-output curve. | Two brief inactive excursions and one mixed inversion result remain unexplained. The focused repeat passed. Gyro mouse output, exact curves and physical writes from the Gyro page remain open. |
| [Profile packages](docs/development/apex6.md#restorable-profile-packages-and-library) | Seven cases covered separate and combined writes, save, reselection, cross-slot reuse and CLI recovery. All four original slots, globals and the active slot matched the baseline. | Global settings and screen material are separate. Unsupported motor-byte changes are refused. |
| [Screen](docs/guides/apex6.md#apex-6-screen-uploads) | Wired CLI uploads displayed a still, a two-frame animation and the 137-frame stock resource. The original configuration was preserved. | Both the GUI and CLI support upload. Interrupted transfer recovery has software coverage only. LCD animation and status flags are documented only. |
| [Desktop with two pads](docs/research/apex6.md#two-pad-desktop-acceptance) | An Apex 5 and a Pro passed both enumeration orders, reconnect with an unsent edit, per-pad lighting, Reload, Pro Save and a physical slot change during refresh. | Physical coverage of these actions does not extend to every editor or to daemon routing. |
| [XMUL 1.10 on 9.0.8.6](docs/protocol/gpa6.md#xmul-110-on-pro-firmware-9086) | Receiver checks covered LB-activated tilt to the left stick, right-stick mouse and an LT zone mapped to B. Suppressing native output preserved the mouse and zone actions. | The pad must advertise mapping protocol 110. [Migration restrictions](docs/reference/apex6-cli.md#xmul-110-mappings) apply. |

The [hardware findings](docs/research/apex6.md#physical-checks-on-apex-6-pro) record recovery from status
and UUID read timeouts. The affected tests verified the original state before
continuing or completing restoration. [Game results](#adaptive-trigger-routes)
cover the separate USB DualSense path. On Pro 9.0.8.6, [Mode 0 reloads the saved motor settings](docs/research/apex6.md#native-engine-restoration-investigation)
and the firmware rejects the subsequent native replay writes.

#### Software coverage

Independent encoder comparisons cover both legacy XMUL layouts and the
[firmware tests](tests/test_apex6_firmware.py) exercise protocol 110 and
migration. In the [firmware comparison](docs/research/vader5.md#mapping-inventory),
the Apex write checks matched the 9.0.8.6 Pro loader on all 483 converted
profiles. The Pro accepted 471, including two Disable bindings that the
Vader loader rejected. The base Apex 6 uses the same protocol 110 checks
and has mock coverage. The editor comparisons include 54 button bindings, two layer
creations, 24 response cases, 88 zone cases, 43 macros, 104 gyro cases and
160 vibration cases, plus 60 scene combinations.
Package tests include 395 vendor-encoded profiles. Screen tests cover packet
encoding, wired identity and port selection, acknowledgements, partial writes,
retries and recovery.

Fake-controller tests cover UUID, slot and prior-state checks, rollback,
reconnects and late replies. An acknowledgement confirms only the submitted
bytes. Newer edits remain pending. Unfinished macro drafts survive navigation
and reconnects and block the profile footer’s Apply and Save actions.
Lighting can still save the active slot without the draft. Unsupported records are preserved
where possible. See [desktop controls](docs/guides/apex6.md#desktop-profiles-and-settings)
for layer limits, curve previews, selected-pad recording and scene conflicts.

### Apex 6 Horizon UDP playback

Forza Horizon 4, 5 and 6 can drive Apex 6 haptics from UDP Data Out.
The stock Balanced and Enhanced presets matched Flydigi's output in all
7,728 replay comparisons across 923,680 motor ticks. On the Apex 6 Pro,
FH6 also produced feedback in desktop Manual and Auto with Balanced.
Auto resumed after the pause menu and released the controller and UDP port
on game exit. Physical playback on the base Apex 6 is still unverified.
[Horizon effect audit](docs/research/horizon-effects.md#mixer-verification-after-the-fixes) ·
[FH6 desktop tests](docs/research/xhaptics.md#fh6-desktop-manual-and-auto-on-the-apex-6-pro)

### Apex 6 game-audio synthesis

**[Apex 6 xHaptics](docs/development/xhaptics.md#desktop-handoff)** now has
a desktop mix editor, preset downloads, diagnostics and opt-in per-game detection.
Manual and [automatic playback in Onimusha](docs/research/xhaptics.md#onimusha-auto-playback-on-the-apex-6-pro)
produced grip and trigger feedback on the Apex 6 Pro. Auto resumed after
reconnect and waited for manual playback or DualSense to release the pad.
Onimusha closed its audio stream about 0.6 seconds before exiting. With the
[shutdown grace period](docs/development/game-detection.md#automatic-daemon),
Diagnostics showed **Stopped** and the pad was available again.
Installed-game discovery remains open.

Flydigi 5.0.2.12 uses a single audio config per game. All 39 published audio
configs in the December 10 catalog resolved in Manual and Auto. With the
corrected grip and trigger gains, all 15 HPSS preset pairs matched Windows
within 0.0000212 across 10,875 motor ticks. Every motor enable bit matched.
[Offline comparison](docs/research/xhaptics.md#single-config-game-playback)

In the three-minute Onimusha Manual retest on the Pro, the operator felt
slightly punchier triggers and grip vibration while walking. The change in
grip strength was inconclusive. The run had zero drops, underruns or resyncs,
and the active profile and global settings matched after playback stopped.
[Physical retest](docs/research/xhaptics.md#onimusha-audio-preset-retest-on-the-apex-6-pro)

**Apex 6 Pro grip Fusion passed.** Two 60-second
[Forza Horizon 6 runs](docs/research/xhaptics.md#forza-horizon-6-grip-playback)
combined live game audio and rumble without drops, underruns or resyncs.
Trigger waveform output was disabled in both runs.

**[Offline trigger Fusion](docs/research/xhaptics.md#offline-trigger-fusion) passed.**
All three trigger presets matched the native routines within 0.00000304
after mixing and shaping across 2,175 ticks. [Live trigger playback](docs/development/xhaptics.md#play-live-triggers)
reads the selected pad’s trigger travel and includes linear grips when present.
[Grip sleep and wake](docs/research/xhaptics.md#apex-6-pro-grip-sleep-and-wake)
passed on the Apex 6 Pro with a temporary three-second hold and trigger
output disabled. Both completed cycles returned to idle about 3.86 seconds
after release.
[Base Apex 6 motor selection](docs/research/xhaptics.md#motor-selection-on-the-base-apex-6)
matches the native driver offline. Physical rotary rumble remains unverified.
Pro [waveform routing checks](docs/research/apex6.md#waveform-routing)
found a shared trigger column. Two [synthetic audio tests](docs/research/xhaptics.md#apex-6-pro-trigger-pressure-and-grip-attenuation)
confirmed LT and RT pressure response, grip attenuation and a clean stop on normal
exit. [Ctrl+C stopped combined playback](docs/research/xhaptics.md#apex-6-pro-combined-playback-interruption)
with readable settings unchanged. Physical cutoff latency remains unmeasured.
With [FH6 rumble alone](docs/research/xhaptics.md#fh6-rumble-only-fusion),
feedback followed game rumble and stayed silent on straight asphalt.
[Adding live FH6 audio](docs/research/xhaptics.md#fh6-combined-trigger-and-grip-playback)
produced light vibration in the grips and held triggers during quiet stretches.
[Both grips recovered after an induced underrun](docs/research/xhaptics.md#apex-6-pro-grip-recovery-after-an-underrun)
with RT held and simulated rumble active.
A [15-minute synthetic Fusion run](docs/research/xhaptics.md#apex-6-pro-sustained-fusion-pacing)
averaged 8.000 ms between host writes with no drops, underruns or resyncs.
In a [synthetic grip handover comparison](docs/research/xhaptics.md#synthetic-grip-handover-timing),
both mixers produced Fusion output after 20 ms and restored audio 166 ms
after rumble went to zero.
On the Pro, [host writes carrying the first Fusion samples](docs/research/xhaptics.md#apex-6-pro-waveform-writes)
completed 79–83 ms after synthetic rumble started.
The [xHaptics feature checklist](docs/development/xhaptics.md#xhaptics-feature-checklist)
tracks the remaining work and hardware checks.

The Go renderer converts stereo 48 kHz PCM to limited 1 kHz grip
samples. Across all five grip and three trigger presets, 7,160 stereo frames
matched the xHaptics 5.0.2.12 reference routines within 0.000007 after
limiting. Block lengths and source sequence numbers matched across a gap in
the audio. A separate comparison of 306 synthetic HPSS/Fusion block pairs
and 3,053 routed ticks matched every mixed sample, output amplitude and
channel enable. The renderer can preview either trigger held at a fixed
pressure. The [live preview](docs/development/xhaptics.md#preview-a-live-game)
captures one PipeWire playback stream. The renderer supports Fusion synthesis and
source handover. [Live Fusion playback](docs/development/xhaptics.md#play-live-fusion)
passed the [Apex 6 Pro pulse test](docs/research/xhaptics.md#apex-6-pro-fusion-playback)
with live rumble and silent audio. Ordinary rumble returned after both
normal exit and Ctrl+C.
[Renderer and comparison commands](docs/development/xhaptics.md#render-a-recording)

## Feature status

This table covers Apex 5, legacy Vader 5 and CD2. For GPA6 Vader, see [Vader 5 boundaries](#vader-5-boundaries). The preceding section records
[Apex 6 support and validation](#apex-6-validation).

| Feature | Apex 5 | Vader 5 | CD2 | Notes |
|---|---|---|---|---|
| Device discovery and identity | Hardware-validated | Experimental | Hardware-validated | Legacy configuration supports `k5` and `f5`; `k6` discovery is separate from opt-in grip output. Selection is separate from model/capability permission. |
| UID, nickname, and registry selection | Hardware-validated | Simulated | Hardware-validated except nickname write | Standard selectors accept node, UID/prefix, MAC, or nickname. Dock nickname writing is implemented but not hardware-verified. Not every tool uses the registry selector. |
| Multiple devices in desktop/daemon | Desktop verified with Apex 6 Pro | Simulated | Simulated plus one real dock | Both desktop enumeration orders, reconnect and per-pad lighting passed on an Apex 5 and Apex 6 Pro. Multi-pad daemon routing has mock coverage. [Physical results](docs/research/apex6.md#two-pad-desktop-acceptance) |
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
| Device settings | Hardware-tested with exceptions | Experimental | Hardware-validated | On Apex 5, the effect of report-rate writes and Xbox Home behavior still need measurement. Restart remains untested. [Settings guide](docs/guides/controllers.md#apex-5-device-settings) |
| Per-game daemon | Launch and exit tested with mock hardware | Unsupported for adaptive-trigger routes | Not applicable | Individual [Apex 5 routes](#adaptive-trigger-routes) have game results. An end-to-end Proton test with Steam left running is [still open](#roadmap). |
| Virtual DualSense over uhid | Game-validated | Unsupported | Not applicable | No haptic-audio endpoint. |
| Virtual DualSense over USB/IP | Game-validated | Unsupported | Not applicable | Supports haptic audio through `vhci-hcd`. |
| Sleep/reconnect during DualSense mode | Game-validated | Not applicable | Not applicable | On Apex 5, the virtual pad and game audio stream survive physical-pad sleep and reconnect. |
| Desktop application | Hardware-validated on Apex/CD2 | Experimental | Hardware-validated | Device-specific pages are capability-filtered. |
| System setup | Hardware-validated for Apex/CD2 | Partial | Hardware-validated | The rules include the Vader receiver’s vendor interface. Access still needs hardware verification. |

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
Both Apex 6 models default to independent trigger presets and offer
shared Fusion as a session option. [Pro firmware 9.0.8.6 tests](docs/research/apex6.md#trigger-routing-on-pro-firmware-9086)
verified separate presets and analog recovery from raw vendor input.
On Pro firmware `9.0.6.8`, hardware checks covered in-game trigger
waveforms, stereo grip audio, all three gyro axes and in-game gyro. Forza Horizon 6 verified HID grip rumble through Steam Input. Physical
playback on the base model remains unverified. [Game results by model](docs/development/game-detection.md#dualsense-mode) · [Apex 6 hardware findings](docs/development/apex6.md#implemented-usb-dualsense-integration)

## Known limitations

| Area | Limitation | Current behavior or mitigation |
|---|---|---|
| Fresh clone | Game data is not tracked | Run `tools/fetch-configs` before the daemon, auto policy, Steam wrapper, Forza route, or a populated Games page. |
| Device selector | Some commands choose by node order | `flydigi-haptics` and `flydigi-run` use the first available Apex 5. Both passed a Vader-first mock bus test. With two compatible pads, neither command offers an explicit selector. `flydigi_cmd.py` accepts only a raw path. [Selector guide](docs/guides/setup.md#select-a-device) |
| Vader 5 | Receiver writes need testing | A single-slot restore previously stalled during macro transfer. Retest on hardware before relying on it. |
| Vader DualSense | The relay excludes Vader 5 Pro | Do not publish the Apex `37d7:2501` ignore option as a confirmed Vader value. |
| Vader macros | [7.1.5.4 firmware replay](docs/protocol/profiles.md#vader-5-pro-firmware-replay) confirmed an 83-packet transfer and playback after command 166 | Use **Apply and save**. [Physical testing](docs/guides/controllers.md#vader-5-pro) is pending. |
| Legacy Vader CLI backup | Raw profile backup omits the separate macro store | Use the desktop packed backup for complete v3.2 data. |
| Vader trigger vibration | The 7.2.2.8 editor has firmware replay coverage. Legacy 7.1 has no editor. | Test both triggers independently on hardware. |
| DualSense enumeration | With an Apex 5 and a Pro masked, SDL2 listed two virtual DualSense pads and rumble reached each selected pad. | [Mask a physical pad before launching the game](docs/guides/gaming.md#masking-the-physical-pad-for-games). |
| DualSense startup | Games usually open the controller audio stream once | Start DualSense mode before starting the game. |
| Steam Input | It can present an Xbox controller to the game. | Disable Steam Input for titles using native DualSense feedback. |
| Physical-pad sleep | The Apex 5 leaves the USB bus entirely | Session relays and the daemon re-resolve nodes. Short commands may report no device until a button wakes it. |
| Apex 5 profile edits | Working-memory changes are discarded on sleep, profile change, or power loss | Use `--save` or **Apply and save** to keep an edit. |
| Apex 6 profile edits | An applied mapping survived a slot change and controller/receiver restart on Pro firmware 9.0.6.8 without explicit Save | To undo a trial, reapply the original values or restore a profile package to the original active slot. |
| Apex 5 display | Wired serial uploads take about 25 seconds per frame | Keep animations short and review the time estimate before starting. |
| Apex 6 display | The Screen page and CLI accept up to 150 frames over USB. The 137-frame stock upload took about four minutes on Pro firmware 9.0.6.8. | Use the Screen page or `flydigi-screen` with `--experimental-apex6` and the selected pad's UUID. Leave the pad connected during synchronization. |
| Memory monitor | The monitor needs permission to read the game process. | [Probe on the host](docs/development/game-detection.md#monitor-bring-up) to check access and offsets. |
| Game configs | Monitor pointer chains are build-specific | Run `--probe` after game updates. |
| Flatpak | Host process and relay management are incomplete | No supported Flatpak package exists yet. |
| Multiple virtual DualSense devices | Each emulated pad has its own gamepad and USB audio device. A game controls which audio sinks receive haptics. | Enable each pad before launching the game. |
| Third-party control | Buttons/Macros editing controls are disabled selectively, not as a whole-page invariant | Buttons Reset All and shared profile footer behavior still need alignment if full lockout is required. |

## Current test state

The [test commands](docs/development/testing.md#tests) discover the backend and desktop
scripts under `tests/test_*.py`. They include private D-Bus helper tests,
Qt model and worker tests, window smoke checks and the QtQuickTest runner
for `tests/qml/tst_*.qml`. The Go module in `xhaptics/` has separate tests
and vet checks. These suites run without a controller or installed helper.

See the [GUI guide](gui/README.md#tests) for individual scripts and
[QML static checks](gui/README.md#static-checking). Use `reuse lint` for
license metadata when the REUSE tool is available.

On December 12, 2026, `pyside6-project build` succeeded from a clean source
archive on Fedora 45 with PySide6 6.11.2. The manifest covered all 77 tracked
GUI Python and QML files. The build generated the Apex5 QML module and its
type descriptions.

## Roadmap

For xHaptics, the [feature checklist](docs/development/xhaptics.md#xhaptics-feature-checklist)
tracks remaining hardware tests, PipeWire capture and desktop work. The
[Horizon effect audit](docs/research/horizon-effects.md#coverage-and-reproduction)
records which branches the telemetry replays exercised in the reference engine.

| Priority | Work | Completion criterion |
|---|---|---|
| P0 | Complete CLI v3.2 backup/restore | `flydigi-mapping backup` uses packed profile + macro-store data and remains compatible with legacy raw files |
| P0 | Resolve selector gaps in Apex-specific probes | Each probe accepts an explicit selection or documents its device checks. |
| P1 | Extend experimental Apex 6 support | Complete the remaining configuration codecs and validate the ordinary Apex 6 on hardware. |
| P1 | Validate Vader 5 on hardware | Identity, permissions, profile/settings I/O, macros, factory restore, lighting, motion, rumble, and reconnect paths have recorded results |
| P1 | Generalize and validate Vader DualSense mode | Real evdev discovery, model-specific ignore ID, udev access, input, gyro, rumble, and haptic audio pass end to end |
| P1 | Validate the GPA6 trigger controls and add a legacy Vader trigger-motor editor | Editor matches the stored block and has hardware verification, including live-rumble interaction |
| P1 | Make third-party-control lockout internally consistent | Buttons/Macros actions and shared footer follow the documented policy and QML tests cover it |
| P2 | Add Apex 5 and Vader 5 custom stick-curve editing | UI exposes the two interior points and compiles the measured nine-point bank |
| P2 | Add legacy stick diagnostics and grip-vibration test | Circularity, center offset, and vibration checks are available without bench probes |
| P2 | Cache profile titles safely | Cache is keyed by device UID, slot, and version tag without changing the active profile |
| P2 | Implement and validate cooperative command 28 lock | Write path is measured and failure/recovery behavior is documented |
| P2 | Validate controller restart command 29 | Hardware result is recorded before the desktop app exposes it |
| P2 | Verify Apex 5 Auto detection in a Proton session | Confirm preset application on game launch and cleanup on exit while Steam stays open. [Detection rules and automated coverage](docs/development/game-detection.md#process-detection) |

## Safety invariants

These constraints should remain true through future changes:

- A configuration write is preceded by identity/capability validation unless
  the tool is explicitly documented as an ungated bench tool.
- Command 175 is always described as an all-profile reset.
- Both Apex generations check for a wired connection before entering the screen
  bootloader. Apex 5 still accepts `--i-know` for script compatibility and
  enforces the cable check. The Apex 6 serial route rejects the option.
- An existing screen bootloader requires [explicit CLI recovery](docs/guides/screen.md#safety-requirements).
  Confirm the tty because the shared USB IDs cannot identify a controller.
- Firmware update for controller program chips is not implemented.
- A profile save commits the currently running slot; the UI refuses to imply
  that another slot can be saved in place.
- Stored trigger effects are engaged only after the profile write/apply
  sequence finishes.
- A lost physical controller does not detach the virtual DualSense or leave
  buttons held.
- Proprietary Flydigi code, assets, configs, and mod archives remain untracked.

## Detailed documentation

The [documentation index](docs/README.md) links the protocol,
editor guides, hardware results and research notes.

Licensing and third-party notices are summarized in
[README.md](README.md#licensing), [LICENSE](LICENSE), and [NOTICE](NOTICE).
