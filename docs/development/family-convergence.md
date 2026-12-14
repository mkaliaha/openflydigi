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
| Review and integration | Independent reviews, archived PR suites, local images, package checks | In progress |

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
- Next verify the GPA6 terminology pass across code, documentation and tests
  and run the complete archive gates and local firmware acceptance.
