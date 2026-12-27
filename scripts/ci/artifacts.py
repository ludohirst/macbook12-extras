# SPDX-License-Identifier: GPL-2.0-or-later
"""Bind tested source and binary RPMs to their packaging commit and build inputs."""

import hashlib
import json
import os
from pathlib import Path
import re

from scripts.ci.fingerprint import artifact_name


def artifact_files(inputs, sources):
    package = inputs["package"]
    source = package["spec"].removesuffix(".spec")
    srpm, = sources
    match = re.fullmatch(rf"srpm/{re.escape(source)}-([\w.+~^]+-[\w.+~^]+)\.src\.rpm", srpm, re.ASCII)
    if not match:
        raise ValueError("Unexpected source RPM name")
    version_release = match[1]
    arch = package["arch"]
    files = {srpm, "inputs.json", "source.sha256"}
    files.update(f"mock-rpms/{name}-{version_release}.{arch}.rpm" for name in package["binaries"])
    if inputs["kernels"]:
        files.add("kernels.txt")
        for kernel in inputs["kernels"]:
            subdir = f"{kernel}/" if package["kernel_build"] == "per-kernel" else ""
            rpm = f"kmod-{package['kmod']}-{kernel}-{version_release}.x86_64.rpm"
            files.update((f"mock-kmods/{subdir}{rpm}", f"verification-kmod/{rpm}"))
    return files


def manifest(directory, inputs, repo, run, commit):
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Invalid build commit")
    if json.loads((directory / "inputs.json").read_bytes()) != inputs:
        raise ValueError("Unexpected build inputs")
    if inputs["kernels"] and (directory / "kernels.txt").read_text().splitlines() != inputs["kernels"]:
        raise ValueError("Unexpected kernel pair")
    sources = [f"srpm/{p.name}" for p in (directory / "srpm").glob("*.src.rpm")]
    files = {}
    for name in sorted(artifact_files(inputs, sources)):
        path = directory / name
        if path.resolve() != path.absolute() or not path.is_file() or not path.stat().st_size:
            raise ValueError(f"Missing or unsafe artifact file {name}")
        with path.open("rb") as stream:
            files[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"repository": repo, "run": run, "commit": commit, "artifact": artifact_name(inputs),
            "srpm": sources[0], "sha256": files}


def record(directory, env):
    data = json.loads((directory / "inputs.json").read_bytes())
    result = manifest(directory, data, env["GITHUB_REPOSITORY"], int(env["GITHUB_RUN_ID"]), env["GITHUB_SHA"])
    # Compare with the digest taken immediately before mock rebuilt the SRPM.
    tested = (directory / "tested-srpm.sha256").read_text().split()
    if tested != [result["sha256"][result["srpm"]], "/ci-output/" + result["srpm"]]:
        raise ValueError("Tested source RPM changed")
    (directory / "manifest.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    record(Path("dist/ci"), os.environ)
