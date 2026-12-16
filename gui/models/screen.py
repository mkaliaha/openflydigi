# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Panel editing and upload presentation for both Apex families."""

import os
import sys

from PySide6.QtCore import Property, QObject, QProcess, QUrl, Signal, Slot
from PySide6.QtQml import QmlElement

from flydigi import screen_stock
from flydigi.codecs import panel
from flydigi.domain.models import SKU_NAMES
from flydigi.host.environment import ROOT
from flydigi.storage.files import read
from flydigi.application.screens import (APEX6_STOCK_MS as FACTORY_PREVIEW_MS,
                                         LEGACY_MAX_FRAMES as MAX_FRAMES,
                                         MAX_INTERVAL_MS, TICK_MS, OtaError, Picture,
                                         editor_interval, panel_status)

from .imaging import FIT_FILL, ZOOM_MAX, ZOOM_MIN, decode_image
from .screen_encoding import Encoded, ScreenEncoder
from .screen_draft import DEFAULT_INTERVAL_MS, STAGE_HEIGHT, STAGE_WIDTH, ScreenDraft

# See gui/models/device.py for what these two names do.
QML_IMPORT_NAME = "OpenFlydigi"
QML_IMPORT_MAJOR_VERSION = 1

# In `imaging`'s order: fill, fit inside, stretch.
FIT_MODES = ["Fill the screen", "Fit inside", "Stretch"]
STOCK_TYPES = tuple(screen_stock.IMAGES)


@QmlElement
class ScreenModel(QObject):
    """Project the draft, panel status and progress through cached Qt properties."""

    changed = Signal()
    progressChanged = Signal()
    stockCacheChanged = Signal()
    uploadRequested = Signal(list, int, bool)
    settingRequested = Signal(str, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._has_panel = False
        self._device_type = self._download_type = None
        self._download = None
        self._cached = {}
        self.draft = ScreenDraft()
        self.destroyed.connect(self.draft.close)
        # What the stage's bindings read, refreshed by `_notify`.
        self._pan = (0.0, 0.0)
        self._drawn = (0.0, 0.0)
        self._can_pan = False
        self._zoom_label = self.draft.frame.zoom_label()
        self._busy = False
        self._done = 0
        self._total = 0
        self._always_on = False
        self._status_bar = False
        self._supported = False
        self._loaded = False
        self._message = ""
        # Empty until the info poll answers, and treated as "not wired" until
        # it does. See `canUpload`.
        self._connection = ""
        self.encoder = ScreenEncoder(self)
        self.encoder.completed.connect(self._encoded)

    # -- the state everything else is derived from -------------------------

    def _notify(self):
        """Refresh what the framing implies, then tell QML. The only emitter.

        Cheap enough to run on every notification -- a rendered size, a pan and
        one short format -- and being on *every* notification is the point:
        there is then no path that can move the picture and leave the stage
        reading last frame's numbers. The alternative, recomputing only where
        the `CropFrame` is touched, is one forgotten call site away from a stage
        that lags a gesture, and this page has six of them.
        """
        self._pan = self.draft.frame.pan
        self._drawn = self.draft.frame.rendered_size()
        self._can_pan = bool(self.draft.images) and self.draft.frame.can_pan()
        self._zoom_label = self.draft.frame.zoom_label()
        self.changed.emit()

    # -- reading a file ----------------------------------------------------

    @Slot(QUrl, result=bool)
    def open(self, url):
        """Load an image or animation. Returns False and sets `message` if not.

        Every frame is resampled and encoded now rather than at upload time, so
        the count and the estimate are honest before anyone commits to six
        minutes, and so a file Qt cannot read fails here instead of half way
        across the wire.

        The return value is about the *file*: True means Qt read it and the
        stage can show it. Encoding it is what happens next and off this
        thread, so `frameCount`, `estimate` and `previewSource` follow a moment
        later on `changed` rather than being true when this returns.
        """
        if self._busy or self.downloading:
            return False
        path = url.toLocalFile() if isinstance(url, QUrl) else str(url)
        if not path:
            return False
        if path.lower().endswith(".bin"):
            return self._open_binary(path)
        spec = self.draft.panel
        try:
            image = decode_image(path, self.draft.frame, spec.max_frames, overflow=spec.overflow_error)
        except ValueError as exc:
            return self._file_error(str(exc))
        self.draft.replace(path, image.frames)
        # A GIF states its own delay; a still image has none, and 100 ms is what
        # Space Station assumes too.
        moving = [d for d in image.delays if d]
        self.draft.interval = editor_interval(max(moving, default=DEFAULT_INTERVAL_MS))
        self._message = (
            f"Only the first {spec.max_frames} frames were taken — the frame count is "
            "one byte on the wire" if image.total > spec.max_frames else "")
        self._reencode()
        return True

    def _file_error(self, message):
        self.clear()
        self._message = message
        self._notify()
        return False

    @Property(bool, notify=changed)
    def downloading(self):
        return self._download is not None

    @Slot()
    def refreshStockCache(self):
        """Check local files when the page opens and after a download."""
        cached = screen_stock.cached_files()
        if self._cached != cached:
            self._cached = cached
            self.stockCacheChanged.emit()
            self._notify()

    @Property(list, notify=stockCacheChanged)
    def stockEditions(self):
        return [SKU_NAMES[sku] + (" · Downloaded" if sku in self._cached else "")
                for sku in STOCK_TYPES]

    @Property(bool, notify=changed)
    def stockDownloaded(self):
        return self._download_type in self._cached

    @Property(int, notify=changed)
    def stockIndex(self):
        return STOCK_TYPES.index(self._download_type) if self._download_type in STOCK_TYPES else -1

    @stockIndex.setter
    def stockIndex(self, index):
        if self.acceptsStock and not self._busy and not self.downloading and 0 <= index < len(STOCK_TYPES):
            self._download_type = STOCK_TYPES[index]
            self._notify()

    @Property(str, notify=changed)
    def stockDownloadHint(self):
        image = screen_stock.IMAGES.get(self._download_type)
        if image is None:
            return ""
        kind = "Factory" if image == screen_stock.IMAGES.get(self._device_type) else "Custom"
        hint = f"{SKU_NAMES[self._download_type]} · {kind} animation"
        if not self.stockDownloaded:
            hint += f" · {image.download_size / (1 << 20):.1f} MiB"
        return hint

    @Slot()
    def downloadStock(self):
        """Open verified files locally. Fetch missing images in a separate process."""
        if self._download_type not in screen_stock.IMAGES or self._busy or self.downloading:
            return
        if self.stockDownloaded:
            # A local Open action must never silently turn into a network request.
            if not self._open_stock():
                self.refreshStockCache()
            return
        self.clear()
        process = QProcess(self)
        self._download = process
        process.finished.connect(self._download_finished)
        process.errorOccurred.connect(self._download_error)
        process.start(sys.executable, [os.path.join(ROOT, "tools", "flydigi-screen"),
                                       "fetch-stock", str(self._download_type)])
        self._notify()

    def _download_error(self, error):
        if error == QProcess.FailedToStart:
            self._download_finished(1, QProcess.CrashExit)

    def _download_finished(self, code, status):
        process = self.sender()
        process.deleteLater()
        if process is not self._download:
            return
        self._download = None
        self.refreshStockCache()
        if code or status != QProcess.NormalExit:
            error = bytes(process.readAllStandardError()).decode(errors="replace").strip()
            self._file_error("Stock download failed. " + (error.splitlines()[-1] if error else process.errorString()))
            return
        self._open_stock()

    def _open_stock(self):
        path = self._cached.get(self._download_type)
        if path is None:
            return self._file_error("Stock image is missing or failed SHA-256 verification.")
        return self._open_binary(str(path), downloaded_for=self._download_type)

    def _cancel_download(self, *, wait=False):
        process, self._download = self._download, None
        if process is not None:
            process.kill()
            if wait:
                process.waitForFinished(1000)

    def _open_binary(self, path, *, downloaded_for=None):
        spec = self.draft.panel
        try:
            data = read(path, maximum=spec.max_frames * panel.FRAME_LEN,
                        label=f"screen image (maximum {spec.max_frames} frames)")
            editions = screen_stock.matching_editions(data, downloaded_for=downloaded_for)
            frames = Picture(spec.driver, panel.split_frames(data)).frames
        except (OSError, ValueError, panel.ScreenError, OtaError) as exc:
            return self._file_error(str(exc))
        self.draft.replace(path, stock_editions=editions)
        self._message = ""
        self.draft.interval = FACTORY_PREVIEW_MS if editions else DEFAULT_INTERVAL_MS
        self._reencode(encoded=frames)
        return True

    def _reencode(self, *, encoded=()):
        self.encoder.submit(self.draft.images, self.draft.frame, encoded)
        self._notify()

    @Slot(object)
    def _encoded(self, result: Encoded):
        self.draft.publish(result.frames, result.previews, result.sources)
        if result.error:
            self._message = f"Could not prepare screen image. {result.error}"
        self._notify()

    def wait(self, msecs=5000):
        self._cancel_download(wait=True)
        self.encoder.wait(msecs)

    @Property(bool, notify=changed)
    def encoding(self):
        """Whether the frames on hand are still the ones being looked at.

        True from the moment a framing changes until its encode lands. The page
        does not need to say anything about it -- it is milliseconds for a still
        -- but `canUpload` does need it, because sending during that window
        would put the *previous* framing on the pad and take minutes doing it.
        """
        return self.encoder.busy

    @Slot()
    def clear(self):
        self._cancel_download()
        self.encoder.discard()
        self.draft.replace()
        self._message = ""
        self._notify()

    # -- framing it --------------------------------------------------------
    #
    # The same stage the Dock page uses, against this panel's 160x80 window.
    # Space Station offers no framing here at all: their screen page takes the
    # middle of the picture and that is the whole of it.

    @Property(int, constant=True)
    def stageWidth(self):
        return STAGE_WIDTH

    @Property(int, constant=True)
    def stageHeight(self):
        return STAGE_HEIGHT

    @Property(int, constant=True)
    def holeX(self):
        return self.draft.frame.hole_x

    @Property(int, constant=True)
    def holeY(self):
        return self.draft.frame.hole_y

    @Property(int, constant=True)
    def holeWidth(self):
        return panel.WIDTH

    @Property(int, constant=True)
    def holeHeight(self):
        return panel.HEIGHT

    @Property(str, notify=changed)
    def imageSource(self):
        """The file itself, for the stage to draw."""
        return self.draft.source_url

    @Property(list, notify=changed)
    def sourceFrames(self):
        """Uncropped PNGs for panel files that Qt cannot open directly."""
        return self.draft.source_urls

    # Limit the crop stage's second decode of ordinary images to the same size.

    @Property(int, notify=changed)
    def sourceWidth(self):
        return self.draft.natural[0]

    @Property(int, notify=changed)
    def sourceHeight(self):
        return self.draft.natural[1]

    @Property(float, notify=changed)
    def imageX(self):
        return self._pan[0]

    @Property(float, notify=changed)
    def imageY(self):
        return self._pan[1]

    @Property(float, notify=changed)
    def imageDrawWidth(self):
        return self._drawn[0]

    @Property(float, notify=changed)
    def imageDrawHeight(self):
        return self._drawn[1]

    @Property(bool, notify=changed)
    def canPan(self):
        """False when the picture is smaller than the window on both axes."""
        return self._can_pan

    @Slot(float, float)
    def panBy(self, dx, dy):
        """The picture moved under the window. The stage follows; the encoded
        frames do not, until the gesture ends."""
        if not self.draft.images:
            return
        self.draft.frame.pan_by(dx, dy)
        self._moved()
        self._notify()

    @Slot()
    def framingSettled(self):
        """A drag or a zoom ended: now re-encode, and not before."""
        if self.draft.images:
            self._reencode()

    @Property(int, notify=changed)
    def zoom(self):
        return self.draft.frame.zoom

    @zoom.setter
    def zoom(self, value):
        if self.draft.frame.set_zoom(value):
            if self.draft.images:
                self._moved()
            self._notify()

    def _moved(self):
        # The pointer can still be down when a previous worker completes.
        self.encoder.discard()
        self.draft.unsettled = True

    @Property(int, constant=True)
    def zoomMin(self):
        return ZOOM_MIN

    @Property(int, constant=True)
    def zoomMax(self):
        return ZOOM_MAX

    @Property(str, notify=changed)
    def zoomLabel(self):
        return self._zoom_label

    # -- what QML binds to -------------------------------------------------

    @Property(str, notify=changed)
    def source(self):
        return self.draft.source

    @Property(str, notify=changed)
    def sourceName(self):
        return self.draft.source_name

    @Property(str, notify=changed)
    def previewSource(self):
        """Frame one. What the page shows for a still, and the fallback."""
        return self.draft.preview

    @Property(list, notify=changed)
    def previewFrames(self):
        """Every frame as a file URL, in order, so the page can play them.

        Still a list rather than a `QAbstractListModel`, because no view
        iterates it: `ScreenPage.qml` indexes one element of it per preview
        tick, and a row model would buy nothing while costing the page a
        rewrite. What it no longer does is build that list per read -- the URLs
        are made once, where the files are.
        """
        return self.draft.preview_urls

    @Property(int, notify=changed)
    def frameCount(self):
        return len(self.draft.frames)

    @Property(bool, notify=changed)
    def animated(self):
        return len(self.draft.frames) > 1

    @Property(int, notify=changed)
    def interval(self):
        return FACTORY_PREVIEW_MS if self.stock else self.draft.interval

    @interval.setter
    def interval(self, value):
        if self.stock or self._busy:
            return
        rounded = editor_interval(value)
        if rounded != self.draft.interval or rounded != value:
            self.draft.interval = rounded
            self._notify()

    @Property(int, constant=True)
    def intervalMin(self):
        return TICK_MS

    @Property(int, constant=True)
    def intervalMax(self):
        return MAX_INTERVAL_MS

    @Property(int, constant=True)
    def intervalStep(self):
        return TICK_MS

    @Property(bool, notify=changed)
    def stock(self):
        return (self._device_type in self.draft.stock_editions
                and self.draft.frame.zoom == ZOOM_MIN and self.draft.frame.fit == FIT_FILL)

    @Property(bool, notify=changed)
    def acceptsStock(self):
        return self._device_type is not None

    @Property(bool, notify=changed)
    def idleSettings(self):
        return self.draft.panel.idle_settings

    @Property(str, notify=changed)
    def estimatePrefix(self):
        return self.draft.estimate_prefix

    @Property(bool, notify=changed)
    def reportedPanel(self):
        return self._has_panel and self.draft.panel.requires_report

    @Property(int, notify=changed)
    def fitMode(self):
        return self.draft.frame.fit

    @fitMode.setter
    def fitMode(self, index):
        # Re-encoded straight away rather than on a settle: picking from a combo
        # box is one discrete act, so there is no gesture to wait for the end of.
        if self.draft.images and self.draft.frame.set_fit(index):
            self._reencode()

    @Property(list, constant=True)
    def fitModes(self):
        return FIT_MODES

    @Property(str, notify=changed)
    def message(self):
        return self._message

    @Property(str, notify=changed)
    def estimate(self):
        """How long the upload will take, in words, before it is started."""
        return self.draft.estimate

    @Property(bool, notify=changed)
    def wired(self):
        return self._connection == "wired"

    @Property(bool, notify=changed)
    def canUpload(self):
        """Wired, loaded, idle -- and not holding last framing's frames.

        `encoding` joined the list when the encode moved off this thread. The
        frames are only replaced when a worker's answer lands, so between a
        gesture and its answer what is held is the framing *before* the gesture;
        sending then would spend minutes putting the wrong crop on the pad, and
        the pad cannot be interrupted once it is across.
        """
        return (bool(self.draft.frames) and not self._busy and not self.encoder.busy
                and not self.draft.unsettled
                and self.wired and not self.uploadBlocked)

    @Property(str, notify=changed)
    def uploadBlocked(self):
        """Explain connection, stock selection and image problems on the page."""
        spec = self.draft.panel
        if spec.requires_report and not self._has_panel:
            return "This controller does not report a screen."
        if not self.draft.source_url and self.draft.frames and not self.draft.preview_urls:
            return "Could not preview the screen image. Check the cache directory and try again."
        if len(self.draft.frames) > spec.max_frames:
            return spec.overflow_error
        if self.draft.frames and not self._busy and not self.wired:
            return ("Plug the pad in with a cable — the screen is written over "
                    "a USB serial link the dongle does not carry.")
        return ""

    @Property(bool, notify=changed)
    def busy(self):
        return self._busy

    @Property(float, notify=progressChanged)
    def progress(self):
        return (self._done / self._total) if self._total else 0.0

    @Property(str, notify=progressChanged)
    def progressText(self):
        if not self._busy:
            return ""
        if not self._total:
            return ("Waiting for the screen bootloader… If this step times out, "
                    "reconnect the USB cable to the same port.")
        return f"{self._done} of {self._total} packets — leave the controller plugged in."

    @Property(bool, notify=changed)
    def alwaysOn(self):
        """Whether the pad keeps your picture up while it idles.

        The SDK calls this bit `OffScreen` and it is not a screen-off switch --
        see `flydigi/screen.py`. Named here for what it does, so that a checked
        box means a lit screen.
        """
        return self._always_on

    @Property(bool, notify=changed)
    def statusBarAlwaysOn(self):
        return self._status_bar

    @Property(bool, notify=changed)
    def supported(self):
        return self._supported

    @Property(bool, notify=changed)
    def loaded(self):
        return self._loaded

    # -- actions -----------------------------------------------------------

    @Slot()
    def upload(self):
        """Refuses what `canUpload` refuses, rather than trusting the button.

        The connection test is the one that matters here. Measured on the
        dongle: the pad takes command 31 and switches its screen chip into
        upgrade mode, and nothing then reaches the PC, because the dongle does
        not relay the bootloader's serial device. The pad sits in upgrade mode
        until it is power-cycled at its own switch, with the upload having
        reported nothing worse than a timeout.
        """
        if not self.canUpload:
            return
        self._busy = True
        self.progressReceived(0, 0)
        self._notify()
        interval = self.draft.panel.stock_interval_ms if self.stock else self.draft.interval
        self.uploadRequested.emit(list(self.draft.frames), interval, self.stock)

    @Slot(bool)
    def setAlwaysOn(self, value):
        self.settingRequested.emit("always_on", bool(value))

    @Slot(bool)
    def setStatusBarAlwaysOn(self, value):
        self.settingRequested.emit("status_bar_always_on", bool(value))

    # -- replies from the worker -------------------------------------------

    def clearStatus(self):
        """Discard the previous pad's read-back, retaining the prepared image."""
        self._cancel_download()
        self._connection = ""
        self._device_type = self._download_type = None
        self._has_panel = False
        self._always_on = self._status_bar = self._supported = self._loaded = False
        self._notify()

    @Slot(dict)
    def infoReceived(self, info):
        """The same command-1 reply the header lives off, for `connect_type`.

        This page needs it as a precondition rather than as a label, so it
        takes the reply itself instead of reaching across to `DeviceModel`.
        """
        connection, spec, reported, device_type = panel_status(info)
        if (connection, spec, reported, device_type) != (
                self._connection, self.draft.panel, self._has_panel, self._device_type):
            if self._device_type != device_type:
                self._cancel_download()
                self._download_type = device_type
            self._device_type = device_type
            self._has_panel = reported
            self.draft.select_panel(spec)
            self._connection = connection
            self._notify()

    @Slot(dict)
    def statusReceived(self, state):
        self._always_on = bool(state.get("always_on"))
        self._status_bar = bool(state.get("status_bar_always_on"))
        self._supported = bool(state.get("always_on_usable"))
        self._loaded = True
        self._notify()

    @Slot(int, int)
    def progressReceived(self, done, total):
        self._done, self._total = done, total
        self.progressChanged.emit()

    @Slot(bool)
    def uploadFinished(self, _ok):
        self._busy = False
        self.progressReceived(0, 0)
        self._notify()
