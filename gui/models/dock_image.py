# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""CD2 image editing, deferred LED sampling and trim preview."""
from __future__ import annotations

import os
from uuid import uuid4

from PySide6.QtCore import QRectF, QStandardPaths, Qt
from PySide6.QtGui import QImage, QPainter

from flydigi.domain import cd2
from flydigi.codecs import cd2 as lighting, dock_picture
from . import imaging
from .imaging import CropFrame, decode_image, rgb_bytes

# -- framing a picture -----------------------------------------------------
#
# Space Station's DIY page lays the source image out on a 640x320 stage with the
# 334x304 crop window cut out of the middle of it, and lets you drag the image
# under that window and zoom it. Every number here is theirs; the gesture itself
# is `imaging.CropFrame`, which the Screen page drives against its own window.

STAGE_WIDTH, STAGE_HEIGHT = 640, 320

# **This page has a fit control and Space Station has none.** Theirs fits width
# for a portrait image and height for everything else, which is filling for most
# pictures and under-covers slightly for any landscape between square and
# 334:304 -- a square photo lands 304px wide in a 334px window. That gap turns
# out to reach nothing: the sampler's own columns run 30..306, the bare margin is
# at most 15px a side, and no LED has ever been in it at any aspect ratio. So
# filling here is their branch with a harmless gap closed, and the two other
# modes are offered because letterboxing is a reasonable thing to want rather
# than because anything was broken.
IMAGE_FIT_MODES = ["Fill the panel", "Fit inside", "Stretch"]

# **One period unit is 20 ms, measured on the dock.** This is the number Space
# Station gets wrong: their writer sends `round(ms / 10)` while their own
# on-page preview replays at `20 x period`, so one of the two had to be wrong
# about the firmware and it is the writer. An animation authored at 100 ms a
# frame and uploaded their way plays at 200 on the hardware here -- observed
# directly, the dock running at half the speed this page was previewing.
#
# So this divides by 20 where they divide by 10, and the preview and the dock
# then agree. A still still goes up with their `period: 1`, which is what it is
# for. Nothing about the *computed* effects changes: their periods are Space
# Station's own slider values, uploaded unaltered, and they already play at
# whatever the dock does with them.
PERIOD_MS = cd2.PERIOD_MS
DEFAULT_INTERVAL_MS = 100
INTERVAL_MIN_MS = PERIOD_MS                  # one unit
INTERVAL_MAX_MS = 255 * PERIOD_MS            # `period` is one byte

# The trim bar's filmstrip, drawn at twice Space Station's 590x36 so it stays
# sharp. One image rather than a thumbnail per frame: 200 files to draw a strip
# 3px per frame wide would be absurd.
FILMSTRIP_WIDTH, FILMSTRIP_HEIGHT = 1180, 72


def decode_limit(width, height):
    """`imaging.decode_limit` against this window. See it for the reasoning."""
    return imaging.decode_limit(dock_picture.CROP_WIDTH, dock_picture.CROP_HEIGHT,
                                width, height)


def _mean_delay(delays):
    """One frame interval for the whole animation, as Space Station takes it.

    The wire has a single period for an animation, so per-frame timing is
    thrown away by both applications. Theirs divides the last frame's end
    timestamp by the frame count, which is the mean whenever a GIF's frames run
    back to back -- and taking the mean rather than the longest delay matters
    for the ordinary GIF that holds its final frame: that one would otherwise
    play the whole thing at the speed of its pause.
    """
    usable = [d for d in delays if d > 0]
    if not usable:
        return DEFAULT_INTERVAL_MS
    mean = lighting.js_round(sum(usable) / len(usable))
    return max(INTERVAL_MIN_MS, min(INTERVAL_MAX_MS, mean))


def _load_note(total, read):
    """What to say about a file with more frames than can be used."""
    if total > read:
        return (f"{total} frames in the file and {read} read — the frame count "
                f"is one byte on the wire, so {cd2.MAX_FRAMES} is the "
                f"ceiling. The bar starts on the first {cd2.SAFE_FRAMES}.")
    if read > cd2.SAFE_FRAMES:
        return (f"{read} frames, and the bar starts on the first "
                f"{cd2.SAFE_FRAMES} — as many as Space Station will send "
                f"at once, and the most this dock has been given.")
    return ""


def to_hex(colour):
    return "#{:02x}{:02x}{:02x}".format(*colour)


class DockImage:
    """One decoded source. Sampling and colour conversion share a crop revision."""

    def __init__(self):
        self.frame = CropFrame(dock_picture.CROP_WIDTH, dock_picture.CROP_HEIGHT, STAGE_WIDTH, STAGE_HEIGHT)
        self.interval = DEFAULT_INTERVAL_MS
        self.filmstrip = ""
        self.revision = 0
        self._computed = -1
        self.clear()

    def clear(self):
        self.close()
        self.source = ""
        self.images = ()
        self.frame.set_natural(0, 0)
        self.trim = (0, 0)
        self.preview_frame = 0
        self.image_message = ""
        self._samples = {}
        self._hexed = {}
        self.reframe()

    def open(self, path):
        try:
            image = decode_image(path, self.frame, cd2.MAX_FRAMES)
        except ValueError as exc:
            self.clear()
            self.image_message = str(exc)
            return False
        self.source = path
        self.images = image.frames
        self.frame.set_natural(self.images[0].width(), self.images[0].height())
        self.interval = _mean_delay(image.delays)
        self.trim = (0, min(len(self.images), cd2.SAFE_FRAMES) - 1)
        self.preview_frame = 0
        self.image_message = _load_note(image.total, len(self.images))
        self.reframe()
        self._write_filmstrip()
        return True

    def reframe(self):
        self.revision += 1
        self._crop = self.frame.snapshot()

    @property
    def edit_key(self):
        """Track the reviewed picture without sampling the whole animation on each edit."""
        return (self.revision, self.trim, self.interval) if self.images else None

    @property
    def sampled(self):
        return self._computed == self.revision

    def render(self, index):
        return self._crop.render(self.images[index])

    def sample(self, index):
        if self._computed != self.revision:
            self._samples = {}
            self._hexed = {}
            self._computed = self.revision
        if index not in self._samples:
            self._samples[index] = tuple(dock_picture.sample_frame(rgb_bytes(self.render(index))))
        return self._samples[index]

    def colours(self):
        if not self.images:
            return []
        index = self.trim[0] + self.preview_frame
        colours = self.sample(index)
        if index not in self._hexed:
            self._hexed[index] = [to_hex(colour) for colour in colours]
        return self._hexed[index]

    def stock_colours(self, rgb):
        """Show packed LED values directly. No image sampling or brightness scaling."""
        index = self.preview_frame
        if index not in self._hexed:
            stride = 3 * cd2.LED_COUNT
            frame = rgb[index * stride:(index + 1) * stride]
            self._hexed[index] = [to_hex(frame[i:i + 3]) for i in range(0, stride, 3)]
        return self._hexed[index]

    def pack(self):
        first, last = self.trim
        return lighting.pack_frames([self.sample(i) for i in range(first, last + 1)])

    def set_trim(self, low, high):
        """Both ends at once, so a drag cannot cross itself mid-update.

        Bounded at one frame and at `cd2.SAFE_FRAMES`, which is Space
        Station's own ceiling. When the span has to give it is the end that did
        *not* move that gives, so the handle under the pointer stays under it.
        """
        if not self.images:
            return False
        last = len(self.images) - 1
        low = max(0, min(last, int(low)))
        high = max(0, min(last, int(high)))
        if high < low:
            low, high = high, low
        if high - low + 1 > cd2.SAFE_FRAMES:
            if low != self.trim[0]:
                high = low + cd2.SAFE_FRAMES - 1
            else:
                low = high - cd2.SAFE_FRAMES + 1
        if (low, high) != self.trim:
            self.trim = (low, high)
            if not 0 <= self.preview_frame < high - low + 1:
                self.preview_frame = 0
            return True
        return False

    def _write_filmstrip(self):
        """Every source frame in one strip, for the trim bar to sit on.

        One file rather than a thumbnail apiece: at two hundred frames the strip
        gives each of them three pixels, and writing two hundred files to draw
        that would be silly.
        """
        self.close()
        if not self.images:
            return
        folder = QStandardPaths.writableLocation(QStandardPaths.CacheLocation)
        if not folder:
            return
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError:
            return
        strip = QImage(FILMSTRIP_WIDTH, FILMSTRIP_HEIGHT, QImage.Format_RGB888)
        strip.fill(Qt.black)
        painter = QPainter(strip)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        step = FILMSTRIP_WIDTH / len(self.images)
        for index, image in enumerate(self.images):
            painter.drawImage(QRectF(index * step, 0, step, FILMSTRIP_HEIGHT),
                              image)
        painter.end()
        # The serial is in the name, not a query string: Qt caches an Image by
        # its URL, and a new picture must not show the last one's strip.
        path = os.path.join(folder, f"dock-filmstrip-{uuid4().hex}.png")
        self.filmstrip = path if strip.save(path, "PNG") else ""

    def close(self):
        if self.filmstrip:
            try:
                os.unlink(self.filmstrip)
            except OSError:
                pass
        self.filmstrip = ""
