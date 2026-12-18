#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Exercise the pinned preset reader with a synthetic solid stream."""
import hashlib
import json
import lzma
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flydigi import xhaptics_presets as presets  # noqa: E402


class PresetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        data_dir = patch.object(presets.games, "DATA_DIR", self.root)
        data_dir.start()
        self.addCleanup(data_dir.stop)

    def fixture(self, bad_digest=False, bad_samples=False):
        names = [f"dsp_profiles/test/{i}.json" for i in range(22)] + ["game_profiles/default.json"]
        entries = []
        payload = bytearray()
        for i, name in enumerate(names):
            blob = json.dumps({"index": i}).encode()
            payload.extend(blob)
            entries.append(dict(path="config/x-haptics/" + name, bytes=len(blob),
                                sha256=hashlib.sha256(blob).hexdigest()))
        if bad_digest:
            entries[-1]["sha256"] = "0" * 64
        manifest = json.dumps({"files": entries}).encode()
        self.samples = bytes(i % 256 for i in range(800))
        bank = self.samples[704:] + self.samples[:88] + b"padding!" + self.samples[88:704]
        stream = bank + manifest + payload
        digest = "0"*64 if bad_samples else hashlib.sha256(self.samples).hexdigest()
        installer = b"stubzlb\x1a\x1c" + lzma.compress(
            stream, format=lzma.FORMAT_RAW, filters=[dict(id=lzma.FILTER_LZMA2, dict_size=1 << 20)]
        )
        layout = patch.multiple(presets, SIZE=len(installer), SHA256=hashlib.sha256(installer).hexdigest(),
                                IMPACT_START=0, RACING_START=96, RACING_SHA256=digest, DEFAULT_END=len(stream),
                                MANIFEST=slice(len(bank), len(bank)+len(manifest)),
                                DSP_START=len(bank)+len(manifest))
        layout.start()
        self.addCleanup(layout.stop)
        return installer

    def test_download(self):
        with patch.object(presets.downloads, "read", return_value=self.fixture()) as get:
            dest = presets.fetch()
        get.assert_called_once_with(presets.URL, presets.SIZE, timeout=90)
        self.assertEqual(dest, self.root / "xhaptics" / presets.VERSION)
        self.assertEqual(len(list(self.root.rglob("*.json"))), 23)
        self.assertEqual((dest / "racing/samples.bin").read_bytes(), self.samples)
        self.assertEqual(json.loads((dest / "game_profiles/default.json").read_bytes()), {"index": 22})

    def test_bad_samples_prevent_install(self):
        path = self.root / "installer"
        path.write_bytes(self.fixture(bad_samples=True))
        with patch.object(presets.files, "write_atomic") as write:
            with self.assertRaisesRegex(ValueError, "racing sample SHA-256"):
                presets.fetch(path)
            write.assert_not_called()

    def test_offline_verification_precedes_writes(self):
        path = self.root / "installer"
        path.write_bytes(self.fixture(bad_digest=True))
        with patch.object(presets.downloads, "read") as get, patch.object(presets.files, "write_atomic") as write:
            with self.assertRaisesRegex(ValueError, "preset SHA-256"):
                presets.fetch(path)
            path.write_bytes(b"bad" + path.read_bytes()[3:])
            with self.assertRaisesRegex(ValueError, "installer"):
                presets.fetch(path)
            get.assert_not_called()
            write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
