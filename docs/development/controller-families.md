# Controller families

Choose the driver from the observed protocol, firmware and device identity.
A Vader 5 Pro can use either family. Use `flydigi-devices list` to check the
firmware before choosing a command. See [hardware support](../../PROGRESS.md#hardware-support)
for physical test coverage.

| Controller | Configuration driver | Model-specific limits |
|---|---|---|
| Apex 5 | [LegacyPad](../../flydigi/drivers/legacy_family.py) | Supports force triggers. Firmware 7.0.4.5 stores macros inside the profile. |
| Vader 5 Pro, 7.1.x.x | LegacyPad | The v3.2 layout has a separate macro store. Trigger travel is adjustable, but force triggers are unavailable. |
| Apex 6 and Apex 6 Pro | [Gpa6Pad](../../flydigi/drivers/gpa6_pad.py) | The selected connection can supply background status. Check the reported board features for the panel and actuators. Both models support trigger waveforms. Only the Pro has linear grips. |
| Vader 5 Pro, 7.2.2.8 | Gpa6Pad | Requires the Vader 5 Pro family, flags `0x27` and versions `22/110/10`. No xHaptics or DualSense relay. |

A [verified USB product](../research/devices.md#discovery-and-write-guards)
can identify an unlisted edition. Keep firmware and format checks at the
family level. Use DeviceType for labels, matching artwork and original
backup identity. The CD2 dock has its own numbering and heartbeat.

## Receiver pairing and connection lifetime

The Flydigi receiver pairs **one-to-one**. It passes through one controller
and **cannot swap controllers on the fly**. When the pad disconnects, the
controller interface drops out. Using a different controller requires
explicit re-pairing. A test that changes the UUID on a live mock handle
injects a fault. It does not describe a supported receiver operation.

Linux can reuse a `/dev/hidrawN` path. Verify the full UUID on every new
open, even when the path is unchanged. The GPA6 desktop keeps the
[verified connection](../../flydigi/drivers/gpa6_capture.py) until the
selection changes or the descriptor disconnects. Each job claims the
original handle and checks it locally. Discovery distinguishes the two
Vader protocols on product ID `2401`.

A profile shortcut on the pad **can** change the active slot on that same
connection. A desktop profile poll reads A1 once. Profile writes check the
active slot and RAM. Device settings are shared across slots. The vibration
test checks the slot and UUID before each hold and polls the open descriptor
for disconnects during the hold.

## Reading and saving a profile

| Operation | Legacy | GPA6 |
|---|---|---|
| Inspect the running slot | Command 161 reports the active raw bank. Reading a profile with 163 selects its bank. | A1 reports active state. A complete review includes global settings, lighting, mapping and motor RAM. |
| Change slots | Keep the exact raw bank, including banks outside the desktop picker. Browsing can discard unsaved state. | A switch can persist pending changes. The desktop checks for drafts, sends A2 once and verifies the destination before allowing edits. |
| Apply and Save | Lighting follows the profile on [Apex 5](../protocol/profiles.md#apex-5-firmware-replay) and [legacy Vader](../protocol/profiles.md#vader-5-pro-firmware-replay). Before 166, verify mapping, macros and lighting even when saving only one editor. | Desktop saves verify the reviewed blocks by checksum. Force write checks the destination's mapping layout and playback rules before A7. |
| Restore | The [backup format](../reference/commands.md#legacy-profiles) determines whether a separate macro store is included. | A portable profile covers lighting, mapping and motors. A full backup also contains global settings. Use the command for the original controller family. |
| Factory Reset | Keep the existing single-profile and all-profile operations. | Send AF FF once for the whole controller. Discard the old handle and read back the same UUID after restart. |

Both drivers verify the original full identity on the claimed handle before
writing. A lost reply can mean the controller acted. Avoid repeating a
selection or Save automatically. Read the active state again before another
write. A RAM readback alone cannot establish flash retention.

The [macro recorder](../../flydigi/macros.py) checks identity and the exact
running bank before, during and after capture. A slot change and return
between two checks can still go undetected.

See [GPA6 editors](gpa6-desktop.md) and [GPA6 transactions](gpa6-session.md)
for how a draft survives slot changes, conflicts and recovery.

## Adding a controller or firmware build

1. Define the [model and capabilities](../../flydigi/domain/models.py).
   Keep the shared operation in the family driver. Put layout differences in
   the codec and command restrictions in the device adapter.
2. For GPA6, check [live build qualification](../../flydigi/domain/builds.py)
   separately from [mapping and playback rules](../../flydigi/codecs/gpa6/rules.py).
   A mapping can read back exactly and still fail to activate. Compare the
   [firmware replay results](../research/vader5.md) before extending a rule.
3. Exercise the same operation across the family. Include a replacement
   controller, unsupported formats, an on-pad change and a lost reply.
   Keep [firmware acceptance](testing.md#local-firmware-acceptance) local.

| Change | Regression tests |
|---|---|
| Legacy bank selection, macro storage or Save | [Driver](../../tests/test_legacy_family.py) · [Desktop](../../tests/test_legacy_family_gui.py) |
| GPA6 selection or persistence | [Family](../../tests/test_gpa6_family.py) · [Writes](../../tests/test_gpa6_write.py) · [Recovery](../../tests/test_gpa6_desktop_gui.py) |
| GPA6 firmware or mapping target | [Build qualification](../../tests/test_vader5_builds_gui.py) · [Mapping restrictions](../../tests/test_mapping_extension.py) |
| External profile shortcuts | [Desktop session](../../tests/test_gpa6_session_gui.py) |
