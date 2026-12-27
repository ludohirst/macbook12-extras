# SPDX-License-Identifier: GPL-2.0-or-later
"""Pass only source pins between the preview and the trusted PR checkout."""

import argparse
from pathlib import Path
import re
import subprocess

SHA256 = r"[0-9a-f]{64}"
KERNEL = r"[0-9]+\.[0-9]+(?:\.[0-9]+)?-[0-9]+(?:\.[0-9]+)*\.fc45\.x86_64"
DRIVERS = {
    "audio": ("audio-sources.sh", (0, 3), r"[0-9a-f]{40} " + SHA256),
    "wifi": ("wifi.sh", (0, 1, 2), f"{KERNEL} {SHA256} {SHA256}"),
}


def kernel_version(kernel):
    version, release = kernel.removesuffix(".fc45.x86_64").split("-")
    return tuple(map(int, version.split("."))), tuple(map(int, release.split(".")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("read", "apply"))
    parser.add_argument("driver", choices=DRIVERS)
    parser.add_argument("pins", nargs="?")
    args = parser.parse_args()
    if (args.operation == "apply") != (args.pins is not None):
        parser.error("Only apply requires a pin string")

    directory = Path("packages") / args.driver
    lock = directory / "src/sources.lock"
    spec = directory / f"macbook12-{args.driver}-kmod.spec"
    if lock.is_symlink() or spec.is_symlink():
        parser.error("Expected a regular lock and spec")
    check, rows, pattern = DRIVERS[args.driver]
    subprocess.run([f"scripts/upstream/{check}", "check"], check=True, stdout=subprocess.DEVNULL)
    lines = lock.read_text().splitlines(keepends=True)
    current = [lines[i].split("=", 1)[-1].split()[0] for i in rows]
    if not re.fullmatch(pattern, " ".join(current)):
        parser.error("Unexpected source lock format")
    if args.operation == "read":
        print(" ".join(current))
        return

    if not re.fullmatch(pattern, args.pins):
        parser.error("Invalid source pins")
    new = args.pins.split()
    if args.driver == "wifi" and kernel_version(new[0]) <= kernel_version(current[0]):
        parser.error("Expected a newer Fedora kernel")
    for row, old, value in zip(rows, current, new, strict=True):
        if old == value:
            parser.error("Expected a new revision and new source digests")
        lines[row] = lines[row].replace(old, value)

    updated, count = re.subn(
        r"^(Release:[ \t]+)([1-9][0-9]*)(?=%\{\?dist\}$)",
        lambda match: match[1] + str(int(match[2]) + 1), spec.read_text(), flags=re.MULTILINE,
    )
    if count != 1:
        parser.error("Expected one numeric RPM release")
    spec.write_text(updated)
    lock.write_text("".join(lines))


if __name__ == "__main__":
    main()
