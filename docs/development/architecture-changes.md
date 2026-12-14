# Unreleased behavior changes

These notes cover the [architecture migration](architecture-progress.md).
Existing backup locations, command names and slot numbering remain in use.

## Controllers and dock

- Legacy configuration writes and profile reads that can activate a slot
  now require a full device identity. A blank explicit selector or changed
  identity is refused. Use `flydigi-devices list` to check the selected
  device. Passive `flydigi-settings show` and `flydigi-screen status`
  remain available for diagnosis.
- `flydigi-mapping` checks slots, keys for the selected model, macro syntax
  and raw restore data before selecting a profile. For example, Apex 5
  cannot use Vader's C button as a source or M1 as a remap target.
  Validation that needs the live format or available macro space still
  requires a profile read. That read can activate the slot.
- `flydigi-settings` returns 1 for an unconfirmed setting even after an
  acknowledgement. It still prints available readback. A sleep time outside
  0 through 60 minutes now returns 2. Use zero or `never` for no timeout.
- The Apex 6 command refuses an ambiguous default and keeps the originally
  verified UUID through reconnect. Use an explicit selector with several
  Apex 6 controllers. A legacy UID cannot select a GPA6 device by prefix.
  Interrupting a configuration write now returns 130, even after the
  device may have received Save. Check the active state before retrying.
  Stopping live playback still returns success after normal cleanup.
- Both GPA6 commands reject repeated `--device` selectors before discovery.
  The original CLI spellings, one-based slot numbers and file defaults
  remain available. Apex diagnostics now include supported XMUL fields and
  persistent trigger records alongside the original bytes.
- Both GPA6 settings pages refresh the complete active review while an
  editor is open. An external change after that refresh requires another
  review before a write. Selecting Reload also refreshes battery and
  transport information on handles that provide it.
- On legacy Vader 5 Pro receivers, a missing reply no longer causes the
  transport to resend settings, restart, activation, Save, Switch copy or
  reset commands. The controller may already have acted on the first
  request. Known reads and indexed mapping, lighting and macro transfer
  packets retain their retries.
- GPA6 button, zone and macro edits retain reserved bytes with their
  original actions when a preceding action is removed or moved. Restore
  checks the playback rules of the selected destination again before writing.
- The desktop no longer retries a whole write when verification fails.
  It preserves edits made during a factory reset. Reload the selected
  controller before saving after an uncertain profile or lighting write,
  reset or Switch source restoration. The desktop blocks even queued
  writes until it reads both the profile and lighting. A failed
  verification read keeps the draft. Dock replies apply only to the
  original request and dock.
- Screen uploads now require the wired pad and a matching USB path.
  Apex 5 accepts `--i-know` for compatibility and always checks the cable.
  If bootloader discovery times out before writing, reconnect the pad
  to the same USB port and check the [recovery instructions](../guides/screen.md).
  The uploader never replays an interrupted upload.
- `flydigi-screen on`, `off` and `statusbar` now require a matching
  settings readback. A CD2 switch also reports a mismatch as failure.
  Both return 1 for an unconfirmed setting.
- Legacy profile browsing tries to restore the prior selection. Visiting
  other slots can still discard unsaved working data. Switch copy reports
  the destination and source separately. Check the original profile before
  retrying an interrupted copy.
- `flydigi-mapping list` returns 1 for an unreadable slot. Activation,
  Save, reset and Switch copy also return 1 for unconfirmed operations.
  Scripts should inspect the controller before issuing another command.

## Desktop

- For a raw legacy profile with a separate macro store, choose **Keep
  current macros** or **Clear macros**. The imported button assignments can
  still refer to recordings that are absent. Review the draft before Apply.
  Packed profiles include the recordings. The CLI keeps the live store for
  raw files.
- GPA6 restore previews include the exact file, destination, conversion
  and playback warnings. Replacing the source file requires a new review.

- Confirmations expire when the selected device, slot, reviewed file or
  draft changes. A dismissed restore requires a fresh review. While a
  restore is running, both profile and lighting saves wait for verification.
- After an interrupted operation, use **Reload from pad** to resolve an
  uncertain write. A failed reload keeps local drafts. A later successful
  read can replace the reviewed drafts while protecting newer edits.
- Dock switches show the latest choice while the previous request settles.
  A refusal restores the last confirmed state. Refreshing the dock keeps
  unrelated lighting edits. An unfinished screen crop and a partial image
  encode both disable upload.
- Quitting waits for work already dispatched to finish or roll back. A
  pending setup authorization may delay shutdown. Hiding the window keeps
  its drafts and leaves independently running relays active.

## Games and feedback

- A running Apex 5 route now responds to Auto being disabled or the route
  changing on the next poll. The previous helper stops before a replacement
  starts. Changing only the primary pad still takes effect on the next route.
  Cleanup attempts both sides and reports missing acknowledgements.
  Physical removal of a vibration bind by the Normal command remains unverified.
- Game preferences preserve unrelated edits from other writers. An unreadable
  or damaged file suspends Apex 5 Auto until repaired. See
  [shared preferences](game-detection.md#shared-game-preferences).
- A fatal legacy USB/IP feedback worker error now stops the session and
  reports a failure. Ordinary controller disconnects still use reconnect.
  Both host helper listings include Fusion trigger status. An older helper
  that omits the flag is interpreted as reporting it off.
- Apex 6 Auto keeps the last usable game catalog across a failed refresh.
  Each selected controller has its own playback session and retry state.
  UUIDs match regardless of letter case. Multiple entries for the same
  controller in `auto.json` or `racing.json` suspend Auto until corrected.
- Updated renderers report capture readiness separately from the launch
  message. Older renderers keep their text fallback. Closing playback or
  changing pads during startup cancels the pending launch. A stalled stream
  stops output. A failed diagnostics write does not determine game exit.
- Legacy DualSense feedback now discards stale audio and bounds trigger
  backlog during an overload. Releases precede a later re-arm.
