# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
#
# SPDX-License-Identifier: MIT

"""LVGL RGB565 image format shared by both panel generations and transports."""

WIDTH = 160
HEIGHT = 80
HEADER_LEN = 4
PIXEL_BYTES = 2
FRAME_LEN = HEADER_LEN + WIDTH * HEIGHT * PIXEL_BYTES     # 25604

CF_TRUE_COLOR = 4          # LV_IMG_CF_TRUE_COLOR

class ScreenError(Exception):
    pass


# -- image format ---------------------------------------------------------


def frame_header(width=WIDTH, height=HEIGHT, cf=CF_TRUE_COLOR):
    """The 4-byte LVGL v8 image header."""
    value = (cf & 0x1F) | ((width & 0x7FF) << 10) | ((height & 0x7FF) << 21)
    return value.to_bytes(4, "little")


def parse_frame_header(data):
    """(cf, width, height) from the first four bytes of a frame.

    Raises if the bits LVGL requires to be zero are not, which is the cheapest
    way to notice that a file is not this format at all rather than decoding
    25600 bytes of something else into a picture of noise.
    """
    if len(data) < HEADER_LEN:
        raise ScreenError("frame is shorter than its header")
    value = int.from_bytes(data[:HEADER_LEN], "little")
    if (value >> 5) & 0x1F:
        raise ScreenError(
            f"not an LVGL image header: {data[:HEADER_LEN].hex()} has bits set "
            "where the format requires zeros")
    return value & 0x1F, (value >> 10) & 0x7FF, (value >> 21) & 0x7FF


def pack_pixel(red, green, blue):
    """One RGB888 pixel as RGB565, high byte first."""
    value = ((red & 0xF8) << 8) | ((green & 0xFC) << 3) | (blue >> 3)
    return value >> 8, value & 0xFF


def unpack_pixel(high, low):
    """RGB565 back to RGB888, replicating the top bits into the low ones.

    Straight shifting would cap white at (248, 252, 248), so a round trip
    through here has to reproduce the input rather than darken it slightly.
    """
    value = (high << 8) | low
    red, green, blue = (value >> 11) & 0x1F, (value >> 5) & 0x3F, value & 0x1F
    return (red << 3) | (red >> 2), (green << 2) | (green >> 4), (blue << 3) | (blue >> 2)


def encode_frame(rgb, width=WIDTH, height=HEIGHT):
    """Pack RGB888 bytes into one uploadable frame, header included."""
    expected = width * height * 3
    if len(rgb) != expected:
        raise ScreenError(
            f"expected {expected} bytes of RGB for {width}x{height}, got {len(rgb)}")
    frame = bytearray(frame_header(width, height))
    out = bytearray(width * height * PIXEL_BYTES)
    for index in range(width * height):
        high, low = pack_pixel(rgb[index * 3], rgb[index * 3 + 1], rgb[index * 3 + 2])
        out[index * 2] = high
        out[index * 2 + 1] = low
    frame += out
    return bytes(frame)


def decode_frame(frame):
    """(width, height, RGB888 bytes) from one frame."""
    _cf, width, height = parse_frame_header(frame)
    pixels = width * height
    body = frame[HEADER_LEN:HEADER_LEN + pixels * PIXEL_BYTES]
    if len(body) < pixels * PIXEL_BYTES:
        raise ScreenError(
            f"header says {width}x{height} but only {len(body)} pixel bytes follow")
    rgb = bytearray(pixels * 3)
    for index in range(pixels):
        red, green, blue = unpack_pixel(body[index * 2], body[index * 2 + 1])
        rgb[index * 3], rgb[index * 3 + 1], rgb[index * 3 + 2] = red, green, blue
    return width, height, bytes(rgb)


def split_frames(data, frame_len=FRAME_LEN):
    """Cut a .bin into frames. Flydigi's own container is nothing more."""
    if not data or len(data) % frame_len:
        raise ScreenError(
            f"{len(data)} bytes is not a whole number of {frame_len}-byte frames")
    return [bytes(data[i:i + frame_len]) for i in range(0, len(data), frame_len)]


def join_frames(frames):
    return b"".join(frames)


def fit(rgb, width, height, target=(WIDTH, HEIGHT), mode="fill", background=(0, 0, 0)):
    """Resample RGB888 bytes to the screen, in pure Python.

    `fill` covers the screen and crops what does not fit, `fit` letterboxes,
    `stretch` ignores the aspect ratio. Box averaging on the way down and
    nearest on the way up -- the screen is 160x80, so anything cleverer is below
    what it can show, and the alternative was making the backend depend on a
    imaging library it otherwise does not need.
    """
    out_w, out_h = target
    if len(rgb) != width * height * 3:
        raise ScreenError(
            f"expected {width * height * 3} bytes of RGB, got {len(rgb)}")

    src_x, src_y, src_w, src_h = 0, 0, width, height
    dst_x, dst_y, dst_w, dst_h = 0, 0, out_w, out_h
    if mode == "fill":
        scale = max(out_w / width, out_h / height)
        src_w, src_h = min(width, round(out_w / scale)), min(height, round(out_h / scale))
        src_x, src_y = (width - src_w) // 2, (height - src_h) // 2
    elif mode == "fit":
        scale = min(out_w / width, out_h / height)
        dst_w, dst_h = max(1, round(width * scale)), max(1, round(height * scale))
        dst_x, dst_y = (out_w - dst_w) // 2, (out_h - dst_h) // 2
    elif mode != "stretch":
        raise ScreenError(f"unknown fit mode {mode!r}")

    out = bytearray(out_w * out_h * 3)
    for channel in range(3):
        out[channel::3] = bytes([background[channel]]) * (out_w * out_h)

    for y in range(dst_h):
        # The source rows this destination row averages over. Half-open, and at
        # least one row wide so an upscale samples rather than divides by zero.
        y0 = src_y + y * src_h // dst_h
        y1 = max(y0 + 1, src_y + (y + 1) * src_h // dst_h)
        for x in range(dst_w):
            x0 = src_x + x * src_w // dst_w
            x1 = max(x0 + 1, src_x + (x + 1) * src_w // dst_w)
            red = green = blue = count = 0
            for sy in range(y0, y1):
                row = (sy * width + x0) * 3
                for _sx in range(x0, x1):
                    red += rgb[row]
                    green += rgb[row + 1]
                    blue += rgb[row + 2]
                    row += 3
                    count += 1
            at = ((dst_y + y) * out_w + dst_x + x) * 3
            out[at] = red // count
            out[at + 1] = green // count
            out[at + 2] = blue // count
    return bytes(out)


def to_frame(rgb, width, height, **kwargs):
    """Resample an image and encode it in one step."""
    return encode_frame(fit(rgb, width, height, **kwargs))
