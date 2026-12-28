#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop foundation against the GPA6 fake controller and real Qt models."""
from collections import deque
from contextlib import ExitStack
from dataclasses import replace
from functools import partial
import errno
from io import StringIO
import os
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="apex6-gui-config-")
_BUS = Path(os.environ["XDG_CONFIG_HOME"]) / "bus.json"
_BUS.write_text(json.dumps({"hide_real": True, "devices": [{"kind": "pad", "code": "k6"}]}))
os.environ["FLYDIGI_MOCK_BUS"] = str(_BUS)
try:
    from PySide6.QtCore import QCoreApplication, QSettings, QUrl
except ImportError:
    print("PySide6 not installed -- skipping Apex 6 GUI tests")
    sys.exit(0)

from flydigi import gpa6, identity
from flydigi.storage import vader5 as vader_packages
from flydigi.domain.vader5 import MappingRefused
from flydigi.storage import apex6 as apex_library
from flydigi.drivers import apex_profiles
from flydigi.codecs.gpa6 import actions, targets, blocks, inspection, layout as gpa6_layout, migration, profile as xmul
from flydigi.codecs.gpa6.profiles import ProfileConfig
from flydigi import ds5_session, dsmode, host_client, mock, prefs, registry, settings
from flydigi.application import legacy_profiles as profiles
from flydigi.cli import apex6 as apex_cli, settings as settings_cli, vader5 as vader_cli
from flydigi.cli.common import Context
from flydigi.codecs import legacy as legacy_codec
from flydigi.codecs.legacy import keys
from flydigi.codecs.legacy import layout
from flydigi.drivers import legacy_profiles
from flydigi.drivers.settings import GlobalSettings, LegacySettings, ProfileSettings
from flydigi.mock.apex6 import FakeApex6, FakeVader5
from gui.app import App
from gui.models.lighting import LightingModel
from gui.models.profile import ProfileModel
from gui.jobs.requests import Gpa6Job, LegacyReset
from flydigi.runtime.gpa6_jobs import Gpa6Request, Read, Switch
from flydigi.application.gpa6_profiles import EditorWrite
from flydigi.domain.devices import Driver
from gui.models.gpa6_buttons import SOURCES
from gui.models import gpa6_keyboard
from gui.worker import DeviceThread, DeviceWorker
from gui.jobs import reports
from gui.jobs.base import Completion, Progress
from tests.fake_pad import bind_worker
from tests.qml_harness import TestPad

QT = QCoreApplication.instance() or QCoreApplication([])


def until(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QT.processEvents()
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError("Timed out waiting for worker/model result")


def apex_job(operation):
    return Gpa6Job(Gpa6Request(Driver.APEX6, operation.baseline.uid, operation))


class MockBusTests(unittest.TestCase):
    def setUp(self):
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        directory = Path(contexts.enter_context(tempfile.TemporaryDirectory()))
        contexts.enter_context(patch.object(ds5_session, "_directory", return_value=directory / "relays"))
        contexts.enter_context(patch.object(host_client, "sessions", ds5_session.active_sessions))
        self.bus = directory / "bus.json"
        contexts.enter_context(patch.dict(os.environ, XDG_DATA_HOME=str(directory / "data")))
        contexts.enter_context(patch.dict(os.environ, {mock.ENV: str(self.bus)}))
        # The default preferences path is captured at import time. Each pair
        # of launches shares a real file, independent of the other cases.
        local_prefs = partial(prefs.Prefs, str(directory / "games.json"))
        contexts.enter_context(patch.object(prefs, "Prefs", local_prefs))
        self.desktop = QSettings(str(directory / "desktop.ini"), QSettings.IniFormat)
        contexts.enter_context(patch("gui.models.devices.QSettings", return_value=self.desktop))
        mock.reset()
        self.addCleanup(mock.reset)

    def configure(self, codes, present):
        devices = [dict(kind="pad", code=code, present=online)
                   for code, online in zip(codes, present)]
        self.bus.write_text(json.dumps({"hide_real": True, "devices": devices}))

    def launch(self):
        self.app = App()
        self.addCleanup(self.app.shutdown)
        self.app.start()
        until(lambda: self.app.device.connected and self.app.settings.loaded
              and self.app.profile.loaded and self.app.devices.count)

    def select(self, row, pad):
        self.app.devices.select(row)
        until(lambda: self.app.thread.worker.executor._ctrl is pad and self.app.device.connected
              and self.app.settings.loaded and self.app.profile.loaded
              and self.app.settings._target.uid == pad.uid)


class DeviceQueueTests(unittest.TestCase):
    def delayed(self):
        # Hold the queued values, not mutable model objects, and explicitly
        # choose delivery order. The production queue is serialized.
        port = DeviceWorker()
        port.submitted.disconnect(port._queue.execute)
        self.submissions = []
        port.submitted.connect(self.submissions.append)
        return port

    def test_selection_reentered_during_completion_cannot_receive_old_reports(self):
        for stop in (False, True):
            with self.subTest(stop=stop):
                port = self.delayed()
                port.load_profile(0)
                job, = self.submissions
                events = []
                port.profile_loaded.connect(
                    lambda *_: port.request_stop() if stop else port.select_pad("uid:" + "b" * 26))
                port.active_changed.connect(events.append)
                port.failed.connect(events.append)
                port.pad_unavailable.connect(lambda: events.append("unavailable"))
                port._complete(Completion(job, (
                    reports.PadUnavailable(), reports.ProfileLoaded(0, b"old", ""),
                    reports.ActiveChanged(0), reports.Failed("old failure"))))
                self.assertEqual(events, [])
                self.assertNotIn(job.sequence, port._pending)

    def test_selection_reentered_during_screen_failure_releases_its_guard_once(self):
        port = self.delayed()
        port.upload_screen([], 100, False, "uid:" + "a" * 26, "k5")
        job, = self.submissions
        events = []
        port.failed.connect(lambda *_: port.select_pad("uid:" + "b" * 26))
        port.screen_finished.connect(events.append)
        port.pad_unavailable.connect(lambda: events.append("unavailable"))
        port._complete(Completion(job, (
            reports.PadUnavailable(), reports.Failed("old failure"), reports.ScreenFinished(False))))
        self.assertEqual(events, [False])

    def test_cached_handle_must_still_qualify_for_takeover_and_each_trigger_binding(self):
        from flydigi.mock.pad import FakePad

        for action, model, swap, expected in (("binding", 128, "before", []),
                                               ("binding", 128, "during", [82]),
                                               ("binding", 130, "", []),
                                               ("binding", 128, "", [82, 82]),
                                               ("takeover", 128, "before", []),
                                               ("takeover", 128, "", [17]),
                                               ("takeover", 130, "", [17])):
            with self.subTest(action=action, model=model, swap=swap):
                port = DeviceWorker()
                pad = FakePad(device_type=model)
                port.select_pad("uid:" + pad.uid)
                port.set_pad_ready(True)
                bind_worker(port, pad)
                if swap == "before":
                    pad.uid = "cc" * 13
                sent = []
                send = pad.send

                def trace(report, **kwargs):
                    result = send(report, **kwargs)
                    if report[3] in (17, 82):
                        sent.append(report[3])
                        if swap == "during":
                            pad.uid = "cc" * 13
                    return result

                with patch.object(pad, "send", trace):
                    if action == "binding":
                        port.apply_vibration({"vibParams": "16,16,16,16"})
                    else:
                        port.set_third_party(True)
                self.assertEqual(sent, expected)

    def test_return_to_same_controller_cannot_transfer_identical_lighting_authority(self):
        port = self.delayed()
        before = apex_profiles.read_config(FakeApex6()).freeze()
        selector = "uid:" + before.uid
        port.select_pad(selector)
        port.set_pad_ready(True)
        edit = EditorWrite.for_lighting(before, before.block(4), save=True)
        port.gpa6_job(apex_job(edit))
        old = self.submissions[-1]
        port.select_pad("uid:" + "bc" * 16)
        port.select_pad(selector)
        port.set_pad_ready(True)
        port.gpa6_job(apex_job(edit))
        new = self.submissions[-1]
        self.assertNotEqual(old.target.generation, new.target.generation)
        self.assertFalse(old.eligible())
        self.assertTrue(new.eligible())
        events = []
        port.status.connect(events.append)
        port.failed.connect(events.append)
        port.gpa6_finished.connect(lambda job, *_: events.append(job))
        port._progress(Progress(old, reports.Status("old progress")))
        port._complete(Completion(old, (reports.Failed("old failure"),)))
        # A retired write settles only its own token. Its payload is ignored.
        self.assertEqual(events, [old.task.job])
        port._complete(Completion(new, (reports.Gpa6Finished(new.task.job, None, "", False),)))
        port._complete(Completion(new, (reports.Failed("duplicate"),)))
        self.assertEqual(events, [old.task.job, new.task.job])

    def test_worker_supersedes_identical_submissions_by_token(self):
        # Direct worker invariant. The legacy picker permits one read at a time.
        port = self.delayed()
        port.load_profile(0)
        port.load_profile(0)
        old, new = self.submissions
        self.assertNotEqual(old.sequence, new.sequence)
        events = []
        port.profile_loaded.connect(lambda _, data, __: events.append(data))
        port.failed.connect(events.append)
        port._complete(Completion(old, (reports.ProfileLoaded(0, b"old", ""), reports.Failed("late"))))
        port._complete(Completion(new, (reports.ProfileLoaded(0, b"latest", ""),)))
        self.assertEqual(events, [b"latest"])

    def test_missing_node_is_quiet_only_for_discovery_reads(self):
        gone = FileNotFoundError(errno.ENOENT, "gone", "/dev/hidraw1")
        for error, operation, quiet in (
                (gone, "refresh_info", True), (OSError(errno.ENODEV, "gone"), "refresh_status", True),
                (gone, "refresh_transport", True), (gone, "write", False),
                (FileNotFoundError(errno.ENOENT, "gone", "profile"), "refresh_info", False),
                (PermissionError(errno.EACCES, "denied", "/dev/hidraw1"), "refresh_info", False)):
            with self.subTest(error=error, operation=operation):
                port = self.delayed()
                errors, lost = [], []
                port.failed.connect(errors.append)
                port.pad_unavailable.connect(lambda: lost.append(True))
                if operation == "write":
                    port.set_third_party(True)
                else:
                    getattr(port, operation)()
                port.set_third_party(True)
                first, pending = self.submissions
                with patch.object(port.executor, "_controller", side_effect=error):
                    port._queue.execute(first)
                self.assertEqual(lost, [True])
                self.assertFalse(pending.eligible())
                self.assertEqual(bool(errors), not quiet)

    def test_device_loss_on_io_thread_revokes_queued_write_before_gui_receives_failure(self):
        # The GUI has not yet handled the disconnected signal, so the queue
        # itself must invalidate old authority. A reconnect is a new owner.
        port = self.delayed()
        port.refresh_info()
        port.set_third_party(True)
        read, write = self.submissions
        queue = port._queue
        queue.completed.disconnect(port._complete)
        with patch.object(port.executor, "_controller", side_effect=OSError("unplugged")), \
                patch("flydigi.motion.set_raw_data") as setter:
            queue.execute(read)
            self.assertFalse(write.eligible())
            queue.execute(write)
            setter.assert_not_called()
        port.set_pad_ready(False)
        port.set_pad_ready(True)
        port.set_third_party(True)
        self.assertTrue(self.submissions[-1].eligible())

    def test_dock_upload_checks_ownership_after_encoding_and_drains_after_start(self):
        from flydigi.codecs import cd2 as lighting
        from flydigi.mock.dock import FakeDock
        from gui.models.dock import DockModel

        for event in ("disconnect", "retire", "reselect", "after start"):
            with self.subTest(event=event):
                port = DeviceWorker()
                dock = FakeDock()
                selector = "uid:" + dock.uid.hex()
                model = DockModel()
                model.selectionChanged.connect(port.select_dock)
                model.refreshRequested.connect(port.load_dock)
                port.dock_state.connect(model.readFinished)
                model.lightingRequested.connect(port.write_dock_lighting)
                with patch("flydigi.registry.open_dock", return_value=dock):
                    model.setSelector(selector)
                encode = lighting.serialise

                def during_encoding(config):
                    result = encode(config)
                    if event == "disconnect":
                        dock.present = False
                    if event == "retire":
                        model.setSelector("")
                    return result

                def reselect():
                    if model.busy:
                        model.setSelector("")
                        model.setSelector(selector)

                if event == "reselect":
                    model.busyChanged.connect(reselect)
                if event == "after start":
                    port.dock_progress.connect(lambda *_: model.setSelector(""))
                with patch("flydigi.registry.open_dock", return_value=dock), \
                        patch.object(lighting, "serialise", during_encoding):
                    model.apply()
                if event == "after start":
                    self.assertTrue(dock.packs)
                    self.assertEqual(len(dock.packs), dock.advertised_packs)
                else:
                    self.assertIsNone(dock.advertised_packs)

    def test_removing_a_dock_revokes_its_pending_switch(self):
        from flydigi.domain.dock import DockSelection, SwitchRequest
        first = DockSelection("uid:" + "ab" * 13)
        port = self.delayed()
        port.select_dock(first)
        change = SwitchRequest(first, "led_sync", False, True)
        port.set_dock_switch(change)
        queued, = self.submissions
        port.select_dock(DockSelection(""))
        self.assertFalse(queued.eligible())
        port.select_dock(DockSelection("uid:" + "cd" * 13))
        port.set_dock_switch(change)
        self.assertEqual(self.submissions, [queued])
        port.select_dock(DockSelection(first.selector))
        port.set_dock_switch(change)
        self.assertEqual(self.submissions, [queued])
        with patch("flydigi.registry.open_dock") as opened:
            port._queue.execute(queued)
            opened.assert_not_called()

    def test_shutdown_skips_queued_operations_and_closes_on_the_handle_thread(self):
        thread = DeviceThread()
        self.addCleanup(thread.stop)
        port = thread.worker
        port.set_pad_ready(True)
        opened, release = threading.Event(), threading.Event()
        threads = []
        pad = TestPad()

        def wait_for_read(ctrl):
            threads.append(threading.get_ident())
            opened.set()
            release.wait(5)
            return {"device_type": 128}

        def close():
            threads.append(threading.get_ident())

        bind_worker(port, pad)
        with patch("flydigi.motion.read_info", side_effect=wait_for_read), \
                patch.object(pad, "close", side_effect=close), \
                patch("flydigi.motion.set_raw_data") as write:
            port.refresh_info()
            self.assertTrue(opened.wait(2))
            port.set_third_party(True)
            port.request_stop()
            release.set()
            self.assertTrue(thread.stop())
            write.assert_not_called()
        self.assertEqual(len(threads), 2)
        self.assertEqual(threads[0], threads[1])
        self.assertNotEqual(threads[0], threading.get_ident())

    def test_retirement_while_waiting_for_legacy_identity_prevents_selection(self):
        from flydigi.drivers.access import verify_handle

        port = self.delayed()
        pad = TestPad()
        bind_worker(port, pad)
        port.load_profile(1)
        job, = self.submissions

        def retire(*args, **kwargs):
            result = verify_handle(*args, **kwargs)
            job.target.retired.set()
            return result

        with patch("flydigi.drivers.legacy_sessions.verify_handle", retire), \
                patch.object(legacy_profiles, "select_and_read", wraps=legacy_profiles.select_and_read) as read:
            port._queue.execute(job)
        read.assert_not_called()

    def test_last_identity_read_can_still_cancel_a2_or_standalone_a7(self):
        from flydigi.drivers.gpa6_pad import _Selection
        from flydigi.drivers.gpa6_editor import ApexEditor
        data = tempfile.TemporaryDirectory()
        self.addCleanup(data.cleanup)
        env = patch.dict(os.environ, XDG_DATA_HOME=data.name)
        env.start()
        self.addCleanup(env.stop)

        for action in ("select", "save"):
            with self.subTest(action=action):
                port = self.delayed()
                pad = FakeApex6()
                bind_worker(port, pad)
                if action == "select":
                    baseline = apex_profiles.read_config(pad, expected_uid=pad.uid).freeze()
                    port.gpa6_job(apex_job(Switch(baseline, 1)))
                else:
                    before = pad.ram(4)
                    baseline = apex_profiles.read_config(pad, expected_uid=pad.uid).freeze()
                    port.gpa6_job(apex_job(EditorWrite.for_lighting(baseline, before, save=True)))
                job, = self.submissions
                editor_type = _Selection if action == "select" else ApexEditor
                original = editor_type.check_destination

                def retire(editor, *args, **kwargs):
                    state = original(editor, *args, **kwargs)
                    job.target.retired.set()
                    return state

                with patch.object(editor_type, "check_destination", retire):
                    port._queue.execute(job)
                self.assertTrue(job.target.retired.is_set())
                self.assertFalse({0xa2, 0xa4, 0xa7}.intersection(cmd for cmd, _ in pad.history))
                self.assertNotIn(pad.uid, port.executor._unverified_profiles)

    def test_retirement_after_a4_begin_aborts_without_committing_the_draft(self):
        port = self.delayed()
        pad = FakeApex6()
        bind_worker(port, pad)
        before = pad.ram(4)
        after = blocks.encode_lighting({"base": dict(mode=5, config=dict(brightness=25, speed=40))})
        baseline = apex_profiles.read_config(pad, expected_uid=pad.uid).freeze()
        port.gpa6_job(apex_job(EditorWrite.for_lighting(baseline, after, save=True)))
        job, = self.submissions
        send = pad.send

        def retire(report, **kwargs):
            reply = send(report, **kwargs)
            if report[3] == 0xa4 and report[5] == 0:
                job.target.retired.set()
            return reply

        with patch.object(pad, "send", retire):
            port._queue.execute(job)
        self.assertEqual([body[0] for cmd, body in pad.history if cmd == 0xa4 and body[0] != 1], [0, 3])
        self.assertNotIn(0xa7, [cmd for cmd, _ in pad.history])
        self.assertEqual(pad.ram(4), before)

    def test_retirement_after_a_lost_commit_never_undoes_or_saves(self):
        port = self.delayed()
        pad = FakeApex6()
        bind_worker(port, pad)
        after = blocks.encode_lighting({"base": dict(mode=5, config=dict(brightness=25, speed=40))})
        baseline = apex_profiles.read_config(pad, expected_uid=pad.uid).freeze()
        port.gpa6_job(apex_job(EditorWrite.for_lighting(baseline, after, save=True)))
        job, = self.submissions
        send = pad.send

        def interrupt(report, **kwargs):
            reply = send(report, **kwargs)
            if report[3] == 0xa4 and report[5] == 2 and not job.target.retired.is_set():
                job.target.retired.set()
                raise gpa6.ReplyTimeout("lost commit")
            return reply

        with patch.object(pad, "send", interrupt):
            port._queue.execute(job)
        self.assertEqual(sum(cmd == 0xa4 and body[0] == 2 for cmd, body in pad.history), 1)
        self.assertNotIn(0xa7, [cmd for cmd, _ in pad.history])
        self.assertEqual(pad.ram(4), after)

    def test_worker_progress_and_completion_run_on_the_gui_thread(self):
        thread = DeviceThread()
        self.addCleanup(thread.stop)
        port = thread.worker
        port.set_pad_ready(True)
        observed, sent = [], []
        port.status.connect(lambda message: observed.append((message, threading.get_ident())))
        port.active_changed.connect(lambda slot: observed.append((slot, threading.get_ident())))

        def reply(task, io):
            sent.append(threading.get_ident())
            io.publish(reports.Status("progress"))
            io.publish(reports.ActiveChanged(2))

        with patch("gui.jobs.controller.ReadStatus.run", reply):
            port.refresh_status()
            until(lambda: len(observed) == 2)
        gui = threading.get_ident()
        self.assertNotEqual(sent, [gui])
        self.assertEqual(observed, [("progress", gui), (2, gui)])


class SettingsParityTests(MockBusTests):
    """Trace the real operation after the parser or desktop has selected a pad.

    Legacy uses the same packets on both routes. Desktop GPA6 changes
    the same field as a CLI transaction without capturing a profile.
    """

    def compare_adapters(self, spec, driver, command, *args, wanted=False):
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [spec]}))
        recovery = self.bus.with_name("recovery.json")
        vader = spec["code"] == "f5"
        execute = driver.execute
        runs = []

        def trace(port, changes):
            ctrl = port.ctrl if driver is LegacySettings else port.pad.ctrl
            with patch.object(ctrl, "send", wraps=ctrl.send) as send:
                result = (desktop_execute if isinstance(port, GlobalSettings) else execute)(port, changes)
            packets = [bytes(call.args[0]) for call in send.call_args_list]
            self.assertTrue(packets)
            self.assertTrue(result.confirmed)
            self.assertEqual(changes, result.changes)
            self.assertEqual(result.observed["quick_switch"], wanted)
            self.assertFalse(result.save_acknowledged)
            backup = None
            if isinstance(port, GlobalSettings):
                self.assertIsNone(result.recovery_path)
                self.assertEqual(result.global_data, ctrl.ram(1))
            elif vader:
                backup = vader_packages.load_config(result.recovery_path).blocks()
            elif driver is ProfileSettings:
                backup = apex_library.load_backup(result.recovery_path).freeze().blocks()
            else:
                self.assertIsNone(result.recovery_path)
            profile = result.profile.blocks() if result.profile else None
            runs.append((result.target, changes, result.observed, profile, backup, packets))
            return result

        def state(pad):
            if driver is LegacySettings:
                return settings.read_status(pad)
            return bytes(pad.global_data), pad.configs, pad.stored_configs, pad.slot

        desktop_execute = GlobalSettings.execute
        with patch.object(driver, "execute", trace), patch.object(GlobalSettings, "execute", trace):
            cli = mock.instance("mock:pad0")
            argv = ["--device", "uid:" + cli.uid, *args]
            if vader:
                edits = self.bus.with_name("changes.json")
                edits.write_text(json.dumps({"settings": {"quick_switch": wanted}}))
                argv.extend([str(edits), "--slot", "1", "--yes", "--recovery", str(recovery)])
            context = Context(stdout=StringIO(), stderr=StringIO())
            self.assertEqual(command(argv, context), 0, context.stderr.getvalue())
            self.assertEqual(len(runs), 1)
            mock.reset()
            qt = mock.instance("mock:pad0")
            self.assertIsNot(qt, cli)
            self.assertEqual(qt.uid, cli.uid)
            if vader:
                app = App()
                self.addCleanup(app.shutdown)
                app.start()
                until(lambda: app.vader5.available)
                app.vader5.gpa6Controller.reload(app.vader5.gpa6Controller.revision)
                until(lambda: app.vader5.gpa6Controller.loaded and not app.vader5.busy)
                app.vader5.gpa6Controller.settings.gpa6Settings.write("quick_switch", wanted)
                until(lambda: not app.vader5.busy)
                self.assertEqual(app.vader5.gpa6Config.settings()["quick_switch"], wanted, app.vader5.gpa6Controller.message)
            else:
                self.launch()
                observed = []
                self.app.settings.observed.connect(observed.append)
                self.app.settings.quickSwitch = wanted
                until(lambda: observed)
                self.assertEqual(observed[-1]["quick_switch"], wanted)
            self.assertEqual(len(runs), 2)
            if driver is LegacySettings:
                self.assertEqual(runs[0], runs[1])
            else:
                self.assertEqual(runs[0][:3], runs[1][:3])
                self.assertEqual([p for p in runs[0][-1] if p[3] == 0xa0],
                                 [p for p in runs[1][-1] if p[3] == 0xa0])
                self.assertLess(len(runs[1][-1]), len(runs[0][-1]))
            self.assertEqual(state(cli), state(qt))

    def test_retirement_while_waiting_for_a_claim_cancels_the_setting(self):
        from contextlib import contextmanager
        from flydigi.application.settings import SettingChange
        from flydigi.domain.devices import Driver
        from gui.jobs.requests import SettingsRequest, SettingsTarget

        worker = DeviceWorker()
        for pad, driver in ((TestPad(), Driver.LEGACY), (FakeApex6(), Driver.APEX6)):
            with self.subTest(driver=driver):
                target = SettingsTarget(pad.uid, driver)
                original = pad.claim

                @contextmanager
                def retire_on_claim(*args, **kwargs):
                    with original(*args, **kwargs):
                        target.retired.set()
                        yield

                change = SettingChange(pad.uid, "quick_switch", False)
                request = SettingsRequest(target, 1, change.name, change)
                bind_worker(worker, pad)
                with patch.object(pad, "claim", retire_on_claim):
                    worker.settings_job(request)
                if driver is Driver.LEGACY:
                    self.assertTrue(pad.settings["quick_switch"])
                    self.assertNotIn(19, pad.asked)
                else:
                    self.assertTrue(blocks.global_config(pad.ram(1), 22)["quick_switch"])
                    self.assertNotIn(0xa0, [cmd for cmd, _ in pad.history])

    def test_quick_switch_legacy(self):
        self.compare_adapters({"code": "k5"}, LegacySettings, settings_cli.main, "quick-switch", "off")

    def test_quick_switch_apex(self):
        self.compare_adapters({"code": "k6"}, ProfileSettings, apex_cli.main,
                              "--experimental", "set-setting", "quick_switch", "off")

    def test_quick_switch_vader(self):
        # The Vader firmware fixture starts with the switch disabled.
        self.compare_adapters({"code": "f5", "dialect": "gpa6"}, ProfileSettings, vader_cli.main,
                              "apply", wanted=True)


class VaderGpa6Tests(MockBusTests):
    def setUp(self):
        super().setUp()
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [
            {"code": "k6"}, {"code": "f5", "dialect": "gpa6"}, {"code": "f5"}]}))
        self.apex = mock.instance("mock:pad0")
        self.vader = mock.instance("mock:pad1")
        self.vader.change_profile(2)
        self.output = self.bus.with_name("diagnostics.json")
        self.url = QUrl.fromLocalFile(str(self.output))
        self.launch()
        self.picker = self.app.devices
        self.editor = self.app.vader5
        self.owner = self.editor.gpa6Controller
        self.live = self.owner.live
        data = patch.dict(os.environ, XDG_DATA_HOME=str(self.bus.parent))
        data.start()
        self.addCleanup(data.stop)

    def open_editor(self):
        self.picker.select(1)
        self.owner.reload(self.owner.revision)
        until(lambda: not self.editor.busy)
        self.assertTrue(self.owner.loaded, self.owner.message)
        self.assertEqual(self.editor.slot, 3)

    def test_motion_sources_follow_the_selected_controller(self):
        self.open_editor()
        for key in ("C", "Z", "M5", "M6"):
            self.assertIn(key, self.editor.gpa6.gyro.keyNames)
            self.assertIn(key, self.editor.gpa6.tilt.keyNames)
        self.editor.gpa6.gyro.target = 2
        self.editor.gpa6.gyro.key = self.editor.gpa6.gyro.keyNames.index("C")
        self.assertEqual(self.editor.gpa6Config.mapping.motion()["keys"], ("c", None))

    def palette(self):
        from gui.models.lighting import to_hex
        lights = self.editor.gpa6.lights
        return dict(mode=lights.effect, brightness=lights.brightness, speed=lights.speed,
                    colours=[to_hex(c) for c in lights.colours.colours()])

    def test_backup_apply_save_and_restore_stay_on_the_selected_vader(self):
        self.open_editor()
        editor = self.editor
        self.vader.history = deque()
        original = editor.gpa6Config.blocks()
        self.owner.chooseFile(self.owner.revision, self.url, False)
        until(lambda: not editor.busy)
        self.assertEqual(vader_packages.load_config(self.output).blocks(), original)
        editor.gpa6.lights.effect = 1
        editor.gpa6.lights.setColour(editor.gpa6.lights.paletteRevision, 0, "#445566")
        self.assertEqual(self.palette()["colours"], ["#445566"])
        editor.gpa6.haptics.left.enabled = False
        self.assertTrue(editor.gpa6.haptics.right.enabled)
        self.assertFalse(editor.gpa6.haptics.left.enabled)
        self.assertEqual(original[5], editor.gpa6Config.blocks()[5])
        editor.gpa6.haptics.grips.level = 4
        self.assertEqual(editor.gpa6.haptics.grips.level, 4)
        buttons, macros = editor.gpa6.buttons, editor.gpa6.macros
        self.assertEqual(buttons.sourceNames[14:], ["C", "Z", "M1", "M2", "M3", "M4", "M5", "M6"])
        macros.create(7)
        macros.name = "Dash"
        self.owner.write(lighting=False, save=False, revision=self.owner.revision)
        self.assertFalse(editor.busy)  # macro draft
        self.assertEqual(len(macros.fields[0]["choices"]), 14)
        macros.commit()
        buttons.source = buttons.sourceNames.index("C")
        buttons.addAction()
        self.assertEqual(len(buttons.fields[0]["choices"]), 14)
        buttons.removeAction()
        self.assertIsNone(editor.gpa6Config.mapping.activators("c"))
        buttons.addAction()
        buttons.target = buttons.targetNames.index("Macro")
        self.assertEqual(buttons.fields[0]["choices"], ["7 · Dash"])
        editor.gpa6.triggers.addZone()
        self.assertEqual(len(editor.gpa6.triggers.fields[0]["choices"]), 14)
        self.assertNotIn("Hold Shift layer", editor.gpa6.triggers.targetNames)
        self.assertTrue(self.owner.dirty)
        self.assertFalse({0xa4, 0xa0, 0x53, 0xa7}.intersection(cmd for cmd, _ in self.vader.history))
        staged = editor.gpa6Config.blocks()
        self.owner.settings.gpa6Settings.write("sleep_time", 23)
        until(lambda: not editor.busy)
        self.assertFalse(list((self.bus.parent / "openflydigi/vader5/recovery").glob("*.json")))
        self.assertEqual(editor.gpa6Config.settings()["sleep_time"], 23)
        for ram in (4, 5, 6):
            self.assertEqual(editor.gpa6Config.blocks()[ram], staged[ram])
            self.assertEqual(self.vader.ram(ram), original[ram])
        wanted = editor.gpa6Config.blocks()
        self.assertTrue(all(original[ram] != wanted[ram] for ram in original))
        self.owner.write(lighting=False, save=False, revision=self.owner.revision)
        until(lambda: not editor.busy)
        self.assertFalse(self.owner.profileDirty, self.owner.message)
        self.assertTrue(self.owner.lightingDirty)
        self.assertEqual(self.vader.ram(4), original[4])
        self.owner.write(lighting=True, save=False, revision=self.owner.revision)
        until(lambda: not editor.busy)
        self.assertFalse(self.owner.dirty, self.owner.message)
        self.assertEqual({ram: self.vader.ram(ram) for ram in original}, wanted)
        self.assertNotIn(0xa7, [cmd for cmd, _ in self.vader.history])
        notifications = []
        self.owner.writeSucceeded.connect(notifications.append)
        self.owner.write(lighting=False, save=True, revision=self.owner.revision)
        until(lambda: not editor.busy)
        self.assertEqual(notifications, ["Profile 3 · Save accepted"])
        self.assertEqual(self.owner.message, "")
        self.owner.chooseFile(self.owner.revision, self.url, True)
        until(lambda: not editor.busy)
        self.assertIn(self.vader.uid, self.owner.restoreInfo)
        self.assertEqual(editor.gpa6Config.blocks(), wanted)
        self.assertFalse(editor.editable)
        self.owner.restore(self.owner.revision)
        until(lambda: not editor.busy)
        self.assertEqual({ram: self.vader.ram(ram) for ram in original}, original)
        self.assertEqual(editor.gpa6Config.blocks(), original)
        self.assertEqual([cmd for cmd, _ in self.vader.history].count(0xa7), 1)
        self.assertNotIn(0xa2, [cmd for cmd, _ in self.vader.history])
        self.assertFalse({0xa4, 0xa0, 0x53, 0xa7}.intersection(cmd for cmd, _ in self.apex.history))

    def test_mid_snapshot_slot_change_freezes_drafts_for_each_operation(self):
        self.picker.select(1)
        editor = self.editor
        self.vader.history = deque()
        send = self.vader.send

        def switch(report, **kwargs):
            if report[3] == 0xa3 and report[5:7] == b"\x01\x04":
                self.vader.change_profile(1)
            return send(report, **kwargs)

        for action in ("backup", "switch"):
            with self.subTest(action=action):
                self.vader.change_profile(2)
                self.owner.reload(self.owner.revision)
                until(lambda: not editor.busy)
                self.assertEqual(editor.slot, 3)
                editor.gpa6.macros.create(7)
                editor.gpa6.macros.name = "Draft"
                with patch.object(self.vader, "send", switch):
                    if action == "backup":
                        self.owner.chooseFile(self.owner.revision, self.url, False)
                    else:
                        self.owner.switch(0, self.owner.revision)
                    until(lambda: not editor.busy)
                self.assertIn("slot changed", self.owner.message)
                self.assertEqual(editor.slot, 0)
                self.assertTrue(self.owner.reloadRequired and self.owner.canReload)
                self.assertEqual(self.owner.verifyRequired, action == "backup")
                self.assertFalse(editor.editable)
                self.assertTrue(editor.gpa6.macros.draftDirty)
                self.assertEqual(editor.gpa6.macros.name, "Draft")
                self.assertFalse(self.output.exists())
                self.assertEqual([cmd for cmd, _ in self.vader.history if cmd in (0xa0, 0xa2, 0xa4, 0xa7, 0x53)],
                                 [0xa2] if action == "switch" else [])

    def test_late_replies_and_file_dialogs_cannot_retarget_edits(self):
        self.open_editor()
        editor = self.editor
        editor.gpa6.lights.effect = 1
        revision = self.owner.revision
        pending = []
        late = self.owner.session.baseline
        self.owner.requested.connect(pending.append)
        self.owner.reload(revision)
        self.picker.select(0)
        self.assertFalse(self.owner.loaded)
        self.assertTrue(pending[0].cancelled.is_set())
        self.picker.select(1)
        self.owner.finished(pending[0], late, "late read")
        self.assertFalse(self.owner.loaded)
        self.owner.chooseFile(revision, self.url, False)
        self.assertFalse(editor.busy)
        self.assertFalse(self.output.exists())
        self.assertEqual(self.owner.message, "")

    def test_lighting_round_trips_keep_hidden_drafts_and_reset_on_reload(self):
        self.open_editor()
        editor = self.editor
        initial = self.palette()
        editor.gpa6.lights.effect = 0
        editor.gpa6.lights.effect = 5
        self.assertEqual(self.palette(), initial)
        self.assertFalse(self.owner.dirty)
        editor.gpa6.lights.effect = 2
        editor.gpa6.lights.setColour(editor.gpa6.lights.paletteRevision, 0, "#133744")
        editor.gpa6.lights.setColour(editor.gpa6.lights.paletteRevision, 1, "#fea522")
        editor.gpa6.lights.brightness = 87
        editor.gpa6.lights.speed = 70
        palette = self.palette()
        editor.gpa6.lights.effect = initial["mode"]
        editor.gpa6.macros.newId = 23
        self.assertFalse(self.owner.dirty)
        self.owner.refresh()
        until(lambda: not editor.busy)
        self.assertEqual(editor.gpa6.macros.newId, 23)
        editor.gpa6.lights.effect = 2
        self.assertEqual(self.palette(), palette)
        for mode in (0, 1, 4):
            editor.gpa6.lights.effect = mode
            if mode == 1:
                self.assertEqual(len(self.palette()["colours"]), 1)
                editor.gpa6.lights.setColour(editor.gpa6.lights.paletteRevision, 0, "#004477")
            editor.gpa6.lights.effect = 2
            self.assertEqual(self.palette(), palette)
        editor.gpa6.lights.effect = 4
        editor.gpa6.buttons.addAction()
        self.owner.write(lighting=False, save=False, revision=self.owner.revision)
        until(lambda: not editor.busy)
        editor.gpa6.lights.effect = 2
        self.assertEqual(self.palette(), palette)
        self.owner.reload(self.owner.revision)
        until(lambda: not editor.busy)
        self.assertEqual(editor.gpa6.macros.newId, 0)
        editor.gpa6.lights.effect = 2
        self.assertEqual(self.palette()["colours"], ["#ffffff"])

    def test_return_to_changed_clean_controller_replaces_inactive_editor_state(self):
        self.open_editor()
        editor = self.editor
        editor.gpa6.macros.newId = 23
        self.vader.change_profile(1)
        self.owner.refresh()
        until(lambda: not editor.busy)
        self.assertTrue(editor.editable)
        self.assertEqual(editor.slot, 2)
        self.assertEqual(editor.gpa6.macros.newId, 0)

    def test_reverting_mapping_edits_preserves_old_layout_on_motor_apply(self):
        old = xmul.MappingConfig(FakeVader5(sparse=True).ram(5))
        # Exercise an explicit custom curve alongside the implicit default.
        old._set_vibration_curve("grip", "left", end=(255, 202))
        self.vader.configs[2][5] = bytes(old.blob)
        self.open_editor()
        editor = self.editor
        editor.gpa6.buttons.source = editor.gpa6.buttons.sourceNames.index("C")
        editor.gpa6.buttons.addAction()
        self.assertTrue(self.owner.profileDirty)
        editor.gpa6.buttons.resetButton()
        self.assertFalse(self.owner.profileDirty)
        editor.gpa6.macros.create(7)
        self.assertTrue(self.owner.profileDirty)
        editor.gpa6.macros.remove()
        self.assertFalse(self.owner.profileDirty)
        editor.gpa6.haptics.grips.enabled = False
        self.assertTrue(self.owner.profileDirty)
        editor.gpa6.haptics.grips.enabled = True
        self.assertFalse(self.owner.profileDirty)
        self.assertEqual(editor.gpa6Config.mapping.blob, old.blob)
        self.vader.history.clear()
        editor.gpa6.haptics.left.enabled = False
        self.owner.write(lighting=False, save=False, revision=self.owner.revision)
        until(lambda: not editor.busy)
        self.assertFalse(self.owner.dirty, self.owner.message)
        self.assertIn(0x53, [cmd for cmd, _ in self.vader.history])
        self.assertNotIn(0xa4, [cmd for cmd, _ in self.vader.history])
        self.assertEqual(self.vader.ram(5), old.blob)

    def test_strength_edits_start_from_the_confirmed_curves_and_revert_exactly(self):
        old = xmul.MappingConfig(FakeVader5(sparse=True).ram(5))
        # Distinct factory grip curves, a custom trigger and an implicit trigger.
        old._set_vibration_curve("grip", "left", start=(0, 76), end=(255, 153), points=[(55, 98), (132, 126)])
        old._set_vibration_curve("grip", "right", start=(0, 97), end=(255, 194), points=[(85, 142), (175, 172)])
        old._set_vibration_curve("trigger", "left", points=[(64, 77), (192, 217)])
        self.vader.configs[2][5] = bytes(old.blob)
        self.open_editor()
        editor = self.editor
        self.assertEqual(editor.gpa6.haptics.grips.level, 3)
        for target, levels in (("grips", [4, 3]), ("left", [4, 3, 2, 1, 2, 3, 4, 5]), ("right", [3, 5])):
            for level in levels:
                getattr(editor.gpa6.haptics, target).level = level
                self.assertEqual(getattr(editor.gpa6.haptics, target).level, level, self.owner.message)
            self.assertEqual(editor.gpa6Config.mapping.blob, old.blob)
            self.assertFalse(self.owner.profileDirty)
        editor.gpa6.buttons.addAction()
        unrelated = editor.gpa6Config.blocks()
        editor.gpa6.haptics.left.level = 2
        direct = editor.gpa6Config.blocks()
        self.assertNotEqual(direct, unrelated)
        editor.gpa6.haptics.left.level = 1
        editor.gpa6.haptics.left.level = 2
        self.assertEqual(editor.gpa6Config.blocks(), direct)
        editor.gpa6.haptics.left.level = 5
        self.assertEqual(editor.gpa6Config.blocks(), unrelated)

    def test_zero_strength_recovery_and_undo_trigger_disable(self):
        old = xmul.MappingConfig(self.vader.ram(5))
        old._set_vibration_curve("trigger", "left", start=(0, 0), end=(255, 0), points=[])
        self.vader.configs[2][5] = bytes(old.blob)
        self.open_editor()
        editor = self.editor
        original = editor.gpa6Config.blocks()
        self.assertTrue(editor.gpa6.haptics.left.strengthZero)
        editor.gpa6.haptics.left.enabled = False
        editor.gpa6.haptics.left.enabled = True
        self.assertEqual(editor.gpa6Config.blocks(), original)
        self.assertFalse(self.owner.dirty)
        editor.gpa6.haptics.left.level = 1
        self.assertFalse(editor.gpa6.haptics.left.strengthZero)
        self.assertEqual(editor.gpa6Config.vibration("left")["curve"]["end"], (255, 51))
        self.assertEqual(editor.gpa6Config.blocks()[6], original[6])

    def test_duplicate_unloadable_targets_can_be_removed_without_losing_valid_output(self):
        old = xmul.MappingConfig(self.vader.ram(5))
        old.set_activators("c", [dict(type="simple", target=key) for key in ("m1", "m1", "x")])
        self.vader.configs[2][5] = bytes(old.blob)
        self.open_editor()
        editor = self.editor
        buttons = editor.gpa6.buttons
        buttons.source = buttons.sourceNames.index("C")
        buttons.removeAction()
        self.assertEqual(len(buttons.actionNames), 2)
        self.assertTrue(editor.gpa6.mappingIssue)
        self.owner.write(lighting=False, save=False, revision=self.owner.revision)
        self.assertFalse(editor.busy)
        buttons.setField(0, 0)
        self.assertFalse(editor.gpa6.mappingIssue)
        self.assertEqual([a["target"]["id"] for a in editor.gpa6Config.mapping.activators("c")], ["a", "x"])

    def test_repair_short_trigger_range_and_reject_an_unsafe_curve_change(self):
        old = xmul.MappingConfig(migration.upgrade_to_110(self.vader.ram(5)))
        old.set_trigger_zones("left", [dict(start=0, stop=5, target="x")])
        self.vader.configs[2][5] = bytes(old.blob)
        self.open_editor()
        triggers = self.editor.gpa6.triggers
        self.assertEqual(triggers.repairStart, 6)
        triggers.repairRange()
        self.assertEqual((triggers.start, triggers.stop), (6, 255))
        self.assertIn("→ X", triggers.zoneNames[0])
        self.assertEqual(triggers.repairStart, 0)
        self.assertFalse(triggers.zoneWarning)
        triggers.setCoordinate(0, 1, 1)
        self.assertIn("held after release", triggers.error)
        self.assertEqual(triggers.nodes[0]["y"], 0)
        triggers.start = 64
        triggers.setCoordinate(0, 1, 58)
        self.assertFalse(triggers.error)
        triggers.setCoordinate(0, 1, 59)
        self.assertEqual(triggers.nodes[0]["y"], 58)

    def test_repair_range_then_replace_a_silent_target(self):
        old = xmul.MappingConfig(migration.upgrade_to_110(self.vader.ram(5)))
        old.set_trigger_zones("left", [dict(start=0, stop=5, target=dict(type="btn_consumer", consumer_id=13))])
        self.vader.configs[2][5] = bytes(old.blob)
        self.open_editor()
        triggers = self.editor.gpa6.triggers
        triggers.repairRange()
        self.assertEqual((triggers.start, triggers.stop), (6, 255))
        self.assertIn("Consumer key ID 13", triggers.zoneWarning)
        triggers.setField(0, 12)
        self.assertEqual(triggers.field(0)["selected"], 12)
        self.assertFalse(triggers.zoneWarning)

    def test_repair_older_self_bindings_one_at_a_time_before_apply(self):
        old = xmul.MappingConfig(self.vader.ram(5))
        for key in ("m1", "m2", "m3"):
            old.set_activators(key, [{"type": "simple", "target": key}])
        old.set_activators("c", [{"type": "simple", "target": "x"}])
        self.vader.configs[2][5] = bytes(old.blob)
        self.open_editor()
        editor = self.editor
        buttons = editor.gpa6.buttons
        buttons.source = buttons.sourceNames.index("M1")
        buttons.resetButton()
        self.assertTrue(self.owner.profileDirty)
        self.assertIsNone(editor.gpa6Config.mapping.activators("m1"))
        self.assertIn("M2", editor.gpa6.mappingIssue)
        self.assertIn("M3", editor.gpa6.mappingIssue)
        for save in (False, True):
            self.owner.write(lighting=False, save=save, revision=self.owner.revision)
            self.assertFalse(editor.busy)
        with self.assertRaises(MappingRefused):
            vader_packages.pack_config(editor.gpa6Config)
        buttons.addAction()  # unrelated edits cannot bypass migration checks
        self.assertIsNone(editor.gpa6Config.mapping.activators("m1"))
        self.assertIn("M2", editor.gpa6.mappingIssue)
        # Lighting stays independently writable against the validated baseline.
        editor.gpa6.lights.effect = 1
        self.assertTrue(self.owner.lightingDirty)
        self.owner.write(lighting=True, save=False, revision=self.owner.revision)
        until(lambda: not editor.busy)
        self.assertFalse(self.owner.lightingDirty)
        self.assertEqual(self.vader.ram(5), old.blob)
        self.assertIn("M2", editor.gpa6.mappingIssue)
        buttons.source = buttons.sourceNames.index("M2")
        buttons.setField(0, 0)  # replace the unsupported M2 output with A
        self.assertNotIn("M2", editor.gpa6.mappingIssue)
        self.assertIn("M3", editor.gpa6.mappingIssue)
        buttons.source = buttons.sourceNames.index("M3")
        buttons.removeAction()
        self.assertEqual(editor.gpa6.mappingIssue, "")
        self.owner.write(lighting=False, save=False, revision=self.owner.revision)
        until(lambda: not editor.busy)
        self.assertFalse(self.owner.dirty, self.owner.message)
        mapping = inspection.describe(self.vader.ram(5))
        self.assertEqual(mapping["version"], "1.10")
        self.assertEqual(mapping["layers"][0]["overrides"], {"c": "x", "m2": "a"})

    def test_local_shortcut_recovery_requires_a_fresh_valid_read(self):
        self.open_editor()
        editor = self.editor
        bad = editor.gpa6.mappingFeatureConfig()
        bad.set_activators("m1", [{"type": "simple", "target": "m1"}])
        self.vader.configs[2][5] = bytes(bad.blob)
        self.vader.global_data[42] = 1  # local mapping
        self.owner.reload(self.owner.revision)
        until(lambda: not editor.busy)
        self.assertIn("Turbo + M1 + A", self.owner.message)
        self.assertFalse(editor.editable)
        self.assertTrue(self.owner.reloadRequired)
        bad.set_activators("m1", [{"type": "simple", "target": "a"}])
        self.vader.configs[2][5] = bytes(bad.blob)
        self.owner.reload(self.owner.revision)
        until(lambda: not editor.busy)
        self.assertTrue(editor.editable, self.owner.message)
        self.assertEqual(editor.gpa6Config.mapping.blob, bad.blob)

    def test_new_trigger_zones_and_curves_use_the_migrated_layout(self):
        old = xmul.MappingConfig(self.vader.ram(5))
        old.set_response_curve("trigger", "left", start=(10, 0), end=(235, 255))
        old.set_trigger_zones("right", [dict(start=32, stop=200, target="x")])
        self.vader.configs[2][5] = bytes(old.blob)
        self.open_editor()
        editor = self.editor
        editor.gpa6.triggers.setCoordinate(0, 0, 10)
        self.assertEqual(editor.gpa6Config.mapping.blob, old.blob)
        self.assertFalse(self.owner.dirty)
        editor.gpa6.triggers.addZone()
        self.assertEqual(editor.gpa6.triggers.start, 64, self.owner.message)
        self.assertEqual(editor.gpa6Config.mapping.response_curve("trigger", "left"),
                         old.response_curve("trigger", "left"))
        self.owner.reload(self.owner.revision)
        until(lambda: not editor.busy)
        self.assertEqual(editor.gpa6Config.mapping.blob, old.blob)
        editor.gpa6.triggers.side = 1
        editor.gpa6.triggers.setCoordinate(0, 0, 10)
        self.assertEqual(editor.gpa6.triggers.nodes[0]["x"], 10, self.owner.message)
        self.assertEqual(editor.gpa6Config.mapping.trigger_zones("right"), old.trigger_zones("right"))
        self.assertEqual(blocks.mapping_header(editor.gpa6Config.mapping.blob)["version"], "1.10")

    def test_zero_width_zones_can_be_cleared_one_side_at_a_time(self):
        old = xmul.MappingConfig(self.vader.ram(5))
        for side in ("left", "right"):
            old.set_trigger_zones(side, [dict(start=0, stop=0, target="x")])
        self.vader.configs[2][5] = bytes(old.blob)
        self.open_editor()
        editor = self.editor
        editor.gpa6.triggers.clearZones()
        self.assertEqual(editor.gpa6.triggers.zoneNames, [])
        self.assertIn("right trigger", editor.gpa6.mappingIssue)
        self.assertNotIn("response curve", editor.gpa6.mappingIssue)
        self.owner.write(lighting=False, save=True, revision=self.owner.revision)
        self.assertFalse(editor.busy)
        self.assertEqual(self.vader.ram(5), old.blob)
        editor.gpa6.triggers.side = 1
        editor.gpa6.triggers.clearZones()
        self.assertEqual(editor.gpa6.mappingIssue, "")
        self.owner.write(lighting=False, save=True, revision=self.owner.revision)
        until(lambda: not editor.busy)
        self.assertFalse(self.owner.dirty, self.owner.message)
        self.assertEqual(blocks.mapping_header(self.vader.ram(5))["version"], "1.10")

    def test_zone_controls_refuse_stuck_and_unreachable_actions(self):
        self.open_editor()
        triggers, sticks = self.editor.gpa6.triggers, self.editor.gpa6.sticks
        triggers.addZone()
        for start in (0, 5, 251, 254):
            triggers.start = start
            self.assertEqual(triggers.start, 64)
            self.assertTrue(triggers.error)
        triggers.start = 6
        self.assertEqual(triggers.start, 6)
        self.assertFalse(triggers.error)
        sticks.addZone()
        self.assertEqual(len(sticks.directionNames), 4)
        sticks.direction = 5
        self.assertEqual(sticks.direction, 0)
        self.assertIn("8 directions", sticks.error)
        sticks.angle = 1
        self.assertEqual(len(sticks.directionNames), 8)
        sticks.direction = 5
        sticks.angle = 2
        self.assertEqual((sticks.angle, sticks.direction), (1, 5))
        self.assertIn("8 directions", sticks.error)
        sticks.start = 251
        self.assertEqual(sticks.start, 64)
        self.assertIn("never activates", sticks.error)

    def test_reverted_macro_step_update_keeps_the_stored_timeline_visible(self):
        self.open_editor()
        editor, macros = self.editor, self.editor.gpa6.macros
        macros.create(7)
        self.owner.write(lighting=False, save=False, revision=self.owner.revision)
        until(lambda: not editor.busy)
        before = editor.gpa6Config.blocks()
        macros.setField(0, 1)
        macros.setField(0, 0)
        self.assertTrue(macros.canCommit)
        macros.commit()
        self.assertEqual(macros.stepCount, 2)
        self.assertFalse(macros.draftDirty)
        self.assertFalse(self.owner.dirty)
        self.assertEqual(editor.gpa6Config.blocks(), before)

    def test_multiple_custom_triggers_can_be_repaired_one_at_a_time(self):
        old = xmul.MappingConfig(self.vader.ram(5))
        for side in ("left", "right"):
            old.set_response_curve("trigger", side, start=(10, 0), end=(235, 255))
            old.set_trigger_zones(side, [dict(start=30, stop=192, target="x")])
        self.vader.configs[2][5] = bytes(old.blob)
        self.open_editor()
        editor = self.editor
        editor.gpa6.triggers.clearZones()
        self.assertEqual(editor.gpa6.triggers.zoneNames, [])
        self.assertIn("right", editor.gpa6.mappingIssue)
        self.assertTrue(self.owner.profileDirty)
        with self.assertRaisesRegex(ValueError, "1.10"):
            vader_packages.pack_config(editor.gpa6Config)
        for save in (False, True):
            self.owner.write(lighting=False, save=save, revision=self.owner.revision)
            self.assertFalse(editor.busy)
        self.assertEqual(self.vader.ram(5), old.blob)
        editor.gpa6.triggers.side = 1
        self.assertTrue(editor.gpa6.triggers.zoneNames)
        editor.gpa6.triggers.clearZones()
        self.assertEqual(editor.gpa6.mappingIssue, "")
        self.owner.write(lighting=False, save=False, revision=self.owner.revision)
        until(lambda: not editor.busy)
        self.assertFalse(self.owner.dirty, self.owner.message)
        result = xmul.MappingConfig(self.vader.ram(5))
        self.assertEqual(inspection.describe(result.blob)["version"], "1.10")
        for side in ("left", "right"):
            self.assertEqual(result.trigger_zones(side), [])
            self.assertEqual(result.response_curve("trigger", side), old.response_curve("trigger", side))

    def test_backup_detects_a_changed_slot_and_keeps_staged_edits(self):
        self.open_editor()
        self.editor.gpa6.buttons.addAction()
        self.vader.change_profile(1)
        self.owner.chooseFile(self.owner.revision, self.url, False)
        until(lambda: not self.editor.busy)
        self.assertFalse(self.output.exists())
        self.assertTrue(self.owner.reloadRequired)
        self.assertFalse(self.editor.editable)
        self.assertTrue(self.owner.dirty)
        self.assertTrue(self.editor.gpa6.buttons.actionNames)
        self.assertIn("active profile changed", self.owner.message)

    def test_backup_before_editor_load_uses_the_live_slot(self):
        self.picker.select(1)
        self.assertFalse(self.owner.loaded)
        self.owner.chooseFile(self.owner.revision, self.url, False)
        until(lambda: not self.editor.busy)
        self.assertEqual(vader_packages.load_config(self.output).cfg_id, 2)

    def test_incompatible_older_mapping_keeps_the_macro_draft(self):
        old = xmul.MappingConfig(self.vader.ram(5))
        old.set_macro(7, [{"key": "x", "event": 1, "delay": 0}, {"key": "x", "event": 0, "delay": 20}])
        old.set_activators("m1", [{"type": "simple", "target": "none"}])
        self.vader.configs[self.vader.slot][5] = bytes(old.blob)
        self.open_editor()
        macros = self.editor.gpa6.macros
        macros.interval = 23
        self.assertIn("unsupported onboard output", macros.validation)
        macros.commit()
        self.assertTrue(macros.draftDirty)
        self.assertEqual(macros.interval, 23)
        self.assertEqual(self.editor.gpa6Config.blocks()[5], old.blob)
        self.editor.gpa6.buttons.source = self.editor.gpa6.buttons.sourceNames.index("M1")
        self.editor.gpa6.buttons.resetButton()
        self.assertTrue(macros.canCommit)
        macros.commit()
        self.assertEqual(self.editor.gpa6Config.mapping.macro(7)["interval"], 23)

    def test_slot_change_blocks_an_apply_without_losing_edits(self):
        self.open_editor()
        editor = self.editor
        editor.gpa6.buttons.addAction()
        draft = editor.gpa6Config.blocks()
        revision = self.owner.revision
        self.vader.change_profile(1)
        self.owner.write(lighting=False, save=False, revision=revision)
        until(lambda: not editor.busy)
        self.assertIn("slot", self.owner.message)
        self.assertTrue(self.owner.reloadRequired and self.owner.verifyRequired)
        self.assertEqual(editor.slot, 0)
        self.assertTrue(self.owner.dirty and editor.gpa6.buttons.actionNames)
        # Check again reads every block. Returning to the original slot
        # with different lighting must not unlock an unrelated button edit.
        self.vader.change_profile(2)
        original = self.vader.ram(4)
        self.vader.configs[2][4] = blocks.encode_lighting({"base": {"mode": 0}})
        self.owner.refresh()
        until(lambda: not editor.busy)
        self.assertTrue(self.owner.verifyRequired and not editor.editable)
        self.vader.configs[2][4] = original
        self.owner.refresh()
        until(lambda: not editor.busy)
        self.assertTrue(editor.editable and self.owner.dirty, self.owner.message)
        self.assertEqual(editor.slot, 3)
        self.assertEqual(editor.gpa6Config.blocks(), draft)
        self.owner.write(lighting=False, save=False, revision=revision)  # Previous confirmation is no longer valid.
        self.assertFalse(editor.busy)
        self.assertFalse({0xa4, 0xa0, 0xa2, 0x53, 0xa7}.intersection(cmd for cmd, _ in self.vader.history))

    def test_lighting_and_setting_writes_preserve_an_unfinished_macro(self):
        self.open_editor()
        editor = self.editor
        old = self.vader.ram(5)
        editor.gpa6.macros.create(7)
        editor.gpa6.macros.name = "Draft"
        editor.gpa6.lights.effect = 1
        self.owner.write(lighting=True, save=True, revision=self.owner.revision)
        until(lambda: not editor.busy)
        self.assertFalse(self.owner.lightingDirty, self.owner.message)
        self.assertTrue(self.owner.profileDirty)
        self.assertEqual(self.vader.stored_configs[2][5], old)
        self.owner.settings.gpa6Settings.write("sleep_time", 54)
        until(lambda: not editor.busy)
        self.assertEqual(self.vader.ram(1)[5], 54)
        self.assertEqual(editor.gpa6.macros.name, "Draft")
        self.assertTrue(editor.gpa6.macros.draftDirty)
        self.assertEqual(self.vader.ram(5), old)

    def test_switch_uses_one_verified_command_and_discards_drafts_only_on_success(self):
        self.open_editor()
        editor = self.editor
        self.vader.history = deque()
        editor.gpa6.macros.create(1)
        editor.gpa6.macros.name = "Draft"
        revision = self.owner.revision
        self.owner.switch(2, revision)
        self.owner.switch(4, revision)
        self.owner.switch(0, revision - 1)
        self.assertFalse(editor.busy)
        self.vader.faults[0xa2] = deque(["packet_error"])
        self.owner.switch(0, revision)
        until(lambda: not editor.busy)
        self.assertIn("switch", self.owner.message)
        self.assertTrue(editor.gpa6.macros.draftDirty)
        self.assertTrue(editor.editable)
        self.assertEqual(editor.slot, 3)
        self.owner.switch(1, self.owner.revision)
        until(lambda: not editor.busy)
        self.assertEqual(editor.slot, 2, self.owner.message)
        self.assertEqual(self.vader.slot, 1)
        self.assertFalse(self.owner.dirty)
        self.assertFalse(editor.gpa6.macros.draftDirty)
        self.assertEqual([cmd for cmd, _ in self.vader.history if cmd in (0xa2, 0xa4, 0xa7)], [0xa2, 0xa2])
        self.assertEqual(editor.gpa6Config.blocks()[5], self.vader.ram(5))

    def test_unconfirmed_clean_switch_stays_locked_on_reconnect(self):
        self.open_editor()
        editor = self.editor
        self.vader.faults[0xa2] = deque(["drop"])
        self.owner.switch(0, self.owner.revision)
        until(lambda: not editor.busy)
        self.assertTrue(self.owner.reloadRequired and not self.owner.dirty)
        self.owner.refresh()
        self.assertFalse(editor.busy or editor.editable)
        self.owner.reload(self.owner.revision)
        until(lambda: editor.editable)
        self.assertEqual(editor.slot, 1)

    def test_lost_switch_ack_freezes_drafts_until_a_successful_reload(self):
        self.open_editor()
        editor = self.editor
        self.vader.history = deque()
        editor.gpa6.macros.create(7)
        editor.gpa6.macros.name = "Draft"
        editor.gpa6.lights.effect = 1
        staged = editor.gpa6Config.blocks()
        self.vader.faults[0xa2] = deque(["drop"])
        self.owner.switch(0, self.owner.revision)
        until(lambda: not editor.busy)
        self.assertIn("switch unconfirmed", self.owner.message)
        self.assertEqual(self.vader.slot, 0)
        self.assertTrue(self.owner.loaded and self.owner.reloadRequired and self.owner.canReload)
        self.assertFalse(self.owner.verifyRequired)
        self.assertFalse(editor.editable)
        self.assertEqual(editor.slot, 0)
        editor.gpa6.lights.effect = 2
        self.owner.settings.gpa6Settings.write("sleep_time", 23)
        self.owner.write(lighting=True, save=True, revision=self.owner.revision)
        self.owner.switch(3, self.owner.revision)
        self.live.start("vibration", 0)
        self.assertFalse(editor.busy)
        self.assertIn("switch unconfirmed", self.owner.message)
        self.vader.faults[0xa3] = deque(["packet_error"])
        self.owner.reload(self.owner.revision)
        until(lambda: not editor.busy)
        self.assertTrue(self.owner.reloadRequired)
        self.assertEqual(editor.gpa6Config.blocks(), staged)
        self.assertTrue(editor.gpa6.macros.draftDirty)
        self.assertEqual(editor.gpa6.macros.name, "Draft")
        self.owner.reload(self.owner.revision)
        until(lambda: not editor.busy)
        self.assertTrue(editor.editable, self.owner.message)
        self.assertEqual(editor.slot, 1)
        self.assertFalse(self.owner.dirty)
        self.assertEqual([cmd for cmd, _ in self.vader.history if cmd in (0xa0, 0xa2, 0xa4, 0xa7)], [0xa2])

    def test_lost_save_ack_does_not_offer_to_resend_applied_changes(self):
        self.open_editor()
        editor = self.editor
        self.vader.history = deque()
        editor.gpa6.lights.effect = 1
        self.vader.faults[0xa7] = deque(["drop"])
        self.owner.write(lighting=True, save=True, revision=self.owner.revision)
        until(lambda: not editor.busy)
        self.assertIn("Save unconfirmed", self.owner.message)
        self.assertTrue(self.owner.reloadRequired and self.owner.lightingDirty)
        self.assertFalse(self.owner.verifyRequired)
        self.owner.revalidate()
        self.owner.refresh()
        self.assertFalse(editor.busy or editor.editable)
        self.assertEqual(editor.gpa6Config.lighting, self.vader.ram(4))
        self.owner.write(lighting=True, save=True, revision=self.owner.revision)
        self.owner.write(lighting=False, save=True, revision=self.owner.revision)
        self.assertFalse(editor.busy)
        self.owner.reload(self.owner.revision)
        until(lambda: not editor.busy)
        self.assertTrue(editor.editable, self.owner.message)
        self.assertFalse(self.owner.dirty)
        self.assertEqual(editor.gpa6.lights.effect, 1)
        self.assertEqual([cmd for cmd, _ in self.vader.history].count(0xa7), 1)

    def test_same_slot_poll_refreshes_active_checksums_and_preserves_a_conflicting_draft(self):
        self.open_editor()
        editor = self.editor
        self.vader.history = deque()

        def poll():
            self.app.selection.poll_pad()
            until(lambda: not editor.gpa6.session.probe and not editor.busy)

        revision = self.owner.revision
        poll()
        self.assertEqual(self.owner.revision, revision)
        self.assertEqual([cmd for cmd, _ in self.vader.history if cmd >= 0xa0], [0xa1])
        remapped = editor.gpa6Config.mapping.copy()
        remapped.set_activators("m1", [dict(type="simple", target="a")])
        self.vader.configs[2][5] = bytes(remapped.blob)
        poll()
        self.assertEqual(editor.gpa6Config.mapping.blob, remapped.blob)
        self.vader.global_data[5] = 23
        poll()
        self.assertEqual(editor.gpa6Config.settings()["sleep_time"], 23)
        editor.gpa6.buttons.addAction()
        self.assertTrue(self.owner.dirty)
        draft = editor.gpa6Config.blocks()
        remapped.set_activators("m2", [dict(type="simple", target="b")])
        self.vader.configs[2][5] = bytes(remapped.blob)
        poll()
        self.assertTrue(self.owner.reloadRequired)
        self.assertEqual(editor.gpa6Config.blocks(), draft)
        self.assertFalse({0xa4, 0xa0, 0xa2, 0x53, 0xa7}.intersection(cmd for cmd, _ in self.vader.history))

    def test_read_retry_checks_the_full_baseline_and_keeps_drafts(self):
        self.open_editor()
        editor = self.editor
        editor.gpa6.macros.create(7)
        editor.gpa6.macros.name = "Draft"
        editor.gpa6.lights.effect = 1
        draft = editor.gpa6Config.blocks()
        self.vader.history = deque()
        for change in (False, True):
            with self.subTest(change=change):
                self.vader.faults[0xa3] = deque(["packet_error"])
                self.owner.revalidate()
                until(lambda: not editor.gpa6.session.probe)
                self.assertTrue(self.owner.verifyRequired)
                self.assertFalse(editor.editable)
                if change:
                    self.vader.global_data[5] = 23
                self.owner.revalidate(slot_only=True)
                until(lambda: not editor.busy)
                self.assertEqual(self.owner.verifyRequired, change)
                self.assertEqual(editor.editable, not change)
                self.assertEqual(self.owner.reloadRequired, change)
                self.assertTrue(editor.gpa6.macros.draftDirty and self.owner.lightingDirty)
                self.assertEqual(editor.gpa6.macros.name, "Draft")
                self.assertEqual(editor.gpa6Config.blocks(), draft)
        self.assertFalse({0xa4, 0xa0, 0xa2, 0x53, 0xa7}.intersection(cmd for cmd, _ in self.vader.history))

    def test_returning_to_the_draft_slot_requires_the_original_bytes(self):
        self.open_editor()
        editor = self.editor
        editor.gpa6.macros.create(7)
        editor.gpa6.macros.name = "Draft"
        editor.gpa6.lights.effect = 1
        draft = editor.gpa6Config.blocks()
        self.vader.history = deque()
        self.vader.change_profile(1)
        self.owner.revalidate(slot_only=True)
        until(lambda: not editor.gpa6.session.probe)
        self.assertTrue(self.owner.verifyRequired and not editor.editable)
        self.vader.change_profile(2)
        # A1 alone would match even after this change to lighting.
        original = self.vader.ram(4)
        self.vader.configs[2][4] = blocks.encode_lighting({"base": {"mode": 0}})
        self.owner.revalidate(slot_only=True)
        until(lambda: not editor.gpa6.session.probe and not editor.busy)
        self.assertTrue(self.owner.verifyRequired and not editor.editable)
        self.assertIn(0xa3, [cmd for cmd, _ in self.vader.history])
        self.vader.configs[2][4] = original
        self.vader.history.clear()
        self.owner.revalidate(slot_only=True)
        self.assertFalse(editor.busy or editor.gpa6.session.probe)
        self.assertFalse(editor.editable)
        self.owner.refresh()
        until(lambda: not editor.busy)
        self.assertTrue(editor.editable and editor.gpa6.macros.draftDirty and self.owner.lightingDirty)
        self.assertEqual(editor.gpa6.macros.name, "Draft")
        self.assertEqual(editor.gpa6Config.blocks(), draft)
        self.assertFalse({0xa4, 0xa0, 0xa2, 0x53, 0xa7}.intersection(cmd for cmd, _ in self.vader.history))

    def test_unplug_while_staging_lighting_rechecks_the_slot_and_keeps_drafts(self):
        self.open_editor()
        editor = self.editor
        # Return to the same active profile after the controller restarts.
        self.owner.write(lighting=False, save=True, revision=self.owner.revision)
        until(lambda: not editor.busy)
        entries = [self.picker.entry(i) for i in range(self.picker.count)]
        editor.gpa6.macros.create(7)
        editor.gpa6.macros.name = "Unfinished"
        editor.gpa6.lights.effect = 1
        draft = editor.gpa6Config.blocks()
        for unplug_first in (False, True):
            with self.subTest(unplug_first=unplug_first):
                self.vader.history = deque()
                self.vader.faults[0xa4] = deque([None, None, "disconnect"])
                self.owner.write(lighting=True, save=False, revision=self.owner.revision)
                request = editor.gpa6.session.request
                self.assertTrue(request.done.wait(3))
                self.assertFalse(request.dispatched.is_set())
                if not unplug_first:
                    until(lambda: not self.owner.writing)
                    self.assertTrue(self.owner.verifyRequired)
                self.picker.devicesReceived([])
                self.vader.power_cycle()
                self.vader.present = True
                self.picker.devicesReceived(entries)
                self.owner.refresh()
                if unplug_first:
                    self.assertFalse(editor.editable or self.owner.canReload)
                until(lambda: not self.owner.writing and not editor.busy)
                self.assertTrue(editor.editable and editor.gpa6.macros.draftDirty and self.owner.lightingDirty)
                self.assertEqual(editor.gpa6.macros.name, "Unfinished")
                self.assertEqual(editor.gpa6Config.blocks(), draft)
                self.assertEqual([payload[0] for cmd, payload in self.vader.history if cmd == 0xa4], [0, 1, 1])

    def test_disconnect_during_write_rejects_late_result_even_on_same_uuid(self):
        self.open_editor()
        editor = self.editor
        editor.gpa6.buttons.addAction()
        editor.gpa6.lights.effect = 1
        entries = [self.picker.entry(i) for i in range(self.picker.count)]
        self.owner.write(lighting=False, save=False, revision=self.owner.revision)
        request = editor.gpa6.session.request
        self.assertTrue(request.done.wait(3))
        # A real disconnect, unlike a dock visit, invalidates the reply.
        self.picker.devicesReceived([])
        self.assertTrue(self.owner.writing and request.cancelled.is_set())
        self.assertFalse(editor.available or editor.busy)
        self.picker.devicesReceived(entries)
        self.owner.refresh()
        until(lambda: not self.owner.writing)
        self.assertTrue(self.owner.profileDirty and self.owner.lightingDirty)
        self.assertTrue(self.owner.reloadRequired)
        self.assertFalse(editor.editable or self.owner.verifyRequired)

    def test_shutdown_drains_a_confirmed_save_without_pumping_qt(self):
        self.open_editor()
        self.vader.history = deque()
        self.owner.write(lighting=False, save=True, revision=self.owner.revision)
        request = self.editor.gpa6.session.request
        self.assertTrue(request.dispatched.wait(3))
        self.app.shutdown()
        self.assertIsNone(self.app.thread)
        self.assertFalse(self.owner.writing or request.cancelled.is_set())
        self.assertEqual([cmd for cmd, _ in self.vader.history].count(0xa7), 1)

    def test_shutdown_cancels_a_queued_save_without_sending_a7(self):
        self.open_editor()
        self.vader.history = deque()
        port = self.app.thread.worker
        blocked = threading.Event()

        def occupied(task, io):
            blocked.set()
            io.stopping.wait(3)

        with patch("gui.jobs.devices.ScanRelays.run", occupied):
            port.refresh_sessions()
            self.assertTrue(blocked.wait(3))
            self.owner.write(lighting=False, save=True, revision=self.owner.revision)
            request = self.editor.gpa6.session.request
            self.app.shutdown()
        self.assertIsNone(self.app.thread)
        self.assertTrue(request.done.is_set() and request.cancelled.is_set())
        self.assertFalse(self.owner.writing or request.dispatched.is_set())
        self.assertNotIn(0xa7, [cmd for cmd, _ in self.vader.history])

    def test_shutdown_waits_past_the_normal_thread_timeout_for_a_restore(self):
        self.open_editor()
        editor = self.editor
        original = editor.gpa6Config.copy()
        vader_packages.export_config(self.output, original)
        self.owner.settings.gpa6Settings.write("sleep_time", 23)
        until(lambda: not editor.busy)
        editor.gpa6.lights.effect = 1
        self.owner.write(lighting=True, save=False, revision=self.owner.revision)
        until(lambda: not editor.busy)
        self.owner.chooseFile(self.owner.revision, self.url, True)
        until(lambda: not editor.busy)
        committed = threading.Event()
        send = self.vader.send

        def delayed(report, **kwargs):
            result = send(report, **kwargs)
            if report[3] == 0xa0:
                committed.set()
                time.sleep(.15)
            return result

        with patch.object(self.vader, "send", delayed), patch.object(self.app.thread, "STOP_TIMEOUT_MS", 50):
            self.owner.restore(self.owner.revision)
            self.assertTrue(committed.wait(3))
            self.assertTrue(self.owner.writing and not self.app.needsDiscard)
            self.app.shutdown()
            self.assertIsNone(self.app.thread)
        self.assertEqual({ram: self.vader.ram(ram) for ram in original.blocks()}, original.blocks())

    def test_restore_with_failed_final_read_leaves_reload_available(self):
        self.open_editor()
        editor = self.editor
        self.owner.chooseFile(self.owner.revision, self.url, False)
        until(lambda: not editor.busy)
        self.owner.settings.gpa6Settings.write("sleep_time", 54)
        until(lambda: not editor.busy)
        self.owner.chooseFile(self.owner.revision, self.url, True)
        until(lambda: not editor.busy)
        self.assertTrue(self.owner.restoreInfo)
        self.vader.history = deque()
        ram_info = gpa6.Protocol.ram_info

        def lose_final_read(protocol, ram_id):
            # Lose a remaining block after A0 and its RAM 1 verification.
            if ram_id == 4 and any(cmd == 0xa0 for cmd, _ in self.vader.history):
                raise gpa6.ReplyTimeout("lost read")
            return ram_info(protocol, ram_id)

        with patch.object(gpa6.Protocol, "ram_info", lose_final_read):
            self.owner.restore(self.owner.revision)
            until(lambda: not editor.busy)
        self.assertIn("lost read", self.owner.message)
        self.assertEqual(sum(cmd == 0xa0 for cmd, _ in self.vader.history), 1)
        self.assertFalse(self.owner.restoreInfo)
        self.assertTrue(self.owner.reloadRequired and self.owner.canReload)
        self.assertFalse(editor.editable)
        self.owner.reload(self.owner.revision)
        until(lambda: not editor.busy)
        self.assertTrue(editor.editable, self.owner.message)
        self.assertEqual(editor.gpa6Config.blocks(), vader_packages.load_config(self.output).blocks())

    def test_record_uses_chosen_free_id_and_rejects_collision_before_capture(self):
        self.open_editor()
        editor, macros = self.editor, self.editor.gpa6.macros
        macros.create(7)
        macros.newId = 7
        before = editor.gpa6Config.blocks()
        pair = [dict(key="x", delay=0, event=1), dict(key="x", delay=50, event=0)]
        with patch("flydigi.drivers.gpa6_live.record", return_value=pair) as capture:
            self.live.start("record", self.live.prepareRecording())
            self.assertFalse(editor.busy)
            self.assertIn("already used", self.owner.message)
            capture.assert_not_called()
            macros.newId = 33
            self.live.start("record", self.live.prepareRecording())
            until(lambda: not editor.busy)
            capture.assert_called_once()
        self.assertEqual(macros.macroId, 33)
        self.assertTrue(macros.draftDirty)
        self.assertEqual(editor.gpa6Config.blocks(), before)
        macros.commit()
        self.assertEqual(editor.gpa6Config.mapping.macro(33)["steps"], pair)
        self.assertEqual(macros.newId, 0)

    def test_discarding_a_recording_removes_the_update_prompt(self):
        self.open_editor()
        editor = self.editor
        steps = [dict(key="a", delay=0, event=1), dict(key="a", delay=20, event=0)]
        with patch("flydigi.drivers.gpa6_live.record", return_value=steps):
            self.live.start("record", self.live.prepareRecording())
            until(lambda: not editor.busy)
        self.assertIn("Review the recorded draft", self.owner.message)
        editor.gpa6.macros.discard()
        self.assertFalse(self.owner.dirty)
        self.assertEqual(self.owner.message, "")

    def test_rejected_recording_reports_the_editor_error_without_a_success_message(self):
        self.open_editor()
        editor = self.editor
        before = editor.gpa6Config.blocks()
        pair = [dict(key="x", delay=0, event=1), dict(key="x", delay=50, event=0)]
        for steps in ([], pair * 17, [dict(key="home", delay=0, event=1)]):
            with self.subTest(steps=len(steps)), patch("flydigi.drivers.gpa6_live.record", return_value=steps):
                self.live.start("record", self.live.prepareRecording())
                until(lambda: not editor.busy)
                self.assertFalse(self.owner.dirty)
                self.assertTrue(editor.gpa6.macros.error)
                self.assertIn(editor.gpa6.macros.error, self.owner.message)
                self.assertNotIn("Review the recorded draft", self.owner.message)
                self.assertEqual(editor.gpa6Config.blocks(), before)

    def test_cancel_during_setup_ignores_late_recorder_readiness(self):
        self.open_editor()
        editor = self.editor
        started = threading.Event()

        def delayed(ctrl, *, stop, ready, **options):
            started.set()
            self.assertTrue(stop.wait(4))
            ready()

        states = []
        editor.changed.connect(lambda: states.append(self.live.ready))
        with patch("flydigi.drivers.gpa6_live.record", side_effect=delayed):
            self.live.start("record", self.live.prepareRecording())
            request = self.live._stop
            until(started.is_set)
            self.assertFalse(self.live.ready)
            self.live.stop(self.live.operation)
            until(lambda: not editor.busy)
            self.assertIn("cancelled before capture", self.owner.message)
            self.live.start("record", self.live.prepareRecording())
            self.live.recording_ready(request)
            self.assertFalse(self.live.ready)
            self.live.stop(self.live.operation)
            until(lambda: not editor.busy)
        self.assertFalse(any(states))
        self.assertFalse(self.owner.dirty)

    def test_record_stop_produces_an_unbound_draft_and_vibration_stops_when_switching(self):
        self.open_editor()
        editor = self.editor
        self.vader.history = deque()
        steps = [dict(key="x", delay=0, event=1), dict(key="x", delay=50, event=0)]
        started = threading.Event()
        stopped = threading.Event()

        def run(ctrl, *, driver, expected_uid, expected_slot, stop, seconds, ready=None):
            self.assertEqual(driver, self.owner.driver)
            self.assertEqual(seconds, 30)
            self.assertIs(ctrl, self.vader)
            self.assertEqual((expected_uid, expected_slot), (self.vader.uid, 2))
            if ready:
                ready()
            started.set()
            self.assertTrue(stop.wait(4))
            stopped.set()
            return steps

        with patch("flydigi.drivers.gpa6_live.record", side_effect=run):
            self.live.start("record", self.live.prepareRecording())
            until(lambda: started.is_set() and self.live.ready)
            self.assertEqual(self.live.running, "record")
            self.owner.switch(3, self.owner.revision)
            self.assertEqual(editor.slot, 3)
            self.live.stop(self.live.operation)
            until(lambda: not editor.busy)
            self.assertTrue(stopped.is_set())
            self.assertFalse(self.live.ready)
            self.assertTrue(editor.gpa6.macros.draftDirty, self.owner.message)
            self.assertIn("Review the recorded draft", self.owner.message)
            self.assertEqual(editor.gpa6.macros.stepCount, 2)
            self.assertFalse(editor.gpa6Config.mapping.macros())
            editor.gpa6.macros.commit()
            self.assertEqual(editor.gpa6Config.mapping.macros()[0]["steps"], steps)
        started.clear()
        stopped.clear()
        def vibrate(pad, *, expected_slot, stop):
            self.assertIs(pad.ctrl, self.vader)
            self.assertEqual((pad.uid, expected_slot), (self.vader.uid, 2))
            started.set()
            self.assertTrue(stop.wait(4))
            stopped.set()

        with patch("flydigi.drivers.feedback.test_vibration", side_effect=vibrate):
            self.live.start("vibration", 0)
            until(started.is_set)
            self.picker.select(0)
            until(stopped.is_set)
            self.assertFalse(self.owner.loaded)
            self.assertFalse(self.live.running)
        self.assertFalse(any(cmd in (0xa2, 0xa4, 0xa7, 0x53) for cmd, _ in self.vader.history))

    def test_diagnostics_leave_open_apex_editor_and_selection_alone(self):
        until(lambda: self.app.lighting.loaded)
        self.app.lighting.effect = 2
        self.assertTrue(self.app.lighting.dirty)
        self.picker.exportSnapshot(self.vader.uid, self.url)
        self.picker.snapshotFinished(self.apex.uid, "late reply")
        self.assertTrue(self.picker.snapshotBusy)
        until(lambda: not self.picker.snapshotBusy)
        self.assertIn(self.vader.uid, self.picker.snapshotMessage)
        data = json.loads(self.output.read_text())
        self.assertEqual(data["schema"], "openflydigi.vader5.snapshot.v1")
        self.assertEqual((data["uid"], data["active_slot"]), (self.vader.uid, 2))
        self.assertEqual(self.picker.pad, "uid:" + self.apex.uid)
        self.assertIs(self.app.thread.worker.executor._ctrl, self.apex)
        self.assertTrue(self.app.lighting.dirty)
        self.assertTrue(self.app.padReady)

    def test_device_actions_follow_the_complete_probe_even_in_place(self):
        picker = self.picker
        apex, vader, legacy = (picker.entry(i) for i in range(3))
        actions = (picker.ConfigureRole, picker.DiagnosticsRole)

        def offers(row):
            return tuple(picker.data(picker.index(row, 0), role) for role in actions)

        self.assertEqual(offers(0), (False, False))
        self.assertEqual(offers(1), (True, True))
        self.assertEqual(offers(2), (False, False))
        changed = []
        picker.dataChanged.connect(lambda top, _end, roles: changed.append((top.row(), set(roles))))
        for invalid in (dict(vader5_gpa6=False), dict(format_versions=None), dict(error="Busy")):
            with self.subTest(invalid=invalid):
                changed.clear()
                picker.devicesReceived([apex, dict(vader, **invalid), legacy])
                self.assertEqual(offers(1), (False, False))
                self.assertEqual(len(changed), 1)
                self.assertEqual(changed[0][0], 1)
                self.assertTrue(set(actions) <= changed[0][1])
                picker.exportSnapshot(self.vader.uid, self.url)
                self.assertFalse(picker.snapshotBusy)
                picker.devicesReceived([apex, vader, legacy])
                self.assertEqual(offers(1), (True, True))
        shallow = registry.probe_pad(self.vader, registry.blank(self.vader.path, "pad"), deep=False)
        picker.devicesReceived([apex, shallow, legacy])
        self.assertEqual(offers(1), (False, False))
        picker.select(1)
        self.assertIsNone(picker.current_driver)
        self.assertIsNone(picker.selected_target(Driver.VADER5))
        self.assertFalse(self.output.exists())

    def test_dialog_requires_a_unique_snapshot_capable_uuid(self):
        original = self.picker.entry(1)
        requests = []
        self.picker.snapshotRequested.connect(lambda *args: requests.append(args))
        self.picker.exportSnapshot(self.apex.uid, self.url)
        self.picker.exportSnapshot(self.vader.uid[:26], self.url)
        self.picker.devicesReceived([original, dict(original, path="mock:duplicate")])
        self.picker.exportSnapshot(self.vader.uid, self.url)
        self.assertFalse(self.picker.snapshotBusy)
        self.assertEqual(requests, [])

    def test_confirmed_controller_switch_can_reach_stop_on_a_read_only_relay(self):
        self.open_editor()
        self.editor.gpa6.lights.effect = 1
        original = self.picker.pad
        selector = "uid:" + self.apex.uid
        prompts = []
        self.app.confirmPadRequested.connect(lambda *args: prompts.append(args))
        with ds5_session.claim(selector, route=ds5_session.APEX6, hide_physical=True) as publish:
            publish(masked=True)
            self.picker.refresh()
            until(lambda: self.picker.entry(0).get("relay_only"))
            self.app.selectDevice(0, False)
            self.assertEqual(prompts, [(selector, False)])
            self.assertEqual(self.picker.pad, original)
            self.assertTrue(self.owner.lightingDirty)
            self.app.confirmPad(selector, False, self.app.draftRevision)
            until(lambda: not self.app.selection.pending_selections)
            self.assertEqual(self.picker.pad, selector)
            self.assertTrue(self.app.dsmode.running)
            self.assertFalse(self.app.padReady or self.owner.loaded or self.app.dsmode.canStart)
            self.assertEqual(self.app.thread.worker.executor._selector, "")
            self.assertEqual(self.desktop.value("desktop/lastPad"), original)

    def test_no_legacy_editor_or_relay_after_selecting_or_reconnecting(self):
        legacy = mock.instance("mock:pad2")
        self.select(2, legacy)
        self.picker.select(1)
        until(lambda: self.app.thread.worker.executor._ctrl is None and not self.app.profile.loaded)
        self.assertIs(self.picker.current_driver, Driver.VADER5)
        self.assertEqual(self.picker.capabilities, {})
        self.assertEqual(self.picker.relay_target(), ds5_session.RelayTarget())
        self.assertIsNone(prefs.Prefs().primary_pad())
        self.assertFalse(self.app.padReady)
        devices = [self.picker.entry(i) for i in range(3)]
        self.picker.devicesReceived([devices[0], devices[2]])
        self.picker.exportSnapshot(self.vader.uid, self.url)
        self.assertFalse(self.picker.snapshotBusy)
        self.assertFalse(self.output.exists())
        self.picker.devicesReceived(list(reversed(devices)))
        self.assertIs(self.picker.current_driver, Driver.VADER5)
        until(lambda: not self.app.selection.pending_selections)
        self.assertEqual(self.app.thread.worker.executor._selector, "uid:" + self.vader.uid)
        self.assertEqual({cmd for cmd, _ in self.vader.history}, {1, 4, 7})

    def test_dialog_cannot_follow_a_reused_node(self):
        original = self.vader.uid
        self.vader.uid = "ee" * 13 + "000000"
        self.picker.exportSnapshot(original, self.url)
        until(lambda: not self.picker.snapshotBusy)
        self.assertIn("UUID changed", self.picker.snapshotMessage)
        self.assertFalse(self.output.exists())
        self.assertNotIn(0xa3, [cmd for cmd, _ in self.vader.history])
        self.assertTrue(self.app.padReady)


class PickerStartupTests(MockBusTests):
    def test_same_apex_uuid_on_another_path_rebinds_the_cached_connection(self):
        self.configure(("k6", "k6"), (True, False))
        first, second = mock.instance("mock:pad0"), mock.instance("mock:pad1")
        second.uid = first.uid
        self.launch()
        profile = self.app.profile
        profile.gpa6Buttons.addAction()
        self.assertTrue(profile.dirty)
        revision = profile.generation
        worker = self.app.thread.worker
        second.history.clear()
        self.configure(("k6", "k6"), (False, True))
        self.app.devices.refresh()
        until(lambda: not self.app.selection.scan_pending and not worker._pending)
        self.assertIs(worker.executor._ctrl, second)
        self.assertTrue(profile.dirty and profile.canApply)
        self.assertGreater(profile.generation, revision)
        self.assertIn(0xa3, [command for command, _ in second.history])
        self.assertFalse({0xa0, 0xa2, 0xa4, 0xa7}.intersection(command for command, _ in second.history))

    def test_busy_or_unidentified_rows_cannot_keep_a_cached_handle(self):
        self.configure(("k6",), (True,))
        self.launch()
        picker, executor = self.app.devices, self.app.thread.worker.executor
        original = picker.entry(0)
        selector = picker.pad
        for change in (dict(error="Busy"), dict(probe="busy"), dict(code="f5"),
                       dict(uid="00" * 16), dict(uid="11" * 13)):
            with self.subTest(change=change):
                picker.devicesReceived([dict(original, **change)])
                until(lambda: not self.app.selection.pending_selections)
                self.assertIsNone(executor._ctrl)
                self.assertEqual(executor._selector, "")
                self.assertEqual(picker.pad, selector)
                picker.devicesReceived([original])
                until(lambda: self.app.padReady and self.app.profile.loaded)

    def test_manual_scan_rechecks_lighting_on_both_gpa6_drivers(self):
        for spec in (dict(code="k6"), dict(code="f5", dialect="gpa6")):
            with self.subTest(spec=spec):
                mock.reset()
                self.desktop.clear()
                self.bus.write_text(json.dumps({"hide_real": True, "devices": [spec]}))
                pad = mock.instance("mock:pad0")
                app = App()
                self.addCleanup(app.shutdown)
                app.navigation.activate()
                app.start()
                controller = app.vader5.gpa6Controller if spec["code"] == "f5" else app.profile.gpa6Controller
                until(lambda: controller.ready and not app.thread.worker._pending)
                before = controller.session.baseline
                replacement = blocks.encode_lighting({
                    "base": {"mode": 4, "config": {"brightness": 27, "speed": 50}}})
                self.assertNotEqual(before.block(4), replacement)
                pad.configs[0][4] = replacement
                pad.history.clear()
                app.devices.refresh()
                until(lambda: not app.selection.scan_pending and not app.thread.worker._pending)
                self.assertEqual(controller.session.baseline.block(4), replacement)
                self.assertTrue({cmd for cmd, _ in pad.history} <= {1, 4, 7, 0xa1, 0xa3})
                app.shutdown()

    def test_legacy_profile_and_lighting_edits_require_confirmation_before_configure(self):
        for code in ("k5", "f5"):
            with self.subTest(code=code):
                mock.reset()
                self.desktop.clear()
                self.bus.write_text(json.dumps({"hide_real": True, "devices": [
                    {"code": code}, {"code": "f5", "dialect": "gpa6"}]}))
                self.launch()
                until(lambda: self.app.lighting.loaded)
                profile, picker = self.app.profile, self.app.devices
                self.assertEqual(profile.modelCode, code)
                self.assertIsNone(profile.activeController)
                destination = "uid:" + picker.entry(1)["uid"]
                prompts = []
                self.app.confirmPadRequested.connect(lambda *args: prompts.append(args))
                old_title = profile.title
                profile.title = "Local edit"
                self.app.selectDevice(1, True)
                self.assertEqual(prompts, [(destination, True)])
                self.assertEqual(profile.title, "Local edit")
                self.assertEqual(picker.currentIndex, 0)
                revision = self.app.draftRevision
                profile.title = old_title
                self.app.lighting.effect = 1
                self.assertTrue(self.app.lighting.dirty and not profile.dirty)
                self.app.confirmPad(destination, True, revision)
                self.assertEqual(picker.currentIndex, 0)
                self.app.selectDevice(1, True)
                self.assertEqual(prompts, [(destination, True)] * 2)
                self.app.confirmPad(destination, True, self.app.draftRevision)
                until(lambda: self.app.vader5.available and not profile.loaded)
                self.assertFalse(self.app.lighting.dirty)
                self.app.shutdown()

    def wait_for_queued_write(self):
        # Wait for a worker round trip after an edit that should be ignored.
        scans = []
        self.app.thread.worker.devices_changed.connect(scans.append)
        self.app.devices.refresh()
        until(lambda: scans)

    def check_relaunch(self, codes):
        self.configure(codes, (True, True))
        legacy_row, gpa6_row = codes.index("k5"), codes.index("k6")
        legacy = mock.instance(f"mock:pad{legacy_row}")
        gpa6_pad = mock.instance(f"mock:pad{gpa6_row}")
        self.launch()
        self.select(legacy_row, legacy)
        self.select(gpa6_row, gpa6_pad)
        self.select(legacy_row, legacy)
        self.assertIsNone(prefs.Prefs().primary_pad())
        self.app.shutdown()

        before = bytes(gpa6_pad.global_data)
        self.launch()
        picker = self.app.devices
        self.assertEqual(picker.currentIndex, legacy_row)
        self.assertEqual(picker.entry(picker.currentIndex)["uid"], legacy.uid)
        self.assertEqual(picker.currentLabel, "Apex 5")

        replies = []
        worker = self.app.thread.worker
        worker.settings_finished.connect(lambda reply: replies.append(reply) if reply.request.change else None)
        self.app.settings.sleepMinutes = 23
        until(lambda: replies)
        self.assertEqual([(r.request.name, r.confirmed) for r in replies], [("sleep_minutes", True)])
        # Check the handle and the device bytes independently of the picker's
        # cached row and the settings model's optimistic value.
        self.assertEqual(worker.executor._ctrl.uid, legacy.uid)
        self.assertFalse(self.app.settings.gpa6Settings.values)
        self.assertIsNone(self.app.profile.activeController)
        self.assertEqual(settings.read_status(legacy)["sleep_minutes"], 23)
        self.assertEqual(bytes(gpa6_pad.global_data), before)

    def test_relaunch_with_gpa6_first(self):
        self.check_relaunch(("k6", "k5"))

    def test_relaunch_with_legacy_first(self):
        self.check_relaunch(("k5", "k6"))

    def test_desktop_reopens_gpa6_pad_while_daemon_retains_legacy_pad(self):
        self.configure(("k5", "k6"), (True, True))
        legacy, gpa6_pad = mock.instance("mock:pad0"), mock.instance("mock:pad1")
        self.launch()
        self.app.devices.setDaemonPad("uid:" + legacy.uid)
        self.select(1, gpa6_pad)
        self.app.shutdown()
        self.launch()
        self.assertIs(self.app.thread.worker.executor._ctrl, gpa6_pad)
        self.assertTrue(self.app.settings.gpa6Settings.values)
        self.assertEqual(self.app.devices.currentIndex, 1)
        self.assertEqual(prefs.Prefs().primary_pad(), "uid:" + legacy.uid)
        self.assertEqual(self.app.devices.daemonPadIndex, 1)

    def test_daemon_choice_and_game_rules_survive_each_others_saves(self):
        self.configure(("k5", "k6"), (True, True))
        self.launch()
        game = {"id": 123, "enGameName": "Test", "isVibration": True}
        self.app._games.setGames([game])
        legacy = self.app.devices.pad
        self.app.devices.setDaemonPad(legacy)
        self.app._games.setAuto(0, False)
        self.assertEqual(prefs.Prefs().primary_pad(), legacy)
        self.app.devices.setDaemonPad("")
        self.assertFalse(prefs.Prefs().auto(game))
        self.assertIsNone(prefs.Prefs().primary_pad())
        self.assertEqual(self.app.devices.pad, legacy)

    def test_daemon_only_preference_never_chooses_the_desktop_controller(self):
        self.configure(("k6", "k5"), (True, True))
        gpa6_pad, legacy = mock.instance("mock:pad0"), mock.instance("mock:pad1")
        saved = prefs.Prefs()
        saved.set_primary_pad("uid:" + legacy.uid)
        saved.save()
        self.launch()
        self.assertIs(self.app.thread.worker.executor._ctrl, gpa6_pad)
        self.assertEqual(self.app.devices.daemonPadIndex, 1)
        self.assertFalse(self.desktop.contains("desktop/lastPad"))
        self.assertEqual(prefs.Prefs().primary_pad(), "uid:" + legacy.uid)

    def test_sole_gpa6_pad_opens_even_with_offline_preferences(self):
        self.configure(("k5", "k6"), (True, True))
        legacy, gpa6_pad = mock.instance("mock:pad0"), mock.instance("mock:pad1")
        self.launch()
        self.select(0, legacy)
        self.app.devices.setDaemonPad("uid:" + legacy.uid)
        self.app.shutdown()
        self.configure(("k5", "k6"), (False, True))
        self.launch()
        self.assertIs(self.app.thread.worker.executor._ctrl, gpa6_pad)
        self.assertEqual(self.desktop.value("desktop/lastPad"), "uid:" + legacy.uid)
        self.assertEqual(prefs.Prefs().primary_pad(), "uid:" + legacy.uid)
        self.select(0, gpa6_pad)
        self.assertEqual(self.desktop.value("desktop/lastPad"), "uid:" + gpa6_pad.uid)
        self.app.shutdown()
        self.configure(("k5", "k6"), (True, True))
        self.launch()
        self.assertIs(self.app.thread.worker.executor._ctrl, gpa6_pad)

    def test_base_apex6_can_start_its_gpa6_relay(self):
        self.configure(("k6",), (True,))
        pad = mock.instance("mock:pad0")
        pad.device_type, pad.features = 149, 0x10  # trigger VCMs and rotary grips
        with patch.object(dsmode.usbip, "module_available", return_value=True), \
                patch.object(dsmode, "start", return_value=Mock(poll=lambda: None)) as start:
            self.launch()
            self.assertTrue(self.app.dsmode.canStart)
            self.app.device.transportReceived({"third_party": True})
            self.assertFalse(self.app.dsmode.inputConflict)
            self.app.dsmode.setRunning(True)
            start.assert_called_once_with(device="uid:" + pad.uid, route=ds5_session.APEX6, motors=True,
                                          haptics=False, hide_physical=False, fusion_triggers=False)

    def test_force_trigger_relay_refuses_start_while_another_driver_owns_input(self):
        self.configure(("k5",), (True,))
        with patch.object(dsmode.usbip, "module_available", return_value=True), \
                patch.object(dsmode, "start") as start:
            self.launch()
            self.assertTrue(self.app.dsmode.canStart)
            self.app.device.transportReceived({"third_party": True})
            self.assertTrue(self.app.dsmode.inputConflict)
            self.assertFalse(self.app.dsmode.canStart)
            self.app.dsmode.setRunning(True)
            start.assert_not_called()
            self.app.device.transportReceived({"third_party": False})
            self.assertTrue(self.app.dsmode.canStart)

    def test_per_pad_relay_survives_selection_and_owns_only_its_pad(self):
        self.configure(("k6", "k5"), (True, True))
        gpa6_pad, legacy = mock.instance("mock:pad0"), mock.instance("mock:pad1")
        a, b = "uid:" + gpa6_pad.uid, "uid:" + legacy.uid
        with patch.object(dsmode.usbip, "module_available", return_value=True), \
                patch.object(dsmode, "start", return_value=Mock(poll=lambda: None)) as start:
            self.launch()
            first = self.app.dsmode
            first.motors = False
            first.hidePhysical = True
            first.fusionTriggers = True
            self.addCleanup(first._settings.remove, first._trigger_key)
            self.assertTrue(type(first)(selector=a, route=ds5_session.APEX6).fusionTriggers)
            self.addCleanup(first._settings.remove, first._hide_key)
            self.assertTrue(type(first)(selector=a, route=ds5_session.APEX6).hidePhysical)
            first.setRunning(True)
            start.assert_called_once_with(device=a, route=ds5_session.APEX6, motors=False,
                                         haptics=False, hide_physical=True, fusion_triggers=True)
            self.assertTrue(first.busy)
            self.select(1, legacy)
            second = self.app.dsmode
            self.assertFalse(second.busy)
            self.assertTrue(second.motors)
            self.assertTrue(second.supportsAdjustable)
            self.assertFalse(first.supportsAdjustable)
            self.addCleanup(second._settings.remove, second._trigger_key)
            second.adjustableTriggers = True
            self.assertTrue(type(second)(selector=b, route=ds5_session.LEGACY).adjustableTriggers)
            second.setRunning(True)
            start.assert_called_with(device=b, route=ds5_session.LEGACY, motors=True,
                                     haptics=False, hide_physical=False, adjustable_triggers=True)
            with ds5_session.claim(a, route=ds5_session.APEX6, hide_physical=True) as publish, \
                    ds5_session.claim(b) as other, \
                    ds5_session.controller(a, route=ds5_session.APEX6, motors=False, fusion_triggers=True, restartable=True), \
                    ds5_session.controller(b, route=ds5_session.LEGACY, motors=True, restartable=True):
                publish.applied("client_pid", os.getpid())
                other.applied("client_pid", os.getpid())
                publish(masked=True)
                self.app.devices.refresh()
                self.app.devices.select(0)
                first.refresh()
                self.assertIs(self.app.dsmode, first)
                # A session is published before its physical mask is ready.
                until(lambda: first.running and first.physicalHidden)
                self.assertTrue(first.fusionTriggers)
                self.assertFalse(second.fusionTriggers)
                self.assertFalse(second.hidePhysical)
                until(lambda: self.app.thread.worker.executor._selector == "")
                self.assertFalse(self.app.padReady)
                with patch.object(host_client, "stop_relay", return_value=True) as stop:
                    first.setRunning(False)
                    self.select(1, legacy)
                    until(lambda: not first.busy)
                    stop.assert_called_once_with(a)
                second.refresh()
                self.assertTrue(second.running)
                self.assertTrue(second.motors)
                self.assertNotEqual(first.logPath, second.logPath)

    def test_failed_controller_keeps_proxy_running_and_points_to_its_log(self):
        self.configure(("k5",), (True,))
        self.launch()
        model = self.app.dsmode
        owner = dict(usb=True, pid=19, client_pid=0, logged=True)
        model.update_sessions({model.selector: owner})
        self.assertTrue(model.waitingForController)
        self.assertFalse(model.controllerError)
        owner["controller_error"] = "Could not start the controller client."
        model.update_sessions({model.selector: owner})
        self.assertTrue(model.running and model.waitingForController)
        self.assertIn(owner["controller_error"], model.controllerError)
        self.assertIn(model.logPath, model.controllerError)
        owner.update(logged=False, controller_error="Controller exited with status 1.")
        model.update_sessions({model.selector: owner})
        self.assertIn("status 1", model.controllerError)
        self.assertIn("terminal", model.controllerError)
        owner.update(client_pid=42)
        model.update_sessions({model.selector: owner})
        self.assertTrue(model.running)
        self.assertFalse(model.waitingForController or model.controllerError)

    def test_idle_proxy_preserves_grip_audio_for_the_next_launch(self):
        self.configure(("k5",), (True,))
        self.launch()
        model = self.app.dsmode
        owner = dict(usb=True, pid=19, client_pid=42, restartable=True, motors=True)
        model.update_sessions({model.selector: owner})
        self.assertTrue(model.motors)
        for pid in (0, 43):
            owner.update(client_pid=pid, restartable=False, motors=False)
            model.update_sessions({model.selector: owner})
            self.assertFalse(model.canConfigure)
            self.assertTrue(model.motors)
        with patch.object(dsmode, "start") as start, patch.object(dsmode.usbip, "module_available", return_value=True):
            model.update_sessions({})
            model.setRunning(True)
            self.assertTrue(start.call_args.kwargs["motors"])

    def test_draft_and_restart_belong_to_one_controller(self):
        self.configure(("k6", "k5"), (True, True))
        self.launch()
        model = self.app.dsmode
        self.addCleanup(model._settings.remove, model._trigger_key)
        owner = dict(usb=True, native=True, pid=19, client_pid=42, restartable=True,
                     motors=True, fusion_triggers=False)
        sessions = {model.selector: owner}
        model.update_sessions(sessions)
        model.motors = False
        model.motors = True
        self.assertFalse(model.hasChanges)
        model.fusionTriggers = True
        model.update_sessions(sessions)
        self.assertTrue(model.hasChanges and model.fusionTriggers)
        owner.update(client_pid=43)
        model.update_sessions(sessions)
        self.assertFalse(model.hasChanges or model.fusionTriggers)
        with patch.object(dsmode, "restart_controller") as restart:
            restart.return_value.poll.return_value = None
            model.motors = False
            model.fusionTriggers = True
            model.applyChanges()
            model.applyChanges()
            restart.assert_called_once_with(model.selector, 43, ds5_session.APEX6, motors=False, fusion_triggers=True)
            model.update_sessions(sessions)
            self.assertTrue(model.busy)
            owner.update(client_pid=0, restartable=False)
            model.update_sessions(sessions)
            self.assertTrue(model.busy)
            self.app.devices.select(1)
            self.assertIsNot(self.app.dsmode, model)
            self.assertFalse(self.app.dsmode.busy)
            self.assertTrue(model._poll.isActive())
            owner.update(client_pid=44, restartable=True, motors=False, fusion_triggers=True)
            model.update_sessions(sessions)
            self.assertFalse(model.busy or model.hasChanges or model.motors)
            self.assertFalse(model._poll.isActive())
            self.assertTrue(model.fusionTriggers)
            self.assertTrue(model._settings.value(model._trigger_key, False, type=bool))
            self.assertFalse(self.app.dsmode.fusionTriggers)

    def test_tuning_save_failure_and_replaced_client_preserve_the_session(self):
        from flydigi.storage import trigger_tuning
        from gui.models.dsmode import DsModeModel
        model = DsModeModel(selector="uid:" + "ab" * 13, route=ds5_session.LEGACY)
        owner = dict(usb=True, pid=19, client_pid=42, restartable=True, motors=True, adjustable_triggers=True)
        sessions = {model.selector: owner}
        model.update_sessions(sessions)
        editor = model.triggerTuning
        with patch.object(trigger_tuning, "load", return_value=trigger_tuning.DEFAULTS), \
                patch.object(dsmode, "restart_controller") as restart:
            editor.reload()
            until(lambda: editor.ready)
            editor.edit("rearm_gap", 11)
            with patch.object(trigger_tuning, "save", side_effect=OSError("disk full")):
                model.applyChanges()
                until(lambda: not model.busy)
            self.assertTrue(editor.dirty and model.hasChanges)
            self.assertIn("disk full", editor.error)
            restart.assert_not_called()
            with patch.object(trigger_tuning, "save") as save:
                model.applyChanges()
                model.applyChanges()
                owner["client_pid"] = 43
                model.update_sessions(sessions)
                until(lambda: not model.busy)
                save.assert_called_once()
            restart.assert_not_called()
            self.assertTrue(model.running and model.canConfigure)

    def test_first_start_saves_tuning_before_launch(self):
        from flydigi.storage import trigger_tuning
        from gui.models.dsmode import DsModeModel
        model = DsModeModel(selector="uid:" + "ab" * 13, route=ds5_session.LEGACY)
        model.set_controls(ds5_session.RelayControls(can_start=True))
        self.addCleanup(model._settings.remove, model._trigger_key)
        model.adjustableTriggers = True
        editor = model.triggerTuning
        events = []
        with patch.object(trigger_tuning, "load", return_value=trigger_tuning.DEFAULTS), \
                patch.object(trigger_tuning, "save", side_effect=lambda config, **kw: events.append(config[0x25].rearm_gap)), \
                patch.object(dsmode, "start", side_effect=lambda **args: events.append(args["adjustable_triggers"])), \
                patch.object(dsmode.usbip, "module_available", return_value=True):
            model.update_sessions({})
            editor.reload()
            until(lambda: editor.ready)
            editor.edit("rearm_gap", 11)
            model.setRunning(True)
            until(lambda: len(events) == 2)
        self.assertEqual(events, [11, True])

    def test_apply_can_retry_saved_tuning_after_client_launch_fails(self):
        from flydigi.storage import trigger_tuning
        from gui.models.dsmode import DsModeModel
        model = DsModeModel(selector="uid:" + "ab" * 13, route=ds5_session.LEGACY)
        self.addCleanup(model._settings.remove, model._trigger_key)
        owner = dict(usb=True, pid=19, client_pid=42, restartable=True, motors=True, adjustable_triggers=True)
        sessions = {model.selector: owner}
        model.update_sessions(sessions)
        model.polling = True
        editor = model.triggerTuning
        with patch.dict(os.environ, XDG_CONFIG_HOME=str(self.bus.parent)), \
                patch.object(dsmode, "restart_controller") as restart:
            editor.reload()
            until(lambda: editor.ready)
            editor.edit("rearm_gap", 21)
            model.applyChanges()
            model.polling = False  # Leave the page while the file is being written.
            until(lambda: restart.called)
            restart.return_value.poll.return_value = 1
            model.update_sessions(sessions)
            self.assertFalse(model.busy or editor.dirty)
            self.assertTrue(model.hasChanges)
            self.assertFalse(model.polling or model._poll.isActive())
            self.assertEqual(trigger_tuning.load()[0x25].rearm_gap, 21)
            restart.return_value.poll.return_value = None
            model.applyChanges()
            self.assertEqual(restart.call_count, 2)
            owner.update(client_pid=43)
            model.update_sessions(sessions)
            self.assertFalse(model.busy or model.hasChanges or model._poll.isActive())
            editor.edit("rearm_gap", 22)
            model.adjustableTriggers = False
            model.applyChanges()
            until(lambda: restart.call_count == 3)
            restart.assert_called_with(model.selector, 43, ds5_session.LEGACY, motors=True, adjustable_triggers=False)
            self.assertEqual(trigger_tuning.load()[0x25].rearm_gap, 22)
            owner.update(client_pid=44, adjustable_triggers=False)
            model.update_sessions(sessions)
            self.assertFalse(model.busy or model.hasChanges or editor.dirty)

    def test_failed_restart_releases_controls_without_changing_the_proxy(self):
        self.configure(("k5",), (True,))
        self.launch()
        model = self.app.dsmode
        errors = []
        model.failed.connect(errors.append)
        owner = dict(usb=True, pid=19, client_pid=42, restartable=True, motors=True)
        with patch.object(dsmode, "restart_controller") as restart:
            model.update_sessions({model.selector: owner})
            model.motors = False
            model.applyChanges()
            restart.return_value.poll.return_value = 1
            model.update_sessions({model.selector: owner})
            self.assertFalse(model.busy or model.hasChanges)
            self.assertTrue(model.running and model.motors and model.canConfigure)
            self.assertIn("status 1", errors[-1])
            self.assertIn(model.logPath, errors[-1])

    def test_write_before_discovery_cannot_reach_a_pad(self):
        self.configure(("k5", "k6"), (True, True))
        legacy = mock.instance("mock:pad0")
        gpa6_pad = mock.instance("mock:pad1")
        sleep = legacy.sleep_minutes
        before = bytes(gpa6_pad.global_data)
        app = App()
        self.addCleanup(app.shutdown)
        app.start()
        # The UI thread has not received the picker's first discovery result.
        app.settings.sleepMinutes = 23
        until(lambda: app.profile.loaded and app.settings.loaded)
        self.assertEqual(settings.read_status(legacy)["sleep_minutes"], sleep)
        self.assertEqual(bytes(gpa6_pad.global_data), before)

    def test_write_while_opening_another_pad_is_ignored(self):
        # Both use the same writer, so a dialect check cannot mask a write
        # from the old editor reaching the new selection.
        self.configure(("k5", "k5"), (True, True))
        first, second = mock.instance("mock:pad0"), mock.instance("mock:pad1")
        self.launch()
        before = first.sleep_minutes, second.sleep_minutes
        self.app.devices.select(1)
        self.app.settings.sleepMinutes = 23
        self.wait_for_queued_write()
        until(lambda: self.app.thread.worker.executor._ctrl is second and self.app.settings.loaded)
        self.assertEqual((first.sleep_minutes, second.sleep_minutes), before)

    def check_reused_node(self, code, read_settings):
        self.configure((code, code), (True, True))
        first, second = mock.instance("mock:pad0"), mock.instance("mock:pad1")
        self.launch()
        before = read_settings(first), read_settings(second)
        find = registry.find

        def reused_node(selector, kinds, **kwargs):
            entry = find(selector, kinds, **kwargs)
            # The resolved node now opens the other pad of the same model.
            return {**entry, "path": first.path}

        swapped = (patch.object(registry.bus, "open_pad", return_value=first) if code == "k6"
                   else patch.object(registry, "find", side_effect=reused_node))
        with swapped:
            self.app.devices.select(1)
            until(lambda: "changed while opening" in self.app.device.error)
            self.assertEqual(self.app.devices.pad, "uid:" + second.uid)
            self.assertIsNone(self.app.thread.worker.executor._ctrl)
            self.assertFalse(self.app.padReady)
            self.assertFalse(self.app.settings.loaded)
            self.assertFalse(self.app.profile.loaded)
            self.app.settings.sleepMinutes = 23
            self.wait_for_queued_write()
        self.assertEqual((read_settings(first), read_settings(second)), before)

    def test_opening_a_different_uid_leaves_the_new_selection_offline(self):
        self.check_reused_node("k5", lambda pad: pad.sleep_minutes)

    def test_reused_gpa6_node_cannot_receive_settings(self):
        self.check_reused_node("k6", lambda pad: bytes(pad.global_data))

    def test_hotplug_keeps_the_adopted_pad(self):
        codes = ("k6", "k5")
        self.configure(codes, (False, True))
        legacy = mock.instance("mock:pad1")
        gpa6_pad = mock.instance("mock:pad0")
        self.launch()
        picker = self.app.devices
        worker = self.app.thread.worker
        self.assertEqual(picker.entry(picker.currentIndex)["uid"], legacy.uid)
        self.assertEqual(worker.executor._ctrl.uid, legacy.uid)

        self.configure(codes, (True, True))
        picker.refresh()
        until(lambda: picker.count == 2)
        self.assertEqual(picker.entry(picker.currentIndex)["uid"], legacy.uid)
        self.assertEqual(worker.executor._ctrl.uid, legacy.uid)

        self.configure(codes, (True, False))
        picker.refresh()
        until(lambda: picker.count == 1 and not self.app.device.connected)
        self.assertEqual(picker.currentIndex, -1)
        self.assertEqual(picker.pad, "uid:" + legacy.uid)
        before = bytes(gpa6_pad.global_data)
        old_sleep = legacy.sleep_minutes
        self.app.settings.sleepMinutes = 23
        self.wait_for_queued_write()
        self.assertEqual(bytes(gpa6_pad.global_data), before)
        self.assertEqual(legacy.sleep_minutes, old_sleep)

        self.configure(codes, (True, True))
        picker.refresh()
        until(lambda: picker.count == 2 and self.app.device.connected and self.app.settings.loaded)
        self.assertEqual(picker.entry(picker.currentIndex)["uid"], legacy.uid)
        self.assertEqual(worker.executor._ctrl.uid, legacy.uid)


class DesktopBacklogTests(MockBusTests):
    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ, XDG_DATA_HOME=str(self.bus.parent))
        env.start()
        self.addCleanup(env.stop)
        self.configure(("k6", "k6"), (True, True))
        self.launch()
        self.library = self.app.profile.gpa6.library
        self.selector = self.app.devices.pad
        self.pad = mock.instance("mock:pad0")

    def completed(self):
        until(lambda: not self.library.busy)
        return self.library.message

    def backup(self):
        self.library.backup(self.selector, 0, "Desk")
        self.assertIn("backed up", self.completed())
        return self.library.entries[0]["id"]

    def restore(self, entry):
        review = self.library.reviewRestore(self.selector, 0, entry)
        self.library.restore(review)

    def test_offline_export_remove_import(self):
        entry = self.backup()
        self.configure(("k6", "k6"), (False, False))
        self.app.devices.refresh()
        until(lambda: not self.app.padReady)
        target = QUrl.fromLocalFile(str(self.bus.parent / "export.json"))
        self.library.exportFile(entry, target)
        self.assertIn("exported", self.completed())
        self.library.remove(entry)
        self.assertIn("removed", self.completed())
        self.assertFalse(self.library.entries)
        self.library.importFile(target)
        self.assertIn("imported", self.completed())
        self.assertEqual(self.library.entries[0]["name"], "Desk")

    def test_library_restore_checks_reviewed_warnings_on_the_actual_destination(self):
        # A capture from an earlier release has no playback limits at capture time.
        self.pad.device_type = 150
        config = apex_profiles.read_config(self.pad)
        config.mapping.set_trigger_zones("left", [dict(start=0, stop=255, target="x")])
        config.mapping.set_activators("m1", [dict(type="toggle", target=k) for k in ("a", "b")])
        entry = apex_library.Library().add(config)
        self.library.refresh()
        self.completed()
        self.pad.main_firmware = 0x9086
        self.pad.versions = (25, 110, 10)
        self.pad.history.clear()
        self.restore(entry)
        self.assertIn("profile changed before restore", self.completed())
        self.assertFalse({0xa4, 0x53, 0xa7}.intersection(cmd for cmd, _ in self.pad.history))
        # A fresh review on the updated firmware still needs the actual
        # destination's warning identities, even for this older capture.
        self.app.reload()
        until(lambda: self.app.profile.gpa6PlaybackLimits and self.app.profile.canApply)
        with patch.object(ProfileConfig, "issues_for", return_value=()):
            review = self.library.reviewRestore(self.selector, 0, entry)
        self.library.restore(review)
        self.assertIn("Review the current playback warnings", self.completed())
        self.assertFalse({0xa4, 0x53, 0xa7}.intersection(cmd for cmd, _ in self.pad.history))
        review = self.library.reviewRestore(self.selector, 0, entry)
        self.assertIn("held after release", self.library.reviewWarnings(review))
        self.assertIn("leave an output held", self.library.reviewWarnings(review))
        original = config.playback_issues()
        # The displayed sentences can stay identical while the underlying
        # reason changes. The worker must compare structured identities.
        changed = tuple(replace(issue, code="different") for issue in original)
        with patch.object(ProfileConfig, "issues_for", return_value=changed):
            self.library.restore(review)
            self.assertIn("Review the current playback warnings", self.completed())
            self.assertFalse({0xa4, 0x53, 0xa7}.intersection(cmd for cmd, _ in self.pad.history))
        self.library.refresh()
        self.completed()
        review = self.library.reviewRestore(self.selector, 0, entry)
        translated = tuple(replace(issue, message="Translated") for issue in original)
        with patch.object(ProfileConfig, "issues_for", return_value=translated):
            self.library.restore(review)
            self.assertIn("Restored", self.completed())
        self.library.restore(review)
        self.assertFalse(self.library.busy)
        self.assertEqual(self.pad.ram(5), migration.upgrade_to_110(config.mapping.blob))

    def test_restore_and_recovery_path_after_failure(self):
        original = self.app.profile.gpa6Config.blocks()
        entry = self.backup()
        self.app.profile.gpa6Buttons.addAction()
        self.app.profile.write(False)
        until(lambda: not self.app.profile.writing)
        modified = self.app.profile.gpa6Config.blocks()
        self.assertNotEqual(original, modified)
        self.pad.faults[0xa4] = deque(["write_error"])
        self.restore(entry)
        result = self.completed()
        self.assertIn("emulated HID write failure", result)
        recovery = Path(result.split("Recovery copy at ")[1])
        self.assertEqual(apex_library.load_backup(recovery).blocks(), modified)
        self.assertTrue(self.app.profile.reloadRequired)
        self.assertFalse(self.library.reviewRestore(self.selector, 0, entry))
        self.app.reload()
        until(lambda: self.app.profile.gpa6Controller.ready)
        self.restore(entry)
        self.assertIn("Restored Desk", self.completed())
        until(lambda: self.app.profile.loaded and self.app.profile.gpa6Config.blocks() == original)
        self.assertEqual(apex_profiles.read_config(self.pad).blocks(), original)

    def test_uncertain_save_holds_gpa6_mutations_until_active_read(self):
        entry = self.backup()
        profile, settings = self.app.profile, self.app.settings
        until(lambda: settings.loaded)
        previous = settings.quickSwitch
        self.library.reviewRestore(self.selector, 0, entry)
        approved = apex_job(self.library._review.operation)
        replies = []
        self.app.thread.worker.gpa6_finished.connect(
            lambda job, _, message, __: replies.append(message) if job is approved else None)
        profile.gpa6Buttons.addAction()
        self.pad.history = deque()
        self.pad.faults[0xa7] = deque(["drop"])
        failed_settings, failed_reads = [], []
        settings.failed.connect(lambda message, _: failed_settings.append(message))
        self.app.thread.worker.profile_load_failed.connect(failed_reads.append)
        # Inject an already approved edit behind the worker's Save. The
        # Device page no longer accepts new edits while Save is in flight.
        from flydigi.application.settings import SettingChange
        profile.write(True)
        self.assertFalse(settings.gpa6Settings.editable)
        settings._enqueue(SettingChange(self.pad.uid, "quick_switch", not previous))
        self.app.thread.worker.gpa6_job(approved)
        profile.loadRequested.emit(2)
        until(lambda: not profile.writing and replies)
        self.assertIn("Reload", replies[0])
        until(lambda: failed_settings and failed_reads)
        self.assertEqual(settings.quickSwitch, previous)
        self.assertEqual(failed_reads, [2])
        self.assertTrue(profile.reloadRequired and profile.dirty)
        commands = [cmd for cmd, _ in self.pad.history]
        self.assertFalse({0xa0, 0xa2, 0xa4, 0x53, 0xa7}.intersection(commands[commands.index(0xa7) + 1:]))
        self.app.reload()
        until(lambda: profile.canApply)
        observed = []
        settings.observed.connect(observed.append)
        settings.quickSwitch = not previous
        # The mock records A0 before the worker reads back the setting and releases the profile.
        until(lambda: observed and profile.gpa6Controller.ready)
        self.assertEqual(observed[-1]["quick_switch"], not previous)
        self.assertTrue(any(cmd == 0xa0 for cmd, _ in self.pad.history))
        self.restore(entry)
        self.assertIn("Restored Desk", self.completed())

    def test_delayed_restore_refuses_changed_slot_and_changed_controller(self):
        entry = self.backup()
        self.pad.change_profile(1)
        self.restore(entry)
        self.assertIn("slot", self.completed())
        second = mock.instance("mock:pad1")
        self.select(1, second)
        with patch.object(apex_profiles.Apex6, "restore") as write:
            self.restore(entry)
            self.assertIn("controller changed", self.completed())
            write.assert_not_called()
        self.assertEqual(len(self.library.entries), 1)

    def test_delayed_screen_upload_cannot_follow_picker(self):
        self.select(1, mock.instance("mock:pad1"))
        with patch("gui.jobs.live.upload_screen") as upload:
            self.app.requestScreenUpload.emit([], 100, False, self.selector, "k6")
            until(lambda: "changed before screen" in self.app.device.error)
            upload.assert_not_called()

    def test_vibration_can_be_stopped_while_worker_owns_pad(self):
        started = threading.Event()
        with patch("flydigi.drivers.feedback.ProfileVibrationTest") as test:
            test.return_value.__enter__.return_value.tick.side_effect = started.set
            live = self.app.profile.gpa6Controller.live
            live.start("vibration", 0)
            stop = live._stop
            until(started.is_set)
            live.stop(live.operation)
            until(lambda: not self.app.vibrationTesting)
            bound = test.call_args.args[0]
            self.assertIs(bound.ctrl, self.pad)
            self.assertEqual(bound.uid, self.pad.uid)
            test.assert_called_once_with(bound, expected_slot=self.pad.slot, stop=stop)
            test.return_value.__exit__.assert_called_once()


class ApexQuickSwitchTests(MockBusTests):
    def open_pad(self, sku, firmware):
        self.bus.write_text(json.dumps({"hide_real": True, "devices": [
            dict(kind="pad", code="k6", device_type=sku, firmware=firmware)]}))
        self.launch()
        pad = mock.instance("mock:pad0")
        until(lambda: self.app.lighting.canWrite)
        # Default mock slots have identical bytes. A marker-only update must
        # not look like the mapping and lighting actually changed.
        pad.configs[2][5] = xmul.timing(pad.configs[2][5], long_ms=4321)
        pad.configs[2][4] = blocks.encode_lighting({
            "base": {"mode": 4, "config": {"brightness": 27, "speed": 50}},
            "vibration": False})
        pad.history = deque()
        return pad

    def assert_running_editors(self, pad):
        profile, lights = self.app.profile, self.app.lighting
        self.assertEqual(pad.slot, 2)
        self.assertEqual((profile.cfgId, profile.gpa6Controller.active_slot, profile.gpa6Config.cfg_id), (2, 2, 2))
        self.assertEqual(bytes(profile.gpa6Config.mapping.blob), pad.ram(5))
        self.assertEqual(profile.gpa6Config.lighting, pad.ram(4))
        self.assertEqual((lights.effect, lights.brightness), (4, 27))
        self.assertTrue(profile.canApply and lights.canWrite)
        self.assertFalse(profile.dirty or lights.dirty)
        self.assertFalse(any(cmd in (0xa2, 0xa4, 0xa7) for cmd, _ in pad.history))

    def check_shortcuts(self, sku, firmware):
        pad = self.open_pad(sku, firmware)
        profile, lights = self.app.profile, self.app.lighting
        pad.change_profile(2)
        self.app.pollProfile()
        until(lambda: profile.gpa6Controller.active_slot == 2 and not profile.refreshing)
        self.assert_running_editors(pad)

        pad.change_profile(3)
        self.app.reload()
        until(lambda: profile.cfgId == 3 and profile.canApply and lights.canWrite)
        self.assertEqual(profile.gpa6Config.cfg_id, pad.slot)
        self.assertEqual(profile.gpa6Config.lighting, pad.ram(4))

        # A second shortcut just before a write must be caught on the
        # worker, without depending on the GUI's next status poll.
        profile.gpa6Buttons.addAction()
        lights.effect = 2
        pad.change_profile(1)
        profile.write(True)
        until(lambda: not profile.writing)
        lights.write(True)
        until(lambda: not lights.writing)
        self.assertEqual(pad.slot, 1)
        self.assertTrue(profile.dirty and lights.dirty)
        self.assertFalse(any(cmd in (0xa2, 0xa4, 0xa7) for cmd, _ in pad.history))
        self.app.reload()
        until(lambda: profile.cfgId == 1 and profile.canApply and lights.canWrite)
        self.assertFalse(profile.dirty or lights.dirty)
        self.assertEqual(pad.slot, 1)

    def check_disconnected_receiver(self, refresh, trigger):
        pad = self.open_pad(150, "9.0.8.6")
        self.app.selection.info_timer.stop()
        self.app.selection.devices_timer.stop()
        worker = self.app.thread.worker
        until(lambda: not worker._pending)
        profile = self.app.profile
        profile.gpa6Buttons.addAction()
        draft = profile.gpa6Config.freeze()
        received = []
        worker.info_changed.connect(received.append)
        worker.gpa6_status.connect(received.append)
        worker.versions_changed.connect(received.append)
        send = pad.send

        def disconnect_on_reply(report, **kwargs):
            result = send(report, **kwargs)
            if report[3] == trigger:
                pad.present = False
            return result

        pad.history.clear()
        with patch.object(pad, "send", disconnect_on_reply):
            getattr(worker, refresh)()
            until(lambda: not worker._pending)
        self.assertFalse(received)
        self.assertFalse(self.app.selection.ready or profile.canApply or self.app.lighting.canWrite)
        self.assertTrue(profile.dirty)
        self.assertEqual(profile.gpa6Config.freeze(), draft)
        self.assertIn("disconnected", self.app.device.error)
        self.assertEqual(pad.history[-1][0], trigger)
        self.assertFalse(set(cmd for cmd, _ in pad.history) - {1, 0xa1})

    def test_status_poll_rechecks_receiver_before_reporting_an_unchanged_slot(self):
        self.check_disconnected_receiver("refresh_status", 0xa1)

    def test_info_poll_rechecks_receiver_before_publishing_either_report(self):
        self.check_disconnected_receiver("refresh_info", 0xa1)

    def test_transport_poll_rechecks_receiver_before_reporting_firmware(self):
        self.check_disconnected_receiver("refresh_transport", 1)

    def test_failed_reload_status_does_not_transfer_discard_to_a_later_poll(self):
        pad = self.open_pad(150, "9.0.8.6")
        self.app.selection.info_timer.stop()
        self.app.selection.devices_timer.stop()
        worker = self.app.thread.worker
        until(lambda: not worker._pending)
        profile, lights = self.app.profile, self.app.lighting
        profile.gpa6Buttons.addAction()
        lights.effect = 2
        lights.speed = 77
        draft = profile.gpa6Config.freeze()
        pad.faults[0xa1] = deque(["packet_error"] * 3)
        self.app.reload()
        until(lambda: not worker._pending)
        self.assertFalse(self.app.selection.ready)
        self.assertTrue(profile.dirty and lights.dirty)

        pad.faults.clear()
        self.app.selection.poll_pad()
        until(lambda: not worker._pending)
        self.assertTrue(profile.canApply and lights.canWrite)
        self.assertTrue(profile.dirty and lights.dirty)
        self.assertEqual(profile.gpa6Config.freeze(), draft)
        self.assertEqual(lights.speed, 77)
        self.assertFalse({0xa2, 0xa4, 0xa7}.intersection(cmd for cmd, _ in pad.history))

        self.app.reload()
        until(lambda: not worker._pending)
        self.assertFalse(profile.dirty or lights.dirty)

    def test_base_apex6(self):
        self.check_shortcuts(152, "9.0.4.1")

    def test_pro_apex6(self):
        self.check_shortcuts(150, "9.0.8.6")

    def test_lighting_save_refuses_an_unreviewed_mapping_or_motor_change(self):
        pad = self.open_pad(150, "9.0.8.6")
        profile, lights = self.app.profile, self.app.lighting
        original = profile.reviewedSnapshot
        for domain in ("mapping", "motors"):
            for dirty in (False, True):
                with self.subTest(domain=domain, dirty=dirty):
                    # Each refusal locks both editors until the next complete
                    # review. Start every case from a fresh running snapshot.
                    pad.configs[0][5] = original.block(5)
                    pad.maps[0][24] = original.block(6)[24]
                    profile.gpa6Controller.reload(profile.generation)
                    until(lambda: lights.canWrite)
                    pad.configs[0][5] = pad.configs[2][5] if domain == "mapping" else original.block(5)
                    pad.maps[0][24] = 45 if domain == "motors" else original.block(6)[24]
                    lights.effect = 2 if dirty else 0
                    pad.history.clear()
                    lights.write(True)
                    self.assertTrue(lights.writing)
                    until(lambda: not lights.writing)
                    self.assertFalse(any(c in (0x53, 0xa2, 0xa7) or (c == 0xa4 and b[0] == 2)
                                         for c, b in pad.history))
                    self.assertIsNone(pad.transfer)
                    self.assertEqual(pad.ram(4), original.block(4))
                    self.assertTrue(profile.reviewedSnapshot.same_baseline(original))
                    self.assertEqual(lights.dirty, dirty)
                    self.assertIn("changed", self.app.device.error.lower())

    def test_lighting_save_needs_the_reviewed_profile_for_this_editor(self):
        pad = self.open_pad(152, "9.0.4.1")
        baseline = self.app.profile.reviewedSnapshot
        worker = self.app.thread.worker
        failures = []
        worker.gpa6_finished.connect(lambda *args: failures.append(args))
        # A missing baseline or inconsistent slot cannot even be submitted.
        with self.assertRaises((ValueError, gpa6.ProtocolError)):
            EditorWrite(None, baseline, lighting=True, save=True)
        with self.assertRaises(gpa6.ProtocolError):
            EditorWrite.for_lighting(replace(baseline, slot=2), pad.ram(4), save=True)
        stale = EditorWrite.for_lighting(baseline, pad.configs[2][4], save=False).candidate
        job = apex_job(EditorWrite.for_lighting(stale, pad.ram(4), save=True))
        worker.gpa6_job(job)
        until(lambda: failures)
        self.assertIs(failures[0][0], job)
        self.assertIsNone(failures[0][1])
        self.assertTrue(failures[0][3])
        self.assertFalse({0x53, 0xa2, 0xa4, 0xa7}.intersection(cmd for cmd, _ in pad.history))

    def test_lighting_save_excludes_mapping_draft_and_keeps_later_edits(self):
        pad = self.open_pad(152, "9.0.4.1")
        profile, lights = self.app.profile, self.app.lighting
        original = pad.ram(5)
        profile.gpa6Buttons.addAction()
        draft = bytes(profile.gpa6Config.mapping.blob)
        self.assertNotEqual(draft, original)
        lights.effect = 2
        lights.speed = 55
        lights.write(True)
        lights.speed = 81
        until(lambda: not lights.writing)
        self.assertEqual(sum(cmd == 0xa7 for cmd, _ in pad.history), 1)
        self.assertEqual(pad.ram(5), original)
        self.assertEqual(bytes(profile.gpa6Config.mapping.blob), draft)
        self.assertTrue(profile.dirty and lights.dirty)
        self.assertEqual(lights.speed, 81)
        self.assertEqual(blocks.lighting_config(pad.ram(4))["base"]["config"]["speed"], 55)
        self.assertEqual(profile.reviewedSnapshot.block(4), pad.ram(4))

    def test_return_to_dirty_slot_requires_the_complete_original_baseline(self):
        pad = self.open_pad(150, "9.0.8.6")
        profile, lights = self.app.profile, self.app.lighting
        profile.gpa6Buttons.addAction()
        for changed in (False, True):
            pad.change_profile(2)
            self.app.pollProfile()
            until(lambda: profile.gpa6Controller.active_slot == 2)
            self.assertFalse(profile.canApply or lights.canWrite)
            if changed:
                pad.configs[0][4] = pad.configs[2][4]
            pad.change_profile(0)
            pad.history.clear()
            self.app.pollProfile()
            until(lambda: profile.reloadRequired or profile.canApply)
            self.assertIn(0xa3, {cmd for cmd, _ in pad.history})
            self.assertTrue(profile.dirty)
            self.assertEqual(profile.reloadRequired, changed)
            self.assertEqual(lights.canWrite, not changed)
            self.assertFalse({0xa2, 0xa4, 0xa7}.intersection(cmd for cmd, _ in pad.history))

    def test_same_slot_remap_updates_the_clean_domain_and_protects_lighting_edits(self):
        pad = self.open_pad(150, "9.0.8.6")
        profile, lights = self.app.profile, self.app.lighting
        lights.effect = 2
        pad.configs[0][5] = pad.configs[2][5]
        self.app.pollProfile()
        until(lambda: bytes(profile.gpa6Config.mapping.blob) == pad.ram(5))
        self.assertTrue(lights.dirty and lights.canWrite)
        self.assertEqual(lights.effect, 2)
        self.assertFalse(profile.dirty)
        reviewed = self.app.settings.sleepMinutes
        pad.global_data[5] = 23
        pad.history.clear()
        self.app.pollProfile()
        # A change to the shared global block conflicts with the dirty
        # lighting review. Keep all four displayed domains on that review.
        until(lambda: profile.reloadRequired)
        self.assertEqual(self.app.settings.sleepMinutes, reviewed)
        self.assertFalse(self.app.settings.gpa6Settings.editable)
        self.assertEqual(lights.effect, 2)
        self.assertTrue(lights.dirty)
        self.app.reload()
        until(lambda: not profile.reloadRequired and self.app.settings.sleepMinutes == 23)
        self.assertFalse({0xa0, 0xa2, 0xa4, 0xa7}.intersection(cmd for cmd, _ in pad.history))

    def test_failed_discard_does_not_authorize_losing_edits_on_a_later_recheck(self):
        pad = self.open_pad(150, "9.0.8.6")
        profile, lights = self.app.profile, self.app.lighting
        profile.gpa6Buttons.addAction()
        lights.effect = 2
        original = pad.ram(5)
        pad.configs[0][5] = pad.configs[2][5]
        self.app.pollProfile()
        until(lambda: profile.verifyRequired)
        with patch.object(apex_profiles.Apex6, "read", side_effect=gpa6.ReplyTimeout("lost read")):
            self.app.reload()
            until(lambda: not self.app.thread.worker._pending)
        self.assertTrue(profile.verifyRequired and profile.dirty and lights.dirty)
        pad.configs[0][5] = original
        profile.checkAgain()
        until(lambda: profile.canApply)
        self.assertTrue(profile.dirty and lights.dirty and lights.canWrite)
        self.assertEqual(lights.effect, 2)

    def check_draft(self, sku, firmware, *, lighting):
        pad = self.open_pad(sku, firmware)
        profile, lights = self.app.profile, self.app.lighting
        if lighting:
            lights.effect = 2
            lights.speed = 79
        else:
            profile.gpa6Buttons.addAction()
        mapping = bytes(profile.gpa6Config.mapping.blob)
        pad.change_profile(2)
        self.app.pollProfile()
        until(lambda: profile.gpa6Controller.active_slot == 2 and not profile.refreshing)
        self.assertEqual(profile.cfgId, 0)
        self.assertFalse(profile.canApply or profile.canSaveToFlash or lights.canWrite)
        profile.write(True)
        lights.write(True)
        self.assertFalse(profile.writing or lights.writing)
        self.assertEqual((profile.dirty, lights.dirty), (not lighting, lighting))
        self.assertEqual(bytes(profile.gpa6Config.mapping.blob), mapping)
        if lighting:
            self.assertEqual((lights.effect, lights.speed), (2, 79))

        self.app.reload()
        until(lambda: profile.cfgId == 2 and profile.canApply and lights.canWrite)
        self.assert_running_editors(pad)

    def test_dirty_mapping_keeps_both_editors_on_the_old_profile(self):
        self.check_draft(152, "9.0.4.1", lighting=False)

    def test_dirty_lighting_keeps_both_editors_on_the_old_profile(self):
        self.check_draft(150, "9.0.8.6", lighting=True)

    def check_late_edit(self, sku, firmware, *, lighting):
        pad = self.open_pad(sku, firmware)
        profile, lights = self.app.profile, self.app.lighting
        observed = []

        def edit_during_read(request):
            # This GUI connection runs after submission to the worker and
            # before Qt can deliver its reply, without any timing sleeps.
            observed.append((profile.canApply, lights.canWrite))
            if lighting:
                lights.effect = 2
            else:
                profile.gpa6Buttons.addAction()

        profile.gpa6Controller.requested.connect(
            lambda job: edit_during_read(job) if isinstance(job.operation, Read) else None)
        pad.change_profile(2)
        self.app.pollProfile()
        until(lambda: observed and not profile.refreshing)
        self.assertEqual(observed, [(False, False)])
        self.assertEqual(profile.cfgId, 0)
        self.assertEqual((profile.dirty, lights.dirty), (not lighting, lighting))
        if lighting:
            self.assertEqual(lights.effect, 2)
        else:
            self.assertTrue(profile.gpa6Buttons.actionNames)
        self.assertFalse(profile.canApply or lights.canWrite)
        self.assertEqual(pad.slot, 2)
        self.assertFalse(any(cmd in (0xa2, 0xa4, 0xa7) for cmd, _ in pad.history))

    def test_a_mapping_edit_during_refresh_survives_the_reply(self):
        self.check_late_edit(150, "9.0.8.6", lighting=False)

    def test_a_lighting_edit_during_refresh_survives_the_reply(self):
        self.check_late_edit(152, "9.0.4.1", lighting=True)


class QueuedProfileTests(MockBusTests):
    def launch_pads(self, *codes):
        self.configure(codes, [True] * len(codes))
        self.launch()
        self.worker = self.app.thread.worker
        self.first = mock.instance("mock:pad0")
        self.assertIs(self.worker.executor._ctrl, self.first)

    def hold_apply(self, save):
        profile = self.app.profile
        if profile.activeController is not None:
            profile.gpa6Buttons.addAction()
            signal, writer = profile.gpa6Controller.requested, self.worker.gpa6_job
        else:
            profile.title = "Edited"
            signal, writer = profile.writeRequested, self.app.editing.submit_legacy_profile
        # Keep the exact signal arguments produced by Apply until after the
        # picker and worker have finished switching. Delivery then goes
        # through the ordinary queued Qt connection on the worker thread.
        submitted = []
        def capture(*args):
            submitted.append(args)

        signal.disconnect(writer)
        signal.connect(capture)
        try:
            profile.write(save)
        finally:
            signal.disconnect(capture)
            signal.connect(writer)
        self.assertEqual(len(submitted), 1)
        return signal, submitted[0]

    def check_device_switch(self, source, destination):
        self.launch_pads(source, destination)
        signal, request = self.hold_apply(save=True)
        second = mock.instance("mock:pad1")
        self.select(1, second)
        refusals = []
        self.worker.profile_write_refused.connect(refusals.append)
        if source == "k6":
            # The old job already owns a cancelled token, so it may be
            # rejected before the new handle is even consulted.
            self.assertTrue(request[0].cancelled.is_set())
            self.worker.gpa6_finished.connect(
                lambda job, observed, *_: refusals.append(job) if job is request[0] and observed is None else None)
        with patch.object(legacy_profiles, "write_config") as legacy_write, \
                patch("flydigi.drivers.apex_profiles.Apex6.write_editor") as gpa6_write:
            signal.emit(*request)
            until(lambda: refusals)
            legacy_write.assert_not_called()
            gpa6_write.assert_not_called()
        self.assertTrue(self.app.padReady)
        self.assertTrue(self.app.device.connected)
        self.assertFalse(self.app.profile.writing)
        self.assertFalse(self.app.profile.dirty)

    def test_gpa6_apply_after_switch_to_legacy(self):
        self.check_device_switch("k6", "k5")

    def test_legacy_apply_after_switch_to_gpa6(self):
        self.check_device_switch("k5", "k6")

    def test_apply_after_switch_to_another_legacy_pad(self):
        self.check_device_switch("k5", "k5")

    def test_apply_after_switch_to_another_gpa6_pad(self):
        self.check_device_switch("k6", "k6")

    def check_turbo_edit_during_write(self, code, save):
        self.launch_pads(code)
        profile = self.app.profile
        before = profile.slots.stored(0)
        row = profile.keys.rowForKey("b")
        profile.keys.setTurbo(row, 10)
        signal, request = self.hold_apply(save)
        submitted = legacy_codec.pack_config(profile.config)
        profile.keys.setTurbo(row, 20)
        profile.title = "Later edit"
        signal.emit(*request)
        until(lambda: profile.slots.stored(0) != before)

        self.assertEqual(legacy_codec.MappingConfig(self.first.blobs[0]).mapping("b")[2], 10)
        expected = legacy_codec.unpack_config(submitted)
        if save:
            expected.data_version = self.first.saved_version
        self.assertEqual(profile.slots.stored(0), legacy_codec.pack_config(expected))
        self.assertEqual(profile.keys.turboAt(row), 20)
        self.assertEqual(profile.title, "Later edit")
        self.assertTrue(profile.dirty)
        self.assertEqual(profile.saveNeeded, not save)
        self.assertFalse(profile.writing)

        profile.write(True)
        until(lambda: not profile.dirty)
        saved = legacy_codec.MappingConfig(self.first.saved[0])
        self.assertEqual(saved.mapping("b")[2], 20)
        self.assertEqual(saved.title, "Later edit")

    def test_vader_turbo_edit_during_save(self):
        self.check_turbo_edit_during_write("f5", True)

    def test_apex5_turbo_edit_during_apply(self):
        self.check_turbo_edit_during_write("k5", False)

    def test_undo_while_applying_survives_reconnect_refresh(self):
        self.launch_pads("k5")
        profile = self.app.profile
        original = profile.title
        signal, request = self.hold_apply(save=False)
        profile.title = original
        # The undo matches the old baseline until the first write completes.
        self.assertFalse(profile.dirty)
        self.app.editing.read_the_rest(keep_edits=True)
        self.assertTrue(profile.writing)
        signal.emit(*request)
        until(lambda: not profile.writing)
        self.assertEqual(legacy_codec.MappingConfig(self.first.blobs[0]).title, "Edited")
        self.assertEqual(profile.title, original)
        self.assertTrue(profile.dirty)

    def test_legacy_save_after_hardware_slot_change_preserves_both_slots(self):
        self.launch_pads("k5")
        signal, request = self.hold_apply(save=True)
        before = {slot: bytes(blob) for slot, blob in self.first.blobs.items()}
        self.first.active = 1
        refusals = []
        self.worker.profile_write_refused.connect(refusals.append)
        signal.emit(*request)
        until(lambda: refusals and not self.app.profile.writing)
        self.assertEqual(self.first.blobs, before)
        self.assertFalse(self.first.saved)
        self.assertEqual(self.first.active, 1)
        self.assertTrue(self.app.profile.dirty)
        self.first.active = 0
        self.app.profile.write(True)
        until(lambda: not self.app.profile.dirty)
        self.assertEqual(self.first.saved[0], self.first.blobs[0])
        self.assertNotEqual(self.first.saved[0], before[0])

    def test_legacy_save_refuses_an_identical_profile_in_the_other_bank(self):
        self.launch_pads("k5")
        signal, request = self.hold_apply(save=True)
        self.first.blobs[4] = self.first.blobs[0].copy()
        self.first.macro_blobs[4] = self.first.macro_blobs[0].copy()
        self.first.active = 4
        signal.emit(*request)
        until(lambda: not self.app.profile.writing)
        self.assertFalse(self.first.saved)
        self.assertEqual(self.first.active, 4)
        self.assertEqual(self.first.blobs[0], self.first.blobs[4])
        self.assertTrue(self.app.profile.dirty)
        self.assertFalse(self.app.profile.reloadRequired)

    def test_switch_alias_read_retains_the_exact_bank_for_apply(self):
        self.launch_pads("k5")
        self.first.blobs[4] = self.first.blobs[0].copy()
        self.first.macro_blobs[4] = self.first.macro_blobs[0].copy()
        self.first.led_slots[4] = self.first.led_blob.copy()
        read = self.first._read
        profile = self.app.profile
        profile.select(1)
        until(lambda: profile.loaded and profile.slots.active == 1)
        with patch.object(self.first, "_read", side_effect=lambda packet: read([4, *packet[1:]])):
            profile.select(0)
            until(lambda: profile.loaded and profile.slots.active == 0)
        self.assertEqual((profile.cfgId, profile.config.cfg_id), (0, 4))
        self.assertFalse(profile.canEditXInputSlot)
        profile.title = "Switch"
        profile.write(True)
        until(lambda: not profile.writing)
        self.assertFalse(profile.dirty)
        self.assertEqual(set(self.first.saved), {4})

    def test_legacy_apply_cannot_verify_an_inactive_slot_without_switching(self):
        self.launch_pads("k5")
        before = {slot: bytes(blob) for slot, blob in self.first.blobs.items()}
        self.first.active = 1
        self.app.requestStatus.emit()
        until(lambda: self.app.profile.slots.active == 1)
        self.app.profile.title = "Bench"
        self.app.profile.write(False)
        self.assertFalse(self.app.profile.writing)
        self.assertTrue(self.app.profile.dirty)
        self.assertEqual(self.first.active, 1)
        self.assertEqual(self.first.blobs, before)
        self.assertFalse(self.first.saved)

    def test_external_turbo_change_is_not_lost_to_an_adjacent_key(self):
        self.launch_pads("k5")
        profile = self.app.profile
        other = legacy_codec.MappingConfig(self.first.blobs[0])
        other.set_mapping("b", "b", keys.TURBO_WHILE_HELD, 15)
        self.first.blobs[0][:] = other.blob
        profile.keys.setTurbo(profile.keys.rowForKey("a"), 10)
        profile.write(True)
        until(lambda: not profile.writing)
        self.assertTrue(profile.dirty)
        self.assertEqual(profile.keys.turboAt(profile.keys.rowForKey("a")), 10)
        self.assertEqual(self.first.blobs[0], other.blob)
        self.assertIn("changed on the pad", self.app.device.error)
        self.assertFalse(self.first.saved)

    def check_fast_selection(self, model):
        self.launch_pads(model)
        profile = self.app.profile

        for slot in (1, 2, 1):
            profile.select(slot)
        until(lambda: profile.loaded and profile.slots.active == 1)
        self.assertEqual(profile.cfgId, 1)
        self.assertEqual(self.first.active, 1)
        for slot in (2, 1, 3):
            profile.select(slot)
        until(lambda: profile.loaded and profile.slots.active == 3)
        self.assertEqual(profile.cfgId, 3)
        self.assertEqual(self.first.active, 3)

    def test_fast_selection_apex5(self):
        self.check_fast_selection("k5")

    def test_fast_selection_vader(self):
        self.check_fast_selection("f5")

    def test_lost_lighting_save_blocks_queued_gpa6_profile_save_even_when_ram_matches(self):
        self.launch_pads("k6")
        profile, lights = self.app.profile, self.app.lighting
        until(lambda: lights.canWrite)
        lights.effect = 1
        lights.write(False)
        until(lambda: not lights.writing)
        self.assertTrue(lights.saveNeeded)
        baseline = self.first.ram(5)
        profile.gpa6Buttons.addAction()
        self.first.history = deque()
        self.first.faults[0xa7] = deque(["drop"])
        # Both enter the queue before the model can see the first failure.
        # Save alone does not change RAM, so comparing baselines cannot
        # detect the unconfirmed A7 when dispatching the second request.
        lights.write(True)
        profile.write(True)
        until(lambda: not lights.writing and not profile.writing)
        self.assertEqual([cmd for cmd, _ in self.first.history if cmd in (0xa4, 0xa7)], [0xa7])
        self.assertTrue(profile.reloadRequired and profile.dirty and lights.saveNeeded)
        self.assertEqual(self.first.ram(5), baseline)
        self.app.reload()
        until(lambda: profile.canApply and lights.canWrite)
        profile.gpa6Buttons.addAction()
        profile.write(False)
        until(lambda: not profile.writing)
        self.assertNotEqual(self.first.ram(5), baseline)
        self.assertFalse(profile.dirty)

    def test_lost_gpa6_lighting_save_holds_both_drafts_through_poll_and_failed_reload(self):
        self.configure(("k6", "k6"), (True, True))
        pad = mock.instance("mock:pad0")
        pad.versions = (25, 110, 10)
        pad.history = deque()
        self.launch()
        profile, lights = self.app.profile, self.app.lighting
        until(lambda: lights.canWrite)
        profile.gpa6Macros.create(7)
        profile.gpa6Macros.name = "Draft"
        lights.effect = 1
        pad.faults[0xa7] = deque(["drop"])
        lights.write(True)
        until(lambda: not lights.writing)
        self.assertIn("Save unconfirmed", self.app.device.error)
        self.assertEqual(pad.ram(4), lights._edited.blob)
        self.assertTrue(profile.reloadRequired)
        self.assertFalse(profile.canApply or profile.canSaveToFlash or lights.canWrite)
        # A reconnect refreshes telemetry, but cannot independently
        # publish settings while a full profile review is locked.
        worker = self.app.thread.worker
        refreshed, errors = [], []
        worker.info_changed.connect(refreshed.append)
        worker.failed.connect(errors.append)
        self.app.requestInfo.emit()
        until(lambda: refreshed and not worker._pending)
        self.assertTrue(profile.reloadRequired)
        self.assertFalse(self.app.settings.gpa6Settings.editable)
        self.assertFalse(profile.canApply or lights.canWrite)
        lights.write(True)
        self.assertFalse(lights.writing)
        with patch.object(apex_profiles.Apex6, "read", side_effect=gpa6.ReplyTimeout("lost read")):
            self.app.reload()
            until(lambda: any("lost read" in message for message in errors))
        self.assertTrue(profile.reloadRequired and lights.dirty and profile.gpa6Macros.draftDirty)
        self.assertEqual(profile.gpa6Macros.name, "Draft")
        self.assertEqual(lights.effect, 1)
        self.app.reload()
        until(lambda: profile.canApply and lights.canWrite)
        self.assertFalse(profile.reloadRequired or profile.dirty or lights.dirty)
        self.assertEqual(lights.effect, 1)
        self.assertEqual(profile.gpa6Config.mapping.blob, pad.ram(5))
        self.assertEqual([cmd for cmd, _ in pad.history if cmd in (0xa2, 0xa7)], [0xa7])
        other = mock.instance("mock:pad1")
        self.select(1, other)
        until(lambda: lights.canWrite)
        self.app.editing.gpa6_reload_required(pad.uid, profile.cfgId)
        self.app.editing.gpa6_reload_required(other.uid, profile.cfgId + 1)
        self.assertTrue(profile.canApply and lights.canWrite)

    def test_first_explicit_reload_after_gpa6_conflict_reads_the_pad(self):
        self.launch_pads("k6")
        profile = self.app.profile
        profile.gpa6Macros.create(7)
        other = xmul.MappingConfig(self.first.ram(5))
        other.set_macro(1, steps=[dict(key="x", event=1, delay=0), dict(key="x", event=0, delay=20)])
        self.first.configs[0][5] = bytes(other.blob)
        profile.write(True)
        until(lambda: not profile.writing)
        self.assertTrue(profile.dirty)
        self.app.reload()
        until(lambda: profile.loaded and not profile.dirty and self.app.lighting.loaded)
        self.assertEqual(profile.gpa6Config.mapping.blob, other.blob)

    def test_slot_change_during_legacy_write_skips_save_and_live_effects(self):
        self.launch_pads("k5")
        write = legacy_profiles.write_config

        def switch_after_write(*args, **kwargs):
            sent = write(*args, **kwargs)
            self.first.active = 1
            return sent

        refusals = []
        self.worker.profile_write_refused.connect(refusals.append)
        self.app.profile.title = "Bench"
        with patch.object(legacy_profiles, "write_config", switch_after_write), \
                patch("flydigi.effects.engage_stored") as engage:
            self.app.profile.write(True)
            until(lambda: refusals)
            engage.assert_not_called()
        self.assertEqual(self.first.active, 1)
        self.assertFalse(self.first.saved)
        self.assertTrue(self.app.profile.dirty)


class LightingWriteTests(MockBusTests):
    def test_applied_legacy_lighting_still_offers_save_after_combined_reload(self):
        self.open_lighting("k5")
        self.light.brightness = 11
        self.light.write(False)
        until(lambda: not self.light.writing)
        self.assertFalse(self.light.dirty)
        self.assertTrue(self.light.saveNeeded)
        revision = self.light.revision
        self.app.reload()
        until(lambda: self.light.revision != revision and self.light.canWrite)
        self.assertEqual(self.light.brightness, 11)
        self.assertTrue(self.light.saveNeeded)
        self.light.write(True)
        until(lambda: not self.light.writing)
        self.assertFalse(self.light.saveNeeded)

    def test_quick_switch_during_lighting_reload_retains_draft_and_blocks_both_writes(self):
        self.open_lighting("k5")
        profile = self.app.profile
        self.light.brightness = 11
        read = self.pad._read_led

        def switch(payload):
            replies = read(payload)
            self.pad.active = 2
            return replies

        with patch.object(self.pad, "_read_led", side_effect=switch):
            self.app.reload()
            until(lambda: profile.reloadRequired)
        self.assertTrue(self.light.dirty and profile.loaded)
        self.assertFalse(self.light.canWrite or profile.canApply)
        self.assertEqual(self.pad.active, 2)
        self.app.reload()
        until(lambda: profile.cfgId == 2 and profile.canApply and self.light.canWrite)
        self.assertFalse(self.light.dirty)

    def test_stale_apex5_lighting_cannot_select_or_save(self):
        self.open_lighting("k5")
        self.light.brightness = 11
        self.pad.active = 2
        with patch.object(self.pad, "send", wraps=self.pad.send) as sent:
            self.light.write(True)
            until(lambda: not self.light.writing)
        self.assertFalse({163, 166, 167, 168, 169}.intersection(call.args[0][3] for call in sent.call_args_list))
        self.assertTrue(self.light.dirty)
        self.assertIn("Reload", self.app.device.error)
        self.assertEqual(self.pad.active, 2)
        self.assertFalse(self.pad.saved)

    def open_lighting(self, *codes):
        self.configure(codes, [True] * len(codes))
        self.launch()
        self.worker = self.app.thread.worker
        self.pad = mock.instance("mock:pad0")
        self.light = self.app.lighting
        until(lambda: self.light.canWrite)

    def check_two_edits(self, code):
        self.open_lighting(code)
        light = self.light
        light.effect = 1
        light.colours.setColour(0, "#ff0000")
        light.write(True)
        until(lambda: not light.writing)
        self.assertFalse(light.dirty)
        calls = []
        light.writeRequested.connect(lambda *args: calls.append(args))
        light.colours.setColour(0, "#0000ff")
        light.write(False)
        # Reverting one packet before the first acknowledgement must not
        # submit a second diff against the pre-Apply (red) frames.
        light.colours.setColour(0, "#ff0000")
        light.brightness = 17
        light.write(True)
        self.assertEqual(len(calls), 1)
        self.assertFalse(light.canWrite)
        until(lambda: not light.writing)
        self.assertTrue(light.dirty)
        self.assertEqual(self.pad.led_blob[20:23], bytes.fromhex("0000ff"))
        light.write(True)
        until(lambda: not light.writing)
        self.assertFalse(light.dirty or light.saveNeeded)
        self.assertEqual(self.pad.led_blob, light._edited.blob)
        self.assertEqual(self.pad.led_blob[20:23], bytes.fromhex("ff0000"))

    def test_vader_in_flight_edit(self):
        self.check_two_edits("f5")

    def test_apex5_in_flight_edit(self):
        self.check_two_edits("k5")

    def test_vader_lighting_uses_the_original_bank_and_preserves_its_tag(self):
        from flydigi.mock.pad import FakePad

        pad = FakePad(slots=8, device_type=130)
        pad.active = 6
        pad.blobs[6][layout.OFF_DATA_VERSION:layout.OFF_DATA_VERSION + 2] = b"\x57\x13"
        worker, light = DeviceWorker(), LightingModel()
        bind_worker(worker, pad)
        worker.lighting_loaded.connect(light.configLoaded)
        from flydigi.drivers.legacy_sessions import LegacyProfiles
        before = profiles.read_editor(LegacyProfiles(pad, pad.uid)).baseline
        light.writeRequested.connect(lambda *args: worker.write_lighting(*args, before))
        worker.lighting_write_failed.connect(light.writeFailed)
        worker.lighting_written.connect(lambda _, save, blob, uid, slot:
                                        light.confirmWritten(blob, save, uid, slot))
        light.setActive(2)
        worker.load_lighting(2)
        self.assertTrue(light.canWrite)
        self.assertEqual(pad.active, 6)
        light.brightness = 11
        pad.active = 2
        light.write(True)
        self.assertTrue(light.dirty and light.canWrite)
        self.assertFalse(pad.saved)
        self.assertEqual(pad.active, 2)
        pad.active = 6
        light.write(True)
        self.assertFalse(light.dirty or light.writing)
        self.assertEqual(pad.active, 6)
        self.assertEqual(pad.saved_version, 0x1357)
        self.assertEqual(pad.led_slots[6][6], 11)
        self.assertEqual(pad.led_slots[2][6], 20)

    def test_gpa6_lighting_refusal_finishes_without_losing_draft(self):
        self.open_lighting("k6")
        self.light.effect = 2
        self.pad.change_profile(1)
        before = self.pad.ram(4)
        self.light.write(True)
        until(lambda: not self.light.writing)
        self.assertEqual(self.pad.ram(4), before)
        self.assertTrue(self.light.dirty)
        self.app.reload()
        until(lambda: self.app.profile.cfgId == 1 and self.light.canWrite)
        self.assertFalse(self.light.dirty)

    def test_unverified_switch_source_blocks_even_a_queued_lighting_save(self):
        self.open_lighting("k5")
        profile = self.app.profile
        self.light.brightness = 33
        before = bytes(self.pad.led_blob)
        copies, replies = [], []
        profile.switchCopyRequested.connect(copies.append)
        self.worker.lighting_written.connect(lambda *args: replies.append(True))
        self.worker.lighting_write_failed.connect(lambda *args: replies.append(False))
        with patch("flydigi.application.legacy_profiles._restore", side_effect=OSError("lost source")), \
                patch.object(legacy_profiles, "save_config", wraps=legacy_profiles.save_config) as save:
            profile.copyToSwitch()
            pending = self.light.canWrite
            profile.copyToSwitch()
            # Simulate delivery of an earlier click already queued behind
            # the copy. No model-side check can recall that message.
            self.light.writeRequested.emit(bytes(self.light._edited.blob), before, True, self.pad.uid, 0)
            until(lambda: replies and not profile.writing)
            save.assert_not_called()
        self.assertEqual((len(copies), pending, replies), (1, False, [False]))
        self.assertTrue(profile.reloadRequired and self.light.dirty)
        self.assertFalse(self.light.canWrite)
        self.assertTrue(self.app.device.connected)
        self.assertEqual(self.pad.led_blob, before)
        self.app.reload()
        until(lambda: not profile.reloadRequired and self.light.canWrite)
        self.light.write(True)
        until(lambda: not self.light.writing)
        self.assertFalse(self.light.dirty)

    def test_lost_switch_commit_only_leaves_the_destination_unconfirmed(self):
        self.open_lighting("k5")
        profile = self.app.profile
        with patch.object(legacy_profiles, "save_switch_config", return_value=False) as save:
            profile.copyToSwitch()
            until(lambda: "copy unconfirmed" in self.app.device.error and not profile.writing)
            save.assert_called_once()
        self.assertIn("Running profile verified", self.app.device.error)
        self.assertTrue(self.app.device.connected and self.light.canWrite)
        self.assertFalse(profile.reloadRequired)

    def test_lost_profile_save_keeps_the_reviewed_baseline_and_blocks_lighting(self):
        self.open_lighting("k5")
        profile = self.app.profile
        before = profile.slots.stored(0)
        profile.title = "Maybe"
        self.light.brightness = 33
        with patch.object(legacy_profiles, "save_config", return_value=False) as save:
            profile.write(True)
            until(lambda: not profile.writing)
            self.light.write(True)
            until(lambda: not self.light.writing)
            save.assert_called_once()
        self.assertEqual(profile.slots.stored(0), before)
        self.assertTrue(profile.reloadRequired and profile.dirty and self.light.dirty)
        self.assertIn("unconfirmed", self.app.device.error)

    def test_retry_after_failed_reload_replaces_both_reviewed_drafts(self):
        self.open_lighting("k5")
        profile = self.app.profile
        title, brightness = profile.title, self.light.brightness
        profile.title = "Local"
        self.light.brightness = 33
        with patch.object(legacy_profiles, "select_and_read",
                          side_effect=profiles.ProfileWriteRefused("profile unavailable")):
            self.app.reload()
            until(lambda: profile.reloadRequired)
        self.assertTrue(profile.dirty and self.light.dirty)
        self.app.reload()
        until(lambda: profile.canApply and self.light.canWrite)
        self.assertEqual((profile.title, self.light.brightness), (title, brightness))
        self.assertFalse(profile.dirty or self.light.dirty)

    def test_lost_lighting_save_blocks_queued_profile_save_until_both_reads_succeed(self):
        self.open_lighting("k5")
        profile = self.app.profile
        profile.title = "Queued"
        self.light.brightness = 33
        with patch.object(legacy_profiles, "save_config", return_value=False) as save:
            self.light.write(True)
            profile.write(True)
            until(lambda: not self.light.writing and not profile.writing)
            save.assert_called_once()
        self.assertTrue(profile.reloadRequired and profile.dirty and self.light.dirty)
        self.assertFalse(profile.canApply or self.light.canWrite)
        with patch("flydigi.lighting.read_config",
                   side_effect=profiles.ProfileWriteRefused("lighting unavailable")):
            replies = []
            self.worker.current_profile_loaded.connect(lambda request, result: replies.append(result))
            self.app.reload()
            until(lambda: replies)
            self.assertEqual(replies, [None])
        self.assertTrue(profile.reloadRequired and profile.dirty and self.light.dirty)
        self.app.reload()
        until(lambda: profile.canApply and self.light.canWrite)
        self.assertFalse(profile.dirty or self.light.dirty)
        self.assertEqual(self.light.brightness, 33)

    def test_lost_factory_save_cannot_be_committed_by_a_later_lighting_save(self):
        self.open_lighting("k5")
        profile = self.app.profile
        profile.title = "Keep"
        with patch.object(legacy_profiles, "save_config", return_value=False):
            profile.resetToFactory()
            until(lambda: not profile.writing)
        self.assertTrue(profile.reloadRequired and profile.dirty)
        self.assertEqual(profile.title, "Keep")
        self.assertFalse(self.light.canWrite)

    def test_partial_apply_prevents_saving_the_profile_via_lighting(self):
        self.open_lighting("k5")
        profile = self.app.profile
        profile.title = "Next"
        self.light.brightness = 33
        write = legacy_profiles.write_config

        def lost_reply(*args, **kwargs):
            write(*args, **kwargs)
            raise OSError("lost apply reply")

        with patch.object(legacy_profiles, "write_config", lost_reply):
            profile.write(False)
            until(lambda: not profile.writing)
        self.assertTrue(profile.reloadRequired and profile.dirty)
        self.assertFalse(self.light.canWrite)
        self.assertTrue(self.light.dirty)
        self.assertFalse(self.pad.saved)

    def test_reset_also_guards_the_shared_lighting_save(self):
        self.open_lighting("k5")
        profile = self.app.profile
        self.light.brightness = 33
        writes = []
        self.light.writeRequested.connect(lambda *args: writes.append(args))
        with patch.object(legacy_profiles, "reset_config", side_effect=OSError("lost reset reply")):
            profile.resetToFactory()
            pending = self.light.canWrite
            self.light.write(True)
            until(lambda: not profile.writing)
        self.assertTrue(profile.reloadRequired)
        self.light.write(True)
        self.assertEqual((pending, self.light.canWrite, writes), (False, False, []))
        self.assertTrue(self.light.dirty)

    def test_reset_preserves_edits_made_after_confirmation(self):
        self.open_lighting("f5")
        profile = self.app.profile
        self.light.brightness = 11
        reads = []
        self.worker.lighting_loaded.connect(lambda *args: reads.append(args))
        profile.resetToFactory()
        self.assertTrue(profile.writing)
        profile.title = "New"
        self.light.brightness = 15
        until(lambda: reads and not profile.writing)
        self.assertEqual(profile.title, "New")
        self.assertEqual(self.light.brightness, 15)
        self.assertTrue(profile.dirty and self.light.dirty)
        profile.resetAllProfiles()
        self.assertTrue(profile.writing)
        until(lambda: len(reads) == 2 and not profile.writing)
        self.assertFalse(profile.dirty or self.light.dirty or profile.reloadRequired)
        self.assertEqual(profile.cfgId, self.pad.active)

    def test_reset_loads_new_vader_baseline_only_for_slots_with_presets(self):
        self.open_lighting("f5")
        light = self.light
        self.app.profile.select(1)
        until(lambda: light.canWrite)
        light.effect = 1
        light.colours.setColour(0, "#ff0000")
        light.write(True)
        until(lambda: not light.writing)
        light.brightness = 17
        self.app.profile.resetToFactory()
        until(lambda: light.canWrite and not light.dirty)
        self.assertEqual(light._edited.blob, self.pad.led_slots[1])
        self.assertNotEqual(light._edited.blob[20:23], bytes.fromhex("ff0000"))
        light.brightness = 17
        light.write(True)
        until(lambda: not light.writing)
        self.assertEqual(light._edited.blob, self.pad.led_slots[1])
        self.app.profile.select(2)
        until(lambda: light.canWrite)
        light.brightness = 17
        reads = []
        self.worker.lighting_loaded.connect(lambda *args: reads.append(args))
        self.app.profile.resetToFactory()
        until(lambda: reads)
        self.assertTrue(light.dirty)
        self.assertEqual(light.brightness, 17)

    def test_stale_lighting_never_reaches_another_apex5(self):
        self.open_lighting("k5", "k5")
        target = mock.instance("mock:pad1")
        previous = bytes(self.pad.led_blob)
        before = bytes(target.led_blob)
        self.select(1, target)
        until(lambda: self.light.canWrite)
        refusals = []
        self.worker.profile_write_refused.connect(refusals.append)
        self.light.writeRequested.emit(bytes(len(previous)), previous, True, self.pad.uid, 0)
        until(lambda: refusals)
        self.assertFalse(target.saved)
        self.assertEqual(target.led_blob, before)

    def test_changed_lighting_and_wrong_readback_keep_the_edit(self):
        self.open_lighting("f5")
        light = self.light
        light.brightness = 17
        self.pad.led_blob[6] = 50
        light.write(True)
        until(lambda: not light.writing)
        self.assertTrue(light.canWrite and light.dirty)
        self.assertEqual(self.pad.led_blob[6], 50)
        self.assertFalse(self.pad.saved)
        self.app.reload()
        until(lambda: light.canWrite and light.brightness == 50)
        light.brightness = 17
        with patch("flydigi.lighting.write_config", return_value=1):
            light.write(True)
            until(lambda: not light.writing)
        self.assertFalse(self.pad.saved)
        self.assertTrue(light.canWrite and light.dirty)
        light.write(True)
        until(lambda: not light.writing)
        self.assertFalse(light.dirty or light.saveNeeded)
        self.assertEqual(self.pad.led_blob[6], 17)


class FoundationTests(unittest.TestCase):
    def setUp(self):
        data = tempfile.TemporaryDirectory()
        self.addCleanup(data.cleanup)
        env = patch.dict(os.environ, XDG_DATA_HOME=data.name)
        env.start()
        self.addCleanup(env.stop)
        self.pad = FakeApex6()
        self.app = App()
        self.app.start(False)
        self.worker = self.app.thread.worker
        self.worker.executor._selector = "uid:" + self.pad.uid
        for access in (patch.object(registry, "find", return_value={"path": self.pad.path, "uid": self.pad.uid}),
                       patch.object(registry, "open_pad", return_value=self.pad)):
            access.start()
            self.addCleanup(access.stop)
        self.errors = []
        self.worker.failed.connect(self.errors.append)
        self.app.settings.failed.connect(lambda message, _: self.errors.append(message))
        self.app.reload()
        until(lambda: self.app.profile.loaded and self.app.settings.loaded and self.app.lighting.loaded)

    def tearDown(self):
        self.app.shutdown()
        QT.processEvents()

    def test_gpa6_startup_preserves_active_slot_and_legacy_gate(self):
        self.assertIs(self.app.profile.activeController, self.app.profile.gpa6Controller)
        self.assertEqual(identity.SUPPORTED, ("k5", "f5"))
        self.assertEqual(self.app.device.batterySteps, 10)
        self.assertFalse(self.errors)
        self.assertFalse(any(cmd == 0xa2 for cmd, _ in self.pad.history))
        self.assertIsNone(self.app.profile.config)  # legacy editors are inert
        reset = LegacyReset(0, self.pad.uid, 0, True)
        from flydigi.application.settings import SettingChange
        from flydigi.domain.devices import Driver
        from gui.jobs.requests import SettingsRequest, SettingsTarget
        target = SettingsTarget("01" * 13, Driver.LEGACY)
        change = SettingChange(target.uid, "quick_switch", False)
        for operation in (lambda: self.worker.reset_profile(reset),
                          lambda: self.worker.settings_job(SettingsRequest(target, 1)),
                          lambda: self.worker.apply_vibration({}),
                          lambda: self.worker.settings_job(SettingsRequest(target, 2, change.name, change)),
                          lambda: self.worker.set_third_party(True)):
            self.pad.history.clear()
            operation()
            self.assertFalse(self.pad.history)

    def test_full_review_retires_an_older_settings_poll_even_for_unchanged_values(self):
        from gui.models import SettingsModel
        from gui.jobs.requests import SettingsReply

        snapshot = self.app.profile.reviewedSnapshot
        model = SettingsModel()
        model.bind("k6", snapshot.uid)
        model.gpa6Snapshot(snapshot)
        value = model.sleepMinutes
        old = dict(model.gpa6Settings.values, sleep_time=value + 1)
        requests = []
        model.readRequested.connect(requests.append)
        model.refresh()
        model.gpa6Snapshot(snapshot)
        model.finished(SettingsReply(requests.pop(), observed=old))
        self.assertEqual(model.sleepMinutes, value)
        model.refresh()
        model.finished(SettingsReply(requests.pop(), observed=old))
        self.assertEqual(model.sleepMinutes, value + 1)

    def test_settings_transport_notifications_do_not_update_the_screen(self):
        model = self.app.settings
        screens, transport, observed = [], [], []
        model.screenObserved.connect(screens.append)
        model.transportObserved.connect(transport.append)
        model.observed.connect(observed.append)
        model.setScreenSetting("always_on", True)
        model.thirdParty = not model.thirdParty
        until(lambda: transport and not model.gpa6Settings.pending)
        self.assertFalse(screens)
        self.assertNotIn("apex6", observed[-1])
        self.assertEqual(transport[-1], {"third_party": model.thirdParty, "control_by": ""})
        self.assertEqual(self.app.device.thirdParty, model.thirdParty)
        self.assertFalse(self.app.screen.loaded)

    def test_settings_use_gpa6_values_and_verified_readback(self):
        model = self.app.settings
        self.assertEqual(model.precisionNames, [f"{n}-bit" for n in range(8, 13)])
        for prop, value, field, expected in (
            ("sleepMinutes", 120, "sleep_time", 120),
            ("quickSwitch", False, "quick_switch", False),
            ("autoCalibration", True, "stick_center_auto_adjust", True),
            ("mappingSwitch", True, "local_mapping", True),
            ("precision", 0, "stick_resolution", 8),
            ("reportRate", 1, "usb_report_rate_hz", 250),
            ("xboxHome", True, "xinput_home", True),
            ("thirdParty", True, "allow_third_party", True),
        ):
            self.worker.settings_finished.connect(self._setting_done)
            self.setting_done = False
            setattr(model, prop, value)
            until(lambda: self.setting_done)
            self.worker.settings_finished.disconnect(self._setting_done)
            self.assertEqual(blocks.global_config(self.pad.ram(1), 22)[field], expected)
            self.assertEqual(getattr(model, prop), value)
        self.assertTrue(model.autoCalibrationUsable)
        self.assertFalse(model.stickDebounceUsable)
        self.assertFalse(self.errors)

    def _setting_done(self, reply):
        if reply.request.change:
            self.setting_done = True

    def test_failed_setting_restores_control_and_does_not_replay(self):
        old = self.app.settings.quickSwitch
        self.pad.faults[0xa0] = deque(["error"])
        self.app.settings.quickSwitch = not old
        until(lambda: bool(self.errors))
        self.assertEqual(self.app.settings.quickSwitch, old)
        self.assertEqual(sum(cmd == 0xa0 for cmd, _ in self.pad.history), 1)

    def test_setting_connection_failure_restores_optimistic_control(self):
        self.worker.executor._drop()
        self.pad.present = False
        self.app.settings.quickSwitch = False
        until(lambda: bool(self.errors))
        self.assertTrue(self.app.settings.quickSwitch)

    def test_profile_switch_refreshes_its_lighting_and_save(self):
        blob = blocks.encode_lighting({"base": {"mode": 1, "config": {
            "color": dict(r=12, g=34, b=56), "brightness": 25}}, "vibration": True})
        self.pad.configs[2][4] = blob
        self.app.profile.select(2)
        until(lambda: self.app.profile.loaded and self.app.profile.cfgId == 2 and self.app.lighting.effect == 1)
        self.assertEqual(self.pad.slot, 2)
        self.assertEqual(self.app.lighting.brightness, 25)
        self.assertTrue(self.app.lighting.gripSync)
        self.assertFalse(self.app.lighting.dirty)
        original = [dict(c) for c in self.pad.configs]
        self.pad.history.clear()
        notifications = []
        self.app.profile.gpa6Controller.writeSucceeded.connect(notifications.append)
        self.app.profile.write(True)
        until(lambda: not self.app.profile.writing)
        self.assertEqual(notifications, ["Profile 3 · Save accepted"])
        self.assertEqual(self.pad.configs, original)
        self.assertEqual(sum(cmd == 0xa7 for cmd, _ in self.pad.history), 1)
        self.assertFalse(any(cmd == 0xa4 for cmd, _ in self.pad.history))

    def test_gpa6_lighting_mode_drafts_belong_to_one_loaded_profile(self):
        lights = self.app.lighting
        colours = [dict(r=i, g=20, b=210) for i in range(8)]
        for mode, count in ((2, 2), (3, 8)):
            with self.subTest(mode=mode):
                settings = dict(colors=colours[:count], speed=30, brightness=77)
                self.pad.configs[0][4] = blocks.encode_lighting({
                    "base": dict(mode=mode, config=settings), "vibration": False})
                self.app.reload()
                until(lambda: lights.effect == mode and lights.colours.count == count)
                lights.effect = 1
                lights.colours.setColour(0, "#abcdef")
                lights.brightness = 32
                lights.effect = mode
                self.assertFalse(lights.dirty)
                self.assertEqual(lights.brightness, 77)
                lights.effect = 1
                self.assertEqual(lights.colours.colours(), [(171, 205, 239)])
                lights.gripSync = True
                lights.effect = mode
                self.assertTrue(lights.gripSync)
                lights.brightness = 78
                lights.write(False)
                until(lambda: not lights.writing)
                saved = blocks.lighting_config(self.pad.ram(4))
                self.assertEqual(saved["base"]["config"], dict(settings, brightness=78))
                self.assertTrue(saved["vibration"])
                lights.effect = 1
                self.assertNotEqual(lights.colours.colours(), [(171, 205, 239)])
                lights.effect = mode
        lights.effect = 1
        self.app.profile.select(2)
        until(lambda: self.app.profile.cfgId == 2 and lights.loaded and self.pad.slot == 2)
        lights.effect = 3
        self.assertEqual(lights.colours.count, 1)

    def test_lighting_apply_then_profile_save_keeps_gpa6_package_current(self):
        model = self.app.lighting
        model.effect = 2
        model.colours.setColour(0, "#102030")
        model.colours.add()
        model.brightness = 40
        model.speed = 72
        model.gripSync = True
        notifications = []
        self.app.profile.gpa6Controller.writeSucceeded.connect(notifications.append)
        statuses = []
        self.app.device.statusChanged.connect(lambda: statuses.append(self.app.device.status))
        model.write(False)
        until(lambda: model.saveNeeded and not model.dirty)
        actual = blocks.lighting_config(self.pad.ram(4))
        self.assertEqual(actual["base"]["mode"], 2)
        self.assertEqual(actual["base"]["config"]["speed"], 72)
        self.assertEqual(actual["base"]["config"]["colors"][0], dict(r=16, g=32, b=48))
        self.assertEqual(self.app.profile._edited.lighting, self.pad.ram(4))
        self.app.profile.write(True)
        until(lambda: not self.app.profile.writing)
        self.assertEqual(notifications, ["Profile 1 · Changes applied", "Profile 1 · Save accepted"])
        self.assertEqual(self.app.profile.gpa6Controller.message, "")
        self.assertFalse(statuses)
        self.assertFalse(self.errors)

    def test_same_bytes_in_a_different_slot_do_not_accept_stale_lighting(self):
        model = self.app.lighting
        model.effect = 1
        before = self.pad.ram(4)
        self.pad.change_profile(1)
        model.write(True)
        until(lambda: bool(self.errors))
        self.assertEqual(self.pad.ram(4), before)
        self.assertTrue(model.dirty)
        self.assertFalse(any(cmd in (0xa4, 0xa7) for cmd, _ in self.pad.history))

    def test_concurrent_lighting_edit_is_not_overwritten(self):
        model = self.app.lighting
        model.effect = 2
        self.pad.configs[0][4] = blocks.encode_lighting({
            "base": {"mode": 4, "config": {"brightness": 10, "speed": 30}}, "vibration": False})
        before = self.pad.ram(4)
        model.write(False)
        until(lambda: bool(self.errors))
        self.assertEqual(self.pad.ram(4), before)
        self.assertTrue(model.dirty)

    def test_delayed_status_preserves_edits_made_after_refresh_request(self):
        # Delay the authoritative read after submission to either refresh path.
        refresh = apex_profiles.Apex6.read
        entered, release = threading.Event(), threading.Event()

        def paused(pad, **options):
            self.assertIs(pad.ctrl, self.pad)
            entered.set()
            release.wait(4)
            return refresh(pad, **options)

        for automatic in (True, False):
            with self.subTest(automatic=automatic), patch.object(apex_profiles.Apex6, "read", paused):
                entered.clear()
                release.clear()
                try:
                    if automatic:
                        self.app.editing.read_the_rest(keep_edits=True)
                    else:
                        self.app.reload()
                    until(entered.is_set)
                    self.app.profile.gpa6Buttons.addAction()
                    self.app.lighting.effect = 2
                    self.app.lighting.speed = 77 if automatic else 88
                    edited = self.app.profile._snapshot()
                    self.assertTrue(self.app.profile.dirty and self.app.lighting.dirty)
                finally:
                    release.set()
                until(lambda: not self.app.profile.refreshing and not self.worker._pending)
                self.assertEqual(self.app.profile._snapshot(), edited)
                self.assertTrue(self.app.profile.dirty and self.app.lighting.dirty)
                self.assertEqual(self.app.lighting.speed, 77 if automatic else 88)
        self.app.reload()
        until(lambda: self.app.profile.loaded and not self.app.profile.dirty
              and self.app.lighting.loaded and not self.app.lighting.dirty)

    def test_reconnect_preserves_lighting_edits_and_reload_discards_them(self):
        model = self.app.lighting
        model.effect = 2
        model.speed = 88
        self.app.editing.read_the_rest(keep_edits=True)
        controller = self.app.profile.gpa6Controller
        self.assertTrue(controller.refreshing)
        self.app.requestInfo.emit()
        until(lambda: self.app.device.connected and controller.canReload)
        self.assertTrue(model.dirty)
        self.assertEqual(model.speed, 88)
        self.app.reload()
        until(lambda: model.loaded and not model.dirty)
        self.assertEqual(model.effect, 0)

    def test_pending_gpa6_reloads_share_one_reply_and_cannot_clear_a_new_edit(self):
        profile, lights = self.app.profile, self.app.lighting
        requests = []
        profile.gpa6Controller.requested.connect(requests.append)
        # A second status answer can arrive before the first profile read.
        profile.gpa6Controller.reload(profile.generation)
        profile.gpa6Controller.reload(profile.generation)
        self.assertEqual(len(requests), 1)
        until(lambda: profile.loaded)
        profile.gpa6Buttons.addAction()
        self.assertTrue(profile.dirty)
        stale = apex_profiles.read_config(self.pad)
        stale.lighting = blocks.encode_lighting({
            "base": dict(mode=4, config=dict(speed=77, brightness=23))})
        profile.gpa6Controller.finished(requests[0], stale.freeze())
        self.assertTrue(profile.dirty and profile.gpa6Buttons.actionNames)
        self.assertNotEqual(lights.effect, 4)

    def test_cancelled_read_cannot_complete_a_new_request_for_the_same_slot(self):
        profile = self.app.profile
        stale = apex_profiles.read_config(self.pad)
        requests = []
        profile.gpa6Controller.requested.connect(requests.append)
        profile.gpa6Controller.reload(profile.generation)
        profile.cancelSelection()
        profile.gpa6Controller.reload(profile.generation)
        self.assertEqual(len(requests), 2)
        profile.gpa6Controller.finished(requests[0], stale.freeze())
        # Retain the previous baseline until the second read succeeds.
        self.assertIs(profile.gpa6Controller.session.request, requests[1])
        self.assertFalse(profile.canApply)
        until(lambda: profile.loaded and profile.canApply)
        self.assertEqual(profile.gpa6Config.source["uid"], self.pad.uid)

    def test_reconnect_reads_the_current_slot_instead_of_reselecting_cached_slot(self):
        self.pad.change_profile(3)
        self.pad.history.clear()
        self.app.editing.read_the_rest(keep_edits=True)
        until(lambda: self.app.profile.cfgId == 3 and self.app.profile.loaded)
        self.assertEqual(self.pad.slot, 3)
        self.assertFalse(any(cmd == 0xa2 for cmd, _ in self.pad.history))

    def test_quick_switch_after_refresh_status_keeps_new_profile_and_lighting(self):
        self.pad.configs[3][4] = blocks.encode_lighting({
            "base": {"mode": 4, "config": {"brightness": 27, "speed": 50}},
            "vibration": False})
        read = apex_profiles.Apex6.read

        def switch_after_status(pad, **options):
            self.assertIs(pad.ctrl, self.pad)
            self.pad.change_profile(3)
            return read(pad, **options)

        with patch.object(apex_profiles.Apex6, "read", switch_after_status):
            self.pad.history.clear()
            self.app.editing.read_the_rest(keep_edits=True)
            until(lambda: self.app.lighting.brightness == 27 or
                  any(cmd == 0xa2 for cmd, _ in self.pad.history))
        self.assertFalse(any(cmd == 0xa2 for cmd, _ in self.pad.history))
        self.assertEqual(self.pad.slot, 3)
        self.assertEqual(self.app.profile.cfgId, 3)
        self.assertEqual(self.app.profile.gpa6Config.cfg_id, 3)
        self.assertEqual(self.app.profile.gpa6Controller.active_slot, 3)
        self.assertEqual(self.app.lighting.brightness, 27)

    def test_dirty_reconnect_to_other_slot_preserves_edit_but_disables_apply(self):
        self.app.lighting.effect = 2
        self.pad.change_profile(3)
        self.app.editing.read_the_rest(keep_edits=True)
        until(lambda: self.app.profile.gpa6Controller.active_slot == 3)
        self.assertEqual(self.app.profile.cfgId, 0)
        self.assertTrue(self.app.lighting.dirty)
        self.assertFalse(self.app.lighting.canWrite)
        self.assertEqual(self.pad.slot, 3)

    def test_profile_save_refuses_external_edits(self):
        self.pad.configs[0][4] = blocks.encode_lighting({
            "base": {"mode": 4, "config": {"brightness": 10, "speed": 30}}, "vibration": False})
        before = self.pad.ram(4)
        self.app.profile.write(True)
        until(lambda: bool(self.errors))
        self.assertEqual(self.pad.ram(4), before)
        self.assertFalse(any(cmd in (0xa4, 0xa7) for cmd, _ in self.pad.history))

    def test_save_acknowledgement_loss_is_not_replayed(self):
        self.app.profile.gpa6Buttons.addAction()
        self.app.profile.write(False)
        until(lambda: not self.app.profile.writing)
        self.assertTrue(self.app.profile.saveNeeded)
        self.pad.history.clear()
        self.pad.faults[0xa7] = deque(["drop"])
        notifications = []
        self.app.profile.gpa6Controller.writeSucceeded.connect(notifications.append)
        self.app.profile.write(True)
        until(lambda: not self.app.profile.writing)
        self.assertTrue(self.errors)
        self.assertTrue(self.app.profile.reloadRequired)
        self.assertFalse(self.app.profile.canSaveToFlash or self.app.lighting.canWrite)
        self.app.profile.write(True)
        self.assertFalse(self.app.profile.writing)
        self.assertEqual(sum(cmd == 0xa7 for cmd, _ in self.pad.history), 1)
        self.assertFalse(notifications)
        self.assertIn("Save unconfirmed", self.app.profile.gpa6Controller.message)
        self.assertNotIn("Recovery copy at ", self.app.profile.gpa6Controller.message)

    def test_lost_gpa6_profile_save_blocks_lighting_save_and_preserves_edits(self):
        profile, lights = self.app.profile, self.app.lighting
        profile.gpa6Buttons.addAction()
        lights.effect = 1
        self.pad.history = deque()
        self.pad.faults[0xa7] = deque(["drop"])
        profile.write(True)
        until(lambda: not profile.writing)
        self.assertEqual(profile.gpa6Config.mapping.blob, self.pad.ram(5))
        self.assertTrue(profile.dirty and lights.dirty)
        self.assertIn("Reload", profile.hint)
        self.app.editing.active_changed(self.pad.slot)
        self.assertFalse(profile.canApply or lights.canWrite)
        lights.write(True)
        profile.write(True)
        self.assertFalse(profile.writing or lights.writing)
        self.app.reload()
        until(lambda: profile.canApply and lights.canWrite)
        self.assertFalse(profile.dirty or lights.dirty)
        self.assertEqual(profile.gpa6Config.mapping.blob, self.pad.ram(5))
        self.assertEqual(lights.effect, 0)
        self.assertEqual([cmd for cmd, _ in self.pad.history if cmd in (0xa2, 0xa7)], [0xa7])

    def test_lost_gpa6_switch_clears_the_running_marker_until_verified_read(self):
        profile = self.app.profile
        self.pad.faults[0xa2] = deque(["drop"])
        profile.select(2)
        until(lambda: profile.reloadRequired and profile._reading_slot is None)
        self.assertEqual(self.pad.slot, 2)
        self.assertEqual(profile.gpa6Controller.active_slot, -1)
        self.app.editing.active_changed(2)
        self.assertTrue(profile.loaded)
        self.assertFalse(profile.canApply or self.app.lighting.canWrite)
        profile.select(3)
        self.assertIsNone(profile._reading_slot)
        self.app.reload()
        until(lambda: profile.loaded and profile.canApply and self.app.lighting.canWrite)
        self.assertEqual(profile.gpa6Controller.active_slot, 2)
        self.assertEqual(sum(cmd == 0xa2 for cmd, _ in self.pad.history), 1)

    def test_switching_protocols_clears_cached_gpa6_state(self):
        self.app.lighting.effect = 2
        legacy = TestPad()
        self.worker.executor._drop()
        bind_worker(self.worker, legacy)
        self.app.selection.backend_changed("k5", legacy.uid)
        self.app.reload()
        until(lambda: self.app.profile.loaded and self.app.lighting.loaded and self.app.settings.loaded)
        self.assertIsNone(self.app.profile.activeController)
        self.assertFalse(self.app.lighting.profileLighting)
        self.assertFalse(self.app.settings.gpa6Settings.values)
        self.assertFalse(self.app.lighting.dirty)
        self.app.profile.title = "Apex Five"
        self.app.profile.write(False)
        until(lambda: not self.app.profile.dirty)
        self.assertEqual(legacy_codec.MappingConfig(legacy.blobs[0]).title, "Apex Five")

    def test_refused_switch_preserves_a_later_mapping_edit(self):
        profile = self.app.profile
        self.pad.history = deque()
        self.pad.faults[0xa2] = deque(["packet_error"])
        profile.select(2)
        profile.gpa6Buttons.addAction()
        until(lambda: self.errors and not profile.writing)
        self.assertTrue(profile.dirty and profile.canApply)
        self.assertEqual(self.pad.slot, profile.cfgId)
        self.assertEqual([arg for cmd, arg in self.pad.history if cmd == 0xa2], [b"\x02"])

    def test_refused_profile_switch_can_be_retried(self):
        self.pad.faults[0xa2] = deque(["packet_error"])
        self.app.profile.select(2)
        until(lambda: bool(self.errors))
        self.assertFalse(self.app.profile.reloadRequired)
        self.app.profile.select(2)
        until(lambda: self.app.profile.cfgId == 2 and not self.app.profile.writing)
        self.assertEqual(self.pad.slot, 2)

    def test_switch_completion_observers_see_both_editors_on_the_destination(self):
        profile, lights = self.app.profile, self.app.lighting
        observed = []

        def finish():
            if not profile.writing:
                observed.append((profile.cfgId, lights.canWrite))
                lights.effect = 2

        profile.writingChanged.connect(finish)
        profile.select(2)
        until(lambda: observed)
        self.assertEqual(observed, [(2, True)])
        self.assertTrue(lights.dirty)
        self.assertEqual(lights.effect, 2)

    def test_explicit_switch_replaces_drafts_on_success_without_touching_the_library(self):
        profile, lights = self.app.profile, self.app.lighting
        profile.gpa6Buttons.addAction()
        lights.effect = 2
        nav = self.app.navigation
        library = apex_library.Library()
        with patch.object(apex_library.Library, "publish_recovery", side_effect=OSError("disk full")) as publish:
            review = nav.requestProfile(2)
            self.assertTrue(review and nav.requiresConfirmation)
            nav.cancel(review)
            self.assertTrue(profile.dirty and lights.dirty and profile.canApply)
            self.assertFalse(any(cmd == 0xa2 for cmd, _ in self.pad.history))
            nav.proceed(nav.requestProfile(2))
            self.assertTrue(profile.dirty and lights.dirty and profile.writing)
            self.assertFalse(profile.canApply or lights.canWrite)
            until(lambda: profile.cfgId == 2 and profile.canApply and lights.canWrite)
        publish.assert_not_called()
        self.assertFalse(self.errors or library.list())
        self.assertFalse(profile.dirty or lights.dirty)
        self.assertEqual([cmd for cmd, _ in self.pad.history if cmd == 0xa2], [0xa2])

    def test_confirmed_switch_selects_absolute_destination_after_a_shortcut(self):
        profile, lights = self.app.profile, self.app.lighting
        profile.gpa6Buttons.addAction()
        lights.effect = 2
        review = self.app.navigation.requestProfile(2)
        self.assertTrue(review)
        self.pad.change_profile(1)
        self.pad.history.clear()
        self.app.navigation.proceed(review)
        until(lambda: not profile.writing)
        self.assertEqual(self.pad.slot, 2)
        self.assertEqual(profile.cfgId, 2)
        self.assertFalse(profile.dirty or lights.dirty)
        self.assertTrue(profile.canApply and lights.canWrite)
        self.assertEqual([data for cmd, data in self.pad.history if cmd == 0xa2], [b"\x02"])
        self.assertFalse(apex_library.Library().list())

    def test_discarding_last_draft_restores_automatic_follow(self):
        profile, lights = self.app.profile, self.app.lighting
        original = lights.effect
        lights.effect = 2
        self.pad.change_profile(1)
        self.app.requestStatus.emit()
        until(lambda: profile.gpa6Controller.active_slot == 1)
        self.assertEqual(profile.cfgId, 0)
        lights.effect = original
        self.assertFalse(lights.dirty)
        self.app.requestStatus.emit()
        until(lambda: profile.cfgId == 1 and lights.canWrite)
        self.assertFalse(any(cmd == 0xa2 for cmd, _ in self.pad.history))

    def test_mismatched_selection_reply_requires_read_only_reload(self):
        self.pad.faults[0xa2] = deque(["error"])
        self.app.profile.select(2)
        until(lambda: self.app.profile.reloadRequired)
        self.app.profile.select(2)
        self.app.reload()
        until(lambda: self.app.profile.loaded and self.app.profile.canApply)
        self.assertEqual(self.app.profile.gpa6Controller.active_slot, self.pad.slot)
        self.assertEqual(sum(cmd == 0xa2 for cmd, _ in self.pad.history), 1)

    def test_gpa6_button_apply_and_save_preserve_other_blocks(self):
        before = {ram: self.pad.ram(ram) for ram in (1, 4, 6)}
        editor = self.app.profile.gpa6Buttons
        editor.source = SOURCES.index("m4")
        editor.addAction()
        editor.activator = 2
        editor.setField(0, list(actions.BUTTONS).index("b"))
        self.app.profile.write(False)
        until(lambda: not self.app.profile.writing)
        self.assertFalse(self.errors)
        self.assertFalse(self.app.profile.dirty)
        self.assertTrue(self.app.profile.saveNeeded)
        self.assertEqual(xmul.MappingConfig(self.pad.ram(5)).activators("m4"),
                         [{"type": "timing_long", "target": {"type": "btn_gamepad", "id": "b"}}])
        self.assertEqual({ram: self.pad.ram(ram) for ram in before}, before)
        self.app.profile.write(True)
        until(lambda: not self.app.profile.writing)
        self.assertFalse(self.errors)
        self.assertFalse(self.app.profile.saveNeeded)
        self.assertEqual(self.pad.stored_configs[0][5], self.pad.ram(5))

    def _refuse_stale_gpa6_apply(self):
        self.pad.history.clear()
        self.errors.clear()
        self.app.profile.write(False)
        until(lambda: not self.app.profile.writing)
        self.assertTrue(self.errors)
        self.assertTrue(self.app.profile.dirty)
        self.assertFalse(any(cmd in (0x53, 0xa0, 0xa2, 0xa4, 0xa7) for cmd, _ in self.pad.history))

    def test_gpa6_apply_refuses_stale_slot(self):
        self.app.profile.gpa6Buttons.addAction()
        self.pad.change_profile(1)
        self._refuse_stale_gpa6_apply()
        self.assertFalse(self.app.profile.canApply or self.app.lighting.canWrite)

    def test_gpa6_apply_refuses_stale_mapping(self):
        self.app.profile.gpa6Buttons.addAction()
        self.pad.configs[0][5] = xmul.timing(self.pad.ram(5), long_ms=4321)
        self._refuse_stale_gpa6_apply()
        self.assertFalse(self.app.profile.canApply or self.app.lighting.canWrite)

    def test_mapping_write_failure_preserves_edits_and_allows_retry(self):
        self.app.profile.gpa6Buttons.addAction()
        before = self.pad.ram(5)
        self.pad.faults[0xa4] = deque(["error"])
        self.app.profile.write(False)
        until(lambda: not self.app.profile.writing)
        self.assertTrue(self.errors)
        self.assertEqual(self.pad.ram(5), before)
        self.assertTrue(self.app.profile.dirty)
        self.errors.clear()
        self.app.profile.write(False)
        until(lambda: not self.app.profile.writing)
        self.assertFalse(self.errors)
        self.assertFalse(self.app.profile.dirty)

    def test_connection_failure_releases_pending_profile_write(self):
        self.app.profile.gpa6Buttons.addAction()
        self.worker.executor._drop()
        self.pad.present = False
        self.app.profile.write(False)
        until(lambda: not self.app.profile.writing)
        self.assertTrue(self.errors)
        self.assertTrue(self.app.profile.dirty)

    def test_reconnect_keeps_mapping_edits_and_reload_discards_them(self):
        self.app.profile.gpa6Buttons.addAction()
        edited = self.app.profile._snapshot()
        self.pad.change_profile(3)
        self.app.editing.read_the_rest(keep_edits=True)
        until(lambda: self.app.profile.gpa6Controller.active_slot == 3)
        self.assertEqual(self.app.profile._snapshot(), edited)
        self.assertFalse(self.app.profile.canSaveToFlash)
        self.assertTrue(self.app.profile.dirty)
        self.app.profile.write(False)
        self.assertFalse(self.app.profile.writing)
        self.app.reload()
        until(lambda: self.app.profile.cfgId == 3 and self.app.profile.loaded)
        self.assertFalse(self.app.profile.dirty)

    def test_lighting_acknowledgement_does_not_confirm_mapping_edits(self):
        self.app.profile.gpa6Buttons.addAction()
        edited_mapping = bytes(self.app.profile.gpa6Config.mapping.blob)
        self.app.lighting.effect = 2
        self.app.lighting.write(False)
        until(lambda: not self.app.lighting.dirty)
        self.assertTrue(self.app.profile.dirty)
        self.assertEqual(bytes(self.app.profile.gpa6Config.mapping.blob), edited_mapping)
        self.app.profile.write(False)
        until(lambda: not self.app.profile.writing)
        self.assertFalse(self.errors)
        self.assertFalse(self.app.profile.dirty)
        self.assertEqual(self.pad.ram(5), edited_mapping)


class ButtonModelTests(unittest.TestCase):
    def setUp(self):
        self.model = ProfileModel()
        self.model.modelCode = "k6"
        self.model.setSlotCount(4)
        self.model.setActive(0)
        self.package = apex_profiles.read_config(FakeApex6())
        self.load(self.package)
        self.editor = self.model.gpa6Buttons

    def load(self, package):
        self.model.profileLoaded(0, package.freeze(), "Profile 1")

    def test_gpa6_draft_and_submission_do_not_serialize_a_backup(self):
        before = self.model.reviewedSnapshot
        with patch("json.dumps", side_effect=AssertionError("unexpected package serialization")):
            self.editor.addAction()
            self.model.write(False)
            request = self.model.gpa6Controller.session.request
            self.editor.activator = 2
            self.assertTrue(self.model.gpa6Controller.finished(request, request.candidate))
        self.assertEqual(self.package.freeze(), before)
        self.assertNotEqual(before.block(5), request.candidate.block(5))
        self.assertNotEqual(request.candidate.block(5), self.model.gpa6Config.mapping.blob)
        self.assertTrue(self.model.dirty)

    def test_target_choices_follow_shared_eligibility_without_changing_macro_order(self):
        limited = replace(targets.CATALOG["btn_mouse"], loaders=frozenset())
        with patch.object(targets, "CATALOG", {**targets.CATALOG, "btn_mouse": limited}):
            for editor in (self.editor, self.model.gpa6Triggers, self.model.gpa6Macros):
                self.assertNotIn("Mouse button", editor.targetNames)
            self.editor.addAction()
            self.editor.target = self.editor.targetNames.index("Consumer key")
            self.assertEqual(self.model.gpa6Config.mapping.activators("a")[0]["target"]["type"],
                             "btn_consumer")
            self.assertEqual(self.model.gpa6Macros.targetNames[2], "Consumer key")
        self.assertIn("Mouse button", self.editor.targetNames)

    def test_gpa6_source_names_do_not_use_legacy_trigger_or_home_ids(self):
        self.assertEqual(len(self.editor.sourceNames), 20)
        self.assertFalse(set(SOURCES) & {"lt", "rt", "home", "c", "z"})
        self.assertIn("Select", self.editor.sourceNames)

    def test_saved_button_overrides_are_visible_before_selection(self):
        config = self.package.mapping
        config.set_activators("m1", [dict(type="simple", target="x")])
        config.set_activators("m2", [dict(type="simple", target="a"), dict(type="simple", target="b")])
        config.set_activators("m3", [])
        config.set_activators("m5", [dict(type="simple", target="none")])
        self.load(self.package)
        self.assertEqual(self.editor.source, 0)
        self.assertEqual(self.editor.overrideSummary, "4 overrides · M1, M2, M3, LM")
        self.assertEqual(self.editor.sourceLabels[14:], [
            "M1 → X", "M2 → 2 actions", "M3 → No actions", "M4", "LM → Disabled", "RM"])
        self.assertFalse(self.model.dirty)
        self.editor.source = SOURCES.index("m1")
        self.editor.resetButton()
        self.assertEqual(self.editor.sourceLabels[14], "M1")
        self.assertEqual(self.editor.overrideSummary, "3 overrides · M2, M3, LM")

    def test_new_trigger_binding_matches_the_recorder_across_mapping_versions(self):
        for pad in (FakeApex6(), FakeApex6(versions=(25, 110, 10))):
            self.load(apex_profiles.read_config(pad))
            self.editor.source = SOURCES.index("m1")
            self.editor.addAction()
            self.editor.target = self.editor.targetNames.index("Left trigger")
            action = self.model.gpa6Config.mapping.activators("m1")[0]
            self.assertEqual(action["target"], dict(type="simulate_linear_left", linear_value=255))

    def test_onboard_turbo_and_remap_survive_reload_as_editable_actions(self):
        # The Pro retains explicit self-bindings after disabling or clearing.
        config = self.package.mapping
        turbo = dict(type="turbo_gamepad", button_id="b", turbo_interval_10ms=5)
        for source, target in (("b", turbo), ("b", "b"), ("m1", "a"), ("m1", "m1")):
            config.set_activators(source, [dict(type="simple", target=target)])
            self.load(self.package)
            self.editor.source = SOURCES.index(source)
            self.assertTrue(self.editor.editable)
            self.assertEqual(len(self.editor.actionNames), 1)
            button = self.editor.field(0)
            expected = "B" if target == turbo else target.upper()
            self.assertEqual(button["choices"][button["selected"]], expected)
            self.assertEqual(self.editor.field(1)["visible"], target == turbo)
            if target == turbo:
                self.assertEqual(self.editor.field(1)["value"], 50)
            self.assertFalse(self.model.gpa6Macros.macroNames)
            self.assertFalse(self.model.dirty)
            self.assertEqual(self.model.gpa6Config.blocks(), self.package.blocks())

    def test_layer_create_and_shift_binding(self):
        self.editor.layer = 3
        self.assertFalse(self.editor.layerExists)
        self.editor.addAction()
        self.assertFalse(self.model.dirty)
        self.editor.createLayer()
        self.assertTrue(self.editor.layerExists)
        self.editor.addAction()
        self.editor.layer = 0
        self.editor.source = SOURCES.index("m4")
        self.editor.addAction()
        self.editor.target = list(targets.CATALOG).index("layer_hold")
        self.assertEqual(self.model.gpa6Config.mapping.activators("m4")[0]["target"],
                         {"type": "layer_hold", "layer_id": 3})
        self.assertEqual(self.editor.field(0)["choices"], ["Base", "Shift 3"])
        self.assertTrue(self.model.gpa6Config.mapping.activators("a", layer=3))

    def test_keyboard_capture_uses_physical_keys_and_modifier_sides(self):
        from PySide6.QtCore import Qt

        capture = gpa6_keyboard.capture_key
        for bit, scan in enumerate((37, 50, 64, 133, 105, 62, 108, 134)):
            self.assertEqual(capture(0, scan, False), dict(usage=0, mask=1 << bit))
        # XKB can swap Alt and Ctrl or turn Caps Lock into another Ctrl.
        self.assertEqual(capture(Qt.Key.Key_Control, 64, False), dict(usage=0, mask=4))
        self.assertEqual(capture(Qt.Key.Key_Control, 66, False), dict(usage=57, mask=0))
        self.assertEqual(capture(Qt.Key.Key_Q, 38, False), dict(usage=4, mask=0))
        self.assertEqual(capture(Qt.Key.Key_Exclam, 10, False), dict(usage=30, mask=0))
        self.assertEqual(capture(Qt.Key.Key_A, 123, False), {})  # unsupported physical key
        self.assertEqual(capture(Qt.Key.Key_1, 0, True), dict(usage=89, mask=0))
        self.assertEqual(capture(Qt.Key.Key_F24, 0, False), dict(usage=115, mask=0))
        self.assertEqual(capture(Qt.Key.Key_unknown, 0, False), {})

    def test_protocol_110_options_follow_the_controller_even_with_a_legacy_slot(self):
        self.load(apex_profiles.read_config(FakeApex6(versions=(25, 110, 10))))
        editor = self.editor
        editor.source = SOURCES.index("m4")
        editor.addAction()
        self.assertIn("Disabled", editor.fields[0]["choices"])
        self.assertNotIn("M4", editor.fields[0]["choices"])
        editor.target = editor.targetNames.index("Keyboard key")
        self.assertEqual(editor.fields[0]["maximum"], 254)
        self.assertEqual(editor.fields[1]["maximum"], 255)
        editor.setField(1, 2)
        self.assertEqual(editor.fields[0]["maximum"], 255)
        editor.setField(0, 255)
        self.assertEqual(editor.fields[1]["minimum"], 1)
        editor.target = editor.targetNames.index("Turbo button")
        self.assertEqual(len(editor.fields[0]["choices"]), 14)
        self.assertEqual(editor.fields[1]["maximum"], 65530)
        editor.removeAction()
        self.assertIsNone(self.model.gpa6Config.mapping.activators("m4"))
        for analog in (self.model.gpa6Sticks, self.model.gpa6Triggers):
            self.assertNotIn("Hold Shift layer", analog.targetNames)
            analog.addZone()
            self.assertEqual(len(analog.fields[0]["choices"]), 15)
        self.load(self.package)
        self.assertIn("Hold Shift layer", self.model.gpa6Triggers.targetNames)
        editor.addAction()
        self.assertIn("M4", editor.fields[0]["choices"])

    def test_five_actions_empty_override_and_reset_are_distinct(self):
        self.editor.source = SOURCES.index("m4")
        for _ in range(6):
            self.editor.addAction()
        self.assertEqual(len(self.editor.actionNames), 5)
        for _ in range(5):
            self.editor.removeAction()
        self.assertEqual(self.model.gpa6Config.mapping.activators("m4"), [])
        self.editor.resetButton()
        self.assertIsNone(self.model.gpa6Config.mapping.activators("m4"))
        self.assertFalse(self.model.dirty)

    def test_each_typed_output_and_press_behavior(self):
        self.model.gpa6Config.mapping.ensure_layer(1)
        self.model.gpa6Config.mapping.set_macro(3, steps=[
            {"key": "a", "event": 1, "delay": 0},
            {"key": "a", "event": 0, "delay": 10}], name="Test")
        self.model.setGpa6Mapping(self.model.gpa6Config.mapping)
        self.editor.addAction()
        for index, kind in enumerate(targets.CATALOG):
            self.editor.target = index
            self.assertFalse(self.editor.error, kind)
            self.assertEqual(self.model.gpa6Config.mapping.activators("a")[0]["target"]["type"], kind)
        for index, kind in enumerate(actions.ACTIVATORS):
            self.editor.activator = index
            self.assertEqual(self.model.gpa6Config.mapping.activators("a")[0]["type"], kind)

    def test_missing_macro_and_invalid_values_are_atomic(self):
        self.editor.addAction()
        before = self.model._snapshot()
        self.editor.target = list(targets.CATALOG).index("macro")
        self.assertIn("no macros", self.editor.error)
        self.assertEqual(self.model._snapshot(), before)
        self.editor.target = list(targets.CATALOG).index("simulate_mouse_move")
        before = self.model._snapshot()
        self.editor.setField(0, -129)
        self.assertTrue(self.editor.error)
        self.assertEqual(self.model._snapshot(), before)
        self.editor.longPress = 0
        self.assertEqual(self.model._snapshot(), before)
        self.editor.target = list(targets.CATALOG).index("turbo_gamepad")
        before = self.model._snapshot()
        self.editor.setField(1, 15)
        self.assertIn("multiple of 10", self.editor.error)
        self.assertEqual(self.model._snapshot(), before)
        self.editor.setField(1, 170)
        self.assertEqual(self.editor.field(1)["value"], 170)
        self.assertEqual(self.model.gpa6Config.mapping.activators("a")[0]["target"]["turbo_interval_10ms"], 17)

    def test_timings_are_profile_wide(self):
        self.editor.longPress = 987
        self.editor.doublePress = 234
        self.editor.layer = 2
        self.editor.longPress = 987
        self.assertEqual(self.editor.layer, 2)
        self.editor.createLayer()
        self.assertEqual((self.editor.longPress, self.editor.doublePress), (987, 234))

    def test_gui_edits_match_complete_independent_vendor_fixtures(self):
        fixture = json.loads((Path(__file__).parent / "fixtures/apex6-activators.json").read_text())
        checked = 0
        for case in fixture["cases"]:
            args = case["args"]
            if case["operation"] != "bind" or args.get("source") not in SOURCES:
                continue
            entries = args["activators"]
            if not entries:  # Resets and empty overrides have separate coverage.
                continue
            self.package.mapping = xmul.MappingConfig(bytes.fromhex(case["before_hex"]))
            version = blocks.mapping_header(self.package.mapping.blob)["version"]
            self.package.source["format_versions"][1] = int(version.replace(".", ""))
            self.load(self.package)
            self.editor.layer = args.get("layer", 0)
            self.editor.source = SOURCES.index(args["source"])
            while len(self.editor.actionNames) > len(entries):
                self.editor.removeAction()
            while len(self.editor.actionNames) < len(entries):
                self.editor.addAction()
            for action_index, entry in enumerate(entries):
                self.editor.action = action_index
                self.editor.activator = actions.ACTIVATORS.index(entry["type"])
                target = actions.decode_target(actions.encode_target(entry["target"]))
                self.editor.target = list(targets.CATALOG).index(target["type"])
                for i, (field, _, _) in enumerate(targets.CATALOG[target["type"]].fields):
                    choices = self.editor._targets._choices(field)
                    value = [v for v, _ in choices].index(target[field]) if choices else target[field]
                    if field == "turbo_interval_10ms":
                        value *= 10
                    self.editor.setField(i, value)
                self.assertFalse(self.editor.error, case["name"])
            self.assertEqual(blocks.unwrap_blob(self.model.gpa6Config.mapping.blob, b"XMUL").hex(),
                             case["after_hex"], case["name"])
            checked += 1
        self.assertGreaterEqual(checked, 10)

    def test_unknown_actions_are_read_only_until_explicit_reset(self):
        config = self.package.mapping
        config.set_activators("a", [{"type": "simple", "target": "b"}])
        parsed = gpa6_layout.parse(config.blob)
        raw, layers = parsed.data, parsed.layers
        raw = bytearray(raw)
        entry = next(e for e in layers[0][3] if e[0] == 0)
        raw[entry[1] + 4:entry[1] + 9] = b"\x81\x82\x83\x84\x85"
        config.blob[:] = blocks.wrap_blob(raw)
        self.load(self.package)
        self.assertFalse(self.editor.editable)
        self.assertIn("Unknown", self.editor.actionNames[0])
        self.assertEqual(self.editor.sourceLabels[0], "A → Unsupported action")
        before = self.model._snapshot()
        self.editor.addAction()
        self.editor.removeAction()
        self.editor.activator = 2
        self.assertEqual(self.model._snapshot(), before)
        self.editor.source = SOURCES.index("m4")
        self.editor.addAction()
        self.assertEqual(self.model.gpa6Config.mapping.activators("a")[0]["type"], 0x81)
        self.editor.source = 0
        self.editor.resetButton()
        self.assertTrue(self.editor.editable)

    def test_pending_write_confirms_submitted_bytes_and_blocks_duplicates(self):
        requests = []
        self.model.gpa6Controller.requested.connect(requests.append)
        self.editor.addAction()
        self.model.write(False)
        self.model.write(True)
        self.assertEqual(len(requests), 1)
        request, = requests
        self.assertEqual(request.baseline.uid, self.package.source["uid"])
        self.editor.activator = 2
        self.assertTrue(self.model.gpa6Controller.finished(request, request.candidate))
        self.assertTrue(self.model.dirty)
        self.assertFalse(self.model.writing)
        self.assertEqual(ProfileConfig.thaw(self.model.reviewedSnapshot).mapping.activators("a")[0]["type"], "simple")
        self.assertEqual(self.model.gpa6Config.mapping.activators("a")[0]["type"], "timing_long")

    def test_old_acknowledgement_after_device_switch_is_ignored(self):
        self.editor.addAction()
        self.model.write(False)
        request = self.model.gpa6Controller.session.request
        self.model.clear()
        self.model.setActive(0)
        self.package.source["uid"] = "ff" * 16
        self.load(self.package)
        self.assertFalse(self.model.gpa6Controller.finished(request, request.candidate))
        self.assertEqual(self.model.gpa6Config.source["uid"], "ff" * 16)


class ValueTests(unittest.TestCase):
    def test_cached_telemetry_reuses_verified_uid_until_disconnect(self):
        from gui.apex6 import Backend

        for verified in (False, True):
            with self.subTest(verified=verified):
                pad = FakeApex6()
                pad.main_firmware = 0x9086
                worker = Mock()
                backend = Backend(worker, pad, pad.uid if verified else None)
                self.assertEqual([cmd for cmd, _ in pad.history], [] if verified else [4])
                pad.history.clear()
                backend.refresh_info()
                backend.refresh_status()
                backend.refresh_transport()
                self.assertEqual([cmd for cmd, _ in pad.history], [1, 0xa1, 0xa1, 1])
                info, first, second, versions = [call.args[0] for call in worker.publish.call_args_list]
                self.assertEqual(info.info["battery_steps"], 10)
                self.assertEqual(first, second)
                self.assertEqual(first.state[0], pad.slot)
                self.assertEqual(versions.versions, {"main": "9.0.8.6", "third_party_available": False})

    def test_cached_telemetry_rejects_invalid_identities_at_binding(self):
        from gui.apex6 import Backend

        for supplied in (None, "00" * 16, "ab" * 13, ""):
            with self.subTest(supplied=supplied):
                pad = FakeApex6(uid="00" * 16)
                worker = Mock()
                with self.assertRaises(identity.WrongDevice):
                    Backend(worker, pad, supplied)
                worker.publish.assert_not_called()
                self.assertEqual([cmd for cmd, _ in pad.history], [4] if supplied is None else [])

    def test_unqualified_screen_target_cannot_use_legacy_handover(self):
        from flydigi.codecs import panel

        worker = DeviceWorker()
        io = worker.executor
        io._controller = Mock()
        io._code = "f5"
        io._uid = "12" * 13
        io._selector = "uid:" + io._uid
        worker.set_pad_ready(True)
        frames = (panel.frame_header() + bytes(panel.FRAME_LEN - 4),)
        with patch("gui.jobs.live.upload_screen") as upload:
            worker.upload_screen(frames, 100, False, io._selector, io._code)
        self.assertFalse(upload.called)
        io._controller.assert_not_called()

    def test_k6_identity_on_a_legacy_interface_is_not_admitted(self):
        worker = DeviceWorker()
        pad = TestPad(device_type=150)
        worker.select_pad("uid:" + pad.uid)
        worker.set_pad_ready(True)
        errors = []
        worker.failed.connect(errors.append)
        with patch.object(registry, "find", return_value={"path": pad.path, "uid": pad.uid}), \
                patch.object(registry, "open_pad", return_value=pad):
            worker.load_profile(0)
        self.assertTrue(errors)
        self.assertEqual(pad.asked, [1])
        self.assertIsNone(worker.executor._ctrl)

    def test_gui_gpa6_selection_leaves_daemon_preference_alone(self):
        from flydigi import prefs, registry
        from gui.models.devices import DevicesModel
        saved = prefs.Prefs(Path(tempfile.mkdtemp()) / "prefs.json")
        saved.set_primary_pad("uid:legacy")
        desktop = QSettings(str(saved.path.with_suffix(".ini")), QSettings.IniFormat)
        model = DevicesModel(settings=saved, desktop=desktop)
        pad = FakeApex6()
        entry = registry.probe_pad(pad, registry.blank(pad.path, "pad"), deep=True)
        model.devicesReceived([entry])
        model.select(0)
        self.assertEqual(saved.primary_pad(), "uid:legacy")
        self.assertTrue(model.data(model.index(0, 0), model.SupportedRole))
        self.assertIn("experimental configuration", model.data(model.index(0, 0), model.DetailRole))

    def test_acknowledgement_keeps_edits_made_during_upload(self):
        pad = FakeApex6()
        profile, model = ProfileModel(), LightingModel()
        self.addCleanup(profile.closeFiles)
        profile.modelCode = "k6"
        profile.setSlotCount(4)
        profile.setActive(0)
        model.controller = profile.gpa6Controller
        profile.gpa6.bind_lights(model)
        profile.profileLoaded(0, apex_profiles.read_config(pad).freeze(), "Profile 1")
        model.effect = 1
        model.write(False)
        job = profile.gpa6Controller.session.request
        model.brightness = 33
        self.assertFalse(model.canWrite)
        self.assertTrue(profile.gpa6Controller.finished(job, job.candidate))
        self.assertTrue(model.dirty)
        self.assertEqual(model.brightness, 33)
        self.assertTrue(model.canWrite)
        self.assertFalse(profile.gpa6Controller.finished(job, replace(job.candidate, uid="ff" * 16)))
        self.assertTrue(model.saveNeeded)

    def test_all_effects_and_eight_colours(self):
        pad = FakeApex6()
        model = LightingModel()
        model.replaceProfile(pad.ram(4))
        for mode in range(6):
            model.effect = mode
            while model.colours.canAdd:
                model.colours.add()
            decoded = blocks.lighting_config(model._edited.blob)
            self.assertEqual(decoded["base"]["mode"], mode)
            self.assertEqual(model.colours.allowed, 8 if mode in (2, 3) else 1 if mode == 1 else 0)
            self.assertEqual(model.hasSpeed, mode in (2, 3, 4, 5))

    def test_legacy_screen_refuses_an_existing_bootloader(self):
        from flydigi.codecs import panel
        pad = TestPad()
        worker = DeviceWorker()
        io = worker.executor
        bind_worker(worker, pad)
        io._drop = lambda: None
        frames = (panel.frame_header() + bytes(panel.FRAME_LEN - 4),)
        failures = []
        worker.failed.connect(failures.append)
        with patch("flydigi.screen_ota.find_ports", return_value=["/dev/ttyACM8"]), \
                patch("flydigi.screen_ota.OtaLink") as link:
            worker.upload_screen([], 100, False, io._selector, "k5")
            self.assertIn("nothing to upload", failures[-1])
            self.assertEqual(pad.asked, [])
            worker.set_pad_ready(True)
            worker.upload_screen(frames, 100, False, io._selector, "k5")
            self.assertIn("--port", failures[-1])
            pad.uid = "cc" * 13
            worker.set_pad_ready(True)
            worker.upload_screen(frames, 100, False, io._selector, "k5")
            self.assertIn("UID changed", failures[-1])
            link.assert_not_called()
            self.assertNotIn(31, pad.asked)

    def test_legacy_worker_cannot_write_gpa6_data_and_gpa6_worker_cannot_send_legacy_screen(self):
        worker = DeviceWorker()
        pad = TestPad()
        bind_worker(worker, pad)
        failures = []
        worker.failed.connect(failures.append)
        before = apex_profiles.read_config(FakeApex6()).freeze()
        worker.gpa6_job(apex_job(EditorWrite.for_lighting(before, before.block(4), save=True)))
        self.assertTrue(failures)
        self.assertFalse(pad.asked)
        gpa6_pad = FakeApex6()
        worker.executor._drop()
        bind_worker(worker, gpa6_pad)
        with patch("flydigi.screen_ota.find_ports", return_value=[]):
            worker.upload_screen([], 100, False, "uid:" + gpa6_pad.uid, "k6")
        self.assertFalse(any(cmd == 31 for cmd, _ in gpa6_pad.history))


if __name__ == "__main__":
    unittest.main()
