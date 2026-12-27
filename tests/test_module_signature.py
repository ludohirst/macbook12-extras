# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline regression checks using temporary OpenSSL keys and real CMS signatures."""

import gzip
import lzma
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

VERIFIER = Path(__file__).resolve().parents[1] / "scripts/build/verify-module-signature.py"
CONTENT = b"fixture\x00module\nwith binary bytes\xff\r\n"
MARKER = b"~Module signature appended~\n"


class ModuleSignatureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.root = Path(folder.name)
        cls.pin = cls.root / "expected.crt"
        cls.signed = cls.sign("expected", "-nocerts")
        # A different key with the same name and a certificate embedded in CMS.
        cls.other = cls.sign("other")

    @classmethod
    def sign(cls, name, *flags):
        key = cls.root / (name + ".key")
        cert = cls.root / (name + ".crt")
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
             "-days", "1", "-subj", "/CN=akmods fixture", "-keyout", key, "-out", cert],
            capture_output=True, check=True,
        )
        signature = subprocess.check_output(
            ["openssl", "cms", "-sign", "-binary", "-noattr", "-outform", "DER",
             "-signer", cert, "-inkey", key, *flags],
            input=CONTENT,
        )
        descriptor = struct.pack(">5B3xI", 0, 0, 2, 0, 0, len(signature))
        return CONTENT + signature + descriptor + MARKER

    def check_module(self, data, valid, extension=""):
        path = self.root / ("fixture.ko" + extension)
        path.write_bytes(data)
        result = subprocess.run([VERIFIER, path, self.pin], capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, valid, result.stderr)
        if not valid:
            self.assertIn("Module signature check failed", result.stderr)

    def test_expected_signature(self):
        self.check_module(self.signed, True)
        self.check_module(lzma.compress(self.signed), True, ".xz")
        self.check_module(gzip.compress(self.signed), True, ".gz")

    def test_reject_other_signer_with_same_name(self):
        self.check_module(self.other, False)

    def test_reject_modified_module(self):
        self.check_module(lzma.compress(b"x" + self.signed[1:]), False, ".xz")

    def test_reject_missing_or_malformed_signature(self):
        self.check_module(CONTENT, False)
        self.check_module(CONTENT + bytes(12) + MARKER, False)
        self.check_module(self.signed[:-len(MARKER) - 4] + b"\xff" * 4 + MARKER, False)
