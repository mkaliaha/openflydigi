<!--
SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
SPDX-License-Identifier: MIT
-->

# GPA6 desktop transactions

[Desktop editors](gpa6-desktop.md) share one live review per controller.
The [snapshot](../../flydigi/domain/gpa6_profile.py) identifies the full
UUID, active slot, firmware, formats and source bytes. Immutable snapshots
cross the worker boundary. The editors modify private copies.

The [receiver pairs one-to-one](controller-families.md#receiver-pairing-and-connection-lifetime).
The desktop verifies the full UUID, model, firmware and formats when opening
the selected interface. It checks the original file descriptor for disconnects
locally. Reload and restore refresh the build and formats on this handle.
Reopening the interface always requires a new identity check. Factory
Reset verifies its destination independently.

## What a write can change

A live review covers four RAM blocks. Portable profiles contain lighting
(4), mapping (5) and motors (6). Keep global settings (1) in the live
review because a forced write or slot selection can persist them.

| Action | Submission |
|---|---|
| Change a Device setting | Check RAM 1, send A0 for the changed field and verify the result. No profile capture, recovery file or Save. |
| Save lighting | RAM 4 only. Keep the reviewed mapping and motor bytes. |
| Save profile | Mapping and supported motor changes. Keep the reviewed lighting. |
| Force write from either editor | After submitting that editor's changes, request A7 on the whole active slot. This can persist previously applied changes from other editors. |
| Select another slot | Check for drafts, send A2 once and read only the blocks that differ on the destination. |
| Back up the active slot | Check the four live blocks against the last controller read. Exclude unsent drafts. |
| Restore a package | Reopen the reviewed file under the claim and recompute the plan, including conversions and warnings. Recheck the file after writing the recovery copy. |
| Factory Reset | Confirm loss of all profiles, edits, calibration and pairing. Back up the active profile and globals, recheck the review and send AF FF once. |

[EditorWrite](../../flydigi/application/gpa6_profiles.py) enforces the
submission scope. Its `save` flag corresponds to **Force write** in the
desktop. All Apex 6 editions use the same [mapping rules](../../flydigi/codecs/gpa6/rules.py)
for each firmware version. On 9.0.8.6 a controller advertising protocol 110
can have a stored XMUL 1.9 or 1.10 profile. Force write leaves either layout
alone when the mapping is unchanged. Editing a 1.9 mapping upgrades it to
1.10. Grip output follows the controller's feature flags.

The desktop asks for confirmation only when switching would discard a
draft. A2 selects an absolute slot. The [shared selector](../protocol/gpa6.md#profile-selection-and-storage)
sends it once and waits for the controller's queued A1 to name the
destination. The CLI reads the slot number first to handle an already
active slot and check any source guard. The desktop has the slot in its
open profile. Both use the queued status as the sole confirmation.

Once A1 arrives the desktop loads the destination for editing. On builds
with a known global checksum, matching settings need only a new RAM 1
header. Otherwise the desktop queries RAM 1. It queries lighting, mapping
and motors once each, reusing cached bytes when the length and CRC32
match. This costs four requests including A2 when everything matches,
plus one per 16 bytes of each changed profile block, rounded up. Each
downloaded chunk must name the correct slot, index and length, and the
assembled block must match its CRC32. A failed refresh after A1 leaves
the new profile selected and requires a reload before editing.

Routine switches create no backup. The CLI can save the outgoing profile
with `--recovery` or the Apex `--directory` option. The driver rechecks
the outgoing profile after writing the requested file.

## Profile backups and restores

The [library and full JSON backup](gpa6-desktop.md#profile-library) share
the same A3 reader as slot selection. An unchanged profile takes four
requests. A missing or changed block adds one read per 16 bytes, rounded
up. The library stores only the portable blocks. Full JSON includes the
global settings. A slot change during the read stops the backup.

Both file types preserve the reported DeviceType. For an unlisted edition,
the source also includes `usb_product` so offline readers can select the
family's mapping rules. This field never selects a live device. Portable
profiles can cross compatible editions within the same family. Full recovery
still checks the original UUID, DeviceType, slot, firmware, capabilities,
format versions and mock status even after the edition gains a name.

Restore checks the firmware and formats once and compares the four live
block fingerprints with the review. A mismatch stops the restore before
creating a recovery file. If the reviewed file already matches, those six
requests finish the operation without writing anything.

For a change, the desktop saves the verified outgoing bytes for recovery.
The [write journal](../../flydigi/drivers/journal.py) rechecks the
destination after file I/O and verifies each changed block. The final
check covers the other three blocks. A failed final check requires a
reload and never repeats the restore. In the [desktop tests](../../tests/test_gpa6_desktop_gui.py),
both Apex 6 models restore a 46-byte mapping in 19 requests. In firmware
replay, a 50-byte mapping takes 20. The 182-byte Vader mapping takes 28.
Restoring just the sleep timer from a full backup takes 15 on all three.
[Desktop firmware acceptance](testing.md#desktop-jobs-on-firmware)
checks the same actions with both stored Apex layouts.

## Device settings

[GlobalSettings](../../flydigi/drivers/settings.py) uses the selected
handle under a claim. It compares the review with the verified connection.
A normal edit takes three exchanges. A3 returns the size and CRC32 of
RAM 1, A0 writes one field and A3 verifies the result. The expected bytes
include the current two-byte header and the full
80-byte settings payload, including unknown fields. The bank number in
that header does not select a profile for A0.

The initial read downloads the full settings block. A checksum mismatch
stops the edit and requires a reload. If A0 or its readback times out,
leave the setting alone until the user reloads. Only a verified settings
payload advances in a profile draft. Profile and lighting writes still
check their full reviews. CLI profile transactions retain their backup
and verification path.

## Profile writes from click to readback

1. [Gpa6WriteActions](../../gui/qml/components/Gpa6WriteActions.qml) commits
   any focused number and checks for pending changes. Save obtains
   and consumes a single-use review in the same click. Navigation rechecks
   the controller, connection generation, slot, editor, action and draft
   revisions after signals return.
2. [Gpa6Controller](../../gui/coordinators/gpa6.py) submits one foreground
   [job](../../flydigi/runtime/gpa6_sessions.py) at a time. A foreground
   request supersedes a background probe. The [queue task](../../gui/jobs/gpa6_profile.py)
   returns the original job on success or failure.
3. The [dispatcher](../../flydigi/runtime/gpa6_jobs.py) checks driver,
   handle, UUID and operation. Apex and Vader use the same selected-handle
   path. Both recheck the live controller under the claim before a write.
4. [Gpa6Pad](../../flydigi/drivers/gpa6_pad.py) plans profile and lighting
   saves from the four reviewed blocks. These saves skip automatic backups,
   including with **Force write**. Restore and reset still verify a
   [recovery copy](../guides/controllers.md#gpa6-recovery-files) before dispatch.
5. Under one claim, the [editor](../../flydigi/drivers/gpa6_editor.py)
   verifies the slot, length and CRC32 in each A3 reply. It checks all four
   blocks before a trigger command. On builds that support A3 during uploads,
   it checks the upload target, globals and mapping just before A4 Commit.
   The mapping check comes last to catch late remaps. Other builds keep A1
   before Commit. Force write retains A1 before and after the whole-slot A7.
   The editor verifies each changed block with A3 and checks cancellation
   until the first mutation. After dispatch, the [journal](../../flydigi/drivers/journal.py)
   finishes verification even if the request retires. A missing reply
   after a single edit requires Reload. The app leaves the attempted edit
   alone. For a failed multi-step transaction, the journal compares the
   actual bytes with each intermediate state before undoing that step.
   An uncertain A7 leaves verified RAM intact.
6. [Factory Reset](../../flydigi/runtime/gpa6_reset.py) can acknowledge
   before the controller changes storage. Retire the handle and find the
   same UUID again. Only reads may repeat. Report what changed after two
   consistent reads of profile 1 and globals. A disconnect, unchanged data
   or a missing acknowledgement can leave the outcome unverified.
7. Only a matching reply can advance the baseline. Merge the verified bytes
   against the submitted draft and preserve later edits, including edits
   in another domain. A conflicting change requires a fresh review.

On [Apex 6 firmware 9.0.8.6](../../tests/test_gpa6_job.py), replacing one trigger scene
takes six requests. A 26-byte lighting change takes nine. The editor checks
motors, starts the upload and sends two chunks. It checks lighting, globals
and mapping before Commit, then verifies lighting. A stale review can reach
the temporary upload buffer. The editor aborts that upload before Commit.
A 50-byte mapping takes eleven requests because the target and mapping
are the same block. Force write adds five requests in each case.
Larger mappings need one chunk per 16 bytes, rounded up.

An uncertain mutation blocks further writes for that UUID across all slots,
including after reconnect. A successful explicit Reload verifies global
settings too. A status poll or a background read cannot release this guard.
See [editor recovery states](desktop.md#common-gpa6-editor-rules).

## Evidence and limits

[Paired replay](../../tools/firmware_acceptance/gpa6_profiles.py) exercises
Apex 6 and Pro 9.0.8.6 with seeded RAM and Vader 5 Pro 7.2.2.8 from the
dispatcher boot. Both can save global settings with the active profile.
Both preserve staged A4 data across A3 reads, allowing a final check before
commit. Each query reports the active slot, but the four replies are
separate observations. A local change can still occur after its block
was checked.

[Mock comparisons](../../tools/firmware_acceptance/parity.py) check replies,
active bytes and storage. Use [local firmware acceptance](testing.md#local-firmware-acceptance)
to repeat them. USB timing, flash durability and physical motor behavior
require hardware tests. See the [GPA6 protocol](../protocol/gpa6.md) for
packet details and [model coverage](../../PROGRESS.md) for physical results.
