# Tests

Run from the checkout root on Linux. The scripts use simulated devices.
Some have custom entry points, so unittest discovery alone misses checks.
Use a writable runtime directory and cache. Local sockets and a private
D-Bus session must be allowed. The host helper tests need PyGObject
(Gio and GLib), `dbus-daemon`, `busctl` and `systemd-analyze`. Run the
[Qt tests](../../gui/README.md#tests) where the desktop dependencies are installed.

On a fresh checkout, [fetch the game data](../guides/gaming.md#fetch-game-data) first.

~~~bash
tools/fetch-configs
~~~

`test_daemon.py`, `test_games.py` and `test_prefs.py` require Flydigi's real
game list. The same command fetches rules for `test_forza.py`. If you set
`XDG_DATA_HOME`, use the same value for the download and the tests.

Run the backend scripts from the checkout root. The loop continues after
failures and returns a nonzero status if any script fails.

~~~bash
status=0
for t in tests/test_*.py; do
    case "$t" in
        tests/test_models.py|tests/test_qml.py|tests/test_shell.py|tests/test_apex6*_gui.py) continue ;;
    esac
    python3 "$t" || status=1
done
test "$status" -eq 0
~~~

Run the [Qt scripts](../../gui/README.md#tests) separately if they use a different
environment. If all dependencies are available together, omit the `case`
block to run every Python script. Check for skips. Qt scripts can exit
successfully when PySide6 is missing. Some monitor checks skip without
local research extracts in `work/monitor/`.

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
