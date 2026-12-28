# SPDX-License-Identifier: GPL-2.0-or-later
"""Pass only source pins between the preview and the trusted PR checkout."""

import argparse
import json
import os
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


def paths(driver):
    directory = Path("packages") / driver
    return directory / "src/sources.lock", directory / f"macbook12-{driver}-kmod.spec"


def read_pins(driver, lock):
    _, rows, pattern = DRIVERS[driver]
    lines = lock.splitlines()
    try:
        pins = " ".join(lines[i].split("=", 1)[-1].split()[0] for i in rows)
    except IndexError:
        raise SystemExit("Incomplete source lock") from None
    if not re.fullmatch(pattern, pins):
        raise SystemExit("Unexpected source lock format")
    return pins


def update(driver, lock, spec, pins):
    _, rows, pattern = DRIVERS[driver]
    lines = lock.splitlines(keepends=True)
    current = read_pins(driver, lock).split()
    if not re.fullmatch(pattern, pins):
        raise SystemExit("Invalid source pins")
    new = pins.split()
    if driver == "wifi" and kernel_version(new[0]) <= kernel_version(current[0]):
        raise SystemExit("Expected a newer Fedora kernel")
    for row, old, value in zip(rows, current, new, strict=True):
        if old == value:
            raise SystemExit("Expected a new revision and new source digests")
        lines[row] = lines[row].replace(old, value)

    updated, count = re.subn(
        r"^(Release:[ \t]+)([1-9][0-9]*)(?=%\{\?dist\}$)",
        lambda match: match[1] + str(int(match[2]) + 1), spec, flags=re.MULTILINE,
    )
    if count != 1:
        raise SystemExit("Expected one numeric RPM release")
    return "".join(lines), updated


def git(*args):
    return subprocess.check_output(["git", *args]).decode()


def verify_pr(event):
    bot = "lh-mac12-upstream-driver[bot]"
    repo = "ludohirst/macbook12-extras"
    pr = event["pull_request"]
    base, head = pr["base"], pr["head"]
    driver = head["ref"].removeprefix("automation/upstream-")
    if not (event["sender"]["login"] == pr["user"]["login"] == bot
            and head["repo"]["full_name"] == base["repo"]["full_name"] == repo
            and base["ref"] == "main" and driver in DRIVERS
            and head["ref"] == f"automation/upstream-{driver}"):
        raise SystemExit("Unexpected upstream PR author, sender or branch")

    base, head = base["sha"], head["sha"]
    if not all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in (base, head)):
        raise SystemExit("Invalid PR commit")
    # A shallow checkout hides the head's parents from git log.
    headers = git("cat-file", "commit", head).split("\n\n", 1)[0].splitlines()
    if [line for line in headers if line.startswith("parent ")] != [f"parent {base}"]:
        raise SystemExit("Expected a single upstream commit on the current main")

    files = paths(driver)
    changes = git("diff", "--raw", "--no-renames", base, head).splitlines()
    if (any(not line.startswith(":100644 100644 ") for line in changes)
            or {line.split("\t")[1] for line in changes} != set(map(str, files))):
        raise SystemExit("Expected changes only to the driver lock and spec")
    original = [git("cat-file", "blob", f"{base}:{path}") for path in files]
    proposed = tuple(git("cat-file", "blob", f"{head}:{path}") for path in files)
    if proposed != update(driver, *original, read_pins(driver, proposed[0])):
        raise SystemExit("Unexpected changes outside the source pins and release bump")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("read", "apply", "verify-pr"))
    parser.add_argument("driver", choices=DRIVERS, nargs="?")
    parser.add_argument("pins", nargs="?")
    args = parser.parse_args()
    if args.operation == "verify-pr":
        if args.driver is not None:
            parser.error("verify-pr takes no arguments")
        return verify_pr(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text()))
    if not args.driver or (args.operation == "apply") != (args.pins is not None):
        parser.error("read requires a driver and apply also requires a pin string")

    lock, spec = paths(args.driver)
    if lock.is_symlink() or spec.is_symlink():
        parser.error("Expected a regular lock and spec")
    check = DRIVERS[args.driver][0]
    subprocess.run([f"scripts/upstream/{check}", "check"], check=True, stdout=subprocess.DEVNULL)
    if args.operation == "read":
        print(read_pins(args.driver, lock.read_text()))
        return
    new_lock, new_spec = update(args.driver, lock.read_text(), spec.read_text(), args.pins)
    spec.write_text(new_spec)
    lock.write_text(new_lock)


if __name__ == "__main__":
    main()
