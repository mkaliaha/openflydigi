# Run OpenFlydigi from source

You can run the controller tools directly from a checkout with Git and Python
3.9 or newer. The core CLI uses the standard library. The desktop adds Qt and
KDE libraries. Go is only needed if you choose to build the xHaptics renderer.
On a recent x86_64 desktop with FUSE, the [AppImage](setup.md#appimage)
includes the GUI dependencies and renderer. The checkout works without FUSE.

| What do you want to do? | Where to start |
|---|---|
| Try today's code or reproduce a bug at a particular commit | [Get the checkout](#get-the-checkout) |
| Use an immutable desktop or one with an older Qt | [Create a Fedora Distrobox](#immutable-desktops-and-distrobox) |
| Use your distro's own desktop libraries | [Install the GUI dependencies](#native-desktop-dependencies) |
| Set up controller access or add the app to the menu after launch | [First launch](#first-launch) |
| Use the CLI only | [List your controller](#list-your-controller) after cloning |

## Get the checkout

Run these commands in a terminal. They put the source in your home directory,
where a menu launcher or Distrobox can find it later.

~~~bash
git clone https://github.com/mkaliaha/openflydigi.git ~/openflydigi
cd ~/openflydigi
~~~

For the current default branch, continue with your desktop or CLI path above.
To test an exact revision, replace `COMMIT_SHA` with the hash from the commit or bug
report. The first command pins the checkout. The second prints the full hash
to include in your results.

~~~bash
git switch --detach COMMIT_SHA
git rev-parse HEAD
~~~

If the commit is only in a GitHub pull request, fetch its head first. For
example, `git fetch origin pull/123/head` fetches PR 123. You can then select
the requested hash, or use `git switch --detach FETCH_HEAD` to try its tip.
For an older revision, use the README shipped with that checkout for the
features it supports. If it contains the packaging scripts, you can also
[build its RPM, DEB or AppImage locally with Podman](../development/distribution.md).

## Immutable desktops and Distrobox

On desktops such as Fedora Kinoite, Distrobox can supply the whole GUI stack
from one Fedora release. Start in a **host terminal** with Distrobox and
rootless Podman available. Distrobox can also be installed in your home directory. [Install Distrobox](https://distrobox.it/#installation)

Create the box once.

~~~bash
distrobox create --name openflydigi --image registry.fedoraproject.org/fedora:45 \
    --additional-packages 'git python3-pyside6 kf6-kirigami kf6-kirigami-addons kf6-qqc2-desktop-style'
distrobox enter openflydigi
~~~

**Inside the box**, follow [Get the checkout](#get-the-checkout), or run
`cd ~/openflydigi` if you already cloned it on the host. Distrobox shares
your home directory and desktop session. Start the app from the checkout.

~~~bash
python3 -m gui
~~~

In the app, open **Setup → Desktop → Menu entry** and choose **Add** for later
launches. **Runs** shows the command that re-enters this box and opens this
checkout. Continue with [First launch](#first-launch). To return to the host
terminal after closing the app, type `exit`. [Distrobox setup and sharing](https://distrobox.it/usage/distrobox-create/)

The Setup page can install the rules on the host through Distrobox and manage
the host helper over your shared user session. Kernel modules and device access
belong to the host. If the controller is still missing after checking Setup, run
`cd ~/openflydigi` and `tools/flydigi-devices list` on the host first.
If the host can see the device, check whether its `/dev/hidraw*` node is
visible and accessible in the box. If your OS manages udev rules declaratively,
install the project's [72-flydigi-apex5.rules](../../udev/72-flydigi-apex5.rules)
through that mechanism and reconnect the device. The optional helper needs
Python with Gio on the host. [Host helper setup](setup.md#host-helper)

## Native desktop dependencies

Use your distribution's system Python, PySide6, Qt Quick, Kirigami 6, Kirigami
Addons (FormCard), and KDE Qt Quick Controls desktop style together. A PyPI
PySide6 wheel carries its own Qt and can fail to load the system's QML plugins.
Choose the command for your distro and run it once.

For optional downloads from Flydigi, install `curl` in the environment where
you run OpenFlydigi. Controller setup and local files work without it.

**Arch Linux** uses packages from its official repositories.

~~~bash
sudo pacman -Syu --needed pyside6 kirigami kirigami-addons qqc2-desktop-style
~~~

**Fedora 45**

~~~bash
sudo dnf install python3-pyside6 kf6-kirigami kf6-kirigami-addons kf6-qqc2-desktop-style
~~~

**openSUSE Leap 16.1 and Tumbleweed**

~~~bash
sudo zypper install python3-pyside6 kf6-kirigami-imports kirigami-addons6 \
    qt6-declarative-imports kf6-qqc2-desktop-style
~~~

**Debian 13 and Ubuntu 26.04 LTS** split Python bindings and QML modules into
separate packages. On Ubuntu these packages use Universe.

~~~bash
sudo apt update
sudo apt install python3-pyside6.qtgui python3-pyside6.qtwidgets python3-pyside6.qtqml \
    python3-pyside6.qtquick python3-pyside6.qtquickcontrols2 qml6-module-qtquick-controls \
    qml6-module-qtquick-dialogs qml6-module-qtquick-layouts qml6-module-qtquick-shapes \
    qml6-module-qtqml-workerscript qml6-module-org-kde-kirigami \
    qml6-module-org-kde-kirigamiaddons-formcard qml6-module-org-kde-desktop qt6-wayland
~~~

**Other distributions** can use the same components from their repositories.
If the distro has an older Kirigami or one of the modules is unavailable, the
[Fedora Distrobox](#immutable-desktops-and-distrobox) provides a complete set.

Launch the app from a terminal in your desktop session.

~~~bash
cd ~/openflydigi
python3 -m gui
~~~

When the window opens, follow [First launch](#first-launch). If Python reports
`No module named PySide6`, run the distro's Python outside any virtual environment. If Qt reports a missing
`org.kde` module, check the Kirigami, FormCard and desktop-style packages in
the environment you launched from.

## First launch

Connect the controller or receiver and wake the pad. Open **Devices** and
choose **Look again** to rescan. To try the interface without hardware, use
the [mock desktop example](../../AGENTS.md#mock-desktop).

- **Device permissions.** Open **Setup** and read the controller or dock access
  check. If it calls for udev rules, under **Device access** choose **Install
  (asks for your password)**. Authenticate, reconnect the device, and choose
  **Check again** on Setup. Then return to **Devices**.
- **Application menu.** Under **Setup → Desktop → Menu entry**, choose **Add**.
  **Runs** shows which checkout will open. If its entry is already installed,
  the button reads **Reinstall**. For a one-off test, you can keep launching
  the checkout from the terminal.
- **Automatic game detection.** If you want it, open **Setup → Host helper**
  and choose **Install** when offered. For Apex 6 Auto,
  [build the renderer](setup.md#build-the-renderer-from-a-checkout) first.
  **Game detection** starts or stops detection now. **Detect games at
  login** controls future sessions. [Host helper requirements](setup.md#host-helper)

## List your controller

For a CLI-only setup, connect the controller or receiver, wake the pad, and run
this from the checkout as your usual user.

~~~bash
tools/flydigi-devices list
~~~

Look for a row with the model, device path and UID. If it is missing or reports
a permission error, run `tools/apex5-setup check` and look for **Controller
access** or **Charging dock access**. If the device needs the project rules,
run `tools/apex5-setup install-rules` on the host, reconnect it, and list again.
Setup asks for administrator access for that step. Its helper, login, and
virtual DualSense checks cover optional features. [Device permissions](setup.md#base-requirements)

Without a controller, run `FLYDIGI_MOCK_BUS='pad=Desk' tools/flydigi-devices list`.
A row named `Desk` with the path `mock:pad0` confirms the checkout works.

## Optional features, updates and removal

- **CLI image conversion** uses Pillow. [Feature dependencies](setup.md#feature-specific-requirements)
- **Apex 6 xHaptics** needs a [renderer build](setup.md#build-the-renderer-from-a-checkout).
  Use `make -C xhaptics voice` for speech filtering or `make -C xhaptics`
  without it. Select the controller and choose **xHaptics → Downloads →
  Download shared presets (61 MB)**.
- **Game detection** uses a per-user copy of the host helper. For a quick
  commit test, opening the checkout directly keeps the existing helper and
  menu entry in place. To test a helper change, launch that revision and use
  **Setup → Host helper → Reinstall** to refresh your source helper. If your
  package manager owns the helper, use a separate test environment. [Host helper setup](setup.md#host-helper)

To return to current development after testing a commit, close the app and run
the following from the checkout. To revisit an earlier revision, use its hash
with `git switch --detach` instead. Rebuild the renderer and reinstall the
source helper if you use those features so they match the selected code.

~~~bash
git switch main
git pull --ff-only
~~~

To remove a source setup, open **Setup** in the app you ran from that checkout.
Turn off **Desktop → Start OpenFlydigi in the tray at login**. If you added
a launcher, choose **Desktop → Menu entry → Remove**. If you installed the
source helper, choose **Host helper → Remove helper** to stop detection and
remove the service. If the GUI is unavailable, the corresponding CLI commands
are `tools/apex5-setup disable`, `tools/apex5-setup remove-desktop` and
`tools/apex5-setup remove-unit`. If no one else needs the [local device rules](setup.md#removing-local-device-rules),
choose **Device access → Remove local rules…** or run `tools/apex5-setup remove-rules`.
Close the app before deleting the checkout.
To retire a dedicated box, exit it, then run `distrobox stop openflydigi` and `distrobox rm openflydigi` on the host.
Your saved profiles and downloaded game data are in your home directory.
If you switch to an RPM or DEB, [use the packaged rules](setup.md#updating-local-device-rules)
from the new app’s **Setup** page.
