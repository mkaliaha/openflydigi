# Distributing OpenFlydigi

The native x86_64 packages for Fedora 45, openSUSE Leap 16.1, openSUSE Tumbleweed,
Debian 13 and Ubuntu 26.04 LTS install the desktop,
CLI, hardware rules, D-Bus activation, systemd user units and the voice-enabled
renderer. Each desktop uses its distribution’s Qt and Kirigami packages. The
helper and desktop use the same installed runtime, so one transaction updates
both. Game detection remains a per-user choice.

The [command inventory](../../flydigi/host/commands.py) supplies native
launcher names, the AppImage command table and the scripts needed by
the source-installed daemon. Keep each daemon dependency in its
`requires` declaration. Source installations copy the renderer and speech
library when available. The AppImage bundles them and runs USB/IP host
actions with the host interpreter. Distribution recipes continue to
declare distribution-specific package names.

## Privileged operations

The same package includes `tools/privileged.py` as a private file under
`/usr/libexec/openflydigi`. The [user service](architecture.md#host-helper-api)
exposes no privileged operations. Source users run the
script from the checkout. The AppImage desktop runs each relay directly
from its existing FUSE mount using host Python. Quitting stops the relays
before the mount goes away. For authentication the app stages only
`privileged.py` and, for Setup, the fixed rule file in a temporary directory
accessible to host Python.

Native packages provide system-owned code and rules. A checkout and the
temporary AppImage copy are user-controlled. Approving a portable action
requires trusting that copy, including the code available while the prompt
is open. The script checks the exact bundled rule data before use. Update
`CURRENT_SHA256` when changing the shipped rules and review the list of
previously shipped copies accepted for migration or removal. The digest
cannot authenticate a user-writable script that contains it.

Run `ci/run-suite stage` after changing the command inventory. See
[architecture checks](testing.md#architecture-checks) for the distinction
between a simulated AppDir launch and the installed desktop checks.

## Fedora and openSUSE

On an x86_64 Linux host with Git and rootless Podman, build and test each target
from a full checkout. Each target has its own output directory.

~~~bash
for target in fedora45 leap16.1 tumbleweed; do
    packaging/rpm/build-rpm "$target" "dist/$target"
    packaging/rpm/test-rpm "$target" dist/"$target"/*.x86_64.rpm
done
~~~

The build exports the current commit, fetches Go modules using the committed
checksums, and downloads the pinned Silero model with SHA-256 verification.
It produces a binary RPM and a matching source RPM containing the inputs for
an offline rebuild with the target's build dependencies installed.

Fedora and Tumbleweed use their distribution's ONNX Runtime. Leap 16.1
ships a private copy of Microsoft's x86_64 CPU library beside the renderer.
The spec pins the archive and SHA-256, includes the upstream notices, and
records the bundled library version in the RPM. The Leap source RPM contains
the CPU binary archive, the matching ONNX Runtime source tree and the Eigen
revision used by that binary. The binary
RPM installs `SOURCES.md` alongside the package documentation with the exact
procedure for applying both upstream Eigen patches. Attach the matching source
RPM with each Leap binary. [ONNX Runtime release](https://github.com/microsoft/onnxruntime/releases/tag/v1.32.0)

The test installs the binary in a fresh container using only required
dependencies. It checks simulated controller discovery, the installed desktop
and its QML pages, D-Bus helper activation, and removal with user settings
present. The RPM and DEB tests use `gio launch` on the generated Autostart
entry and check that the tray icon starts with the window hidden.
A second phase installs the package’s recommendations and
suggestions, then checks speech filtering, image conversion and audio tool availability. To exercise an upgrade, pass two packages built for the
same target, older first.

~~~bash
packaging/rpm/test-rpm leap16.1 path/to/older.x86_64.rpm path/to/newer.x86_64.rpm
~~~

## Debian and Ubuntu

Build the amd64 packages on an x86_64 host with Git and rootless Podman.
Each command exports the current commit into a clean build directory.

~~~bash
packaging/debian/build-deb trixie dist/trixie
packaging/debian/test-deb trixie dist/trixie/*.deb

packaging/debian/build-deb resolute dist/resolute
packaging/debian/test-deb resolute dist/resolute/*.deb
~~~

Local builds produce a binary `.deb`, a Debian source control file (`.dsc`) and
its matching source tarball (`.tar.xz`). The tarball includes the verified
Silero model and pinned Go modules.

The release workflow uploads the `.deb` and a `-source.tar` containing both
source files. GitHub changes `~` to `.` in download names, so the workflow
uses the tag spelling for downloads and preserves the exact filenames inside
the archive. For example, `openflydigi_0.1.0-beta.2+deb13_amd64.deb` installs
as `0.1.0~beta.2+deb13`. The Ubuntu build uses `+ubuntu26.04`.

To rebuild offline in a matching builder with the build dependencies installed,
start in a clean directory with one source bundle. Skip the first command for
a local build. For beta 1's separate downloads, rename `.beta.1` to `~beta.1`
in the `.tar.xz` filename before running `dpkg-source`.

~~~bash
tar -xf openflydigi_*-source.tar
dpkg-source -x openflydigi_*.dsc source
cd source && dpkg-buildpackage -b -us -uc
~~~

The two packages use different ONNX Runtime ABIs. The Go wrapper compiles
against the distro's C headers, and the renderer loads the package providing
that library. The build runs the voice inference test against the same
runtime. The stock libraries on Debian 13 and Ubuntu 26.04 print
duplicate-schema messages when opening the Silero model. Inference and
resetting the model state passed on both releases with those messages present.

Each transaction test starts a clean container of the target distribution,
installs with APT recommendations disabled and exercises the CLI, D-Bus
helper and offscreen desktop, including compilation of every settings page.
It then installs the optional packages and checks the same features as the RPM tests. It checks that game detection starts disabled and that removal
preserves the user's settings. To test upgrading, give the two binaries from
the same suite in version order:

~~~bash
packaging/debian/test-deb trixie path/to/older.deb path/to/newer.deb
~~~

## Build PR packages

In **Actions → Build PR packages → Run workflow**, leave the workflow branch
on `main`, enter an open PR number and choose **All**, **AppImage**, **RPMs**
or **Debian/Ubuntu**. The GitHub CLI equivalent for just the AppImage is

~~~bash
gh workflow run build-pr.yml --ref main -f pr=14 -f target=AppImage
~~~

The run summary shows the PR head commit used by every selected job. This
works for forks and branches that predate the workflow. The build runs the
PR's own packaging scripts, so review them before starting a run. Use a new
run to build a later commit.

Download the tested packages from **Artifacts** on the run summary. These
are snapshots (`0~git…`) and sort below release versions. The manual run
uses read-only permissions and creates no release or tag.

## Release through GitHub

All three package workflows run automatically when you push a stable or numbered beta tag.
`v0.1.0-beta.1` builds version `0.1.0~beta.1`, and `v0.1.0` builds version
`0.1.0`. RPM and APT upgrade from beta 1 to beta 2 and then to stable.
A commit without a matching tag gets a `0~git…` snapshot version with its
commit count and hash.

To test a commit before tagging it, use the local Podman build and test commands
in this guide. Run [local firmware acceptance](testing.md#local-firmware-acceptance)
on the candidate, then on the local tag with `tools/accept-firmware --tag TAG`
using the prepared Python environment. Check the reported commit before
pushing. Keep firmware and receipts local. The package workflows do not run
this check.

After pushing the tag, open the **Fedora and openSUSE RPMs**, **Debian and Ubuntu
packages** and **AppImage** runs in GitHub Actions. Download and unpack each
target under **Artifacts** on its run summary. Attach the binaries and matching
source files to a draft GitHub Release for the tag, add the changelog to the
release body, and review the draft before publishing.

Users can open the Releases page from Setup or subscribe to GitHub's release
notifications. Users install the new binary with DNF, Zypper or APT. This workflow
requires no hosted package repository. [Release and upgrade instructions](../guides/setup.md#fedora-rpm)

## AppImage

We support FUSE-mounted launches only. The upstream loader's extraction
options remain available but unsupported. Direct users without FUSE to
[the source checkout](../guides/from-source.md#get-the-checkout).

On x86_64 Linux with Git and rootless Podman, build from the selected commit
and test the resulting file on Arch Linux. Keep one AppImage in the output directory.

~~~bash
packaging/appimage/build-appimage dist/appimage
packaging/appimage/test-appimage dist/appimage/*.AppImage
~~~

Release the executable AppImage with its matching `-source.tar.xz`,
`-dependencies.tar` and `.sha256` file. All four downloads use the tag spelling
without the leading `v`, such as `OpenFlydigi-0.1.0-beta.2.sha256`. Keep the
filenames unchanged so `sha256sum -c OpenFlydigi-*.sha256` works after download.
The project archive contains the
application, vendored Go modules and verified Silero model. The dependencies
archive includes the Debian source packages for the shipped files (including
Qt and KDE), the private ONNX Runtime and Eigen sources, and the static
loader’s sources, patches, linkable objects and libraries.

The Debian 13 builder verifies each exact source version and its archives,
then relinks the loader from the delivered objects and compares it with the
original build. The image includes the source manifest and rebuild instructions
under `usr/share/doc/openflydigi/`. Recipients can replace libraries in the
extracted AppDir and repack it with a modified runtime. The builder resolves
cross-theme Breeze artwork and checks every shipped icon link. An artifact
downloaded from Actions may need its executable bit restored. [Source and relinking instructions](../../packaging/appimage/SOURCES.md) · [User installation](../guides/setup.md#appimage)

The test uses Podman to boot a disposable Arch VM in QEMU. KVM is optional.
The guest receives the image on a read-only disk and has its own home, kernel,
systemd, D-Bus and a Polkit rule that authorizes the test user inside this VM.
It exercises a FUSE launch, the relay script in the same mount, a real
Qt window on Xvfb, every QML settings page and the Setup actions for
the menu entry, device rules and host helper. It opens the menu entry to
migrate a legacy login registration, then launches the generated Autostart
entry with detection off and on. It checks D-Bus activation and runs the
voice renderer from the persistent helper installation.
The guest tests USB/IP attachment without passing through a physical controller.
Check physical input, audio routing and haptic feedback on a desktop with the
controller connected.

## Testing another distribution

Reuse `packaging/stage.py` for the installed layout. Build with the target
distribution's package tools and check its Qt, Kirigami, ONNX Runtime and
PipeWire package names. Test the actual package in a clean container of that
release, including an upgrade from the previous package and removal with a
user profile present. A Distrobox shares home and session resources with the
host and is convenient for development.

Use a VM with a fresh KDE login to check the application menu, session-bus
activation through systemd, tray autostart with **Detect games at app launch**
both off and on, and audio-stream discovery. With USB passthrough, check
device access as a regular user after a reconnect. Validate timing-sensitive
haptics on a physical host. These
checks cover integration a headless container cannot exercise.
