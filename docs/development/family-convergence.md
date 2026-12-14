<!--
SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
SPDX-License-Identifier: MIT
-->

# Controller family convergence

Follow-up to the [session migration](gpa6-session.md) from `9994080`.
The previous measurements covered a desktop editing sequence. This pass
also checks the paths outside that sequence. Preserve existing CLI syntax
and package readers, the original claimed identity and hardware gates.
Keep experimental firmware and all acceptance receipts outside Git and CI.

| Phase | Check | Status |
|---|---|---|
| Baseline | Replay both GPA6 write orders and reproduce screen refusals | Verified |
| Screen and legacy | Refused transfers, capability checks, packed backup and restore | Verified including GUI warnings and both legacy images |
| Plans and drivers | Shared ordering, cancellation, revalidation and rollback | Verified on four simulated identities and two pinned images |
| Recovery | Portable and full scopes, existing packages, identity and provenance | Verified |
| Configuration and CLI | Common guarded settings and profile operations, recovery before effects | Verified |
| Desktop and runtime | Common settings ownership, selection, operation and capability policy | Verified |
| Review and integration | Independent reviews, archived PR suites, local images, package checks | Verified |

## Evidence

- A simulated screen chip returned result 1 for every write. Legacy
  reported success after 466 refusals and sent reset. Apex 6 stopped
  at the first refusal. This establishes host handling of a negative
  reply. The main firmware images do not contain this serial bootloader.
- In the Pro 150 9.0.8.6 and Vader 130 7.2.2.8 configuration handlers,
  12 lighting inputs × 3 mapping edits × 2 orders × 2 builds produced
  144 successful runs. Within each pair the complete RAM, A1 and
  emulated storage matched after Save and a round trip through slot 2.
  This covers successful writes. Test interruption and reversal separately.

- The indexed screen tests passed 94 legacy, 52 OTA and 47 GPA6 cases.
  The legacy settings script passed 112 checks including no display command
  on a screenless controller. Its command 3 response remains synthetic.
- Both planners use the same byte-preserving transitions and write lighting
  before mapping. The archived change passed 161 targeted tests and both
  local firmware replays. The order comparison now runs in local acceptance.
  It checks the two changed records explicitly and compares the entire
  resulting store. An unchanged motor record can remain absent on Vader.

- Both GPA6 writers now use the same dispatch and abort checks, including
  inactive slot fingerprints, selection retirement and full-UID checks.
  The 208 focused tests include timing checks for repeated USB requests.
  Replayed both GPA6 handlers with the staged driver.
- Legacy file operations passed all 21 family cases plus mapping, profile,
  macro, reply and GUI checks. Replayed both legacy images including Vader
  recording restoration and Apex 5 playback. A mixed v3.1 Vader profile
  cannot promise recovery of independent recordings.

- Both desktop and CLI submit controller-wide changes through ProfileSettings
  and the full four-block journal. The paired firmware run verified stale
  review refusal, exact pre-write copies and one A0 without A7 on both pads.
  The indexed tests passed 321 backend cases, 30 desktop/queue cases and
  34 identity checks. Isolated type checking passed on 81 source files.
- The storage catalog owns library scope, recovery locations and publication.
  Legacy file readers remain supported. Both command-line tools can edit
  JSON, list portable profiles offline and verify a one-based outgoing slot.
  An older Apex restore spelling remains zero-based for compatibility.
- The backend chooses controller features, handle lifetime, settings access,
  profile write scope and verified rebases. The desktop publishes the results,
  manages drafts and routes pages. QML receives the selected page's editor.
  The focused checks passed 231 cases, 34 identity checks, 943 model checks
  and strict type checking of 83 modules.
- Review exposed a device swap during a settings read, a gap before motor
  startup, invalid UUIDs, a missing four-block precondition on low-level
  writes and a way to skip the settings review. Regressions cover each.
  Firmware replay on both GPA6 images passed with the stronger write gate.
- The CLI shares edit parsing, library commands, outgoing slot checks and
  recovery destinations. Ambiguous slot, recovery and consent options fail
  before device access. Tested 327 backend cases and four settings parity
  cases including recovery paths. Existing package and status schemas remain
  readable.
- GPA6 names the protocol and its editors. Separate concepts such as the
  controller's normal output, platform file dialogs and the existing relay
  status JSON key keep their own meaning. Hardware selection uses driver
  evidence. The wire dialect is internal to the backend.
- Controller settings now require the block tag and bank to agree with the
  transfer, even on a standalone read. The catalog handles both paths and
  entry IDs for automatic backups, preserving portable restore semantics.
  External full files still require an explicit choice of scope.
- The backend inventory resolves actions for each qualified controller.
  A capability change on the same path forces requalification. Library work
  carries the original request through a common reply channel so a late reply
  cannot complete a different selection's operation.
- Both [recording paths](../../flydigi/macros.py) check identity and the
  exact running bank under the claim before, during and after capture.
  A receiver can change peers without changing its input node. Simulated
  peer swaps and bank aliases discarded the capture before it reached
  the draft. A switch away and back between checks can still escape detection.
- The legacy draft now adopts verified metadata and updates dirty state
  before notifying views. A full GPA6 review retires older passive settings
  reads. The [settings policy](../../flydigi/application/settings.py)
  serializes edits that share a reviewed block. Selection and presentation
  no longer depend on a model flag embedded in the returned values.
- The [architecture test](../../tests/test_architecture.py) checks for
  direct claims, wire access and firmware decisions in Qt. Profile and
  settings integration checks covered both families and rejected stale
  completions. A second review covered the remaining recording, library
  and controller lifetime boundaries.

## Integration checks

At `a980c60` the archive passed all 70 backend scripts. The two optional
monitor checks that need untracked game data ran separately with four
local configurations. The 22 desktop model scripts passed 483 unit tests
and 943 model checks. The shell passed 544 checks and two live-control
scenarios on simulated pads. All 184 Qt Quick checks passed.

Go audio, voice and staging passed, including installed command smoke
tests outside the source tree. Python 3.9 runtime checks, mypy on 86
files, QML lint with no warnings, REUSE, actionlint, package version
checks and test inventory also passed.

All seven local firmware stages passed on the code commit and on an
annotated tag in a temporary repository with a different checkout.
Missing and altered images, invalid revisions and CI invocations were
rejected. The pinned builds were Apex 5 7.0.4.5, Apex 6 family 9.0.8.6
with simulated base and Pro boards, and Vader 5 Pro 7.1.5.4 and 7.2.2.8.
Images and receipts stay local. No physical device was used in this pass.

## Repeated GPA6 measurement

At `a980c60`, the [seven-action trace](gpa6-session.md#follow-up-measurement)
on Apex 6 Pro 150 and Vader 5 Pro 130 gave identical line sets on two
runs of each mock. The previous figures are from the session migration.
Each row counts distinct executed Python lines in that scope. Startup,
shutdown, QML, mock implementations and offline-only paths are excluded.

| Scope | Shared | Pro only | Vader only | Prior overlap | Overlap |
|---|---:|---:|---:|---:|---:|
| GUI | 677 | 222 | 31 | 70.0% | 72.8% |
| GUI without Reload | 667 | 128 | 31 | 76.1% | 80.8% |
| GUI and backend | 1,999 | 533 | 345 | 64.1% | 69.5% |

These traces include different hardware identification and telemetry work.
They do not estimate code duplication across the entire repository.

## Remaining distinctions

| Boundary | Reason |
|---|---|
| Profile and macro storage | The legacy builds select a bank on read. GPA6 has independent RAM records and a staging protocol. The observed legacy layouts determine whether macros have their own store. |
| GPA6 mapping, motor and panel capabilities | The qualified build, layout, controls and board features determine which functions can be offered. Matching configuration replies alone cannot qualify an actuator. |
| Connection lifetime | A selected Apex handle can supply background status. The shared receiver requires a fresh, restricted claim for GPA6 Vader. This is a safety constraint until more transport evidence is available. |
| Library directories, restore previews and CLI spellings | Existing files and automation must remain usable. A portable import cannot grant authority to overwrite controller-wide settings. These are compatibility and recovery choices. |

The [firmware replay](testing.md#local-firmware-acceptance) exercises the
configuration handlers and compares covered mock responses with them.
Board identity, USB and radio delivery, storage and timing are simulated.
Physical bootloader behavior, actuator feel and retained flash need
separate hardware checks.
