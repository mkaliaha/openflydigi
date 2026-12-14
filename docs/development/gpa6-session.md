<!--
SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
SPDX-License-Identifier: MIT
-->

# GPA6 desktop session

Follow-up to the [desktop migration](gpa6-desktop.md). At `d6ab4b7`
both pages produced the same immutable edit. Each then converted it to
another request, queued a different task and reconstructed the edit.
Apex also kept a second draft for lighting. Neither difference follows
from the wire format.

| Phase | Verification | State |
|---|---|---|
| Baseline | Replay the same seven actions through the selected desktop controller twice on each mock | Recorded |
| Native jobs | Archived index passed 23 queue and dispatch tests plus 11 write tests | Verified |
| Paired firmware evidence | Local archived replay of four pinned images and both native configuration paths | Verified |
| Session and lighting | 27 paired tests across three endpoints, including mixed drafts, late edits and lost replies | Verified |
| Retire old routes | Migrated direct worker and Qt tests. 434 model tests and 936 checks passed. Fixed and retested two shell and two Qt Quick cases. | Verified |
| Global settings | Both A0 routes use NativeJob with cancellation through dispatch. Verified both sleep controls and 77 typed sources. | Verified |
| Recheck A4 staging | Paired firmware A3 reads preserved a staged write on both builds. 53 archived guard and queue tests passed. | Verified |
| Live global settings | Retain RAM 1 in the live review and keep it out of portable packages. 205 archived tests and paired driver replay with real A0, A2, A4 and A7 handlers. | Verified |
| Native mock comparison | Compared raw replies, active bytes and storage with both native images. Tested 483 mappings on each and 448 additional gyro cases on Vader. | Verified |
| Legacy transfer review | Ran the real UID, bank and data handlers on both legacy images. Qualified packet guards, replacement peers, lost acknowledgements and retry refusal. | Verified |
| Settings review | Reproduced two overlapping foreground requests and stale independent reads. Added paired tests for both orderings and verified serialized edits and failure handling. | Verified |
| Integration | Four local firmware images, 70 backend scripts, 466 model tests plus 936 checks, two live-control tests and 544 shell checks, 184 Qt Quick passes. Go audio, voice, staged launch, typing, Python 3.9, QML lint and packaging checks passed. | Verified |

The baseline counts each reached Python source line once per fixture
after startup, excluding mocks. Pro 150 and GPA6 Vader shared 522 GUI
lines. Another 538 ran only on Pro and 174 only on Vader (42.3% shared).
The sequence followed a controller shortcut, reloaded, switched slot,
edited a button and saved, then edited lighting and saved. Both runs
asserted the slot, dirty state and one A7 per Save. Coverage of this
sequence helps locate divergent behavior. It cannot measure whole-project
duplication or prove firmware behavior.

## Follow-up measurement

At `4030bb5` each controller produced identical results on two runs of
the same seven actions. The figures count distinct executed Python
lines in the union of both traces. Startup, shutdown, mocks and QML are
excluded. Each row has its own denominator.

| Scope | Shared | Pro only | Vader only | Baseline overlap | Current overlap |
|---|---:|---:|---:|---:|---:|
| GUI | 703 | 243 | 58 | 42.3% | 70.0% |
| GUI excluding Reload | 693 | 160 | 58 | 49.3% | 76.1% |
| GUI and backend | 1,801 | 568 | 441 | 52.3% | 64.1% |

The two Saves together rose from 51.3% to 73.8% (503 common GUI lines out of 682). The
largest remaining differences include the cached Apex handle, device
telemetry and slot list, receiver qualification, legacy projections and
recovery formats. These are integration choices and compatibility
constraints. The trace gives no reason to infer a firmware difference
from any of those counts.

## What the images establish

- [Both native images](../../tools/firmware_acceptance/native_profiles.py)
  can persist RAM 1 during a slot change or Save. With the previous Pro
  driver an external Quick Switch change reached storage at Save. A
  stale sleep edit could also overwrite a newer value. The revised
  drivers stop both before dispatch. A change during staged A4 triggers
  Abort. The three portable domains stay unchanged.
- [Direct comparisons](../../tools/firmware_acceptance/parity.py) check
  the two mock controllers against the configuration handlers. The
  [mapping results](../research/vader5.md) justify loader and playback
  rules for particular builds. Motor record acceptance alone cannot
  qualify hardware effects. No hardware permissions were widened.
- The [legacy images](../protocol/profiles.md#legacy-transfer-destinations)
  use the currently active bank for incoming data. A newly connected
  controller can accept a packet even without its header. The checks
  narrow the remaining race between observation and transmission.

Use the [local acceptance run](testing.md#local-firmware-acceptance) to
repeat these experiments. Pro configuration replay seeds RAM and supplies
identity and format responses. The Vader GPA6 replay boots the dispatcher.
The two legacy images run UID handlers against synthetic chip serials.
No run measures USB timing, actual flash durability or actuator behavior.

## Extension constraints

Keep driver qualification, firmware layouts, verified capabilities and
recovery formats at the edge. A selected handle must keep its original
UUID and selection lifetime. The restricted receiver must be requalified
on the claimed path. Neither route may retry an uncertain mutation.
