#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Self-test for per-game auto-mode preferences and the setup checklist.

Tests route defaults against a small catalog and writes temporary preferences.
Use --real-data to check the downloaded catalog and its expected counts.

    python3 tests/test_prefs.py
"""
import fcntl
import json
import multiprocessing
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flydigi.host import environment, probes, templates
from flydigi import games, prefs  # noqa: E402
from flydigi.storage import files, preferences as store
from tests import game_data


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'}  {name}" + (f"  -- {detail}" if not ok else ""))
    return bool(ok)


def _pyside_here():
    """Whether this interpreter could start the UI. Not imported -- asked of a
    subprocess, because the backend's test run must stay Qt-free."""
    try:
        subprocess.run([sys.executable, "-c", "import PySide6"],
                       capture_output=True, timeout=60, check=True)
    except Exception:
        return False
    return True


def _write_first(path, game, locked, release):
    settings = prefs.Prefs(path)
    settings.set_auto(game, False)
    read = store.read

    def suspend_after_read(file):
        data = read(file)
        locked.set()
        if not release.wait(10):
            raise TimeoutError("second writer never arrived")
        return data

    with patch.object(store, "read", suspend_after_read):
        settings.save()


def _write_second(path, game, contended):
    settings = prefs.Prefs(path)
    settings.set_route(game, "vibration")
    flock = fcntl.flock

    def observe_lock(file, operation):
        try:
            flock(file, operation | fcntl.LOCK_NB)
        except BlockingIOError:
            contended.set()
        else:
            raise AssertionError("second writer did not contend on the first writer’s lock")
        flock(file, operation)

    with patch.object(fcntl, "flock", observe_lock):
        settings.save()


def _concurrent_updates(path, game):
    """Stop the first process after read until the second tries the same lock."""
    ctx = multiprocessing.get_context("spawn")
    locked, release, contended = ctx.Event(), ctx.Event(), ctx.Event()
    first = ctx.Process(target=_write_first, args=(path, game, locked, release))
    second = ctx.Process(target=_write_second, args=(path, game, contended))
    first.start()
    try:
        if not locked.wait(10):
            return False
        second.start()
        if not contended.wait(10):
            return False
        release.set()
        first.join(10)
        second.join(10)
        return first.exitcode == second.exitcode == 0
    finally:
        release.set()
        for child in (first, second):
            if child.is_alive():
                child.terminate()
                child.join()


def _exercise_storage(game):
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, "games.json")
        key = prefs.key(game)
        path.write_text(json.dumps({"games": {key: {"future": {"field": 1}}}, "other": 2}))
        merged = _concurrent_updates(path, game)
        data = json.loads(path.read_bytes())
        results.append(check("serialized writers merge independent fields on the same game",
                             merged and data["other"] == 2 and data["games"][key] ==
                             {"future": {"field": 1}, "auto": False, "route": "vibration"}))

        loaded = prefs.Prefs(path)
        old = path.read_bytes()
        loaded.set_auto(game, True)
        with patch.object(os, "fsync", side_effect=KeyboardInterrupt):
            try:
                loaded.save()
            except KeyboardInterrupt:
                pass
        results.append(check("interrupted sync neither publishes nor retains the attempted edit",
                             path.read_bytes() == old and not loaded.auto(game)
                             and set(os.listdir(tmp)) == {"games.json", "games.json.lock"}))

        path.write_text("{}")
        with patch.object(store, "MAX_PREFERENCES_SIZE", 128):
            loaded = prefs.Prefs(path)
            loaded.set_primary_pad("🎮" * 20)
            try:
                loaded.save()
            except OSError:
                pass
            results.append(check("oversized encoded updates preserve preferences and the prior snapshot",
                                 path.read_text() == "{}" and loaded.primary_pad() is None))
            path.write_text(" " * 127 + "{}")
            results.append(check("oversized input stops Auto", prefs.Prefs(path).error is not None))

        malformed = ['{"other": NaN}', '{"other": 1e9999}', '{"other": "\\ud800"}',
                     '{"other": {"a": 1, "a": 2}}', '{"other":' + "[" * 550 + "]" * 550 + "}"]
        for invalid in malformed:
            path.write_text(invalid)
            settings = prefs.Prefs(path)
            settings.set_auto(game, True)
            try:
                settings.save()
            except OSError:
                pass
            results.append(check("invalid JSON pauses Auto and prevents overwrite " + invalid[:28],
                                 settings.error and not settings.auto(game) and path.read_text() == invalid))

        for pipe in ("games.json", "games.json.lock"):
            with tempfile.TemporaryDirectory() as folder:
                os.mkfifo(Path(folder, pipe))
                completed = subprocess.run([sys.executable, "-B", "-c", """
from flydigi import prefs
import sys
settings = prefs.Prefs(sys.argv[1])
settings.set_primary_pad("uid:new")
try:
    settings.save()
except OSError:
    assert settings.primary_pad() is None
else:
    raise AssertionError("accepted FIFO")
""", str(Path(folder, "games.json"))], cwd=Path(__file__).resolve().parents[1],
                        capture_output=True, timeout=5)
                results.append(check("no blocking on a FIFO at " + pipe,
                                     completed.returncode == 0, completed.stderr))
    return results


def main():
    results = []
    real_data = game_data.use_real_data()
    all_games = game_data.game_list(real_data)
    multi = [g for g in all_games if prefs.has_choice(g)]

    # Single-route samples deliberately: the first vibration-tier game in the
    # list also offers PS5, which quietly made a fallback assertion vacuous.
    def only(route):
        return next(g for g in all_games if prefs.routes(g) == [route])

    vibration = only("vibration")
    monitor = only("monitor")

    # Multi-route detection. Eight of the nine pairs were `isPS5` beside
    # something else -- the choice Space Station calls MapMode. DualSense mode
    # is a global switch rather than a route now, so what is left is the one
    # game carrying two routes the daemon can actually take.
    results.append(check("one multi-route game", len(multi) == 1, f"got {len(multi)}"))
    results.append(check("every route offered is a real capability",
                         all(set(prefs.routes(g)) <= {games.tier(g), "vibration"}
                             for g in multi)))
    results.append(check("the tier is always the first route offered",
                         all(prefs.routes(g)[0] == games.tier(g) for g in all_games)))
    results.append(check("no game offers a ps5 route",
                         not any("ps5" in prefs.routes(g) for g in all_games)))
    # The flag itself is not thrown away: it is worth telling someone that a
    # game reads a DualSense directly, it is just not a per-game decision.
    aware = [g for g in all_games if games.ds5_aware(g)]
    results.append(check("the DualSense flag is still readable",
                         len(aware) == (23 if real_data else 1), f"{len(aware)} games"))
    results.append(check("a DualSense-only game has no route to take",
                         all(games.tier(g) == "unknown" for g in aware
                             if not g.get("isVibration") and not g.get("modDownLoadUrl"))))

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "games.json")

        # Route defaults: the pad-side route acts, the intrusive ones do not.
        p = prefs.Prefs(path)
        results.append(check("vibration is automatic by default", p.auto(vibration)))
        results.append(check("monitor is not automatic by default", not p.auto(monitor)))
        results.append(check("no default is an explicit choice",
                             not p.is_explicit(vibration)))

        # An override survives a round trip and outranks the default.
        p.set_auto(vibration, False)
        p.set_auto(monitor, True)
        p.save()
        p = prefs.Prefs(path)
        results.append(check("override off survives a reload", not p.auto(vibration)))
        results.append(check("override on survives a reload", p.auto(monitor)))
        results.append(check("override reads as explicit", p.is_explicit(vibration)))

        # Reset returns to the route default rather than to false.
        p.clear(vibration)
        results.append(check("reset restores the route default", p.auto(vibration)))
        results.append(check("reset clears explicitness", not p.is_explicit(vibration)))

        # Routes: unchanged for ordinary games, chosen for multi-route ones.
        results.append(check("route of a vibration game is its tier",
                             p.route(vibration) == "vibration", p.route(vibration)))
        game = multi[0]
        results.append(check("a multi-route game defaults to its tier",
                             p.route(game) == games.tier(game), p.route(game)))
        p.set_route(game, "vibration")
        results.append(check("choosing another route changes the route",
                             p.route(game) == "vibration", p.route(game)))

        bad = False
        try:
            p.set_route(game, "monitor")
        except ValueError:
            bad = True
        results.append(check("a route the game does not offer is refused", bad))

        # The auto default takes tier and route together, cautiously. A preset
        # the pad applies to itself may act unasked; spawning a process may not;
        # and picking a route from a dropdown may not grant either -- that is a
        # statement about how, not about whether.
        p.clear(game)
        results.append(check("the mod route does not act by default",
                             not p.auto(game), p.route(game)))
        p.set_route(game, "vibration")
        results.append(check("switching route does not turn auto on by itself",
                             not p.auto(game), p.route(game)))
        p.set_auto(game, True)
        results.append(check("an explicit yes still wins", p.auto(game)))
        # ...and the other direction still withdraws it, which is the case the
        # per-route default existed for.
        p.clear(vibration)
        results.append(check("a pad-side game acts by default",
                             p.auto(vibration)))
        p.data["games"][prefs.key(vibration)] = {"route": "vibration"}
        results.append(check("and keeps doing so on its own route",
                             p.auto(vibration)))

        # A stored route that the gamelist no longer offers is ignored, since
        # the list is refetched from Flydigi's API -- and since "ps5" was one of
        # them, every preference file written before this change carries one.
        p.data["games"][prefs.key(vibration)] = {"route": "ps5"}
        results.append(check("a route that vanished falls back to the tier",
                             p.route(vibration) == "vibration", p.route(vibration)))

        # Unknown fields written by a newer version are not dropped on save.
        p.save()
        with open(path) as fh:
            data = json.load(fh)
        data["games"][prefs.key(game)]["fromTheFuture"] = 42
        with open(path, "w") as fh:
            json.dump(data, fh)
        p = prefs.Prefs(path)
        p.set_auto(game, True)
        p.save()
        with open(path) as fh:
            kept = json.load(fh)["games"][prefs.key(game)]
        results.append(check("unknown fields survive a save",
                             kept.get("fromTheFuture") == 42, str(kept)))

        # The file shipped as an empty object before it had a schema.
        with open(path, "w") as fh:
            fh.write("{}")
        p = prefs.Prefs(path)
        results.append(check("an empty file loads as first-run",
                             p.auto(vibration) and not p.is_explicit(vibration)))

        # Corrupt content must not take the daemon down with it.
        with open(path, "w") as fh:
            fh.write("not json at all")
        p = prefs.Prefs(path)
        results.append(check("corrupt file pauses Auto until repaired",
                             p.error and not p.auto(vibration) and not p.auto(monitor)))

        p.set_primary_pad("uid:refused")
        try:
            p.save()
        except OSError:
            pass
        results.append(check("a corrupt file cannot be silently replaced",
                             Path(path).read_text() == "not json at all"
                             and p.primary_pad() is None))
        Path(path).write_text("{}")
        p = prefs.Prefs(path)

        # mtime drives the daemon's reload, so it has to move on save.
        missing = prefs.Prefs(os.path.join(tmp, "absent.json")).mtime()
        p.save()
        results.append(check("mtime is 0 before the file exists", missing == 0.0))
        results.append(check("mtime is set after a save", p.mtime() > 0))

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "games.json")
        a, b, c = (prefs.Prefs(path) for _ in range(3))
        a.set_auto(game, False)
        a.save()
        b.set_primary_pad("uid:kept")
        b.save()
        c.set_route(game, "vibration")
        c.save()
        saved = prefs.Prefs(path)
        results.append(check("stale writers only replace the requested field",
                             saved.is_explicit(game) and not saved.auto(game)
                             and saved.route(game) == "vibration"
                             and saved.primary_pad() == "uid:kept" and c.data == saved.data))
        old = Path(path).read_bytes()
        saved.set_auto(game, True)
        with patch("os.replace", side_effect=OSError("interrupted")):
            try:
                saved.save()
            except OSError:
                pass
        results.append(check("failed publication restores the snapshot and removes staging files",
                             not saved.auto(game) and Path(path).read_bytes() == old
                             and not (set(os.listdir(tmp)) - {"games.json", "games.json.lock"})))
        saved.set_primary_pad(None)
        saved.save()
        results.append(check("a later save does not retry an abandoned update",
                             not prefs.Prefs(path).auto(game)))
        # Race an atomic replacement between reading the bytes and the first poll.
        original_read = files.read

        def swap_during_load(file, **kwargs):
            before = original_read(file, **kwargs)
            replacement = file.with_suffix(".replacement")
            replacement.write_text("{}")
            os.replace(replacement, file)
            return before

        with patch.object(files, "read", swap_during_load):
            old_view = prefs.Prefs(path)
        results.append(check("a replacement during initial load forces a reload",
                             old_view.is_explicit(game) and old_view.changed()))
        results.append(check("a fresh read observes a stable file", not prefs.Prefs(path).changed()))
        for invalid in ('{"version":true}', '{"games":1}', '{"games":{"1":false}}', '{"games":{},"games":{}}',
                        '{"games":{"1":{"auto":"false"}}}', '{"primary_pad":123}'):
            Path(path).write_text(invalid)
            saved.set_auto(game, True)
            try:
                saved.save()
            except OSError:
                pass
            results.append(check("invalid preferences stay intact " + invalid,
                                 Path(path).read_text() == invalid))

    results.extend(_exercise_storage(game))

    # Setup: the rule comparison ignores comments, which is why the checklist
    # stopped reporting the live rules as stale over an added SPDX header.
    # REUSE-IgnoreStart -- the sample below is data, not this file's licence
    a = "# comment\nKERNEL==\"hidraw*\", TAG+=\"uaccess\"\n"
    b = "# SPDX-License-Identifier: CC0-1.0\n\nKERNEL==\"hidraw*\", TAG+=\"uaccess\"\n"
    # REUSE-IgnoreEnd
    results.append(check("rule comparison ignores comments",
                         templates.effective_rules(a) == templates.effective_rules(b)))
    results.append(check("rule comparison sees a real change",
                         templates.effective_rules(a) != templates.effective_rules(
                             a.replace("hidraw", "hidraw9"))))

    # The unit has to name the host interpreter and the daemon, since it runs
    # on the host while this may be imported from inside the container.
    unit = environment.registration_files()[environment.UNIT_PATH]
    interpreter = environment.host_python()
    results.append(check("unit runs the host interpreter", interpreter in unit,
                         interpreter))
    results.append(check("the interpreter it names actually exists",
                         os.path.exists(environment.host_path(interpreter)),
                         interpreter))
    results.append(check("unit points at flydigid", "tools/flydigid" in unit))
    results.append(check("unit starts at login when enabled",
                         "WantedBy=default.target" in unit))

    # The launcher is written into the shared home but run by the host's menu,
    # so from inside a container it has to re-enter that container by name.
    command = environment.desktop_exec()
    box = environment.container_name()

    def shell_words(command):
        # Decode a desktop string, then its quoted Exec argument and field codes.
        encoded = command.split("bash -lc ", 1)[1].replace("\\\\", "\\")
        script, = shlex.split(encoded.replace(r"\`", "`").replace(r"\$", "$"))
        return shlex.split(script.replace("%%", "%"))

    results.append(check("the launcher changes directory first",
                         shell_words(command)[:2] == ["cd", environment.ROOT], command))
    results.append(check("the launcher starts the app module",
                         command.endswith('-m gui"'), command))
    if box:
        results.append(check("inside a container it re-enters by name",
                             box in command and (
                                 "distrobox enter" in command
                                 or "toolbox run" in command), command))
    else:
        results.append(check("natively it just runs a shell",
                             command.startswith("bash -lc"), command))

    results.append(check("native launcher setup probes for PySide6",
                         probes.desktop_target_runs_the_app() is bool(
                             box or _pyside_here()), str(box)))

    # The entry records which box to re-enter at the moment it is written, so
    # what it names has to be checked, not just that a file is there.
    results.append(check("the box is read out of a distrobox Exec line",
                         templates.named_container(
                             'distrobox enter -n a-box -- bash -lc "x"') == "a-box"))
    results.append(check("and out of a toolbox one",
                         templates.named_container('toolbox run -c a-box bash -lc "x"')
                         == "a-box"))
    results.append(check("a native Exec line names no box",
                         templates.named_container('bash -lc "x"') is None))

    with tempfile.TemporaryDirectory() as tmp:
        real = environment.DESKTOP_PATH
        try:
            def entry_saying(line):
                environment.DESKTOP_PATH = os.path.join(tmp, "e.desktop")
                with open(environment.DESKTOP_PATH, "w") as fh:
                    fh.write(f"[Desktop Entry]\nExec={line}\n")

            entry_saying(command)
            results.append(check("an entry for this checkout counts as installed",
                                 probes.desktop_installed()))

            entry_saying('bash -lc "cd /somewhere/else && exec python3 -m gui"')
            results.append(check("an entry for another checkout does not",
                                 not probes.desktop_installed()))

            with patch.object(environment, "ROOT", os.path.join(tmp, """pad's "%f" $HOME `id` ; other""")):
                quoted = environment.desktop_exec()
                entry_saying(quoted)
                results.append(check("the checkout is one literal shell argument",
                                     shell_words(quoted) == ["cd", environment.ROOT, "&&", "exec",
                                                             "python3", "-m", "gui"]
                                     and "%%f" in quoted and probes.desktop_installed(), quoted))
            if environment.container_name():
                entry_saying(f'distrobox enter -n not-this-box -- {environment.shell_command()}')
                results.append(check("an entry naming another box does not",
                                     not probes.desktop_installed()))
        finally:
            environment.DESKTOP_PATH = real

    entry = templates.desktop_text(environment.desktop_exec(), environment.container_name())
    # Against `gui/main.py` itself rather than against a literal: the two names
    # have to agree or the window is not associated with its launcher, and a
    # test that spells the answer out passes happily while they drift apart.
    # Read as text, because this file is one of the ones that must not import Qt.
    with open(os.path.join(environment.ROOT, "gui", "main.py")) as fh:
        declared = re.search(r'setDesktopFileName\("([^"]+)"\)', fh.read())
    results.append(check("the entry is named to match setDesktopFileName",
                         declared is not None
                         and templates.DESKTOP_NAME == declared.group(1) + ".desktop"))
    results.append(check("the entry it replaces is not the one it installs",
                         environment.STALE_DESKTOP != environment.DESKTOP_PATH))
    results.append(check("the entry declares itself an application",
                         "Type=Application" in entry))
    results.append(check("the entry does not open a terminal",
                         "Terminal=false" in entry))

    print(f"\n{sum(results)}/{len(results)} passed")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
