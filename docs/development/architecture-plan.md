# Architecture plan for OpenFlydigi

**Proposed on 14 December 2026** for `research/13-vader5-gpa6` at
`4d28e2c`. The same starting tree is available at `ae4c5ca`.
[The review](architecture-review.md) describes the original behavior. The [implementation record](architecture-progress.md) tracks
verified phases and design changes. See [current architecture](architecture.md),
[desktop behavior](desktop.md) and [unreleased changes](architecture-changes.md)
for the implemented interfaces and compatibility decisions.

[Target structure](#target-structure-and-dependency-rules) ·
[Contracts](#contracts-to-agree-on-first) ·
[Migration sequence](#migration-sequence) ·
[Verification](#verification-and-release-policy) ·
[Extension exercises](#extension-exercises)

## Decision

**Build one Qt-free application layer for the CLI and desktop, with
separate implementations of device-specific operations.** Replace the
current command handlers, desktop orchestration and profile state management
where necessary. Keep the hardware-tested transports, codecs, fixtures and
timing-sensitive loops behind explicit interfaces. Each operation moves all
the way from caller to verified result before the next abstraction is added.

The target is a modular application in the existing processes. Keep Python
as the owner of the current device operations and Go as the owner of audio
rendering. A later CLI in Go can call a versioned, short-lived process
interface if needed. Avoid maintaining a second implementation of device
selection, validation and recovery. No new always-running configuration
service, dynamic plugin loader, dependency-injection framework or global
event bus is required.

### What success looks like

| Change | Expected work after migration | Must remain untouched |
|---|---|---|
| Qualify a new firmware build with the same wire format and editors | Add observations, a qualification rule and conformance fixtures. Run discovery, CLI, GUI and negative tests. | Command dispatch, worker, shell, QML pages and unrelated families |
| Change a playback restriction on a known engine | Change one rule and its issue fixtures. Both interfaces receive the same issue and location. | Binary codec, page navigation and command parsing |
| Add one editable property to an existing domain | Extend that feature's codec if needed, edit rule, explicit CLI syntax and control. Add a round-trip test. | Device selection, unrelated editors and transaction executor |
| Change a menu label or translate a warning | Update presentation and accessibility text. | Routing, repair checks, restore approval and write eligibility |
| Add an Auto engine or replace the audio renderer's logging | Implement the engine or change the log producer, then run its contract tests. | Profile editing, primary-pad selection and machine interpretation of session state |

A genuinely new protocol or interaction can require new code on both sides.
The goal is that **existing workflows remain closed to unrelated changes**.
Test that claim with the extension exercises at the end.

## Target structure and dependency rules

~~~text
 CLI scripts → flydigi/cli        QML → Qt models → desktop coordinators
                   │                                    │
                   │                        queued device/file jobs
                   └──────────────────┬─────────────────┘
                          flydigi/application
                    operations, drafts, outcomes
                          │               │
                   domain rules       small interfaces
                   and codecs         for devices and files
                                          ↑
                               drivers, storage, host adapters

 Auto engines and relays → runtime session management → Linux I/O
                                  │
                             Go renderer
~~~

Arrows in the upper diagram show source dependencies. The interfaces belong
to the code that uses them. Entry points construct concrete implementations.
The bottom line represents runtime communication. Streaming samples stay on
their existing paths. The desktop and commands depend on runtime control
and status interfaces for starting, observing and stopping a session.

| Proposed home | Owns | Dependency limit |
|---|---|---|
| `flydigi/domain/` | Identity values, support decisions, profile snapshots, edit rules, issues and pure state transitions | Standard library and other pure modules. No OS queries, Qt, argparse, device handles or file access. |
| `flydigi/codecs/{legacy,gpa6,cd2}/` | Lossless binary layouts, packet encoding, field access and validation of structure | Pure values and transformations. No connection, registry, user policy or storage. |
| `flydigi/application/` | Concrete operations such as `set_setting`, `apply_profile`, `copy_to_switch`, `preview_restore` and `upload_screen`. Also edit-session transitions and small interfaces they need. | Domain, codecs and explicit dependencies supplied by a caller. No Qt, shell output, sysfs or mock selection. |
| `flydigi/drivers/` | Discovery, verified handles, claims, protocol exchanges, family-specific execution and recovery guards | Transport, codecs and operation contracts. A driver never opens a second target by guess. |
| `flydigi/storage/` | Bounded package decoding, library persistence, preferences and recovery publication | File schema and pure values. It cannot select a pad. |
| `flydigi/runtime/`, `flydigi/host/` | Game matching, process supervision, playback/relay ownership, settings integration, D-Bus, installation and Linux adapters | Use the same identity and device contracts. No imports from a command script or GUI. |
| `flydigi/cli/`, `tools/` | Arguments, confirmation, file or terminal input, result formatting, exit status, composition | Call operations. Keep separate command names and explicit handlers. Research scripts remain separate. |
| `gui/` | Qt object lifetime, scheduling, properties, signals, interaction, presentation, accessibility and navigation | Consume operations, session state and typed projections. No packet construction or device-specific write policy. |

These are ownership boundaries. Introduce modules with their first migrated
behavior. Do not start with a mass move. Keep old import paths as temporary
delegates with a named caller or removal gate. Use standard-library dataclasses,
enums and small `typing.Protocol` interfaces where implementations vary.
Keep Python 3.9 compatibility in runtime code. Add type checking first for the
new contracts and their callers. A whole-repository annotation campaign is
unnecessary.

Preserve [licensing](../../LICENSE) and [REUSE annotations](../../REUSE.toml).
Keep Qt adapters in the GPL GUI. Extract requirements and test cases before
implementing backend rules in the appropriate module. Do not relabel moved
GPL source as MIT. Keep the factory data module under its own license and
inject factory lookup into reset. Keep vendor artifacts out of shipped code.

## Contracts to agree on first

### 1. Resolve a target once and verify it at use

Represent three separate values.

- **Observation** records kind, path, report layout, model, SKU, firmware,
  connection, raw feature flags, UID and available format versions. Keep
  missing, busy, unsupported and malformed observations distinct. Probe only
  as deeply as the request needs.
- **Support decision** answers a specific operation for the observed device.
  Return available, unavailable with reason, or requires verification.
  Distinguish inspect, edit, save, switch, restore, relay, live output, screen
  and stop-existing-session. Static qualification tables should point to
  the fixture or evidence justifying each exception.
- **Resolved target** carries the kind, full observed identity, selected
  driver and current path hint. Preserve legacy and native UID lengths and
  explicit-selector semantics. An explicit recovery tty is a separate target
  type because it cannot report a controller UUID.

Keep the existing selection policies explicit. Legacy commands may have a
first-device default, Apex 6 can reject multiple matches, Auto can pick a
capable pad, and vibration can fan out. Preserve full-UID exact matching,
prefix ambiguity refusal and the independent desktop, Auto and relay choices.
If a command accepts a bare path, bind it to the identity first observed on
that handle before any deferred action. Never silently degrade a previously
verified UID to a path. Refuse identity-dependent mutation if proof is lost.
Expose missing identity for diagnostics.

Open or reuse the intended handle, acquire the appropriate claim and verify
the actual kind, identity, driver and relevant preconditions before effects.
A queued request must carry its target. Recheck after a user prompt or
reconnect. A cached capability or visible button cannot authorize a write.

| Qualified case | What must remain distinct |
|---|---|
| Apex 5 legacy | Profile reads can activate a slot and re-seat triggers. Preserve effect replay, global lighting, active bank, working memory and staged flash save. |
| Vader 5 Pro legacy 7.1.x.x | Same legacy command family with different keys, possible separate macro storage, profile lighting and no adaptive trigger path. |
| Vader 5 Pro GPA6 | Keep the exact current gate for 130, 7.2.2.8, features `0x27`, validated native UUID and `22/110/10`. Handle the shared receiver without changing the original legacy handle's permissions. |
| Apex 6 family | Distinguish 149, 150 and 152, reported grip/trigger/screen flags and connection. Preserve build-specific checks for 9.0.6.8 and 9.0.8.6. Separate advertised protocol from actual XMUL bytes. |
| CD2 | Keep its own identity checks, heartbeat, switch operations and generated lighting. It has no controller profile or controller connection state. |
| Unknown, sleeping, busy or relay-only | Offer only operations justified by current evidence, including stopping an owned session where supported. No guessed write driver. |

### 2. Make edits and write results explicit

Use operation-specific request types. An example public surface, with
illustrative names, is shown below.

~~~python
def propose_edit(snapshot: ProfileSnapshot, change: BindingChange,
                 rules: MappingRules) -> EditProposal: ...

def plan_apply(reviewed: ProfileSnapshot, proposal: EditProposal,
               intent: ApplyIntent) -> ProfilePlan: ...

def execute_apply(target: ResolvedPad, plan: ProfilePlan,
                  devices: PadAccess, recovery: RecoveryStore,
                  cancellation: Cancellation) -> ApplyResult: ...
~~~

`ProfileSnapshot` contains immutable bytes, actual source metadata, bank/slot
and observed versions. Keep the mutable bytearray-based builders local to
an edit. A frozen dataclass containing a mutable config is still shared
mutable state. Keep objects for progress, cancellation and open handles
outside the reviewed value.

`EditProposal` describes the changed domains, proposed bytes, any migration
and a list of structured issues. An issue carries a stable code, location
(layer, control, side, index), relevant parameters and handling for this
operation. Preserve multiplicity and action order where the firmware requires
it. A local repair may reduce existing conflicts while still blocking Apply.
A previously captured profile can have playback warnings and still be valid
for a confirmed recovery. Loading unknown bytes for diagnostics grants no
permission to edit them.

`ProfilePlan` binds the target, reviewed baseline, requested action and exact
candidate. Distinguish what the user edited, what must be verified, what
will be written and what a save may persist. Represent ordered steps with
named types for global fields, RAM replacement and motor changes. A plan for
lighting may include a mapping transition. A save-only plan may have zero
data writes. A slot switch is always a separate operation. Recheck the plan
against the live device under the claim. If re-planning changes a reviewed
effect, return a conflict for fresh review.

Return separate facts about **execution**, **verified state**, **persistence**
and **recovery**. Include target, phase, affected domains, observed bytes
when known, structured issues and any published recovery location. Do not
force all outcomes into a single success boolean.

| Event | Required meaning for both callers |
|---|---|
| Local validation, cancellation or identity refusal before dispatch | No state-changing action was sent. Keep the draft and report the reason. |
| Live state differs from review | Refuse that plan. Keep local work, offer revalidation or deliberate reload. |
| Apply verified, Save absent | Report verified working state, including legacy save-needed or native possible persistence. |
| Save acknowledged | Report the acknowledgement and any verified readback. A power-cycle claim requires separate evidence. |
| Explicitly refused A2 | Retain the reviewed state when the driver can prove the switch was rejected. |
| Commit may have run, A2/A7 ambiguous, or rollback incomplete | Keep recovery information and drafts, block conflicting mutations and require a verified read. Do not replay. |
| Rolled back and verified | Report the failed operation and the verified restored state. Never claim undo of an unknown flash result. |

Keep transport-specific checks near the device. Separate safe read retries,
firmware-defined per-packet rules and user-operation replay. The default for
a complete operation is **one attempt**. Identify the last safe cancellation
point, the first possible mutation, and the recovery path for every mutator.
Staging may already require an abort even before the first active mutation.

### 3. Give the desktop one owner for each editing session

Introduce a plain Python session for the selected controller and a separate
one for the dock. Track independent facts instead of one large enum combining
every possibility.

| Fact | Owner and rule |
|---|---|
| Selection and generation | The desktop coordinator increments a generation on replacement or reconnection, including A → B → A. A new generation can retain a draft deliberately, never an old authority to write. |
| Reviewed baseline and active slot | The edit session owns immutable verified domains. Keep the displayed slot, active hardware bank/slot and offline package source distinct. |
| Working draft and revisions | Track domain edits and unfinished child editors separately. Preserve lighting palettes, inactive mode parameters, macro drafts and legacy save-needed state. |
| Pending operations | A new ID for every submission, including equivalent byte sequences. The request names generation, target, slot where applicable, baseline and submitted revision. Scope progress, errors and completion identically. |
| Recovery | Track normal, verification required, conflict and reload required. A failed poll never downgrades an uncertain mutation to normal. |
| View state | QML owns gestures and incomplete text. Resolve or cancel them before a review decision. Confirm against a revision and destination selector, never a row number. |

Implement pure transitions with explicit inputs such as `Edited`,
`Submitted`, `Completed`, `ExternalChange`, `Disconnected` and `Reloaded`.
Return the updated state and effects for an adapter to schedule. Keep the
first implementation small enough to test without Qt.

1. For a late reply, finish bookkeeping on the original job. Only a matching
   target, generation and operation may update the current session. Preserve
   any outstanding recovery warning for the original target.
2. On matching success, advance the baseline with **verified returned bytes**.
   Replace draft data only where unchanged since submission. Keep subsequent
   edits dirty even if the user reverted to the old value during the write.
3. For an incidental change outside the submitted domains, adopt it only if
   the local domain was clean or already matches. A conflicting local edit
   survives and blocks writing until resolved. Never merge arbitrary offsets
   of two independently changed variable-length XMUL blobs.
4. For reset, switch or restore, block competing destructive actions and
   prevent a completion from silently dropping a newer draft. A failed reload
   keeps the user's work. Status-only polling cannot prove unchanged lighting
   or motors.
5. Keep a single ordered HID queue initially. Independent file, catalog and
   host jobs can have separate owners. Shutdown cancels queued work, drains
   or safely resolves dispatched jobs and retains every thread through
   completion. Closing the window must preserve independently owned relays.

## Migration sequence

Each numbered phase can contain multiple pull requests. The first fixes can
land on the current code. Do not make a correctness fix wait for a package
move. Keep behavioral changes separate from mechanical extraction so a
regression has a small rollback boundary.

| Phase | Deliverable | Prerequisite | Review findings |
|---|---|---|---|
| 0 | Reliable baseline and targeted user-state fixes | None | M2, M5–M7, M9–M14 |
| 1 | Verified device access and a shared settings operation | Baseline | M1, M2, M6, M9, M14 |
| 2 | Shared CLI dispatch and legacy profile operations | 1 | M3–M6, M13 |
| 3 | Pure mapping rules and a single native planning path | 1, baseline fixtures | M1, M3, M4, M6 |
| 4 | Desktop edit sessions, job routing and feature pages | 1, then 2 or 3 for each family | M4, M7–M9, M14 |
| 5 | Storage, screens and CD2 consolidation | 1, session contract from 4 | M1, M6, M7, M10 |
| 6 | Auto, relay and renderer lifecycle contracts | 0, target contract from 1 | M1, M9–M12 |
| 7 | Host packaging, deletion and extension proof | Run checks throughout, finish last | M1, M8, M12–M14 |

### Phase 0 · Make the regressions visible and fix them locally

Start with the following independently reviewable changes. For each, demonstrate
the new test failing on the old behavior and commit the passing test with the
fix. Do not preserve a known defect as a golden result.

1. **Test integrity and minimum runtime.** Fix `WriteResult`'s Python 3.9
   import, run the two missing cases, correct the model-specific key
   expectations and add a check for omitted free functions. Make test suite
   membership explicit and assert exactly one suite per Python test script.
   Keep the custom entry points until equivalent discovery is demonstrated.
   Smoke-test core imports and supported help forms on the minimum interpreter.
2. **Target and argument checks.** Pin the full observed identity in legacy
   mutation paths. Reject invalid slots, syntax, files and model-specific
   keys before a selecting read. Preserve explicit diagnostics. Require a
   test where a valid same-model pad replaces the selected one.
3. **Operation lifetime.** Make worker reconnect opt-in for proven safe
   observations. Give factory resets a pending identity. Correlate dock
   switch and lighting replies, clear old pending state on replacement, scope
   errors to the device and retain fetch threads until finished.
4. **Shared files and status.** Replace stale whole-document preference saves
   with a locked update of the requested fields. Add `fusion_triggers` to
   the helper projection and cover both helper methods plus local fallback.
5. **Runtime containment.** Try both sides during cleanup, report each result,
   track partial binds, and propagate feedback worker failures to the owning
   loop. Prevent a second route starting while the previous driver owns output.

**Exit check.** Convert the [review probes](architecture-review.md#evidence-and-reproduction)
into registered tests with the desired behavior. Review any intentionally
changed CLI result or UI behavior in release notes. The seven standard suites
must still pass.

### Phase 1 · Prove the design with one setting

Use the legacy quick-switch setting first. It crosses the CLI, Qt, identity,
write and verification boundaries and has a reproducible failure after
dispatch. Repeat with the corresponding Apex field and native Vader global
edit to test the limits of reuse.

1. Extract pure selector matching and observation values from `registry` and
   `identity`. Keep the current registry dictionary projection for old readers.
   Add a bus factory for real and mock handles. Move legacy framing below
   `device` and `blobs`. Keep the 2401 probe restriction and report layout
   validation in the transport/driver boundary.
2. Build `resolve_target` and verified open/claim around `open_verified_pad`,
   the restricted Vader reader and dock verification. Do not pass native Vader
   through the legacy allowlist. Add per-operation support reasons and return
   a typed selection for GUI, CLI and Auto.
3. Implement a shared `set_setting` operation with a validated field/value
   and a confirmed result. Legacy uses the supported command and reads actual
   settings. Apex verifies the global block. Native Vader retains its full
   baseline and recovery requirements. A failed verification may schedule a
   safe read. It never schedules a second user write.
4. Route `flydigi-settings`, the corresponding native commands and Qt jobs
   through that operation. Keep GUI labels, coalescing of typed input and
   terminal formatting outside the service. Remove the migrated direct writes.

**Exit check.** Submit equivalent intent through the parser and the Qt adapter
to independent copies of the same fixture. Compare resolved target, operations,
observed result, packet trace and final mock state. A bad value sends zero
mutations. A simulated post-write read failure invokes the setter once.
An old reply cannot clear the pending state of a newer selection.

### Phase 2 · Move commands and legacy workflows out of entry points

- Keep existing `tools/` launchers. Move parser and presenter code into
  importable `flydigi/cli/` modules. Use `main(argv, context) -> int` and
  explicit parser handlers for every subcommand. Split Apex 6 into offline
  library, inspection, profile changes, screen and live playback groups.
  `tone` and `play` must have named handlers. Fail closed if a parser has
  no handler. A command's validated intent determines its permissions,
  including save-only cases. Retain all experimental and confirmation gates.
- Separate common CLI formatting and exception mapping from the domain
  result. Preserve JSON on stdout and diagnostics on stderr for existing
  machine-readable commands. Snapshot argument forms, exit codes, stdout,
  stderr and prompts. Propose explicit nonzero status for requested actions
  left unconfirmed. Identify affected scripts and document that change.
- Split `mapping.py` into pure layout/accessors, key vocabulary, macro
  store, curves and motion edits, plus legacy device operations. Keep a
  single representation for byte ownership and copy semantics. Extract
  reset and Switch copy into named operations with their own preconditions.
  Reuse `profile_write` for verified Apply/Save. Retain all measured bank,
  tag, padding, LED and effects behavior.
- For Switch copy, explicitly decide whether to activate the source before
  copying. Keep existing CLI selection behavior visible. Normalize only the
  running copy, send the destination command once, then restore and verify
  the source only if identity, bank and intermediate bytes still match.
  Never use command 166 for this cleanup. Report source and destination
  uncertainty independently if a transfer fails.
- Give legacy read operations names that make their effects evident. Separate
  passive status, inspection that selects a slot, and browsing that restores
  the prior slot where supported. Recheck selection after interactive input.

**Exit check.** One shared operation per supported legacy action, including
an inactive-slot refusal and a zero-packet Save. Run failure injection before
and after normalizing a Switch copy, on command 171, and during guarded
restoration. Test the CLI as a subprocess with only the mock bus visible.
Retire duplicate sequences in `gui/worker.py` and `tools/flydigi-mapping`.

### Phase 3 · Separate lossless data, edits and native execution

**3a. Extract pure components first.** Move envelopes, checksum calculations,
format descriptors and global/lighting fields out of `gpa6_config`. Move
`MotorConfig` below haptic editing. Split `gpa6_profile` by responsibilities
while keeping one structural parser and one byte-preserving patch mechanism.
Keep actions, macros and gyro codecs independently testable. Extract the
small shared numeric/key primitives currently imported from legacy mapping.

**3b. Centralize firmware rules.** Replace combinations of `vader`,
`allow_disable` and `press_limits` with explicit, qualified rules for the
actual device and intended operation. Keep stored-format compatibility,
conversion, loader acceptance and predicted playback separate. Unify the
decision to validate new button, zone, timing and macro edits. Retain the
difference between editing a draft incrementally and validating a final JSON
batch. Use issue identities for partial repair and confirmation. Emit the
existing JSON fields and human text through compatibility presenters.

**3c. Put planning above the writers.** Move `mapping_for_profile`,
per-family `_plan` and the lighting-save escalation into pure planners.
A plan declares its read set and write sequence. An edit-scoped read can
stay narrow. Widen it when the operation actually requires more evidence.
Keep distinct execution strategies for ordinary Apex RAM edits, ordered
feedback changes, full Apex restores and guarded Vader writes. Introduce
`publish_recovery` and `arm_step_guard` in place of the two unrelated
`before_write` meanings.

**3d. Migrate one end-to-end operation at a time.** Start with native
lighting Apply and Save, then bindings and curves, macros and motion, motor
scenes, full restore and explicit slot selection. For each, compare old and
new proposals and simulated traces before switching both callers. Never
execute two writers against hardware. Keep the existing journal as the
executor until each failure path has a replacement test.

**Exit check.** The lighting case opening the [review](architecture-review.md#the-main-finding)
has one planner. No packed backup is required for internal dirty comparison.
A GUI model never predicts a conversion to synthesize a worker reply. Assert
identical unaffected bytes and correct touched domains with old layouts,
unknown sections, partial repairs and unchanged settings. Prove a lost
commit reply, concurrent remap, failed recovery publication, refused A2,
delayed A2/A7 and failed rollback all have explicit outcomes. Neither the
codec nor transaction executor imports a package library.

### Phase 4 · Replace distributed Qt orchestration

1. Add session transitions behind the current `ProfileModel` and
   `Vader5Model` properties. Migrate legacy writes and loads, then native
   Apex and Vader. Consolidate only transitions with equivalent semantics.
   Keep `saveNeeded`, native persistence warnings and Vader verification
   requirements visible to the user.
2. Reduce `App` to object construction, high-level window coordination and
   property exposure. Extract selection/navigation, editing, background jobs
   and playback coordination. Keep signal connections stable. Make
   availability a state value and check operation eligibility at dispatch.
3. Replace dynamic worker dispatch, mutable request dictionaries and
   positional failure signals with typed job requests and scoped progress
   and completion. A queue owns scheduling and handle lifetime. Feature
   handlers invoke the same operations as the CLI. Keep Qt object access
   on its owning thread.
4. Split `ProfileModel`, `DockModel` and `ScreenModel` by presentation,
   edit state and long-running jobs. Preserve the existing decode cache
   optimization using immutable revisions. Move legacy file reads and
   writes off the GUI thread. Publish failures as scoped outcomes.
5. Replace the second route table in `Vader5Page.qml` and device branches
   in `Main.qml` with stable section IDs and a selected-editor projection.
   Reuse ordinary feature pages and pass required typed editor properties.
   Keep device-specific pages where interactions differ. Define the shared
   mapping editor interface explicitly, removing private parent traversal.
   Keep QML property notifications on the owning QObject.
6. Centralize the discard/continue decision across picker, profile change,
   reload, restore, reset, window close and tray quit. Let views finish
   pending input before requesting a decision. Cancellation of a pending
   immediate setting must never send it while opening a prompt.

**Exit check.** Run the same transition traces without Qt, through Qt models,
then selected cases in Kirigami. Cover A → B → A, identical submissions out
of order, disconnect during staging, successful reply after a later edit,
failed reload with a draft, two domains changing, pad and dock alternation,
late dialog acceptance, hide versus quit, wheel/keyboard edits and stopped
recording. Re-run [type generation and qmllint](../../gui/README.md#static-checking).
Delete the replaced request paths, caches and navigation switches.

### Phase 5 · Finish storage, screen and dock boundaries

- Implement a preference store with a stable sidecar lock, fresh validated
  read under the lock, a field-level update, unique temporary file in the
  destination directory and atomic replacement. Preserve unknown fields.
  Distinguish missing data from unreadable or corrupt files. Publish a new
  in-memory snapshot only on success. Use [the existing lock pattern](../../flydigi/xhaptics_profiles.py)
  and [atomic publication](../../flydigi/games.py) where appropriate.
- Separate bounded decoding, duplicate-key checks, integrity checks and
  no-overwrite publication from family-specific compatibility checks. Keep
  immutable library entries and recovery files distinct. A restore preview
  binds the entry content, reviewed destination, scope, conversion and issues.
  Verify those facts again before the first effect. Keep recovery publication
  inside the authorized operation wherever required.
- Decode raw legacy profiles and both packed macro-store lengths. Preserve
  the CLI's raw output and live-store behavior. For a raw desktop import on
  a separate-store device, propose an explicit **keep current macros** or
  **clear macros** decision before Apply. Preserve full packed restore with
  target-compatible metadata. Document the intentional UI change.
- Consolidate screen preparation and handover. Validate inputs before
  switching modes, verify a wired eligible target, bind normal discovery to
  the physical USB root where available and refuse ambiguous handover.
  Preserve separate frame constraints, tail lengths, confirmation rules and
  explicit recovery by validated port. Never auto-replay an interrupted upload.
- Give CD2 one catalog of switch IDs and effect parameters. Keep image
  preparation, frame generation, transfer and readback separate. Use one
  confirmed value and at most one in-flight write per switch and generation.
  Coalesce subsequent requests or disable the control until completion.
  A status refresh must preserve an unrelated lighting draft.

**Exit check.** Cover interleaved settings writers and interrupted publication,
file compatibility in both directions, a changed package after preview, two
bootloaders, a pre-existing tty on another port, and overlapping dock updates.
Compare generated frame bytes. No file migration or profile conversion on
startup.

### Phase 6 · Give live sessions explicit start, ownership and stop rules

**Auto.** Extract process matching shared by `auto_apex5`, `auto_apex6`,
`xhaptics_desktop` and diagnostics into a neutral module. Keep game discovery
and route policy separate. Feed an engine a snapshot of running games,
preferences and available targets. Compare desired state with an actual
session containing game ID, route, resolved targets, driver, attempted
outputs, confirmed bindings and cleanup obligations.

| Transition | Proposed behavior |
|---|---|
| Active game becomes disabled | Stop the driver and clean up on the next poll. Prevent reassertion or a new bind. |
| Route changes while the game runs | Stop and settle the previous owner, then start the newly selected route if enabled. Surface unresolved cleanup. |
| Primary controller changes | Preserve the documented next-route behavior. Never redirect a running driver implicitly. |
| Same ID remains in an updated catalog | Keep the current session while the match remains eligible. Preserve the last usable catalog on read failure. |
| Only one side bound before failure | Record the attempted effects even without a fully active session. Clean up when the game disappears, the route changes or the engine exits. |

Retain the documented all-capable-pad cleanup policy during extraction.
Tracking attempted targets supplies evidence for a later decision about
narrowing it. Recheck capability and identity for every cleanup. Keep
restarts bounded and preserve independent Apex 6 per-UUID Auto selection.

**Relays.** Extract `serve_pad` from the USB/IP and UHID scripts. Give each
worker a lifecycle with explicit completion, failure and cancellation.
Separate transport callbacks, effect translation, feedback scheduling and
handle ownership. Bound sample queues by age. Coalesce levels and specify
ordering for trigger transitions, stop and release events. A dead worker
must wake its owner. Preserve the differences between legacy reapplication
and native fresh-output rules, physical masking and cleanup on failed start.
Keep the UUID session lock through cleanup and the existing PID/start-time
and pidfd checks when stopping a session.

**Playback.** Add a versioned machine-readable listing and control events
for startup, capture ready, waiting, levels, failure and exit. Extend the
existing structured statistics approach in [meters.go](../../xhaptics/cmd/xhaptics-render/meters.go).
Keep human-readable output and compatibility with older renderer/helper
pairs during rollout. Move game-exit classification out of logging. Test
fragmented reads, stalls, unavailable logging, late stop and child failure.
Never put JSON, filesystem writes or a synchronous helper call in a sample
loop. Preserve Fusion's 8 ms cadence and Horizon's distinct acknowledgement
mode. Record queue depth, missed deadlines and clean termination under the
same synthetic workload before and after the extraction.

**Exit check.** Use fake clocks, recorded input and controlled subprocesses
for route changes, pad sleep/reuse, ownership contention, one-sided failures
and stop during startup. Compare Python and Go golden streams. Run audio
and voice tests and vet. Treat physical output, reconnect feel and engine
restoration as separate hardware acceptance work.

### Phase 7 · Retire compatibility paths and prove extensibility

- Give session status one public projection for local and D-Bus clients.
  Preserve version 1 behavior for existing fields. Handle missing optional
  fields from older helpers explicitly. Keep the existing helper API for
  host integration, without routing normal controller operations through it.
- Split `setup` into environment probes, readiness aggregation, pure file
  generation and explicit installation actions. Preserve package ownership
  checks, generation switching and rollback. Derive installed command names,
  host-runtime subset and dependencies from a single manifest. Retain the
  intentional AppImage and source-install differences.
- Run an installed-tree smoke test outside the checkout with real device
  visibility disabled. Verify launchers, help, offline commands, mock write
  and readback, renderer discovery, Qt registration, service entry points
  and private D-Bus fallback. Exercise source installation in a private home.
- Remove old facades when all shipped, test and maintained research callers
  use the new boundaries. Remove duplicate policies, switch tables and old
  signal routes in the same migration. Update `AGENTS.md`, the architecture
  page, GUI guide, command reference, behavior pages and compatibility notes
  as each replacement becomes current.

**Exit check.** No new layer cycles, no mock imports in real transports,
no UI/CLI firmware decisions, and no duplicated implementation of a migrated
operation. The extension exercises below must pass.

## Verification and release policy

### Required automated evidence

| Layer | Evidence to add or retain |
|---|---|
| Code structure | Check top-level and local imports with an AST test. Initially allow only listed existing violations. Reject new cycles, reverse imports and use of private implementation helpers across migrated boundaries. Reduce the allowance on each extraction. |
| Contracts | Type-check new request, result and editor interfaces. Every registered command has a handler, declared effects and a test. Every test script is assigned a suite. Test parsed requests without opening hardware. |
| Pure behavior | Byte-exact fixture round trips including reserved fields, layout migration, no-op/undo, issue multiplicity, invalid inputs and limits. Keep independent expected data outside production rule tables. |
| Device operations | Record ordered mock exchanges and final state. Fail before and after every irreversible step, during verification, during recovery publication and during rollback. Assert both required and forbidden commands. |
| CLI and Qt parity | Feed equivalent intent to both adapters over independent fake devices. Compare target, intent, issues, resulting domains, save status, recovery and trace. Explicitly list intentional differences such as numbering and offline workflows. |
| Desktop | Pure session transition tests, Qt model tests, focused shell and QML interaction tests, generated QML types and zero-warning lint. Keep end-to-end coverage while moving combinatorial cases out of large shell scripts. |
| Runtime and distribution | Private D-Bus and cross-version status tests, bounded worker failure tests, Go tests and vet, installed-command smoke checks and [repository PR suites](testing.md#pull-request-checks). |

Use existing [device tests](../../tests/test_device.py),
[profile reply tests](../../tests/test_profile_replies.py),
[firmware fixtures](../../tests/test_apex6_firmware.py),
[playback tests](../../tests/test_apex6_playback.py),
[Vader recovery tests](../../tests/test_vader5_backup.py),
[desktop integration](../../tests/test_apex6_gui.py) and
[helper tests](../../tests/test_host_helper.py) as anchors. As test files
split, compare executed case inventories and preserve custom assertions.

### Compatibility decisions

Preserve the public script names, existing flags, consent requirements,
default selector policies, slot numbering, JSON keys, QSettings identities,
XDG locations, supported backup schemas, helper methods and package entry
points. Convert one-based Vader slots once at the edge. Keep zero-based
Apex CLI slots and the legacy raw bank distinct. Do not silently rewrite
existing user files.

The proposed changes to unconfirmed CLI exit status, unsupported model-key
rejection, desktop raw-macro import, active Auto preference changes and safer
screen handover are user-visible. Give each a focused test, guide update and
release note. Preserve explicit recovery options. Keep research tools that
need low-level access separate from normal commands.

### Rollout and rollback

- Move one operation at a time. Compare pure results or replay independent
  fakes. A live user action has one writer. Never fall back to the old writer
  after a timeout, lost acknowledgement or partial operation.
- Keep file formats readable by the previous release throughout the change.
  Revert a code slice independently if its tests fail. A code rollback cannot
  undo a controller change. Follow the family recovery path with the original
  target and verified backup.
- Before claiming hardware equivalence, test the affected operations on
  verified devices with backups, including two-pad isolation, wired versus
  receiver connection, sleep/reconnect and any persistence claim across a
  restart. Keep Vader replay and base Apex 6 simulation clearly labeled
  until independently confirmed. Screen contents are not recoverable by a
  normal profile backup.

### Extension exercises

1. **Another build of an existing device.** In a test-only registry, add a
   synthetic revision with the same format as a qualified device and one
   changed playback rule. Start with unknown firmware and prove the restricted
   operation stays unavailable until qualified. Add the rule and evidence.
   Verify discovery, CLI, GUI, restore preview, write guard and refusal of a
   neighboring revision. The diff should contain no edits to `App`,
   `DeviceWorker`, shell routing, existing pages or command dispatch.
2. **Another mapping feature.** Add a test-only action with a reserved field,
   a model restriction and a playback warning. Exercise decode, lossless
   re-encode, authoring, partial repair, confirmed restore and rollback through
   the same application API. Changes should be confined to that feature,
   its presentation and fixtures. Renaming its warning must leave authorization
   and repair results unchanged.
3. **Another live engine.** Register a fake engine with one process and an
   output lease. Start, fail, restart and stop it under a fake clock. Prove an
   unrelated pad stays usable and the supervisor needs no engine-specific
   conditional.

If an exercise requires modifying a generic coordinator, trace the missing
contract and correct it before calling the migration complete. Track the
number of independent policy implementations, cross-layer import violations
and altered unrelated modules. These are more useful completion criteria
than a target line count.
