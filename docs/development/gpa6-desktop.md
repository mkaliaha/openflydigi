# GPA6 desktop migration

The [controller family pass](controller-families.md) put the native
transactions in one driver. At `8d833bb` the desktop still maintained
separate mutable profile editors and operation lifecycles. The same
shortcut, reload, switch, mapping Save and lighting Save trace on Apex 6
Pro and GPA6 Vader exercised 258 common GUI Python lines, 695 Apex-only
and 233 Vader-only. The main sources were the two profile models, the
lighting editor and the queue adapters.

## Contract

Use one native profile model to own XMUL editors, drafts, conflict
decisions and verified results. Route commands through the selected
native controller with the same operation and worker contracts. Isolate
legacy slot selection, staging and raw banks from native editing.
Keep the full UUID, original slot, revision and connection generation
through queueing and completion. A read cannot grant permission to retry
an uncertain write. Keep recovery publication, restricted receiver access,
package scopes, loader constraints and actuator permissions intact.

Review the change using the same operations on SKU 149, 150, 152 and
Vader 130 with firmware 7.2.2.8, plus both legacy fixtures. Record
the number of exclusive lines as well as common paths. The trace uses
the real Qt models with mock controllers. It excludes QML, startup,
shutdown and mock code. Adding common activity alone can raise the ratio.
Use ownership of behavior and the failure cases as the acceptance tests.

## Progress

| Phase | State | Evidence |
|---|---|---|
| Baseline | Verified | Two matching runs on six fixtures. Backup branch `backup/pre-gpa6-desktop-8d833bb`. |
| Profile editor and draft ownership | Verified | 309 tests on the isolated index. One XMUL graph, shared session and merge, firmware-specific mapping repair. |
| Worker and request contracts | Verified | 244 Qt tests, 34 identity and 936 model checks. Review tightened malformed Apex settings lifetime rejection, 19 dispatch and integration tests passed on the revision. |
| Lighting and settings | Verified | 56 lighting and 53 settings tests in isolated commits, 936 model checks on each. Cross-review, delayed replies, stale selection and zero-warning QML lint passed. |
| Coordination and navigation | Verified | 331 Qt cases, 936 model checks on the controller change. Neutral navigation passed 38 model cases and 60 shell assertions. Review added stale selection, dock and same-slot reload coverage. |
| One native page | Verified | Nine shared sections, one picker, one recovery flow, common recording and vibration controls. Separate full-recovery and actuator components. 528 shell assertions and 184 Qt Quick checks. |
| Shared control boundaries | Verified | Independent review found an offline verification failure and live vibration action gates. Added unplug and reconnect tests and held the worker during vibration. 217 model cases plus two live-control scenarios passed. Input and navigation checks added 68 and 123 shell assertions. |
| Worker bindings | Verified | The shared dispatcher checks the exact driver, pad class, UUID and operation. Typed sessions supply concrete settings, recovery and live ports. 165 focused tests, 34 identity checks and 77 typed files. |
| Profile library | Verified | One dialog and one local file task. 44 isolated worker and review tests. The new catalog passed 50 integration cases and 936 model assertions. Independent review replayed stale prompts across five controller changes. |
| Independent review and integration | Verified | All seven suites passed at `270ea83`. The library stays open on Devices during selection changes and retires old actions. Four local firmware images passed acceptance. |

## What a new controller needs

The [native page](../../gui/qml/pages/Gpa6Page.qml) owns the same
nine desktop sections for both adapters. Add an ordinary feature to
[the shared bindings](../../gui/coordinators/gpa6_views.py) and declare
its inputs on the component. Keep the device label and available input
buttons in [the layout](../../gui/models/gpa6_layouts.py). Pick the
actuator editor and optional features at composition. For instance, the
Apex binding supplies a trigger scene editor. A disappearing page keeps
its original owner until destruction. A pending review also binds its
draft, connection generation and exact destination.

[ProfileCatalog](../../gui/models/profile_catalog.py) serves both Devices
and Controller. A collection pairs a controller with a package adapter.
The selected controller determines the format. With no compatible pad
selected, users can choose the format for offline file management.
The existing directories and package decoders remain in place. Restoring
a portable profile preserves the destination globals. Full device recovery
can replace those settings and requires its own explicit review.

[Native jobs](../../gui/jobs/gpa6.py) enter one dispatcher.
[Concrete sessions](../../gui/jobs/gpa6_sessions.py) bind the approved
handle. Apex retains a selected handle, independent settings and lighting
submissions, and a slot cache shared with the legacy desktop. GPA6 Vader
requalifies a restricted receiver on every job and validates a four-block
snapshot that includes global settings. Those adapters still differ in
how they queue and publish results. The native draft, edit policies,
shortcut decisions and write confirmations have one owner each.

## Observed sharing

The comparison repeats the [family trace](controller-families.md) with
two identical line sets on each of six mock fixtures. For the Pro 150
and GPA6 Vader pair, the baseline includes the controller shortcut,
reload, slot switch, button edit and Save, then a lighting edit and Save.
The trace calls Qt models directly and counts distinct executed Python
lines. It excludes QML, mocks, startup and shutdown. Common lines divided
by all lines reached on either device measure overlap for this sample.

| Apex 6 Pro and GPA6 Vader | Shared | Pro only | Vader only | Overlap |
|---|---:|---:|---:|---:|
| GUI at `8d833bb` | 258 | 695 | 233 | 21.8% |
| GUI at `270ea83` | 506 | 552 | 180 | 40.9% |
| GUI and backend at `8d833bb` | 1,328 | 1,060 | 668 | 43.5% |
| GUI and backend at `270ea83` | 1,579 | 902 | 573 | 51.7% |

The GUI trace has 196 fewer exclusive lines. It covers 73 common lines
out of 73 in navigation, 57 of 58 in the native controller, 50 of 51 in
the native profile and 27 of 28 in job dispatch. The largest remaining
exclusive groups are the cached profile adapter (131 lines), restricted
adapter (100), cached editing coordination (72) and lighting adapter (65).
These counts include different work performed by the two handle types.
They do not measure total duplication or the fraction of features shared.

The base 149 and Phantom 152 fixtures each shared all sampled GUI lines
with the Pro 150 and 40.9% with GPA6 Vader. Legacy Apex 5 and legacy Vader
shared 919 out of 922 GUI lines (99.7%). The native and legacy families
retain distinct slot and persistence rules.

## Integration evidence

At `270ea83`, 70 backend scripts, 399 model tests, 936 model assertions,
two live-control scenarios, 544 desktop shell checks and 184 Qt Quick
checks passed. The two monitor checks skipped without local game data
also passed against the local extracts. Audio, voice, staged installation,
Python 3.9 runtime checks, strict typing, workflow lint, REUSE and packaging
version checks passed. QML generation and warning-free lint covered
43 types in the internal `OpenFlydigi` module.

[Local acceptance](testing.md) used the four private images for Apex 5
7.0.4.5, Vader 5 Pro 7.1.5.4 and 7.2.2.8, and Apex 6 9.0.8.6 on simulated
base and Pro boards. No images or acceptance reports are tracked.
The tests used mock devices, offscreen file pickers and firmware emulation.
No physical controller writes, USB reconnects, native desktop file pickers
or physical flash retention were tested in this pass.
