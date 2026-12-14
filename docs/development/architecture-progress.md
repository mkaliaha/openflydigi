# Architecture migration progress

This is the implementation record for the [plan](architecture-plan.md).
The [review](architecture-review.md) describes the starting point at
`ae4c5ca`. Keep that evidence separate from the current architecture and
from [physical test results](../../PROGRESS.md).

## Phase gates

Each phase includes independent review and verification against the
integrated tree. See the [unreleased changes](architecture-changes.md) for
compatibility decisions and [current architecture](architecture.md) for
the resulting interfaces.

Each snapshot below has the same Git tree as the end of its original
phase. The log retains the original commit IDs of individual test runs.
Some ran before a phase's last fixes. For example, the CD2 fixture source
`91010a5` is available at the phase 4 snapshot `fcaab6b`.

| Phase | Snapshot | State | Deliverables and verification |
|---|---|---|---|
| 0 | `c90efb4` | Verified | Register omitted cases, check minimum Python and test inventory. Reproduce and fix selection, input validation, job lifetime, storage, session projection, Auto and feedback failures. Run all seven suites. |
| 1 | `9d1bfc7` | Verified | Separate framing, bus and observation from authorization. Verify targets on the claimed handle. Compare legacy, Apex and GPA6 Vader settings across CLI and Qt including lost readback. |
| 2 | `9878b95` | Verified | Importable command handlers, explicit effects and exit status, pure legacy edits and shared reads, reset, Apply, Save and guarded Switch copy. Check subprocess output and failure traces. |
| 3 | `2e801cf` | Verified | Separate GPA6 codecs, issues, planning, execution and package storage. Compare byte-exact proposals, recovery, conflict and rollback paths. |
| 4 | `fcaab6b` | Verified | Plain edit sessions, scoped jobs, Qt coordinators, editor projections and discard behavior. Run pure, Qt, Kirigami and static checks. |
| 5 | `4bd5bf0` | Verified | Verify locked preferences, reviewed packages, raw macro choice, screen handover and dock catalog and updates. |
| 6 | `cde67ec` | Verified | Exercise Auto, relay and renderer ownership, control events, failure and timing contracts. Compare synthetic streams and run Go checks. |
| 7 | `33b9817` | Verified | Consolidate host setup and packaging, smoke-test installed trees, remove retired paths, enforce imports and types, prove all three extension exercises. |

## Verification scope

Use isolated fakes and mock buses with real devices hidden. Exclude controller
writes, host service changes and hardware acceptance from these runs.
Record separately requested device checks below.
In particular, keep base Apex 6 and GPA6 Vader qualification distinct
from physical Pro testing. Never retry a whole mutation after ambiguous
dispatch. Keep the previous file formats readable.

## Implementation log

- Started on `architecture/migration` from the reviewed Vader branch.
  The original plan, review and links are available at `646c585`.

### Phase 0

| Area | Evidence and review |
|---|---|
| Inventory | The AST check found the two omissions on the original tree. Registered both and corrected the key assertions by model. The Python 3.9 import failed at `WriteResult` on the baseline. Core imports and 18 supported help forms passed after the fix. CI now runs the same checks. |
| Targets and arguments | Reproduced same-model replacement and invalid inputs selecting another slot. Model-specific keys, slots, files and syntax are checked before slot selection. Review caught an empty selector, executable backup permissions and passive diagnostics requiring a UID. Added regressions for all three. |
| Desktop | Reproduced setter replay, overlapping dock replies, reset replacing edits and fetch lifetime failures. Review also exposed a failed reload dropping edits and a lighting Save bypassing the reset guard. All now have focused coverage. |
| Storage and helper | Reproduced lost Auto overrides, failed publication and missing Fusion in both D-Bus listings. Implemented the phase 5 preference store and phase 7 status projection here to avoid a second implementation. Guarded atomic replacement during initial load and tested old helpers and fallback. Integrated checks caught a path type regression and excess game row decoding. |
| Runtime | Simulated preference changes, partial binds, failed cleanup on the first side, and feedback worker failure. Reviewed stale discovery during bind and cleanup, and a failed mask restore during shutdown. |
| Structure | Added a test of local and top-level imports with an explicit baseline of deferred cycle edges. The list must shrink as the dependencies are removed. |

The [unreleased changes](architecture-changes.md) describe compatibility
decisions. Detailed hardware evidence stays in the existing protocol pages.

Phase 0 passed through `adca380`. Integrated runs included the 52 backend
scripts, ten model scripts (893 checks in the custom runner), 480 shell
checks, 181 QML passes, generated types and zero-warning qmllint. Repeated
the affected suites and focused cases after review fixes. Audio, voice
including inference, Go vet and staging passed on Fedora 45 archives.
Python 3.9 ran in an offline container. REUSE, actionlint, package version
selection and whitespace checks passed. No physical behavior was inferred.

### Phase 1

- Isolated selector matching, identity facts and eligibility. Discovery
  remains advisory. Tests cover a claimed handle, a reused path, incomplete
  evidence, relay-only rows and preservation of the 2401 restriction.
- Moved framing below the transport, isolated mock selection at the bus
  factory and removed five deferred dependency edges. A pure settings import
  leaves the transport unloaded. Added a mypy job for migrated contracts.
- Compared quick-switch intent, observed results, packets, recovery and mock
  state across CLI and Qt for legacy, Apex 6 and GPA6 Vader. Tested a lost
  verification reply and cancellation before dispatch and during recovery.
- Review identified a second UUID read replacing the pinned Apex identity,
  retirement during a delayed claim and stale restart and slot operations.
  Added reproductions and rechecked the original identity under the claim.
  Updated the QML test to wait for a fresh read from the mock pad.

Integrated checks through `dd63562` passed. The backend ran 53 scripts.
Ten model scripts passed including 901 custom checks. The shell passed
480 checks and QML passed 181. Generated 38 QML types and ran qmllint
with zero warnings. Python 3.9 imports and help, mypy, REUSE, actionlint,
version selection and a temporary Fedora installation all passed.

### Phase 2

- Replaced public launchers with importable CLI adapters. Bound every parser
  leaf to a handler and an effect. The shared command inventory was brought
  forward from phase 7 so tests and packaging use the same list. Compared
  help on the 19 public commands and nested Apex commands. Mapping help now
  calls out browsing and restoration. Subprocess tests hide all real devices.
- Split legacy profile fields, motion, curves, motors, keys and macro storage
  into pure codecs. The same vocabulary now serves GPA6 and legacy readers.
  Injected factory data and separated profile transfers from intent.
- Shared the legacy read, Apply, Save, lighting, reset and Switch copy paths.
  Tested inactive selection, unchanged Save, lost replies, interrupted
  recovery and a third-party edit. Tracked destination and source separately.
- Review found a replacement during the trigger delay, a lost setting
  confirmation on the screen commands and leaked process signal handlers.
  The replay tests failed before the per-side guard. The shell check now
  distinguishes its initial poll from safety checks on the running bank.
- Integration review reproduced a queued lighting Save committing an
  uncertain mapping, a switched bank with identical content, and an
  interrupt just after GPA6 Save reporting success. Guarded the raw bank
  and subsequent jobs and added a separate interruption result.
- Receiver-level tests counted actual simulated hidraw writes. On a missing
  acknowledgement, the unnumbered legacy transport could transmit command
  171 three times. Restricted its retries to known reads and indexed
  transfers. Rechecked each Switch cleanup packet against the expected
  state after simulating a changed UID, bank and external edit.

Phase 2 passed through `224824e`. Integrated runs covered 55 backend
scripts, ten model scripts including 904 custom checks, 481 shell checks
and 181 QML passes. Repeated model and shell suites after the last changes
to raw bank identity and uncertain Save handling. Also passed generated
QML types and lint, Python 3.9, mypy (17 files), REUSE, actionlint, version
selection, staged installation, focused operation checks and whitespace.
Captured a local pre-migration comparison of 72 GPA6 CLI traces on the
existing simulated profiles, including Save timeouts and rejected edits.

### Phase 3

- Separated lossless Apex and Vader codecs, immutable profile snapshots,
  qualified editing rules, package storage, operation planning and claimed
  execution. Replaced the two deferred GPA6 imports. Removed the combined
  modules after moving desktop, CLI, test and maintained replay callers.
- Checked all 72 recorded Apex CLI cases, 39 lighting scenarios and 19
  Vader operations before adding dispatch reads. Compared six lighting
  scenarios across the CLI and desktop. The 395 package fixture round
  trips and the per-step restore failure matrix passed.
- Review reproduced an identity change during recovery publication and
  after a RAM fingerprint, plus rollback of a matching external edit
  after the last guard failed. Moved journal ownership to actual dispatch.
  Check build and UUID before sending staged chunks, commit, abort and
  reversal. Additional device reads affect latency and need hardware
  qualification. The streaming interfaces use separate lifetimes.
- Review also reproduced a second queued A7 after a lost lighting Save.
  The desktop now retains uncertainty by UUID across handle replacement
  and blocks conflicting jobs until a verified active-profile read.
- A synthetic long-press rule exposed a fixed 300 ms assumption in the
  overlapping macro calculation. Both previews and authoring warnings
  now use the selected build. Partial zone repairs compare causes and
  parameters independently of the rendered message.
- A final safety review caught an external trigger or global change that
  matched the planned bytes during a guard timeout. Dispatch callbacks
  now record only attempted mutations. A missing reply retains timeout
  semantics and distinguishes verified rollback from uncertain state.
- The minimum interpreter caught an evaluated union annotation. Deferred
  evaluation restored Python 3.9 command imports. Feedback shutdown also
  reports a previously unseen worker failure after joining the worker.
- The final 72-case Apex replay contained each original packet in order
  and identical effects, output, statuses and final bytes. It added 354
  build reads, 354 UUID reads, 170 format reads and 56 slot checks.
  The 19 Vader operations added a build and UID check at each dispatch.
  Controller timing remains unverified. Phase 7 records the separate
  offline Vader firmware replay.

Phase 3 passed through `cb7b996`. The integrated suite ran 56 backend
scripts, ten model scripts including 904 custom checks, 481 shell checks
and 181 QML passes. Repeated backend and models after the last playback,
edit-document and worker changes. Generated QML types and zero-warning
lint, Python 3.9, mypy (26 files), REUSE, actionlint, version selection,
staged installation, test inventory and whitespace passed.

### Phase 4

- The desktop now owns selection, editing, recording, catalog and relay
  coordination separately. A queued job carries an operation ID and a
  generation, with immediate retirement on disconnect. The driver checks
  cancellation again before dispatch. A rollback already owed by the
  application can finish even after selection changes.
- Introduced session transitions and background profile file operations.
  The first integrated test exposed five tests still using worker signals,
  one navigation assumption about an unloaded page and a Qt teardown
  problem when PySide recreated a child wrapper. The file queue lifetime
  now survives that wrapper. The affected nine firmware tests passed.
- Screen framing, immutable encoder results and the Qt projection have
  separate owners. An unfinished gesture or an incomplete encode cannot
  send old or partial frames. The focused run passed 908 custom checks.
  Dock editing, navigation and GPA6 sessions followed in the integrated
  review below.

Independent review and integration found additional Phase 4 issues.

- A stale handle could accept takeover or trigger binding commands after
  controller replacement. The worker now verifies the selected identity
  and operation support under claim. Screen entry verifies frames, eligibility
  and cancellation before switching modes. USB handover remains in Phase 5.
- The initial queue retirement checks missed retirement during CD2
  serialization and reentrant callbacks between submission and dispatch.
  Check the dock identity before starting the upload and retain the selection
  token across callbacks. After LED start, drain the transfer. Reproduced
  with 487 mock packets and no real device access.
- A failed ordinary reload could leave a subsequent recovery waiting for
  lighting forever. Recovery now asks for both domains. A review of GPA6
  reloads found a related race when the user edits lighting during the read.
  The final integration run includes the additional revision guard.
- Restore confirmation now expires on dismissal and pins the destination.
  The restore owns both profile and lighting save gates through readback.
  The controller import path also passes the actual file URL through the
  dialog. A test with a real temporary backup caught an invalid Qt string
  conversion. A QML startup crash from an inherited notification was
  reproduced and fixed by keeping an internal guard off the QML surface.
- An encoder completing while Qt was shutting down leaked unclaimed
  preview files. Ownership now transfers on delivery. A test covers teardown
  before and after that transfer. Setup and relay stop work also retain
  their threads until exit. A setup authorization prompt can delay shutdown.
- A late review caught reentrant selection between two reports belonging
  to one completion. Check ownership before each notification. Three failing
  paths now pass, including release of an upload guard on retirement.
- A repeat run caught a transient shared status read being mistaken for
  exclusive relay ownership. Reproduced deterministically. Allow two
  bounded retries for a missing owner record while still requiring exclusive
  ownership. The original picker test passed twelve consecutive runs.

Phase 4 passed through `2405ba6`. The last integrated run covered 58
backend scripts, 11 Qt model scripts including 912 custom checks and 172
GUI cases, and 479 shell checks. The final QML run passed 184 cases on
`45507d4` before the two additional reentrancy and locking fixes above.
The earlier reload regression was corrected and the affected analog tests
passed. Generated 40 Qt types and 120 constant properties with zero lint
warnings. Python 3.9 entry points, mypy (34 files), REUSE, actionlint, Git
version selection, install staging, test inventory and whitespace passed.

### Phase 5

- Shared bounded regular-file reads and portable JSON now cover preferences
  and packages. Tests include a FIFO, duplicates, nonfinite numbers, excessive
  nesting, contending processes, failed fsync and interrupted replacement.
  Unknown fields survive independent edits. No startup migration.
- Reviewed Apex and Vader restores reopen the original file and check scope,
  conversion, destination and warnings before writing. Both stale Vader file
  tests wrote the old package before the fix. Legacy raw files require a
  desktop keep or clear decision on separate-store models. CLI raw imports
  preserve the store. Checked both packed lengths, four transfer padding
  bytes and a dismissed review. The file's button assignments remain intact.
- CD2 uses one catalog and shared operations. Matched 15 generated frame
  captures and 20 CLI traces. Review exposed a truncated heartbeat, stale
  readback, disconnect or duplicate UID retaining a queued request, lost
  acknowledgements and illegal switch levels. Reproduced and fixed these
  cases. A passive refresh leaves the lighting draft intact. The first
  CLI comparison used a mock configuration that allowed physical discovery.
  Only the mock dock appeared. All 20 traces matched again with physical
  discovery disabled.
- The panel codec and picture preparation are shared. Negative cases include
  invalid frames before selection, wrong UID or cable, an existing or second
  bootloader, wrong USB root, replaced descriptor, missing ACK and partial
  transfer. An explicit port remains available for recovery. The legacy
  override can no longer bypass cable verification.
- **Separate hardware check requested by the user.** Backed up readable
  settings on a wired Apex 5 (7.0.4.5) and active RAM on an Apex 6 Pro
  (9.0.8.6). Only switched the screen and watched USB events. Never opened
  the serial port or sent any picture. On Apex 5 the chipset paths missed
  the normal timeout. A CPU-connected port through a hub exposed the tty
  in 1.61 seconds. The Pro took 0.82 seconds on one of the same chipset
  ports. Both replaced the wired HID on the original USB path. Earlier HID
  sightings could be a receiver. Removed the provisional different-port
  desktop prompt in favor of exact path matching. See [measurements](../../PROTOCOL.md#8-the-screen).
  The guides and both clients explain when to reconnect after a timeout.

After reconnection the Apex 5 settings and screen flags matched the backup.
The Pro's UUID, active slot, configuration versions and all four active
blocks matched. The comparison does not establish a chipset defect.

Phase 5 passed on `87ae016` with 60 backend scripts, 11 Qt model scripts
(934 custom checks), 483 shell cases and 184 QML cases. The Apex 6 note
follow-up passed 42 screen cases, 52 legacy checks and 935 model checks.
Generated 40 types and 120 constant properties without lint warnings.
Python 3.9 minimum imports and help, mypy (45 files), licensing, actionlint,
version selection and staging passed. Verified help for all three uploads.

### Phase 6

Auto, relay, renderer and Python control work are separate. Before changing
the runtime, the synthetic Go baseline sent 400 packets over 3.2 seconds
with no missed 8 ms deadlines or drops. The deterministic Python workload
peaked at 32 ticks normally and 120 during a 104 ms interruption with 12
missed deadlines, 88 dropped ticks and one resync. A relay burst of 4,096
edges reached 4,097 input events and over 2,100 pending trigger changes.
The same workloads were repeated after extraction, including worker cleanup.

- [Engine registration](../../flydigi/runtime/engines.py) and supervision
  are separate. A test engine leased one output, failed, restarted at
  second 6 and stopped at second 7. A second pad stayed available throughout.
  Covered per-UUID sessions, one-sided binds, cleanup after failure, changed
  routes, stale catalogs and logging failure during shutdown.
- The [playback workload](../../tests/test_playback_workload.py) matched
  the pre-extraction outcomes. Normal playback sent 300 ticks, idled 100
  and missed none. The interruption sent 292 and idled 97. Both queue
  peaks, misses, drops and resync counts matched. All runs stopped cleanly.
  Horizon returned the same seven acknowledgements. With a child closing
  stdout then failing, the due packet played and the five queued packets
  were discarded.
- Go sent 400 packets in both paced runs, with no pending packets, resets,
  drops or deadlines missed. Mean render time went from 180.161 to 182.787
  microseconds, maximum from 417.179 to 400.586 and maximum queue wait from
  14.467 to 15.780. Tests include vet, race detection and voice inference.
- Three [relay trials](../../tests/bench_relay.py) each delivered 240 input
  reports, 960 audio blocks and the same six normal trigger transitions
  (digest `5fe1950da8`). No normal gap exceeded 8 ms. With 4,096 extra
  alternating edges the backlog fell from 2,111–2,436 to 32. Overload
  processing in the callbacks rose from about 2.8 to 4.37–4.71 ms. The
  largest gaps fell from 19.0–19.4 to 8.47–8.81 ms, still **one gap over
  8 ms** per burst. All six workers stopped. These are synthetic results,
  not a guarantee of physical timing.

Review reproduced and fixed additional failures in the integrated tree.
A malformed second trigger can no longer leave the first one bound.
A lost logging destination cannot interrupt Auto or relay cleanup. A slow
DSP call cannot revive an expired level or deliver a GPA6 tick after
disconnect. The pre-launch cancellation test installed signal handlers
absent from the desktop. Stop, target change and shutdown can cancel
playback once QProcess starts. Conflicting capture records cannot
reclassify a failed exit.
A closed Horizon acknowledgment pipe still requires a complete last record.
Apex 6 reads the Auto grant before its preset and treats selector aliases
as one pad. Duplicate grants are rejected without changing the file.

Phase 6 passed through `a115af5`. Verified 64 backend scripts, 11 Qt
model scripts including 935 custom checks, 483 shell cases, 184 QML cases,
40 generated types and 120 constant properties, zero-warning qmllint,
mypy on 58 files, Python 3.9, REUSE, actionlint, version selection, audio,
voice and staging. Reran the backend and affected Qt cases after review.
Physical trigger restoration, relay reconnect feel, live game and audio
behavior still require separate device acceptance.

### Phase 7

This phase covered installation, probes, command dependencies and the
remaining import exceptions. The new build and mapping exercises joined
the engine exercise from Phase 6.

- The local fallback and both D-Bus listings have one public v1 projection.
  Missing flags from older helpers default to false. The private start time
  remains available for stop verification. The simulated lock holder
  produced identical records on an activated bus and a private bus with no
  activation directory.
- Retired `setup.py` and `helper_install.py`. Separated pure readiness and
  templates from environment discovery, service control, probes, source
  changes and runtime generations. Tested private HOME and XDG directories,
  a real helper and activation bus, and a stand-in for the service manager.
  Rejected foreign units before contacting services. A failed upgrade restores
  the registration bytes, previous generation and a previously active
  detector. Inactive and unknown detector states do not cause a start.
- Native staging and AppDir dispatch consume one manifest of 19 Python
  commands plus the renderer. The private host subset consists of the
  service and five tools, derived from the daemon's launches. Package
  recipes retain platform dependency names and voice-library policy.
  Verified the script targets, help and Steam wrapper exit propagation
  from an isolated home, mock settings write and readback, offline frame,
  Vader backup, AppDir aliases, service entry points and renderer discovery.
  The native Fedora 45 tree in an offline container loaded the Qt singleton
  and all 17 installed pages. No host configuration was changed.
- Removed the last three backend cycle exceptions. The AST check covers
  local imports and GUI runtime edges, with annotation-only GUI references
  still checked for layer direction. Only the bus adapter imports the mock
  package. The application, codec and domain layers stay Qt-free.

#### Extension checks

| Test-only change | What the exercise exposed | Result |
|---|---|---|
| [Vader build](../../tests/test_vader5_builds_gui.py) | Some operations still selected the original timing rule. A changed build at final verification could pass if the bytes matched. | One hardware qualification lookup and one independent playback lookup. Both are required. The fixture changes 300 to 450 ms, exercises both interfaces, review, recovery and guarded restore, and rejects neighboring revisions and stale evidence. |
| [Mapping target](../../tests/test_mapping_extension.py) | Positional reuse could move reserved bytes from deleted bindings, zones or steps. Older and retained layouts and implicit saves could bypass a model restriction. | One target declaration supplies fields, loader restrictions, zone support and individual warnings. Checked exact bytes, partial repair, warning identity after translation, confirmed restore and rollback. |
| [Live engine](../../tests/test_auto_sessions.py) | Registration and supervision had been coupled. | One supervisor handles the test engine and both shipped engines. The fake clock proves restart, lease release and independent use of the other pad. |

After these fixes the three test declarations add **zero** shipped builds,
actions or engines and require **zero** edits to unrelated coordinators,
pages, dispatch or supervisor branches. The synthetic fixtures are separate
from the offline 7.2.2.8 Vader replay. The latter exercised 275 global,
124 motor and 12 lighting edits, slot remaps, Save, conflict and restore.

#### Final verification

All seven suites passed on the archived tree at `52e3268`. The run covered
66 backend scripts, 12 Qt model scripts including 935 custom checks, 483
shell checks, 184 QML cases, Go audio and voice tests including inference
and vet, and package staging. The installed Fedora tree also passed the
separate activation, fallback and desktop checks above.

After review, `dfe545f` moved the first progress notification ahead of
the first serial request on both Apex families. The desktop can replace
the reconnect hint as soon as the transfer starts. The Qt update is
asynchronous. Repeated all 66 backend and 12 model scripts, including
43 Apex screen tests, 52 legacy serial checks, 94 screen checks and
936 custom model checks. Verified the three upload help forms.

The dependency check covered 250 Python modules with no runtime cycles
or layer violations. Generated 40 Qt types and 118 constant properties
with zero qmllint warnings. Python 3.9 imports and help, mypy on 68 files,
test registration, REUSE, actionlint, version selection and whitespace
checks passed.

Physical acceptance is limited to the Phase 5 handover checks. The
base Apex 6 and GPA6 Vader paths still rely on simulation or replay.
The Phase 6 overload timing result remains a limit. Package staging and
the container installation leave full RPM, Debian and AppImage testing
on target systems to the release process.
