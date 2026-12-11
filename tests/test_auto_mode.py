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

from flydigi import auto_engines, auto_mode


def with_second_engine():
    # An independent executable with no Apex 5 options or game data.
    auto_engines.ENGINES["second"] = auto_engines.Engine(
        lambda _args: [sys.executable, str(THIS), "second"])
    auto_mode.RESTART_DELAY = 0.1
    auto_mode.STOP_TIMEOUT = 0.5
    sys.argv = [str(DAEMON), *sys.argv[2:]]
    runpy.run_path(str(DAEMON), run_name="__main__")


def second_engine():
    with auto_mode.stop_on_signal() as stopped:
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

    def test_existing_cli_applies_and_releases_an_apex5_bind(self):
        process_name = f"openflydigi-{self.directory.name}.exe"
        self.catalog.write_text(json.dumps({"data": [{
            "id": 1, "enGameName": "Test game", "processGameName": process_name,
            "isVibration": True, "vibParams": "10,20,30,40"}]}))
        executable = self.directory / process_name
        executable.symlink_to(shutil.which("sleep"))
        wrapper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", str(executable)])
        self.addCleanup(self.stop, wrapper)
        game = subprocess.Popen([executable, "60"])
        self.addCleanup(self.stop, game)
        self.launch(DAEMON, "--interval", "0.05", "--reassert", "0", "--device", "ignored")
        self.await_log("left=ok, right=ok")
        self.stop(game)
        self.await_log("triggers reset on")
        self.assertIsNone(wrapper.poll())

        game = subprocess.Popen([executable, "60"])
        self.addCleanup(self.stop, game)
        self.await_log("left=ok, right=ok", count=2)
        self.daemon.send_signal(signal.SIGINT)
        self.assertEqual(self.daemon.wait(timeout=8), 0)
        self.assertEqual(self.log.read_text().count("triggers reset on"), 2)
        self.assertEqual(self.log.read_text().count("applied for Test game"), 2)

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
    else:
        unittest.main()
