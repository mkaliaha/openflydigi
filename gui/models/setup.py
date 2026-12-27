# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""System setup as state a view can bind to.

Every fact and every action comes from `flydigi.host`, so this page and
`tools/apex5-setup` cannot disagree about whether a machine is set up.

Nothing here runs on the UI thread. The systemd calls are subprocesses, and
installing the udev rules blocks on a polkit dialog for as long as it takes
someone to find their password -- a frozen window for the length of an
authentication prompt is the worst possible moment to look broken. Each action
runs on a short-lived thread, the way `FetchThread` handles the game-list
download.

Game detection runs as a user service. Desktop autostart starts the GUI,
which applies its own detection preference on every fresh launch.
"""

from PySide6.QtCore import (Property, QAbstractListModel, QModelIndex, QObject,
                            QSettings, QThread, Qt, Signal, Slot)
from PySide6.QtQml import QmlElement

from flydigi import host_client
from flydigi.host import environment, install, probes, readiness

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1


def start_detection():
    if not host_client.set_detection(True):
        raise RuntimeError("Game detection did not start.")


# What each action does, off the UI thread. Kept as data so the worker has no
# opinions of its own and the set of things a view may ask for is one list.
ACTIONS = {
    "refresh": lambda: None,
    "installUnit": install.install_unit,
    "removeUnit": install.remove_unit,
    "start": start_detection,
    "launch": start_detection,
    "migrateLogin": install.migrate_login,
    "stop": lambda: host_client.set_detection(False),
    "enable": lambda: install.set_login(True),
    "disable": lambda: install.set_login(False),
    "installDesktop": install.install_desktop,
    "removeDesktop": install.remove_desktop,
}


def change_rules(action):
    proc = install.request_rules(capture=True, action=action)
    if proc.returncode in (126, 127):
        raise RuntimeError("Device rules are unchanged. Authentication was cancelled or refused.")
    if proc.returncode:
        detail = proc.stderr.strip() or proc.stdout.strip()
        raise RuntimeError(detail or f"Device rule change exited with status {proc.returncode}.")
    return proc.stdout.strip()


ACTIONS["installRules"] = lambda: change_rules("install-rules")
ACTIONS["removeRules"] = lambda: change_rules("remove-rules")
ACTIONS["usePackagedRules"] = lambda: change_rules("use-packaged-rules")


class SetupWorker(QThread):
    """Run a host action and refresh the checklist for Setup page actions."""

    done = Signal(str, object, str, str)   # action, checks, error, rules message

    def __init__(self, action, parent=None):
        super().__init__(parent)
        self.action = action

    def run(self):
        error = message = ""
        try:
            result = ACTIONS[self.action]()
            if self.action in ("removeRules", "usePackagedRules"):
                message = result
        except Exception as exc:                  # subprocess, permissions, OS
            error = str(exc)
        if self.action == "launch":
            # A migration error and a detector start failure are independent.
            try:
                install.migrate_login()
            except (OSError, RuntimeError) as exc:
                error = " ".join(filter(None, (error, f"Could not migrate desktop autostart: {exc}")))
        if self.action in ("launch", "migrateLogin"):
            # Opening the app should not probe every controller a second time.
            self.done.emit(self.action, None, error, message)
            return
        try:
            checks = probes.checks()
        except Exception as exc:
            checks = []
            error = " ".join(filter(None, (error, f"Could not check setup: {exc}")))
        self.done.emit(self.action, checks, error, message)


@QmlElement
class SetupChecksModel(QAbstractListModel):
    """One row per requirement, in the order a person would fix them."""

    IdRole = Qt.UserRole + 1
    LabelRole = Qt.UserRole + 2
    StateRole = Qt.UserRole + 3
    DetailRole = Qt.UserRole + 4

    FixRole = Qt.UserRole + 5

    countChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._checks = []
        # Built beside the list, never separately -- see `setChecks`.
        self._state_by_id = {}

    def roleNames(self):
        return {
            self.IdRole: b"checkId",
            self.LabelRole: b"label",
            # Not "state": every QML Item already has one, and a delegate
            # property of that name shadows it.
            self.StateRole: b"checkState",
            self.DetailRole: b"detail",
            self.FixRole: b"fix",
        }

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._checks)

    def data(self, index, role=Qt.DisplayRole):
        if not 0 <= index.row() < len(self._checks):
            return None
        check = self._checks[index.row()]
        if role in (self.LabelRole, Qt.DisplayRole):
            return check.label
        if role == self.IdRole:
            return check.id
        if role == self.StateRole:
            return check.state
        if role == self.FixRole:
            return check.fix or ""
        if role == self.DetailRole:
            return check.detail
        return None

    def setChecks(self, checks):
        self.beginResetModel()
        self._checks = list(checks or [])
        self._state_by_id = {}
        for check in self._checks:
            self._state_by_id.setdefault(check.id, check.state)
        self.endResetModel()
        self.countChanged.emit()

    def state(self, check_id):
        return self._state_by_id.get(check_id, readiness.UNKNOWN)

    def has_fix(self, check_id, fix):
        return any(c.id == check_id and c.fix == fix for c in self._checks)

    def removal_path(self, check_id):
        return next((c.removal_path for c in self._checks if c.id == check_id), None)

    def needs(self, fix):
        return any(check.state == readiness.FAIL and check.fix == fix for check in self._checks)

    @Property(int, notify=countChanged)
    def count(self):
        return len(self._checks)


@QmlElement
class SetupModel(QObject):
    """What the Setup page binds to."""

    changed = Signal()
    busyChanged = Signal()
    keepInTrayChanged = Signal()
    startOnLaunchChanged = Signal()
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._checks = SetupChecksModel(self)
        self._thread = None
        # The one that has reported but may not have exited -- see `_run`.
        self._previous = None
        self._loaded = False
        self._refresh_after_launch = False
        self._desktop_command = ""
        self._rules_message = ""
        self._settings = QSettings("openflydigi", "openflydigi")
        self._keep_in_tray = self._settings.value("desktop/keepInTray", False, type=bool)
        self._start_on_launch = self._settings.value("desktop/startOnLaunch", False, type=bool)

    # -- state -------------------------------------------------------------

    @Property(bool, notify=keepInTrayChanged)
    def keepInTray(self):
        return self._keep_in_tray

    @keepInTray.setter
    def keepInTray(self, enabled):
        if self._keep_in_tray != enabled:
            self._keep_in_tray = enabled
            self._settings.setValue("desktop/keepInTray", enabled)
            self.keepInTrayChanged.emit()

    @Property(bool, notify=startOnLaunchChanged)
    def startOnLaunch(self):
        return self._start_on_launch

    @startOnLaunch.setter
    def startOnLaunch(self, enabled):
        if self._start_on_launch != enabled:
            self._start_on_launch = enabled
            self._settings.setValue("desktop/startOnLaunch", enabled)
            self.startOnLaunchChanged.emit()

    @Property(SetupChecksModel, constant=True)
    def checks(self):
        return self._checks

    @Property(bool, notify=busyChanged)
    def busy(self):
        return self._thread is not None

    @property
    def changingService(self):
        return self.busy and self._thread.action in ("launch", "start", "stop", "installUnit", "removeUnit")

    @Property(bool, notify=changed)
    def loaded(self):
        """False until the first reading arrives, so the page can say so."""
        return self._loaded

    @Property(bool, notify=changed)
    def unitInstalled(self):
        return self._checks.state("unit") == readiness.OK

    @Property(bool, notify=changed)
    def running(self):
        return self._checks.state("running") == readiness.OK

    @Property(bool, notify=changed)
    def startAtLogin(self):
        return self._checks.state("enabled") == readiness.OK

    @Property(bool, constant=True)
    def packaged(self):
        return environment.PACKAGED

    @Property(bool, notify=changed)
    def desktopInstalled(self):
        return self._checks.state("desktop") == readiness.OK

    @Property(str, notify=changed)
    def desktopCommand(self):
        """What the menu entry would run, so it is visible before installing.

        The app is normally started from a terminal here, and a launcher whose
        command nobody can see is the kind of thing that quietly points at the
        wrong checkout after a move.

        **Worked out once, because working it out touches the filesystem.**
        `environment.desktop_exec` opens /run/.containerenv to name the box and then
        asks `shutil.which` for distrobox's helper, which walks every directory
        on PATH. That is a syscall-per-read getter on the UI thread, in the one
        file whose whole shape is an argument for keeping blocking work off it,
        and it re-ran on every `changed` -- which every action on this page
        emits.

        Holding the answer for the life of the process is honest because none
        of its inputs can move while the process runs: which container we are
        inside, and where this checkout is. Installing does not read it either
        since installation resolves the command on the worker thread.
        """
        if not self._desktop_command:
            self._desktop_command = environment.desktop_exec()
        return self._desktop_command

    @Property(bool, notify=changed)
    def rulesNeeded(self):
        return self._checks.needs("install-rules")

    @Property(bool, notify=changed)
    def canUsePackagedRules(self):
        return self._checks.needs("use-packaged-rules")

    @Property(str, notify=changed)
    def removableRulesPath(self):
        return self._checks.removal_path("rules") or ""

    @Property(str, notify=changed)
    def rulesMessage(self):
        return self._rules_message

    @Property(bool, notify=changed)
    def manageHelper(self):
        return self._checks.has_fix("unit", "install-unit")

    @Property(bool, notify=changed)
    def unitPresent(self):
        return self._checks.state("unit") in (readiness.OK, readiness.FAIL)

    @Property(bool, notify=changed)
    def rulesInstalled(self):
        """So the page can say "installed" rather than guessing "not needed"."""
        return self._checks.state("rules") == readiness.OK

    # -- actions -----------------------------------------------------------

    def apply_launch_preference(self):
        if self.startOnLaunch:
            self._run("launch")
        elif environment.legacy_login_link().is_symlink():
            self._run("migrateLogin")

    @Slot()
    def refresh(self):
        # Setup can open while the launch request is still in flight.
        if self.busy and self._thread.action in ("launch", "migrateLogin"):
            self._refresh_after_launch = True
            return
        self._run("refresh")

    @Slot()
    def installUnit(self):
        self._run("installUnit")

    @Slot()
    def removeUnit(self):
        self._run("removeUnit")

    @Slot(bool)
    def setRunning(self, value):
        self._run("start" if value else "stop")

    @Slot(bool)
    def setStartAtLogin(self, value):
        self._run("enable" if value else "disable")

    @Slot()
    def installRules(self):
        self._run("installRules")

    @Slot()
    def removeRules(self):
        if self.removableRulesPath:
            self._run("removeRules")

    @Slot()
    def usePackagedRules(self):
        if self.canUsePackagedRules:
            self._run("usePackagedRules")

    @Slot()
    def installDesktop(self):
        self._run("installDesktop")

    @Slot()
    def removeDesktop(self):
        self._run("removeDesktop")

    def _run(self, action):
        if self._thread is not None:
            return
        # Join the previous one before letting go of it. It has emitted `done`
        # -- that is why it is here rather than in `_thread` -- but `done` is
        # the last statement of `run()`, so it need not have returned yet, and
        # this is the only place the object is dropped. Nothing waits here in
        # practice for the same reason: there is one statement left to run.
        if self._previous is not None:
            self._previous.wait()
            self._previous = None
        # Unparented, and held by these two attributes alone. As a child of the
        # model each worker outlived its work: `_finished` let go of the Python
        # reference but the parent kept the object, so one dead QThread stayed
        # on the model per reading -- and the page takes a reading every time it
        # is opened and again on every "Check again".
        self._thread = SetupWorker(action)
        self._thread.done.connect(self._finished)
        self._thread.start()
        self.busyChanged.emit()

    def _finished(self, action, checks, error, message=""):
        # `busy` goes false here, but the thread is not gone yet -- see `_run`
        # and `wait`. Nulling `_thread` without keeping the handle is what left
        # `wait` with nothing to wait on.
        self._thread, self._previous = None, self._thread
        if self._refresh_after_launch:
            self._refresh_after_launch = False
            self.refresh()
        elif checks is None:
            self.busyChanged.emit()
        else:
            self._loaded = True
            self._checks.setChecks(checks)
            self._rules_message = message
            self.busyChanged.emit()
            self.changed.emit()
        if error:
            self.failed.emit(error)

    def wait(self, msecs=None):
        """Join both handles on shutdown, including a result awaiting delivery.

        Probes and installer actions have their own timeouts. A caller that
        needs a bounded wait retains outstanding handles for a later join.
        """
        self._refresh_after_launch = False
        for name in ("_thread", "_previous"):
            thread = getattr(self, name)
            if thread is not None and (thread.wait() if msecs is None else thread.wait(msecs)):
                setattr(self, name, None)
