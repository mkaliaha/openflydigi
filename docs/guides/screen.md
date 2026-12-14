# Apex 5 screen

The Apex 5 uses a 160×80 screen. See [protocol section 8](../../PROTOCOL.md#8-the-screen)
for image encoding and wire formats. [Apex 6 uploads](../protocol/waveforms.md#screen-upload-compatibility-with-apex-5)
share the image codec and serial transport but use GPA6 for upgrade entry.

## Safety requirements

### Upload only over a wired connection

The supported serial upload is **wired only**. Over the dongle, command 31 can put
the screen controller into upgrade mode, but the bootloader's USB CDC interface
cannot appear through the wireless transport. The upload then waits for a tty
that will never arrive.

**Disconnect other screen bootloaders first.** Apex 5 uploads refuse to
send command 31 if any `ffaa:5555` tty is present. The uploader then waits
for a single matching tty at the selected USB device path. A tty on another
path stops the operation before any serial packets are sent.

**If the bootloader does not appear automatically**, wait for the timeout.
Unplug the Apex 5 USB cable and reconnect it to the same port. If the screen
bootloader appears, verify the tty and use explicit recovery below. If the
ordinary controller returns, try another USB port or hub. On one system a
CPU-connected path through a hub switched automatically when two chipset
ports did not switch within the normal wait.

**Keep the cable connected throughout writing and synchronization.** The
reconnect advice applies only to a timeout before the transfer starts.

For recovery, use `--port PATH` instead of `--device`. Both Apex generations
share the bootloader IDs. Verify the intended tty and choose the matching
model’s upload command. The uploader checks USB IDs and the open port’s USB
path. The screen image cannot be read back.

The GUI enables upload only for a wired connection and repeats the connection
check immediately before command 31. The second check covers a cable removed
after the action was enabled.

The CLI makes the same connection check. Apex 5 accepts the old
`--i-know` option for compatibility, but it no longer bypasses that check.
The explicit `--port` recovery path skips both the check and command 31.

If a pad was switched while wireless, power-cycle it with its physical switch
and reconnect by cable.

### Do not interrupt resource synchronization

After a successful write, allow approximately 15 seconds for resource
synchronization and automatic restart. Do not cut controller power during this
stage.

### Serial uploads are limited to 255 frames

The picture count is one byte. HID and serial uploads reject more than 255
frames. The Apex 5 GUI takes the first 255 and warns when the image reader
reports more. The CLI validates frame count, dimensions, header and a finite
positive interval before switching modes. The Apex 6 CLI and desktop reject
animations over 150 frames.

### Command 242 is not a harmless screen test

Command 242 also floods the controller RGB LEDs. `test off` does not reliably
clear the state; recovery requires a physical power cycle. Use the `test`
subcommand only on hardware that can be safely restarted.

## CLI reference

`tools/flydigi-screen` uses Pillow for `show`, `animate`, `convert`, and
`preview`. The AppImage includes Pillow. For native packages, see the
[optional package names](setup.md#optional-packages). The desktop screen
editor loads images with Qt. The CLI's `check` command uses only the backend.

| Subcommand | Behavior |
|---|---|
| `check FILE` | Decode and re-encode every frame of a `.bin` and compare bytes. |
| `preview FILE OUT.png` | Decode a `.bin` to a vertical frame sheet, or one frame with `--frame N`. |
| `convert IMAGE OUT.bin` | Convert offline with `--mode` set to `fill`, `fit` or `stretch`. |
| `status` | Read screen-related command-3 flags. |
| `on` / `off` | Set the always-on-display behavior through command 19/9. |
| `statusbar on` / `statusbar off` | Set the status-bar flag through command 19/8. |
| `test RRGGBB` / `test off` | Send command 242; see the safety warning above. `--faithful` reproduces Flydigi's byte layout. |
| `probe` | Send only the HID-family start envelope for command 208. |
| `show IMAGE` | Upload the first source frame at a 100 ms frame interval. |
| `animate IMAGE` | Use one interval for all frames. The longest source delay wins, with a 100 ms fallback. Override with `--interval`. |
| `send FILE.bin` | Upload encoded frames unchanged at `--interval` or 100 ms. Keep it at 255 frames or fewer. |

Controller-facing subcommands accept `--device SELECTOR` and `--wait`. The
selector can be a node path, UID or UID prefix, MAC address, or nickname.
`--wait` controls standalone HID commands and uploads using `--via hid`.
The default serial route ignores it, including for the initial connection
check and command 31.
`show`, `animate`, and `send` also accept:

| Option | Meaning |
|---|---|
| `--via serial` / `--via hid` | Upload backend. Serial is the default and the supported display path. |
| `--port PATH` | Use an already-switched bootloader tty. This skips the connection check and command 31. |
| `--restore-default` | Serial only: mark the supplied frames as the factory/default image. It does not locate the stock resource; pass `default_screen_image_<deviceType>.bin` explicitly. Ignored by `--via hid`. |
| `--dialect` | HID command envelope. Choose `new` (default), `a5` or `bare`. |
| `--i-know` | Legacy compatibility option. The cable check still applies. |

`show` and `animate` additionally accept `--mode` set to `fill`, `fit` or `stretch`. Pillow uses
Lanczos resampling; `flydigi.screen.fit` provides a dependency-free box-down /
nearest-up implementation for backend callers.

## Serial upload path

Both clients use `application.screens.upload_screen` and
`drivers.screens.ScreenTransport`. Explicit CLI recovery with `--port`
skips steps 1–4.

1. Validate the full picture. Claim the selected pad and check its identity,
   screen support, wired connection and USB path before dispatch.
2. Send command 31 to put the screen chip into upgrade mode.
3. Wait 5 seconds for the bootloader tty to initialize.
4. Look for one `ttyACM*` or `ttyUSB*` with the screen IDs and expected USB
   path in sysfs for up to 30 seconds.
5. Open the port with DTR and RTS asserted and exchange bootloader packets with
   an 18-second reply timeout.
6. Synchronize resources and restart.

The screen can switch even if command 31 receives no acknowledgement.
The wired HID device can disappear as the serial device takes its place.
A wireless receiver may appear with the same HID IDs. See the
[measured handover](../../PROTOCOL.md#8-the-screen).

The tty normally appears as `root:dialout`. Before uploading, open **Setup**
and check the screen upload status for your pad. RPM and DEB install the rules.
With an AppImage or checkout, choose **Setup → Device access → Install (asks for
your password)** if offered. Reconnect the pad and choose **Check again**.
The checkout CLI equivalent is `tools/apex5-setup install-rules`.

If permission fails after the pad has already switched, correct the rules and
retry with `--port` to avoid sending command 31 again.

`--restore-default` sets the bootloader's factory-image flag for the frames being
uploaded. It does not select or load the stock resource: restoring the shipped
picture requires explicitly sending `default_screen_image_<deviceType>.bin`
with this flag. The Apex 5 GUI leaves the flag false. The Apex 6 GUI sets it for
**Restore stock image**. The HID backend ignores it.

Frame interval fields differ between backends: HID stores `interval // 100`,
while serial stores `round(interval / 10)`; both clamp to one byte. Serial
updates the panel; HID picture upload is unsupported on Apex 5.

## GUI behavior

The Screen page estimates 25 seconds per Apex 5 frame. For Apex 6 it uses
5.5 seconds plus 1.75 seconds per frame, excluding final synchronization.
The page offers no cancellation once the transfer starts. Opening a picture
or GIF decodes its frames on the GUI thread. Fitting, encoding and preview
generation then run in the background. Upload remains disabled until the
encoded frame set matches the current crop and fit settings.

Each encoded frame is decoded back into the cached preview so the animation
shows the bytes the pad will receive rather than a separately scaled source.
The Apex 5 preview uses the selected 10–2550 ms interval. Apex 6 accepts
1–2500 ms and previews the rounded wire interval in 10 ms increments, with
a 10 ms minimum. See [the screen model](../../gui/models/screen.py).

Screen upload bypasses the worker's ordinary retry wrapper. Repeating a
multi-minute upload automatically would be unsafe when the first attempt has
already switched the pad into bootloader mode.

## HID picture family

HID picture upload is unsupported on Apex 5. Hardware testing shows that
commands 208-211 acknowledge and echo without producing a visible picture. They
can still modify persistent status-bar metadata, and a 208/211 sequence can
replace stored metadata for a frame that was never sent. Use `--via hid` only
for protocol diagnostics, not normal uploads.

`probe` sends command 208 without the later commit for a minimal envelope check.
Supported commands on this device use the `new` (`5A A5`) envelope.

## Display settings

- Command 19 subcommand 9 controls the always-on display. Its wire value is
  inverted relative to the English `OffScreen` name; the API exposes
  `set_always_on()` using user-facing meaning.
- Command 19 subcommand 8 controls the status bar and can restore a flag changed
  by HID-family diagnostics.
- Command 31 targets the screen upgrade path used here. The picture uploader
  never sends the program-chip upgrade type.

Tests are in `tests/test_screen.py` and `tests/test_screen_ota.py`; the OTA suite
uses `FakeScreenChip` from `tests/fake_pad.py`.
