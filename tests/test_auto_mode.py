#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""Exercise the daemon entry point, engine selection, restart and signal handling."""
import fcntl
import json
import os
from pathlib import Path
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
DAEMON = ROOT / "tools/flydigid"
THIS = Path(__file__).resolve()
sys.path.insert(0, str(ROOT))

from flydigi import prefs
from flydigi.runtime import engines, supervisor
from flydigi.storage import files


def with_second_engine():
    # An independent executable with no Apex 5 options or game data.
    engines.ENGINES["second"] = engines.Engine(
        lambda _args: [sys.executable, str(THIS), "second"])
    supervisor.RESTART_DELAY = 0.1
    supervisor.STOP_TIMEOUT = 0.5
    sys.argv = [str(DAEMON), *sys.argv[2:]]
    runpy.run_path(str(DAEMON), run_name="__main__")


def second_engine():
    with supervisor.stop_on_signal() as stopped:
        config = Path(os.environ["XDG_CONFIG_HOME"]) / "second-engine.txt"
        setting = config.read_text()
        if setting == "stuck":
            # The helper inherits the engine's lock and survives a signal to its parent.
            with config.open() as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"],
                                         pass_fds=(lock.fileno(),))
                print("second waiting for helper", flush=True)
                child.wait()
        print(f"second ready: {setting}", flush=True)
        stopped.wait()
    print("second released", flush=True)


def apex5_with_private_ports():
    """Run the regular engine and helpers without claiming a game's UDP port."""
    from flydigi import auto_apex5
    from flydigi.runtime import auto_output
    driver_argv = auto_output.driver_argv

    def private_port(game, route):
        argv = driver_argv(game, route)
        if route in ("telemetry", "bespoke"):
            argv += ["--port", "0"]
        return argv

    auto_output.driver_argv = private_port
    sys.argv.pop(1)
    auto_apex5.main()


class AutoModeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.log = self.directory / "daemon.log"
        self.catalog = self.directory / "openflydigi/gamelist.json"
        self.catalog.parent.mkdir()
        (self.directory / "second-engine.txt").write_text("private configuration")
        bus = self.directory / "bus.json"
        bus.write_text(json.dumps({"hide_real": True, "devices": [
            {"kind": "pad", "code": "k5"}, {"kind": "pad", "code": "k6"}]}))
        self.env = dict(os.environ, XDG_DATA_HOME=temp.name, XDG_CONFIG_HOME=temp.name,
                        FLYDIGI_MOCK_BUS=str(bus))

    def launch(self, *args):
        with self.log.open("w") as log:
            self.daemon = subprocess.Popen([sys.executable, *args], cwd=self.directory,
                                           stdout=log, stderr=subprocess.STDOUT, env=self.env)
        self.addCleanup(self.stop, self.daemon)

    @staticmethod
    def stop(proc):
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=20)

    def await_log(self, line, count=1):
        deadline = time.monotonic() + 8
        while self.log.read_text().count(line) < count:
            self.assertIsNone(self.daemon.poll(), self.log.read_text())
            self.assertLess(time.monotonic(), deadline, self.log.read_text())
            time.sleep(.025)

    def write_catalog(self, entries):
        files.write_atomic(self.catalog, json.dumps({"data": entries}).encode())

    def start_game(self, name, mapped=False):
        exe = self.directory / name
        if mapped:
            # A real mapping with the catalog basename lets the monitor find
            # this benign process through the same /proc lookup used for Wine.
            shutil.copy2(shutil.which("sleep"), exe)
        elif not exe.exists():
            exe.symlink_to(shutil.which("sleep"))
        proc = subprocess.Popen([exe, "60"])
        self.addCleanup(self.stop, proc)
        return proc

    def use_mixed_bus(self):
        Path(self.env["FLYDIGI_MOCK_BUS"]).write_text(json.dumps({"hide_real": True, "devices": [
            {"kind": "pad", "code": "f5", "nickname": "Vader"},
            {"kind": "pad", "code": "k5", "nickname": "Desk"},
            {"kind": "pad", "code": "k5", "nickname": "Couch"}]}))

    def test_single_pad_helper_selection(self):
        self.use_mixed_bus()
        name = f"pad-{self.directory.name}.exe"
        self.start_game(name, mapped=True)
        configs = self.catalog.parent / "configs"
        (configs / "monitor").mkdir(parents=True)
        (configs / "monitor" / (Path(name).stem + ".json")).write_text(
            json.dumps({"process_name": name, "vDefines": [{"name": "sample", "offset": [0]}], "vFilters": []}))
        shutil.copyfile(ROOT / "tests/fixtures/synthetic-forza.json", configs / "forza.json")
        settings = prefs.Prefs(str(self.directory / "openflydigi/games.json"))
        game = {"id": 1, "enGameName": "Test game", "processGameName": name,
                "modDownLoadUrl": "test"}
        settings.set_auto(game, True)
        for mod, primary, override, expected in (
                ("XGameMonitor.exe", None, None, "[monitor] controller: mock:pad1"),
                ("XGameMonitor.exe", "Vader", "Couch", "[monitor] controller: mock:pad2"),
                ("ForzaDualSense.exe", None, None, "[forza] controller: mock:pad1"),
                ("DSX", None, None, "[dsx] controller: mock:pad1"),
                ("DSX", "Couch", None, "[dsx] controller: mock:pad2"),
                ("DSX", "Vader", "Desk", "[dsx] controller: mock:pad1"),
                ("DSX", "Vader", None, "has no adaptive triggers"),
                ("DSX", "Desk", "Vader", "has no adaptive triggers"),
                ("DSX", "absent", None, "no controller matches 'absent'")):
            with self.subTest(mod=mod, primary=primary, override=override):
                settings.set_primary_pad(primary)
                settings.save()
                self.write_catalog([dict(game, modName=mod)])
                command = ((DAEMON, "--engine", "apex5") if mod == "XGameMonitor.exe"
                           else (THIS, "private-ports"))
                self.launch(*command, "--interval", "0.05",
                            *(["--device", override] if override else []))
                try:
                    self.await_log(expected)
                finally:
                    self.stop(self.daemon)
                if "controller: " not in expected:
                    self.assertNotIn("[dsx] controller:", self.log.read_text())

    def test_old_opt_out_survives_first_launch_and_cli_edits(self):
        name = f"upgrade-{self.directory.name}.exe"
        self.write_catalog([{"id": 42, "enGameName": "Upgrade", "processGameName": name,
                             "isVibration": True, "vibParams": "10,20,30,40"}])
        old = self.directory / "flydigi/games.json"
        files.write_atomic(old, b'{"games":{"42":{"auto":false}}}')
        self.start_game(name)
        self.launch(DAEMON, "--engine", "apex5", "--interval", "0.05")
        self.await_log("Upgrade: auto mode off")
        self.assertNotIn("applied for Upgrade", self.log.read_text())
        self.assertFalse(old.exists())
        subprocess.run([sys.executable, ROOT / "tools/flydigi-auto", "on", "Upgrade"],
                       env=self.env, cwd=self.directory, check=True, stdout=subprocess.PIPE)
        self.await_log("applied for Upgrade")
        self.assertFalse(old.exists())

    def test_running_engine_reloads_shared_catalog(self):
        unique = self.directory.name
        old_name, new_name, alias = (f"{stem}-{unique}.exe" for stem in ("old", "new", "alias"))
        first = {"id": 1, "enGameName": "Original", "processGameName": old_name,
                 "isVibration": True, "vibParams": "10,20,30,40"}
        added = dict(first, id=2, enGameName="Added", processGameName=new_name,
                     processGameNames=[alias])
        old_process = self.start_game(old_name)
        self.start_game(alias)
        renamed = dict(first, processGameName="renamed-" + old_name)
        renamed_process = self.start_game(renamed["processGameName"])
        self.write_catalog([first])
        self.launch(DAEMON, "--engine", "apex5", "--interval", "0.05")
        self.await_log("applied for Original")

        self.write_catalog([first, added])
        self.await_log("game list reloaded")
        invalid_updates = (b'{', b'{"data":{}}', b'{"data":[{"processGameNames":"bad"}]}',
                           json.dumps({"data": [dict(first, vibParamsRight=[1, 2])]}).encode())
        for count, invalid in enumerate(invalid_updates, 1):
            files.write_atomic(self.catalog, invalid)
            self.await_log("keeping previous game list", count=count)
        self.catalog.unlink()
        self.await_log("keeping previous game list", count=len(invalid_updates) + 1)
        self.assertNotIn("Original exited", self.log.read_text())

        # With the file missing, the last good index must still recognize
        # the alias and use the newly saved preference.
        settings = prefs.Prefs(str(self.directory / "openflydigi/games.json"))
        settings.set_auto(added, False)
        settings.save()
        self.await_log("preferences reloaded")
        self.stop(old_process)
        self.await_log("Original exited")
        self.await_log("Added: auto mode off")
        self.assertEqual(self.log.read_text().count("applied for Original"), 1)
        settings.set_auto(added, True)
        settings.save()
        self.await_log("applied for Added")

        self.write_catalog([renamed, dict(added, processGameNames=[])])
        self.await_log("Added exited")
        self.await_log("applied for Original", count=2)
        self.start_game(old_name)
        self.stop(renamed_process)
        self.await_log("Original exited", count=2)
        self.start_game(new_name)
        self.await_log("applied for Added", count=2)
        self.write_catalog([])
        self.await_log("Added exited", count=2)
        self.stop(self.daemon)
        output = self.log.read_text()
        self.assertEqual(output.count("applied for Original"), 2)
        self.assertEqual(output.count("started apex5"), 1)

    def test_existing_cli_applies_and_releases_an_apex5_bind(self):
        self.use_mixed_bus()
        process_name = f"openflydigi-{self.directory.name}.exe"
        self.write_catalog([{
            "id": 1, "enGameName": "Test game", "processGameName": process_name,
            "isVibration": True, "vibParams": "10,20,30,40"}])
        executable = self.directory / process_name
        wrapper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", str(executable)])
        self.addCleanup(self.stop, wrapper)
        game = self.start_game(process_name)
        self.launch(DAEMON, "--interval", "0.05", "--reassert", "0", "--device", "Vader")
        self.await_log("left=ok, right=ok", count=2)
        self.stop(game)
        self.await_log("triggers reset on")
        self.assertIsNone(wrapper.poll())

        self.start_game(process_name)
        self.await_log("left=ok, right=ok", count=4)
        self.daemon.send_signal(signal.SIGINT)
        self.assertEqual(self.daemon.wait(timeout=8), 0)
        output = self.log.read_text()
        self.assertEqual(output.count("triggers reset on"), 2)
        for pad in ("mock:pad1", "mock:pad2"):
            self.assertEqual(output.count(f"({pad}): left=ok, right=ok"), 2)
        self.assertNotIn("(mock:pad0)", output)

    def test_failed_catalog_restarts_independently(self):
        self.catalog.write_text("invalid Apex 5 catalog")
        self.launch(THIS, "with-second")
        self.await_log("second ready: private configuration")
        self.await_log("apex5 exited with status")
        self.catalog.write_text('{"data": []}')
        self.await_log("watching for 0 process names")
        self.daemon.terminate()
        self.assertEqual(self.daemon.wait(timeout=8), 0)
        output = self.log.read_text()
        self.assertEqual(output.count("second ready:"), 1)
        self.assertIn("second released", output)

    def test_select_only_the_second_engine(self):
        self.launch(THIS, "with-second", "--engine", "second", "--engine", "second")
        self.await_log("second ready: private configuration")
        self.daemon.terminate()
        self.assertEqual(self.daemon.wait(timeout=8), 0)
        output = self.log.read_text()
        self.assertEqual(output.count("started second"), 1)
        self.assertNotIn("started apex5", output)
        self.assertIn("second released", output)

    def test_stuck_engine_and_helper_release_their_lock(self):
        config = self.directory / "second-engine.txt"
        config.write_text("stuck")
        self.launch(THIS, "with-second", "--engine", "second")
        self.await_log("second waiting for helper")
        self.daemon.terminate()
        self.assertEqual(self.daemon.wait(timeout=8), 0)
        self.assertIn("killing its process group", self.log.read_text())
        deadline = time.monotonic() + 2
        with config.open() as lock:
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    self.assertLess(time.monotonic(), deadline, "helper still holds the lock")
                    time.sleep(.025)


if __name__ == "__main__":
    if sys.argv[1:2] == ["with-second"]:
        with_second_engine()
    elif sys.argv[1:2] == ["second"]:
        second_engine()
    elif sys.argv[1:2] == ["private-ports"]:
        apex5_with_private_ports()
    else:
        unittest.main()
