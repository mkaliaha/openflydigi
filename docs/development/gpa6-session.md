<!--
SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
SPDX-License-Identifier: MIT
-->

# GPA6 desktop transactions

[Desktop editors](gpa6-desktop.md) share one live review per controller.
The [snapshot](../../flydigi/domain/gpa6_profile.py) identifies the full
UUID, active slot, firmware, formats and source bytes. Immutable snapshots
cross the worker boundary. The editors modify private copies.

## What a write can change

A live review covers four RAM blocks. Portable profiles contain lighting
(4), mapping (5) and motors (6). Keep global settings (1) in the live
review because Save and slot selection can persist them.

| Action | Submission |
|---|---|
| Change a device setting | Verify and back up all four active blocks, send A0 for the changed field and verify the full readback. A no-op needs no backup or A0. |
| Apply lighting | RAM 4 only. Keep the reviewed mapping and motor bytes. |
| Apply profile | Mapping and supported motor changes. Keep the reviewed lighting. |
| Save from either editor | Submit only that editor's changes, then request A7 on the whole active slot. This can persist previously applied changes from other editors. |
| Select another slot | Verify a backup of the outgoing state, recheck all four blocks, send A2 once and verify the destination and global settings. |
| Restore a package | Reopen the reviewed file under the claim and recompute the plan, including conversions and warnings. Recheck the file after writing the recovery copy. |
| Factory Reset | Confirm loss of all profiles, edits, calibration and pairing. Back up the active profile and globals, recheck the review and send AF FF once. |

[EditorWrite](../../flydigi/application/gpa6_profiles.py) enforces the
submission scope. A Save can require conversion of an unchanged XMUL 1.9
mapping to 1.10, even from Lighting. The Pro 9.0.8.6 loader allows an
unchanged 1.9 layout. Use the [firmware rules](../../flydigi/codecs/gpa6/rules.py)
to decide which layout to send.

## From confirmation to readback

1. [Gpa6WriteDialog](../../gui/qml/components/Gpa6WriteDialog.qml) obtains
   a single-use review. Check the controller, connection generation, slot,
   editor, action and draft revisions again after signals return. Leaving
   and returning to the same slot invalidates the old approval.
2. [Gpa6Controller](../../gui/coordinators/gpa6.py) submits one foreground
   [job](../../flydigi/runtime/gpa6_sessions.py) at a time. A foreground
   request supersedes a background probe. The [queue task](../../gui/jobs/gpa6_profile.py)
   returns the original job on success or failure.
3. The [dispatcher](../../flydigi/runtime/gpa6_jobs.py) checks driver,
   handle, UUID and operation. Apex and Vader use the same selected-handle
   path. Both recheck the live controller under the claim before a write.
4. [Gpa6Pad](../../flydigi/drivers/gpa6_pad.py) compares live data with the
   review under the claim. Publish and verify the required
   [recovery copy](../guides/controllers.md#gpa6-recovery-files) before
   mutation. Recheck cancellation before dispatch. After dispatch, finish
   verification or rollback even if the request has retired.
5. [The writer](../../flydigi/drivers/gpa6_pad.py) uses one live review
   to plan the operation and publish recovery. The [editor](../../flydigi/drivers/gpa6_editor.py)
   checks every participating block immediately before dispatch. Direct Apex
   Apply can read just lighting, mapping, or mapping and motors. Save always
   requires all four blocks. Both paths use the same [journal](../../flydigi/drivers/journal.py).
   Rollback requires an attempted mutation and the exact expected bytes.
   An uncertain Save leaves verified RAM intact.
6. [Factory Reset](../../flydigi/runtime/gpa6_reset.py) can acknowledge
   before the controller changes storage. Retire the handle and find the
   same UUID again. Only reads may repeat. Report what changed after two
   consistent reads of profile 1 and globals. A disconnect, unchanged data
   or a missing acknowledgement can leave the outcome unverified.
7. Only a matching reply can advance the baseline. Merge the readback
   against the submitted draft and preserve later edits, including edits
   in another domain. A conflicting change requires a fresh review.

An uncertain mutation blocks further writes for that UUID across all slots,
including after reconnect. A successful explicit Reload verifies global
settings too. A status poll or a background read cannot release this guard.
See [editor recovery states](desktop.md#common-gpa6-editor-rules).

## Evidence and limits

[Paired replay](../../tools/firmware_acceptance/gpa6_profiles.py) exercises
Apex 6 Pro 9.0.8.6 with seeded RAM and Vader 5 Pro 7.2.2.8 from the
dispatcher boot. Both can save global settings with the active profile.
Both preserve staged A4 data across A3 reads, allowing a final check before
commit. A hardware change can still occur after that check.

[Mock comparisons](../../tools/firmware_acceptance/parity.py) check replies,
active bytes and storage. Use [local firmware acceptance](testing.md#local-firmware-acceptance)
to repeat them. USB timing, flash durability and physical motor behavior
require hardware tests. See the [GPA6 protocol](../protocol/gpa6.md) for
packet details and [model coverage](../../PROGRESS.md) for physical results.
