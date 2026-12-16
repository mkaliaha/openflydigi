# Desktop profile and save behavior

The controller and its firmware determine what **Apply**, **Save** and
**Reload from pad** can change. Identify the selected pad before editing.
See the [controller guide](../guides/controllers.md) for user workflows
and [hardware support](../../PROGRESS.md#hardware-support) for evidence.

| Controller | Editor | Persistence |
|---|---|---|
| Apex 5 | [Legacy](#apex-5-and-vader-5-pro) | Apply changes working memory. Save commits the active profile to flash. |
| Vader 5 Pro on 7.1.x.x | [Legacy](#apex-5-and-vader-5-pro) | Macro readback can change before playback does. Save rebuilds playback on emulated 7.1.5.4. |
| Apex 6 family | [GPA6](#common-gpa6-editor-rules) | Applied mappings can persist across a switch or power cycle without Save. |
| Vader 5 Pro on 7.2.2.8, DeviceType 130 | [GPA6](#common-gpa6-editor-rules) | Switching can save the outgoing state in emulation. Physical writes remain unverified. |

## Editing and leaving a page

- Finish pending profile input before asking for confirmation. Both Device
  pages keep the [sleep time](../../gui/qml/components/SleepTimer.qml) local
  until Apply or Enter. Focus loss and navigation never send it.
- Bind approval to the controller, destination and draft revision. If
  discovery reorders the list, resolve the saved selector again. A new
  selection retires queued work and invalidates late replies.
- Hiding the window in the tray preserves edits. Explicit quit from either
  the tray or window checks for pending changes. Wait for dispatched writes
  to finish verification or rollback.
- On successful readback, advance the baseline while keeping edits made
  after submission, including a change back to the original value.
  Replace a draft only after the requested reload succeeds.
- Visiting the dock keeps the controller session alive. Dock reads, switch
  requests and lighting uploads have independent lifetimes. A failed
  switch restores its last confirmed value and preserves lighting edits.
  A delayed dock reply cannot update another dock or disconnect a pad.

## Common GPA6 editor rules

The [GPA6 editors](gpa6-desktop.md) share one [transaction model](gpa6-session.md).
The live review includes global settings, lighting, mapping and motor data.
Device writes one global field and checks RAM 1 independently of the active
profile. A draft held on a different profile stays there. The settings
result updates only the shared bytes in the editor's review.
**Save profile** and **Save lighting** each submit only their own changes.
The controller can persist those changes automatically. **Force write**
also requests immediate storage of pending changes on the active slot.
Both editors verify changes with controller checksums and skip automatic
backups for normal and forced saves.

Both editors require a ready controller on the reviewed slot. Save normally
requires changes in that editor. With **Force write** checked, either editor
can also flush changes sent by an earlier save or restore. Reloading the
same verified bytes preserves that option. A successful forced write clears
it for both editors.
An unfinished macro or mapping repair blocks profile submissions. Lighting
can still use the verified baseline.

### Switching and recovery

A1 reports the active slot and mapping and global checksums. Same-slot
lighting or motor changes can leave those values unchanged. Use Reload to
inspect all blocks. A status poll sends A1 on the [verified connection](controller-families.md#receiver-pairing-and-connection-lifetime).
Reconnect and Reload read the running profile without selecting another slot.

| Observation | Desktop response |
|---|---|
| The controller switched slots with a clean editor | Read the new active profile and lighting together. |
| The controller switched away from a draft | Keep it on its original slot and block profile and lighting writes. Device settings remain available. On return, verify the full baseline before unlocking. |
| A passive read failed or a draft conflicts with live bytes | Preserve edits. Use **Check again** to verify the original state or explicitly discard and reload. A failed reload retires the discard approval. |
| The controller explicitly refused A2 | Keep the reviewed profile available. The user can retry selection. |
| An edit, slot selection, Save or rollback is uncertain | Block writes until an explicit Reload succeeds. Do not retry the operation or automatically switch back. |

Only deliberate slot selection can send A2. Ask for confirmation only
when the switch would discard an unapplied draft. The desktop skips
outgoing reads and recovery files. The [queued A1 report](gpa6-session.md#what-a-write-can-change)
confirms selection. If loading the new profile then fails, the desktop
reports the selected slot and requires a reload before editing.

### Apex 6 and Apex 6 Pro

On [Pro firmware 9.0.6.8](../research/apex6.md#apex-6-pro-hardware-findings-2026-11-07),
a mapping survived a slot switch and a controller/receiver restart after
Apply. To undo a trial, reapply the original values or restore a backup to
the original active slot. On Apex 6 firmware 9.0.8.6, the restore review includes
destination playback warnings. Explicit approval permits recovery of a
profile with those warnings. The worker rechecks them before writing.

### Vader 5 Pro on GPA6

The [Vader editor](../../gui/models/vader5.py) uses the selected GPA6
handle and rechecks the build when loading the profile. Both save modes
compare the review with that build on the same connection.
Returning to the window, refreshing the list or
choosing Configure rechecks the selected controller even if its device
path is unchanged. Back up from pad also checks the reviewed baseline.
A full restore requires the original controller and slot and can replace
global settings. A [portable profile](gpa6-desktop.md#profile-library)
preserves destination globals. Devices offers read-only diagnostics
when backup fails. See [firmware replay](../research/vader5.md#guarded-configuration)
for controller-specific limits.

## Apex 5 and Vader 5 Pro

The [legacy profile footer](../../gui/qml/components/ProfileFooter.qml)
requires a ready pad, an active reviewed slot and no pending write.

| Action | Condition | Effect |
|---|---|---|
| **Apply** | Dirty profile | Stage profile changes with 164/165 and v3.2 macro changes with 173/174. Reactivate changed Apex 5 macros with 162. |
| **Apply and save** | Dirty profile or `saveNeeded` | Apply pending changes and send 166 to commit the running profile. Allow two seconds for acknowledgement. |

A verified Apply clears `dirty` and sets `saveNeeded`. Reloading matching
working memory on the same controller and slot preserves the pending Save.
A switch can lose memory-only changes, so confirm before leaving. On
[emulated Vader 7.1.5.4](../protocol/profiles.md#vader-5-pro-firmware-replay),
use Save to activate the updated macro table.

### Reading the active bank

Command 161 reports the running bank without selecting a profile.
Reading another slot's mapping or lighting can switch the entire profile
and discard unsaved changes on [Apex 5](../protocol/profiles.md#apex-5-firmware-replay).
At startup and Reload, [read_editor](../../flydigi/application/legacy_profiles.py)
resolves the active raw bank under the claim and returns mapping and
lighting together. XInput and Switch banks can share a displayed number.
Only an explicit picker selection supplies a destination. Coalesce rapid
clicks behind one outstanding read.

### Saving and copying

Command 166 has no slot identifier. Both the [model](../../gui/models/profile.py)
and the [shared writer](../../flydigi/drivers/legacy_family.py) require the
edited slot to be running. Compare live mapping, macros and lighting with
the review even when no packets changed. An onboard recording can leave
the version tag unchanged. Check the exact bank between transfers, before
Save and before replaying trigger effects. Verify staged bytes and read
the result back after acknowledgement.

A profile Save generates a fresh version with
[`next_data_version`](../../flydigi/drivers/legacy_profiles.py) to invalidate
other clients' caches. A lighting-only Save preserves the live mapping tag.
Read it from the mapping in the Vader Switch bank because status can report
the XInput tag. Both editors consume a verified Save and retain unsent drafts.

A physical switch can occur during the claim and leave a partial edit in
memory. An uncertain reset, profile write, lighting Save or Switch copy
blocks writes for that UID until a fresh read verifies profile and lighting.
The worker never automatically repeats an interrupted mutation.

Command 171 copies the running profile to the matching Switch-bank slot
(4–7). The desktop requires an already active, reviewed source. The CLI
selects it explicitly. Writes with 171 to XInput destinations 0–3 remain
unmeasured. Use 166 for the active XInput profile.

**Hardware tests can overwrite factory slots.** Command 166 persisted an
Apex 5 profile across a physical power cycle, including on a factory slot.
A working-memory readback alone cannot establish flash persistence.
