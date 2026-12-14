# OpenFlydigi architecture review

Reviewed **14 December 2026** at `4d28e2c2fc250983ad5e3f8910ffc2dd9b2e90ed`
on `research/13-vader5-gpa6`. The same tree is available at `ae4c5ca` in
the reorganized history. The comparison point was local `main` at
`56a49f9`. All line numbers and filenames refer to the reviewed revision.
Links to retired files now point to the current owners of that behavior.
To inspect the original source, use `git show ae4c5ca:flydigi/gpa6_config.py`
with the original path. See the [migration record](architecture-progress.md)
for changes since the review.

[Implementation plan](architecture-plan.md) · [Current layout](architecture.md) · [Desktop behavior](desktop.md) · [Evidence and reproduction](#evidence-and-reproduction)

## The main finding

**Adding native Vader support spread device-specific decisions across the
backend, CLI, Qt models and QML.** The shared code knows how to send a packet
and already implements several guarded workflows, but there is no
single place to answer what a particular edit means, which profile it targets,
what else it may change, and what the caller can conclude afterward. The CLI,
worker, Qt models and sometimes QML each reconstruct part of the answer.
Changing the firmware rules then requires finding every reconstruction.

The clearest example is **saving lighting on a newer Apex 6 Pro**. A local
lighting edit can result in a whole-slot save, a mapping conversion, or retention
of an older mapping. Following the operation requires these steps.

1. [The command](../../tools/flydigi-apex6) around lines 827–850 or
   [the Qt adapter](../../gui/apex6.py) at 158–176 chooses how to edit RAM 4.
2. [The single-block editor](../../flydigi/codecs/gpa6/blocks.py) at 351–434 detects a
   save on protocol 110, calls back up into the backup module and expands the
   edit into a profile transaction.
3. [The backup writer](../../flydigi/drivers/apex_profiles.py) at 223–291 decides whether
   to retain XMUL 1.9, plans ordered writes and calls back into
   `gpa6_config.write_profile_steps`. Save has different failure semantics
   from the preceding writes.
4. The Qt adapter needs an extra callback to learn the before/after blocks.
   [ProfileModel](../../gui/models/profile.py) at 1394–1427 then performs a
   three-way merge of mappings and motors, decides whether the draft conflicts,
   updates the packed cache and refreshes other editors.

These are real requirements. Their distribution makes a lighting change
depend on the implementation of backup, mapping, recovery and UI caching.
A better design lets the application compute the affected domains and return
the verified result. A desktop edit session can then reconcile it without
knowing which packet caused the change.

### Where to start

| If you are changing… | Read first | First design change |
|---|---|---|
| Device or firmware support | M1–M4 | Separate discovery, capability rules and verified operations. |
| CLI commands or profiles | M3–M6 | Move validation and execution into importable operations shared by both callers. |
| Desktop editors or navigation | M7–M9 | Make one session own the draft, pending requests and recovery. |
| Preferences, Auto, feedback or the host helper | M10–M12 | Make persistence and session transitions explicit. |
| Packaging, testing or maintainability checks | M13–M14 | Verify the actual installed contract and enforce module boundaries. |

The [implementation sequence](architecture-plan.md#migration-sequence) starts
with known regressions, then uses a setting with failed readback as the first
end-to-end replacement.

## Scope and scale

The review follows discovery through configuration, file import/export, live
feedback, game detection, relays, host integration and installation. It includes
the shipped Python commands, PySide6/QML, Python backend and Go boundary,
mocks, tests and CI. The branch is a case study. Several issues predate it.
This is a source and behavior review, with specific simulated reproductions.
It does not certify every protocol handler, firmware image or DSP algorithm.

| Tracked production surface | Files | Physical lines, including comments |
|---|---:|---:|
| `flydigi/` Python, including mocks and factory data | 70 | 25,680 |
| `gui/` Python | 34 | 15,291 |
| `gui/` QML | 50 | 9,802 |
| Public Python scripts listed by `packaging/stage.py` | 19 | 4,909 |
| `xhaptics/` Go excluding `*_test.go` | 34 | 6,481 |

The original 36 branch commits changed 147 files, with 20,053 insertions and 1,873
deletions. Of those, 8,746 insertions are tests. The change includes legacy
Vader work, research, diagnostics and documentation as well as native support.
It would overstate the cost of a new device to attribute every line to it.

- **27 commits touched the GUI**. Changes reached 54 GUI files, 33 of them QML.
  Both `gui/app.py` and `gui/worker.py` changed in 15 commits each.
  `gui/models/vader5.py` changed in 16 and `flydigi/gpa6_profile.py` in 14.
- Each of `tests/test_shell.py` and `tests/test_apex6_gui.py` changed in 19
  commits. There is substantial coverage, but the cost of explaining a
  firmware change often includes driving a desktop shell.
- File lengths help locate concentrated decisions. A long table of measured
  constants and a long procedure that opens hardware have very different
  maintenance costs. The latter is the priority.

## What to preserve

- The backend runs without Qt. The desktop keeps blocking controller traffic
  on a worker. The [mock bus](testing.md#gpa6-mock-firmware), private D-Bus
  tests, offscreen windows and independent protocol fixtures allow real
  front ends to run without hardware.
- [Controller.claim](../../flydigi/device.py) at 359–397 combines a reentrant
  thread lock and advisory file lock. It protects cooperating clients. The
  pad can still change its own state. The live identity, active bank and byte
  checks inside the existing writers remain necessary.
- [Legacy profile writes](../../flydigi/profile_write.py) and the
  [GPA6 journal](../../flydigi/drivers/journal.py) at 261–348 already centralize
  valuable decisions. Preserve exact-byte preconditions, ordered steps, the
  distinction between staging and committing, and refusal to undo someone
  else's change. The [Vader guards](../../flydigi/drivers/vader5.py) at 340–538
  are stricter for documented reasons.
- The [engine registry](../../flydigi/runtime/engines.py), [process supervisor](../../flydigi/runtime/supervisor.py)
  and [per-UUID ownership](../../flydigi/ds5_session.py) are useful small
  interfaces. Keep independent game engines and the Go renderer isolated.
- Keep measured behavior distinct from inferred support. See [hardware
  coverage](../../PROGRESS.md), [Vader replay](../research/vader5.md) and
  [Apex 6 measurements](../research/apex6.md). Sharing a codec does not
  establish that two firmware builds can execute the same command.

## Maintainability findings

Priority **P0** means current behavior can affect the wrong target, lose user
state or leave an operation's outcome uncertain. **P1** identifies recurring
costs that make extending the app risky. The ordering in the
[plan](architecture-plan.md) allows a narrow fix to precede a large extraction.

### M1 · Modules depend on their callers — P1

A static graph of imports inside `flydigi/` has a **22-module strongly
connected component** when function-local imports and the mock bus are
included. Each member can reach every other member by following imports.
There is no multi-module cycle among direct top-level imports alone. The
local imports avoid initialization problems, but the dependencies remain.

Removing the mock modules from the analysis leaves five independent cycles.
They point to specific responsibilities to move.

| Modules in the cycle | Why it exists | Where to break it |
|---|---|---|
| `device ↔ blobs` | [device.py](../../flydigi/device.py) 445–465 builds a legacy separator probe through [blobs.py](../../flydigi/blobs.py) 17, which already depends on the transport | Put pure legacy framing below both. Let the legacy exchange policy choose probes. |
| `registry ↔ charger` | [registry.py](../../flydigi/registry.py) 76–80, 175–192 opens and probes a dock. [charger.py](../../flydigi/charger.py) 264–289 also acts as a device picker. | Keep selection in discovery. Move convenience open/list calls out of the dock protocol. |
| `gpa6_config / gpa6_profile / gpa6_haptics / gpa6_backup` | Profile codecs import envelope helpers from the editor. The editor imports motor records, profile transforms and backup workflows at 272, 372 and 389. The backup writer re-enters the editor. | Separate block codecs, transformations, operation planning, execution and package storage. Move the lighting-save escalation above all writers. |
| `setup / host_client / dsmode` | [host_client.py](../../flydigi/host_client.py) 71–95 chooses a local fallback by importing its own callers. [setup.py](../../flydigi/host/probes.py) 26 also needs the client. | Give the app a host interface. Select D-Bus or local implementations at startup using a small environment probe. |
| `xhaptics_games ↔ xhaptics_presets` | [Preset lookup](../../flydigi/xhaptics_presets.py) 44–60 reaches into the [catalog](../../flydigi/xhaptics_games.py) that uses presets. | Extract shared paths and profile lookup, keep catalog download and bundle extraction independent. |

[Controller.__new__](../../flydigi/device.py) at 285–309 can return an
unrelated mock object. The mock implementations import the same high-level
code being exercised. That explains much of the large component. Preserve the
easy mock-bus entry point, but choose the bus at application construction and
test both implementations against the same handle contract. Keep independent
golden bytes and firmware observations as checks against common assumptions.

### M2 · Device identity, capabilities and authorization are entangled — P0

There are at least four different questions about the selected device.

| Question | Current decision sites |
|---|---|
| What did the transport observe? | [device.py](../../flydigi/device.py) 311–329, [identity.py](../../flydigi/identity.py) 236–279, [vader5.py](../../flydigi/drivers/vader5.py) 13–70 |
| What did discovery verify? | [registry.py](../../flydigi/registry.py) 92–171 combines nullable fields with `supported`, `experimental` and `vader5_gpa6`. A shallow probe may intentionally omit proof. |
| Which operation is allowed for this build and current data? | [identity.py](../../flydigi/identity.py) 120–222, [gpa6_config.py](../../flydigi/codecs/gpa6/blocks.py) 25–42, 161–169, [gpa6_profile.py](../../flydigi/codecs/gpa6/profile.py) 316–318 and the family writers |
| What does the UI offer? | [devices.py](../../gui/models/devices.py) 71–75, 213–215, 477–494, 537–552, 601–628 and [Main.qml](../../gui/qml/Main.qml) 176–204 |

`supported` means legacy eligibility for pads in the registry. The desktop
also considers native Apex supported. Native Vader bypasses the normal pad
target, returns an empty capabilities map and uses a separate editor path.
A shallow observation, a verified negative, and a busy device with an existing
relay can all require different actions.

The model code `f5` spans two dialects. A named 2401 receiver may require
native probing while its original handle stays in legacy mode. The same
advertised mapping protocol 110 can coexist with older stored layouts.
A single model enum, inheritance tree or global `can_write` flag cannot encode
these distinctions. Separate immutable observations, qualified per-operation
support with reasons, and live authorization on the handle.

**Observed with mocks.** [registry.open_device](../../flydigi/registry.py)
452–477 resolves a named selector to a path. [flydigi-mapping](../../tools/flydigi-mapping)
46–71 checks the opened model and 168–175 omits the writer's `expected_uid`.
Returning an earlier lookup for pad A after the path had become pad B opened
B successfully when both had the same model. This reproduces a gap between
lookup and use. No real device was changed. The [verified opener](../../flydigi/registry.py)
near 526 and [native Vader CLI](../../tools/flydigi-vader5) 75–80 show better
patterns. Audit settings, rename, screen and dock paths too.

### M3 · Protocol representation, editing and firmware policy share one API — P1

- [mapping.py](../../flydigi/codecs/legacy/profile.py) spans 2,337 lines. It contains key
  catalogs and numerical transforms, live reads, bank selection, factory
  resets, packet writes, two macro storage models and a 55-method
  `MappingConfig`. Importing it for a stick calculation brings in device,
  lighting, identity and the separately licensed factory module.
- [gpa6_profile.py](../../flydigi/codecs/gpa6/profile.py) spans 1,916 lines. Layout
  parsing and migration at 81–296, simulated playback and warning logic at
  297–940, and mutations of variable-length sections at 1096–1916 change
  for different reasons. Sharing one lossless structural parser is important.
  A split that lets every feature rediscover offsets would increase risk.
- `describe(..., allow_disable, press_limits, vader, count_conflicts)` produces
  both presentation data and facts used to authorize writes. At 790–815 a
  warning string participates in zone issue identity. [MappingRefused](../../flydigi/domain/vader5.py)
  125–152 counts warning strings for partial repairs. [The library worker](../../gui/worker.py)
  815–824 compares newline-joined warning text to what the user reviewed.
  A wording change can affect comparisons. Use structured issue codes, locations,
  relevant values and multiplicity. Keep rendering and translations at the edge.
- There is useful reuse in [gpa6_actions.py](../../flydigi/codecs/gpa6/actions.py)
  and [TargetFields](../../gui/models/gpa6_target.py). Yet the second maps
  labels by dictionary position, looks through `_editor._profile` and knows
  DeviceType 130. The CLI, [button editor](../../gui/models/gpa6_buttons.py)
  192–199 and [Vader change loader](../../flydigi/application/vader5_edit.py) 86–116
  each decide when to check a new action. Zone checks follow the same pattern.
  A new output needs a stable identifier and a single rule for each context,
  including whether the user is inspecting, repairing, authoring or restoring.

### M4 · The transaction contract is implicit — P0

The existing writers have distinct, legitimate preconditions. Their public
arguments do little to explain which combinations are valid.

| Path | Hidden obligation |
|---|---|
| [Legacy](../../flydigi/profile_write.py) 44–107 | Caller supplies code, active slot, optional UID and old/new mutable profiles. The writer patches the proposed tag and macro padding. Reading an inactive slot can itself select it. Command 166 saves the running bank. |
| [Apex RAM edit](../../flydigi/codecs/gpa6/blocks.py) 351–434 | Caller selects transform and migration flags. The operation has its own commit marker and rollback path. A lighting save can widen its scope. |
| [Apex feedback](../../flydigi/codecs/gpa6/feedback.py) 299–341 and [profile restore](../../flydigi/drivers/apex_profiles.py) 186–291 | Both compute ordered transitions. The first tracks mapping and motor steps. The second compares an entire snapshot and optionally calls a recovery publisher. |
| [Native Vader](../../flydigi/domain/vader5.py) 365–538 | A verified full recovery file, four-domain checks, restricted transport, cancellation boundary, deferred save and explicit switch are integral to correctness. |

At [gpa6_config.py](../../flydigi/codecs/gpa6/blocks.py) 261–348, `before_write`
arms a transport guard and controls journal timing. The identically named
argument at `gpa6_backup.py:235` publishes recovery. Steps are positional
`(ram, old, new, selector)` tuples whose last field can denote a global field,
motor side or nothing. A caller has to understand the executor to extend it.

The current reply path also makes the UI predict the result. [ProfileModel.write](../../gui/models/profile.py)
1909–1930 converts the mapping before dispatch. [Backend.write_profile](../../gui/apex6.py)
137–147 invokes a writer that returns the resulting configuration, discards
that return value and signals the input blob. This is a second implementation
of what the worker is expected to do. Return verified state and explicit
uncertainty, including the recovery location on failures. Do not equate an
acknowledgement with durable persistence.

### M5 · The scripts are application implementations — P0

The commands in [the staging manifest](../../packaging/stage.py) do much
more than adapt arguments. [flydigi-apex6.main](../../tools/flydigi-apex6)
141–930 spans 790 lines and contains 145 `if` statements including nested
functions and `elif` branches. It registers commands, infers whether arguments
constitute a write, checks experimental consent, handles offline files, opens
controllers, constructs edit callbacks and owns long-running playback.
The remaining branch at 868 starts a grip session. An omitted handler for a
future command could reach it. The current parser rejects unknown commands.

[flydigi-mapping.run](../../tools/flydigi-mapping) 331–534 demonstrates the
effect of this arrangement.

- `set 2 unknown a` on a mock Apex 5 reported an invalid key **after** changing
  the active slot from 0 to 2. At 416 the read precedes validation of keys,
  macro steps and restore files. The read at 74–86 also re-engages effects.
- `set 2 c a` and `set 2 a m1` each produced a write on the mock. The CLI uses
  the wire ID vocabulary. The desktop presents the narrower model-specific
  source and target sets from [mapping.py](../../flydigi/codecs/legacy/profile.py) 402–436.
  The mock proves a packet was requested, not usable physical playback.
- A simulated missing apply acknowledgement printed a message and returned
  shell success. An unacknowledged save also returned success. See 179–202,
  323–345 and 537–538. Tools and scripts cannot reliably infer what happened.
- The `list` loop uses `mapping.read_config` directly, while `show` uses the
  wrapper that reapplies effects. The library also has `read_config_preserving`
  at 640. Each entry point needs to state the intended slot effect explicitly.

Tests load scripts and replace globals, for example [test_apex6.py](../../tests/test_apex6.py)
433–490 and [test_mapping.py](../../tests/test_mapping.py) 163–164. This ties
tests to filenames and import style. Keep subprocess tests for the actual CLI
contract. Exercise operations directly with a fake bus for most combinations.

### M6 · Similar workflows have different semantics in each front end — P0

| Workflow | Evidence | Consequence |
|---|---|---|
| Copy to Switch | [CLI](../../tools/flydigi-mapping) 389–414 reads the source, potentially selecting it, strips unsupported bindings and leaves normalized working memory in place. [Worker](../../gui/worker.py) 704–741 requires the source to be active, claims the sequence, restores the original on normal return and re-engages effects. | Different running state for a profile that needs stripping. An exception can also interrupt desktop restoration. A shared operation needs explicit postconditions and conditional cleanup. |
| Legacy backup | [CLI](../../tools/flydigi-mapping) 438–442, 520–532 writes raw bytes and preserves a separate live macro store on restore. [Desktop](../../gui/models/profile.py) 2012–2073 exports packed data and constructs an empty store for a raw import. | A single 840-byte file can preserve or clear macros. This [documented difference](../guides/controllers.md#vader-5-pro) needs a visible import decision and backward-compatible decoding. |
| Settings and screen controls | [Screen CLI](../../tools/flydigi-screen) 250–270 reports the requested value after an acknowledgement. [Worker](../../gui/worker.py) 1109–1129 reads actual state. [settings.py](../../flydigi/settings.py) 285–301 already describes verification. | “Accepted” and “now set to this value” have different meanings. Model the available evidence per setting. |
| Screen upload | [CLI](../../tools/flydigi-screen) 306–398, [worker](../../gui/worker.py) 1132–1180 and [legacy helper](../../flydigi/screen_ota.py) 511–526 each orchestrate parts of the handover. [Apex 6](../../flydigi/drivers/screens.py) 39–79 binds the new tty to the selected USB root. | Legacy automatic discovery rejects multiple bootloaders but can accept a sole matching port without relating it to the selected controller. A picture cannot be read back. Preserve explicit recovery and model-specific framing. |
| Dock settings and effects | [CLI](../../tools/flydigi-charger) 36–75 and [DockModel](../../gui/models/dock.py) 50–75 repeat switch names, mode lists, colors and direction rules over [charger.py](../../flydigi/charger.py). | A new mode has several catalogs to update. The desktop's custom picture support is a valid difference in presentation. |

These cases call for one implementation of each workflow with explicit
options where behavior intentionally differs. Sharing another packet helper
would leave the consequential choices in both front ends.

### M7 · The desktop has several owners of one editing session — P0

[App](../../gui/app.py) constructs models, connects worker signals, reconnects
actions as readiness changes, handles selection and discard confirmation,
coordinates recording, updates several caches and owns jobs. [DeviceWorker](../../gui/worker.py)
has 47 methods and directly imports 28 project modules. The problem is the
number of places that must be changed to add a state transition.

| Editor | How it recognizes a reply | Where state is repaired |
|---|---|---|
| Legacy profile | `LegacyProfileWrite` object identity for Apply. Loads/reset completions use slot and bytes. | [profile.py](../../gui/models/profile.py) 1824–1833, 1939–1985 tracks staged working memory separately from dirty bytes. |
| Apex 6 | `(slot, packed blob)` for writes, request identity for current-profile reads, separate code for lighting | [profile.py](../../gui/models/profile.py) 1394–1427, 1510–1535, 1835–1849 and [lighting.py](../../gui/models/lighting.py) 506–534 |
| Native Vader | Request object with action string, copies, four events and many optional fields | [vader5.py](../../gui/models/vader5.py) 30–51, 252–265, 333–435 tracks validation, cancellation, dispatch and recovery. |
| Dock | Selector for reads, selector and switch name for toggles, no target on lighting progress or completion | [dock.py](../../gui/models/dock.py) 460–480, 555–569, 587–620 |

The desktop also uses its serialized backup format as internal cache state.
`ProfileModel._recompute_dirty` at 1643–1647 repacks the current profile on
edits. Backup format, validator and migration changes can therefore affect
change detection. A byte-preserving snapshot with explicit domain comparisons
would decouple the editor from the disk schema. No latency regression was
measured here.

**Reproduced with isolated model and worker calls**

- A legacy factory reset does not occupy `writing`. Edit the title after
  `resetToFactory()` and deliver `profileLoaded` for that slot. The newer
  title is replaced and `dirty` becomes false.
- Begin a dock lighting write on A, switch to B, then deliver progress and
  success from A. B shows A's progress and refreshes again. A switch rollback
  can also reuse A's previous value on B because `_pending_switches` survives
  the change and is keyed only by name. These are UI errors, with no evidence
  of an actual write to B.
- A failed dock open emits `worker.failed` at 438–449. [App](../../gui/app.py)
  265 connects it to [DeviceModel.failed](../../gui/models/device.py) 290–311,
  which marks a previously connected controller disconnected. A message
  addressed to a different device changes the controller's lifecycle.

An edit revision, a connection generation, a physical UID and an operation ID
solve different problems. A single counter or checking for matching bytes is
insufficient when a user returns to the same pad and slot.

### M8 · QML decides device policy and orchestration — P1

[Main.qml](../../gui/qml/Main.qml) 45–94, 163–204, 225–238 and 347–391 uses
section names, device codes, special cases and editor state to select pages.
It initiates a Vader refresh. The former `Vader5Page.qml` (since replaced by
[Gpa6Page.qml](../../gui/qml/pages/Gpa6Page.qml))
17–49 and 289–390 dispatches on the section again. A label or navigation
change can affect the editor chosen and when state is loaded. Closing, quitting
from the tray, selecting another pad and selecting another slot all need to
agree about uncommitted input. Compare [App](../../gui/app.py) 506–549,
[Main.qml](../../gui/qml/Main.qml) 95–155 and [the tray](../../gui/tray.py).

The shared native editors are a good start. Their owners currently conform
by convention. [TargetFields](../../gui/models/gpa6_target.py) 33–95 reaches
through private attributes, and [the analog editor](../../gui/models/gpa6_analog.py)
72–128 makes firmware-sensitive editing decisions. Define a narrow Python
interface for editor inputs and proposals. Preserve composition and the
existing PySide inherited-notify workaround. Keep focus, validation of typed
text, dialog lifetime, gesture cancellation, scrolling, accessibility and
labels in QML. Use stable IDs for behavior.

### M9 · Retry, cancellation, failure and job lifetime are inconsistent — P0

- [DeviceWorker._attempt](../../gui/worker.py) 183–218 retries a callable by
  default. `write_setting` at 1084–1085 wraps both the write and readback.
  With a successful setter and injected readback `OSError` the setter ran
  **twice**. Also inspect the profile read with effects at 596–606, third-party
  control at 767–771, preset at 913–916 and screen control at 1116–1120.
- The [unnumbered legacy exchange](../../flydigi/device.py) 445–465 already
  has a packet-level retry policy. [Apex backup](../../flydigi/drivers/apex_profiles.py)
  171–183 retries unanswered reads. Retrying an entire user action is a
  separate policy. Preserve firmware-required packet behavior while making
  operation replay an explicit choice.
- [FetchThread](../../gui/app.py) 57–70, 410–414, 818–825 can lose the app's
  last reference after a five-second wait without checking its result.
  [The fetch](../../flydigi/games.py) 44–48 uses a 30-second network timeout.
  Its result signal is also emitted before `run` returns. This is a lifetime
  risk. No crash was reproduced. Give each job a clear owner through actual
  completion and test delayed shutdown with a fake fetch.
- [DeviceThread](../../gui/worker.py) 1187–1223 serializes devices and
  long-running tasks. A screen upload can delay unrelated work. Keep the
  serialization that protects a single device. Move independent file, catalog
  and helper work off that queue. Measure delays before introducing more HID
  workers or changing ordering.

### M10 · File storage mixes schema, identity, persistence and UI policy — P0

[Prefs](../../flydigi/prefs.py) 103–127, 213–229 retains a snapshot, rewrites
the entire document through one shared temporary name, and treats malformed
input like missing data. [App](../../gui/app.py) 115 retains a copy used by
[Games](../../gui/models/games.py) and [Devices](../../gui/models/devices.py).
[flydigi-auto](../../tools/flydigi-auto) 90–118 is an independent writer.

**Reproduced.** Open two `Prefs` objects for a new temporary file. Save a
game's Auto override through the first and change the primary pad through
the second. The resulting `games` object is empty. Atomic replacement protects
a reader from a torn publication. It cannot merge a stale writer's snapshot.
A lost explicit opt-out can restore a default-on vibration route.

The other storage issue is ownership. [Apex packages](../../flydigi/drivers/apex_profiles.py)
contain validation, serialization, a directory library, device reads and the
writer. [Vader backups](../../flydigi/domain/vader5.py) combine a different
schema with recovery and guarded transports. [Vader library](../../flydigi/storage/vader5_library.py)
and [change files](../../flydigi/application/vader5_edit.py) reach into private digest and
JSON helpers. Share bounded decoding and publication primitives. Keep the
distinct semantics of diagnostic, portable and same-slot recovery files.

### M11 · Auto and relay lifecycles have no single owner of transitions — P0

[auto_apex5.watch](../../flydigi/auto_apex5.py) 479–660 embeds scanning,
preferences, restart budgets, binding, driver lifetime and cleanup. After
a preference reload, the inactive path checks `auto` and builds a command.
The active path reads the new route without a corresponding transition.

With a fake scanner and driver, disabling Auto during a running vibration
session still reached `refresh_bindings`. Changing a helper route to vibration
entered that path before stopping the old helper. The reverse transition
started no helper. A partial bind with no successful pad set `reset_needed`
without making the game active. When the game vanished cleanup waited for
daemon shutdown. These probes demonstrate control flow, not physical effects.

[clear_triggers](../../flydigi/auto_apex5.py) 448–467 reports success without
checking the return of [effects.clear_all](../../flydigi/effects.py) 269–270.
A simulated false first acknowledgement prevented the second attempt through
short-circuit evaluation, yet the daemon logged a reset. Whether the clear
physically undoes the bind remains [unmeasured](../../tests/test_daemon.py).
Clearing all capable pads, retaining a same-ID catalog session and applying the
primary choice on the next route are [documented policies](game-detection.md).
Changing those policies is a separate product decision.

[The legacy USB/IP command](../../tools/flydigi-ds5-usbip) 197–219, 244–624
owns queues, callbacks, input, feedback, reconnect and termination. A simulated
`DeviceBusy` escaped the feedback thread's `OSError` handler. The main loop
observes server failure but lacks an equivalent worker failure signal. The
output and trigger queues can grow without a stated bound. [UHID](../../tools/flydigi-ds5)
96–273 has another feedback loop. [Apex 6](../../flydigi/ds5_apex6.py)
622–712 and 756–867 demonstrates bounded work and explicit failure reporting.
Reuse lifecycle mechanics while preserving separate timing and replay rules.

### M12 · Process and service contracts depend on prose and hand-copied fields — P1

- [Session publication](../../flydigi/ds5_session.py) 75–81 includes
  `fusion_triggers`. [The host helper](../../tools/openflydigi-host) 77–87
  omits it from both D-Bus listings. [dsmode.state](../../flydigi/dsmode.py)
  405–419 defaults it to false, which [the desktop](../../gui/models/dsmode.py)
  169–171 displays. A synthetic live record with Fusion enabled reproduced
  this discrepancy through both helper methods. The local fallback returns
  the complete record.
- [Desktop playback](../../gui/models/xhaptics.py) 381–389 parses English
  text for readiness. [Go capture](../../xhaptics/cmd/xhaptics-render/live.go)
  91–120 logs “Capturing” before starting the capture process. [Stream listing](../../flydigi/xhaptics_desktop.py)
  89–104 decodes Go-quoted fields using Python literal parsing.
  [Diagnostics](../../flydigi/xhaptics_diagnostics.py) 112–131, 167–202
  interprets log prefixes and can change [the returned exit status](../../flydigi/xhaptics.py)
  289–293. Losing logging can therefore change the outcome.
- The actual data paths have better boundaries. [Fusion](../../flydigi/xhaptics.py)
  consumes framed `XH01` data on a paced queue. [Horizon](../../flydigi/xhaptics_racing.py)
  uses an ordered 25-byte exchange with acknowledgements. Preserve these
  separate timing contracts. Add structured control events outside the
  deadline-sensitive loops.

### M13 · Installation and verification encode architectural assumptions — P1

[setup.py](../../flydigi/host/probes.py) owns environment detection, unit generation,
installation, desktop entries, permissions and readiness probes. Its 131-line
`checks` function is also the aggregation point. Source installation copies a
[helper subset](../../flydigi/host/runtime.py) 18, 63–96. [Native staging](../../packaging/stage.py)
16–67 copies packages recursively but explicitly lists scripts and writes
Python launchers. [AppImage](../../packaging/appimage/bundle.py) selects from
that list. [Relay detection](../../flydigi/dsmode.py) 181–199 also knows about
Python and script names. Moving code into a new top-level package or changing
the executable can work in a checkout while breaking service activation.

The [Qt project](../../pyproject.toml), model exports and [type generator](../../tools/generate-qmltypes)
must stay aligned. [The CI runner](../../ci/run-suite) assigns GUI scripts by
filename. For instance, a new `test_vader5_gui.py` would go to the backend
suite. Large manually enumerated test suites can silently omit cases.
[PR selection](../../ci/pr-suites) correctly handles documentation-only diffs
but has no check on dependency direction, interface compatibility or test
registration.

**Observed gaps.** On the advertised Python 3.9 minimum,
`python -B tools/flydigi-mapping --help` failed during import at
[profile_write.py](../../flydigi/profile_write.py) 21 on `int | None`.
Two top-level tests are absent from their scripts' manual runners. See below.
A passing default suite is useful evidence and still leaves these gaps.

### M14 · Important contracts are implicit in code shape and comments — P1

A useful place to add types is where data crosses a boundary. A scan of
synchronous Python function definitions in the backend, desktop and 19
packaged scripts plus host helper found **no explicit return annotations**
at this revision. Qt property types, dataclass fields and type hints on
individual arguments provide some information, but they do not describe
the operation results. Examples of the resulting maintenance costs include

- [Registry entries](../../flydigi/registry.py) acquire additional keys as
  probing progresses. A caller has to know which probe ran and whether
  `None` is a negative observation or a missing measurement.
- [Library requests](../../gui/models/library.py) 36–71 are dictionaries
  indexed by a string action. [VaderRequest](../../gui/models/vader5.py)
  30–51 improves ownership but permits unrelated combinations of fields.
  [The Apex dispatch](../../gui/worker.py) 134–170 uses `getattr` with
  operation names and routes error replies by positional argument.
- [The worker module comment](../../gui/worker.py) describes reconnect and
  retry as a general strategy, while important methods opt out. The
  [capabilities comment](../../gui/models/devices.py) 601–614 promises a
  one-line addition that is no longer true for native devices. The
  [identity module](../../flydigi/identity.py) describes nickname writing as
  untried near the UID constants and then describes measured round trips.
  Long explanations are valuable when they preserve evidence. Stale
  statements of current behavior actively mislead the next contributor.

Prefer named outcomes, specific request types, stable identifiers and
executable invariants. Preserve provenance and links to measurements. Keep
one authoritative description of each active contract alongside its tests.

## Evidence and reproduction

### Baseline

The working tree was clean before this documentation change. The following
[repository suites](testing.md) passed on the reviewed code.

| Environment | Checks |
|---|---|
| Fedora 45 host, private test directories | `ci/run-suite backend`, `models`, `shell` and `qml`. The backend required local socket access. The shell reported 480 checks and QtQuickTest reported 181 passes. |
| Disposable Fedora 45 containers, archive of the reviewed commit | `ci/run-suite audio`, `voice` and `stage` including Go tests and vet, optional model inference and a temporary installation tree |
| Python 3.9 slim, isolated checkout copy | The separate mapping help smoke test failed as described in M13. This is outside the seven suites. |

The probes below are separate from CI. No hardware writes, game launches,
physical reconnects, release builds or new vendor firmware replays were used
as evidence. A failed test in an omitted function is distinct from a failed
registered suite.

### Three behavioral regressions and two missed test functions

Run from the checkout root with the desktop dependencies installed. This
uses an in-memory `FakePad` and mocked settings I/O. It requires no system
setup or real controller.

~~~bash
python3 -B - <<'PY'
import runpy
from argparse import Namespace
from unittest.mock import patch
from flydigi import mapping
from tests.fake_pad import FakePad
from tests import test_mapping, test_models
from gui.worker import DeviceWorker
from PySide6.QtCore import QCoreApplication

app = QCoreApplication([])
cli = runpy.run_path("tools/flydigi-mapping")
pad = FakePad()
pad.device_code = "k5"
print("before", mapping.read_status(pad)["active"])
try:
    cli["run"](pad, Namespace(cmd="set", cfg=2, key="unknown", target="a"))
except SystemExit as exc:
    print(exc)
print("after", mapping.read_status(pad)["active"])

worker = DeviceWorker()
with patch.object(worker, "_controller", return_value=object()), \
     patch("gui.worker.settings.set_feature") as setter, \
     patch("gui.worker.settings.read_status", side_effect=OSError):
    worker.write_setting("quick_switch", 1)
    print("setter calls", setter.call_count)

profile, _ = test_models.make_profile()
profile.resetToFactory()
profile.title = "AfterReset"
print("pending", profile.writing, profile.title, profile.dirty)
profile.profileLoaded(0, bytes(test_models.blank_blob("Factory")), "Factory")
print("delivered", profile.title, profile.dirty)

test_models.test_revisiting_a_profile_re_reads_it_because_the_read_is_the_switch()
test_mapping.test_the_key_list_is_this_pad_s_and_not_another_s()
print("failed checks", test_models.FAILED, test_mapping.FAILED)
PY
~~~

At `4d28e2c` the invalid command printed an error between slots 0 and 2,
the setter count was 2 and the factory reply changed `AfterReset, dirty` to
`Factory, clean`. [The omitted model case](../../tests/test_models.py) at
87 passed. [The omitted mapping case](../../tests/test_mapping.py) at
1253 failed two checks at 1276–1283. They assume the union of extra keys
across devices contains only Apex 5 keys. Fix those expectations by model
before enabling the case. The manual lists begin at 4618 and 2236 respectively.

### Additional scenarios to keep as regression fixtures

| Scenario and injection | Observation at the reviewed revision |
|---|---|
| Two mock `k5` pads, return A's cached discovery result with B now on the resolved path, call `flydigi-mapping.open_pad` | Same-model B is accepted. Require refusal before any state-changing read. |
| A's `led_sync` initially false, request true, select B with true, complete A, request false on B and refuse it | The desktop restores false from A. Also test two rapid writes to the same switch on one dock. |
| Connect `DeviceWorker.failed` to `DeviceModel.failed`, report a connected pad, raise `OSError` on dock open | Controller connection becomes false. |
| Two `Prefs` snapshots, save Auto disabled through one, save primary pad through the stale one | The explicit game preference disappears. |
| Fake `watch` ticks with one running ID, replace preferences between ticks or let the game vanish after a partial bind | Active route and actual helper diverge, or cleanup waits until shutdown. |
| Patch `effects.normal` to return false during daemon cleanup | Only the first side is attempted and the log says reset. |
| Make `effects.rumble` raise `DeviceBusy` in the legacy USB/IP worker with a fake pad link and server | Worker exception reaches the thread exception hook. |
| Supply a USB session with `fusion_triggers=True` to `openflydigi-host.reply` for each listing, unpack and pass to `dsmode.state` | Both variants lose the true value. |

### How the structural measurements were made

Use `git diff --stat 56a49f9...ae4c5ca` for the same file and line totals.
Per-file commit counts depend on the original 36 commits. To reproduce
those counts with the archived research history, run
`git log --format= --name-only 56a49f9..4d28e2c | sort | uniq -c | sort -nr`.
Count physical lines in tracked sources. The public CLI
inventory comes from `COMMANDS` in `packaging/stage.py`. It excludes the
private host helper, development probes and research scripts.

Parse Python with `ast`. Count methods directly in a class body. Function
span is `end_lineno - lineno + 1`. For module dependencies, resolve
`Import` and `ImportFrom` relative to the containing package, collapse
`__init__` to its package, and use the named submodule if present, otherwise
the defining module. Count each local dependency once. Compare mutual
reachability with all imports, with `flydigi.mock` and its descendants
excluded, and with direct module-body imports only. This does not measure
dynamic loading, signal wiring, implicit package initialization or frequency
of runtime calls.

[Continue to the architecture plan](architecture-plan.md)
