#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
# SPDX-License-Identifier: MIT

"""Stock downloads with synthetic responses and no controller or network."""
import hashlib
import io
import lzma
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flydigi import screen_stock as stock
from flydigi.cli import screen
from flydigi.cli.common import Context
from flydigi.codecs import panel
from flydigi.domain.models import APEX5_SKUS, APEX6_SKUS


class StockTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = patch.object(stock.games, "DATA_DIR", Path(tmp.name))
        home.start()
        self.addCleanup(home.stop)
        self.data = panel.frame_header() + bytes(panel.FRAME_LEN - 4)
        self.digest = hashlib.sha256(self.data).hexdigest()

    def test_edition_sources(self):
        self.assertEqual(set(stock.IMAGES), set(APEX5_SKUS) | set(APEX6_SKUS))
        self.assertEqual(stock.IMAGES[128], stock.IMAGES[149])
        self.assertEqual(stock.IMAGES[128], stock.IMAGES[150])
        self.assertEqual(len(set(stock.IMAGES.values())), 8)

    def test_matching_editions_ignore_filenames_and_check_the_download_target(self):
        image = stock.StockImage(1, self.digest, "shared.bin")
        with patch.dict(stock.IMAGES, {128: image, 149: image, 150: image}):
            self.assertEqual(stock.matching_editions(self.data), (128, 149, 150))
            self.assertEqual(stock.matching_editions(self.data[:-1] + b"!"), ())
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                stock.matching_editions(self.data, downloaded_for=129)

    def test_cli_download_verifies_before_replacing(self):
        image = stock.StockImage(1, self.digest, "test.bin")
        log = Context(stdout=io.StringIO(), stderr=io.StringIO())
        with patch.dict(stock.IMAGES, {128: image}), patch.object(stock, "_download") as download, \
                patch.object(screen, "upload_screen") as upload:
            download.return_value = self.data
            self.assertEqual(screen.main(["fetch-stock", "128"], log), 0)
            download.assert_called_once_with(stock.WEB + "test.bin", len(self.data))
            path = stock.path_for(128)
            self.assertEqual(log.stdout.getvalue().strip(), str(path))
            for bad in [self.data[:-1], self.data + b"!", self.data[:-1] + b"!"]:
                download.return_value = bad
                self.assertEqual(screen.main(["fetch-stock", "128"], log), 1)
                self.assertEqual(path.read_bytes(), self.data)
            upload.assert_not_called()

    def test_special_edition_checks_prefix_and_extracted_image(self):
        prefix = b"stub" + lzma.compress(
            b"skip" + self.data + b"tail", format=lzma.FORMAT_RAW,
            filters=[{"id": lzma.FILTER_LZMA1, "dict_size": 8 << 20}])
        image = stock.StockImage(1, self.digest, 4)
        with patch.multiple(stock, PREFIX_SIZE=len(prefix), STREAM_START=4,
                            PREFIX_SHA256=hashlib.sha256(prefix).hexdigest()), \
                patch.dict(stock.IMAGES, {129: image}), patch.object(stock.subprocess, "run") as get:
            get.return_value = subprocess.CompletedProcess([], 0, stdout=prefix)
            self.assertEqual(stock.fetch(129).read_bytes(), self.data)
            cmd = get.call_args.args[0]
            self.assertEqual(cmd[-1], stock.INSTALLER)
            self.assertEqual(cmd[cmd.index("--range") + 1], f"0-{len(prefix) - 1}")
            self.assertEqual(cmd[cmd.index("--max-filesize") + 1], str(len(prefix)))
            with patch.object(stock.games, "write_download") as write:
                stock.IMAGES[129] = stock.StockImage(1, self.digest, 3)
                with self.assertRaisesRegex(ValueError, "stock image"):
                    stock.fetch(129)
                get.return_value.stdout = b"x" + prefix[1:]
                with self.assertRaisesRegex(ValueError, "Space Station"):
                    stock.fetch(129)
                write.assert_not_called()

    def test_missing_edition_or_failed_download(self):
        with patch.object(stock.subprocess, "run") as get:
            with self.assertRaises(ValueError):
                stock.fetch(999)
            get.assert_not_called()
            get.return_value = subprocess.CompletedProcess([], 22, stderr=b"HTTP 404")
            with self.assertRaisesRegex(ValueError, "404"):
                stock.fetch(152)
            get.side_effect = FileNotFoundError()
            with self.assertRaisesRegex(ValueError, "curl"):
                stock.fetch(152)
            self.assertFalse(stock.path_for(152).exists())


if __name__ == "__main__":
    unittest.main()
