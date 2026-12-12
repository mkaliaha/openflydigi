# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes
import os
from pathlib import Path

# Desktop font rules and the library that interprets them must agree. Keep a
# matching fallback for minimal systems without Fontconfig.
appdir = Path(os.environ["APPDIR"])
try:
    fontconfig = ctypes.CDLL("libfontconfig.so.1")
except OSError:
    fontconfig = ctypes.CDLL(str(appdir / "usr/lib/fontconfig/libfontconfig.so.1"))
    os.environ.setdefault("FONTCONFIG_PATH", str(appdir / "etc/fonts"))
    os.environ.setdefault("FONTCONFIG_FILE", str(appdir / "etc/fonts/fonts.conf"))

from gui.main import main

raise SystemExit(main())
