# GPA6 desktop editors

The Apex 6 family (149, 150, 152 and 153) and Vader 5 Pro (130 on 7.2.2.8)
share nine editor sections. Follow a change from the
[QML shell](../../gui/README.md#the-qml-shell) through the controls below
to the [GPA6 transaction](gpa6-session.md) that verifies it on the pad.
For user instructions see the [desktop comparison](../guides/controllers.md#apex-6-and-vader-5-pro-in-the-desktop-app).

## Adding a control

1. Register the section in [navigation policy](../../gui/navigation_policy.py).
   Sections marked `editor` use [Gpa6Page](../../gui/qml/pages/Gpa6Page.qml)
   when the selected driver exposes the profile editor.
2. Bind shared components in [gpa6_views.py](../../gui/coordinators/gpa6_views.py).
   Declare their inputs as required properties. A page awaiting destruction
   retains its original controller even after another pad takes its place.
3. Pair each driver with its physical inputs and labels in
   [gpa6_layouts.py](../../gui/models/gpa6_layouts.py). Use the same vibration
   controls for both families. Bind the optional trigger scene editor only
   for Apex. Keep firmware gates in the [backend](controller-families.md).
4. Stage edits in [Gpa6Profile](../../gui/models/gpa6_profile.py). Its
   [ProfileSession](../../flydigi/application/gpa6_draft.py) tracks the
   baseline, draft and revisions. Publish complete changes before sending
   notifications so all views see the same mapping, lighting and motor state.
5. Route reads, writes and recovery through
   [Gpa6Controller](../../gui/coordinators/gpa6.py). Both families bind
   queued work to the selected controller. Changing the selection retires
   queued jobs even when the same UUID returns on a different node. Use
   [Gpa6Live](../../gui/coordinators/gpa6_live.py) for recording and vibration
   tests. Both use the selected handle. Verify the UUID and slot before
   starting vibration and poll the open descriptor for disconnects during
   a hold. Leaving the page or hiding the window requests a stop.

## Mapping controls

| Editor | Scope and constraints |
|---|---|
| [Buttons](../../gui/models/gpa6_buttons.py) | Up to five activators per button, typed outputs and profile-wide press timings. Turbo intervals use 10 ms steps. Leave unknown records intact until explicit reset. |
| [Sticks and Triggers](../../gui/models/gpa6_analog.py) | Response points apply across layers. Zones belong to one side and layer. Draw stored coordinates directly. Unknown curves disable only curve editing. Preserve unsupported zones until explicitly cleared. |
| [Macros](../../gui/models/gpa6_macros.py) | A definition belongs to a layer and ID. Copying produces an unbound definition. Deleting clears references in the same layer. |
| [Gyro](../../gui/models/gpa6_gyro.py) | Global to all layers. Require IMU support and a known record. Preserve absent fields, reserved bytes and additional activation slots. Show mixed activation modes explicitly. |
| [Tilt to stick and Stick to mouse](../../gui/models/gpa6_motion_mapping.py) | Check the device's reported mapping protocol. Protocol 110 permits these edits on a loaded 1.9 profile by preparing an [XMUL 1.10 mapping](../protocol/gpa6.md#xmul-110-on-pro-firmware-9086). |

The button table has no Home or LT/RT sources. Gyro and Tilt also accept
both triggers. C/Z are available on Vader. An imported C/Z activation on
Apex remains visible as unavailable until replaced. Shared controls use the
[editor contracts](../../gui/models/mapping_editor.py) and
[TargetFields](../../gui/models/gpa6_target.py) for typed outputs.

Changing gyro activation mode updates every active slot. Off and the
current target preserve the curve and axes. Switching to a different
enabled target restores defaults, except that the right stick retains
horizontal Roll. Unordered curves disable only curve editing.
[Curve controls](../../gui/qml/components/Gpa6CurveEditor.qml) are shared
with analog inputs. Storage tests cover mouse output, radius and nonlinear
curves. Check [hardware coverage](../../PROGRESS.md) before assuming physical behavior.

### Macros and repairs

Each layer allows ten macros of up to 32 steps. A press and release count
as two steps. Recording stops at 32 steps or 30 seconds. Inspect the final
chord in the unbound draft before choosing **Update macro**. The editor
validates a complete draft so both halves of a pair can change together.
Changing the name or repeat gap of an unsupported body preserves its bytes.

An unfinished macro survives page navigation and blocks profile Apply and
Save. It stays out of lighting submissions. Replacing the profile cancels
the recording and retires the draft after the required discard review.

On Vader, a factory mapping can contain several bindings that prevent
activation. Intermediate repairs, including macro updates, must reduce the
set of activation issues without introducing new ones. Resolve any zone
conversion conflicts too. Profile writes stay blocked while the mapping
needs repair. See [loader behavior](../research/vader5.md#guarded-configuration).

## Feedback and lighting

- [The shared feedback editor](../../gui/models/gpa6_feedback.py) uses the reported grip
  type to select strength tables. Grip controls affect both motors. Trigger
  binding and strength are independent per side. On Apex, returning a
  trigger scene to Normal resets the response and Base zones through the backend.
  Unsupported motor records disable the affected controls. Level 1 can
  restore zero strength while retaining the current mode.
- [Vader vibration](../../flydigi/application/gpa6_draft.py) starts from the confirmed
  motor curves. Returning the slider to its original level preserves distinct
  grip curves and trigger midpoints. A trigger turned off and on before
  Apply retains its parameters. Choosing level 1 repairs a zero-strength
  curve. Physical vibration and recording still need testing.
- [Lighting](../../gui/models/lighting.py) retains each effect's palette,
  brightness and speed until Apply or replacement. Retire colour pickers
  and active gestures when replacing a profile.

## Profile library

[ProfileCatalog](../../gui/models/profile_catalog.py) serves both Controller
and Devices. The selection chooses the package format. With no compatible
controller selected, users can choose the format for offline file management.
List compatible profiles regardless of the originating UUID. Bind restore
approval to the exact destination.

[File tasks](../../gui/jobs/library.py) run without a device handle. A late
listing updates only its original collection. Changing collection, controller
or connection retires file dialogs and approvals. Both editors show a
portable restore preview using the immutable package from the listing.
Importing a full backup into the library extracts its portable profile.

[Full backup and restore](../../gui/qml/components/Gpa6Backups.qml) on
Controller includes global settings. The worker opens the chosen file for
preview against the reviewed snapshot. Both restore paths submit the same
GPA6 job, which rechecks the file, scope and destination under the claim.
Only the original submission can install the verified readback.
