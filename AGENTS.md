<!--
SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
SPDX-License-Identifier: MIT
-->

# Working on OpenFlydigi

Start at the Git checkout root. Check `git status -sb`, `git worktree list`
and recent commits before editing. Linked worktrees can contain different
device support. Keep unrelated changes and local notes out of commits.
Everything needed for routine development and tests is described here and in
the linked repository files. Check each file’s SPDX header. The factory
profile module and its generators have a separate license from most backend code.

## Find the relevant code

- [README](README.md) covers first setup. The [documentation index](docs/README.md) links guides and references.
  [PROGRESS](PROGRESS.md) separates hardware evidence from simulated support
  and lists open work. Check the implementation and tests for recent changes.
- `flydigi/` contains the Python backend. Keep it independent of Qt and
  `gui/`. Thin entry points live in `tools/`. Keep the existing SPDX headers
  and follow [the licensing boundaries](LICENSE) for new files.
- Follow the [architecture](docs/development/architecture.md) and
  [dependency checks](docs/development/testing.md#architecture-checks). Keep
  domain and codec code pure. CLI and Qt share application operations.
  Verify the original full identity on the claimed handle before effects.
  Keep behavior consistent within each [controller family](docs/development/controller-families.md).
  This covers Apex 5 with legacy Vader and Apex 6 and Pro with GPA6 Vader.
  Share policy and tests for common features. Document the hardware or
  firmware evidence for any differences and keep unverified capabilities gated.
  Register shipped commands and their launch dependencies in
  `flydigi/host/commands.py`. Keep file generation independent of probes and
  host changes. Exercise staged commands outside the checkout. Add tests to
  `ci/test-suites` and check new contracts with `ci/check-types`.
- [GUI guide](gui/README.md) covers PySide6 models, the device worker,
  Kirigami pages, QML bindings, scrolling and tests. Keep blocking device I/O
  off the GUI thread. Keep Qt focused on presentation, user input, pending
  UI state and delivery of results. Consume backend capabilities and submit
  operations on the reviewed target. Keep device claims, protocol selection,
  firmware gates, wire formats and recovery rules in the backend. Use GPA6
  consistently for that protocol. Preserve the selected device and profile
  across async operations. A late reply must never update a different pad.
- [Protocol](PROTOCOL.md) and [GPA6 reference](docs/protocol/gpa6.md)
  document wire formats and firmware gates. The [Apex 6 CLI guide](docs/reference/apex6-cli.md)
  covers backup, recovery and slot numbering. Use `tests/fake_pad.py`,
  `flydigi/mock/` and `tests/fixtures/` for hardware-free development.
- [xHaptics](docs/development/xhaptics.md) describes the Go audio renderer,
  Horizon UDP engine and desktop playback. The [Apex 6 Pro results](PROGRESS.md#apex-6-game-audio-synthesis)
  cover audio, rumble, Auto and recovery. The [Horizon effect audit](docs/research/horizon-effects.md)
  records the stock preset comparisons and replay instructions.

## Documentation

Use the [documentation index](docs/README.md) to find the owning page.
Keep packet layouts and measured findings in the CC0 protocol and research
directories. Check [REUSE.toml](REUSE.toml) before moving text between
directories. Update inbound links and run `reuse lint` after moves.

## Development and tests

Check which environment the project is using before installing anything.
The GUI and Qt tests can run directly on Linux or inside Distrobox. A box
can keep development packages off the host. Use matching builds of Qt,
PySide6, Kirigami, Kirigami Addons and the KDE desktop style in the same
environment. See [GUI setup](gui/README.md#runtime).

Run game detection and host integration checks on the host. A container's
view of devices, permissions and services can differ from the host's.
Routine tests use mock devices and a private D-Bus session.

- Run the [PR checks](docs/development/testing.md#pull-request-checks) from the
  checkout root. The required suites use synthetic game data and run scripts
  with their custom entry points. Use `tools/fetch-configs` for the separate
  [downloaded-data integration checks](docs/development/testing.md#downloaded-game-data).
- For UI changes, see [Qt tests](gui/README.md#tests) and [static
  checks](gui/README.md#static-checking). For audio changes, run the Go
  tests and vet in `xhaptics/`. Reference comparisons also need local
  research files, which are excluded from Git.
- Run `git diff --check` and inspect the final status.
- Before pushing a release tag, run [local firmware acceptance](docs/development/testing.md#local-firmware-acceptance)
  on the exact tag. Keep the emulator suite out of CI. Never upload firmware,
  local test inputs or receipts.

### Mock desktop

For an interactive mock session, run this from the checkout in Bash.

```bash
(
    demo=$(mktemp -d) || exit 1
    printf '%s\n' '{"hide_real":true,"devices":[{"kind":"pad","code":"k5"},{"kind":"dock"}]}' > "$demo/bus.json"
    XDG_CONFIG_HOME="$demo" XDG_CACHE_HOME="$demo/cache" FLYDIGI_MOCK_BUS="$demo/bus.json" python3 -m gui
)
```

The short mock-bus syntax also exposes real devices. Use the JSON form above
to hide them. Setup can still change host integration. Keep service installs,
udev changes and hardware writes separate from routine tests. For requested
hardware work, confirm the device selector and back up readable settings first.
Some Apex 6 changes persist immediately. Screen contents cannot be read back.

Do not commit vendor software, extracted files, captures, personal settings
or generated data. See [.gitignore](.gitignore) and the [local data
inventory](README.md#flydigi-content-not-shipped-by-this-repository).
