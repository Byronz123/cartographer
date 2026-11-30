"""Tests for scripts/install_core.py (no network access)."""

import hashlib
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (puts scripts/ on sys.path)
import install_core


class TestInstallCore(unittest.TestCase):
    def setUp(self):
        # Never touch the real <repo>/bin during tests: redirect it to a temp dir.
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self._bin = mock.patch.object(install_core, "BIN_DIR", Path(self._tmp.name) / "bin")
        self._bin.start()

    def tearDown(self):
        self._bin.stop()
        self._tmp.cleanup()

    def test_detect_target(self):
        self.assertEqual(install_core.detect_target("Windows", "AMD64"), "x86_64-pc-windows-msvc")
        self.assertEqual(install_core.detect_target("Linux", "x86_64"), "x86_64-unknown-linux-musl")
        self.assertEqual(install_core.detect_target("Linux", "aarch64"), "aarch64-unknown-linux-musl")
        self.assertEqual(install_core.detect_target("Darwin", "arm64"), "aarch64-apple-darwin")
        self.assertEqual(install_core.detect_target("Darwin", "x86_64"), "x86_64-apple-darwin")
        self.assertIsNone(install_core.detect_target("FreeBSD", "x86_64"))
        self.assertIsNone(install_core.detect_target("Linux", "riscv64"))

    def test_asset_name(self):
        self.assertEqual(install_core.asset_name("1.2.0", "x86_64-pc-windows-msvc"),
                         "cartographer-core-1.2.0-x86_64-pc-windows-msvc.exe")
        self.assertEqual(install_core.asset_name("1.2.0", "aarch64-apple-darwin"),
                         "cartographer-core-1.2.0-aarch64-apple-darwin")

    def test_parse_sums(self):
        h = "a" * 64
        sums = install_core.parse_sums(f"{h}  file-a\n{'B' * 64} *file-b\ngarbage line\n")
        self.assertEqual(sums, {"file-a": h, "file-b": "b" * 64})

    def test_refuses_unconfigured_repo(self):
        with self.assertRaisesRegex(RuntimeError, "not configured"):
            install_core.install_download("<your-username>/cartographer", "1.2.0")

    def test_refuses_http(self):
        with self.assertRaisesRegex(RuntimeError, "non-HTTPS"):
            install_core.fetch("http://example.com/x")

    def test_checksum_mismatch_is_rejected(self):
        payload = b"not the real binary"
        name = install_core.asset_name("1.2.0", "x86_64-unknown-linux-musl")
        sums = f"{'0' * 64}  {name}\n".encode()

        def fake_fetch(url, limit=None):
            return sums if url.endswith("SHA256SUMS") else payload

        with mock.patch.object(install_core, "detect_target", return_value="x86_64-unknown-linux-musl"), \
                mock.patch.object(install_core, "fetch", side_effect=fake_fetch), \
                mock.patch.object(install_core, "place", side_effect=AssertionError("must not install")):
            with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
                install_core.install_download("owner/repo", "1.2.0")

    def test_missing_from_sums_is_rejected(self):
        def fake_fetch(url, limit=None):
            return b"" if url.endswith("SHA256SUMS") else b"bin"

        with mock.patch.object(install_core, "detect_target", return_value="aarch64-apple-darwin"), \
                mock.patch.object(install_core, "fetch", side_effect=fake_fetch):
            with self.assertRaisesRegex(RuntimeError, "not listed"):
                install_core.install_download("owner/repo", "1.2.0")

    def test_good_checksum_reaches_place(self):
        payload = b"binary-bytes"
        name = install_core.asset_name("1.2.0", "x86_64-unknown-linux-musl")
        sums = f"{hashlib.sha256(payload).hexdigest()}  {name}\n".encode()

        def fake_fetch(url, limit=None):
            return sums if url.endswith("SHA256SUMS") else payload

        seen = {}

        def fake_place(tmp):
            seen["data"] = Path(tmp).read_bytes()
            return Path("dest"), "1.2.0"

        with mock.patch.object(install_core, "detect_target", return_value="x86_64-unknown-linux-musl"), \
                mock.patch.object(install_core, "fetch", side_effect=fake_fetch), \
                mock.patch.object(install_core, "place", side_effect=fake_place):
            install_core.install_download("owner/repo", "1.2.0")
        self.assertEqual(seen["data"], payload)
        leftovers = [p for p in install_core.BIN_DIR.glob(".core-*")] if install_core.BIN_DIR.exists() else []
        self.assertEqual(leftovers, [])

    def test_place_rejects_non_binary(self):
        import tempfile
        fd, tmp = tempfile.mkstemp()
        os.write(fd, b"not executable")
        os.close(fd)
        try:
            with self.assertRaises(RuntimeError):
                install_core.place(tmp)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)


if __name__ == "__main__":
    unittest.main()
