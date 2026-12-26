# Apex 5 screen

The Apex 5 uses a 160×80 screen. See [protocol section 8](../../PROTOCOL.md#8-the-screen)
for image encoding and wire formats. [Apex 6 uploads](../protocol/screen.md#screen-upload-compatibility-with-apex-5)
share the image codec and serial transport but use GPA6 for upgrade entry.

## Safety requirements

### Upload only over a wired connection

**Use a USB cable and disconnect other screen bootloaders.** The wireless
receiver cannot expose the serial port needed to finish an upload. Both
the desktop and CLI verify the cable and USB path before switching modes.
`--i-know` cannot bypass the check. Keep a copy of the image because the
controller cannot return it.

- **If detection times out before writing**, reconnect the cable to the
  same USB port. If the controller returns in normal mode, try another
  port or hub. If the bootloader appears, use explicit recovery.
- **For recovery**, verify the bootloader tty and replace `--device` with
  `--port PATH` on the matching model’s upload command. Both Apex
  generations use `ffaa:5555` and the bootloader cannot report the
  controller ID. Send the complete file again.
- **If the pad switched modes while wireless**, power-cycle it with its
  physical switch and reconnect by cable.

### Do not interrupt resource synchronization

Keep the cable connected and the controller powered throughout writing,
synchronization and restart. Allow about 15 seconds after the last write.
If the reset reply is lost, the screen may already be synchronizing.
Wait for the restart and check playback before attempting recovery.

### Serial uploads are limited to 255 frames

The picture count is one byte. HID and serial uploads reject more than 255
frames. For custom images the Apex 5 GUI takes the first 255 and warns
when the image reader reports more. It rejects oversized stock files.
The CLI validates the frame count, dimensions, header and interval before
switching modes. Only an [Apex 5 stock restore](#restore-the-apex-5-stock-animation)
can use interval zero. The [Apex 6 CLI and desktop](apex6.md#apex-6-screen-uploads)
reject animations over 150 frames.

### Command 242 is not a harmless screen test

Command 242 also floods the controller RGB LEDs. `test off` does not reliably
clear the state. Recovery requires a physical power cycle. Use the `test`
subcommand only on hardware that can be safely restarted.

## CLI reference

`tools/flydigi-screen` uses Pillow for `show`, `animate`, `convert`, and
`preview`. The AppImage includes Pillow. For native packages, see the
[optional package names](setup.md#optional-packages). The desktop screen
editor loads images with Qt. The CLI's `check` command uses only the backend.

| Subcommand | Behavior |
|---|---|
| `fetch-stock TYPE` | Print the path to a verified stock animation. Downloads it with `curl` if missing or invalid. Works without a controller. |
| `check FILE` | Decode and re-encode every frame of a `.bin` and compare bytes. |
| `preview FILE OUT.png` | Decode a `.bin` to a vertical frame sheet, or one frame with `--frame N`. |
| `convert IMAGE OUT.bin` | Convert offline with `--mode` set to `fill`, `fit` or `stretch`. |
| `status` | Read screen-related command-3 flags. |
| `on` / `off` | Set the always-on-display behavior through command 19/9. |
| `statusbar on` / `statusbar off` | Set the status-bar flag through command 19/8. |
| `test RRGGBB` / `test off` | Send command 242. Read the safety warning above. `--faithful` reproduces Flydigi's byte layout. |
| `probe` | Send only the HID-family start envelope for command 208. |
| `show IMAGE` | Upload the first source frame at a 100 ms frame interval. |
| `animate IMAGE` | Use one interval for all frames. The longest source delay wins, with a 100 ms fallback. Override with `--interval`. |
| `send FILE.bin` | Upload encoded frames unchanged at `--interval` or 100 ms. Use [stock restore timing](#restore-the-apex-5-stock-animation) to reproduce Space Station’s zero value. |

Controller-facing subcommands accept `--device SELECTOR` and `--wait`. The
selector can be a node path, UID or UID prefix, MAC address, or nickname.
`--wait` controls standalone HID commands and uploads using `--via hid`.
The default serial route ignores it, including for the initial connection
check and command 31.

The following options apply to `show`, `animate` and `send`.

| Option | Meaning |
|---|---|
| `--via serial` / `--via hid` | Upload backend. Serial is the default and the supported display path. |
| `--port PATH` | Use an already-switched bootloader tty. This skips the connection check and command 31. |
| `--restore-default` | Mark the supplied frames as the factory image on serial uploads. Ignored by `--via hid`. |
| `--dialect` | HID command envelope. Choose `new` (default), `a5` or `bare`. |
| `--i-know` | Legacy compatibility option. The cable check still applies. |

`show` and `animate` also accept `--mode` set to `fill`, `fit` or `stretch`.

## Serial upload path

The uploader validates the image before switching the pad into upgrade
mode. It refuses to start if a screen bootloader is already connected.
After switching, it waits five seconds, then looks for a single matching
`ttyACM*` or `ttyUSB*` at the original USB path for up to 30 seconds.

The wired controller can disappear as the serial port appears. A missing
reply to command 31 does not tell you whether the switch succeeded.
Wait for the result before attempting [recovery](#safety-requirements).
Explicit `--port` recovery skips the mode switch and discovery wait.
See [USB handover details](../../PROTOCOL.md#8-the-screen).

The tty normally appears as `root:dialout`. Before uploading, open **Setup**
and check the screen upload status for your pad. RPM and DEB install the rules.
With an AppImage or checkout, choose **Setup → Device access → Install (asks for
your password)** if offered. Reconnect the pad and choose **Check again**.
The checkout CLI equivalent is `tools/apex5-setup install-rules`.

If permission fails after the switch, correct the rules and retry with
`--port`. The uploader waits up to three seconds for each acknowledgement.
Before reset it can retry an unacknowledged packet up to three times.
A rejection or disconnect stops the upload. The app sends reset once and
never retries a whole upload automatically.

## Restore the Apex 5 stock animation

**Restoring replaces the stored animation.** The controller cannot export
it. OpenFlydigi ships no Flydigi artwork. Downloading and previewing an
animation leave the controller untouched.

1. Select the wired controller and open **Screen**.
2. Click **Pick stock animation…** and select the edition marked **This
   controller**. Verified local files open immediately. If the entry shows
   a download size, confirm **Download from Flydigi** to fetch and verify
   the file. To open a `.bin` stored elsewhere, use **Choose picture…**.
3. Check the preview and choose **Restore stock image**. The app sends the
   original frames with [Space Station’s restore flag and raw rate of zero](../../PROTOCOL.md#apex-5-stock-animation-timing).
   The preview uses 40 ms per frame. Actual playback speed with the stock
   rate has yet to be measured.

The desktop and CLI reuse files in `$XDG_DATA_HOME/openflydigi/screen/`
(usually `~/.local/share/openflydigi/screen/`) after checking size and
SHA-256. One standard file covers Apex 5, Apex 6 and Apex 6 Pro. For a
missing or invalid file, OpenFlydigi warns that it cannot guarantee the
safety of content from Flydigi. It uses `curl` over HTTPS with certificate
verification and rejects redirects. If verification fails, the previous
files stay in place.

| Apex 5 edition | Type | Source |
|---|---:|---|
| Standard | 128 | [Flydigi’s 137-frame download](https://space_station.flydigi.com/assets/default_screen_image_149-CKZaevgU.bin), identical to the Windows `128` file |
| EVA | 129 | Space Station for Windows |
| Wuchang | 133 | Space Station for Windows |
| Castorice | 134 | Space Station for Windows, 10 identical frames |
| Skirk · Void Star | 135 | Space Station for Windows |
| Dragon Ball Z | 136 | Space Station for Windows |

For the five special editions, OpenFlydigi requests the first 28 MiB of
[Space Station 4.2.3.1](https://tencent-android.cdn.flydigi.com/PC/SpaceStation4.0/Flydigi%20Space%20Station_setup_4.2.3.1.exe)
once and verifies all five animations before saving them. It never saves
or runs the installer. If you have Space Station on Windows, you can also copy
`Configs/Controller/k5/default/default_screen_image_<deviceType>.bin`
from its installation directory.

### Use another edition’s animation

Click **Pick stock animation…** and select any Apex 5 or Apex 6 edition, or
open a local `.bin` with **Choose picture…**. Both routes use the same
editor. A `.bin` contains only frames. OpenFlydigi compares its size and
SHA-256 with known factory images for the connected controller. Renaming a
file has no effect. The standard Apex 5, Apex 6 and Apex 6 Pro share one
factory image.

A matching image at the original framing shows **Factory timing**.
Another edition’s artwork, an unknown valid file or a changed crop is a
custom animation. Set the interval and click **Send to the pad**. Returning
to **Fill the screen** at minimum zoom restores factory timing for a
matching file.

### Restore from the CLI

Copy the selector from `list` and check the device type with `show`.
Replace `128` with that number. The download command prints the path to
use for `STOCK_FILE.bin`.

~~~bash
tools/flydigi-devices list --pads
tools/flydigi-devices show --device uid:YOUR_UID
tools/flydigi-screen fetch-stock 128
tools/flydigi-screen check STOCK_FILE.bin
~~~

To reproduce Space Station’s restore request, use both flags.
`--restore-default` marks the supplied frames as stock. `--interval 0` sends
the raw rate byte `0`. Omitting `--interval` uses the usual 100 ms per frame.
You can also specify a positive interval in milliseconds.

~~~bash
tools/flydigi-screen send STOCK_FILE.bin --device uid:YOUR_UID --restore-default --interval 0
~~~

Allow roughly two minutes for 137 frames on a typical handover. This is an
estimate from the [14-frame test](../../PROTOCOL.md#8d-the-serial-path--uart-ota-over-usb-cdc-the-route-that-drives-the-panel).
Keep the pad powered and connected through synchronization and restart.
For [recovery](#safety-requirements), retain both flags and replace
`--device uid:YOUR_UID` with the verified `--port`.

## GUI behavior

Preview shows the encoded frames. Wait for the crop and preview to finish
before sending. **Uploads cannot be cancelled once started.**

For custom animations, both models use **10–2500 ms per frame** in
10 ms steps. The editor shows the equivalent FPS. Preview and upload
use the same rounded interval. Halfway values round up, so 25 ms becomes
30 ms. The longest GIF frame delay sets the initial interval. Known
Flydigi animations start at 40 ms and files without timing information
otherwise start at 100 ms.

| Screen | Estimated upload time before final synchronization |
|---|---|
| Apex 5 | 5.5 seconds plus 0.8 seconds per frame |
| Apex 6 and Pro | 5.5 seconds plus 1.75 seconds per frame, based on the Pro |

The estimates assume a normal USB handover. Playback speed does not
change upload time.

## HID picture family

HID picture upload is unsupported on Apex 5. Hardware testing shows that
commands 208–211 acknowledge and echo without producing a visible picture. They
can still modify persistent status-bar metadata, and a 208/211 sequence can
replace stored metadata for a frame that was never sent. Use `--via hid` only
for protocol diagnostics.

`probe` sends command 208 without the later commit for a minimal envelope check.
Supported commands on this device use the `new` (`5A A5`) envelope.

## Display settings

Use `tools/flydigi-screen on` or `off` for the always-on display and
`tools/flydigi-screen statusbar on` or `off` for the status bar. The CLI
returns 1 if the controller does not confirm the requested setting.
Check `tools/flydigi-screen status` before retrying.
