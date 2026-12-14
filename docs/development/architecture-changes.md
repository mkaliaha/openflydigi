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
  Apex 6 controllers. A legacy UID cannot select a native device by prefix.

- The desktop no longer retries a whole write when verification fails.
  It preserves edits made during a factory reset. Reload the selected
  controller to resolve an uncertain reset before saving. A failed
  verification read keeps the draft. Dock replies apply only to the
  original request and dock.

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
