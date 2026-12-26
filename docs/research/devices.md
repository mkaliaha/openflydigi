# Other Flydigi hardware

Use [device selectors](#device-selectors) to identify the intended controller
or dock. The [capability tables](#new-protocol-model-capabilities) describe
Space Station 4.2.0.9. See [project status](../../PROGRESS.md) for tested features.

| Device | OpenFlydigi support |
|---|---|
| Apex 5 (`k5`) | Legacy configuration and adaptive triggers, tested on hardware |
| Vader 5 Pro (`f5`) | Experimental on legacy 7.1.x.x. A contributor verified receiver detection and reads. [Firmware, write and restore limits](../../PROGRESS.md#vader-5-boundaries). |
| Apex 6 family (`k6`) | [GPA6](../protocol/gpa6.md), including runtime motor capabilities, screen and lighting. The older SDK table omits features of retail controllers. |
| [CD2](#the-cd2-charging-dock) | Separate dock protocol for identity, settings and frame-based lighting |

Other device and unused command descriptions come from the SDK unless
marked as measurements. The decompiled sources are excluded from the repository.

## Device-code mapping

Flydigi's SDK identifies a model by a short `DeviceCode` string, and every capability check in
their source keys off it. The codes do not follow the product names: `k2` is the Apex *4*, and
there is no `k3` or `k4`. Codes below come from `FlydigiControllerFactory`'s dispatch, numbers from
the `DeviceType` enum — one entry per SKU rather than per model, so 128 and 129 are the Apex 5 base
model and the Eva edition.

| `DeviceCode` | Factory | Product | `DeviceType` values (enum members) |
|---|---|---|---|
| `k1` | `GenerateControllerApex3` | Apex 3 | 24, plus 26 / 29 special editions |
| `k2` | `GenerateControllerApex4` | **Apex 4** — not the Apex 2 | 84, 86, 87, 92, 93, 102, 103, 104 |
| `k5` | `GenerateControllerApex5` | **Apex 5** | 128, 129, 133, 134, 135, 136 |
| `k6` | `GenerateControllerApex6` | Apex 6 | 149, 150 (`K6Pro`) |
| `f3` | `GenerateControllerVader3` | Vader 3 | 28 |
| `f3p` | `GenerateControllerVader3` | Vader 3 Pro | 80, 81, 88 |
| `f4` | `GenerateControllerVader4` | Vader 4 | 85, 91 |
| `f5` | `GenerateControllerVader5` | Vader 5 Pro | 130, 144, 145 |
| `fp1` | `GenerateControllerDirewolf` | Direwolf | 25, 30, 31 |
| `fp2` | `GenerateControllerDirewolf` | Direwolf 2 | 82, 83, 89, 90, 94 |
| `fp3` | `GenerateControllerDirewolf` | Direwolf 3 | 95, 97 |
| `fp4` | `GenerateControllerDirewolf` | Direwolf 4 | 132, 146, 147, 148 |

The [Space Station web catalog](https://space_station.flydigi.com/assets/index-DLutIhwW.js)
lists three `f5` products, the standard Vader 5 Pro (130), Dragon Ball Z
(144) and Elysia Elite Gaming Controller (145).

The code column and the number column are not in step. `GetDeviceCodeById` maps neither
`K5LZ = 136` nor `F5_DBZ = 144`, and no `fp1`/`fp2` at all: those reach the dispatch only through
`RecognizeDeviceCodeFromProductName`, which derives a code from the product name — "APEX", "VADER"
or "DireWolf" plus a digit. `Fp3PNaruto = 97` is mapped by neither, and is put with `fp3` here on
its enum name.

The dispatch distinguishes the Vader 3 Pro SKUs as `f3p` and the four Direwolf generations as
`fp1`..`fp4`; this table follows that dispatch rather than inferring codes from family names.

## New-protocol device reachability

`IsOldProtocol()` is `VendorId != 0x37D7`, a runtime test. A model's own record therefore does not
establish Linux reachability. Two methods in `ControllerHidManager` determine
which devices Space Station discovers and which protocol it selects.

- `CreateDeviceFromHid` selects XInput when `ManufacturerString` is
  `Microsoft`. Otherwise it selects NewXInput for vendor `0x37D7` and
  DInput for other vendors.
- For vendor `0x37D7`, `FindSpecialHidDevice` requires usage page `0xFFA0`,
  a product ID whose top nibble is 2 and a high byte different from 8.
  For other vendors it searches `ProductString` for `Direwolf 3`, `Direwolf 4`,
  `VADER3`, `VADER4`, `APEX 4` or `APEX4`.

The product-string check lets Space Station discover these models without
Flydigi’s vendor ID. Apex 3 and Direwolf 1/2 are in neither branch, which
is why `GetDeviceCodeById` never returns `fp1` or `fp2` — Space Station cannot find those at all.
(`"VADER3"` is tested twice in that condition, a harmless slip.)

**A `DeviceType` in the high band does not identify the new protocol.** `FP4` is 132, above the
Apex 5's 128, and the Direwolf 4 is still old —
its two model-specific code paths, the `DockSmartStopUsable` flag and the `Serial != 3` carve-out,
sit in the XInput and DInput classes and appear nowhere in the NewXInput one. The number band
tracks release order, not dialect.

The SDK groups Apex 5, Vader 5 and Apex 6 under NewXInput. Linux selects a
separate GPA6 transport for the Apex 6 family, including the Pro editions
Phantom Blade Zero (152) and Zenless Zone Zero (153), both absent from the
table above. Vader 5 Pro
[firmware 7.2.2.8](../protocol/profiles.md#vader-5-pro-firmware-boundary)
also speaks GPA6. All Vader 5 Pro editions share [experimental active-slot configuration](vader5.md)
when the firmware, feature flags and format versions match.

## New-protocol model capabilities

Reference capabilities from `FlydigiControllerFactory`:

| | Apex 5 (`k5`) | Vader 5 (`f5`) | Apex 6 (`k6`) |
|---|---|---|---|
| Keys | 27 | 29 | 27 |
| `Serial` | 1 | 2 | 1 |
| `IsSupportForceTrigger` | ✅ | — | ✅ (commands 83–87, a different family) |
| `IsSupportScreen` | ✅ | — | — |
| `IsSupportLed` | ✅ | ✅ | — |
| `IsSupportTriggerVibration` | — | ✅ | — |

**`Serial` is the product line, not a protocol version** — 1 Apex, 2 Vader, 3 Direwolf — and in the
whole SDK it is read in three places, all the same `Serial != 3` test, deciding whether report rate,
joystick precision and joystick sensitivity come from the reply or read 0. A Direwolf carve-out and
nothing else, so it says nothing about an Apex 5 against a Vader 5.

**Four capability flags are consumed and three are inert.** `IsSupportForceTrigger`,
`IsSupportScreen`, `IsSupportLed` and `IsSupportTriggerVibration` are read across the service layer
and mapped into the protobuf the renderer receives (`ChargerDataMapper`'s controller twin renames
them `SupportAdaptTrigger`, `SupportLed`, `SupportScreen`). `IsSupportMotion`, `HasAdcChip` and
`IsSupportWheel` are set by the factory and read nowhere at all — every pad declares motion, so it
gates nothing and implies nothing about how gyro is driven.

Capability consequences:

  * **Space Station gates its PS5 mode on force triggers** —
    `if (controller.IsSupportForceTrigger && EnablePs5)`. OpenFlydigi's
    [legacy relay](../../flydigi/relay.py) refuses Vader 5 Pro entirely.
    `PadLink` checks the model and force-trigger capability before
    accepting a controller for legacy feedback.
  * **Reference behavior:** `IsSupportTriggerVibration` changes the vendor `SetVibration` command,
    sending `VibrationType.Both` rather than `VibrationType.Grip`. This would address a Vader 5's
    trigger motors as well as its grips. The current `effects.rumble` implementation sends only the
    two grip levels; live trigger-motor behavior remains hardware-unverified and unimplemented.

**Gyro does not distinguish anything.** It reaches a host two ways and neither is protocol-specific:
the profile blob's motion block at offset 137 maps it onto a stick pad-side, and
`EnableRawDataTransportIn` streams it live with a variant per dialect — NewXInput **17**, XInput
**80**, DInput **245**.

## Model-aware behavior and multiple pads

**Vader 4 Pro is outside the project's supported-device scope.** The SDK gives it 26 keys to the
Apex 5's 27 over an
identical 20-key standard core; beyond that core only M1-M4 are common to both, the Vader adds C
and Z, the Apex 5 adds Turbo, M5 and M6.

The two are not the same pair renamed. On an Apex 5, M1-M4 are the back paddles and M5/M6 are a
shoulder pair at the top edge either side of the triggers, labelled **LM** and **RM**; on a Vader,
C and Z sit on the front face beside the ABXY block. A Vader 5 declares C, Z, M5 *and* M6
together, so the SDK treats them as six distinct extras rather than two namings of one pair.

**The factory list is the capability list. Space Station's k5 file is not.** That file
(`asar/.vite/renderer/main_window/assets/device_config_k5-*.js`) is a UI layout table — `id`,
`name`, `position`, `size`, `rotation` and a `clickable` flag — describing how to draw the
interactive controller picture, one absolutely-positioned element per entry. `clickable` says
whether that rectangle reacts to a click, nothing more. It is false for Fn (id 24, the SDK's
`Menu`, which switches profiles), Turbo (25) and Home (27), so clicking those three returns
`ControllerKey_None` and their picture offers no way to select them.

A wired Apex 5 accepted Home remaps in both directions. `m1 -> home` made M1
send Guide. With `home -> a`, Home sent A and no Guide event reached evdev.
OpenFlydigi includes Home in `APEX5_KEYS`. Fn and Turbo are untested and
omitted from that list.

`JsLeft` (240) and `JsRight` (241) are in that same file and are `clickable`, but they are the
stick *bodies* — the rectangles over the two sticks, distinct from the `Thl`/`Thr` clicks at ids 14
and 15, which are ordinary remappable keys. Clicking one switches the panel to the joystick tab for
that side; right-clicking a stick click or a trigger jumps to its settings page.

What that tab configures — `JoystickMapType {Joystick=0, Keyboard=1, Mouse=2, DPad=3}` — never
reaches the pad. Keyboard and mouse mappings are implemented as host-side Windows injection, as
documented under [Space Station behavior](steam.md#space-station-behavior). Two details
specific to sticks: `MappingConfigParser` hardcodes
`MapType = Joystick` when reading a blob, so a stick's binding cannot be recovered from one at all,
and the single consequence the pad does store is 127 in the centre byte, meaning "not acting as a
stick" ([profiles.md](../protocol/profiles.md)).

The trigger technology differs:

```
GenerateControllerVader4 ("f4")        GenerateControllerApex5 ("k5")
  IsSupportTriggerVibration = true       IsSupportForceTrigger = true
  HasAdcChip = true                      IsSupportScreen       = true
```

Impulse-style trigger vibration on one, adaptive force resistance plus a screen on the other. Both
have trigger haptics; the Apex 5 reaches them *through* the force-trigger subsystem (command 82's
`SyncWithGrip`), so the commands differ even where the capability overlaps. The trigger-motor block
described here is currently **config-only**. No GUI page exposes it and the live rumble path does not
emit the extra trigger levels.

### Discovery and write guards

`flydigi/device.py` matches Flydigi's vendor ID and the product-family
nibble. Product ID `2401` is shared. On an unnumbered 32-byte Vader
receiver, discovery tries legacy identification first. If it gets no
reply, it tries GPA6 identification. A confirmed GPA6 selection opens
the node directly with unnumbered GPA6 framing.
Other `2401` devices and `2502` must pass GPA6 layout validation. Other pads must have the legacy `06 a0 ff` descriptor prefix.

The USB vendor interfaces `37d7:2501` (legacy Apex 5), `37d7:2502`
([GPA6 Apex 6](apex6.md#what-the-new-haptics-expose)) and `37d7:2401`
([Vader 5 Pro](vader5.md#which-space-station-supports-it)) identify the
family of an unlisted edition. The transport checks the bus and IDs of the
opened hidraw handle with `HIDIOCGRAWINFO` against sysfs. The receiver's
protocol and firmware still select the Vader driver.
The fallback excludes empty pad IDs and conflicting models.
In particular, Space Station 4.2.3.1 assigns 151 to Direwolf 4.
Discovery never adds a new number to the global table. Every subsequent
open checks the family and the selected controller's full identity again.
Discovery can identify devices even when no writer supports them.

`flydigi/identity.py` maps SKUs to codes and names through `DEVICE_TYPES`,
`PRODUCT_NAMES`, `code_for` and `name_for`. `identify(ctrl)` reads command 1.
`require(ctrl, *codes)` raises `WrongDevice` for missing or unexpected
identities. Its default allowlist is `SUPPORTED = ("k5", "f5")`. Native
callers request `k6` explicitly. `require_capability` checks the legacy
model's adaptive triggers, trigger motors, screen or factory-profile data.
`registry.open_verified_pad` checks the model, dialect and, when supplied,
the full expected UID on the opened handle.

### Model-specific controls and permissions

The desktop and `flydigi-mapping show` use `keys.keys_for(model_code)`
to select the appropriate buttons from `keys.MODEL_KEYS`, including C and Z
on Vader 5 Pro. The CLI still lists Apex 5 buttons in `set` help.

`udev/72-flydigi-apex5.rules` covers hidraw access for Apex 5 (`37d7:2501`),
Apex 6 (`37d7:2502`) and CD2 (`37d7:6001`), plus the screen bootloader
(`ffaa:5555`) and DualSense input nodes. For the Vader 5 Pro
receiver it grants access to interface 01 of `37d7:2401`. Access on a
restricted host still needs verification.
`flydigi.host.probes.checks()` reports missing rules even when individual nodes are accessible.

**SDK mode switch (27).** NewXInput uses `[4]=3, [5]=mode, [6]=Crc(3, 3+3)`.
`BluetoothMode` values are None 0, Switch 1, Xbox 2, Flashplay 3 and DInput 4.
The SDK sets `IsSupportNs` and has no XInput or DInput builder for this
command. Changing modes can change descriptors and node paths. Recovery
through the original interface is unverified.

### Device selectors

The table describes the measured Apex 5 and CD2. GPA6 command 4 returns a
16-byte UUID. Deep GPA6 probes read format versions instead of a nickname.

| Name | Source | Cost | Stability and scope |
|---|---|---|---|
| Node | `/dev/hidrawN` | No exchange | May change after reconnect |
| MAC | Command 1, raw 8..11 reversed | Included in heartbeat | All zeroes on the measured Apex 5 receiver connection |
| UID | Command 4, 13 bytes at raw 6 | One exchange | Stable on the measured pad and dock |
| Nickname | Command 2 to read, 24 to write | One read | Mutable. Writes verified on Apex 5 only. |

**Address status: unusable on the measured pad.** The field rides the same command-1 reply as the
battery, but the Apex 5 on firmware 7.0.4.5 returned zeroes while connected through its dongle:

```
04 5a a5 01 01 00 80 02 | 00 00 00 00 | 05 45 01 00 70 45 21 31 45 25 ...
                          ^^^^^^^^^^^ DeviceMac
```

Every surrounding field decodes correctly there — device type 128, connect type 2, battery 5,
firmware 7.0.4.5 — so this is the field being empty rather than the offset being wrong. Whether a
cable fills it in is untested; the pad was on its dongle. `motion.parse_mac` returns None for
all-zero, following the same convention Flydigi already use for an all-zero firmware version, so
that nothing can key a config file on a value every pad shares.

Command 4 provides the stable UID selector:

```
04 5a a5 04 01 00 | 14 20 6e 7a 1c 00 00 00 00 dc ba 3e 00 | 00 00 ...
```

**The controller nickname begins at raw 6, like every other payload.**
`ReadNickNameControllerCommandNewXInput` slices `data.Slice(4, data.Length - 6)` — raw 5 with the
report-id byte retained — while `Flydigi.ChargerSdk` starts at its own data[6]. Raw 5 is the index
byte and is zero in every single-frame reply; it is not an erased nickname byte. The measured reply
therefore establishes that the controller reference's start index is one byte early.

**A factory-fresh pad does not hold zeroes.** This one shipped with `01 01 09 09 09 64 04 5e`,
whose first byte is neither 0x00 nor 0xFF — so by Flydigi's own test Space Station shows an unnamed
pad as having a name. `identity.read_nickname` keeps their test and adds a second: a field that
does not decode as printable UTF-8 is not a name.

**Measured command-24 behavior.** The following results come from writing names to the Apex 5 and
reading them back:

  * **It is not checksum-validated.** A packet with the checksum slot at zero is acknowledged and
    stored, where a mapping packet with a bad checksum draws no reply at all.
  * **The pad keeps `buf[4] - 1` bytes from buf[5]**, one more than the name, so anything in the
    slot after the name is stored as part of it. "Desk" with a dutifully-appended checksum came
    back as `44 65 73 6b a5`; without one, as `44 65 73 6b`. So the packet this project sends
    carries no checksum. The same arithmetic sets the length limit at **26 bytes** rather than the
    27 that fit — 27 and 28 both came back truncated. UTF-8 round-trips, so it is bytes rather
    than characters.
  * **Flydigi's own builder is broken for every name but a one-letter one**, byte for byte the
    same code in both SDKs:

    ```csharp
    array[4] = (byte)(2 + bytes.Length);
    Array.Copy(bytes, 0, array, 5, bytes.Length);
    array[6] = array.Crc(3, 3 + array[4]);     // fixed index
    ```

    Index 6 is the right slot only for a one-byte name; for anything longer the checksum overwrites
    the name's second character. Their "Desk" is stored by the pad as `44 a5 73 6b`. Space
    Station's rename has never worked past one character, and the pad was never the reason.
    `nickname_packet(..., reference=True)` reproduces the reference packet for comparison.

**The dock's nickname read is one byte long, and this project shortens it.** Flydigi slice
`data[6 : 6 + data[3] - 3]`, and the measured framing says that runs onto the checksum: the unset
reply is `5a a5 02 04 01 00 07`, so a length byte of 4 covers a two-byte payload with the checksum
at `[2 + length]`. An *n*-byte name makes the length `4 + n` and puts the checksum at `[6 + n]`,
immediately after it — so their slice takes the name and then the checksum, which shows up as one
replacement character on the end of every name. Differing from the reference only where it is
demonstrably wrong is the call `motion.version_at_least` already makes.

### Selection layer

`flydigi/registry.py` resolves a path, UID or UID prefix, MAC address or
nickname. Ambiguous explicit selectors fail. An omitted selector takes the
first device of the requested kind. Deep probes add UID and nickname for
legacy devices or UUID and format versions for GPA6.

`registry.key()` prefers `uid:`, then `mac:`, then `path:`. The desktop
remembers explicit controller selections by full unique UID. The separate
**Devices → Game daemon controller** field writes the Apex 5 engine’s
`primary_pad` preference. [Selection behavior](../guides/setup.md#which-controller-does-the-app-use)

Managed tools use `registry.add_device_argument`. Run
`tools/flydigi-devices list` for selectors and
`tools/flydigi-devices show --device SELECTOR` for identity details.
`flydigi-charger --uid` accepts the same selectors as `--device`. Dock
enumeration and opening use `list_docks` and `open_dock`.

**Selector limitations.** `tools/flydigi_cmd.py --device` takes a literal hidraw path.
`flydigi-haptics` and `flydigi-run` open the first available pad that passes
the adaptive-trigger check. With multiple Apex 5 pads, node order decides
which one they use. Bench probes that open a bare `Controller()` still
receive the first controller-family node. Their model checks vary by probe.

**Game routes.** The Apex 5 auto engine sends command 82 to every eligible
pad. Each controller then drives its own triggers from its own rumble.
Monitor, telemetry and DSX drivers use the primary pad for a session.
DualSense emulation is a separate per-controller switch. Enable it before
the game enumerates controllers.

**A relay must pair its vendor and input nodes.** Two Apex 5s share a vendor
ID, product ID and all three input-node names. Choosing the input node by
name alone can read one pad's sticks while writing the other's triggers.
The relay pairs the two nodes by USB device.
`evdev.usb_device_of_hidraw` walks up from the hidraw node to the last ancestor with no colon in
its name, and `find_device(usb_root=...)` accepts only input nodes under it.

### Mock devices

`FLYDIGI_MOCK_BUS` enables simulated pads and docks through
`device.find_nodes`. `Controller.__new__` returns an in-process fake for
a `mock:` path. The short form leaves real devices visible. Set
`"hide_real": true` in a JSON mock bus to
isolate tests. Enumeration rereads the file, so changing `present`
simulates disconnects and reconnects.

### Old-protocol pads: measured transport and unsupported status

The SDK tests `VendorId != 0x37D7` for the old protocol. Apex 3, Apex 4,
Vader 3, Vader 4 and Direwolf use older envelopes and command numbers.
Apex 5 and Vader 5 use [NewXInput](../../PROTOCOL.md). The Apex 6 family uses
[GPA6](../protocol/gpa6.md#transport-and-configuration-commands).

Measured on a Vader 4 Pro, `DeviceType 85`, firmware 6.9.3.3, on its 2.4 GHz dongle:

  * **No HID interface, so nothing here can see it.** `045e:028e`, product string `Flydigi VADER4`,
    one configuration, one interface — class `ff` sub `5d` proto `01`, claimed by `xpad` — and two
    64-byte interrupt endpoints. `wTotalLength` is 49 and all 49 bytes are accounted for, so nothing
    hides behind an alternate setting. Without `06 a0 ff`, `find_device` cannot match it, and
    neither can Space Station: its transport is hidapi and nothing else (`HidApi.Hid.Enumerate`,
    `Read(64)`, `Write`). Windows reaches the pad anyway because `xusb22` synthesises the HID front
    end that makes Xbox pads visible to DirectInput, and Space Station talks to that — which is why
    configuring it there costs no XInput. `xpad` synthesises nothing. String descriptor `0xEE`
    STALLs, so this is not a pad hiding a second personality from Linux. **Nor is a cable the
    difference.** Every pad of this generation is an XInput device wired or wireless — measured
    over both transports as `045e:028e` — which follows from `IsOldProtocol()` being
    `VendorId != 0x37D7`: an old pad does not carry the Flydigi vendor id in either mode, so
    `find_device` cannot match one however it is attached.

    **Transient dongle nodes do not expose the pad.** The 2.4 GHz dongle
    enumerates on its own before the pad attaches through it: `04b4:2412` — Cypress, product
    string `Flydigi VADER4`, `SerialNumber=0` — carrying four HID interfaces that Linux binds to
    hidraw nodes, one of them a non-input collection. It then disconnects and the composite returns
    back as `045e:028e` with a serial. So those hidraw nodes belong to a dongle with no pad
    behind it yet, and they last seconds: nine once, under one twice. They are not evidence that an
    old pad is reachable over hidraw: the window closes before use, and the replacement has no vendor
    collection.
    `FindSpecialHidDevice`'s `0xFFA0` collection at interface 1 or 2 is Space Station matching the
    front end `xusb22` synthesises on Windows, not a node Linux ever sees. Linux discovery distinguishes the
    reachable Vader 5 and Apex 6 families through model and dialect checks.
  * **The commands answer on the xpad endpoints.** usbfs, `USBDEVFS_DISCONNECT` to take the
    interface from `xpad`, then a claim on interface 0 — no root, since the uaccess ACL on
    `/dev/bus/usb/*` is enough. A frame is 15 bytes, `[0]=0xA5`, `[1]=cmdId`, `[2]=sub`, no
    checksum, written to endpoint `0x05`. Replies come back on `0x81` **inside the 32-byte gamepad
    input report, from offset 14**, which is why the SDK reads acks at `data[15]`. Identify is
    command **16** — `DeviceType` at `data[16]`, uid 17..20, firmware 21/22, battery 23, connect
    type 25 (1 wired, else dongle), active slot 27 — and the config version read is **80 sub 4**
    with the ids at 17..24. Both answered twice. The Apex's `5a a5` envelope and the DInput framing
    went out in the same run and drew nothing, so the pad answers one dialect rather than echoing
    whatever it is sent.
  * **The blob is this pad's blob, ten bytes to a packet instead of twenty.** Read is command **33**,
    ack **34**, packet index at `data[16]`, payload 17..26. The packet count comes from the first
    packet: `data[18] == 3` with `data[17]` of 0 or 1 means 79 or 84 packets, so 790 or 840 bytes.
    No parser in the SDK branches on device code, type or serial, so the layout, key ids, stick bank
    and macro pages carry over, and `blobs.py` already takes a `pkg_size`. Writes over this dialect
    were not tried and are unverified.

**Support status: intentionally unsupported.** The dialect is largely transcribed:
of the SDK's 81 command files, 61 carry a legacy class — 58 an XInput one, 58 a DInput one — against
49 carrying a NewXInput one, and 36 carry both a NewXInput and an XInput. Most of the old dialect is
therefore recorded beside the new one, and 24 legacy files have no new twin. Vader 4 has neither
adaptive triggers nor a screen, and its remaining settings are infrequently changed. Access also
requires detaching interface 0 from `xpad` for every read and write, so it ceases to be a gamepad
while held. Providing replacement input through a virtual pad would duplicate the explicitly
out-of-scope tier-4/4b architecture.

**Hardware coverage:** the old-protocol observations above are measured on a Vader 4 Pro; claims
about other old-protocol models are reference transcriptions.

## Features that belong to other models

  * **ADC / stick calibration** — `CalibrationAdcCommandFactory`, command **240**,
    `[4]=3, [5] = start ? 1 : 2, [6]=Crc(3, 3+3)`, with an `IsAck` that only checks
    `data[2] == 240`; legacy ids 20 (XInput) and 226 (DInput). `HasAdcChip` is set on exactly one
    controller in the whole factory, `GenerateControllerVader4`, so this is a **Vader 4 feature**:
    recalibrating stick centres against drift.
  * **The K6 trigger family** — commands **83–87**: mode 83, local mode 84, waveform 85, strength
    mapping 86, realtime 87, all gated on `DeviceCode == "k6"`, which the SDK's factory resolves
    to `GenerateControllerApex6` (`DeviceType.K6 = 149`, `K6Pro = 150`). Packet layouts are in
    [PROTOCOL.md](../../PROTOCOL.md) §3b. The Apex 5 is `k5` and `SetForceTrigger` is its family, so
    the SDK never offers `K6TriggerMode.Local`'s autonomous effects here; what an Apex 5 does with
    83–87 is unverified. Nothing here sends 83–87 to an Apex 5 by default; `tools/flydigi_cmd.py`'s
    `k6mode` and `k6realtime` poke at it by hand.
  * **The wheel block (183..185)** — `m_fdg_macro_lunpan_struct_t {type, rev}`. `IsSupportWheel` is
    never set for the Apex 5. Keep carrying the bytes; build UI only for a pad that declares it.

## The CD2 charging dock

**Implemented and measured.** Measurements below used firmware **0.0.3.9**, charger type 0.
The desktop and CLI use the [CD2 catalog](../../flydigi/domain/cd2.py),
[frame codec](../../flydigi/codecs/cd2.py) and [picture sampler](../../flydigi/codecs/dock_picture.py).
The [driver](../../flydigi/drivers/dock.py) checks the selected UID under the claim before
dispatch and after readback. The [transport](../../flydigi/charger.py) owns the packet stream.
The driver changes were tested with simulated docks.

The Vader 4's older dock is a different, unmeasured device. This section does not describe it and
it must not be assumed to speak the `cd2` protocol —
see [CD2 identity validation](#cd2-identity-validation).

### USB identity

`37d7:6001`, one interface, HID, two 64-byte interrupt endpoints, a 34-byte report descriptor
declaring one 64-byte input and one 64-byte output report under usage page `0xffa0` and **no
report ids at all**. So the leading byte of a write is `0x00` where the pad's is `0x03`, and a
reply carries no report-id byte.

**Vendor-id-only matching is ambiguous.** Vendor `37d7` and a descriptor beginning `06 a0 ff`
describe both the pad and dock. A vendor-only `find_device` therefore selects the dock when its node
sorts first; this is reproduced with the pad asleep, when it leaves the USB bus. Flydigi's device
family rule resolves the ambiguity:
the product id's top nibble is the device family — `2` controller, `6` charger, `1` cooler — and
each of Flydigi's three `HidManager`s tests it, though only the charger's tests it alone:
`ChargerHidManager` is vendor plus `pid >> 12 == 6` and nothing else, `ControllerHidManager` adds
a usage-page test and a `pid >> 8 != 8` clause that the nibble already makes unreachable, and
`CoolerHidManager` masks the top *byte*, `pid & 0xff00 == 0x1000`. `flydigi/device.py:FAMILY_*`.

**Measured framing safeguard: the dock ignores pad-framed packets.** A heartbeat sent with report
id `0x03` instead of `0x00` shifts the magic
by one byte and drew no reply, twice, at two packet widths, with a correctly-framed control
either side that answered every time.

### Framing

Same `5a a5` envelope as the pad, with one asymmetry that is easy to get backwards:

```
request   [0] 0x00  [1] 0x5A  [2] 0xA5  [3] cmd  [4] len  [5..] payload
          checksum at [3 + len], the 8-bit sum over [3, 3 + len)
reply     [0] 0x5A  [1] 0xA5  [2] cmd  [3] len  [4..] payload
          checksum at [2 + len], over [2, 2 + len)
```

`len` counts bytes `[3]` and `[4]` themselves, so it is `2 + len(payload)`. The reply checksum
position was verified against every read this project makes — heartbeat, uid, nickname, LED
config and the unsolicited status report — and predicted the byte the dock actually sent in all
five cases. The one exception seen is the command-97 ack, which puts it at `[3 + len]`.
The Windows SDK matches the command byte. Web Space Station checks both checksum positions.
OpenFlydigi checks the lighting acknowledgements and confirms the header by reading it back.

Measured: **a short output report is accepted.** 32-, 64- and 65-byte writes of the same
heartbeat drew identical replies, so Linux hidraw not zero-padding the way hidapi-on-Windows
does costs nothing.

Commands: heartbeat **1**, read nickname **2**, read uid **4**, sleep-when-charging **17**,
lighting sync **18**, close-with-system **19**, read LED config **20**, RGB write start/pack
**22**/**23**, write nickname **24**, power display **25**, LED write start/pack **97**/**98**,
reset mapping **175**, firmware upgrade mode **224**, write device type **254**. The last three
are transcribed and deliberately unwrapped: Space Station's own "restore defaults" does not send
175 (it re-uploads the shipped default file), and 224 and 254 are one-way trips on a device with
no documented recovery.

Flydigi's own `UpdateNicknameCommand` writes its checksum at a fixed index `[6]` rather than
`[3 + len]`, so it corrupts any nickname longer than one character. `charger.write_nickname`
implements the corrected packet and `tools/flydigi-devices name` exposes it for docks. The write has
not been sent to dock hardware, so read-back behavior for a set name remains unverified.

### LED frame protocol

The dock uses the same host-generated-frame architecture as
[the pad's lighting](../../flydigi/lighting.py): the host computes every frame and uploads them,
and the mode byte only records which effect produced the data.

Hardware evidence:

  * A config with the header for `Breath` — correct mode, colour, brightness and interval, all
    of which read back correctly — and **`frameCount: 0`** did not breathe. The dock kept
    playing its previous animation's leftovers: fragments of the old effect, then a travelling
    band of wrong colours, then flat white. The band is the giveaway. Frame memory is not
    cleared by a config write, so with no valid frame count the dock walks those bytes at
    offsets that are not multiples of three, rotating every RGB triple into its neighbour's
    channels. **The frame count in the header must match the frames actually sent.**
  * The same mode with its 40 computed frames played correctly, and a `Pulse` written with its
    50 frames was indistinguishable from the animation the dock had before anything here touched
    it. Side by side against Space Station's own `Breath`, at identical parameters, there was no
    visible difference; changing only the colour changed only the colour, which is what rules out
    the upload having silently done nothing.

**162 LEDs** in a wedge — 16 rows of 14, 15, 16, 15, 14, 13 … down to 3.

The write is `ConfigParser.ParseFrameLedConfigToArray` and its field order is **not** the read's:

```
write (97/98)   frameCount, period, brightness, mode, direction, useColorCount,
                then palette RGB triples, then every frame's 162 RGB triples
read  (20)      mode, brightness, period, direction, useColorCount, then palette
```

A read never returns frames, so what the dock is playing cannot be recovered from it — only the
header. `useColorCount` is a field of its own rather than the palette's length, and Flydigi's own
preset table has the two disagreeing in both directions, which is itself evidence the dock does
not use the byte to locate the frame data.

**Packet-count divergence from the Windows SDK.** The SDK advertises `len // 50 + 1` packs while sending
`ceil(len / 50)`; the two agree unless the blob divides by 50 exactly, and there they promise the
dock a pack they never send. OpenFlydigi and Web Space Station send the actual count. A custom
animation of four frames is 1950 bytes, 39 packs against an advertised 40.

Every pack waits for its own ack. There is no inter-packet delay anywhere in Flydigi's stack and
no blind streaming either. A fifty-frame effect is 24,306 bytes, 487 packets, about five seconds.

### Generated effects and geometry

The effect generators are reference transcriptions from Space Station's `useLedEffectRenderer`.
Two reference behaviors are intentionally preserved: the HSL conversion uses
`q = l + s - l*s` unconditionally where the usual formula branches below mid-lightness (every
call site passes lightness 0.5, where they agree), and the breath stepper takes the frame
interval and ignores it, so a breath's step size does not depend on its speed.

`ChargerLedType` has ten members — Close 0, Solid 1, Default 2, Custom 3, DiagonalFlow 4,
Breath 5, Gradient 6, WaveGradient 7, Rainbow 8, Pulse 9. Space Station's dropdown offers nine,
omitting Solid. Eight are computable here; `Default` is not, and `Custom` takes frames from the
caller. Frame counts: 50 for gradient, rainbow, wave-gradient, diagonal-flow and pulse; 1 for
close and solid; **2N for breath**, where N depends on the colour, because each step scales what
is left by `1 - step/50` and a darker colour reaches black sooner.

Direction is read by **rainbow and wave-gradient only**, and they do not even divide the same
way: rainbow uses row ÷ row-count and column ÷ row-length, wave-gradient uses the same two minus
one.

**Pulse and diagonal-flow do not use the LED positions anything else uses.** They build their own
lattice around whichever preview circle sits nearest the middle of a 450x420 box — that is
`point_115`, index 114, at 47.56% / 50.48%, i.e. (214.02, 212.016) — with a horizontal pitch of
width/20 and a vertical pitch of that times √3/2. This synthetic grid is transcribed from the
reference rather than derived from the dock geometry. Three LED-position sets are therefore in use:
`dock_picture.LED_PIXELS` is where a picture is sampled from, `dock_picture.wedge_centres` is where the
preview draws its circles, and this is a synthetic grid these two effects were written against.

### CD2 stock mappings

Space Station restores Default by uploading a complete animation with commands
97 and 98. [Web Space Station 5.0.3.12](https://space_station.flydigi.com/assets/vendor-dock-wBnczrDL.js)
maps each dock DeviceType (0–10) to an individual HTTPS asset. The
[CD2 catalog and decoder](../../flydigi/codecs/cd2_stock.py) pin each filename,
size, frame count, original SHA-256 and SHA-256 of the complete LED payload.
The Windows 4.2.3.1 files under
`Configs/Charger/cd2/default/default_mapping_<deviceType>.dat` match types
0–9 byte for byte. That installer lacks type 10.

Each file is one protobuf `ChargerMappingConfigBean`. Its `cfgId` and
title do not identify the edition. Only field 7 supplies the animation.

| Message | Fields |
|---|---|
| ChargerMappingConfigBean | cfgId 1, title 2, currentLedConfig 7, ledConfigOptions 8, advancedLedConfig 9 |
| ChargerLedConfig | mode 1, period 2, brightness 3, color[] 4, useColorCount 5, direction 6, frames[] 7 |
| FramedLedColor | brightness 1, colors[] 2 |
| Color | red 1, green 2, blue 3 |

Each frame holds 162 colors in LED order. Missing channels are zero and an
empty Color still occupies one LED. Frame brightness equals the header
brightness. Keep duplicates and black frames, preserve RGB bytes and encode
brightness once. Timing uses the measured CD2 unit of 20 ms. The web
serializer and the simulated dock transfers agree across 1,100 frames,
534,672 bytes and 10,698 data packets.

* Standard (0) uses 83 frames at 40 ms. The web editor's embedded fallback
  can reuse those frames with another period. It provides no evidence about
  the artwork on an unlisted edition.
* Skirk (3) uses 50 frames at 40 ms, brightness 50, direction 1 and two
  colors (`#5A09E6`, `#372EE6`). The exact Default header retains that palette.
* EVA Ayanami Rei (10) uses 200 frames at 20 ms and brightness 90.
  Every other file except Skirk uses brightness 100. Only Skirk has a palette.

Mode 2 requires the verified matching edition. Mode 3 preserves the chosen
RGB sequence and brightness with an empty palette and direction zero.
Command 20 reports only the header. The earlier Space Station Default
observation showed a Flydigi logo. There is no way to compare these files
with the frames a particular unit shipped with by reading its header.

### Picture and GIF sampling

**Implementation status.** `dock_picture.LED_PIXELS` and `dock_picture.sample_frame` implement backend
sampling; `gui/models/dock.py` implements framing and decoding; the Dock page exposes the
**Picture** section. It uses
**no `SwitchUsb`, no firmware console and no command 31** — mode `custom` down the ordinary config
path, which is why nothing about it is dangerous.

The architecture keeps image decoding in the GUI: `flydigi/` accepts colour arrays, while `gui/`
decodes with Qt and supplies 334x304 RGB888 frames.

**The sampler is a hard-coded table of 162 pixel coordinates, not a formula.** Space Station's
`$e` reads `data[y * width * 4 + x * 4]` out of the 334x304 crop canvas for each entry of a
`useState([{x: 48, y: 32}, …])` literal — nearest pixel, no averaging, no gamma, and `data[h+3]`
is never touched, so alpha is dropped and a transparent pixel is whatever was under it. That table
is transcribed into `dock_picture.LED_PIXELS` rather than generated, because it is not a lattice: the
column pitch alternates 18/20, the rows are centred alternately on 167 and 168, and row 2 is 2px
off mirror-symmetric. It is also inset — only the middle 276x238 of the canvas is ever read, so
about the outer 9% of what the user framed reaches no LED at all.

**The preview wedge is a second, unrelated grid**, and the two must not be confused.
`useLedEffectRenderer`'s SVG is a 450x420 box holding one outline path and 162 circles of radius
7.5, and *that* one is a clean lattice — `cy = 60 + 19·row`, `cx = 225 + 22·(col − (n−1)/2)`
reproduces every centre in their file exactly, which is why `dock_picture.wedge_centres` computes it
and a test checks the computation against the file. The two grids agree about topology and order
and disagree about margins: the wedge fills 73.3% x 67.9% of its box where the sampler fills
82.6% x 78.3% of its canvas. Deriving one from the other would move every sample inward by about
9% of the width.

Reference constraints verified against the bundle:

  * **There is no 200-frame decode cap.** The line is
    `var p = Math.min(n.tracks[0].frameCount, f); p = n.tracks[0].frameCount;` — `var`, not
    `const`, so the cap is silently overwritten on the next statement and every frame is decoded.
    200 bounds the *trim bar* only: the initial selection, its maximum width, and the toast. The
    wire's own ceiling is 255, the frame count being one byte, and `cd2.MAX_FRAMES` and
    `cd2.SAFE_FRAMES` are those two numbers kept apart.
  * **The in-modal and on-page previews use different timing.** The in-modal GIF preview ticks at
    `setInterval(fn, Y)` — the authored interval. The *on-page wireframe* preview, in
    `useLedEffectRenderer`, ticks at `20 * period`. Since the page writes
    `period = round(interval_ms / 10)`, their two previews of one animation run at 1x and 2x the
    same speed.

**One period unit is 20 ms; Space Station's writer uses the wrong divisor.** The DIY page writes
`Math.round(interval_ms / 10)`, while the wireframe preview replays at `20 × period`. Hardware
measurement resolves the conflict: an animation authored at 100 ms per frame and uploaded through
the reference path played at about 200 ms per frame. With `gui/models/dock.py` using the measured
**20 ms** unit (`PERIOD_MS`), a long real animation — the Bad Apple silhouettes — appeared
approximately the same as Space Station's output in a side-by-side comparison. The frame-time
control therefore steps in 20 ms units and has a ceiling of 255 × 20 = 5100 ms, not 2550 ms.

**Picture-path validation uses side-by-side output comparison.** The panel
is 162 LEDs on a staggered wedge whose rows run 16 down to 3, so nothing recognisable survives it by
construction and "is the picture legible" answers nothing. What a side-by-side does answer is
everything at once: a permuted LED order, a mistranscribed pixel in `LED_PIXELS`, a crop that framed
differently or a pace that drifted would each show as a visible difference against the reference,
and none did. This is the same validation standard used for Breath.

**Scope of the timing correction.** A still uses the reference `period: 1`. The eight computed
effects are unaffected: their periods are Space Station's own slider
values uploaded unaltered, so whatever the dock does with a `period` of 3 is what their Breath does
too — this changes the arithmetic that turns a *wanted* frame time into that byte, which only the
picture path performs.

**Crop stage.** A 640x320 stage with the 334x304 window cut out of its middle at (153, 8);
the picture is positioned in stage coordinates and dragged under the window; a zoom slider of 1..20
whole steps scaling by `0.95 + 0.05·value`, so 1.00x to 1.95x, and a zoom re-centres rather than
keeping the pan, matching the reference.

Their initial fit branches on `width < height` — width to 334 for a portrait, height to 304 for
everything else — so any landscape between square and 334:304 ≈ 1.0987 comes out *narrower* than
the window, a square photo at 304px in a 334px hole. **The resulting margin reaches no LED.**
The bare margin is at most 15px a side and the sampler's own columns run 30..306, so no LED lands
in it at any aspect ratio. `gui/models/dock.py` fills instead, which is their branch with the gap
closed, and also offers "Fit inside" and "Stretch" for explicit letterboxing and distortion.

Their trim bar is a hand-rolled pair of handles over a 590x36 filmstrip with both ends inclusive,
a minimum of one frame and a maximum of 200; this uses a `RangeSlider` over a filmstrip drawn as
one image, with the same bounds. Their frame interval is
`round((last.timestamp + last.duration) / (frames × 1000))` off the decoded track, which is the
mean whenever a GIF's frames run back to back; `_mean_delay` takes the mean of
`QImageReader.nextImageDelay()`, which is the same number by a different route, and deliberately
not the *longest* delay — a GIF that holds its final frame would otherwise play the whole
animation at the speed of its pause.

**Hardware status: exercised as an end-to-end picture path.** A real animation was uploaded and its
pace and sampled output were compared with Space Station's output as described above. Automated
tests separately verify the sampler pixels, the 162-LED wedge geometry, and conversion from a
picture to the transmitted config (`tests/test_charger.py`, `tests/test_cd2.py` and `tests/test_models.py`).

### Dock settings and unsolicited status

`cd2_sleep_when_charging` "Intelligent start" (17), `cd2_led_sync` "Lighting Sync" (18),
`cd2_close_with_system` "Close When Shutdown" (19), `cd2_show_animation_when_charging`
"Power Display" (25). Space Station's UI makes the first and last mutually exclusive, forcing one
off when the other goes on; nothing in the SDK enforces it, so nothing here does either.

Lighting sync is one enable byte and no host-side traffic moves lighting between the two devices,
so the pad and dock arrange it between themselves. Measured with sync on: the dock's stored
colour and brightness did not match the pad's, so whatever it syncs is not the stored config.

**The dock pushes an unsolicited report `239` about once a second** — the only thing it sends
without being asked. `ChargerProtocol.ParseData` singles it out and hands it to a raw-data
listener rather than treating it as an ack. `data[7]` is whether a controller is docked and
`data[8]` its battery. Measured with nothing in the dock: `data[7]` reads 0, which fits. The
battery byte has not been seen with a pad actually seated.

### Setting interactions

**"Intelligent start" turns the lighting off on both devices.** In the measured dock test,
with `sleep_when_charging` on, docking a pad takes the lighting down on the pad *and* on the dock
for as long as it sits there. That makes it exclusive in practice with the other two lighting
switches — `led_sync` has nothing to keep in step and `show_animation_when_charging` has nothing
to play, during exactly the window either of them is for.

Space Station forces `sleep_when_charging` and `show_animation_when_charging` apart in its UI,
matching the measured firmware interaction. `flydigi/charger.py` does not enforce mutual exclusion,
because doing so would change an unmentioned setting. The app displays precedence and the CLI
documents it in help. The app labels the option "Sleep while docked" to describe the measured
behavior.

**Resuming lighting after sleep.** In a CD2 smoke test, turning
`sleep_when_charging` on and then off restored sync on the Apex 5.
The Apex 6 Pro could briefly sync and then return to its configured
lighting effect. Toggling `show_animation_when_charging` off and on
restored the charging animation. For ordinary effects, toggling
`led_sync` restored sync. The charging animation worked independently
of `led_sync`. The base Apex 6 was unavailable. The test did not
establish which device caused the difference or a firmware version
boundary. Report 239 does not identify the seated controller.

**The dock's battery byte is a controller's charge on the controller's scale.** `charger.
describe_battery` reads it as 0..5 with 6 meaning charging, which is how command 1's battery
nibble is read for the pad itself. It has never been seen with a pad actually seated, so the scale
is inferred. Reporting the raw value would misrepresent the controller's 0..6 scale, particularly
the expected charging value 6.

### CD2 identity validation

`FlydigiChargerUtil.GetDeviceCodeById` returns the literal string `"cd2"` for any argument
whatsoever, and the `Charger` constructor hardcodes the same — so Flydigi's SDK drives anything
in the `0x6xxx` family as a CD2 without ever asking. `charger.require` asks. Two layers:

  * **It must answer `5a a5` at all.** All sixteen charger commands are built
    `isNewProtocol: true` and, unlike the controller SDK — which carries a legacy twin for 62 of
    its 80 commands — the charger SDK has no legacy dialect anywhere. A dock old enough to
    predate `5a a5` has nothing to answer with.
  * **The dock must be a CD2.** The original SDK lists types 0–4.
    The [Space Station dock catalog](https://space_station.flydigi.com/assets/vendor-dock-wBnczrDL.js)
    lists [types 0–10](../guides/controllers.md#cd2-charging-dock) and
    identifies `cd2` as `37d7:6001`. An unlisted type requires that verified
    USB identity and a valid heartbeat. Type 0 is standard, 255 is refused.

The product string is deliberately **not** a gate. `HID_NAME` does name the generation — this
dock reports `flydigi Flydigi CD2` — but whether all collaboration editions carry the same
string is unmeasured, and refusing a real CD2 over its artwork would be worse than the case being
guarded against. It goes in the refusal message instead.

`cfgId` is host bookkeeping and never reaches the wire: no charger command carries an index, and
the dock stores exactly one LED config. Two docks are told apart by uid — `flydigi-charger
--device`, the app's picker, or `registry.find`. Multi-dock behavior is covered by
`flydigi/mock/dock.py` but has not been hardware-verified.

### Pad dock setting and cooler scope

The pad carries one dock-related setting: `EnableDockSmartStop`, command **80** with sub-id
`[2]=16` and `[3]=enable`, in the legacy envelope rather than `5a a5`. There is no NewXInput
builder: the XInput and DInput classes are byte-identical, and a NewXInput controller is handed
the DInput one, so a request for this setting reaches any pad as a legacy packet. Space Station
never makes that request for a `k5` — `ReadHardwareFunctionStatus` sets `DockSmartStopUsable` for
`fp4` alone, and its NewXInput branch never sets the flag. Nothing here sends 80 sub 16, and what
an Apex 5 does with one is unverified.

`Category` is Unknown, Controller, Cooler, Keyboard, Mouse, Headset, Charger, and `bundle/` ships
`Flydigi.CoolerSdk.dll` and `Flydigi.KeyboardSdk.dll` alongside the charger's. There is no keyboard
repository; `CoolerRepository` exposes fan mode and speed, an accelerate level, smart mode, gear and
RGB lighting, a speed curve, auto-start and intelligent start/stop. No cooler is available to test
with, so none is driven.

## Firmware update: not implemented, and command 31 only for the screen chip

`SwitchToFirmwareUpgradeModeCommandFactory` is command **31**, `[4]=3, [5]=chipModule, [6]=crc`. It
puts **one named chip** into upgrade mode and only into it; what brings a chip back out is the
flashing protocol for that chip. `[5]` is `ChipModule`: ChipMain 0, ChipRf 1, ChipSi 2,
ChipScreen 4, ChipTrigger 5, ChipDongle 6, ChipAdc 7, ChipLed 8 — there is no 3. 31 is the
NewXInput id and sends the chip module alone; the same operation is **48** on legacy XInput, which
varies on `ChipType.{Telink, Wch}`, and **245** on DInput, which varies on
`ChipId.{WCH_582 = 130, WCH_547 = 71, WCH_571 = 113}`.

**The rule is: send 31 for `ChipScreen`, and for no other chip.** This project sends it as
step 2 of a picture upload: `screen_ota.CMD_SWITCH_USB = 31`, `CHIP_SCREEN = 4`, and
`enter_upgrade_mode` **takes no chip argument**, so no
other chip is reachable through it. The argument for that one case is in
[screen.md](../guides/screen.md).

What has no way back is aiming 31 at a program chip. The firmware console selects one updater per
`ChipType`, implemented in `FirmwareLibrary.dll`: `Megahunt` shells out to
`tool/mhtool/hid_boot_command.exe`,
`NearLink` to `tool/hsh_tool/BurnTool.exe`, `Jieli` runs the downloaded file itself with
`Process.Start` unless it is a `.ufw` (a managed `JieLiUpdater`), `Telink` is a managed HID updater
and `Wch` P/Invokes `CH375DLL64.dll`. `ChipType.Freq` is `OtaNewUpdater` — the screen, and the one
branch `flydigi/screen_ota.py` implements, restricted there to the picture region.

`GenerateControllerApex5` declares five of the eight `ChipModule` members across **four silicon
vendors**: ChipMain/Megahunt, ChipRf/NearLink, ChipScreen/Freq, ChipDongle/NearLink, ChipSi/Jieli.
Only `Freq` is implemented here, and only for pictures, so the other four modules would mean
reimplementing three third-party bootloader protocols with no recovery when wrong.
`GenerateControllerVader4` shares not one of those vendors: ChipMain/Telink, ChipDongle/Telink,
ChipAdc/Puya, ChipSi/Krly — four modules, three vendors. It multiplies per device as well as per
chip: four entry points call `SwitchToFirmwareUpgradeMode`, one in each of
`ControllerRepository`, `ChargerRepository`, `CoolerRepository`, and the firmware console —
times two pads with different silicon, times their dongles, times two dock generations.

**If a firmware update is genuinely needed, use real Windows hardware — not a VM.** Flashing drops
the device off USB and brings it back as a bootloader with a different identity, and that
re-enumeration is precisely where USB passthrough loses a device: mid-flash.

The Apex 5 declares `ChipSi`, so the START-for-8-seconds recovery in
[PROTOCOL.md](../../PROTOCOL.md) §8e applies to it. Space Station's SI-chip failure dialog
(`setting_firmware_update_si_failed_message`) reads: "If the controller behaves abnormally, hold the
START button (lower right of LOGO) for 8 seconds to restore controller function." It recovers
**one chip**, not the device.
