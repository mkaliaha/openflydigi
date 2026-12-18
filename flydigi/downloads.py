# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""One curl transport for Flydigi downloads. Callers select the permitted files."""
from contextlib import contextmanager
import io
import re
import subprocess
import zipfile
import zlib

WARNING = ("These files come from Flydigi's servers. OpenFlydigi cannot verify that "
           "they are safe, even when a checksum matches.")

ORIGINS = ("https://api.flydigi.com/", "https://api-web.cdn.flydigi.com/",
           "https://tencent-android.cdn.flydigi.com/", "https://tencent-api.cdn.flydigi.com/",
           "https://space_station.flydigi.com/")


def read(url: str, maximum: int, *, timeout: int = 30, headers=None, partial: bool = False) -> bytes:
    """Fetch a direct HTTPS response. Timeout applies to connection setup and stalls."""
    if not url.startswith(ORIGINS):
        raise ValueError("unexpected Flydigi download origin")
    # --disable must be first to ignore user curl configuration. No redirects.
    cmd = ["curl", "--disable", "--proto", "=https", "--globoff", "--silent", "--show-error",
           "--fail", "--connect-timeout", str(timeout), "--speed-limit", "1",
           "--speed-time", str(timeout), "--max-filesize", str(maximum),
           "--write-out", "%{stderr}%{response_code} %{size_download}"]
    if partial:
        cmd.extend(["--range", f"0-{maximum - 1}"])
    if headers and "Accept-Encoding" in headers:
        cmd.append("--compressed")
    for key, value in (headers or {}).items():
        cmd.extend(["--header", f"{key}: {value}"])
    try:
        process = subprocess.Popen([*cmd, "--url", url], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError as exc:
        raise ValueError("Install curl to download files from Flydigi.") from exc

    # Older curl versions do not enforce --max-filesize on decoded data.
    # Bound stdout while streaming and leave HTTP decoding to curl.
    with process:
        data = process.stdout.read(maximum + 1)
        if len(data) > maximum:
            process.kill()
            raise ValueError(f"download exceeds {maximum} bytes")
        report = process.stderr.read().decode(errors="replace").strip()
        if process.wait():
            raise ValueError(report.partition("\n")[0] or "Flydigi download failed.")
    status, _, transferred = report.partition(" ")
    if status != ("206" if partial else "200"):
        raise ValueError(f"unexpected HTTP status {status}")
    if not transferred.isdecimal() or int(transferred) > maximum:
        raise ValueError("unexpected Flydigi download size")
    return data


def archive_url(url: str) -> str:
    """Some older lists and Horizon publications specify HTTP for this CDN."""
    if not isinstance(url, str) or not re.fullmatch(
            r"https?://api-web\.cdn\.flydigi\.com/pcspacegame/"
            r"[0-9]{4}/[0-9]{2}/[0-9]{2}/[a-f0-9]{32}\.zip", url):
        raise ValueError("invalid Flydigi archive URL")
    return url.replace("http://", "https://", 1)


@contextmanager
def archive(data: bytes, *, maximum: int, members: int, label: str):
    """Bound the declared expanded size before reading any ZIP member."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as source:
            items = source.infolist()
            if not 0 < len(items) <= members or sum(m.file_size for m in items) > maximum:
                raise ValueError(f"unexpected {label} contents or size")
            yield source
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as exc:
        raise ValueError(f"invalid {label}: {exc}") from exc
