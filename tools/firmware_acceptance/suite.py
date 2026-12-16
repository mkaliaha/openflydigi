# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Private entry point launched from the candidate's archive by tools/accept-firmware."""

import hashlib
import json
import os
from pathlib import Path
import runpy
import sys


ROOT = Path(__file__).resolve().parents[2]


def offline(event, args):
    """Catch accidental real I/O in Python adapters. Only run trusted revisions."""
    if event.startswith("socket.") or event in ("subprocess.Popen", "os.system"):
        raise RuntimeError(f"Unexpected external I/O during firmware replay: {event}")
    if event in ("open", "os.listdir", "os.scandir") and args and isinstance(args[0], (str, bytes)):
        path = os.path.realpath(os.fsdecode(args[0]))
        if path.startswith(("/dev/", "/sys/")) and path != "/dev/null":
            raise RuntimeError(f"Unexpected device access during firmware replay: {path}")


def run(directory):
    if not __debug__ or not sys.flags.isolated or os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"):
        raise SystemExit("Run tools/accept-firmware locally with assertions enabled")
    sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
    from firmware_acceptance import contract
    from firmware_acceptance.images import APEX, APEX5, IMAGES, LEGACY, VADER

    # Catch a copy accidentally included in the release tree, even if renamed.
    by_size = {image.size: image.sha256 for image in IMAGES}
    for path in ROOT.rglob("*"):
        expected = by_size.get(path.stat().st_size)
        if expected and path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == expected:
            raise SystemExit(f"Firmware image found in source tree: {path.relative_to(ROOT)}")
    images = {}
    for image in IMAGES:
        try:
            image.read(directory / image.name)
        except (OSError, ValueError) as exc:
            raise SystemExit(str(exc)) from exc
        images[image.name] = image.sha256
    try:
        import unicorn
    except ImportError as exc:
        raise SystemExit("Install Unicorn in the local test environment. See docs/development/testing.md") from exc
    sys.addaudithook(offline)
    from firmware_acceptance import apex, apex5, apex5_effects, desktop, gpa6_profiles, legacy, parity, receiver
    from firmware_acceptance.vader import Firmware

    print(f"Verified all {len(images)} main images. Unicorn {unicorn.__version__}")
    passed = []
    legacy.run(directory / LEGACY.name)
    passed.append(contract.LEGACY_CASE)
    apex5.run(directory / APEX5.name)
    apex5_effects.run(apex5.FirmwarePad(directory / APEX5.name))
    passed.append(contract.APEX5_CASE)
    receiver.run(Firmware(directory / VADER.name))
    passed.append(contract.RECEIVER_CASE)
    apex.run(directory / APEX.name)
    passed.append(contract.APEX_CASE)
    gpa6_profiles.run(directory / APEX.name, directory / VADER.name)
    passed.append(contract.PROFILE_CASE)
    counts = desktop.run(directory / APEX.name, directory / VADER.name)
    passed.append(contract.DESKTOP_CASE)
    replay = runpy.run_path(str(ROOT / "tools/replay-vader5"))
    replay["run_checks"](Firmware(directory / VADER.name), directory / APEX.name)
    passed.append(contract.NATIVE_CASE)
    parity.run(directory / APEX.name, directory / VADER.name)
    passed.append(contract.PARITY_CASE)
    return {"schema": 1, "python": sys.version.split()[0], "unicorn": unicorn.__version__,
            "images": images, "passed": passed, "physical_hardware": False, "desktop_requests": counts}


if __name__ == "__main__":
    summary = run(Path(sys.argv[1]))
    Path(sys.argv[2]).write_text(json.dumps(summary))
