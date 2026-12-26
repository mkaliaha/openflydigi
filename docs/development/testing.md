# Tests

Run from the checkout root on Linux. The scripts use simulated devices.
Some have custom entry points, so unittest discovery alone misses checks.
Use a writable runtime directory and cache. Local sockets and a private
D-Bus session must be allowed. The host helper tests need PyGObject
(Gio and GLib), `dbus-daemon`, `busctl` and `systemd-analyze`. Run the
[Qt tests](../../gui/README.md#tests) where the desktop dependencies are installed.

## Pull request checks

Every pull request to `main` gets a **PR checks** status. The baseline checks
whitespace in the PR's three-dot diff, runs REUSE and actionlint on the checkout,
and exercises stable, numbered beta and snapshot version selection. Markdown-only
PRs finish after the baseline. For other changes the workflow runs these Fedora 45
suites in parallel on GitHub's test merge commit.

| Suite | Coverage |
| --- | --- |
| `backend` | Each backend `tests/test_*.py` script, including mock controllers and the private D-Bus host helper |
| `models` | Headless model tests and the GPA6 controller GUI scripts |
| `shell` | Offscreen Kirigami window, navigation and worker integration |
| `qml` | QtQuickTest interaction tests |
| `audio`, `voice` | Go tests and vet, including Silero inference through Fedora's ONNX Runtime in the voice build |
| `stage` | Temporary native installation tree, launchers, renderer, desktop entry, udev rules, D-Bus activation and systemd user units |

The [suite inventory](../../ci/test-suites) assigns each script to one
suite. Run `python3 ci/test-suites.py` when adding tests. The backend job
also runs `ci/check-types` with mypy and checks dependency boundaries in
`tests/test_architecture.py`. Use `python3.9 -B ci/check-runtime.py` for
minimum-version imports and command help without Qt.
[Command checks](../../tests/test_cli.py) walk all parser leaves without
opening hardware. They also launch commands outside the checkout with an
isolated mock bus. [Legacy operation tests](../../tests/test_legacy_profiles.py)
simulate replacements and lost replies between individual packets.

Staging runs for packaging, shipped runtime or launcher changes, udev rules,
license files, project metadata and CI changes. The staging check builds its
renderer and installs the tree in temporary directories, preserving any local
voice-enabled build. The RPM, DEB and AppImage builds, Arch VM tests and
artifact uploads run on release tags
such as `v1.2.3` and `v1.2.3-beta.1`. To test packages for an open pull
request on demand, use [Build PR packages](distribution.md#build-pr-packages).
This manual run is independent of **PR checks**.

Run the same checks from a fresh clone with an up-to-date `origin/main`.
The selector takes two revisions. It includes deleted paths and old names
when deciding whether a change needs staging.

~~~bash
ci/pr-suites origin/main HEAD
ci/run-lint origin/main HEAD
ci/run-suite backend
ci/run-suite models
ci/run-suite shell
ci/run-suite qml
ci/run-suite audio
ci/run-suite voice
ci/run-suite stage
~~~

`ci/fedora-deps NAME` installs the dependencies for `lint` or the named suite
inside a disposable x86_64 Fedora 45 container. For example, from a fresh clone
on a Fedora host with rootless Podman, run one suite with its CI dependencies.

~~~bash
podman run --rm -v "$PWD:/src:Z" -w /src registry.fedoraproject.org/fedora:45 \
    bash -ec 'ci/fedora-deps qml && ci/run-suite qml'
~~~

Register each new Python test script in [ci/test-suites](../../ci/test-suites).
Run `python3 ci/test-suites.py` to check assignment and references to
top-level `test_*` functions in each custom `main`. Keep unittest classes
on their existing runners. CI also runs `python -B ci/check-runtime.py`
on Python 3.9 for backend imports and packaged help. The Steam launch
wrapper uses a literal game name and has no help option.

[Privilege tests](../../tests/test_privilege.py) use a simulated vhci
endpoint, a private socketpair and an isolated Python subprocess.
[Mask tests](../../tests/test_pad_mask.py) restrict only temporary files.
[Setup tests](../../tests/test_setup.py) stub udev reloads. Staging uses
a fake `pkexec` to check the helper arguments, AppImage files and cancellation.
These checks do not exercise live Polkit, USB enumeration or hardware.
Root-owned CI containers drop to an unprivileged user for the backend,
staging and minimum-runtime launchers.

The Python suites get private XDG directories. Each Qt suite first loads the
required PySide6 bindings, QtTest, Kirigami, FormCard and KDE desktop style.
The backend runner invokes the scripts directly so their custom assertions run.
Two additional monitor cases need local research extracts in `work/monitor/`.

## GPA6 mock firmware

Use a private mock bus with `hide_real` enabled. This example selects
the Pro and Vader versions used for the [mapping replay](../research/vader5.md).

~~~json
{
  "hide_real": true,
  "devices": [
    {"code": "k6", "device_type": 150, "firmware": "9.0.8.6"},
    {"code": "f5", "dialect": "gpa6", "firmware": "7.2.2.8"}
  ]
}
~~~

All recognized Apex 6 editions default to versions 25/110/10 on
9.0.8.6 and 22/19/10 on 9.0.6.8 and 9.0.4.1. Explicit `versions` and
`features` override these defaults. The mock shares [observed motor replies](../research/apex6.md#native-engine-restoration-investigation)
across editions by firmware. The generic `k6` entry retains synthetic behavior.
To test an unlisted edition, supply a new `device_type` and set `usb_product`
to 9473 (`0x2501`) for `k5`, 9474 (`0x2502`) for `k6` or 9217 (`0x2401`)
for either `f5` driver. Docks use `type` and product 24577 (`0x6001`).
The mock leaves the product unset by default so tests can also exercise refusal.
On Vader 7.2.2.8 and Apex 6 firmware 9.0.8.6, use `auto_advance=False` and
`run_tasks()` to separate A2 or A7 acknowledgement from execution. The desktop mock
advances the tasks automatically. Mock profiles use synthetic data.
Use `tools/replay-vader5` for actual loader and button output checks.

## CD2 stock lighting

`python3 tests/test_dock_stock.py` uses synthetic mappings, a stub download
and simulated docks. `tests/qml/tst_dock.qml` exercises confirmation, preview
and Apply through the desktop worker. To also compare the eleven original
web files, keep them outside the checkout with their [pinned filenames](../../flydigi/codecs/cd2_stock.py)
and run `OFD_CD2_STOCK_DIR=/path/to/files python3 tests/test_dock_stock.py`.
This optional comparison requires no network or connected device.

## Local firmware acceptance

Run [the acceptance tool](../../tools/accept-firmware) on the candidate
commit and again on the exact local release tag before pushing it. This is
a maintainer check outside CI. No controller, desktop session, web modules
or downloads are needed during the run. Only test revisions you trust.

Use an isolated Python environment with Unicorn 2.1.4. Keep these four
main-chip images in ignored `work/firmware/` or supply a directory with
`--images PATH`. Symlinks to an existing local collection work. The
[image inventory](../../tools/firmware_acceptance/images.py) pins each
length and SHA-256. Do not add images or local reports to Git, packages,
workflow inputs or release assets.

| Local filename | Firmware | What runs on the emulated CPU |
|---|---|---|
| `f5-7154.bin` | [Vader 5 Pro 7.1.5.4](../protocol/profiles.md#vader-5-pro-firmware-replay) | Check packet destinations on all three simulated editions. Test onboard recording and playback, stale Save refusal, Apply, Save, fresh RAM reload and packed restore. |
| `f5-7228.bin` | [Vader 5 Pro 7.2.2.8](../research/vader5.md#reproduce) | GPA6 dispatcher, configuration tasks and mapping engine. Exercise discovery through a synthetic 2401 receiver, four-block edit, Save, C to X playback, reload and reviewed restore. |
| `k5-7045.bin` | [Apex 5 7.0.4.5](../protocol/profiles.md#apex-5-firmware-replay) | Check packet destinations on all six simulated editions. Test stale Save refusal, B to X, inline M1 playback after Save and reload, backup restore, grip binding and live reset on the standard edition. |
| `k6-9086.bin` | [Apex 6 family 9.0.8.6](../research/vader5.md#reproduce) | Mapping loader and playback, A1 configuration state, motor and waveform handlers. Exercise the Fusion session and M1 to X edit with synthetic base and Pro boards. |

Set up the environment once. The install step can use a locally available
wheel. The launcher runs Python in isolated mode, so use the environment's
interpreter directly.

~~~bash
python3 -m venv work/firmware/venv
work/firmware/venv/bin/python -m pip install unicorn==2.1.4
~~~

~~~bash
work/firmware/venv/bin/python tools/accept-firmware
work/firmware/venv/bin/python tools/accept-firmware --tag v1.2.3-beta.1
~~~

The first command tests committed `HEAD`. Use `--ref REV` to test another
commit. Replace the example tag with the local tag name. The launcher
archives its peeled commit into a temporary directory, including that
revision's checks, application and fixtures. It uses a private home and
an empty mock bus with physical discovery disabled. A missing suite,
invalid input, incomplete result, changed tag or failed check exits
nonzero. A revision must report all four pinned images and every required
check, including Apex 5, to pass the current launcher. No tags are created,
modified or pushed.

On success, compare the printed commit with the intended release commit.
The JSON receipt under `work/firmware-acceptance/` records the revision,
commit, tag object, interpreter and emulator versions, image hashes,
completed checks and desktop request counts. Keep this receipt local.
A later run does not reuse it.

### Desktop jobs on firmware

The required [GPA6 desktop check](../../tools/firmware_acceptance/desktop.py)
runs the same [worker jobs](../../flydigi/runtime/gpa6_sessions.py) as the
desktop on Apex 6, Apex 6 Pro and Vader 5 Pro. The configuration commands
execute in the pinned images. Apex uses seeded RAM and synthetic board
identity, UUID and format replies. Vader boots its dispatcher. Both use
in-memory storage and explicitly scheduled tasks. This check needs no Qt
session and does not measure USB latency.

Each board uses one connection and a private library. Jobs cover sleep
time, portable and full backups, settings, lighting and mapping restores,
Force write, switching in both directions and trigger edits.

| Acceptance case | Required result |
|---|---|
| Successful job | The result matches an independent download of all four RAM blocks. The firmware loads the mapping. Recovery files match the outgoing bytes. |
| Stale review or slot change during backup for a restore | No restore writes. |
| Lost lighting Commit reply during a two-step restore | Rollback restores both lighting and the earlier settings change. |
| Lost A0 or A4 Commit reply for a single edit | The worker stops. Reload shows the applied value. |
| M1 + Turbo + A during mapping upload | The editor aborts staging and preserves the on-pad remap. |

`desktop_requests` counts only the worker's reports. Opening the connection,
test setup, independent RAM reads and injected failures are excluded.
An unchanged backup takes four reports. Base and Pro run the same jobs on
9.0.8.6, first with a retained 46-byte XMUL 1.9 mapping and again with a
50-byte XMUL 1.10 mapping stored through the firmware. Both runs advertise
protocol 110. Request counts must match across models. Force write takes
six reports for either unchanged mapping. Mapping restore takes 19 or 20
respectively. Vader restores its 182-byte factory mapping in 28 reports.
See the [transaction details](gpa6-session.md#profile-backups-and-restores).

### Firmware coverage and limits

The [K6 catalog](../research/apex6.md#what-the-new-haptics-expose)
offered the same 9.0.8.6 main image across the listed editions.
The test supplies synthetic board flags, identities and RAM. It expects
trigger-only output with neutral grip columns on the base board and checks
linear grip samples on all four Pro editions. The Fusion exercise uses mock
RAM before the firmware loads and plays the edited bytes. A separate
[paired profile replay](../../tools/firmware_acceptance/gpa6_profiles.py)
runs the Apex handlers with base and Pro board flags and the Vader dispatcher
from boot. It compares all eight A0 fields, LGHT, XMUL, A2 and A7 before
and after their storage tasks, plus selected motor commands. The switch
test runs each image's status service and collects A1 at the transmit
queue. It verifies that the early A2 reply leaves the receive window open
and the queued A1 completes selection without polling. On both builds
the Factory Reset check verifies the early AF FF acknowledgement before
storage changes. This leaves radio pairing and restart timing untested. The test
also checks known refusals of runtime motor replay. It cannot establish
physical restoration. The [full GPA6 replay](../research/vader5.md)
runs as part of this check, without the optional web comparison.

The application stages lighting before mapping. The paired replay also
tests the reverse order. For each of 12 lighting inputs and three timing
edits on both builds, the two orders produced identical RAM, A1 status
and emulated storage after Save and a round trip through slot 2. Portable
restore reverted lighting and kept the changed sleep time. Full restore
reverted both. Each recovery package matched the four outgoing blocks.

The local receipt also requires [direct mock comparisons](../../tools/firmware_acceptance/parity.py).
Each GPA6 dispatcher and its mock receive matching requests, starting
from the same RAM. The comparisons cover replies, active bytes, deferred
storage, [483 original XMUL fixtures](../research/vader5.md#mapping-inventory)
and 448 additional Vader gyro inputs. Check both the stored bytes and
whether the mapping actually activates.
The [legacy checks](../../tools/firmware_acceptance/legacy_pad.py) exercise
UID and status between packets, changed slots, missing headers and a
replacement controller with a different simulated chip serial. Reproduce
a disagreement in the image before changing a mock expectation.

Board services, USB and radio delivery, button samples, storage and timing
are simulated. Check physical feel, reconnects and retained settings
separately on available controllers. A pass never enables a new model,
firmware build or write operation.

## Downloaded game data

The required tests use a small synthetic catalog and Forza rules in
`tests/fixtures/`. To exercise the same cases against Flydigi's data, run
the following from the checkout root with the same `XDG_DATA_HOME` throughout.

~~~bash
tools/fetch-configs
for test in daemon games prefs forza; do
    python3 "tests/test_$test.py" --real-data || exit 1
done
~~~

## Audio and hardware

Run the offline audio tests separately with Go 1.24 or newer. The first run
downloads Gonum unless it is already cached. No vendor files are needed.

~~~bash
make -C xhaptics test
~~~

For the optional voice filter, run `make -C xhaptics test-voice` with a C
compiler and ONNX Runtime installed. The target downloads the pinned Silero
model if needed, verifies its checksum and runs the tests and vet with the
`silero` build tag. Set `ONNXRUNTIME_LIB` to the shared library's full path
if it is outside the loader's search path.

With the local 5.0.2.12 engine and presets, the [Windows reference comparisons](../research/xhaptics.md#reproduce-the-comparisons)
also exercise the complete audio mix, including all 15 HPSS grip and trigger
combinations. These checks run offline on Fedora.

## Architecture checks

Run `python3 tests/test_architecture.py` from the checkout. It checks
imports inside functions as well as module imports. GUI type annotations
inside `TYPE_CHECKING` blocks are subject to layer checks and do not add
runtime edges. Run `ci/check-types` for the request, result, job, build,
session and host interfaces.

The [staging check](../../packaging/check-stage.py) runs outside the checkout
with an isolated home and real controllers hidden. It tests the installed
tool names, a settings change and subsequent read on one mock bus, a screen
codec round trip, renderer discovery and AppDir dispatch. The package
[test script](../../packaging/test-installed) also runs the installed Qt
launcher and loads its pages, checks the singleton and compares a live
D-Bus session record with the fallback on a second private bus. Run that
script only in the package test environment.

For timing investigations, use `python3 tests/bench_relay.py` on an idle
machine. Compare paired runs and inspect the longest gap under a burst.
[Deterministic playback](../../tests/test_playback_workload.py) and the
[renderer subprocess tests](../../tests/test_renderer.py) cover timing and
failure handling without depending on loaded-system wall-clock thresholds.
