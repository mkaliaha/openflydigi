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
locally. Reload refreshes the build and formats. Reopening the interface
always requires a new identity check. Restore and Factory Reset also
verify their destination independently.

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
| Select another slot | Verify a backup of the outgoing state, recheck all four blocks, send A2 once and verify the destination and global settings. |
| Restore a package | Reopen the reviewed file under the claim and recompute the plan, including conversions and warnings. Recheck the file after writing the recovery copy. |
| Factory Reset | Confirm loss of all profiles, edits, calibration and pairing. Back up the active profile and globals, recheck the review and send AF FF once. |

[EditorWrite](../../flydigi/application/gpa6_profiles.py) enforces the
submission scope. Its `save` flag corresponds to **Force write** in the
desktop. A forced write can require conversion of an unchanged XMUL 1.9
mapping to 1.10, even from Lighting. The Pro 9.0.8.6 loader allows an
unchanged 1.9 layout. Use the [firmware rules](../../flydigi/codecs/gpa6/rules.py)
to decide which layout to send.

## Device settings

[GlobalSettings](../../flydigi/drivers/settings.py) uses the selected
handle under a claim. It compares the review with the verified connection.
A normal edit takes three exchanges. A3 returns the size and CRC32 of
RAM 1, A0 writes one field and A3 verifies the result. The expected bytes
include the current two-byte header and the full
80-byte settings payload, including unknown fields. The bank number in
that header does not select a profile for A0.

An initial read or a checksum mismatch requires the full settings block.
After a lost acknowledgement, compare the actual bytes before attempting
rollback. Undo only the exact attempted edit. If verification fails, keep
the reload requirement. Only the verified shared payload advances in a
profile draft. Profile and lighting writes still recheck their full reviews.
CLI profile transactions retain their backup and verification path.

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
   including with **Force write**. Switch, restore and reset still verify a
   [recovery copy](../guides/controllers.md#gpa6-recovery-files) before dispatch.
5. Under one claim, the [editor](../../flydigi/drivers/gpa6_editor.py)
   checks the slot, lengths and CRC32 values with A3. A1 checks the active
   slot immediately before each mutation and covers global settings on
   builds with a known global CRC. Where firmware permits A3 during staging,
   recheck the upload target just before A4 Commit. Verify each changed
   block with A3 and reuse that result for the next step. Recheck cancellation
   until the first mutation. After dispatch, the [journal](../../flydigi/drivers/journal.py)
   finishes verification even if the request retires. On failure it reads
   the actual bytes and reverses only exact attempted changes. An uncertain
   A7 leaves verified RAM intact.
6. [Factory Reset](../../flydigi/runtime/gpa6_reset.py) can acknowledge
   before the controller changes storage. Retire the handle and find the
   same UUID again. Only reads may repeat. Report what changed after two
   consistent reads of profile 1 and globals. A disconnect, unchanged data
   or a missing acknowledgement can leave the outcome unverified.
7. Only a matching reply can advance the baseline. Merge the verified bytes
   against the submitted draft and preserve later edits, including edits
   in another domain. A conflicting change requires a fresh review.

On the [mock Pro 9.0.8.6](../../tests/test_gpa6_job.py), a 26-byte lighting
change takes ten requests. Three A3 queries check the review, A4 starts the
upload and sends two chunks, A3 and A1 check the target and slot, A4 commits
and A3 verifies the result. A 50-byte mapping takes two more chunks. Force
write adds five requests in both cases. Larger mappings need one chunk
per 16 bytes, rounded up.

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
