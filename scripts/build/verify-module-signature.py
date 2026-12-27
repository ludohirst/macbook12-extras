#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Verify a Linux module's detached CMS signature with one pinned certificate."""

import argparse
import gzip
import lzma
import struct
import subprocess
import tempfile
from pathlib import Path

# Linux include/uapi/linux/module_signature.h, as written by scripts/sign-file.
MARKER = b"~Module signature appended~\n"
DESCRIPTOR = struct.Struct(">8sI")
PKCS7 = bytes([0, 0, 2, 0, 0, 0, 0, 0])


def module_bytes(path):
    if path.suffix == ".xz":
        return lzma.decompress(path.read_bytes())
    if path.suffix == ".gz":
        return gzip.decompress(path.read_bytes())
    if path.suffix == ".zst":
        return subprocess.check_output(["zstd", "-qdc", "--", path])
    return path.read_bytes()


def verify(path, certificate):
    data = module_bytes(path)
    end = len(data) - len(MARKER) - DESCRIPTOR.size
    if end <= 0 or not data.endswith(MARKER):
        raise ValueError("missing Linux module signature")
    fields, size = DESCRIPTOR.unpack_from(data, end)
    if fields != PKCS7 or not 0 < size < end:
        raise ValueError("invalid module signature descriptor")
    with tempfile.TemporaryDirectory() as work:
        payload = Path(work) / "unsigned.ko"
        payload.write_bytes(data[:end - size])
        # The local self-signed certificate is the only allowed signer. Skip
        # PKI chain validation, but require the signature over the actual bytes.
        subprocess.run(
            ["openssl", "cms", "-verify", "-binary", "-inform", "DER",
             "-content", payload, "-nointern", "-certfile", certificate,
             "-noverify", "-out", "/dev/null"],
            input=data[end - size:end], check=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("module", type=Path)
    parser.add_argument("certificate", type=Path, help="Pinned akmods public certificate in PEM format")
    args = parser.parse_args()
    try:
        verify(args.module, args.certificate)
    except (OSError, ValueError, EOFError, lzma.LZMAError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Module signature check failed for {args.module}: {exc}") from exc
    print(f"Verified akmods signature on {args.module}")
