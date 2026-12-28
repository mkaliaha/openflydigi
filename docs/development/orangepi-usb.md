# Orange Pi PC 2 USB adapter

This is a temporary development setup for Apex 5 and Apex 6 Pro receivers in
XInput mode. Connect each to a USB-A host port on the Pi. Keep Ethernet and the
separate DC supply connected. Use a short data cable between the Pi's
Micro-USB OTG port and the gaming computer. The PC uses its normal USB
drivers. Ethernet is for administration.

Use `ds5` and `pass` for one selected controller. Both receivers can stay
plugged into the Pi. The PC sees only the selected one, including when
the other wakes up. If the selected receiver disappears from the Pi's USB
bus, the PC loses that device until the receiver comes back. The adapter
never switches to the other pad on its own.

| Mode | What the PC sees | What runs on the Pi |
|---|---|---|
| `ds5` | Sony 054c:0ce6, HID and four-channel USB playback | Configfs HID and UAC2, plus the OpenFlydigi relay under an ordinary account |
| `pass` | Flydigi 37d7:2501 or 37d7:2502 with XInput and two or three HID interfaces | libusb claims all interfaces of one receiver and forwards interrupt packets through Raw Gadget |
| `off` | No device from the Pi | The Pi releases its USB device controller and local drivers regain the receiver |

**Back up the active profile and settings before testing.** Read the
[controller guide](../reference/apex6-cli.md#back-up-and-restore) and record
the full selector from `tools/flydigi-devices list` while directly connected.
Use a trusted PC. Pass-through forwards the real vendor command channel
and the receiver's keyboard and mouse reports. Commands can change settings.
Avoid firmware updates, uploads and mode switches during configuration.
Switching simulates unplugging and reconnecting USB. Close the game first
if it scans controllers only at launch.

## Prepare a disposable run

Tested with Armbian Debian 13 arm64, Linux 6.18.70-current-sunxi64 and
Python 3.13. The board needs one available MUSB peripheral controller,
mounted configfs, HID gadget GET_REPORT support, UAC2 and Raw Gadget.
Check `ls /sys/class/udc` and `cat /sys/class/udc/*/function` before binding.
The function should be empty. Use the normal gadget lifecycle. Unbinding
the sunxi platform driver during bring-up caused a kernel oops on the test
board and a power cycle was needed.

On the Pi, install `python3-usb1` for pass-through and make sure
`libasound.so.2` is installed. Use a dedicated ordinary account with a
private primary group and access to input and audio devices. The launcher
lends that group access to the matching root-only vendor hidraw node during
DualSense mode and restores its permissions on exit. Existing udev
permissions take precedence. No persistent udev rule is installed.

From a trusted checkout on the development machine, set `PI` to the Pi's
SSH destination with root access. The following creates a fresh root-owned
copy in RAM and a short link for the first run after boot.

```bash
PI=root@orangepipc2
stage=$(ssh "$PI" 'mktemp -d /run/openflydigi-usb.XXXXXXXX') || exit 1
tar --exclude=__pycache__ -cf - flydigi tools/flydigi-ds5 experiments/usb_adapter |
  ssh "$PI" "chmod 755 '$stage' && tar --no-same-owner -C '$stage' -xf - &&
    ln -s '$stage/experiments/usb_adapter/switch.py' /run/openflydigi-pad"
```

On the Pi as root, find the receiver's port using `lsusb -t`. For example,
bus 8 port 1 corresponds to `8-1`. Set `WORKER` to the ordinary account,
`PORT` to the port and `PAD` to the full `uid:…` selector. The optional
`--motors` enables grip playback from the audio stream. Ordinary HID rumble
and trigger commands can still drive the controller without that flag.
For a neutral enumeration test with no controller client, run
`python3 -ISB "$stage/experiments/usb_adapter/gadget.py" --user "$WORKER"`
on the Pi with the stage path from above. Stop it with Ctrl+C before
starting either mode.

```bash
python3 -ISB /run/openflydigi-pad setup --user "$WORKER" --port "$PORT" --device "$PAD" --motors
python3 -ISB /run/openflydigi-pad ds5
python3 -ISB /run/openflydigi-pad status
journalctl -u openflydigi-usb-lab -n 25
python3 -ISB /run/openflydigi-pad pass
python3 -ISB /run/openflydigi-pad off
```

To leave two receivers connected, wake both pads and supply the second
port and selector together. Run only the mode you need after setup. Each
command selects the first pad unless you pass `--second`.

```bash
python3 -ISB /run/openflydigi-pad setup --user "$WORKER" --port "$PORT" --device "$PAD" \
    --second-port "$PORT2" --second-device "$PAD2" --motors
python3 -ISB /run/openflydigi-pad pass --second
python3 -ISB /run/openflydigi-pad ds5 --second
```

Use `pass` to configure the first controller from the PC, or `pass --second`
for the other. The PC cannot see the receiver configuration channel while
the Pi presents a DualSense.

Each mode starts a 45-minute transient service. Settings and staging
disappear at reboot. Both single-pad modes watch the selected port and USB
device number. They tear down the gadget on removal and start it again
after the receiver returns. Pass-through checks the receiver type and
descriptor layout. A same-model replacement on that port will also be
forwarded. The DualSense relay checks the controller UID before sending
effects. No pad profile is written during setup. If a cable gives repeated
enumeration errors, check for high-speed operation and try another cable.
Do not unload the platform driver.

## Optional two-pad experiment

The separate `dual` command starts two independent DualSense relays on
one composite gadget. Each pad has its own input, motion and HID output
reports. Only the first gets USB audio. When a receiver goes away its
interface stays attached with neutral input, so the other keeps working.
There is no dual receiver pass-through.

The PC 2's [MUSB controller](https://github.com/torvalds/linux/blob/master/drivers/usb/musb/musb_gadget_ep0.c)
has one USB device address. A hub with two independently addressed receivers
would need more. A composite device can expose both gamepad interfaces, but
has one shared vendor and product ID. Programs that identify pads solely by
USB device may see only one.

## Observations and limits

The physical test used Fedora, an Apex 6 Pro on 9.0.8.6, an Apex 5 on 7.0.4.5
and their wireless receivers. The [adapter sources](../../experiments/usb_adapter/) live outside
the shipped CLI. Run `python3 -B tests/test_usb_adapter.py` without a board.

* Fedora bound hid-playstation and snd-usb-audio in DualSense mode.
  The HID descriptor and four feature reports matched the existing
  [USB/IP implementation](dualsense.md) with a per-controller address.
  Both sticks, both triggers, buttons and motion reached the host. A two-second
  sample gave 504 reports without sequence gaps. This measures report cadence,
  not latency or the number of unique physical samples.
* UAC2 carries four 48 kHz signed 16-bit channels. A two-second marked
  stream delivered all 96,000 frames in a capture test. The feedback relay
  uses the rear channels. A separate short stereo test recorded non-neutral
  grip output with no dropped PCM after the resampler optimization.
  A short right-trigger command and release cleared both requested presets.
  These are transport and relay checks. Physical feel and games remain
  unverified. There is no working headset microphone or speaker route.
* In dual mode Fedora registered two hid-playstation gamepads with distinct
  feature reports. A simultaneous 75-second sample contained 18,747 reports
  from the Apex 6 Pro and 18,740 from the Apex 5 without sequence gaps.
  Six X presses on Apex 5 and five A presses on Apex 6 Pro each arrived
  only on the matching interface. Replugging Apex 6 left both interfaces
  attached. Apex 6 input recovered but motion stalled on the first test.
  The relay now retries the initial motion status query. Recovery with
  this change has been checked physically in single-pad mode only.
* With both receivers connected and only Apex 6 selected, unplugging its
  receiver removed the USB device from Fedora in both `ds5` and `pass`.
  Replugging restored the same identity without a mode command. In `ds5`,
  all three A presses and releases arrived and motion samples resumed.
  In `pass`, Fedora received one A press and release and OpenFlydigi read
  the controller's firmware and battery again.
* The PC-facing device uses high speed. The full-speed Apex 6 receiver's OUT
  endpoints 5 and 6 become 1 and 3. The XInput descriptor and interrupt
  intervals are adjusted too. The receiver itself keeps its original
  addresses. Fedora bound xpad and three usbhid interfaces. Three M1 taps
  mapped to A arrived as three BTN_SOUTH presses. The app's CLI read
  the same full controller identity, firmware and battery via the vendor
  interface. The local hidraw nodes return on the Pi after pass-through ends.
* The Apex 5 receiver kept its original endpoint addresses. Fedora bound
  xpad and two usbhid interfaces. Replugging Apex 5 in single-pad `ds5`
  restored its original DualSense identity, motion and all three A taps.
  In `pass`, the receiver reappeared on Fedora, then disappeared again on
  the Pi's USB bus after one complete A tap. The adapter followed the
  disconnect and recovered automatically. A second deliberate replug
  restored the same UID, firmware and battery readout. The event monitor
  caught an A release as the device opened and two complete taps after
  that. The cause of the earlier extra drop is unknown.
* Starting pass-through with the Apex 6 receiver asleep and waking it
  restored access without another command.
* Pass-through supports the two checked layouts and a limited set of
  control requests. An xpad short status response also appeared on direct
  attachment to the Pi. Software that assumes the original endpoint numbers
  or USB speed can behave differently. Windows, consoles, firmware tools,
  sustained gameplay and suspend/resume have not been validated.
  Linux describes [Raw Gadget](https://docs.kernel.org/usb/raw-gadget.html)
  as a debugging facility. Keep this mode for lab use.

## Separate ARM64 xHaptics test

The USB worker forwards game-supplied haptic audio. It does not launch
the [xHaptics renderer](xhaptics.md#voice-filtering). To check the board's
capacity independently, we ran an ARM64 build of the renderer and its
Silero state test with ONNX Runtime 1.22.0 while the USB service was active.
The benchmark used local audio files and sent no effects to the pad.

The test loop fed the live voice filter and balanced stereo grip processor
512 stereo frames at a time, paced at 48 kHz. Each 10.24-second clip
contained 320 inference windows. Speech used the ALSA speaker checks,
noise used the ALSA noise sample and the third clip used synthetic impacts.

| Clip | Mean inference | 95th percentile | Maximum | Missed 32 ms deadlines |
|---|---:|---:|---:|---:|
| Speech | 4.10 ms | 4.56 ms | 9.17 ms | 0 |
| Impacts | 4.17 ms | 4.62 ms | 11.18 ms | 0 |
| Noise | 4.32 ms | 4.74 ms | 12.89 ms | 0 |

Two of the 2,880 shorter stereo blocks finished late. The combined test
used about half of one CPU core. In separate offline renders, the strict
voice preset reduced the speech clip's RMS grip signal by 7.05 dB and
left the impact level unchanged. The noise clip produced no grip signal
in either render. These short tests do not establish sustained game or
PipeWire performance.
