# Desktop application behavior

Check the model before applying an edit. Apex 5 uses a working copy that
can be saved to flash. An Apex 6 can retain an edit as soon as you apply it.
Vader 5 Pro on 7.1.x.x follows the Apex 5 code path. On 7.2.2.8,
DeviceType 130 uses the [GPA6 editor](../guides/controllers.md#vader-5-pro) with restricted device access.
[Compare GPA6 desktop controls](../guides/controllers.md#apex-6-and-vader-5-pro-in-the-desktop-app)
or check [support by model](../../PROGRESS.md).

## Editing and leaving a page

Finishing an edit before a confirmation includes pending keyboard input.
Cancelling the prompt preserves the draft. A dialog cannot authorize a
different device, destination or revision after the prompt opens.
Switching to the dock leaves the controller session intact. Hiding in the
tray leaves drafts available when the window is shown again.

On a failed refresh, the desktop keeps the draft and explains whether it
needs verification or an explicit reload. A successful write can arrive
after another edit. Its readback advances the baseline and keeps later
changes, including a change back to the value shown before the write.
The dock follows the same rule for lighting. Each dock switch shows the
latest intent while awaiting acknowledgement. A failed switch restores
the last confirmed value without replacing the lighting draft.

## Common GPA6 editor rules

The [shared confirmation](../../gui/qml/components/Gpa6WriteDialog.qml)
captures the controller, slot, editor, action and draft revisions. Recheck
that authority after Qt signals return. Visiting another slot and coming
back invalidates an old confirmation even if the same bytes return.
The [family driver](../../flydigi/drivers/gpa6_pad.py) validates the
submitted scope, verifies the recovery copy through the caller and checks
the complete RAM state at the write boundary. A lighting Apply leaves
XMUL unchanged. Save covers earlier applied changes even when this editor
has no new bytes.

While a draft belongs to another slot, poll status and keep both editors
locked. Returning triggers one full automatic verification. A failed
passive read can be retried on the next poll. Stop retrying when that
verification fails or the bytes conflict. Offer **Check again** or a
deliberate discard and reload. A failed reload retires any consent to
discard. An ordinary poll cannot clear an unconfirmed mutation.

### Profile library

[ProfileCatalog](../../gui/models/profile_catalog.py) supplies one dialog
on Controller and Devices. The selected GPA6 controller determines the
package format. Offline users can select a family for local operations.
Changing format, selecting another controller or retiring a connection
invalidates outstanding file dialogs and approvals. A late listing
updates its original collection only. An entry can be copied to another
compatible controller, so filtering on the original UUID would hide
legitimate backups. The restore review still binds the exact destination.

The shared [file task](../../gui/jobs/library.py) runs without a device
handle. Apex restore reviews use the immutable package from the listing.
The restricted adapter requests a preview on the worker and opens
Controller for confirmation. Each adapter rechecks the reviewed file
and device before writing. A full Vader backup also covers global
settings. Importing it into the library extracts the portable profile.
Full recovery remains a separate **Restore…** action on Controller.

## Vader 5 Pro on GPA6

The [Vader adapter](../../gui/models/vader5.py) supplies the selected
handle to the common editor for each operation. Device settings write immediately.
Lighting and mapping/vibration each have their own Apply action. The worker
submits only the participating changes and merges verified values into
the baseline. Drafts on other pages remain local. An unfinished macro blocks
a profile write. A factory layout can contain several bindings that prevent
XMUL 1.10 activation. Intermediate repairs, including individual macro
updates, must remove at least one activation warning and add none.
Profile Apply and Save remain disabled until validation succeeds.
Lighting continues to use the verified baseline. Lighting drafts retain
each mode’s settings until
Apply, discard or a verified replacement. Switching a trigger off and back
on before applying restores its original parameters. Strength changes use
the confirmed curves as their starting point. Returning the slider to its
original level preserves the separate grip curves and trigger midpoints.
Choosing level 1 on a zero-strength trigger still repairs its curve.

The desktop picker checks drafts and pending legacy saves before switching controllers.
Confirmation is tied to the draft revision and the full destination selector.
If the bus order changes, the picker resolves that selector again. Switching
pads cancels queued Vader requests and ignores late replies.
Quitting from the window or tray resolves pending profile numbers before
checking the draft revision and asking for confirmation. A pending
immediate sleep-time edit is cancelled so the prompt cannot send it.
Hiding the window in the tray keeps the editor alive.

Connected polling checks the active Vader slot and its mapping and global
checksums in one A1 reply. A difference triggers a full read. These checksums
do not cover lighting or motors. Returning to the window, refreshing
the device list or choosing Configure rechecks the selected
controller even when its device node is unchanged. Back up from pad also
compares the snapshot with the reviewed baseline. A clean editor can adopt
new data. If a draft conflicts with the pad, the editor keeps the draft
and blocks writes. A rescan or **Check again** unlocks it only on a full
match. The user can also discard and reload. Replacing the profile cancels open pickers
and slider gestures so they cannot edit the newly loaded slot.

The [writer](../../flydigi/drivers/vader5.py) requires a verified recovery
file and unchanged baseline before mutation. Only an explicit profile
selection can send A2. A full restore replaces global settings and requires
the original controller and slot. The [profile library](../../flydigi/storage/vader5_library.py)
can copy a compatible profile into the selected slot while preserving global
settings. The Devices page also offers read-only diagnostics when backup fails.

After an unconfirmed A2 or A7, the Vader editor hides the active slot and
retains local edits until a successful reload. A failed reload keeps the
drafts. An explicit refusal of A2 leaves the reviewed profile available.

[Macro recording and the vibration test](../../flydigi/vader5_live.py) use
Linux gamepad input and force feedback on the selected USB device. Navigation
and window hiding request a stop. See the [firmware replay](../research/vader5.md#guarded-configuration)
for persistence timing and hardware coverage.

## Apex 6 and Apex 6 Pro

The desktop supports device settings, slot selection and saving, button and
Shift mappings, stick and trigger response and zones, macros, gyro, grip and
trigger feedback, trigger scenes and lighting. The profile library supports
offline import and export, plus guarded restoration to the active slot. The
Screen page uploads pictures and stock files over USB.

On Pro firmware 9.0.8.6 the library confirmation includes playback warnings
for the destination. The worker rechecks the reviewed profile and warnings
before restoring. An explicitly confirmed restore still permits recovery
of a profile with playback warnings.

The [GPA6 settings driver](../../flydigi/drivers/settings.py) reads settings back immediately.
Profile and lighting writes check the UUID, slot and original bytes. Reconnect
retains unsent edits. Both profile buttons require the active slot, a ready pad,
no write in progress and no unfinished macro draft. **Apply** requires changes.
**Save profile** is available even for an unchanged loaded profile.
[GPA6 GUI implementation](../../gui/README.md#apex-6-routing)

Repeated clicks on Reload share an outstanding profile read. The slot,
mapping and lighting come from one accepted snapshot. Replacing the lighting
closes any colour picker for the previous profile. Each lighting effect keeps
its own palette, brightness and speed until Apply or replacement, so visiting
Solid leaves an eight-colour Gradient intact. The swatches wrap at narrow widths.

The [shared sleep control](../../gui/qml/components/SleepTimer.qml) checks
the entire typed number on Return or focus loss. It combines repeated steps
into one write after 600 ms. Changing controllers or opening a discard
prompt cancels the pending write.

The worker reports ambiguous switch, Save and incomplete rollback outcomes
against the original UUID and slot. The affected editor clears the running
marker and blocks both profile and lighting writes. Status polls cannot
verify the contents. Reload reads the current slot without selecting it.
Failed recovery reads retain local drafts. A checksummed A2 error response
allows the user to retry the refused switch.

On GPA6 controllers the desktop uses A1 as a change notification. With a
clean editor, switching on the controller loads the running profile and
lighting automatically. The application reads the active RAM without
sending A2. A draft belongs to its original slot. An external switch
blocks writes until Reload or a full verification of the original profile.
A1 has no checksum for lighting or motors. Same-slot changes to those
blocks can require Reload even when the running marker is current.

An explicit GPA6 slot selection can flush the outgoing slot. Both desktop
editors require confirmation and verify a recovery copy before A2. The Apex
copy contains the outgoing mapping, lighting and motors. The switch also
checks the global settings separately. The worker verifies the selected
slot after A2. A lost acknowledgement blocks writes pending Reload and
never causes a second selection or an automatic switch back.

**Apex 6 Apply may persist without a separate save.** A mapping survived a
slot switch and a controller/receiver restart on Pro firmware 9.0.6.8. To
undo a trial, reapply the original values or restore a profile backup to its
original active slot. **Save profile** sends `0xA7` for the active profile. [Hardware findings](../research/apex6.md#apex-6-pro-hardware-findings-2026-11-07)

## Apex 5 and Vader 5 Pro

This section covers legacy firmware. The [profile footer](../../gui/qml/components/ProfileFooter.qml) offers two actions.

| Action | Commands | Result |
|---|---|---|
| **Apply** | 164/165 for profile changes, 173/174 for v3.2 macro changes, 162 for changed Apex 5 macros | Updates working memory. Apex 5 discards unsaved edits on profile changes, sleep or power loss. Vader 5 Pro can show updated macro bytes before the new triggers work. |
| **Apply and save** | Apply sequence followed by 166 | Commits the active configuration to flash and rebuilds the Vader 5 Pro playback table on [emulated 7.1.5.4](../protocol/profiles.md#vader-5-pro-firmware-replay). `drivers.legacy_profiles.save_config()` waits up to 2 seconds for the acknowledgement. |

Both buttons require a ready pad and no profile write in progress.

- **Apply** requires a dirty model and an active slot on both models.
  Checking the bytes of an inactive profile would switch the controller.
  A Vader 5 Pro write header can also switch profiles.
- **Apply and save** is enabled while the model is dirty or `saveNeeded` is
  set. Applying a change clears `dirty` but leaves `saveNeeded`, so saving must
  remain available. Reloading matching working memory on the same controller
  and slot keeps that option. Switching profiles prompts before losing
  unapplied or memory-only changes.
- A profile can be saved only when the edited slot is also the slot currently
  running on the pad (`canSaveToFlash`).

Command 166 has no slot identifier and commits whichever profile the pad is
running. The controller can change profiles independently through its quick
switch setting. `ProfileModel.write(save=True)` therefore refuses a save when
the edited and active slots differ. Both the [model](../../gui/models/profile.py) and
the view enforce this check.

Command 171 copies the running profile to its matching Switch-bank slot
(4–7). Writes to XInput destinations 0–3 remain unmeasured. Use command
166 to save the active XInput profile.

The desktop and `flydigi-mapping` use the [same writer](../../flydigi/drivers/legacy_family.py).
Save compares the live mapping, macro and lighting bytes with the reviewed
snapshot under the controller claim, including for a save with no changed
packets. A successful Save updates both desktop indicators. A draft on
the other page stays local until explicitly submitted. An onboard
recording can leave the version tag unchanged. A mismatch stops the write
and preserves the desktop draft. The writer verifies the staged bytes before
Save and checks the result after acknowledgement. Readback verifies working
memory. Persistence across a power cycle still needs a hardware test.

A hardware switch can occur while the claim is held. The writer checks the
active bank and slot between transfers and before committing. A switch may
leave a partial edit in memory. The worker does not retry interrupted writes.

Both controllers store lighting per profile. On [emulated Apex 5
7.0.4.5](../protocol/profiles.md#apex-5-firmware-replay), reading another
slot's lighting selects that entire profile and drops memory-only changes.
The desktop polls command 161 for the running marker. Only a deliberate
selection supplies a destination to `read_editor`. Startup and Reload resolve
the current bank under the claim and read the matching mapping and lighting.
The worker checks the exact bank again before retrying selecting transfers.
XInput and Switch banks can share a displayed profile number.

The [Lighting page](../../gui/qml/pages/LightingPage.qml) serializes
submissions, and changes made during a write stay in the draft. The worker
checks the live lighting before writing and verifies the result. Command
166 can also commit the running profile. For lighting saves the worker
preserves the current mapping tag, using the mapping itself in the Vader
Switch bank where command 161 can report the wrong tag.

### Hardware safety

Saving changes flash state. Command 166 is hardware-validated on Apex 5 to
persist a profile across a physical power cycle, including when the target is a
factory slot. Do not use factory slots for destructive write tests unless
overwriting them is intentional.

The per-slot version reported by status is the cache-invalidation key. Before a
flash save, the profile writer generates a fresh value with
`drivers.legacy_profiles.next_data_version()` and passes it to command 166. Reusing the old
value would leave other clients' cached profiles looking current.

## QML model registration

QML binds to the `App` singleton in module `OpenFlydigi 1.0`. Models are registered
with `QmlElement` decorators so `qmllint` can use the generated type information.

See [static checking](../../gui/README.md#static-checking). The
generated module is derived from QObject subclasses exported through
`gui.models.__all__`.

`pageStack.currentItem` is statically a `QQuickItem`. `Main.qml` casts it to
`Kirigami.Page` before accessing `title`.

## Test guidance

Test commands, harness architecture, and QML lifecycle constraints are
maintained in [gui/README.md](../../gui/README.md#tests).

## Empty and hidden states

- Place a `PlaceholderMessage` inside its `ListView` on a
  `Kirigami.ScrollablePage`. A sibling is left in the hidden subtree when
  Kirigami reparents the scrolling area.
- The Buttons page binds its list model only for a loaded legacy profile.
  Otherwise `KeyMapModel` would expose editable placeholder rows for every
  [model key](../../flydigi/codecs/legacy/keys.py), 23 on Apex 5 or 25 on Vader 5 Pro.
  Apex 6 and GPA6 Vader share the XMUL editor.
- `GameFilterModel.total` distinguishes an unavailable game list from a filter
  with no matches.
- An item's own `visible` property does not prove that it is drawable when an
  ancestor is hidden. QML tests use a parent-chain check where this distinction
  matters.
- Failed or sleeping-pad reads must produce an explicit status rather than an
  unexplained empty page.

Hardware-dependent open questions remain in [PROGRESS.md](../../PROGRESS.md).
