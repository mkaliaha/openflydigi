# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Image edit state, independent of QObject and worker lifetime."""
from __future__ import annotations

import os

from PySide6.QtCore import QUrl

from flydigi import screen
from .imaging import CropFrame
from .screen_encoding import unlink_all

# The stage the picture is framed on, in panel pixels: the 160x80 window with
# half a panel of margin all round to drag into. Twice the target rather than
# the dock's near-square proportions, because a 2:1 window is the shape most
# photographs have the least of -- there is nearly always something above and
# below worth choosing between.
STAGE_WIDTH, STAGE_HEIGHT = screen.WIDTH * 2, screen.HEIGHT * 2

# The frame count and index are one byte each on the wire.
MAX_FRAMES = 255

# Measured on a wired Apex 5: ~19 exchanges a second, 466 writes and its share
# of the erases per frame. Used for the estimate, which exists because a
# six-minute upload with no warning reads as a hang.
SECONDS_PER_FRAME = 25.0

DEFAULT_INTERVAL_MS = 100


def estimate_text(count, native=False):
    """How long an upload of `count` frames takes, in words.

    Kept apart from the property that shows it so it can be worked out once,
    where the frame count moves, rather than once per read -- see `publish`.
    """
    if not count:
        return ""
    # Pro measurements include entry but exclude the final screen synchronization.
    seconds = round(5.5 + count * 1.75) if native else int(count * SECONDS_PER_FRAME)
    if seconds < 90:
        return f"about {seconds} seconds"
    minutes = seconds / 60.0
    return f"about {minutes:.0f} minutes" if minutes >= 2 else "about a minute and a half"


class ScreenDraft:
    """Keep immutable outputs paired with the framing that produced them."""

    def __init__(self):
        self.frame = CropFrame(screen.WIDTH, screen.HEIGHT, STAGE_WIDTH, STAGE_HEIGHT)
        self.interval = DEFAULT_INTERVAL_MS
        self.preview_files = ()
        self.replace()

    def replace(self, path="", images=(), *, stock=False):
        self.stock = stock
        self.source = path
        self.source_url = QUrl.fromLocalFile(path).toString() if path else ""
        self.source_name = os.path.basename(path)
        self.images = tuple(images)
        self.natural = (images[0].width(), images[0].height()) if images else (0, 0)
        self.frame.set_natural(*self.natural)
        self.publish((), (), native=False)

    def publish(self, frames, paths, *, native):
        self.frames = tuple(frames)
        self.unsettled = False
        self.estimate = estimate_text(len(frames), native)
        self.close()
        self.preview_files = tuple(paths)
        self.preview_urls = [QUrl.fromLocalFile(path).toString() for path in paths]
        self.preview = self.preview_urls[0] if self.preview_urls else ""

    def close(self):
        unlink_all(self.preview_files)
        self.preview_files = ()
