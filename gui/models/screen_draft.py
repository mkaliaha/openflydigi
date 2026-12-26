# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Image edit state, independent of QObject and worker lifetime."""
from __future__ import annotations

from dataclasses import dataclass
import os

from PySide6.QtCore import QUrl

from flydigi.application.screens import APEX6_PANEL, LEGACY_PANEL
from flydigi.codecs import panel
from .imaging import CropFrame
from .screen_encoding import unlink_all

# The stage the picture is framed on, in panel pixels: the 160x80 window with
# half a panel of margin all round to drag into. Twice the target rather than
# the dock's near-square proportions, because a 2:1 window is the shape most
# photographs have the least of -- there is nearly always something above and
# below worth choosing between.
STAGE_WIDTH, STAGE_HEIGHT = panel.WIDTH * 2, panel.HEIGHT * 2

DEFAULT_INTERVAL_MS = 100


@dataclass(frozen=True)
class TransferEstimate:
    """Measured transfer duration, excluding final screen synchronization."""
    prefix: str
    seconds_per_frame: float
    startup_seconds: float = 0


# Allow for USB handover. Apex 5 took 11.16 s over serial for 14 frames
# (PROTOCOL.md §8d). The Apex 6 Pro measurements already include entry.
_ESTIMATES = {
    LEGACY_PANEL: TransferEstimate("Writing this takes ", 0.8, 5.5),
    APEX6_PANEL: TransferEstimate("Estimated on the Pro: ", 1.75, 5.5),
}


def estimate_text(count, timing):
    """Format once when the number of frames or transfer method changes."""
    if not count:
        return ""
    seconds = round(timing.startup_seconds + count * timing.seconds_per_frame)
    if seconds < 90:
        return f"about {seconds} seconds"
    minutes = seconds / 60.0
    return f"about {minutes:.0f} minutes" if minutes >= 2 else "about a minute and a half"


class ScreenDraft:
    """Keep immutable outputs paired with the framing that produced them."""

    def __init__(self):
        self.frame = CropFrame(panel.WIDTH, panel.HEIGHT, STAGE_WIDTH, STAGE_HEIGHT)
        self.panel = LEGACY_PANEL
        self.interval = DEFAULT_INTERVAL_MS
        self.preview_files = self.source_files = ()
        self.replace()

    def replace(self, path="", images=(), *, stock_editions=(), stock_name=""):
        self.close()
        self.source_urls = []
        self.identical_frames = False
        self.stock_editions = stock_editions
        self.stock_name = stock_name
        self.source = path
        # Qt can open ordinary images. Binary sources use the original preview PNGs.
        self.source_url = QUrl.fromLocalFile(path).toString() if images else ""
        self.source_name = os.path.basename(path)
        self.set_images(images)
        self.publish((), ())

    def set_images(self, images):
        self.images = tuple(images)
        self.natural = (images[0].width(), images[0].height()) if images else (0, 0)
        self.frame.set_natural(*self.natural)

    def select_panel(self, spec):
        self.panel = spec
        self._estimate()

    def _estimate(self):
        timing = _ESTIMATES[self.panel]
        self.estimate_prefix = timing.prefix
        self.estimate = estimate_text(len(self.frames), timing)

    def publish(self, frames, paths, sources=()):
        self.frames = tuple(frames)
        self.unsettled = False
        self._estimate()
        if self.preview_files != self.source_files:
            unlink_all(self.preview_files)
        self.preview_files = tuple(paths)
        self.preview_urls = [QUrl.fromLocalFile(path).toString() for path in paths]
        self.preview = self.preview_urls[0] if self.preview_urls else ""

        if sources:
            # Some factory files repeat a single picture. Keep every frame for
            # upload, but avoid cycling identical previews, even after a crop.
            self.identical_frames = len(frames) > 1 and all(frame == frames[0] for frame in frames)
            # At the original framing, the preview doubles as the crop source.
            self.set_images(sources)
            self.source_files = self.preview_files
            self.source_urls = self.preview_urls

    def close(self):
        unlink_all(set(self.preview_files) | set(self.source_files))
        self.preview_files = self.source_files = ()
