#!/usr/bin/env python3

# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Smoke test for the application window, loaded exactly as `gui/main.py` does.

The window is brought up through `QQmlApplicationEngine`, not created from
inside a QML test: a top-level Window instantiated by the test engine is never
placed in a graphics scene, and every page it pushes says so. Loading it the
way the application does is both quieter and a truer test.

Only window-level facts are asserted here -- what is in the page stack, what
the models hold after startup. Anything that needs clicking lives in
tests/qml/, inside a window QtQuickTest shows and activates.

    python3 tests/test_shell.py
"""
from collections import deque
from contextlib import contextmanager
from functools import partial
import json
import os
import subprocess
import sys
import tempfile
from threading import Event
import time
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("QSG_RENDER_LOOP", "basic")

# **Before anything imports gui.** Two environment variables, both about not
# letting this suite touch the machine it runs on.
#
# The app now enumerates the bus at startup and writes the chosen pad into the
# preferences file, so without these a test run would probe whatever is plugged
# into the developer's desk -- and could rewrite their auto-mode preferences.
# Neither is a thing a test may do, and the second is the kind of damage nobody
# notices for a week.
#
# The mock bus is the answer to both halves of "what is attached": `hide_real`
# means the window sees these three devices and nothing else, on any machine.
_CONFIG_HOME = tempfile.mkdtemp(prefix="apex5-test-config-")
os.environ["XDG_CONFIG_HOME"] = _CONFIG_HOME
_BUS = os.path.join(_CONFIG_HOME, "mock-bus.json")
with open(_BUS, "w") as _fh:
    json.dump({"hide_real": True, "devices": [
        {"kind": "pad", "code": "k5", "nickname": "Desk"},
        {"kind": "pad", "code": "k5", "nickname": "Couch", "battery": 2},
        {"kind": "dock", "type": 0, "nickname": "Shelf"},
    ]}, _fh)
os.environ["FLYDIGI_MOCK_BUS"] = _BUS

try:
    from PySide6.QtCore import QEvent, QMetaObject, QObject, QPointF, QSettings, Qt, QThread, QUrl
    from PySide6.QtGui import QKeyEvent, QKeySequence, QShortcut
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon
    from PySide6.QtQuickControls2 import QQuickStyle
except ImportError:
    print("PySide6 not installed -- skipping shell tests")
    sys.exit(0)

from flydigi import gpa6, host_client, mock, prefs
from flydigi.host import install, probes, readiness
from flydigi.codecs.gpa6 import blocks, migration, profile as xmul
from gui import app as gui_app
from gui.coordinators import selection as polling
from gui import main as gui_main
from tests.fake_pad import bind_worker
from tests.qml_harness import TestPad

PASSED = []
FAILED = []
WARNINGS = []

# Every App started here owns a worker thread. Qt calls qFatal if a QThread is
# still running when it is destroyed, so a test that raises part way through
# would take the interpreter down at exit with a core dump rather than a
# failure message. Nothing may be left running.
STARTED = []

# Every section the window knows, in the order `Main.qml` lists them. Not what
# the sidebar shows at any given moment: a section belongs to a kind of device,
# and the drawer offers the ones belonging to whichever device is selected.
ALL_SECTIONS = ["Devices", "Controller", "Device", "Buttons", "Macros",
                "Sticks", "Gyro", "Vibration", "Triggers", "Lighting",
                "Screen", "Games", "xHaptics", "DualSense", "Dock", "Setup"]

# What the sidebar offers with a pad selected, which is how the window starts.
SECTIONS = [name for name in ALL_SECTIONS if name not in ("Dock", "xHaptics")]
VADER_SECTIONS = ["Devices", "Controller", "Device", "Buttons", "Macros",
                  "Sticks", "Gyro", "Vibration", "Triggers", "Lighting", "Setup"]

# And with a dock selected. Three, because a pad's pages have nothing to say
# about a dock -- offering Buttons and Macros there would be offering to edit
# something that is not on screen.
DOCK_SECTIONS = ["Devices", "Dock", "Setup"]

# The real poll intervals, kept so the tests that shorten them can put them
# back -- they are module globals, and leaving one at 50 ms would have every
# later test polling a fake pad twenty times a second.
INFO_MS = polling.INFO_INTERVAL_MS
SEARCH_MS = polling.SEARCH_INTERVAL_MS


def check(name, condition, detail=""):
    (PASSED if condition else FAILED).append(name)
    if not condition:
        print(f"  FAIL {name} {detail}")


def pump(qt_app, rounds=60):
    for _ in range(rounds):
        qt_app.processEvents()
        QThread.msleep(20)
        qt_app.processEvents()


@contextmanager
def isolated_pad_bus(*codes):
    with tempfile.TemporaryDirectory() as directory:
        bus = os.path.join(directory, "bus.json")
        with open(bus, "w") as fh:
            devices = [code if isinstance(code, dict) else dict(kind="pad", code=code)
                       for code in codes]
            json.dump({"hide_real": True, "devices": devices}, fh)
        # Prefs' default file is captured when the module is imported.
        local_prefs = partial(prefs.Prefs, path=os.path.join(directory, "games.json"))
        with (patch.dict(os.environ, {mock.ENV: bus, "XDG_DATA_HOME": directory}),
              patch.object(prefs, "Prefs", local_prefs),
              patch.object(host_client, "sessions", return_value={}),
              patch("gui.models.devices.QSettings", return_value=QSettings(
                  os.path.join(directory, "desktop.ini"), QSettings.IniFormat))):
            mock.reset()
            try:
                yield
            finally:
                mock.reset()


def load_shell(qt_app, pad=None, controller=None, *, login_tray=False):
    """Bring the window up with the mock bus or a specialized fixture pad.

    `controller` stands in for the bus rather than for the pad: pass one that
    raises `DeviceNotFound` on demand and the pad can be taken away and put
    back, which is the only way to reach the reconnect path.
    """
    engine = gui_main.build_engine(login_tray=login_tray)
    engine.warnings.connect(
        lambda errors: WARNINGS.extend(e.toString() for e in errors))

    app_object = gui_main.app_singleton(engine)
    STARTED.append(app_object)
    if pad is not None:
        app_object.start(False)
        worker = app_object.thread.worker

        def open_fixture():
            # Record the handle when opened after selection. Closing the app
            # then exercises the worker's ordinary handle cleanup.
            handle = controller() if controller else pad
            if worker.executor._ctrl is not handle:
                bind_worker(worker, handle)
                worker.backend_changed.emit("k5", handle.uid)
            return handle

        worker.executor._controller = open_fixture
        app_object.beginPolling()

    engine.load(QUrl.fromLocalFile(os.path.join(gui_main.QML_DIR, "Main.qml")))
    roots = engine.rootObjects()
    if roots:
        gui_main.DesktopTray(app_object, roots[0], login_tray=login_tray)
    return app_object, engine, (roots[0] if roots else None)


def test_the_window_loads_and_pushes_its_first_page(qt_app):
    pad = TestPad()
    app_object, engine, window = load_shell(qt_app, pad)
    check("the window loads", window is not None)
    if window is None:
        app_object.shutdown()
        return
    pump(qt_app)

    # replace() on an empty stack silently drops the page: the object is
    # created, it is just never shown. The count is what catches that.
    check("the first page is really in the stack",
          window.property("openPageCount") == 1,
          str(window.property("openPageCount")))
    check("the first page is the Controller page",
          window.property("openPageTitle") == "Controller",
          str(window.property("openPageTitle")))
    app_object.shutdown()


def test_startup_reads_only_the_open_profile(qt_app):
    pad = TestPad()
    pad.active = 1
    app_object, engine, window = load_shell(qt_app, pad)
    pump(qt_app)

    # Every config read makes the pad audibly re-seat its trigger motors, so
    # filling the slot list must not read all four.
    check("startup reads exactly one profile", len(pad.reads) == 1,
          str(pad.reads))
    # And it reads the one already running, which costs no switch at all --
    # opening slot 0 by default would switch the pad away and back for nothing.
    check("startup reads the profile the pad is running", pad.reads == [1],
          str(pad.reads))
    check("startup switches the pad not at all", pad.switches == [],
          str(pad.switches))
    check("the pad is still on the profile it started on", pad.active == 1,
          str(pad.active))
    check("the open profile is the running one",
          app_object.profile.cfgId == 1, str(app_object.profile.cfgId))
    check("all four slots are listed", app_object.profile.slots.count == 4)
    app_object.shutdown()


def test_apex5_reload_follows_the_profile_chosen_on_the_pad(qt_app):
    with isolated_pad_bus("k5"):
        pad = mock.instance("mock:pad0")
        pad.active = 1
        app, engine, window = load_shell(qt_app)
        try:
            pump(qt_app)
            profile = app.profile
            name = window.findChild(QObject, "profileName")
            check("the Apex 5 editor starts on the running profile",
                  pad.active == profile.slots.active == profile.cfgId == 1
                  and name.property("text") == "Profile 2")

            # The shortcut on the pad changes the running slot without
            # disconnecting. Both mapping and lighting reads select a slot.
            with patch.object(pad, "send", wraps=pad.send) as sent:
                def profile_commands():
                    # 162–169 cover Apply, mapping and lighting transfers, and Save.
                    frames = (call.args[0] for call in sent.call_args_list)
                    return [(frame[3], frame[5]) for frame in frames if 162 <= frame[3] <= 169]

                pad.active = 2
                app.selection.poll_pad()
                pump(qt_app)
                check("the passive poll moves only the running marker",
                      pad.active == profile.slots.active == 2 and profile.cfgId == 1
                      and name.property("text") == "Profile 2", str(profile.slots.active))
                warning = window.findChild(QObject, "profileMismatch")
                check("the mismatch names both slots and offers a safe reload",
                      warning.property("visible") and not profile.canApply and not app.lighting.canWrite
                      and all(s in warning.property("text") for s in ("Profile 2", "Profile 3", "Reload from pad")))
                check("polling never selects a profile or loads its lighting",
                      not profile_commands(), str(profile_commands()))

                # Another shortcut between polls makes the last status stale.
                # Reload must ask again before sending either selecting read.
                sent.reset_mock()
                pad.active = 3
                QMetaObject.invokeMethod(window.findChild(QObject, "reloadRow"), "click")
                pump(qt_app)
                packets = profile_commands()
                check("Reload reads only the running mapping and lighting without writes",
                      sorted(packets) == [(163, 3), (167, 3)], str(packets))
                check("Reload shows the profile chosen on the Apex 5 and leaves it running",
                      pad.active == profile.slots.active == profile.cfgId == 3
                      and profile.loaded and name.property("text") == "Profile 4"
                      and not warning.property("visible") and profile.canApply and app.lighting.canWrite,
                      str((pad.active, profile.slots.active, profile.cfgId, name.property("text"))))
        finally:
            app.shutdown()


def test_legacy_profile_actions_follow_the_file_and_reload_state(qt_app):
    from flydigi.storage import legacy_profiles
    from gui.jobs.profiles import profiles

    with isolated_pad_bus("k5"), tempfile.TemporaryDirectory() as directory:
        app, engine, window = load_shell(qt_app)
        resume, entered = Event(), Event()

        def delayed(operation):
            def run(*args, **kwargs):
                entered.set()
                resume.wait(5)
                return operation(*args, **kwargs)
            return run

        try:
            pump(qt_app)
            window.show()
            window.openSection(ALL_SECTIONS.index("Controller"))
            pump(qt_app, 8)
            profile = app.profile
            name = window.findChild(QObject, "profileName")
            field = next(c for c in name.findChildren(QObject) if c.metaObject().indexOfSignal("textEdited()") >= 0)
            backup = window.findChild(QObject, "backupButton")
            save = window.findChild(QObject, "saveButton")
            # A native file picker may still be open when the same pad
            # reconnects with another profile running.
            revision = profile.backupRevision()
            pad = mock.instance("mock:pad0")
            bus = os.environ[mock.ENV]
            with open(bus) as source:
                spec = json.load(source)
            for present in (False, True):
                if present:
                    pad.active = 1
                spec["devices"][0]["present"] = present
                with open(bus, "w") as target:
                    json.dump(spec, target)
                app.selection.scan_devices()
                pump(qt_app)
            errors = []
            profile.restoreFailed.connect(errors.append)
            profile.backup(os.path.join(directory, "first.bin"), revision)
            check("a stale file picker cannot export the new running bank",
                  profile.cfgId == 1 and errors and not profile.fileBusy)
            field.forceActiveFocus()
            QTest.keyClick(window, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(window, Qt.Key.Key_A)
            pump(qt_app, 3)
            with patch.object(legacy_profiles, "export", delayed(legacy_profiles.export)):
                profile.backup(os.path.join(directory, "copy.bin"), profile.backupRevision())
                pump(qt_app, 3)
                check("an export disables Save and a second backup",
                      entered.is_set() and profile.fileBusy and not save.isEnabled() and not backup.isEnabled())
                resume.set()
                pump(qt_app, 8)
            check("Save returns for the unapplied edit", save.isEnabled() and backup.isEnabled())
            resume.clear()
            entered.clear()
            with patch.object(profiles, "read_editor", delayed(profiles.read_editor)):
                app.navigation.proceed(app.navigation.requestProfile(-1))
                pump(qt_app, 5)
                check("a retained read blocks backup but still permits typing",
                      entered.is_set() and profile.refreshing and not backup.isEnabled() and name.isEnabled())
                field.forceActiveFocus()
                QTest.keyClick(window, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
                QTest.keyClick(window, Qt.Key.Key_B)
                pump(qt_app, 3)
                resume.set()
                pump(qt_app)
            check("a newer draft stays visible and locked until reload",
                  profile.reloadRequired and profile.title == "b" and not name.isEnabled() and not save.isEnabled(),
                  str((profile.title, profile.reloadRequired, name.isEnabled(), save.isEnabled())))
        finally:
            resume.set()
            app.shutdown()


def test_gpa6_full_backup_buttons(qt_app):
    for spec in (dict(code="k6", device_type=150, firmware="9.0.8.6"), dict(code="f5", dialect="gpa6")):
        with isolated_pad_bus(spec):
            pad = mock.instance("mock:pad0")
            app, engine, window = load_shell(qt_app)
            try:
                window.show()
                window.openSection(ALL_SECTIONS.index("Controller"))
                pump(qt_app, 12)
                owner = app.navigation.currentGpa6
                page = window.property("openPage")
                check("Controller offers a full backup and restore on both families",
                      all(page.findChild(QObject, name).isEnabled() for name in ("gpa6Backup", "gpa6Restore")))
                url = QUrl.fromLocalFile(os.path.join(os.environ["XDG_DATA_HOME"], "full.json"))
                owner.chooseFile(owner.revision, url, False)
                wait_for_library(qt_app, app.library)
                original = pad.global_data[5]
                pad.global_data[5] = 23 if original != 23 else 22
                owner.reload(owner.revision)
                wait_for_library(qt_app, app.library)
                pad.history = deque()
                owner.chooseFile(owner.revision, url, True)
                wait_for_library(qt_app, app.library)
                pump(qt_app, 6)
                confirm = page.findChild(QObject, "gpa6ConfirmRestore")
                first = confirm.property("review")
                check("Full recovery needs approval on the original controller",
                      pad.uid in owner.restoreInfo and first and confirm.isEnabled())
                window.openSection(ALL_SECTIONS.index("Buttons"))
                pump(qt_app, 6)
                window.openSection(ALL_SECTIONS.index("Controller"))
                pump(qt_app, 8)
                page = window.property("openPage")
                confirm = page.findChild(QObject, "gpa6ConfirmRestore")
                app.navigation.proceed(first)
                check("Returning to the preview renews consent without writing",
                      confirm.isEnabled() and confirm.property("review") != first
                      and not any(c in (0x53, 0xa0, 0xa2, 0xa4, 0xa7) for c, _ in pad.history))
                QMetaObject.invokeMethod(confirm, "click")
                wait_for_library(qt_app, app.library)
                check("Only the current confirmation restores controller settings once",
                      not owner.restoring and pad.global_data[5] == original
                      and sum(cmd == 0xa0 for cmd, _ in pad.history) == 1, owner.message)
            finally:
                app.shutdown()


def test_gpa6_factory_reset(qt_app):
    for spec in (dict(code="k6", device_type=150, firmware="9.0.8.6"), dict(code="f5", dialect="gpa6")):
        with isolated_pad_bus(spec):
            pad = mock.instance("mock:pad0")
            pad.change_profile(1)
            app, engine, window = load_shell(qt_app)
            try:
                window.show()
                window.openSection(ALL_SECTIONS.index("Device"))
                pump(qt_app, 12)
                page = window.property("openPage")
                button = page.findChild(QObject, "factoryResetButton")
                dialog = page.findChild(QObject, "factoryResetDialog")
                confirm = dialog.findChild(QObject, "confirmFactoryReset")
                check("Factory Reset is available on Device", button.isVisible() and button.isEnabled())
                pad.history = deque()
                QMetaObject.invokeMethod(button, "click")
                pump(qt_app, 4)
                text = dialog.property("subtitle")
                check("Factory Reset identifies the pad and explains the losses before dispatch",
                      dialog.property("visible") and confirm.property("enabled") and
                      all(word in text for word in (pad.uid, "only profile 2", "calibration", "pairing", "unsaved")))
                QMetaObject.invokeMethod(dialog, "close")
                pump(qt_app, 12)
                check("Closing the reset dialog retires its confirmation",
                      not app.navigation.validReview and not any(cmd == 0xaf for cmd, _ in pad.history))
                QMetaObject.invokeMethod(button, "click")
                pump(qt_app, 4)
                QMetaObject.invokeMethod(confirm, "trigger")
                pump(qt_app, 4)
                deadline = time.monotonic() + 5
                while app.navigation.currentGpa6.writing and time.monotonic() < deadline:
                    pump(qt_app, 2)
                result = page.findChild(QObject, "factoryResetResult")
                check("The Device page reports the readback from one reset",
                      result.isVisible() and "Read back profile 1" in result.property("text")
                      and [data for cmd, data in pad.history if cmd == 0xaf] == [b"\xff"])
            finally:
                app.shutdown()


def test_gpa6_controller_page_follows_a_shortcut_without_reload(qt_app):
    for spec in (dict(code="k6", device_type=152, firmware="9.0.4.1"),
                 dict(code="k6", device_type=150, firmware="9.0.8.6"),
                 dict(code="f5", dialect="gpa6", firmware="7.2.2.8")):
        with isolated_pad_bus(spec):
            app, engine, window = load_shell(qt_app)
            try:
                window.show()
                window.openSection(ALL_SECTIONS.index("Controller"))
                pump(qt_app, 12)
                pad = mock.instance("mock:pad0")
                app.selection.info_timer.stop()
                app.selection.devices_timer.stop()
                pad.history.clear()
                target = (pad.slot + 1) % 4
                pad.change_profile(target)
                row = "profileSlot" + str(target)
                deadline = time.monotonic() + 5
                item = None
                while time.monotonic() < deadline:
                    pump(qt_app, 3)
                    page = window.property("openPage")
                    slots = page.findChild(QObject, "profileSlots")
                    if slots is None:
                        continue
                    item = next((child for child in slots.parentItem().childItems()
                                 if child.objectName() == row), None)
                    if item and item.property("checked"):
                        break
                check(f"{spec['firmware']} follows a shortcut with the Controller timer alone",
                      item is not None and item.property("checked") and pad.slot == target)
                commands = {cmd for cmd, _ in pad.history}
                check("the editor uses read-only GPA6 commands to follow the slot",
                      {0xa1, 0xa3} <= commands and not commands.intersection((0xa0, 0xa2, 0xa4, 0xa7)),
                      str(commands))
            finally:
                app.shutdown()


def test_gpa6_apex_recheck_retains_drafts(qt_app):
    with isolated_pad_bus(dict(code="k6", device_type=150, firmware="9.0.8.6")):
        app, engine, window = load_shell(qt_app)
        try:
            window.show()
            window.openSection(ALL_SECTIONS.index("Controller"))
            pump(qt_app, 12)
            pad = mock.instance("mock:pad0")
            profile = app.profile
            profile.gpa6Buttons.addAction()
            app.lighting.effect = 2
            draft = profile.gpa6Config.freeze()
            original = pad.ram(4)
            slot = pad.slot
            pad.history.clear()
            pad.change_profile((slot + 1) % 4)
            app.pollProfile()
            pump(qt_app, 12)
            pad.configs[slot][4] = blocks.encode_lighting({
                "base": {"mode": 4, "config": {"brightness": 27, "speed": 50}}})
            pad.change_profile(slot)
            app.pollProfile()
            pump(qt_app, 12)
            button = window.findChild(QObject, "reloadButton")
            row = window.findChild(QObject, "gpa6Read")
            discard = window.findChild(QObject, "gpa6DiscardAndReload")
            check("a real conflict offers a nondestructive recheck and a separate discard",
                  profile.reloadRequired and not app.lighting.canWrite and discard and discard.isVisible()
                  and button.property("text") == row.property("text") == "Check again")
            QMetaObject.invokeMethod(row, "click")
            pump(qt_app, 12)
            check("a conflicting recheck leaves both drafts locked and opens no discard dialog",
                  profile.reloadRequired and profile.dirty and app.lighting.dirty
                  and not any(d.property("visible") for d in window.findChildren(QObject, "discardProfileDialog")))
            pad.configs[slot][4] = original
            QMetaObject.invokeMethod(button, "click")
            pump(qt_app, 12)
            check("a matching recheck re-enables editing with the same mapping and lighting drafts",
                  profile.canApply and app.lighting.canWrite and profile.gpa6Config.freeze() == draft
                  and profile.dirty and app.lighting.dirty and app.lighting.effect == 2
                  and button.property("text") == "Reload from pad")
            pad.configs[slot][5] = xmul.timing(pad.ram(5), long_ms=4321)
            app.pollProfile()
            pump(qt_app, 12)
            QMetaObject.invokeMethod(discard, "click")
            pump(qt_app, 6)
            prompt = next((d for d in window.findChildren(QObject, "gpa6ReloadDialog")
                           if d.property("visible")), None)
            check("discarding a real conflict still waits for approval",
                  prompt and profile.dirty and app.lighting.dirty and not profile.canApply)
            if prompt:
                QMetaObject.invokeMethod(prompt.findChild(QObject, "confirmProfileDiscard"), "trigger")
                pump(qt_app, 12)
                check("confirmed reload replaces both drafts with the active profile",
                      profile.canApply and app.lighting.canWrite and not profile.dirty and not app.lighting.dirty
                      and profile.gpa6Config.mapping.blob == pad.ram(5) and app.lighting.effect != 2)
            check("a recheck only reads the active profile",
                  not {0x53, 0xa0, 0xa2, 0xa4, 0xa7}.intersection(cmd for cmd, _ in pad.history))
        finally:
            app.shutdown()


def test_apex_switch_cancels_gestures_started_while_switching(qt_app):
    with isolated_pad_bus(dict(code="k6", device_type=150, firmware="9.0.8.6")):
        app, engine, window = load_shell(qt_app)
        resume, entered = Event(), Event()
        pad = mock.instance("mock:pad0")
        send = pad.send

        def delayed(report, **kwargs):
            if report[3] == 0xa2:
                entered.set()
                resume.wait(5)
            return send(report, **kwargs)

        try:
            window.show()
            pump(qt_app, 10)
            with patch.object(pad, "send", delayed):
                app.navigation.requestProfile(1)
                page = window.property("openPage")
                slots = page.findChild(QObject, "profileSlots")
                rows = [row for row in slots.parentItem().childItems()
                        if row.objectName() in {f"profileSlot{i}" for i in range(4)}]
                check("the GPA6 picker cannot queue a second switch while selecting a slot",
                      len(rows) == 4 and all(not row.isEnabled() for row in rows))
                window.openSection(ALL_SECTIONS.index("Vibration"))
                pump(qt_app, 10)
                slider = window.findChild(QObject, "gpa6FeedbackLevel_gripsSlider")
                QTest.mousePress(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                                 scene_point(slider, 0.935))
                check("a drag can begin while the profile switch is in progress",
                      entered.is_set() and slider.property("pressed") and not app.profile.dirty)
                resume.set()
                pump(qt_app, 15)
            QTest.mouseMove(window, scene_point(slider, 0.65))
            QTest.mouseRelease(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                               scene_point(slider, 0.25))
            check("a drag cannot carry over to the newly selected Apex profile",
                  app.profile.cfgId == 1 and not app.profile.dirty and app.profile.canApply)
            review = app.navigation.requestProfile(2)
            check("a clean GPA6 switch starts without a dialog", not review and app.profile.writing)
            pump(qt_app, 20)
            check("the second switch reaches its own destination", app.profile.cfgId == 2)
        finally:
            resume.set()
            app.shutdown()


def test_the_models_reflect_what_the_pad_reported(qt_app):
    # Five, not six. Six is the charging sentinel, and a pad cannot report it
    # with the charging bit clear -- the fixture used to, which only looked
    # sensible while the scale was wrongly believed to run to eight.
    pad = TestPad(battery=5, wired=False)
    app_object, engine, window = load_shell(qt_app, pad)
    pump(qt_app)

    device = app_object.device
    check("the pad is reported connected", device.connected)
    check("battery comes from the pad", device.battery == 5, str(device.battery))
    check("and five is a full pad", device.battery == device.batterySteps)
    check("battery is reported in five steps, not eight", device.batterySteps == 5)
    check("the connection type comes from the pad",
          device.connectionType == "dongle", device.connectionType)
    check("the summary names the connection", "dongle" in device.summary,
          device.summary)
    check("lighting was read too", app_object.lighting.loaded)
    app_object.shutdown()


def test_a_charging_pad_says_so_rather_than_a_level(qt_app):
    pad = TestPad(charging=True)
    app_object, engine, window = load_shell(qt_app, pad)
    pump(qt_app)
    check("charging is reported", app_object.device.charging)
    app_object.shutdown()


def test_every_section_opens(qt_app):
    pad = TestPad()
    app_object, engine, window = load_shell(qt_app, pad)
    pump(qt_app, rounds=20)

    # Spelled out rather than read back off the window: the drawer's contents
    # are part of what this is checking, so taking the expected list from the
    # thing under test would assert nothing. Every section, including the ones
    # the sidebar is not offering right now -- opening one has to work whether
    # or not its device is the selected one, since that is what the picker does.
    for index, name in enumerate(ALL_SECTIONS):
        window.openSection(index)
        pump(qt_app, rounds=5)
        check(f"the {name} section opens",
              window.property("openPageTitle") == name,
              str(window.property("openPageTitle")))
        check(f"the {name} section does not stack up",
              window.property("openPageCount") == 1,
              str(window.property("openPageCount")))
    app_object.shutdown()


def test_the_drawer_offers_every_section(qt_app):
    """Every section must be reachable from the sidebar, under its own name.

    `openSection(i)` working proves nothing about the drawer: the actions are
    written out one by one, and when the Screen page was added without one,
    every label after it shifted by a section and Setup fell off the end
    entirely. The window still worked; you simply could not get to Setup.
    """
    pad = TestPad()
    app_object, engine, window = load_shell(qt_app, pad)
    pump(qt_app, rounds=20)

    # A QML array arrives as a QJSValue, which is not iterable from here.
    offered = window.property("drawerSections").toVariant() or []
    check("the drawer offers every section, in order", offered == SECTIONS,
          str(offered))

    for index, name in enumerate(SECTIONS[:len(offered)]):
        # And that each entry opens the page it is named after, rather than a
        # neighbour: last time the labels and the indices shifted together, so
        # a list of names alone would have looked right.
        window.pressDrawerAction(index)
        pump(qt_app, rounds=5)
        check(f"the sidebar's {name} entry opens {name}",
              window.property("openPageTitle") == name,
              str(window.property("openPageTitle")))
    app_object.shutdown()


def wait_for_library(qt_app, library):
    """Entries and a backup read on the selected pad can finish separately."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        pump(qt_app, 1)
        if not library.busy:
            return
    raise AssertionError("Profile library did not settle")


def test_profile_library_without_a_selected_pad(qt_app):
    with isolated_pad_bus():
        app, engine, window = load_shell(qt_app)
        window.show()
        window.openSection(ALL_SECTIONS.index("Devices"))
        pump(qt_app, 6)
        page = window.property("openPage")
        QMetaObject.invokeMethod(page.findChild(QObject, "offlineLibrary"), "trigger")
        wait_for_library(qt_app, app.library)
        dialog, = page.findChildren(QObject, "profileLibraryDialog")
        chooser = dialog.findChild(QObject, "libraryFamily")
        check("one offline library offers both controller families",
              dialog.property("visible") and not app.devices.count and app.library.canChoose
              and chooser.isVisible() and chooser.isEnabled() and chooser.property("count") == 2)
        for index in (1, 0, 1):
            chooser.activated.emit(index)
            wait_for_library(qt_app, app.library)
            check(f"offline family {index} permits file operations only",
                  app.library.familyIndex == chooser.property("currentIndex") == index
                  and dialog.findChild(QObject, "libraryImport").isVisible()
                  and dialog.findChild(QObject, "libraryImport").isEnabled()
                  and not dialog.findChild(QObject, "libraryBackupName").isVisible()
                  and not dialog.findChild(QObject, "libraryBackup").isEnabled()
                  and not dialog.findChild(QObject, "libraryRestore").isEnabled())
        QMetaObject.invokeMethod(dialog, "close")
        window.openSection(ALL_SECTIONS.index("Controller"))
        pump(qt_app, 6)
        page = window.property("openPage")
        QMetaObject.invokeMethod(page.findChild(QObject, "openProfileLibrary"), "click")
        wait_for_library(qt_app, app.library)
        dialog, = page.findChildren(QObject, "profileLibraryDialog")
        check("the offline Controller opens the same chosen collection",
              dialog.property("visible") and dialog.findChild(QObject, "libraryFamily").property("currentIndex") == 1
              and not dialog.findChild(QObject, "libraryBackup").isEnabled())
        app.shutdown()


def test_profile_library_follows_the_selected_controller(qt_app):
    apex = dict(kind="pad", code="k6", device_type=150, firmware="9.0.8.6")
    vader = dict(kind="pad", code="f5", dialect="gpa6", firmware="7.2.2.8")
    with isolated_pad_bus(apex, vader):
        pads = [mock.instance(f"mock:pad{i}") for i in range(2)]
        for pad, slot in zip(pads, (2, 1)):
            pad.change_profile(slot)
            pad.history.clear()
        app, engine, window = load_shell(qt_app)
        window.show()
        window.openSection(ALL_SECTIONS.index("Controller"))
        library = app.library
        names = ("Desk", "Couch")
        saved = {}
        for index in (0, 1, 0, 1):
            pad = pads[index]
            if saved:
                # The application can keep the Controller section open. A
                # departing page may still exist during the stack animation.
                app.selectDevice(index, False)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                pump(qt_app, 1)
                page = window.property("openPage")
                if (page is not None and window.property("pageController") is app.navigation.currentGpa6
                        and app.devices.pad == "uid:" + pad.uid and library.canBackup):
                    break
            else:
                raise AssertionError(f"Timed out opening the profile library for {names[index]}")
            QMetaObject.invokeMethod(page.findChild(QObject, "openProfileLibrary"), "click")
            wait_for_library(qt_app, library)
            dialog, = page.findChildren(QObject, "profileLibraryDialog")
            chooser = dialog.findChild(QObject, "libraryFamily")
            backup = dialog.findChild(QObject, "libraryBackup")
            entries = dialog.findChild(QObject, "libraryEntries")
            # A delayed activation from the offline chooser cannot retarget
            # the live command or expose incompatible entries.
            chooser.activated.emit(1 - index)
            check(f"{pad.uid} opens its own family on the running slot",
                  dialog.property("visible") and backup.isEnabled()
                  and library.slot == pad.slot + 1 and library.familyIndex == index
                  and not library.canChoose and not (chooser.isVisible() and chooser.isEnabled()))
            if index not in saved:
                check("the other family's backups are not offered for restore",
                      entries.property("count") == 0 and not dialog.findChild(QObject, "libraryRestore").isEnabled())
                check("an empty library offers backup and import without selection actions",
                      backup.isVisible() and dialog.findChild(QObject, "libraryImport").isVisible()
                      and not entries.isVisible() and not dialog.findChild(QObject, "libraryRemove").isVisible())
                dialog.findChild(QObject, "libraryBackupName").setProperty("text", names[index])
                QMetaObject.invokeMethod(backup, "click")
                wait_for_library(qt_app, library)
                row, = library.entries
                saved[index] = row["id"]
            check(f"{names[index]} is the only compatible backup after selection",
                  entries.isVisible() and entries.property("count") == len(library.entries) == 1
                  and dialog.findChild(QObject, "libraryRestore").isVisible()
                  and dialog.findChild(QObject, "libraryExport").isVisible()
                  and dialog.findChild(QObject, "libraryRemove").isVisible()
                  and library.entries[0]["id"] == saved[index]
                  and library.entries[0]["name"] == names[index]
                  and library.entries[0]["source"]["uid"] == pad.uid
                  and library.entries[0]["source"]["slot"] == pad.slot
                  and dialog.findChild(QObject, "libraryRestore").isEnabled(), library.message)
            QMetaObject.invokeMethod(dialog, "close")
            pump(qt_app, 5)
        check("listing and backing up either controller does not mutate either pad",
              all(command not in (0x53, 0xa0, 0xa2, 0xa4, 0xa7) for pad in pads for command, _ in pad.history))
        app.shutdown()


def test_the_sidebar_follows_the_selected_device(qt_app):
    """Choosing a dock must not leave the pad's pages on offer.

    The window drives one pad and one dock at a time, and the pages of the two
    have nothing to do with each other -- a sidebar offering Buttons and Macros
    while a dock is selected is offering to edit something that is not on
    screen. So the sections belong to a kind of device, and the drawer shows
    the kind that is selected.

    The bus here is the mock one (see the top of this file), which is the only
    way this runs at all: it needs two pads and a dock.
    """
    app_object, engine, window = load_shell(qt_app)
    pump(qt_app, rounds=40)

    devices = app_object.devices
    check("the mock bus is what the window sees", devices.count == 3,
          str(devices.count))
    check("two pads and a dock",
          (devices.padCount, devices.dockCount) == (2, 1),
          f"{devices.padCount}/{devices.dockCount}")
    check("and it says they are not real", devices.hasMock)
    check("a pad is selected to begin with", not devices.currentIsDock)
    offered = window.property("drawerSections").toVariant() or []
    check("so the pad's sections are offered", offered == SECTIONS, str(offered))

    # The dock is last, after the two pads.
    devices.select(2)
    pump(qt_app, rounds=10)
    check("the window follows it", devices.currentIsDock)
    offered = window.property("drawerSections").toVariant() or []
    check("the sidebar is the dock's", offered == DOCK_SECTIONS, str(offered))
    check("and the Dock page is what is open",
          window.property("openPageTitle") == "Dock",
          str(window.property("openPageTitle")))
    check("the dock model was pointed at it",
          app_object.dock.selector == devices.dock,
          f"{app_object.dock.selector} vs {devices.dock}")

    # And back. Choosing a pad returns the pad's pages and the page it was on.
    devices.select(1)
    pump(qt_app, rounds=10)
    check("choosing a pad brings its sections back",
          (window.property("drawerSections").toVariant() or []) == SECTIONS)
    check("and the window is on a pad page again",
          window.property("openPageTitle") == "Controller",
          str(window.property("openPageTitle")))
    check("the dock is still remembered", devices.dock != "", devices.dock)
    # The picker reaching the worker at all. The re-read that follows is hung
    # off the worker's own reply rather than off the picker's signal -- see
    # `worker.select_pad` -- because a request queued from here would arrive
    # ahead of the switch and read the pad that was just switched away from.
    io = app_object.thread.worker.executor
    check("the worker opened the selected pad",
          io._selector == devices.pad and io._ctrl is mock.instance("mock:pad1"),
          f"{io._selector} vs {devices.pad}")
    app_object.shutdown()


def test_offline_profile_does_not_disable_devices_or_dock(qt_app):
    with isolated_pad_bus("k6", dict(kind="dock", type=0)):
        app, engine, window = load_shell(qt_app)
        try:
            window.show()
            window.requestActivate()
            pump(qt_app, 25)
            controller = app.profile.gpa6Controller
            check("Apex and dock both available before unplug",
                  controller.loaded and app.dock.present and not app.devices.currentIsDock)
            window.openSection(ALL_SECTIONS.index("Lighting"))
            pump(qt_app, 15)
            lights = window.property("openPage")
            slider = lights.findChild(QObject, "brightness")
            check("the online controller accepts lighting edits", controller.editable and slider.isEnabled())
            # A verification and the incoming snapshot can both retire
            # gestures before the next editor state notification.
            controller.profileReplacing.emit()
            controller.profileReplacing.emit()
            controller.stateChanged.emit()
            mock.entry_for("mock:pad0")["present"] = False
            # The info timer can hit the vanished node before discovery.
            with patch.object(app.thread.worker.executor, "_controller",
                              side_effect=FileNotFoundError(2, "gone", "/dev/hidraw1")):
                app.requestInfo.emit()
                pump(qt_app, 15)
            check("a missing hidraw node quietly retires only the controller",
                  not app.padReady and not app.device.connected and not app.device.error
                  and not controller.editable and not slider.isEnabled() and app.dock.present, app.device.error)
            app.devices.refresh()
            pump(qt_app, 20)
            check("a clean offline profile stays read-only after discovery",
                  not controller.editable and not slider.isEnabled() and not app.lighting.canWrite
                  and not app.lighting.dirty and not app.profile.dirty)
            window.openSection(ALL_SECTIONS.index("Devices"))
            pump(qt_app, 20)
            page = window.property("openPage")
            cards = page.findChild(QObject, "deviceCards")
            dock, = [item for item in cards.childItems() if item.property("kind") == "dock"]
            button = dock.findChild(QObject, "selectDevice")
            check("Devices remains interactive with the selected Apex offline",
                  app.devices.padCount == 0 and page.isEnabled() and button.isEnabled() and button.isVisible())
            QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, scene_point(button))
            pump(qt_app, 20)
            dock_page = window.property("openPage")
            check("the remaining dock opens with an interactive page",
                  app.devices.currentIsDock and window.property("openPageTitle") == "Dock"
                  and dock_page.findChild(QObject, "dockLedSync").isEnabled())
            window.openSection(ALL_SECTIONS.index("Devices"))
            pump(qt_app, 15)
            check("Devices remains interactive with the dock selected",
                  window.property("openPage").isEnabled() and app.devices.currentIsDock)
        finally:
            app.shutdown()


def test_offline_dock_does_not_disable_devices_or_controller(qt_app):
    with isolated_pad_bus("k6", dict(kind="dock", type=0)):
        app, engine, window = load_shell(qt_app)
        try:
            window.show()
            window.requestActivate()
            pump(qt_app, 25)
            app.selectDevice(1, False)
            window.openSection(ALL_SECTIONS.index("Dock"))
            pump(qt_app, 15)
            dock = window.property("openPage")
            switch = dock.findChild(QObject, "dockLedSync")
            check("the connected dock accepts edits", app.dock.present and switch.isEnabled())
            original = app.dock.uid
            app.dock.brightness = (app.dock.brightness + 5) % 80
            draft = app.dock.brightness
            mock.entry_for("mock:dock1")["present"] = False
            app.dock.reload()
            pump(qt_app, 15)
            check("a dock lost during refresh quietly disables its controls",
                  not app.dock.present and not switch.isEnabled() and not app.dock.error
                  and app.padReady, app.dock.error)
            app.devices.refresh()
            pump(qt_app, 20)
            check("the offline dock stays on screen beside a live controller",
                  app.devices.currentIsDock and app.devices.currentIndex == -1
                  and window.property("openPage") == dock and switch.isVisible() and not switch.isEnabled()
                  and app.dock.uid == original and app.dock.lightingDirty and app.dock.brightness == draft
                  and not app.dock.selector and app.dock.session.target is None)
            window.openSection(ALL_SECTIONS.index("Devices"))
            pump(qt_app, 15)
            check("Devices remains interactive after the selected dock disappears",
                  app.devices.dockCount == 0 and window.property("openPage").isEnabled())
            app.selectDevice(0, False)
            window.openSection(ALL_SECTIONS.index("Lighting"))
            pump(qt_app, 15)
            lights = window.property("openPage")
            check("the connected controller still accepts lighting edits",
                  app.padReady and app.profile.gpa6Controller.editable
                  and lights.findChild(QObject, "brightness").isEnabled())
            mock.entry_for("mock:dock1")["present"] = True
            app.devices.refresh()
            pump(qt_app, 25)
            check("a returning dock recovers its draft without stealing focus",
                  app.dock.present and app.dock.uid == original and app.dock.lightingDirty
                  and app.dock.brightness == draft and not app.devices.currentIsDock
                  and window.property("openPage") == lights)
        finally:
            app.shutdown()


def test_dock_reload_follows_worker_order(qt_app):
    from io import StringIO
    from flydigi.cli import charger
    from flydigi.cli.common import Context
    from flydigi.drivers.dock import CD2

    with isolated_pad_bus(dict(kind="dock")):
        app = gui_app.App()
        dock = mock.instance("mock:dock0")
        editor = app.dock

        def settle():
            for _ in range(150):
                pump(qt_app, 1)
                if editor.present and not editor.busy and editor.session.read is None:
                    return
            raise AssertionError("Dock jobs did not finish")

        # Let another client change both settings between the desktop's
        # verified writes and the next read's claim, on the same mock bus.
        inspect = CD2.inspect
        before = []

        def change_before_read(port):
            before.append((dock.led.brightness, dock.settings[18]))
            context = Context(stdout=StringIO(), stderr=StringIO())
            for args in (["light", "wave-gradient", "--brightness", "88"], ["lighting-sync", "on"]):
                if charger.main(args, context):
                    raise AssertionError(context.stderr.getvalue())
            return inspect(port)

        try:
            app.start()
            settle()
            editor.brightness = 71
            with patch.object(CD2, "inspect", change_before_read):
                editor.apply()
                editor.ledSync = False
                editor.reload()
                settle()
            check("Reload displays the new lighting and switch after both writes",
                  before == [(71, False)] and editor.brightness == 88 and editor.ledSync
                  and not editor.lightingDirty and not editor.error, editor.error)

            editor.reload()
            editor.brightness = 56
            editor.apply()
            editor.brightness = 88
            settle()
            check("Reload before Apply keeps a later revert against the verified upload",
                  dock.led.brightness == 56 and editor.brightness == 88
                  and editor.lightingDirty and not editor.error, editor.error)
        finally:
            app.shutdown()


def test_background_removal_keeps_the_selected_dock(qt_app):
    from flydigi import registry

    with isolated_pad_bus("k6", dict(kind="dock", type=0), dict(kind="dock", type=1)):
        app, engine, window = load_shell(qt_app)
        try:
            def settle():
                for _ in range(150):
                    pump(qt_app, 1)
                    if not app.selection.scan_pending and not app.thread.worker._pending:
                        return
                raise AssertionError("Dock selection did not settle")

            settle()
            first = app.dock.selector
            check("the first dock is available", first and app.dock.present)
            window.hide()
            mock.entry_for("mock:dock1")["present"] = False
            with patch.object(registry, "probe", wraps=registry.probe) as probe:
                app.selection.nodes_timer.timeout.emit()
                settle()
                check("the old dock is retired without probing a replacement",
                      not app.dock.selector and not app.dock.present and not probe.called)
            window.show()
            window.requestActivate()
            settle()
            check("focus refresh never adopts another dock", not app.dock.present
                  and app.devices.dock == first and not app.dock.selector and app.padReady)
            app.selectDevice(1, False)
            settle()
            check("explicitly selecting the remaining dock reads it", app.dock.present
                  and app.dock.selector != first and app.dock.selector == app.devices.dock)
        finally:
            app.shutdown()


def test_dock_swatch_closes_without_switching_docks(qt_app):
    first, second = (dict(kind="dock", type=i) for i in (0, 1))
    with isolated_pad_bus(first, second):
        app, engine, window = load_shell(qt_app)
        try:
            window.show()
            for _ in range(150):
                pump(qt_app, 1)
                if app.dock.present and window.property("openPageTitle") == "Dock":
                    break
            original = app.dock.uid
            row = window.findChild(QObject, "dockColourRow")
            swatch = next(item for item in row.property("contentItem").childItems()
                          if item.objectName() == "dockColourSwatch0")
            dialog = window.findChild(QObject, "dockColourDialog")
            QMetaObject.invokeMethod(swatch, "click")
            pump(qt_app, 4)
            check("the first dock's swatch opens the colour dialog", dialog.property("visible"))

            mock.entry_for("mock:dock0")["present"] = False
            app.dock.reload()
            pump(qt_app, 15)
            check("a missing dock is offline even when another dock is present",
                  not app.dock.present and not app.dock.error and app.dock.uid == original, app.dock.error)
            app.devices.refresh()
            pump(qt_app, 20)
            check("discovery closes the swatch but keeps the selected dock read-only",
                  not dialog.property("visible") and not app.dock.present and app.dock.uid == original
                  and app.devices.currentIndex == -1 and app.devices.currentIsDock
                  and app.devices.dockCount == 1 and not row.isEnabled() and row.isVisible())
            mock.entry_for("mock:dock0")["present"] = True
            app.devices.refresh()
            pump(qt_app, 20)
            check("the same returning dock becomes editable on the same page",
                  app.dock.present and app.dock.uid == original and row.isEnabled()
                  and app.devices.currentIndex == 0 and window.property("openPageTitle") == "Dock")
            app.selectDevice(1, False)
            for _ in range(150):
                pump(qt_app, 1)
                if app.dock.present and app.dock.uid != original:
                    break
            check("the old swatch closes before the next dock can be edited",
                  app.dock.present and app.dock.uid != original and app.dock.coloursUsed
                  and not dialog.property("visible") and not app.dock.lightingDirty)
        finally:
            app.shutdown()


def test_dock_lighting_notices(qt_app):
    # A sleeping pad can be absent from discovery. The dock has no pad ID.
    with isolated_pad_bus(dict(kind="dock", docked=True)):
        dock = mock.instance("mock:dock0")
        dock.settings.update({17: False, 18: True, 25: True})
        app, engine, window = load_shell(qt_app)
        try:
            window.show()
            for _ in range(150):
                pump(qt_app, 1)
                if app.dock.present and window.property("openPageTitle") == "Dock":
                    break
            sleep = window.findChild(QObject, "dockSleepConflict")
            wake = window.findChild(QObject, "dockWakeLighting")
            check("the configured dock shows recovery help even without a visible pad",
                  app.dock.present and wake.property("visible") and not sleep.property("visible")
                  and "own lighting effect" in wake.property("text"))

            def toggle(name):
                button = window.findChild(QObject, name)
                QMetaObject.invokeMethod(button, "click")
                for _ in range(100):
                    pump(qt_app, 1)
                    if not app.dock.session.pending:
                        break
                check(f"{name} confirmed", not app.dock.session.pending and not app.dock.error)

            with patch.object(dock, "_switch", wraps=dock._switch) as write:
                toggle("dockSleepWhenCharging")
                check("sleep explains both overrides", sleep.property("visible") and not wake.property("visible")
                      and all(s in sleep.property("text") for s in ("Lighting sync", "Power display")))
                toggle("dockSleepWhenCharging")
                check("wake shows both Apex 6 Pro remedies", not sleep.property("visible") and wake.property("visible")
                      and all(s in wake.property("text") for s in ("Apex 6 Pro", "Lighting sync", "Power display")))
                check("the notice never replays another switch",
                      [call.args for call in write.call_args_list] == [(17, b"\x01"), (17, b"\x00")])
                toggle("dockLedSync")
                check("power display works independently", wake.property("visible")
                      and "Power display" in wake.property("text") and "Lighting sync" not in wake.property("text"))
                toggle("dockPowerDisplay")
                check("no advice when both effects are off", not wake.property("visible") and not sleep.property("visible"))
                toggle("dockLedSync")
                check("ordinary effects use lighting sync", wake.property("visible")
                      and "Lighting sync" in wake.property("text") and "Power display" not in wake.property("text"))
        finally:
            app.shutdown()


def test_choosing_another_pad_does_not_move_the_page(qt_app):
    """Only a change of *kind* navigates.

    Switching between two pads while editing lighting should leave you on
    Lighting; it is the same page, about a different device.
    """
    pad = TestPad()
    app_object, engine, window = load_shell(qt_app, pad)
    pump(qt_app, rounds=40)

    window.openSection(ALL_SECTIONS.index("Lighting"))
    pump(qt_app, rounds=5)
    app_object.devices.select(1)
    pump(qt_app, rounds=10)
    check("the page stays put", window.property("openPageTitle") == "Lighting",
          str(window.property("openPageTitle")))
    app_object.shutdown()


def test_the_i18n_functions_are_installed(qt_app):
    """Kirigami calls these from QML and throws without them."""
    from PySide6.QtQml import QQmlEngine

    from gui import i18n as gui_i18n

    engine = QQmlEngine()
    shim = gui_i18n.install(engine)

    check("every i18n name is installed",
          all(not shim.property(name).isUndefined() for name in gui_i18n.NAMES),
          str([n for n in gui_i18n.NAMES if shim.property(n).isUndefined()]))

    # The one kirigami-addons calls from FormTextFieldDelegate: a domain, a
    # disambiguation context, then the message and its arguments.
    result = shim.property("i18ndc").call(
        ["kirigami-addons6", "@label", "%1/%2", 3, 10]).toString()
    check("i18ndc substitutes its arguments", result == "3/10", result)

    check("i18nc skips only the context",
          shim.property("i18nc").call(["@label", "%1 left", 7]).toString()
          == "7 left")
    check("i18n takes the message first",
          shim.property("i18n").call(["Battery %1"]).toString() == "Battery %1"
          or shim.property("i18n").call(["Battery %1", 5]).toString() == "Battery 5")
    check("a plural form picks the singular for one",
          shim.property("i18np").call(["%1 game", "%1 games", 1]).toString()
          == "1 game")
    check("a plural form picks the plural otherwise",
          shim.property("i18np").call(["%1 game", "%1 games", 4]).toString()
          == "4 games")


def test_a_game_list_update_that_fails_is_reported(qt_app):
    """The network is never touched here -- the reply handler is."""
    pad = TestPad()
    app_object, engine, window = load_shell(qt_app, pad)
    pump(qt_app, rounds=10)

    # Seed a known list first. Comparing against whatever happened to be on
    # disk makes the "left alone" check vacuous on a machine with no cached
    # gamelist -- as the tautology this replaces was.
    app_object.catalog.fetched([{"enGameName": "Silksong", "isVibration": True},
                         {"enGameName": "Deathloop", "isPS5": True}], "")
    before = app_object.games.count
    check("the seeded list is there to be disturbed", before == 2, str(before))

    app_object.catalog.fetched(None, "Name or service not known")
    check("a failed update is reported",
          "Could not update the game list" in app_object.device.error,
          app_object.device.error)
    check("a failed update leaves the list alone",
          app_object.games.count == before,
          f"{before} -> {app_object.games.count}")
    check("the app is not left thinking it is still fetching",
          not app_object.fetchingGames)
    app_object.shutdown()


def test_a_game_list_update_that_succeeds_replaces_the_list(qt_app):
    pad = TestPad()
    app_object, engine, window = load_shell(qt_app, pad)
    pump(qt_app, rounds=10)

    app_object.catalog.fetched([{"enGameName": "Silksong", "isVibration": True},
                         {"enGameName": "Deathloop", "isPS5": True}], "")
    check("the fetched list is shown", app_object.games.count == 2,
          str(app_object.games.count))
    check("the update is reported", "Game list updated" in app_object.device.status,
          app_object.device.status)
    check("no error is left behind", app_object.device.error == "",
          app_object.device.error)
    app_object.shutdown()


def test_an_unexpected_worker_error_is_reported(qt_app):
    """A bug in a worker slot used to vanish without a trace.

    `_attempt` caught only OSError, DeviceNotFound and ProtocolError. Anything
    else escaped the slot: no reply signal, no `failed`, nothing on screen, and
    the UI waiting forever. A method missing from the fake pad hid an entire
    untested code path that way.
    """
    class BrokenPad(TestPad):
        def send(self, buf, wait=0.3, until=None):
            raise AttributeError("no such thing")

    pad = BrokenPad()
    app_object, engine, window = load_shell(qt_app, pad)
    pump(qt_app)

    check("an unexpected failure reaches the user",
          app_object.device.error != "", repr(app_object.device.error))
    check("and it says what actually went wrong",
          "no such thing" in app_object.device.error, app_object.device.error)
    app_object.shutdown()


def test_shutdown_drains_and_closes_on_the_handle_owner(qt_app):
    """Closing the descriptor early is a race against the worker's own reads."""
    closed_by = []

    class WatchfulPad(TestPad):
        def close(self):
            closed_by.append(QThread.currentThread())

    pad = WatchfulPad()
    app_object, engine, window = load_shell(qt_app, pad)
    pump(qt_app)
    owner = app_object.thread.thread
    finished = app_object.thread.stop()
    check("shutdown joins the HID thread", finished and owner.isFinished())
    # Closing on the owning thread as its final queued action prevents
    # another thread from closing or reusing a descriptor during select().
    check("only the handle owner closes it, exactly once", closed_by == [owner],
          str(closed_by))

    app_object.thread = None
    app_object.shutdown()


def test_loading_the_window_is_warning_free(qt_app):
    """The engine must not report anything while bringing the app up."""
    check("no QML warnings while loading the window", not WARNINGS,
          "; ".join(WARNINGS[:5]))


def test_a_changed_macro_is_applied_and_a_remap_is_not(qt_app):
    """Measured on hardware: a macro is stored by the write and played by the
    apply. The same macros produced nothing until command 162 went out and
    played to the millisecond afterwards, so the write path sends one when the
    macro bytes move -- and not otherwise, since applying makes the pad
    audibly re-seat its trigger motors over a remap that never needed it."""
    from flydigi.domain import controls

    pad = TestPad()
    app_object, _engine, _window = load_shell(qt_app, pad)
    pump(qt_app)
    profile = app_object.profile
    if profile.config is None:
        check("a profile is open to edit", False)
        app_object.shutdown()
        return

    pad.switches.clear()
    profile.config.set_mapping("m2", "a")
    profile.markChanged()
    profile.write(False)
    pump(qt_app)
    check("a remap does not re-apply the profile", pad.switches == [],
          str(pad.switches))

    pad.switches.clear()
    profile.config.set_macro("m1", [
        {"delay": 0, "key": "a", "event": controls.MACRO_PRESS},
        {"delay": 80, "key": "a", "event": controls.MACRO_RELEASE}])
    profile.markChanged()
    profile.write(False)
    pump(qt_app)
    check("a macro edit re-applies the profile it was written to",
          pad.switches == [profile.cfgId], str(pad.switches))
    app_object.shutdown()


def test_legacy_macro_import(qt_app):
    from flydigi.codecs import legacy
    from flydigi.domain import controls

    with isolated_pad_bus("f5"), tempfile.NamedTemporaryFile() as raw:
        pad = mock.instance("mock:pad0")
        config = legacy.MappingConfig(pad.blobs[0], 0, legacy.MacroStore(pad.macro_blobs[0]))
        config.set_macro("m1", [{"delay": 0, "key": "a", "event": controls.MACRO_PRESS},
                                {"delay": 80, "key": "a", "event": controls.MACRO_RELEASE}])
        pad.macro_blobs[0][:] = config.macro_page
        app, engine, window = load_shell(qt_app)
        try:
            pump(qt_app)
            profile = app.profile
            raw.write(profile.config.blob)
            raw.flush()
            dialog = window.findChild(QObject, "macroImportDialog")
            keep = window.findChild(QObject, "keepCurrentMacros")
            clear = window.findChild(QObject, "clearCurrentMacros")

            def request():
                review = app.navigation.prepare("import")
                app.navigation.requestImport(review, QUrl.fromLocalFile(raw.name))
                pump(qt_app, 20)

            request()
            check("bare legacy import presents two explicit macro choices",
                  dialog.property("visible") and keep.property("enabled") and clear.property("enabled")
                  and profile.macros.count == 1 and not profile.dirty)
            QMetaObject.invokeMethod(dialog, "close")
            pump(qt_app, 20)
            check("dismissing the choice preserves the draft and expires both actions",
                  not profile.macroReviewId and not profile.dirty
                  and not keep.property("enabled") and not clear.property("enabled"))
            request()
            QMetaObject.invokeMethod(keep, "trigger")
            pump(qt_app, 20)
            check("Keep preserves the current controller recording",
                  not profile.dirty and profile.macros.count == 1 and not dialog.property("visible"),
                  str((profile.dirty, profile.macros.count, dialog.property("visible"), profile.macroReviewId)))
            request()
            QMetaObject.invokeMethod(clear, "trigger")
            pump(qt_app, 20)
            check("Clear affects the draft alone until Apply",
                  profile.dirty and profile.macros.count == 0 and not dialog.property("visible")
                  and pad.macro_blobs[0] == config.macro_page and not pad.saved,
                  str((profile.dirty, profile.macros.count, dialog.property("visible"), profile.macroReviewId)))
        finally:
            app.shutdown()


def test_vader_reload_keeps_lighting_on_the_macro_slot(qt_app):
    from flydigi import lighting

    with isolated_pad_bus("f5"):
        pad = mock.instance("mock:pad0")
        pad.active = 2
        pad.led_slots[2][lighting.OFF_BRIGHTNESS] = 9
        original = bytes(pad.led_blob)
        with patch.object(pad, "_read_led", wraps=pad._read_led) as reads:
            app, engine, window = load_shell(qt_app)
            try:
                pump(qt_app)
                profile = app.profile
                check("Vader opens the running profile and its lighting",
                      profile.cfgId == 2 and app.lighting.brightness == 9)
                profile.macros.build(profile.padKeys.index("z"))
                profile.macros.endEdit()
                profile.write(False)
                pump(qt_app)
                app.reload()
                pump(qt_app)
                check("Vader reload never pages in slot zero",
                      [call.args[0][0] for call in reads.call_args_list] == [2, 2])
                check("the staged Z macro is still visible after reload",
                      pad.active == 2 and profile.config.macro("z") is not None
                      and profile.macros.count == 1)
                app.lighting.brightness = 11
                app.lighting.write(True)
                pump(qt_app)
                check("lighting saves to the profile with the macro",
                      pad.active == 2 and pad.led_slots[2][lighting.OFF_BRIGHTNESS] == 11
                      and bytes(pad.led_blob) == original and not app.lighting.dirty)
                profile.select(1)
                pump(qt_app)
                check("lighting follows the next Vader profile",
                      pad.active == 1 and app.lighting.brightness == 20)
                pad.active = 3  # hardware selection changed after the last read
                app.lighting.brightness = 8
                app.lighting.write(True)
                pump(qt_app)
                check("a stale lighting edit cannot switch or save the wrong profile",
                      pad.active == 3 and app.lighting.dirty and app.device.connected
                      and "profile" in app.device.error.lower()
                      and pad.led_slots[1][lighting.OFF_BRIGHTNESS] == 20
                      and pad.led_slots[3][lighting.OFF_BRIGHTNESS] == 20)
            finally:
                app.shutdown()


def test_slow_discovery_does_not_queue_timer_scans(qt_app):
    from flydigi import registry

    with isolated_pad_bus("f5", "k5"):
        mock.instance("mock:pad0").versions["main"] = "7.2.2.8"
        app = gui_app.App()
        app.start(False)
        requests = []
        app.requestDevices.connect(lambda: requests.append(None))

        def finish(*, ready=False):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if not app.selection.scan_pending and (not ready or app.padReady):
                    return
                pump(qt_app, 1)

        try:
            # Do not process the worker's queued replies until both timers
            # have fired repeatedly, as they do during a slow receiver probe.
            for _ in range(10):
                app.selection.info_timer.timeout.emit()
                app.selection.devices_timer.timeout.emit()
            finish()
            check("periodic discovery shares one scan",
                  len(requests) == 1 and app.devices.count == 2 and not app.padReady)
            app.selection.devices_timer.timeout.emit()
            app.devices.refresh()
            app.devices.refresh()
            app.devices.select(1)
            finish(ready=True)
            check("a manual refresh runs once more without losing a selection",
                  len(requests) == 3 and app.padReady
                  and app.devices.pad == "uid:" + mock.instance("mock:pad1").uid)
            with patch.object(registry, "list_devices", side_effect=OSError("test failure")):
                app.devices.refresh()
                finish()
            app.selection.devices_timer.timeout.emit()
            finish()
            check("a failed discovery releases the next scan", len(requests) == 5 and not app.selection.scan_pending)
        finally:
            app.shutdown()


def test_a_vader_is_refused_before_anything_is_written(qt_app):
    """An explicitly selected Vader 4 is identified before any writer runs."""
    from flydigi import registry
    from gui.worker import DeviceWorker

    with isolated_pad_bus(85):
        worker = DeviceWorker()
        worker.select_pad("uid:" + mock.instance("mock:pad0").uid)
        failures = []
        worker.failed.connect(failures.append)
        with patch.object(registry, "open_pad", wraps=registry.open_pad) as opened:
            worker.set_pad_ready(True)
            result = worker.apply_vibration({})
        check("the write never ran", result is None, str(result))
        check("and it was reported", failures, str(failures))
        check("naming the pad that answered",
              failures and "Vader 4" in failures[0], str(failures))
        check("and what was expected",
              failures and "Apex 5" in failures[0], str(failures))
        # A refusal is not a stale handle: retrying would ask the same device
        # the same question, so it must be reported on the first attempt.
        check("without a second attempt", opened.call_count == 1 and len(failures) == 1,
              str(failures))


def hotplug(qt_app, pad, absent, search_ms=50, info_ms=None):
    """Bring the window up over a pad that can be taken away and put back.

    `absent` is a one-key dict the caller flips; the worker asks it on every
    attempt, so the pad leaves and returns exactly as it does on a bus -- from
    the app's side, without anything telling it so.

    Both poll intervals are the module's own globals, so a caller shortening
    either must put it back with `restore_intervals`. `info_ms` is left alone by
    default: a test that wants to see the pad go away has to shorten it, and one
    that only wants to see it arrive can then assert the real thirty seconds are
    back in force.

    The intervals are set before `load_shell`, because it is what starts the
    poll and the interval it picks is read at that moment.

    The engine comes back with the app because it owns it: the App is the
    engine's QML singleton, so a caller that keeps only the app gets the C++
    object deleted underneath it the moment the engine is collected.
    """
    from flydigi import device as flydigi_device

    polling.SEARCH_INTERVAL_MS = search_ms
    if info_ms is not None:
        polling.INFO_INTERVAL_MS = info_ms

    def controller():
        if absent["still"]:
            raise flydigi_device.DeviceNotFound("no Flydigi controller found")
        return pad

    return load_shell(qt_app, pad, controller)


def restore_intervals():
    polling.INFO_INTERVAL_MS = INFO_MS
    polling.SEARCH_INTERVAL_MS = SEARCH_MS


def test_a_pad_that_arrives_late_is_found_and_read(qt_app):
    """The pad was not there when the window opened, and then it is.

    Two failures in one, and the second is the one that survived being noticed:
    a pad that answered late used to fill in the header and nothing else, so the
    sidebar said "Apex 5" over pages that had never been read. Nothing came back
    until someone pressed Reload.
    """
    pad = TestPad()
    pad.active = 2
    absent = {"still": True}
    app_object, engine, window = hotplug(qt_app, pad, absent)
    try:
        pump(qt_app)
        check("a pad that is not there is not claimed to be",
              not app_object.device.connected)
        check("and nothing is read off it", pad.reads == [], str(pad.reads))
        # Looked for on the short interval, which is the difference between
        # noticing a pad and noticing it half a minute later.
        check("a missing pad is looked for often",
              app_object.selection.info_timer.interval() == 50,
              str(app_object.selection.info_timer.interval()))

        absent["still"] = False
        pump(qt_app)
        check("the pad is found without anyone asking",
              app_object.device.connected)
        # The one the pad is running, and only that one: a reconnect is no
        # reason to make the pad re-seat its trigger motors four times.
        check("and the profile it is running is read", pad.reads == [2],
              str(pad.reads))
        check("the lighting comes back too", app_object.lighting.loaded)
        check("and so does the firmware version",
              app_object.device.firmware == "7.0.4.5",
              app_object.device.firmware)
        # And once it is there the hunt stops: a found pad is only being watched
        # for battery, and every ask costs it an exchange.
        check("a pad that is there is left alone",
              app_object.selection.info_timer.interval() == INFO_MS,
              str(app_object.selection.info_timer.interval()))
    finally:
        restore_intervals()
    app_object.shutdown()


def test_a_pad_that_was_there_all_along_is_read_once(qt_app):
    """Launching is a reconnect, and must cost what one costs.

    Startup and hotplug come down the same path on purpose -- the poll asks how
    the pad is doing, and the answer pulls the rest in -- so the thing to hold
    is one passive status query before any profile selection. Subsequent
    checks guard the selected bank and both live effects. This test caught
    duplicate startup work when `reload` was kicked off by the window
    as well, and its info request arrived on the heels of the one that had just
    been answered.

    The hunt interval is left long on purpose. At 50 ms it fires two or three
    times before the first reply lands and slows it down again, and then the
    counts this is about are whatever the scheduler felt like.
    """
    from flydigi.codecs.legacy import layout

    pad = TestPad()
    pad.active = 3
    absent = {"still": False}
    app_object, engine, window = hotplug(qt_app, pad, absent, search_ms=5000)
    try:
        pump(qt_app)
        check("the pad is there and says so", app_object.device.connected)
        check("its profile is read exactly once", pad.reads == [3],
              str(pad.reads))
        first_read = next((i for i, cmd in enumerate(pad.asked)
                           if cmd == layout.CMD_READ), len(pad.asked))
        check("startup polls the active slot once before selecting",
              pad.asked[:first_read].count(layout.CMD_STATUS) == 1, str(pad.asked))
        # Verify the selected bank after reading, before each command 81
        # (including the delay before replay) and after completing both.
        status = layout.CMD_STATUS
        replay = [cmd for cmd in pad.asked[first_read:] if cmd in (status, 81, 167)]
        check("status checks guard the profile, both effects and the lighting read",
              replay == [status, status, 81, status, 81, status, status, 167, status], str(replay))
    finally:
        restore_intervals()
    app_object.shutdown()


def test_a_dismissed_no_controller_message_stays_dismissed(qt_app):
    """The hunt runs every two seconds and fails the same way every time.

    Reporting each round put the banner back seconds after it was closed, for
    something the header already says in words. A failure that differs, or one
    that follows a spell of the pad answering, is still news.
    """
    pad = TestPad()
    absent = {"still": True}
    # Both shortened: the pad has to be seen going away again at the end, and
    # that is the slow interval's job.
    app_object, engine, window = hotplug(qt_app, pad, absent, info_ms=50)
    try:
        pump(qt_app, rounds=20)
        check("the first failure is reported", app_object.device.error != "",
              app_object.device.error)
        app_object.device.error = ""                  # what Dismiss does
        pump(qt_app, rounds=40)                       # many more poll rounds
        check("and dismissing it makes it stay gone",
              app_object.device.error == "", app_object.device.error)
        check("while the header still says what is wrong",
              not app_object.device.connected)

        # The pad answering and going again is a change, so it is news again.
        absent["still"] = False
        pump(qt_app, rounds=20)
        check("the pad is found", app_object.device.connected)
        absent["still"] = True
        pump(qt_app, rounds=20)
        check("and losing it afterwards is reported",
              app_object.device.error != "", app_object.device.error)
    finally:
        restore_intervals()
    app_object.shutdown()


def test_a_pad_that_comes_back_keeps_unsaved_edits(qt_app):
    """Sleeping and waking is not the same request as pressing Reload.

    The pad sleeps in minutes and an editing session touches it not at all, so
    this is the ordinary way an edit meets a reconnect -- and re-reading over
    the top of it would be the app throwing away work nobody asked it to.
    """
    pad = TestPad()
    pad.active = 1
    absent = {"still": False}
    # Both intervals shortened: the pad has to be seen leaving as well as
    # arriving, and leaving is only ever noticed by the slow one.
    app_object, engine, window = hotplug(qt_app, pad, absent, info_ms=50)
    try:
        pump(qt_app)
        app_object.profile.title = "Unsaved"
        app_object.lighting.brightness = 3
        check("the edits are there to lose", app_object.profile.dirty
              and app_object.lighting.dirty)

        absent["still"] = True
        pump(qt_app)
        check("the pad going away is noticed", not app_object.device.connected)
        absent["still"] = False
        pump(qt_app)

        check("it comes back", app_object.device.connected)
        check("the profile edit survives it",
              app_object.profile.title == "Unsaved",
              app_object.profile.title)
        check("the lighting edit too", app_object.lighting.brightness == 3,
              str(app_object.lighting.brightness))
        # Not re-read, which is the same fact from the pad's side: a second read
        # here is exactly what would have overwritten the edit.
        check("and the profile is not read over the top of it",
              pad.reads == [1], str(pad.reads))
    finally:
        restore_intervals()
    app_object.shutdown()


def test_leaving_a_section_destroys_its_page(qt_app):
    """A page the window has navigated away from must actually go.

    **It did not, for the whole life of the window.** `pageFor` memoised every
    page it built and nothing ever called `pop`, `clear` or `destroy`, and
    Kirigami does not destroy a replaced page either: `ColumnView::replaceItem`
    gates its `deleteLater` on `shouldDeleteOnRemove`, which is false as soon as
    an item has a visual parent, and the page is created with `pageStack` as its
    parent. So every section ever opened stayed alive, and a live page's
    bindings re-evaluate whether or not anyone can see them -- seven profile
    pages meant seven footers recomputing on every `dirtyChanged` for six
    footers nobody was looking at.

    Nothing else here can see that. The window looks and behaves identically
    either way; the only difference is how much work a notification causes. So
    this asserts the page object itself is gone, by name, from the object tree.
    """
    pad = TestPad()
    app_object, engine, window = load_shell(qt_app, pad)
    pump(qt_app, rounds=20)

    check("the window opens on Controller",
          window.property("openPageTitle") == "Controller",
          str(window.property("openPageTitle")))
    check("and that page exists",
          window.findChild(QObject, "controllerPage") is not None)

    window.pressDrawerAction(SECTIONS.index("Triggers"))
    # Long enough for the deferred `destroy` to run: it is deferred on purpose,
    # because the outgoing page is still being animated away when the window
    # asks for it to go.
    pump(qt_app, rounds=80)

    check("the section that was opened is there",
          window.findChild(QObject, "triggersPage") is not None)
    check("and the one that was left is not",
          window.findChild(QObject, "controllerPage") is None)

    # Going back rebuilds it, which is the other half of the bargain.
    window.pressDrawerAction(SECTIONS.index("Controller"))
    pump(qt_app, rounds=40)
    check("going back builds it again",
          window.findChild(QObject, "controllerPage") is not None)
    check("and shows it", window.property("openPageTitle") == "Controller",
          str(window.property("openPageTitle")))
    app_object.shutdown()


def test_apex6_pages_and_switching_back_to_apex5(qt_app):
    with isolated_pad_bus("k6", "k5", "f5", {"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        gpa6_pad = mock.instance("mock:pad0")
        legacy = mock.instance("mock:pad1")
        gpa6_pad.features |= 1 << gpa6.FEATURES.index("screen")
        gpa6_pad.change_profile(2)
        app, engine, window = load_shell(qt_app)
        window.show()
        pump(qt_app)
        check("GPA6 startup reads the current slot", app.profile.cfgId == gpa6_pad.slot == 2)
        check("GPA6 startup loads settings and lighting", app.settings.loaded and app.lighting.loaded)
        check("GPA6 sidebar offers only wired editors",
              window.property("drawerSections").toVariant() == ["Devices", "Controller", "Device", "Buttons", "Macros", "Sticks", "Gyro", "Vibration", "Triggers", "Lighting", "Screen", "xHaptics", "DualSense", "Setup"])
        for name in ("Controller", "Device", "Buttons", "Macros", "Sticks", "Gyro", "Vibration", "Triggers", "Lighting", "Screen", "xHaptics", "DualSense"):
            window.openSection(ALL_SECTIONS.index(name))
            pump(qt_app, rounds=5)
            check(f"GPA6 {name} page opens", window.property("openPageTitle") == name)
        app.lighting.effect = 2
        app.devices.select(1)
        pump(qt_app)
        check("Apex 5 model returns after switching", app.thread.worker.executor._ctrl is legacy
              and app.profile.activeController is None and app.profile.loaded)
        check("Apex 5 lighting replaces GPA6 edits", not app.lighting.profileLighting and not app.lighting.dirty)
        check("Apex 5 sidebar returns", window.property("drawerSections").toVariant() == SECTIONS)
        window.openSection(ALL_SECTIONS.index("Buttons"))
        app.devices.select(0)
        pump(qt_app)
        check("switching to GPA6 keeps the shared Buttons page", window.property("openPageTitle") == "Buttons")
        check("GPA6 profile loads again", app.thread.worker.executor._ctrl is gpa6_pad
              and app.profile.activeController is not None and app.profile.loaded)
        window.openSection(ALL_SECTIONS.index("DualSense"))
        check("GPA6 DualSense works without adaptive triggers",
              not app.devices.capabilities.get("adaptive_triggers") and app.devices.relay_target().available)
        app.devices.select(2)
        pump(qt_app)
        check("switching to Vader leaves the relay page",
              window.property("openPageTitle") == "Controller"
              and "DualSense" not in window.property("drawerSections").toVariant()
              and not app.devices.relay_target().available)
        check("Vader offers the vendor's factory lighting slots",
              app.devices.capabilities["factory_lighting_slots"] == [0, 1, 3])
        window.openSection(ALL_SECTIONS.index("Buttons"))
        app.devices.select(3)
        pump(qt_app)
        check("GPA6 Vader keeps Buttons open with its own model",
              window.property("openPageTitle") == "Buttons" and (window.property("pageController") is app.vader5.gpa6Controller)
              and app.vader5.gpa6Controller.loaded and not app.profile.loaded)
        check("GPA6 Vader has the GPA6 editors, without Apex-only pages",
              window.property("drawerSections").toVariant() == VADER_SECTIONS)
        window.pressDrawerAction(VADER_SECTIONS.index("Devices"))
        pump(qt_app, rounds=10)
        cards = window.findChild(QObject, "deviceCards")
        rows = cards.childItems()
        offers = [card.property("uid") for card in rows
                  if (button := card.findChild(QObject, "exportDeviceSnapshot")) and button.isVisible()]
        check("only the GPA6 Vader offers a diagnostic export", offers == [mock.instance("mock:pad3").uid])
        configure = next(button for card in rows
                         if (button := card.findChild(QObject, "configureDevice")) and button.isVisible())
        QMetaObject.invokeMethod(configure, "click")
        pump(qt_app, rounds=10)
        check("Configure opens the Vader Controller page",
              window.property("openPageTitle") == "Controller" and (window.property("pageController") is app.vader5.gpa6Controller)
              and window.findChild(QObject, "gpa6Backup").isEnabled())
        window.openSection(ALL_SECTIONS.index("Triggers"))
        for row, name in enumerate(("Apex 6", "Apex 5", "legacy Vader")):
            app.selectDevice(row, False)
            deadline = time.monotonic() + 5
            while not (app.padReady and app.profile.loaded) and time.monotonic() < deadline:
                pump(qt_app, 1)
            check(f"Vader Triggers follows {name} capabilities",
                  window.property("openPageTitle") == "Triggers"
                  and not (window.property("pageController") is app.vader5.gpa6Controller)
                  and "Triggers" in window.property("drawerSections").toVariant())
            if row:
                pump(qt_app, 4)
                page = next((p for p in window.findChildren(QObject, "triggersPage") if p.isVisible()), None)
                check(f"{name} shows travel and gates adaptive effects independently",
                      page is not None and page.findChild(QObject, "strokeStart_left").isVisible()
                      and page.findChild(QObject, "effect_left").isVisible() == (row == 1))
            if row == 2:
                side = app.profile.triggers.left
                original = bytes(app.profile.config.blob)
                side.effect = 3
                check("Vader rejects force effects even through the model", not app.profile.dirty)
                side.strokeStart = 32
                edited = bytes(app.profile.config.blob)
                check("Vader travel touches only the left curve",
                      side.strokeStart == 32 and edited != original
                      and edited[:123] == original[:123] and edited[130:] == original[130:])
                app.reload()
                pump(qt_app, 8)
            app.selectDevice(3, False)
            wait_for_vader(qt_app, app.vader5)
        app.devices.select(1)
        pump(qt_app)
        check("returning to Apex 5 restores the editor",
              window.property("drawerSections").toVariant() == SECTIONS and app.profile.loaded
              and not (window.property("pageController") is app.vader5.gpa6Controller) and not app.vader5.gpa6Controller.loaded)
        app.shutdown()


def test_desktop_and_daemon_selections_survive_relaunch(qt_app):
    with isolated_pad_bus("k5", "k6", "f5", {"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        legacy = mock.instance("mock:pad0")
        vader = mock.instance("mock:pad3")
        app, engine, window = load_shell(qt_app)
        pump(qt_app, 20)
        window.openSection(ALL_SECTIONS.index("Devices"))
        pump(qt_app, 8)
        combo = window.findChild(QObject, "daemonPad")
        check("daemon selector offers only Automatic and the Apex 5",
              combo.property("count") == 2 and combo.property("currentIndex") == 0
              and not combo.property("wheelEnabled"))
        app.devices.select(3)
        pump(qt_app, 12)
        combo.activated.emit(1)
        pump(qt_app, 5)
        check("choosing a daemon controller leaves the GPA6 Vader open",
              app.vader5.gpa6Controller.loaded and app.devices.pad == "uid:" + vader.uid
              and combo.property("currentIndex") == 1
              and prefs.Prefs().primary_pad() == "uid:" + legacy.uid)
        app.shutdown()
        app, engine, window = load_shell(qt_app)
        pump(qt_app, 22)
        check("the desktop reopens the Vader through its GPA6 editor",
              app.vader5.gpa6Controller.loaded and app.devices.pad == "uid:" + vader.uid
              and (window.property("pageController") is app.vader5.gpa6Controller))
        window.openSection(ALL_SECTIONS.index("Devices"))
        pump(qt_app, 8)
        combo = window.findChild(QObject, "daemonPad")
        check("the daemon selection also survived relaunch", combo.property("currentIndex") == 1)
        combo.activated.emit(0)
        app.devices.select(0)
        pump(qt_app, 10)
        check("opening Apex 5 leaves Automatic in effect",
              combo.property("currentIndex") == 0 and prefs.Prefs().primary_pad() is None)
        app.shutdown()


def test_vader5_mapping_repair(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        pad = mock.instance("mock:pad0")
        original = xmul.MappingConfig(pad.ram(5))
        for key in ("m1", "m2"):
            original.set_activators(key, [{"type": "simple", "target": key}])
        pad.configs[pad.slot][5] = bytes(original.blob)
        app, engine, window = load_shell(qt_app)
        wait_for_vader(qt_app, app.vader5)
        window.openSection(ALL_SECTIONS.index("Buttons"))
        pump(qt_app, 8)
        page = window.property("openPage")
        force = page.findChild(QObject, "forceWriteCheckBox")
        save = page.findChild(QObject, "saveButton")
        reset = page.findChild(QObject, "gpa6ResetButton")
        buttons = app.vader5.gpa6.buttons
        buttons.source = buttons.sourceNames.index("M1")
        QMetaObject.invokeMethod(reset, "click")
        check("a partial repair identifies the remaining button and keeps saving disabled",
              "M2" in app.vader5.gpa6.mappingIssue and not force.isEnabled() and not save.isEnabled())
        buttons.source = buttons.sourceNames.index("M2")
        QMetaObject.invokeMethod(reset, "click")
        check("finishing the local repair enables saving without touching the controller",
              force.isEnabled() and save.isEnabled() and pad.ram(5) == original.blob)
        app.shutdown()


def wait_for_vader(qt_app, editor):
    deadline = time.monotonic() + 5
    while (not editor.gpa6Controller.loaded or editor.busy) and time.monotonic() < deadline:
        pump(qt_app, 1)


def type_number(window, field, value):
    field.forceActiveFocus()
    QTest.keyClick(window, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
    for digit in str(value):
        QTest.keyClick(window, getattr(Qt.Key, "Key_" + digit))


def scene_point(item, x=0.5, y=0.5):
    return item.mapToScene(QPointF(item.width() * x, item.height() * y)).toPoint()


def cancel_prompt(qt_app, window, prompt):
    QTest.keyClick(window, Qt.Key.Key_Escape)
    deadline = time.monotonic() + 3
    while prompt.property("visible") and time.monotonic() < deadline:
        pump(qt_app, 1)


def click_sleep_apply(window):
    button = window.findChild(QObject, "applySleepButton")
    QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, scene_point(button))


def test_legacy_sleep_input(qt_app):
    with isolated_pad_bus("k5"):
        app, engine, window = load_shell(qt_app)
        window.show()
        pump(qt_app, 18)
        window.openSection(ALL_SECTIONS.index("Device"))
        pump(qt_app, 8)
        spin = window.findChild(QObject, "sleepMinutes")
        apply = window.findChild(QObject, "applySleepButton")
        sent = []
        app.settings.writeRequested.connect(lambda req: sent.append(req.change.value))
        type_number(window, spin, 42)
        check("legacy Apply is enabled while typing", spin.property("pending") and apply.isEnabled())
        click_sleep_apply(window)
        check("legacy Apply submits the focused number immediately", sent == [42])
        pump(qt_app, 12)
        type_number(window, spin, 23)
        QTest.keyClick(window, Qt.Key.Key_Tab)
        pump(qt_app, 40)
        check("legacy Tab keeps the number local", sent == [42] and app.settings.sleepMinutes == 42
              and spin.property("value") == 23 and apply.isEnabled())
        spin.forceActiveFocus()
        QTest.keyClick(window, Qt.Key.Key_Return)
        check("legacy Enter submits without waiting", sent == [42, 23])
        pump(qt_app, 12)
        type_number(window, spin, 61)
        QTest.keyClick(window, Qt.Key.Key_Return)
        check("legacy sleep rejects values over 60", sent == [42, 23] and not apply.isEnabled())
        app.shutdown()


def test_sleep_input_follows_selected_apex(qt_app):
    with isolated_pad_bus(dict(code="k6", device_type=150, firmware="9.0.8.6"),
                          dict(code="k6", device_type=152, firmware="9.0.4.1")):
        app, engine, window = load_shell(qt_app)
        window.show()
        pump(qt_app, 18)
        window.openSection(ALL_SECTIONS.index("Device"))
        pump(qt_app, 6)
        spin = window.findChild(QObject, "sleepMinutes")
        apply = window.findChild(QObject, "applySleepButton")
        requested = []
        app.settings.writeRequested.connect(lambda req: requested.append((req.change.value, req.target.uid)))
        first, second = (mock.instance("mock:pad" + str(i)) for i in (0, 1))
        type_number(window, spin, 4)
        pump(qt_app, 33)
        check("pausing on a valid sleep prefix sends nothing", not requested)
        QTest.keyClick(window, Qt.Key.Key_2)
        check("Apply is enabled while typing", spin.property("pending") and apply.isEnabled())
        click_sleep_apply(window)
        check("one click immediately submits the complete sleep time", requested == [(42, first.uid)])
        pump(qt_app, 12)
        check("typed sleep time verified once", not apply.isEnabled() and first.ram(1)[5] == 42)
        app.selectDevice(1, False)
        pump(qt_app, 24)
        check("the new pad owns the displayed minutes", spin.property("value") == second.ram(1)[5] == 10)
        precision = window.findChild(QObject, "precisionCombo")
        check("switching between two 12-bit pads keeps the selected resolution",
              precision.property("currentIndex") == app.settings.precision == 4)
        spin.forceActiveFocus()
        for _ in range(3):
            QTest.keyClick(window, Qt.Key.Key_Up)
        pump(qt_app, 40)
        check("Apex keeps repeated steps local until Apply",
              spin.property("value") == 13 and len(requested) == 1)
        click_sleep_apply(window)
        pump(qt_app, 12)
        check("one write uses only the new pad's minutes",
              requested == [(42, first.uid), (13, second.uid)] and second.ram(1)[5] == 13)
        type_number(window, spin, 1000)
        check("an invalid sleep time blocks Apply", not apply.isEnabled())
        QTest.keyClick(window, Qt.Key.Key_Return)
        pump(qt_app, 4)
        check("an invalid sleep time cannot commit its prefix", len(requested) == 2)
        type_number(window, spin, 32)
        QTest.keyClick(window, Qt.Key.Key_Tab)
        app.selectDevice(0, False)
        pump(qt_app, 24)
        check("a pending sleep time cannot follow selection",
              len(requested) == 2 and spin.property("value") == first.ram(1)[5] == 42)
        toggle = window.findChild(QObject, "quickSwitchToggle")
        type_number(window, spin, 53)
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, scene_point(toggle))
        pump(qt_app, 12)
        check("a toggle applies without submitting a focused sleep edit",
              requested[2:] == [(0, first.uid)] and not app.settings.quickSwitch
              and first.ram(1)[5] == 42 and apply.isEnabled())
        click_sleep_apply(window)
        pump(qt_app, 12)
        check("Apply still uses the typed number after a switch read-back",
              requested[3:] == [(53, first.uid)]
              and spin.property("value") == first.ram(1)[5] == 53 and not apply.isEnabled())
        app.shutdown()


def test_native_colour_dialog_belongs_to_the_loaded_profile(qt_app):
    from flydigi.drivers.apex_profiles import Apex6

    with isolated_pad_bus(dict(code="k6", device_type=150, firmware="9.0.8.6")):
        pad = mock.instance("mock:pad0")
        colours = [dict(r=i, g=128, b=55) for i in range(8)]
        pad.configs[0][4] = blocks.encode_lighting({
            "base": dict(mode=3, config=dict(colors=colours, brightness=50, speed=40))})
        pad.configs[1][4] = blocks.encode_lighting({
            "base": dict(mode=1, config=dict(color=colours[-1], brightness=20))})
        app, engine, window = load_shell(qt_app)
        window.resize(540, 432)
        window.show()
        pump(qt_app, 18)
        window.openSection(ALL_SECTIONS.index("Lighting"))
        pump(qt_app, 10)
        row = window.findChild(QObject, "colourRow")
        swatches = [item for item in row.property("contentItem").childItems()
                    if item.objectName().startswith("colourSwatch")]
        check("all eight swatches fit at minimum width",
              len(swatches) == 8 and all(scene_point(item, 1).x() <= window.width() for item in swatches))
        dialog = window.findChild(QObject, "colourDialog")
        QMetaObject.invokeMethod(swatches[0], "click")
        pump(qt_app, 4)
        check("the selected swatch opens a dialog", dialog.property("visible"))
        app.thread.worker.devices_changed.disconnect(app.devices.devicesReceived)
        original = app.devices.entry(0)
        app.devices.devicesReceived([])
        pump(qt_app, 5)
        # Status still names profile 1 when the user switches on the pad.
        # The previous lighting must stay read-only until the full read lands.
        entered, resume = Event(), Event()
        read = Apex6.read

        def delayed(backend, **options):
            entered.set()
            resume.wait(4)
            return read(backend, **options)

        with patch.object(Apex6, "read", delayed):
            try:
                app.devices.devicesReceived([original])
                deadline = time.monotonic() + 3
                while not entered.is_set() and time.monotonic() < deadline:
                    pump(qt_app, 1)
                pad.change_profile(1)
                toggle = window.findChild(QObject, "gripSync")
                check("the old slot cannot accept lighting edits during a current-profile read",
                      entered.is_set() and not toggle.isEnabled() and not dialog.property("visible"))
            finally:
                resume.set()
        pump(qt_app, 30)
        page = window.property("openPage")
        check("the old swatch cannot change the profile loaded on reconnect",
              app.profile.cfgId == 1 and not any(d.property("visible") for d in window.findChildren(QObject, "colourDialog"))
              and page.findChild(QObject, "gripSync").isEnabled() and not app.lighting.dirty
              and app.lighting.colours.colours() == [(7, 128, 55)])
        app.shutdown()


def test_vader5_sleep_input(qt_app):
    from threading import Event
    from flydigi.drivers.settings import GlobalSettings

    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        app, engine, window = load_shell(qt_app)
        vader = app.vader5
        wait_for_vader(qt_app, vader)
        window.show()
        window.openSection(ALL_SECTIONS.index("Device"))
        pump(qt_app, 8)

        def sleep_field():
            # Reconnection replaces the page before Qt deletes its old controls.
            return next(item for item in window.findChildren(QObject, "sleepMinutes") if item.property("visible"))

        field = sleep_field()
        initial = vader.gpa6Config.settings()["sleep_time"]
        requested = []
        vader.gpa6Controller.requested.connect(lambda req: requested.append(req.setting.value)
                                       if req.action == "setting" else None)
        resume = Event()
        execute = GlobalSettings.execute

        def pause(*args, **kwargs):
            resume.wait(3)
            return execute(*args, **kwargs)

        with patch.object(GlobalSettings, "execute", pause):
            try:
                type_number(window, field, 42)
                check("typing minutes sends no prefix to the pad", not requested and not vader.busy)
                click_sleep_apply(window)
                check("the full sleep interval is submitted once and awaits verification",
                      requested == [42] and vader.busy and field.property("value") == 42
                      and not field.isEnabled() and vader.gpa6Config.settings()["sleep_time"] == initial)
            finally:
                resume.set()
            wait_for_vader(qt_app, vader)
        check("the sleep write is verified", field.property("value") == 42)
        for value, key in ((255, Qt.Key.Key_Tab), (42, Qt.Key.Key_Return)):
            type_number(window, field, value)
            QTest.keyClick(window, key)
            if key == Qt.Key.Key_Tab:
                pump(qt_app, 40)
                check("Tab only stages the new sleep time",
                      field.property("value") == value and vader.gpa6Config.settings()["sleep_time"] != value)
                click_sleep_apply(window)
            else:
                check("Enter submits the new sleep time immediately", requested[-1] == value)
            wait_for_vader(qt_app, vader)
            check(f"confirmed {value} minutes after {key.name}",
                  field.property("value") == vader.gpa6Config.settings()["sleep_time"] == value)
        type_number(window, field, 0)
        QTest.keyClick(window, Qt.Key.Key_Escape)
        QTest.keyClick(window, Qt.Key.Key_Tab)
        type_number(window, field, 1000)
        QTest.keyClick(window, Qt.Key.Key_Return)
        pump(qt_app, 4)
        check("Escape and out-of-range minutes leave the last confirmed value intact",
              requested == [42, 255, 42] and field.property("displayText") == "42")
        type_number(window, field, 73)
        QTest.keyClick(window, Qt.Key.Key_Down)
        check("an arrow steps the typed interval without writing the prefix",
              field.property("value") == 72 and requested == [42, 255, 42])
        QTest.keyClick(window, Qt.Key.Key_Down)
        QTest.keyClick(window, Qt.Key.Key_Down)
        click_sleep_apply(window)
        wait_for_vader(qt_app, vader)
        check("repeated arrows submit only the final interval for verification",
              requested[3:] == [70] and vader.gpa6Config.settings()["sleep_time"] == 70)
        type_number(window, field, 1000)
        QTest.keyClick(window, Qt.Key.Key_Down)
        check("an arrow cannot submit the previous value for invalid minutes",
              field.property("invalid") and not vader.busy and requested[-1] == 70)
        type_number(window, field, 78)
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         scene_point(field, 0.85, 0.3))
        click_sleep_apply(window)
        wait_for_vader(qt_app, vader)
        check("the spin indicator also steps the typed minutes once",
              requested[3:] == [70, 79] and vader.gpa6Config.settings()["sleep_time"] == 79)
        app.thread.worker.devices_changed.disconnect(app.devices.devicesReceived)
        original = app.devices.entry(0)
        type_number(window, field, 77)
        app.devices.devicesReceived([])
        app.devices.devicesReceived([original])
        wait_for_vader(qt_app, vader)
        QTest.keyClick(window, Qt.Key.Key_Return)
        pump(qt_app, 4)
        check("an unfinished sleep edit cannot cross a disconnect",
              requested == [42, 255, 42, 70, 79] and vader.gpa6Config.settings()["sleep_time"] == 79)
        field = sleep_field()
        type_number(window, field, 76)
        QTest.keyClick(window, Qt.Key.Key_Tab)
        app.devices.devicesReceived([])
        app.devices.devicesReceived([original])
        wait_for_vader(qt_app, vader)
        pump(qt_app, 4)
        field = sleep_field()
        check("a staged Vader timer cannot cross a disconnect",
              requested == [42, 255, 42, 70, 79] and field.property("value") == 79)
        vader.gpa6.buttons.addAction()
        for accepted in (False, True):
            type_number(window, field, 77)
            if accepted:
                QTest.keyClick(window, Qt.Key.Key_Tab)
            QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                             scene_point(window.findChild(QObject, "reloadButton")))
            pump(qt_app, 8)
            prompt = window.findChild(QObject, "deviceStatus").findChild(QObject, "discardProfileDialog")
            stage = "staged" if accepted else "unfinished"
            check(f"sidebar reload asks about the draft without submitting a {stage} sleep time",
                  prompt.property("visible") and prompt.findChild(QObject, "confirmProfileDiscard").property("enabled")
                  and requested[-1] == 79 and field.property("displayText") == "79" and not vader.busy)
            cancel_prompt(qt_app, window, prompt)
        type_number(window, field, 77)
        with patch("gui.tray.stop_background", return_value=[]):
            window.close()
            pump(qt_app, 8)
        check("the quit dialog cannot submit pending Device settings",
              window.findChild(QObject, "confirmQuitDiscard").property("enabled")
              and requested[-1] == 79 and not vader.busy)
        app.shutdown()


def test_vader5_numeric_actions(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        pad = mock.instance("mock:pad0")
        app, engine, window = load_shell(qt_app)
        vader = app.vader5
        wait_for_vader(qt_app, vader)
        window.show()
        window.openSection(ALL_SECTIONS.index("Buttons"))
        pump(qt_app, 8)

        def click(control):
            QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                             scene_point(control))
            pump(qt_app, 2)

        buttons = vader.gpa6.buttons
        buttons.source = buttons.sourceNames.index("M1")
        buttons.addAction()
        buttons.target = buttons.targetNames.index("Turbo button")
        interval = window.findChild(QObject, "gpa6FieldValue1")
        page = window.property("openPage")
        save = page.findChild(QObject, "saveButton")
        before = pad.ram(5)
        type_number(window, interval, 155)
        click(save)
        check("invalid Turbo input cannot apply the previous interval",
              interval.property("invalid") and not save.isEnabled()
              and not vader.busy and pad.ram(5) == before)
        type_number(window, interval, 150)
        click(save)
        wait_for_vader(qt_app, vader)
        actions = xmul.MappingConfig(pad.ram(5)).activators("m1")
        check("corrected Turbo input reaches the controller on Save",
              actions and actions[0]["target"]["turbo_interval_10ms"] == 15 and not vader.gpa6Controller.dirty)

        window.openSection(ALL_SECTIONS.index("Macros"))
        pump(qt_app, 8)
        field = window.findChild(QObject, "gpa6MacroNewId")
        create = window.findChild(QObject, "gpa6MacroCreate")
        type_number(window, field, 999)
        click(create)
        check("invalid macro ID cannot create a macro at the previous ID", not vader.gpa6.macros.macroNames)
        type_number(window, field, 999)
        with patch("flydigi.drivers.gpa6_live.record", return_value=[]) as record:
            page = window.property("openPage")
            click(page.findChild(QObject, "gpa6RecordMacro"))
            check("invalid macro ID cannot start recording", not record.called and not vader.busy)
        type_number(window, field, 42)
        click(create)
        check("a corrected ID creates the requested macro", vader.gpa6.macros.macroId == 42)
        window.resize(1020, 1800)
        vader.gpa6.macros.name = "Tap"
        pump(qt_app, 3)
        delay = window.findChild(QObject, "gpa6MacroDelay")
        update = window.findChild(QObject, "gpa6MacroCommit")
        type_number(window, delay, 65539)
        click(update)
        check("Update macro keeps the draft after an invalid delay", vader.gpa6.macros.draftDirty)
        type_number(window, delay, 25)
        click(update)
        check("Update macro commits the corrected delay", not vader.gpa6.macros.draftDirty and vader.gpa6.macros.delay == 25)
        app.shutdown()


def macro_row(page, index):
    rows = page.findChild(QObject, "gpa6MacroRows")
    return next(item for item in rows.parentItem().childItems()
                if item.objectName() == f"gpa6MacroEdit_{index}")


def test_gpa6_macro_number_submission(qt_app):
    for spec in (dict(code="k6", device_type=150, firmware="9.0.8.6"), dict(code="f5", dialect="gpa6")):
        with isolated_pad_bus(dict(kind="pad", **spec)):
            app, engine, window = load_shell(qt_app)
            code = spec["code"]
            profile = app.vader5 if code == "f5" else app.profile
            macros = profile.gpa6Controller.profile.macros
            window.resize(1020, 1800)
            window.show()
            pump(qt_app, 18)
            window.openSection(ALL_SECTIONS.index("Macros"))
            pump(qt_app, 8)

            def click(name):
                button = window.findChild(QObject, name) if isinstance(name, str) else name
                QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                                 scene_point(button))
                pump(qt_app, 12)

            click("gpa6MacroCreate")
            delay = window.findChild(QObject, "gpa6MacroDelay")
            name = window.findChild(QObject, "gpa6MacroName")
            text = delay.property("contentItem")
            check(f"{code} numeric and text fields use the same view colours",
                  all(text.property(role) == name.property(role)
                      for role in ("color", "selectionColor", "selectedTextColor")))
            click("gpa6MacroCommit")
            type_number(window, window.findChild(QObject, "gpa6MacroNewId"), 42)
            check(f"{code} choosing a new ID does not edit the existing macro",
                  not window.findChild(QObject, "gpa6MacroCommit").isEnabled())
            page = window.property("openPage")
            click(macro_row(page, 0))
            type_number(window, delay, 80)
            click("gpa6MacroCommit")
            check(f"{code} Update macro submits a typed-only delay",
                  not macros.draftDirty and profile.gpa6Config.mapping.macro(0)["steps"][0]["delay"] == 80)
            # The second step already adds 50 ms. Reject an excessive total,
            # then accept its correction directly from the same field.
            click(macro_row(page, 0))
            type_number(window, delay, 65535)
            click("gpa6MacroCommit")
            check(f"{code} Update macro validates the whole submitted sequence",
                  macros.draftDirty and macros.validation and not macros.canCommit)
            type_number(window, delay, 45)
            click("gpa6MacroCommit")
            check(f"{code} Update macro submits a typed correction to an invalid draft",
                  not macros.draftDirty and profile.gpa6Config.mapping.macro(0)["steps"][0]["delay"] == 45)
            app.shutdown()


def test_gpa6_profile_number_submission(qt_app):
    for spec in (dict(code="k6", device_type=150, firmware="9.0.8.6"), dict(code="f5", dialect="gpa6")):
        with isolated_pad_bus(dict(kind="pad", **spec)):
            pad = mock.instance("mock:pad0")
            app, engine, window = load_shell(qt_app)
            code = spec["code"]
            vader = code == "f5"
            owner = (app.vader5 if vader else app.profile).gpa6Controller
            window.resize(1150, 1700)
            window.show()
            pump(qt_app, 18)
            window.openSection(ALL_SECTIONS.index("Triggers"))
            pump(qt_app, 8)
            triggers = owner.profile.triggers
            triggers.setCoordinate(1, 1, 128)
            triggers.addZone()
            page = window.property("openPage")
            field = page.findChild(QObject, "gpa6ZoneStart")
            force = page.findChild(QObject, "forceWriteCheckBox")
            save = page.findChild(QObject, "saveButton")

            def click(button):
                QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                                 scene_point(button))
                pump(qt_app, 2)

            for forced, value in ((False, 85), (True, 90)):
                pad.history.clear()
                if forced:
                    click(force)
                check(f"{code} Force write {forced} sends nothing on its own",
                      force.property("checked") == forced and not owner.writing and not pad.history)
                for invalid in (150, 1000):  # unreachable zone, then out of range
                    type_number(window, field, invalid)
                    click(save)
                    check(f"{code} Save rejects {invalid} with Force write {forced}",
                          not owner.writing and not app.navigation.validReview
                          and not any(cmd in (0xa4, 0xa7) for cmd, _ in pad.history))
                type_number(window, field, value)
                click(save)
                pump(qt_app, 12)
                zones = xmul.MappingConfig(pad.ram(5)).trigger_zones("left")
                check(f"{code} Save writes the complete value {value} with Force write {forced}",
                      not owner.dirty and zones and zones[0]["start"] == value and not save.isEnabled()
                      and sum(cmd == 0xa7 for cmd, _ in pad.history) == forced)

            status = window.findChild(QObject, "deviceStatus")
            prompt = status.findChild(QObject, "discardProfileDialog")
            accept = status.findChild(QObject, "confirmProfileDiscard")
            type_number(window, field, 93)
            click(status.findChild(QObject, "reloadButton"))
            check(f"{code} sidebar reload resolves the typed edit before checking for drafts",
                  prompt.property("visible") and accept.property("enabled") and owner.dirty)
            cancel_prompt(qt_app, window, prompt)
            check(f"{code} cancelling reload keeps the submitted edit",
                  not prompt.property("visible") and triggers.start == 93)
            type_number(window, field, 90)
            QTest.keyClick(window, Qt.Key.Key_Return)
            check(f"{code} reverting to the applied value clears the draft", not owner.dirty)
            type_number(window, field, 95)
            with patch("gui.tray.stop_background", return_value=[]):
                window.close()
                pump(qt_app, 4)
            check(f"{code} resolves a typed-only edit before the first quit confirmation",
                  window.isVisible() and owner.dirty and triggers.start == 95
                  and window.findChild(QObject, "confirmQuitDiscard").property("enabled"))
            app.shutdown()


def test_apex6_apply_keeps_the_next_typed_value(qt_app):
    from flydigi.drivers.apex_profiles import Apex6

    with isolated_pad_bus(dict(code="k6", device_type=150, firmware="9.0.8.6")):
        app, engine, window = load_shell(qt_app)
        window.show()
        window.openSection(ALL_SECTIONS.index("Buttons"))
        pump(qt_app, 8)
        buttons = app.profile.gpa6Buttons
        buttons.source = buttons.sourceNames.index("M1")
        buttons.addAction()
        buttons.activator = buttons.activatorNames.index("Double press")
        page = window.property("openPage")
        field = page.findChild(QObject, "gpa6DoublePress")
        write = Apex6.write_editor
        resume = Event()

        def delayed(*args, **kwargs):
            resume.wait(5)
            return write(*args, **kwargs)

        with patch.object(Apex6, "write_editor", delayed):
            try:
                app.profile.write(False)
                type_number(window, field, 37)
                check("the next timing edit starts during Apply", app.profile.writing and field.property("pending"))
            finally:
                resume.set()
            pump(qt_app, 12)
        check("Apply leaves the next typed digits alone",
              not app.profile.writing and field.property("contentItem").property("text") == "37")
        QTest.keyClick(window, Qt.Key.Key_5)
        QMetaObject.invokeMethod(page.findChild(QObject, "saveButton"), "click")
        pump(qt_app, 12)
        stored = blocks.mapping_header(mock.instance("mock:pad0").ram(5))
        check("the complete number reaches the controller", stored["double_press_ms"] == 375)
        app.shutdown()


def test_vader5_profile_change_cancels_gestures(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        pad = mock.instance("mock:pad0")
        for slot, source, target in ((0, "m1", "x"), (1, "a", "b")):
            profile = xmul.MappingConfig(pad.ram(5))
            profile.set_activators(source, [dict(type="simple", target=target)])
            pad.configs[slot][5] = bytes(profile.blob)
        app, engine, window = load_shell(qt_app)
        vader = app.vader5
        wait_for_vader(qt_app, vader)
        window.show()
        window.openSection(ALL_SECTIONS.index("Buttons"))
        pump(qt_app, 8)

        def change_profile(slot):
            pad.change_profile(slot)
            app.selection.poll_pad()
            deadline = time.monotonic() + 5
            while vader.slot != slot + 1 and time.monotonic() < deadline:
                pump(qt_app, 1)

        vader.gpa6.buttons.source = vader.gpa6.buttons.sourceNames.index("M1")
        output = window.findChild(QObject, "gpa6FieldChoice0")
        output.forceActiveFocus()
        QTest.keyClick(window, Qt.Key.Key_Space)
        QTest.keyClick(window, Qt.Key.Key_Down)
        check("a different output is highlighted without accepting it",
              output.property("down") and output.property("highlightedIndex") == 3 and not vader.gpa6Controller.dirty)
        change_profile(1)
        QTest.keyClick(window, Qt.Key.Key_Return)
        pump(qt_app, 8)
        check("Enter from the old picker cannot remap a different profile",
              vader.slot == 2 and not output.property("down") and output.property("currentText") == "B"
              and not vader.gpa6Controller.dirty)

        field = window.findChild(QObject, "gpa6DoublePress")
        type_number(window, field, 245)
        change_profile(0)
        check("a profile change cancels pending button timing without editing the next slot",
              not vader.gpa6Controller.dirty and vader.gpa6.buttons.doublePress != 245 and not field.property("pending"))
        window.openSection(ALL_SECTIONS.index("Device"))
        pump(qt_app, 8)
        sleep = window.findChild(QObject, "sleepMinutes")
        writes = []
        vader.gpa6Controller.requested.connect(lambda req: writes.append(req.action) if req.mutates else None)
        type_number(window, sleep, 75)
        change_profile(1)
        pump(qt_app, 4)
        check("a profile change never submits a pending sleep interval against the old slot",
              not writes and vader.slot == 2 and vader.editable and not sleep.property("pending")
              and sleep.property("value") == vader.gpa6Config.settings()["sleep_time"] != 75)
        type_number(window, sleep, 76)
        QTest.keyClick(window, Qt.Key.Key_Tab)
        change_profile(0)
        pump(qt_app, 4)
        check("a replacement profile cancels a stepped or typed sleep time",
              not writes and vader.slot == 1 and vader.editable
              and sleep.property("value") == vader.gpa6Config.settings()["sleep_time"] != 76)

        window.openSection(ALL_SECTIONS.index("Vibration"))
        pump(qt_app, 8)
        slider = window.findChild(QObject, "gpa6FeedbackLevel_gripsSlider")
        QTest.mousePress(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         scene_point(slider, 0.5))
        check("the grip slider is held without moving", slider.property("pressed") and not vader.gpa6Controller.dirty)
        change_profile(2)
        QTest.mouseMove(window, scene_point(slider, 0.35))
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                           scene_point(slider, 0.2))
        check("a drag cannot move the next profile's grip strength",
              vader.slot == 3 and not vader.gpa6Controller.dirty and vader.gpa6.haptics.grips.level == 3)
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         scene_point(slider, 0.35))
        check("the replacement profile accepts a new gesture", vader.gpa6Controller.dirty and vader.gpa6.haptics.grips.level < 3)
        app.shutdown()


def test_vader5_controls_follow_confirmed_values(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        pad = mock.instance("mock:pad0")
        app, engine, window = load_shell(qt_app)
        wait_for_vader(qt_app, app.vader5)
        owner = app.vader5.gpa6Controller
        window.openSection(ALL_SECTIONS.index("Device"))
        pump(qt_app, 8)
        for name, prop, methods in (
                ("mappingSwitchToggle", "checked", ["click"]),
                ("reportRateCombo", "currentIndex", ["decrementCurrentIndex"]),
                ("precisionCombo", "currentIndex", ["decrementCurrentIndex"]),
                ("sleepMinutes", "value", ["decrease", "valueModified"])):
            control = window.findChild(QObject, name)
            before = control.property(prop)
            settings = app.vader5.gpa6Config.settings()
            pad.faults[0xa0] = deque(["packet_error"])
            for attempt in range(2):
                for method in methods:
                    QMetaObject.invokeMethod(control, method)
                if name == "sleepMinutes":
                    check("sleep minutes wait for Apply",
                          not app.vader5.busy and control.property(prop) == before - 1)
                    QMetaObject.invokeMethod(window.findChild(QObject, "applySleepButton"), "click")
                else:
                    check(f"{name} waits for controller read-back",
                          app.vader5.busy and control.property(prop) == before)
                wait_for_vader(qt_app, app.vader5)
                if attempt == 0:
                    check(f"{name} shows the original value after a rejected write",
                          "failed" in owner.message and app.vader5.gpa6Config.settings() == settings
                          and control.property(prop) == before, owner.message)
                else:
                    check(f"{name} still follows a successful write",
                          app.vader5.gpa6Config.settings() != settings and control.property(prop) != before, owner.message)

        window.openSection(ALL_SECTIONS.index("Gyro"))
        pump(qt_app, 8)
        app.vader5.gpa6.gyro.target = 2
        tilt = window.findChild(QObject, "gpa6TiltEnabled")
        QMetaObject.invokeMethod(tilt, "click")
        check("a conflicting tilt switch stays off even when the model value never changes",
              app.vader5.gpa6.tilt.error and not app.vader5.gpa6.tilt.active and not tilt.property("checked"))
        app.shutdown()


def test_vader5_target_controls(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        pad = mock.instance("mock:pad0")
        original = xmul.MappingConfig(pad.ram(5))
        keyboard = dict(type="btn_keyboard", key_id=255, modifier=0)
        turbo = dict(type="turbo_gamepad", button_id="a", turbo_interval_10ms=6554)
        original.set_activators("c", [dict(type="simple", target=t) for t in (keyboard, turbo, "m5", "m6")])
        original.set_activators("m1", [dict(type="pulse_press", target="x")])
        pad.configs[pad.slot][5] = bytes(original.blob)
        app, engine, window = load_shell(qt_app)
        wait_for_vader(qt_app, app.vader5)
        window.show()
        window.openSection(ALL_SECTIONS.index("Buttons"))
        pump(qt_app, 8)
        buttons = app.vader5.gpa6.buttons
        buttons.source = buttons.sourceNames.index("C")
        first = window.findChild(QObject, "gpa6FieldValue0")
        second = window.findChild(QObject, "gpa6FieldValue1")
        picker = window.findChild(QObject, "gpa6FieldChoice0")
        check("old keyboard fields display their stored usage and modifier",
              first.property("value") == 255 and second.property("value") == 0)
        for i, label in ((2, "M5"), (3, "M6")):
            buttons.action = i
            check(f"old {label} output is named in the picker but excluded from new choices",
                  picker.property("displayText") == label and label not in picker.property("model"))
        buttons.action = 1
        check("the stored long Turbo interval remains visible", second.property("value") == 65540)
        second.setProperty("value", 65535)
        QMetaObject.invokeMethod(second, "valueModified")
        check("a rejected interval returns to the stored value",
              buttons.error and second.property("value") == 65540 and not app.vader5.gpa6Controller.dirty)
        second.forceActiveFocus()
        QTest.keyClick(window, Qt.Key.Key_Down)
        check("the next step repairs Turbo without writing to the pad",
              second.property("value") == 65530 and buttons.field(1)["value"] == 65530
              and pad.ram(5) == original.blob)
        buttons.source = buttons.sourceNames.index("M1")
        output = window.findChild(QObject, "gpa6Target")
        output.setProperty("currentIndex", 4)
        output.activated.emit(4)
        check("a rejected On press Turbo target returns the picker to the existing action",
              "after release" in buttons.error and output.property("currentIndex") == 0
              and picker.property("displayText") == "X")
        app.shutdown()


def test_vader5_target_edits(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        app, engine, window = load_shell(qt_app)
        wait_for_vader(qt_app, app.vader5)
        window.show()
        window.openSection(ALL_SECTIONS.index("Buttons"))
        pump(qt_app, 8)
        buttons = app.vader5.gpa6.buttons
        buttons.addAction()
        buttons.target = buttons.targetNames.index("Turbo button")
        buttons.setField(1, 50)
        interval = window.findChild(QObject, "gpa6FieldValue1")
        type_number(window, interval, 150)
        check("typing Turbo does not submit partial digits", buttons.field(1)["value"] == 50)
        QTest.keyClick(window, Qt.Key.Key_Return)
        check("typing 150 ms replaces the full Turbo interval", buttons.field(1)["value"] == 150)
        type_number(window, interval, 155)
        QTest.keyClick(window, Qt.Key.Key_Tab)
        check("the final Turbo interval must be a multiple of ten",
              "multiple" in buttons.error and interval.property("value") == 150)

        macros = app.vader5.gpa6.macros
        macros.create(16)
        macros.name = "Tap"
        for step, position in enumerate((255, 0)):
            macros.step = step
            macros.target = macros.targetNames.index("Left trigger")
            check(f"new trigger step {step} defaults to {position}", macros.fields[0]["value"] == position)
        macros.commit()
        macros.duplicate(10)
        buttons.target = buttons.targetNames.index("Macro")
        picker = window.findChild(QObject, "gpa6FieldChoice0")
        check("duplicate macro names include their IDs", picker.property("model") == ["16 · Tap", "10 · Tap"])
        buttons.setField(0, 1)
        macros.name = "Second"
        macros.commit()
        check("the macro picker retains its selection after a rename",
              buttons.field(0)["value"] == 10 and picker.property("currentText") == "10 · Second")
        triggers = app.vader5.gpa6.triggers
        triggers.addZone()
        triggers.target = triggers.targetNames.index("Macro")
        check("zone outputs share the same macro choices", triggers.field(0)["choices"] == picker.property("model"))
        app.shutdown()


def test_vader5_stepped_trigger(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        pad = mock.instance("mock:pad0")
        original = xmul.MappingConfig(migration.upgrade_to_110(pad.ram(5)))
        original.set_trigger_zones("right", [dict(start=0, stop=90, target="x")])
        original.set_response_curve("trigger", "right", points=[(64, 0), (64, 255)])
        pad.configs[pad.slot][5] = bytes(original.blob)
        app, engine, window = load_shell(qt_app)
        wait_for_vader(qt_app, app.vader5)
        window.show()
        window.openSection(ALL_SECTIONS.index("Triggers"))
        pump(qt_app, 8)
        triggers = app.vader5.gpa6.triggers
        start = window.findChild(QObject, "gpa6ZoneStart")
        triggers.setCoordinate(0, 1, 58)
        triggers.addZone()
        type_number(window, start, 75)
        check("typing a trigger start does not submit an unsafe first digit", triggers.start == 64)
        QTest.keyClick(window, Qt.Key.Key_Tab)
        check("the completed start is accepted", triggers.start == 75)
        type_number(window, start, 58)
        QTest.keyClick(window, Qt.Key.Key_Return)
        check("an unsafe start restores the last accepted value with a warning",
              "held" in triggers.error and start.property("value") == 75)
        page = window.property("openPage")
        save = page.findChild(QObject, "saveButton")
        type_number(window, start, 58)
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         scene_point(save))
        check("a rejected trigger start cannot apply the previous setting",
              "held" in triggers.error and not app.vader5.busy and pad.ram(5) == original.blob)
        type_number(window, start, 250)
        QTest.keyClick(window, Qt.Key.Key_Return)
        check("the maximum start is accepted", triggers.start == 250)
        triggers.side = 1
        curve = triggers.nodes
        repair = window.findChild(QObject, "gpa6RepairZoneRange")
        check("a skipped zone with an unsafe start permits joint repair", repair.isVisible())
        QMetaObject.invokeMethod(repair, "click")
        check("repairing the skipped zone keeps X and the stepped curve",
              (triggers.start, triggers.stop) == (6, 255) and triggers.nodes == curve
              and "→ X" in triggers.zoneNames[0] and not repair.isVisible())
        app.shutdown()


def test_vader5_zone_playback_controls(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        pad = mock.instance("mock:pad0")
        original = xmul.MappingConfig(pad.ram(5))
        original.set_trigger_zones("left", [dict(start=0, stop=255, target="a")])
        original.set_trigger_zones("right", [dict(start=0, stop=5, target="x")])
        original.set_stick_zones("right", [dict(start=64, stop=255, dir="up_left", target="x")],
                                 angle_mode="4way")
        pad.configs[pad.slot][5] = bytes(original.blob)
        app, engine, window = load_shell(qt_app)
        wait_for_vader(qt_app, app.vader5)
        window.openSection(ALL_SECTIONS.index("Triggers"))
        pump(qt_app, 8)
        start = window.findChild(QObject, "gpa6ZoneStart")
        warning = window.findChild(QObject, "gpa6ZoneWarning")
        check("a stored trigger start of zero is shown with a release warning",
              start.property("value") == 0 and warning.isVisible() and "held" in warning.property("text")
              and not app.vader5.gpa6Controller.dirty)
        start.setProperty("value", 6)
        QMetaObject.invokeMethod(start, "valueModified")
        check("repairing the zone restores the measured trigger range",
              app.vader5.gpa6.triggers.start == 6 and not warning.isVisible()
              and start.property("from") == 6 and start.property("to") == 250)
        app.vader5.gpa6.triggers.side = 1
        repair = window.findChild(QObject, "gpa6RepairZoneRange")
        check("both endpoints can be repaired together on a short stored range",
              repair.isVisible() and repair.isEnabled() and "6–255" in repair.property("text"))
        QMetaObject.invokeMethod(repair, "click")
        check("the range repair preserves X and clears the warning",
              not repair.isVisible() and not warning.isVisible() and start.property("value") == 6
              and app.vader5.gpa6.triggers.stop == 255 and "→ X" in app.vader5.gpa6.triggers.zoneNames[0])
        window.openSection(ALL_SECTIONS.index("Sticks"))
        pump(qt_app, 8)
        sticks = app.vader5.gpa6.sticks
        page = window.property("openPage")
        output = page.findChild(QObject, "gpa6ZoneOutput")
        sticks.zoneOutput = 2
        check("suppression without a zone is shown as dormant",
              output.property("currentIndex") == 2 and "add a zone" in output.property("description"))
        sticks.addZone()
        check("with a zone the control explains that the full travel is suppressed",
              "full travel" in output.property("description"))
        angle = page.findChild(QObject, "gpa6ZoneAngle")
        direction = page.findChild(QObject, "gpa6ZoneDirection")
        check("four-way mode offers only cardinal directions", len(direction.property("model")) == 4)
        sticks.direction = 3
        for method in ("incrementCurrentIndex", "decrementCurrentIndex", "incrementCurrentIndex"):
            QMetaObject.invokeMethod(angle, method)
            check("Right stays selected when the direction list changes",
                  direction.property("currentText") == "Right" and sticks.direction == 3)
        sticks.direction = 5
        QMetaObject.invokeMethod(angle, "decrementCurrentIndex")
        check("changing mode cannot silently disable an assigned diagonal",
              sticks.error and angle.property("currentIndex") == 1 and direction.property("currentIndex") == 5)
        sticks.direction = 0
        sticks.angle = 2
        check("the mode selector follows later valid edits without writing to the pad",
              angle.property("currentIndex") == 2 and pad.ram(5) == original.blob)
        sticks.removeZone()
        check("removing the final zone retains the dormant flag",
              output.property("currentIndex") == 2 and "add a zone" in output.property("description"))
        sticks.side = 1
        check("a dormant diagonal remains selected", direction.property("currentIndex") == 4)
        sticks.angle = 1
        check("enabling diagonals preserves the stored selection", direction.property("currentIndex") == 4)
        app.shutdown()


def test_vader5_mouse_error_on_sticks(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        pad = mock.instance("mock:pad0")
        original = xmul.MappingConfig(pad.ram(5))
        original.set_trigger_zones("left", [dict(start=64, stop=180, target="x")])
        original.set_response_curve("trigger", "left", start=(10, 0))
        pad.configs[pad.slot][5] = bytes(original.blob)
        app, engine, window = load_shell(qt_app)
        wait_for_vader(qt_app, app.vader5)
        window.openSection(ALL_SECTIONS.index("Sticks"))
        pump(qt_app, 8)
        page = window.property("openPage")
        QMetaObject.invokeMethod(page.findChild(QObject, "gpa6MouseEnabled"), "click")
        error = app.vader5.gpa6.mouse.error
        check("Sticks reports the refused mouse mapping in its footer",
              error and page.findChild(QObject, "gpa6FooterMessage").property("text") == error)
        window.openSection(ALL_SECTIONS.index("Gyro"))
        pump(qt_app, 8)
        check("Gyro has no stale mouse error", not window.property("openPage").property("editError"))
        app.shutdown()


def test_vader5_refused_vibration_level(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        pad = mock.instance("mock:pad0")
        original = xmul.MappingConfig(pad.ram(5))
        original.set_activators("m1", [{"type": "simple", "target": "m1"}])
        pad.configs[pad.slot][5] = bytes(original.blob)
        app, engine, window = load_shell(qt_app)
        wait_for_vader(qt_app, app.vader5)
        owner = app.vader5.gpa6Controller
        window.show()
        window.openSection(ALL_SECTIONS.index("Vibration"))
        pump(qt_app, 8)
        strength = window.findChild(QObject, "gpa6FeedbackLevel_gripsSlider")
        level = app.vader5.gpa6.haptics.grips.level
        strength.forceActiveFocus()
        QTest.keyClick(window, Qt.Key.Key_Left)
        check("a refused migration returns the vibration thumb to the confirmed level",
              owner.message and not owner.dirty and strength.property("value") == level)
        buttons = app.vader5.gpa6.buttons
        buttons.source = buttons.sourceNames.index("M1")
        buttons.resetButton()
        app.vader5.gpa6.haptics.grips.level = level - 1
        check("the slider still follows the model after a refused move", strength.property("value") == level - 1)
        owner.reload(owner.revision)
        wait_for_vader(qt_app, app.vader5)
        window.openSection(ALL_SECTIONS.index("Triggers"))
        pump(qt_app, 8)
        page = window.property("openPage")
        add = page.findChild(QObject, "gpa6AddZone")
        view = add.parentItem()
        while not view.inherits("QQuickFlickable"):
            view = view.parentItem()
        view.setProperty("contentY", view.property("contentHeight") - view.height())
        QMetaObject.invokeMethod(add, "click")
        pump(qt_app, 4)
        status = page.findChild(QObject, "gpa6FooterMessage")
        check("a migration error stays visible at the bottom of the zone editor",
              status.isVisible() and "mapping refused" in status.property("text")
              and not app.vader5.gpa6.triggers.zoneNames)
        picker = page.findChild(QObject, "gpa6MidpointCount")
        QMetaObject.invokeMethod(picker, "incrementCurrentIndex")
        check("a refused midpoint count matches the graph",
              picker.property("currentIndex") == 0 and len(app.vader5.gpa6.triggers.nodes) == 2 and not owner.dirty)
        owner.reload(owner.revision)
        wait_for_vader(qt_app, app.vader5)
        check("reload retains the accepted midpoint count", picker.property("currentIndex") == 0)
        owner.switch(1, owner.revision)
        wait_for_vader(qt_app, app.vader5)
        check("the next slot shows its own midpoint count",
              app.vader5.slot == 2 and picker.property("currentIndex") == 0)
        app.shutdown()


def send_key_event(window, key, scan, modifiers=Qt.KeyboardModifier.NoModifier, *, release=False, repeat=False):
    """Include the physical key and repeat flag that QTest.keyClick omits."""
    kind = QEvent.Type.KeyRelease if release else QEvent.Type.KeyPress
    QApplication.sendEvent(window, QKeyEvent(kind, key, modifiers, scan, 0, 0, "", repeat))


def test_gpa6_keyboard_capture_repeats(qt_app):
    with isolated_pad_bus(dict(code="k6", device_type=150, firmware="9.0.8.6")):
        app, engine, window = load_shell(qt_app)
        window.show()
        pump(qt_app, 18)
        window.openSection(ALL_SECTIONS.index("Macros"))
        pump(qt_app, 8)
        page = window.property("openPage")
        QMetaObject.invokeMethod(page.findChild(QObject, "gpa6MacroCreate"), "click")
        pump(qt_app, 12)
        editor = app.profile.gpa6Macros
        editor.target = editor.targetNames.index("Keyboard key")
        capture = page.findChild(QObject, "gpa6CaptureKey")
        dialog = page.findChild(QObject, "gpa6MacroDialog")
        send_key = partial(send_key_event, window)

        def repeat_and_release(key, scan):
            send_key(key, scan, release=True, repeat=True)
            send_key(key, scan, repeat=True)
            send_key(key, scan, release=True)

        ctrl = Qt.KeyboardModifier.ControlModifier
        for key, scan, name in ((Qt.Key.Key_Space, 65, "Space"), (Qt.Key.Key_Tab, 23, "Tab")):
            QMetaObject.invokeMethod(capture, "click")
            send_key(Qt.Key.Key_Control, 37)
            send_key(key, scan, ctrl)
            send_key(Qt.Key.Key_Control, 37, ctrl, release=True)
            repeat_and_release(key, scan)
            QTest.keyClick(window, Qt.Key.Key_A)
            check(f"Held {name} cannot rearm capture or move focus after releasing Ctrl",
                  capture.hasActiveFocus() and not capture.property("listening")
                  and editor.stepRows[0]["target"] == f"Keyboard · Left Ctrl + {name}")

        # A physical key can change its Qt identity when Shift is released.
        activations = []
        shortcut = QShortcut(QKeySequence("1"), window)
        shortcut.activated.connect(lambda: activations.append("1"))
        QMetaObject.invokeMethod(capture, "click")
        send_key(Qt.Key.Key_Shift, 50)
        send_key(Qt.Key.Key_Exclam, 10, Qt.KeyboardModifier.ShiftModifier)
        send_key(Qt.Key.Key_Shift, 50, Qt.KeyboardModifier.ShiftModifier, release=True)
        repeat_and_release(Qt.Key.Key_1, 10)
        check("Held 1 cannot trigger a shortcut after releasing Shift",
              not activations and editor.stepRows[0]["target"] == "Keyboard · Left Shift + 1")
        send_key(Qt.Key.Key_1, 10)
        send_key(Qt.Key.Key_1, 10, release=True)
        check("A fresh 1 press triggers its shortcut", activations == ["1"])

        previous = editor.stepRows[0]["target"]
        QMetaObject.invokeMethod(capture, "click")
        send_key(Qt.Key.Key_A, 38)
        send_key(Qt.Key.Key_Space, 65)
        send_key(Qt.Key.Key_A, 38, release=True)
        repeat_and_release(Qt.Key.Key_Space, 65)
        check("Held Space cannot rearm a rejected shortcut",
              not capture.property("listening") and editor.stepRows[0]["target"] == previous)

        send_key(Qt.Key.Key_Space, 65)
        send_key(Qt.Key.Key_Space, 65, release=True)
        check("A fresh Space press can start capture", capture.property("listening"))
        send_key(Qt.Key.Key_Escape, 0)
        repeat_and_release(Qt.Key.Key_Escape, 0)
        pump(qt_app, 12)
        check("Held Escape cancels capture without closing the macro",
              not capture.property("listening") and dialog.property("visible"))
        QTest.keyClick(window, Qt.Key.Key_Escape)
        pump(qt_app, 12)
        check("A fresh Escape press closes the macro", not dialog.property("visible"))
        app.shutdown()


def test_gpa6_picker_selection(qt_app):
    """The visible row and the record edited by the next click must agree."""
    for device in (dict(code="f5", dialect="gpa6"), dict(code="k6", device_type=150, firmware="9.0.8.6")):
        with isolated_pad_bus(device):
            pad = mock.instance("mock:pad0")
            app, engine, window = load_shell(qt_app)
            window.show()
            vader = device["code"] == "f5"
            owner = (app.vader5 if vader else app.profile).gpa6Controller

            def invoke(name, method="click", count=1):
                obj = page.findChild(QObject, name)
                for _ in range(count):
                    QMetaObject.invokeMethod(obj, method)
                pump(qt_app, 2)

            def selection(name, index, label):
                obj = page.findChild(QObject, name)
                shown = obj.property("currentIndex"), obj.property("currentText")
                check(f"{device['code']} {section} {name} shows {label}", shown == (index, label), str(shown))

            def wait_for_profile():
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if owner.loaded and not owner.busy:
                        return
                    pump(qt_app, 1)
                raise AssertionError("GPA6 profile operation timed out")

            for section in ("Macros", "Sticks", "Triggers", "Buttons"):
                wait_for_profile()
                window.openSection(ALL_SECTIONS.index(section))
                pump(qt_app, 5)
                page = window.property("openPage")
                model = getattr(owner.profile, section.lower())
                prefix = {"Buttons": "gpa6", "Macros": "gpa6Macro"}.get(section, "gpa6Zone")
                invoke(prefix + "Layer", "incrementCurrentIndex", 3)
                invoke(prefix + "CreateLayer")
                selection(prefix + "Layer", 3, "Shift 3")
                if section == "Macros":
                    for key in (Qt.Key.Key_A, Qt.Key.Key_B):
                        invoke("gpa6MacroCreate")
                        pump(qt_app, 10)
                        page.findChild(QObject, "gpa6MacroName").forceActiveFocus()
                        QTest.keyClick(window, key)
                        invoke("gpa6MacroCommit")
                        pump(qt_app, 10)
                    row = macro_row(page, 1)
                    check("The second row shows the new macro", row.property("entry")["name"] == "b")
                    QMetaObject.invokeMethod(row.findChild(QObject, "gpa6MacroDelete_1"), "click")
                    invoke("gpa6MacroConfirmDelete", "trigger")
                    check("Delete removes only the visible macro", model.macroNames == ["0 · a"])
                    QMetaObject.invokeMethod(macro_row(page, 0), "click")
                    invoke("gpa6MacroAddStep")
                    steps = page.findChild(QObject, "gpa6MacroStep")
                    check("The newly added step is selected", steps.property("currentIndex") == model.step == 2)
                    invoke("gpa6MacroDiscard")
                elif section == "Buttons":
                    model.source = model.sourceNames.index("M1")
                    invoke("gpa6AddAction", count=2)
                    invoke("gpa6Target", "incrementCurrentIndex")

                    send_key = partial(send_key_event, window)

                    # XKB remaps physical Left Alt to Ctrl. Qt's modifier flag
                    # on A must not add another modifier to the captured chord.
                    ctrl = Qt.KeyboardModifier.ControlModifier
                    invoke("gpa6CaptureKey")
                    send_key(Qt.Key.Key_Control, 64)
                    send_key(Qt.Key.Key_A, 38, ctrl)
                    send_key(Qt.Key.Key_A, 38, ctrl, release=True)
                    send_key(Qt.Key.Key_Control, 64, ctrl, release=True)
                    selection("gpa6Action", 1, "2. While held → Keyboard · Left Alt + A")

                    # Ctrl held before starting is outside the capture.
                    send_key(Qt.Key.Key_Control, 37)
                    invoke("gpa6CaptureKey")
                    send_key(Qt.Key.Key_A, 38, ctrl)
                    send_key(Qt.Key.Key_Control, 37, ctrl, release=True)
                    check("Releasing a pre-held key does not finish capture",
                          page.findChild(QObject, "gpa6CaptureKey").property("listening"))
                    send_key(Qt.Key.Key_A, 38, release=True)
                    selection("gpa6Action", 1, "2. While held → Keyboard · A")

                    invoke("gpa6CaptureKey")
                    QTest.keyClick(window, Qt.Key.Key_A, Qt.KeyboardModifier.ShiftModifier)
                    selection("gpa6Action", 1, "2. While held → Keyboard · Left Shift + A")
                    owner.write(lighting=False, save=False, revision=owner.revision)
                    wait_for_profile()
                    stored = xmul.MappingConfig(pad.ram(5))
                    actions = stored.activators("m1", layer=3)
                    check("Apply writes both actions only on Shift 3 in the selected slot",
                          pad.slot == 0 and not stored.activators("m1") and actions
                          and [a["target"]["type"] for a in actions] == ["btn_gamepad", "btn_keyboard"]
                          and actions[1]["target"] == dict(type="btn_keyboard", key_id=4, modifier=2))
                    break
                else:
                    invoke("gpa6AddZone", count=2)
                    model.start = 77
                    selection("gpa6Zone", 1, model.zoneNames[1])
                    invoke("gpa6RemoveZone")
                    check("Remove leaves the first zone untouched", len(model.zoneNames) == 1 and model.start == 64)
                owner.reload(owner.revision)
            app.shutdown()


def test_vader5_library_buttons(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        pad = mock.instance("mock:pad0")
        app, engine, window = load_shell(qt_app)
        editor = app.vader5
        owner = editor.gpa6Controller
        wait_for_vader(qt_app, editor)
        editor.gpa6.buttons.addAction()
        owner.write(lighting=False, save=False, revision=owner.revision)
        wait_for_vader(qt_app, editor)
        source = pad.ram(5)

        def click(control):
            page = window.property("openPage")
            QMetaObject.invokeMethod(page.findChild(QObject, control), "click")
            wait_for_library(qt_app, app.library)

        click("openProfileLibrary")
        click("libraryBackup")
        check("Back up active slot creates an entry", len(app.library.entries) == 1)
        pad.change_profile(1)
        pad.global_data[5] = 23
        owner.reload(owner.revision)
        wait_for_vader(qt_app, editor)
        settings, mapping = pad.ram(1), pad.ram(5)
        pad.history.clear()
        click("libraryRestore")
        page = window.property("openPage")
        prompt = page.findChild(QObject, "libraryRestorePrompt")
        confirm = page.findChild(QObject, "libraryConfirmRestore")
        check("Restore selected profile opens the shared preview",
              prompt.property("visible") and "Profile 2" in prompt.property("subtitle")
              and pad.uid in prompt.property("subtitle") and confirm.property("enabled"))
        first = prompt.property("review")
        QMetaObject.invokeMethod(prompt, "close")
        pump(qt_app, 12)
        app.navigation.proceed(first)
        check("Cancelling the preview does not write", not app.navigation.validReview and pad.ram(5) == mapping
              and not any(c in (0x53, 0xa0, 0xa2, 0xa4, 0xa7) for c, _ in pad.history))
        click("libraryRestore")
        check("A new approval is needed after closing the preview",
              prompt.property("review") != first and confirm.property("enabled")
              and not any(c in (0x53, 0xa0, 0xa2, 0xa4, 0xa7) for c, _ in pad.history))
        QMetaObject.invokeMethod(confirm, "trigger")
        wait_for_library(qt_app, app.library)
        check("Confirm restores only the profile onto the active destination",
              not owner.restoreInfo and pad.slot == 1 and pad.ram(1) == settings
              and pad.ram(5) == source != mapping, owner.message)
        app.shutdown()


def test_apex6_library_playback_preview(qt_app):
    from flydigi.storage import apex6 as apex_library
    from flydigi.drivers import apex_profiles
    with isolated_pad_bus({"kind": "pad", "code": "k6", "device_type": 150, "firmware": "9.0.8.6"}):
        pad = mock.instance("mock:pad0")
        package = apex_profiles.read_config(pad)
        package.mapping.set_trigger_zones("left", [dict(start=0, stop=255, target="x")])
        package.mapping.set_activators("m1", [dict(type="toggle", target=key) for key in ("a", "b")])
        apex_library.Library().add(package)
        app, engine, window = load_shell(qt_app)
        window.show()
        window.openSection(ALL_SECTIONS.index("Controller"))
        pump(qt_app, 12)
        page = window.property("openPage")
        for name in ("openProfileLibrary", "libraryRestore"):
            QMetaObject.invokeMethod(page.findChild(QObject, name), "click")
            pump(qt_app, 12)
        prompt = page.findChild(QObject, "libraryRestorePrompt")
        text = prompt.property("subtitle")
        check("the Pro library shows both held-output warnings before any write",
              prompt.property("visible") and "held after release" in text and "leave an output held" in text
              and not any(c in (0x53, 0xa4, 0xa7) for c, _ in pad.history), text)
        app.shutdown()


def test_apex6_uncertain_save_disables_both_editors(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "k6", "device_type": 150}):
        pad = mock.instance("mock:pad0")
        pad.versions = (25, 110, 10)
        app, engine, window = load_shell(qt_app)
        pump(qt_app, 22)
        app.profile.gpa6Buttons.addAction()
        app.lighting.effect = 2
        pad.faults[0xa7] = deque(["drop"])
        page = window.property("openPage")
        save = page.findChild(QObject, "saveButton")
        force = page.findChild(QObject, "forceWriteCheckBox")
        QMetaObject.invokeMethod(force, "click")
        QMetaObject.invokeMethod(save, "click")
        pump(qt_app, 20)
        check("a lost Apex Save retains drafts and disables the profile footer",
              app.profile.reloadRequired and app.profile.dirty and app.lighting.dirty
              and not save.isEnabled() and not force.isEnabled())
        for section, control in (("Buttons", "gpa6AddAction"), ("Macros", "gpa6MacroCreate"),
                                 ("Lighting", "effectCombo")):
            window.openSection(ALL_SECTIONS.index(section))
            pump(qt_app, 8)
            check(f"Apex {section} waits for a verified profile", not window.findChild(QObject, control).isEnabled())
        check("the lighting footer requires a reload before another Save",
              not window.findChild(QObject, "lightingSaveButton").isEnabled()
              and "Reload" in window.findChild(QObject, "lightingHint").property("text"))
        QMetaObject.invokeMethod(window.findChild(QObject, "reloadButton"), "click")
        pump(qt_app, 6)
        discard = next(d for d in window.findChildren(QObject, "discardProfileDialog") if d.property("visible"))
        QMetaObject.invokeMethod(discard.findChild(QObject, "confirmProfileDiscard"), "trigger")
        pump(qt_app, 20)
        check("Apex reload re-enables editing without repeating Save",
              not app.profile.reloadRequired and app.profile.canApply and app.lighting.canWrite
              and window.findChild(QObject, "effectCombo").isEnabled()
              and sum(cmd == 0xa7 for cmd, _ in pad.history) == 1)
        app.shutdown()


def test_offline_controller_keeps_its_model_specific_page(qt_app):
    for code in ("k5", "k6", dict(kind="pad", code="f5", dialect="gpa6")):
        with isolated_pad_bus(code, dict(kind="dock", type=0)):
            app, engine, window = load_shell(qt_app)
            try:
                window.show()
                window.requestActivate()
                pump(qt_app, 25)
                window.openSection(ALL_SECTIONS.index("Triggers"))
                pump(qt_app, 12)
                page = window.property("openPage")
                owner = app.navigation.currentGpa6
                routes = window.property("drawerSections").toVariant()
                mock.entry_for("mock:pad0")["present"] = False
                app.devices.refresh()
                pump(qt_app, 20)
                check(f"{code} keeps Triggers visible and read-only when only the dock remains",
                      app.devices.currentIndex == -1 and window.property("openPage") == page
                      and window.property("openPageTitle") == "Triggers" and app.dock.present
                      and routes == window.property("drawerSections").toVariant()
                      and not app.devices.selected_target() and not app.devices.capabilities
                      and (not page.findChild(QObject, "leftTrigger").isEnabled() if code == "k5"
                           else owner is not None and owner is app.navigation.currentGpa6 and not owner.editable))
                mock.entry_for("mock:pad0")["present"] = True
                QMetaObject.invokeMethod(window.findChild(QObject, "reloadButton"), "click")
                pump(qt_app, 25)
                check(f"{code} reconnects without leaving Triggers",
                      app.devices.currentIndex == 0 and window.property("openPage") == page
                      and (page.findChild(QObject, "leftTrigger").isEnabled() if code == "k5" else owner.editable))
            finally:
                app.shutdown()


def test_controller_switch_blocks_old_editors(qt_app):
    for code, section, control in (("k6", "Buttons", "gpa6AddAction"), ("k5", "Controller", "profileName")):
        with isolated_pad_bus(code, code):
            app, engine, window = load_shell(qt_app)

            def wait_for_profile():
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if app.padReady and app.profile.loaded and app.lighting.loaded:
                        return
                    pump(qt_app, 1)
                raise AssertionError(f"Timed out reading {code} profile and lighting")

            wait_for_profile()
            window.openSection(ALL_SECTIONS.index(section))
            pump(qt_app, 6)
            editor = window.findChild(QObject, control)
            second = app.devices.entry(1)
            # Deliver the unplug and picker change before processing either
            # worker acknowledgement. Both states have padReady=false.
            app.devices.devicesReceived([second])
            check(f"{code} an offline controller keeps its profile read-only",
                  not app.padReady and not app.switchingPad and app.profile.loaded and not editor.isEnabled())
            app.selectDevice(0, False)
            check(f"{code} switching immediately disables the previous controller's editor",
                  app.switchingPad and app.profile.loaded and not editor.isEnabled())
            if code == "k6":
                QMetaObject.invokeMethod(editor, "click")
                check("a late button click cannot edit the previous controller", not app.profile.dirty)
            for name, item in (("Macros", "gpa6MacroCreate" if code == "k6" else "buildAction"),
                               ("Lighting", "effectCombo")):
                window.openSection(ALL_SECTIONS.index(name))
                check(f"{code} opening {name} during a switch keeps edits disabled",
                      not window.findChild(QObject, item).property("enabled"))
            wait_for_profile()
            check(f"{code} the replacement editor accepts edits after the switch",
                  app.padReady and app.profile.loaded and not app.switchingPad
                  and app.devices.pad == "uid:" + second["uid"]
                  and window.findChild(QObject, "effectCombo").isEnabled())
            app.shutdown()


def test_apex6_controller_selection_guards_drafts(qt_app):
    for device_type in (149, 150):
        apex = {"kind": "pad", "code": "k6", "device_type": device_type}
        with isolated_pad_bus(apex, {"kind": "pad", "code": "f5", "dialect": "gpa6"}):
            app, engine, window = load_shell(qt_app)
            pump(qt_app, 22)
            dialog = window.findChild(QObject, "switchPadDialog")
            accept = window.findChild(QObject, "confirmSwitchPad")
            macros = app.profile.gpa6Macros
            macros.recorded(0, 7, [dict(delay=0, event=1, key="x"), dict(delay=50, event=0, key="x")])
            macros.name = "Draft"
            app.selectDevice(1, True)
            pump(qt_app, 5)
            app.editing.active_changed(app.profile.cfgId)
            check(f"{device_type} macro-only edits are protected across a status poll",
                  dialog.property("visible") and accept.property("enabled") and macros.draftDirty)
            old_revision = app.draftRevision
            macros.name = "Updated draft"
            app.confirmPad(dialog.property("selector"), True, old_revision)
            check(f"{device_type} a stale confirmation cannot clear a newer draft",
                  not accept.property("enabled") and app.devices.currentIndex == 0 and macros.draftDirty)
            QMetaObject.invokeMethod(dialog, "close")
            pump(qt_app, 5)
            macros.discard()
            app.lighting.effect = 2
            app.selectDevice(1, True)
            pump(qt_app, 5)
            check(f"{device_type} lighting alone also requires confirmation",
                  not app.profile.dirty and app.lighting.dirty and dialog.property("visible"))
            QMetaObject.invokeMethod(accept, "trigger")
            wait_for_vader(qt_app, app.vader5)
            check(f"{device_type} confirmed selection opens the new controller",
                  app.vader5.gpa6Controller.loaded and app.devices.currentIndex == 1 and not app.lighting.dirty)
            app.shutdown()


def test_vader5_controller_selection_guards_drafts(qt_app):
    vader = {"kind": "pad", "code": "f5", "dialect": "gpa6"}
    with isolated_pad_bus(vader, vader, "k5", {"kind": "dock", "type": 0}):
        app, engine, window = load_shell(qt_app)
        wait_for_vader(qt_app, app.vader5)
        owner = app.vader5.gpa6Controller
        # This test supplies discovery replies in a specific order. A timer
        # scan of the original bus would reconnect the missing pad mid-click.
        app.thread.worker.devices_changed.disconnect(app.devices.devicesReceived)
        entries = [app.devices.entry(i) for i in range(app.devices.count)]
        original, other, apex, dock = entries
        first = "uid:" + original["uid"]
        second = "uid:" + other["uid"]
        dialog = window.findChild(QObject, "switchPadDialog")
        accept = window.findChild(QObject, "confirmSwitchPad")

        def invoke(item, method="click"):
            QMetaObject.invokeMethod(item, method)
            pump(qt_app, 6)

        def click_card(entry, button=None):
            # The outgoing page is kept briefly for its transition.
            cards = window.findChildren(QObject, "deviceCards")[-1]
            row = next(c for c in cards.childItems() if c.property("uid") == entry["uid"])
            invoke(row.findChild(QObject, button) if button else row)

        app.vader5.gpa6.lights.effect = 1
        invoke(window.findChild(QObject, "devicePicker"))
        choice = window.findChild(QObject, "deviceChoice1")
        invoke(choice)
        check("the sidebar waits for confirmation even for a lighting-only edit",
              dialog.property("visible") and dialog.property("selector") == second
              and not choice.property("checked") and app.devices.pad == first)
        invoke(dialog, "close")
        check("cancelling keeps the first controller and its lighting",
              app.devices.pad == first and owner.lightingDirty)

        window.openSection(ALL_SECTIONS.index("Devices"))
        pump(qt_app, 8)
        click_card(dock)
        check("choosing a dock keeps the controller draft without a prompt",
              app.devices.currentIsDock and not dialog.property("visible") and owner.dirty)
        window.openSection(ALL_SECTIONS.index("Devices"))
        pump(qt_app, 8)
        click_card(apex, "selectDevice")
        check("Select from a dock still protects the controller draft",
              dialog.property("visible") and app.devices.currentIsDock)
        app.devices.devicesReceived([original, other, dock])
        invoke(accept, "trigger")
        check("a missing destination cannot discard edits or switch to its old row",
              app.devices.pad == first and owner.lightingDirty and app.device.error)
        app.devices.devicesReceived(entries)
        click_card(original)
        check("returning to the same controller keeps its edits",
              not dialog.property("visible") and app.devices.pad == first and owner.lightingDirty)

        app.vader5.gpa6.macros.create(7)
        app.vader5.gpa6.macros.name = "Draft"
        window.openSection(ALL_SECTIONS.index("Devices"))
        pump(qt_app, 8)
        app.devices.devicesReceived([other, apex, dock])
        pump(qt_app, 2)
        click_card(apex)
        check("a controller card protects drafts even when the edited pad is offline",
              dialog.property("visible") and not app.vader5.available and app.vader5.gpa6.macros.draftDirty,
              f"dialog={dialog.property('visible')} connected={app.vader5.available} draft={app.vader5.gpa6.macros.draftDirty}")
        app.devices.devicesReceived(entries)
        check("reconnection invalidates a controller confirmation without losing edits",
              not accept.property("enabled") and app.vader5.gpa6.macros.name == "Draft")
        invoke(dialog, "close")
        click_card(apex)
        app.vader5.gpa6.macros.name = "New draft"
        check("a stale controller confirmation cannot clear a newer macro draft",
              not accept.property("enabled") and app.vader5.gpa6.macros.draftDirty)
        invoke(dialog, "close")
        click_card(other, "configureDevice")
        check("Configure waits before navigating to the other controller",
              dialog.property("visible") and app.devices.pad == first
              and window.property("openPageTitle") == "Devices" and app.vader5.gpa6.macros.name == "New draft")
        app.devices.devicesReceived([original, apex, other, dock])
        invoke(accept, "trigger")
        wait_for_vader(qt_app, app.vader5)
        check("confirmation follows the selected UUID across a bus reorder and opens Configure",
              app.devices.pad == second and owner.loaded and not owner.dirty
              and window.property("openPageTitle") == "Controller")
        app.shutdown()


def test_vader5_node_change_checks_the_active_slot_without_an_offline_scan(qt_app):
    vader = {"kind": "pad", "code": "f5", "dialect": "gpa6"}
    with isolated_pad_bus(vader, dict(vader, present=False)):
        pads = [mock.instance(f"mock:pad{i}") for i in range(2)]
        pads[1].uid = pads[0].uid
        app, engine, window = load_shell(qt_app)
        editor = app.vader5
        owner = editor.gpa6Controller
        wait_for_vader(qt_app, editor)
        check("the original Vader node is on profile 1", editor.slot == 1)

        def reconnect(node, slot):
            pad = pads[node]
            pad.change_profile(slot)
            pad.history.clear()
            with open(os.environ[mock.ENV], "w") as bus:
                json.dump({"hide_real": True, "devices": [
                    dict(vader, present=i == node) for i in range(2)]}, bus)
            app.devices.refresh()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                pump(qt_app, 1)
                if not editor.busy and any(cmd == 0xa3 for cmd, _ in pad.history):
                    break
            check(f"Vader node {node} profile {slot + 1} is verified with reads alone",
                  any(cmd == 0xa3 for cmd, _ in pad.history)
                  and all(cmd in (1, 4, 7, 0xa1, 0xa3) for cmd, _ in pad.history))

        reconnect(1, 3)
        check("a changed path with the same UUID refreshes a clean editor",
              editor.slot == 4 and editor.editable)
        editor.gpa6.lights.effect = 1
        reconnect(0, 3)
        check("an unchanged Vader profile keeps its draft editable on another node",
              editor.slot == 4 and owner.lightingDirty and editor.gpa6.lights.effect == 1 and editor.editable)
        reconnect(1, 1)
        check("a different active slot keeps the draft locked for verification",
              editor.slot == 0 and owner.lightingDirty and editor.gpa6.lights.effect == 1
              and not editor.editable and owner.verifyRequired and owner.canReload
              and "Check controller" in window.findChild(QObject, "batteryLabel").property("text"))
        reconnect(0, 3)
        check("returning on the same UUID unlocks a matching profile",
              editor.editable and editor.slot == 4 and owner.lightingDirty and editor.gpa6.lights.effect == 1)
        app.shutdown()


def test_vader5_same_receiver_refresh(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}, "k6"):
        pad, other = (mock.instance(f"mock:pad{i}") for i in range(2))
        app, engine, window = load_shell(qt_app)
        editor = app.vader5
        owner = editor.gpa6Controller
        wait_for_vader(qt_app, editor)

        def finish():
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                pump(qt_app, 1)
                if not (app.selection.scan_pending or editor.busy or editor.gpa6.session.probe or app.selection.pending_selections):
                    return
            raise AssertionError("Timed out checking the Vader receiver")

        check("a connected Vader leaves the fast search interval",
              app.selection.info_timer.interval() == polling.INFO_INTERVAL_MS)
        window.hide()
        pad.change_profile(1)
        window.show()
        finish()
        check("resume verifies the active slot even on the same node",
              editor.slot == 2 and editor.editable
              and window.findChild(QObject, "batteryLabel").property("text").endswith("Profile 2"))
        pad.change_profile(2)
        app.devices.refresh()
        finish()
        check("an explicit rescan updates a clean Vader editor", editor.slot == 3)
        pad.change_profile(3)
        app.selectDevice(0, True)
        finish()
        check("Configure verifies an already-selected Vader", editor.slot == 4)

        pad.history.clear()
        other.history.clear()
        revision = owner.revision
        app.selection.poll_pad()
        check("background slot checks leave the editor available", editor.editable)
        finish()
        check("the connected poll reads only status on the selected handle",
              [cmd for cmd, _ in pad.history] == [0xa1] and not other.history
              and owner.revision == revision)
        pad.change_profile(0)
        app.selection.poll_pad()
        finish()
        check("a slot change on an idle receiver refreshes the active profile", editor.slot == 1)

        editor.gpa6.buttons.addAction()
        page = window.property("openPage")
        save = page.findChild(QObject, "saveButton")
        review = app.navigation.requestGpa6Write(owner, False, False)
        revision = owner.revision
        app.devices.refresh()
        finish()
        check("unchanged scans preserve the draft and its write review",
              owner.dirty and editor.editable and owner.revision == revision and save.isEnabled()
              and review and app.navigation.validReview == review)
        pad.change_profile(1)
        app.selection.poll_pad()
        finish()
        check("drift revokes the stale review while retaining the edit",
              owner.dirty and owner.reloadRequired and not editor.slot and not save.isEnabled()
              and not app.navigation.validReview)
        pad.change_profile(0)
        app.devices.refresh()
        finish()
        app.navigation.proceed(review)
        check("returning to the original profile unlocks the draft without reviving the old review",
              editor.editable and owner.dirty and editor.slot == 1 and save.isEnabled() and not owner.writing)
        pad.change_profile(1)
        app.selection.poll_pad()
        finish()
        check("a changed profile still offers a deliberate discard",
              window.findChild(QObject, "gpa6DiscardAndReload").isVisible())
        owner.reload(owner.revision)
        finish()
        pad.change_profile(2)
        app.selectDevice(0, True)
        # Edit before processing the queued same-node read. Its reply must
        # consider the edit now, even though the draft was clean at dispatch.
        editor.gpa6.buttons.addAction()
        finish()
        check("a verification reply never overwrites a newer edit",
              owner.dirty and owner.reloadRequired and editor.gpa6.buttons.actionNames)
        check("all background checks are read only",
              all(cmd in (1, 4, 7, 0xa1, 0xa3) for cmd, _ in pad.history))
        app.shutdown()


def test_vader5_same_slot_backups(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        pad = mock.instance("mock:pad0")
        app, engine, window = load_shell(qt_app)
        editor = app.vader5
        owner = editor.gpa6Controller
        wait_for_vader(qt_app, editor)

        def remap(target):
            mapping = xmul.MappingConfig(pad.ram(5))
            mapping.set_activators("m1", [dict(type="simple", target=target)])
            pad.configs[pad.slot][5] = bytes(mapping.blob)

        output = os.path.join(os.environ["XDG_DATA_HOME"], "profile.json")
        remap("x")
        owner.chooseFile(owner.revision, QUrl.fromLocalFile(output), False)
        wait_for_vader(qt_app, editor)
        check("a new backup also refreshes changed RAM in the same slot",
              os.path.exists(output) and editor.editable and not owner.dirty
              and editor.gpa6Config.mapping.blob == pad.ram(5) and "Backed up" in owner.message)
        editor.gpa6.buttons.addAction()
        draft = bytes(editor.gpa6Config.mapping.blob)
        remap("y")
        editor.gpa6.library.backup(app.devices.pad, editor.slot - 1, "Changed on controller")
        wait_for_vader(qt_app, editor)
        check("a library backup keeps local edits behind a conflict on same-slot drift",
              owner.reloadRequired and owner.dirty and editor.gpa6Config.mapping.blob == draft
              and "backed up" in owner.message and "kept" in owner.message)
        app.shutdown()


def test_vader5_unplug_on_device(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        app, engine, window = load_shell(qt_app)
        wait_for_vader(qt_app, app.vader5)
        window.openSection(ALL_SECTIONS.index("Device"))
        pump(qt_app, 3)
        original = app.devices.entry(0)
        requests = []
        app.requestSettings.connect(lambda: requests.append(True))
        app.devices.devicesReceived([])
        pump(qt_app, 3)
        check("Vader unplug never requests legacy settings without a handle",
              not requests and not app.device.error)
        app.device.failed("Old handle failed")
        app.devices.devicesReceived([original])
        wait_for_vader(qt_app, app.vader5)
        check("a reconnected Vader drops only the previous connection error",
              app.vader5.editable and not app.device.error)
        app.devices.devicesReceived([])
        app.device.error = "Unrelated setup error"
        app.devices.devicesReceived([original])
        wait_for_vader(qt_app, app.vader5)
        check("a new connection keeps unrelated errors visible", app.device.error == "Unrelated setup error")
        app.shutdown()


def test_vader5_gpa6_pages(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}):
        pad = mock.instance("mock:pad0")
        pad.change_profile(2)
        app, engine, window = load_shell(qt_app)
        pump(qt_app, rounds=20)
        check("Vader startup reads the current slot and leaves Apex idle",
              app.vader5.slot == 3 and not app.profile.loaded and not app.dsmode.polling, app.vader5.gpa6Controller.message)
        page = window.property("openPage")
        check("Vader Controller offers full backup, restore and the shared profile library",
              all(page.findChild(QObject, name).isEnabled()
                  for name in ("gpa6Read", "gpa6Backup", "gpa6Restore", "openProfileLibrary")))
        for name in VADER_SECTIONS[2:-1]:
            window.pressDrawerAction(VADER_SECTIONS.index(name))
            pump(qt_app, rounds=6)
            check(f"Vader {name} opens in the sidebar",
                  window.property("openPageTitle") == name and window.property("openPageCount") == 1
                  and (window.property("pageController") is app.vader5.gpa6Controller))
            page = window.property("openPage")
            if name == "Macros":
                check("Vader offers live recording", page.findChild(QObject, "gpa6RecordMacro").isEnabled())
                QMetaObject.invokeMethod(window.findChild(QObject, "gpa6MacroCreate"), "click")
                QMetaObject.invokeMethod(window.findChild(QObject, "gpa6MacroCommit"), "click")
                check("the Vader macro editor has its own edits", app.vader5.gpa6.macros.macroId == 0
                      and app.vader5.gpa6Controller.profileDirty and not app.profile.loaded)
            if name == "Vibration":
                # Keep the test running until the UI stops it. No actual
                # evdev lookup or vibration output on the test machine.
                with patch("flydigi.drivers.feedback.test_vibration",
                           side_effect=lambda *_, stop, **kw: stop.wait(3)):
                    test = page.findChild(QObject, "gpa6VibrationTest")
                    QMetaObject.invokeMethod(test, "click")
                    check("Vader live test keeps Stop available", test.isEnabled()
                          and app.vader5.gpa6Controller.live.running == "vibration")
                    window.pressDrawerAction(VADER_SECTIONS.index("Triggers"))
                    pump(qt_app, rounds=10)
                    check("leaving Vibration stops the test", not app.vader5.busy)
        lighting = window.property("openPage")
        check("profile changes leave Save lighting disabled",
              not lighting.findChild(QObject, "lightingSaveButton").isEnabled())
        QMetaObject.invokeMethod(window.findChild(QObject, "reloadButton"), "click")
        pump(qt_app, rounds=6)
        discard = window.findChild(QObject, "deviceStatus").findChild(QObject, "discardProfileDialog")
        check("sidebar reload waits for discard approval", discard.property("visible") and app.vader5.gpa6Controller.dirty)
        QMetaObject.invokeMethod(discard, "close")
        check("opening Vader editors and staging changes is read-only",
              all(command in (1, 4, 7, 0xa1, 0xa3) for command, _ in pad.history))
        app.vader5.gpa6.lights.effect = 1
        QMetaObject.invokeMethod(lighting.findChild(QObject, "lightingSaveButton"), "click")
        pump(qt_app, rounds=12)
        check("Save lighting keeps the profile staged",
              app.vader5.gpa6.lights.effect == 1 and not app.vader5.gpa6Controller.lightingDirty
              and app.vader5.gpa6Controller.profileDirty, app.vader5.gpa6Controller.message)
        window.pressDrawerAction(VADER_SECTIONS.index("Device"))
        pump(qt_app, rounds=8)
        QMetaObject.invokeMethod(window.findChild(QObject, "mappingSwitchToggle"), "click")
        pump(qt_app, rounds=12)
        check("Device setting takes effect immediately and preserves the profile edit",
              pad.ram(1)[42] == 1 and app.vader5.gpa6Config.settings()["local_mapping"] and app.vader5.gpa6Controller.profileDirty,
              app.vader5.gpa6Controller.message)
        window.pressDrawerAction(VADER_SECTIONS.index("Controller"))
        pump(qt_app, rounds=8)
        page = window.property("openPage")
        slots = page.findChild(QObject, "profileSlots")
        rows = [item for item in slots.parentItem().childItems() if item.objectName() in {f"profileSlot{i}" for i in range(4)}]
        check("only the active Vader profile is checked", len(rows) == 4 and rows[2].property("checked")
              and sum(row.property("checked") for row in rows) == 1)
        QMetaObject.invokeMethod(rows[1], "click")
        pump(qt_app, rounds=6)
        prompt = next(d for d in window.findChildren(QObject, "discardProfileDialog") if d.property("visible"))
        check("switching warns only about discarding unapplied edits",
              prompt.property("subtitle") == "Unapplied edits to profile 3 will be discarded." and rows[2].property("checked")
              and not rows[1].property("checked") and pad.slot == 2 and app.vader5.gpa6Controller.dirty)
        QMetaObject.invokeMethod(prompt.findChild(QObject, "confirmProfileDiscard"), "trigger")
        pump(qt_app, rounds=15)
        check("confirmed switch loads the selected profile",
              pad.slot == 1 and app.vader5.slot == 2 and rows[1].property("checked")
              and not app.vader5.gpa6Controller.dirty, app.vader5.gpa6Controller.message)
        app.vader5.gpa6.buttons.addAction()
        pad.faults[0xa2] = deque(["drop"])
        app.vader5.gpa6Controller.switch(3, app.vader5.gpa6Controller.revision)
        pump(qt_app, rounds=12)
        check("a lost switch reply clears every active slot indicator and disables writes",
              pad.slot == 3 and app.vader5.gpa6Controller.dirty and not any(row.property("checked") for row in rows)
              and "Reload required" in window.findChild(QObject, "batteryLabel").property("text")
              and not page.findChild(QObject, "saveButton").isEnabled()
              and not window.findChild(QObject, "gpa6Restore").isEnabled(), app.vader5.gpa6Controller.message)
        QMetaObject.invokeMethod(window.findChild(QObject, "reloadButton"), "click")
        pump(qt_app, rounds=6)
        confirm = discard.findChild(QObject, "confirmProfileDiscard")
        check("the sidebar can still confirm a reload", discard.property("visible") and confirm.property("enabled"))
        QMetaObject.invokeMethod(confirm, "trigger")
        pump(qt_app, rounds=12)
        check("confirmed reload restores the real active profile after an uncertain switch",
              rows[3].property("checked") and app.vader5.editable and not app.vader5.gpa6Controller.dirty, app.vader5.gpa6Controller.message)
        app.shutdown()


def test_legacy_memory_only_switch(qt_app):
    for code, lighting in (("k5", False), ("f5", False), ("f5", True)):
        with isolated_pad_bus(code, {"kind": "pad", "code": "f5", "dialect": "gpa6"}):
            app, engine, root = load_shell(qt_app)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not (app.profile.loaded and app.lighting.loaded):
                pump(qt_app, 1)
            model = app.lighting if lighting else app.profile
            if lighting:
                model.brightness = 11
            else:
                model.title = "Trial"
            model.write(False)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and model.writing:
                pump(qt_app, 1)
            app.selectDevice(1, True)
            pump(qt_app, 4)
            prompt = root.findChild(QObject, "switchPadDialog")
            check(f"{code} RAM-only {'lighting' if lighting else 'profile'} prompts before switching",
                  model.saveNeeded and not model.dirty and app.devices.currentIndex == 0
                  and prompt.property("visible") and "only in memory" in prompt.property("subtitle"))
            QMetaObject.invokeMethod(prompt, "close")
            pump(qt_app, 5)
            check(f"{code} cancelling preserves the chance to save", app.stagedChanges and model.saveNeeded)
            app.selectDevice(1, True)
            QMetaObject.invokeMethod(root.findChild(QObject, "confirmSwitchPad"), "trigger")
            wait_for_vader(qt_app, app.vader5)
            check(f"{code} confirmed switch can leave a staged profile",
                  app.vader5.gpa6Controller.loaded and not app.stagedChanges)
            app.shutdown()


def test_vader5_write_blocks_quit(qt_app):
    with (isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}, "k6"),
          patch.object(host_client, "sessions", return_value={}),
          patch("gui.tray.stop_background", return_value=[]) as stop):
        pad = mock.instance("mock:pad0")
        pad.history = deque()
        app, engine, root = load_shell(qt_app)
        editor = app.vader5
        owner = editor.gpa6Controller
        tray = root.findChild(gui_main.DesktopTray)
        quits = []
        tray.quitRequested.connect(lambda: quits.append(True))
        started, resume = Event(), Event()
        send = pad.send

        def pause(report, **kwargs):
            if report[3] == 0xa7:
                started.set()
                resume.wait(5)
            return send(report, **kwargs)

        try:
            wait_for_vader(qt_app, editor)
            editor.gpa6.buttons.addAction()
            owner.write(lighting=False, save=False, revision=owner.revision)
            wait_for_vader(qt_app, editor)
            with patch.object(pad, "send", pause):
                page = root.property("openPage")
                QMetaObject.invokeMethod(page.findChild(QObject, "forceWriteCheckBox"), "click")
                QMetaObject.invokeMethod(page.findChild(QObject, "saveButton"), "click")
                check("saving already applied changes makes the editor busy",
                      started.wait(2) and owner.writing and not app.needsDiscard)
                check("window close waits for Save", not root.close() and root.isVisible())
                app.selectDevice(1, False)
                check("switching pads cannot cancel a running Save", app.devices.currentIndex == 0)
                tray._quit.trigger()
                tray._quit_confirmed(app.draftRevision)
                check("tray quit waits before stopping services", not tray._busy and not stop.called)
                tray._completed("quit", "")
                check("tray quit rechecks writes after stopping services", not quits)
                resume.set()
                wait_for_vader(qt_app, editor)
            check("Save completes once and releases the quit guard",
                  not owner.writing and sum(cmd == 0xa7 for cmd, _ in pad.history) == 1)
            root.close()
            tray._pool.waitForDone(5000)
            pump(qt_app, 5)
            check("window stops services and quits once Save finishes",
                  stop.call_count == 1 and quits == [True])
        finally:
            resume.set()
            tray.shutdown()
            app.shutdown()


def test_vader5_retry_and_dock_visit(qt_app):
    with isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}, {"kind": "dock", "type": 0}):
        pad = mock.instance("mock:pad0")
        app, engine, root = load_shell(qt_app)
        editor = app.vader5
        owner = editor.gpa6Controller
        wait_for_vader(qt_app, editor)
        editor.gpa6.buttons.addAction()
        editor.gpa6.lights.effect = 1
        draft = editor.gpa6Config.blocks()
        pad.history.clear()
        pad.faults[0xa1] = deque(["drop"])
        app.selection.poll_pad()
        deadline = time.monotonic() + 5
        while editor.gpa6.session.probe and time.monotonic() < deadline:
            pump(qt_app, 1)
        retry = root.findChild(QObject, "reloadButton")
        check("one lost poll offers a nondestructive recheck",
              owner.verifyRequired and not editor.editable and retry.property("text") == "Check again")
        QMetaObject.invokeMethod(retry, "click")
        wait_for_vader(qt_app, editor)
        check("recheck verifies RAM without opening the discard dialog",
              editor.editable and editor.gpa6Config.blocks() == draft and owner.dirty
              and not root.findChild(QObject, "discardProfileDialog").property("visible")
              and any(cmd == 0xa3 for cmd, _ in pad.history))
        owner.write(lighting=False, save=False, revision=owner.revision)
        # Wait for the worker to finish while its result is still queued.
        check("profile applied before dock visit", editor.gpa6.session.request.done.wait(3))
        app.selectDevice(1, False)
        wait_for_vader(qt_app, editor)
        check("the verified result reaches the hidden pad without dropping the lighting draft",
              app.devices.currentIsDock and not editor.available and not owner.profileDirty
              and owner.lightingDirty and editor.slot == 1 and pad.ram(5) == draft[5])
        app.selectDevice(0, False)
        wait_for_vader(qt_app, editor)
        check("returning from the dock keeps the other draft editable",
              editor.editable and owner.lightingDirty and editor.gpa6Config.blocks() == draft)
        app.shutdown()


def test_discard_on_exit(qt_app):
    with (isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}),
          patch("gui.tray.stop_background", return_value=[]) as stop):
        app, engine, root = load_shell(qt_app)
        tray = root.findChild(gui_main.DesktopTray)
        prompts = []
        app.confirmQuitRequested.connect(lambda: prompts.append(True))
        tray.quitRequested.connect(root.close)
        wait_for_vader(qt_app, app.vader5)
        app.vader5.gpa6.buttons.addAction()
        prompt = root.findChild(QObject, "quitDiscardDialog")
        confirm = root.findChild(QObject, "confirmQuitDiscard")
        check("closing a dirty editor waits for confirmation",
              not root.close() and root.isVisible() and prompt.property("visible"))
        app.vader5.gpa6.buttons.addAction()
        check("a change since the quit prompt invalidates consent", not confirm.property("enabled"))
        QMetaObject.invokeMethod(prompt, "close")
        pump(qt_app, 5)
        check("cancelling close retains edits and leaves services running",
              root.isVisible() and app.vader5.gpa6Controller.dirty and not stop.called)
        root.close()
        QMetaObject.invokeMethod(confirm, "trigger")
        tray._pool.waitForDone(5000)
        pump(qt_app, 5)
        check("confirmed close stops services once and exits without another prompt",
              stop.call_count == 1 and not root.isVisible() and len(prompts) == 2)
        tray.shutdown()
        app.shutdown()


def test_dirty_tray_quit(qt_app):
    with (isolated_pad_bus({"kind": "pad", "code": "f5", "dialect": "gpa6"}),
          patch.object(host_client, "sessions", return_value={}),
          patch.object(host_client, "detection", return_value=[False, False]),
          patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True),
          patch("gui.tray.stop_background", return_value=[]) as stop):
        app, engine, root = load_shell(qt_app)
        wait_for_vader(qt_app, app.vader5)
        tray = root.findChild(gui_main.DesktopTray)
        quits = []
        tray.quitRequested.connect(lambda: quits.append(True))
        try:
            app.setup.keepInTray = True
            app.vader5.gpa6.buttons.addAction()
            root.openSection(ALL_SECTIONS.index("Buttons"))
            pump(qt_app, 8)
            type_number(root, root.findChild(QObject, "gpa6DoublePress"), 377)
            prompt = root.findChild(QObject, "quitDiscardDialog")
            confirm = root.findChild(QObject, "confirmQuitDiscard")
            root.close()
            check("hiding to the tray keeps the draft without a prompt",
                  not root.isVisible() and not prompt.property("visible") and app.vader5.gpa6Controller.dirty)
            tray._quit.trigger()
            pump(qt_app, 5)
            check("tray quit shows the draft warning before touching services",
                  root.isVisible() and prompt.property("visible") and confirm.property("enabled")
                  and app.vader5.gpa6.buttons.doublePress == 377 and not stop.called and not quits)
            QMetaObject.invokeMethod(prompt, "close")
            pump(qt_app, 5)
            check("cancelling a tray quit leaves both edits and services alone",
                  app.vader5.gpa6Controller.dirty and not stop.called and not quits)
            tray._quit.trigger()
            QMetaObject.invokeMethod(confirm, "trigger")
            # A reply arriving while services stop must not reuse the old approval.
            app.vader5.gpa6.buttons.addAction()
            pump(qt_app, 6)
            check("tray quit waits again after a newer edit",
                  stop.call_count == 1 and not quits and prompt.property("visible"))
            QMetaObject.invokeMethod(confirm, "trigger")
            pump(qt_app, 6)
            check("a confirmed tray exit reaches the quit signal", quits == [True])
        finally:
            app.setup.keepInTray = False
            tray.shutdown()
            app.shutdown()


def test_local_rules_removal(qt_app):
    path = "/etc/udev/rules.d/72-flydigi-apex5.rules"
    current = readiness.Check("rules", "udev rules", readiness.OK, path, removal_path=path)
    missing = readiness.Check("rules", "udev rules", readiness.FAIL, "Missing", "install-rules")
    with (patch.object(probes, "checks", return_value=[current]) as checks,
          patch("gui.models.setup.install.request_rules") as request):
        app, engine, root = load_shell(qt_app)
        try:
            root.openSection(ALL_SECTIONS.index("Setup"))
            pump(qt_app, 10)
            button = root.findChild(QObject, "removeRulesButton")
            dialog = root.findChild(QObject, "removeRulesDialog")
            check("only the local removal action is visible", button.isVisible()
                  and not root.findChild(QObject, "usePackagedRulesButton").isVisible()
                  and not root.findChild(QObject, "installRulesButton").isVisible())
            button.click()
            pump(qt_app, 10)
            check("the confirmation names the shared file before authentication",
                  dialog.property("visible") and path in dialog.property("subtitle") and not request.called)
            dialog.close()
            pump(qt_app, 10)
            check("dismissal leaves the rules alone", not request.called and button.isVisible())
            button.click()
            pump(qt_app, 10)
            checks.return_value = [missing]
            request.return_value = subprocess.CompletedProcess([], 0, "Removed " + path, "")
            QMetaObject.invokeMethod(dialog.findChild(QObject, "confirmRemoveRules"), "trigger")
            pump(qt_app, 10)
            request.assert_called_once_with(capture=True, action="remove-rules")
            label = root.findChild(QObject, "rulesNotNeeded")
            check("after removal Setup shows the result and offers installation",
                  not button.isVisible() and root.findChild(QObject, "installRulesButton").isVisible()
                  and label.isVisible() and path in label.property("text"))
        finally:
            app.shutdown()


def test_packaged_rules_action(qt_app):
    def wait_for_setup():
        deadline = time.monotonic() + 5
        while app.setup.busy and time.monotonic() < deadline:
            pump(qt_app, 1)
        assert not app.setup.busy, "timed out waiting for Setup"

    override = readiness.Check("rules", "udev rules", readiness.FAIL, "Local copy", "use-packaged-rules")
    current = readiness.Check("rules", "udev rules", readiness.OK, "/usr/lib/udev/rules.d/")
    with (patch.object(probes, "checks", return_value=[override]) as checks,
          patch("gui.models.setup.install.request_rules") as request):
        app, engine, root = load_shell(qt_app)
        try:
            root.openSection(ALL_SECTIONS.index("Setup"))
            wait_for_setup()
            button = root.findChild(QObject, "usePackagedRulesButton")
            check("Setup offers only the packaged switch without prompting",
                  button.isVisible() and button.isEnabled() and not request.called
                  and not root.findChild(QObject, "installRulesButton").isVisible())
            request.return_value = subprocess.CompletedProcess([], 126, "", "")
            button.click()
            wait_for_setup()
            request.assert_called_once_with(capture=True, action="use-packaged-rules")
            check("cancelling keeps the override and allows a retry",
                  button.isVisible() and "cancelled" in app.device.error)
            checks.return_value = [current]
            request.return_value = subprocess.CompletedProcess([], 0, "Saved /etc/rules.bak\n", "")
            button.click()
            wait_for_setup()
            label = root.findChild(QObject, "rulesNotNeeded")
            check("successful switch refreshes Setup and displays the backup path",
                  request.call_count == 2 and not button.isVisible() and label.isVisible()
                  and "/etc/rules.bak" in label.property("text"))
        finally:
            app.shutdown()


def test_detection_at_launch(qt_app):
    migrations = []

    def migrate():
        migrations.append(QThread.currentThread() != qt_app.thread())

    def wait_for_setup():
        deadline = time.monotonic() + 5
        while app.setup.busy and time.monotonic() < deadline:
            pump(qt_app, 1)
        assert not app.setup.busy, "timed out waiting for Setup"

    installed = [readiness.Check("unit", "Host helper", readiness.OK, ""),
                 readiness.Check("enabled", "Login", readiness.OK, "")]
    with (tempfile.TemporaryDirectory() as directory,
          patch("gui.models.setup.QSettings", side_effect=lambda *_: QSettings(
              os.path.join(directory, "desktop.ini"), QSettings.IniFormat)),
          patch.object(probes, "checks", return_value=installed) as checks,
          patch.object(install, "migrate_login", side_effect=migrate),
          patch.object(host_client, "set_detection", return_value=True) as change,
          patch.object(host_client, "set_login") as login):
        app, engine, root = load_shell(qt_app)
        try:
            root.openSection(ALL_SECTIONS.index("Setup"))
            wait_for_setup()
            switch = root.findChild(QObject, "startOnLaunchSwitch")
            check("launch detection defaults off even with login enabled",
                  app.setup.startAtLogin and not switch.property("checked") and not change.called)
            check("startup checks migration once off the GUI thread even with detection off", migrations == [True])
            switch.click()
            check("opting in leaves the current session alone",
                  app.setup.startOnLaunch and not change.called)
        finally:
            app.shutdown()

        checks.reset_mock()
        app, engine, root = load_shell(qt_app)
        try:
            wait_for_setup()
            check("relaunch starts detection without probing all hardware",
                  change.call_count == 1 and change.call_args.args == (True,) and not checks.called)
            app.start()
            root.openSection(ALL_SECTIONS.index("Setup"))
            wait_for_setup()
            check("returning to Setup leaves detection alone",
                  app.setup.startOnLaunch and app.setup.startAtLogin and change.call_count == 1)
        finally:
            app.shutdown()

        checks.return_value = []
        change.return_value = False
        app, engine, root = load_shell(qt_app)
        try:
            # Opening Setup before the launch result arrives still needs a checklist.
            root.openSection(ALL_SECTIONS.index("Setup"))
            wait_for_setup()
            switch = root.findChild(QObject, "startOnLaunchSwitch")
            check("a failed launch reports the error and still loads Setup",
                  "did not start" in app.device.error and app.setup.loaded)
            check("migration runs once per startup even on detection failure", migrations == [True] * 3)
            switch.click()
            check("opting out works even if the helper is gone",
                  not gui_app.SetupModel().startOnLaunch and change.call_count == 2 and not login.called)
        finally:
            app.shutdown()


def test_login_tray(qt_app):
    with (tempfile.TemporaryDirectory() as directory,
          patch("gui.models.setup.QSettings", side_effect=lambda *_: QSettings(
              os.path.join(directory, "desktop.ini"), QSettings.IniFormat)),
          patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=False) as available,
          patch.object(host_client, "detection", return_value=(False, False)),
          patch.object(host_client, "set_detection", return_value=True) as change,
          patch.object(host_client, "set_login") as login):
        app, engine, root = load_shell(qt_app, login_tray=True)
        tray = root.findChild(gui_main.DesktopTray)
        try:
            pump(qt_app, 3)
            tray.refresh()
            check("login waits for the panel without opening the window or polling the pad",
                  not root.isVisible() and tray.icon.isVisible() and tray._login_wait.isActive()
                  and not app.selection.info_timer.isActive() and not app.selection.devices_timer.isActive())
            available.return_value = True
            tray.refresh()
            pump(qt_app, 3)
            check("a late tray host gets the icon with both other switches off",
                  not root.isVisible() and tray.icon.isVisible() and not tray._login_wait.isActive()
                  and not app.setup.keepInTray and not app.setup.startOnLaunch and not change.called)
            tray.icon.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
            check("opening the window restores the normal tray preference",
                  root.isVisible() and not tray.icon.isVisible())
            app.setup.startOnLaunch = True
            app.setup.keepInTray = True
        finally:
            tray.shutdown()
            app.shutdown()

        available.return_value = False
        app, engine, root = load_shell(qt_app, login_tray=True)
        tray = root.findChild(gui_main.DesktopTray)
        try:
            tray._login_wait.start(0)
            pump(qt_app, 3)
            check("without a tray host the window is accessible after the grace period", root.isVisible())
            check("only the detection preference starts the service, once",
                  change.call_count == 1 and change.call_args.args == (True,) and not login.called)
        finally:
            tray.shutdown()
            app.shutdown()


def test_desktop_autostart_switch(qt_app):
    from pathlib import Path
    from flydigi.host import environment

    def checks():
        return [readiness.autostart_check(probes.autostart())]

    def wait_for_setup():
        deadline = time.monotonic() + 5
        while app.setup.busy and time.monotonic() < deadline:
            pump(qt_app, 1)
        assert not app.setup.busy

    with (tempfile.TemporaryDirectory() as directory,
          patch.object(environment, "TRAY_PATH", Path(directory) / "autostart" / "openflydigi-tray.desktop"),
          patch.object(probes, "checks", side_effect=checks),
          patch.object(host_client, "set_login") as login,
          patch.object(host_client, "set_detection") as change):
        app, engine, root = load_shell(qt_app)
        try:
            root.openSection(ALL_SECTIONS.index("Setup"))
            wait_for_setup()
            switch = root.findChild(QObject, "startAtLoginSwitch")
            check("desktop autostart is available without the helper",
                  not app.setup.unitInstalled and switch.isEnabled() and not switch.property("checked"))
            switch.click()
            wait_for_setup()
            check("the login switch installs only the desktop entry",
                  app.setup.startAtLogin and not app.setup.startOnLaunch and not app.setup.keepInTray
                  and "--login-tray" in environment.TRAY_PATH.read_text() and not login.called and not change.called)
            environment.TRAY_PATH.unlink()
            app.setup.refresh()
            wait_for_setup()
            check("removing the entry in the desktop turns the switch off",
                  not switch.property("checked") and not app.setup.startAtLogin)
            environment.TRAY_PATH.write_text("[Desktop Entry]\nType=Application\nExec=/bin/true\n")
            app.setup.refresh()
            wait_for_setup()
            check("a foreign entry is never presented as a working or editable login launcher",
                  not switch.property("checked") and not switch.isEnabled())
        finally:
            app.shutdown()


def test_tray_controls(qt_app):
    first, second = "uid:" + "12" * 13, "uid:" + "34" * 16
    active = {uid: {"pad": {"nickname": "Desk"}, "usb": True, "native": uid == second,
                    "pid": 123, "motors": False, "logged": False}
              for uid in (first, second)}
    detector = [True, True]  # running now, enabled at login
    quits = []

    def set_game_detection(running):
        detector[0] = running
        return running

    def stop_relay(uid):
        active.pop(uid)
        return True

    def list_sessions():
        return active.copy()

    def wait_for(predicate):
        deadline = time.monotonic() + 5
        while not predicate() and time.monotonic() < deadline:
            pump(qt_app, 1)
        assert predicate(), "timed out waiting for tray update"

    with (patch.object(host_client, "detection", return_value=detector) as detection,
          patch.object(host_client, "set_detection", side_effect=set_game_detection) as change,
          patch.object(host_client, "set_login", side_effect=AssertionError("changed login")),
          patch.object(probes, "checks", return_value=[]),
          patch.object(host_client, "sessions", side_effect=list_sessions) as sessions,
          patch.object(host_client, "stop_relay", side_effect=stop_relay) as stop,
          patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True) as available):
        app, engine, root = load_shell(qt_app)
        tray = root.findChild(gui_main.DesktopTray)
        tray.quitRequested.connect(lambda: quits.append(True))
        try:
            check("system tray defaults off", not app.setup.keepInTray and not tray.icon.isVisible())
            root.openSection(ALL_SECTIONS.index("Setup"))
            switch = root.findChild(QObject, "keepInTraySwitch")
            switch.click()
            check("tray preference persists", gui_app.SetupModel().keepInTray)
            wait_for(lambda: set(tray._relays) == {first, second})
            check("identically named relays have distinct menu entries",
                  first in tray._relays[first].text() and second in tray._relays[second].text())
            root.showMinimized()
            check("minimized window stops device polls", not app.selection.info_timer.isActive()
                  and not app.selection.devices_timer.isActive())
            root.showNormal()
            check("restored window resumes device polls", app.selection.info_timer.isActive()
                  and app.selection.devices_timer.isActive())
            check("close hides to tray", not root.close() and not root.isVisible())
            check("tray stops device polls", not app.selection.info_timer.isActive()
                  and not app.selection.devices_timer.isActive())
            tray.icon.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
            check("clicking the icon reopens the window", root.isVisible())
            check("show resumes device polls", app.selection.info_timer.isActive()
                  and app.selection.devices_timer.isActive())
            root.close()
            check("a running detector offers Stop", tray._detection.text() == "Stop game detection")
            tray._detection.trigger()
            wait_for(lambda: not tray._busy)
            check("stopping detection preserves both relays and login",
                  not root.isVisible() and detector == [False, True] and len(active) == 2
                  and tray._detection.text() == "Start game detection")
            tray._detection.trigger()
            wait_for(lambda: not tray._busy)
            check("the same tray action restarts detection without changing relays or login",
                  not root.isVisible() and detector == [True, True] and len(active) == 2
                  and tray._detection.text() == "Stop game detection")
            wait_for(lambda: not tray._refreshing and not app.setup.busy)
            detector[0] = False
            tray.menu.aboutToShow.emit()
            wait_for(lambda: not tray._refreshing)
            check("the tray notices detection stopped elsewhere",
                  tray._detection.text() == "Start game detection")
            detection.side_effect = host_client.HelperError("No detector")
            tray.refresh()
            wait_for(lambda: not tray._refreshing)
            check("unknown detection state leaves relay controls usable",
                  not tray._detection.isEnabled() and tray._relays[first].isEnabled())
            detection.side_effect = None
            tray.refresh()
            wait_for(lambda: tray._detection.isEnabled())
            change.side_effect = lambda wanted: False
            tray._detection.trigger()
            wait_for(lambda: not tray._busy and tray._detection.isEnabled())
            check("a failed start reports the actual state and permits retry",
                  root.isVisible() and "did not start" in app.device.error
                  and tray._detection.text() == "Start game detection")
            root.findChild(QObject, "dismissError").trigger(None)
            change.side_effect = set_game_detection
            root.close()
            tray._relays[first].trigger()
            wait_for(lambda: set(tray._relays) == {second} and not tray._busy)
            check("tray stops exactly the selected UUID", list(active) == [second])
            stop.side_effect = lambda uid, **kwargs: False
            tray._quit.trigger()
            wait_for(lambda: not tray._busy)
            check("failed stop keeps tray and identifies the remaining controller",
                  not quits and root.isVisible() and tray.icon.isVisible()
                  and "Desk" in app.device.error and list(active) == [second])
            sessions.side_effect = host_client.HelperError("Update the host helper.")
            tray._quit.trigger()
            wait_for(lambda: not tray._busy)
            check("unavailable session inventory prevents quitting",
                  not quits and "Update the host helper." in app.device.error)
            sessions.side_effect = list_sessions
            root.close()
            available.return_value = False
            tray.refresh()
            check("losing the tray restores the hidden window", root.isVisible())
            root.close()
            wait_for(lambda: not tray._busy)
            check("without a tray host a failed stop keeps the window open",
                  root.isVisible() and not quits and "Desk" in app.device.error)
            available.return_value = True
            app.setup.keepInTray = False
            stop.side_effect = stop_relay
            with patch.object(app.relays, "busy", return_value=True):
                root.close()
                wait_for(lambda: not tray._busy)
                check("a pending relay start blocks exit with the tray disabled",
                      root.isVisible() and not quits and "in progress" in app.device.error)
            active.update({uid: {"pad": {"nickname": "Desk"}} for uid in (first, second)})
            detector[0] = True
            stop.reset_mock()
            change.reset_mock()
            check("close waits for shutdown with the tray disabled", not root.close() and root.isVisible())
            root.close()
            wait_for(lambda: bool(quits))
            check("closing stops both relays and detection once and preserves login",
                  not active and detector == [False, True] and quits == [True]
                  and stop.call_count == 2 and change.call_count == 1)
        finally:
            app.setup.keepInTray = False
            tray.shutdown()
            app.shutdown()


def main():
    QQuickStyle.setStyle("org.kde.desktop")
    qt_app = QApplication.instance() or QApplication([])
    try:
        for test in (test_the_window_loads_and_pushes_its_first_page,
                     test_startup_reads_only_the_open_profile,
                     test_apex5_reload_follows_the_profile_chosen_on_the_pad,
                     test_legacy_profile_actions_follow_the_file_and_reload_state,
                     test_gpa6_controller_page_follows_a_shortcut_without_reload,
                     test_gpa6_full_backup_buttons,
                     test_gpa6_factory_reset,
                     test_gpa6_apex_recheck_retains_drafts,
                     test_apex_switch_cancels_gestures_started_while_switching,
                     test_the_models_reflect_what_the_pad_reported,
                     test_a_charging_pad_says_so_rather_than_a_level,
                     test_every_section_opens,
                     test_the_drawer_offers_every_section,
                 test_leaving_a_section_destroys_its_page,
                     test_profile_library_without_a_selected_pad,
                     test_profile_library_follows_the_selected_controller,
                     test_the_sidebar_follows_the_selected_device,
                     test_offline_profile_does_not_disable_devices_or_dock,
                     test_offline_dock_does_not_disable_devices_or_controller,
                     test_dock_reload_follows_worker_order,
                     test_background_removal_keeps_the_selected_dock,
                     test_dock_swatch_closes_without_switching_docks,
                     test_dock_lighting_notices,
                     test_choosing_another_pad_does_not_move_the_page,
                     test_the_i18n_functions_are_installed,
                     test_a_game_list_update_that_fails_is_reported,
                     test_a_game_list_update_that_succeeds_replaces_the_list,
                     test_a_changed_macro_is_applied_and_a_remap_is_not,
                     test_an_unexpected_worker_error_is_reported,
                     test_shutdown_drains_and_closes_on_the_handle_owner,
                     test_legacy_macro_import, test_vader_reload_keeps_lighting_on_the_macro_slot,
                     test_a_vader_is_refused_before_anything_is_written,
                     test_slow_discovery_does_not_queue_timer_scans,
                     test_a_pad_that_arrives_late_is_found_and_read,
                     test_a_pad_that_was_there_all_along_is_read_once,
                     test_a_dismissed_no_controller_message_stays_dismissed,
                     test_a_pad_that_comes_back_keeps_unsaved_edits,
                     test_apex6_pages_and_switching_back_to_apex5,
                     test_desktop_and_daemon_selections_survive_relaunch,
                     test_vader5_mapping_repair,
                     test_legacy_sleep_input, test_vader5_sleep_input, test_sleep_input_follows_selected_apex,
                     test_native_colour_dialog_belongs_to_the_loaded_profile,
                     test_vader5_numeric_actions, test_gpa6_macro_number_submission,
                     test_gpa6_profile_number_submission,
                     test_apex6_apply_keeps_the_next_typed_value,
                     test_vader5_profile_change_cancels_gestures,
                     test_vader5_controls_follow_confirmed_values,
                     test_vader5_target_edits,
                     test_vader5_stepped_trigger,
                     test_vader5_target_controls, test_vader5_zone_playback_controls,
                     test_vader5_mouse_error_on_sticks, test_vader5_refused_vibration_level,
                     test_gpa6_keyboard_capture_repeats, test_gpa6_picker_selection,
                     test_vader5_library_buttons,
                     test_apex6_library_playback_preview,
                     test_apex6_uncertain_save_disables_both_editors,
                     test_controller_switch_blocks_old_editors,
                     test_offline_controller_keeps_its_model_specific_page,
                     test_apex6_controller_selection_guards_drafts,
                     test_vader5_controller_selection_guards_drafts,
                     test_vader5_node_change_checks_the_active_slot_without_an_offline_scan,
                     test_vader5_same_receiver_refresh,
                     test_vader5_same_slot_backups,
                     test_vader5_unplug_on_device,
                     test_vader5_gpa6_pages,
                     test_legacy_memory_only_switch,
                     test_vader5_write_blocks_quit,
                     test_vader5_retry_and_dock_visit,
                     test_discard_on_exit,
                     test_dirty_tray_quit,
                     test_local_rules_removal,
                     test_packaged_rules_action,
                     test_detection_at_launch,
                     test_login_tray,
                     test_desktop_autostart_switch,
                     test_tray_controls,
                     test_loading_the_window_is_warning_free):
            try:
                # The mock bus hides real HID nodes. Relay discovery is
                # separate and can otherwise add a user's running pad.
                path = os.path.join(_CONFIG_HOME, test.__name__ + ".json")
                with (patch.object(prefs, "Prefs", partial(prefs.Prefs, path=path)),
                      patch.object(host_client, "sessions", return_value={}),
                      patch("gui.models.devices.QSettings", return_value=QSettings(path + ".ini", QSettings.IniFormat))):
                    test(qt_app)
            except Exception as exc:                  # a broken test, not a failure
                FAILED.append(test.__name__)
                print(f"  ERROR {test.__name__}: {exc!r}")
    finally:
        # Even if a test raised: a live worker thread at interpreter shutdown
        # is a qFatal, which buries the real error under a core dump.
        for app_object in STARTED:
            app_object.shutdown()
    total = len(PASSED) + len(FAILED)
    print(f"\n{len(PASSED)}/{total} passed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
