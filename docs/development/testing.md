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
| `models` | Headless model tests and the native controller GUI scripts |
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
license files, project metadata and CI changes. It builds `bin/xhaptics-render`
in the checkout and installs the tree under a temporary directory. The RPM, DEB
and AppImage builds, Arch VM tests and artifact uploads run on release tags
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

The Pro entry defaults to versions 25/110/10. SKU 150 on 9.0.6.8 and
SKU 152 on 9.0.4.1 use 22/19/10. Explicit `versions` and `features`
override these defaults. The mock models [observed motor replies](../research/apex6.md#native-engine-restoration-investigation)
for each combination. The generic `k6` entry retains synthetic behavior.
For Vader, use `FakeVader5(auto_advance=False)` and `run_tasks()` to
separate A2 or A7 acknowledgement from execution. The desktop mock
advances the tasks automatically. Mock profiles use synthetic data.
Use `tools/replay-vader5` for actual loader and button output checks.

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
