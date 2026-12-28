# SPDX-License-Identifier: GPL-2.0-or-later
"""Check package releases and the COPR job against the discovered packages."""

from pathlib import Path
import re
import subprocess


def version(spec, path):
    # Read literal tags without running RPM macros from a pull request.
    versions = re.findall(r"^Version:[ \t]+([a-zA-Z0-9._+~^]+)[ \t]*$", spec, re.M)
    releases = re.findall(r"^Release:[ \t]+([a-zA-Z0-9._+~^]+)(?:%\{\?dist\})?[ \t]*$", spec, re.M)
    if len(versions) != 1 or len(releases) != 1 or re.search(r"^Epoch:", spec, re.M | re.I):
        raise ValueError(f"{path}: expected literal Version and Release tags without Epoch")
    return "0", versions[0], releases[0]


def check_releases(root, base):
    import rpm
    from scripts.ci.packages import discover

    if not re.fullmatch("[0-9a-f]{40}", base):
        raise ValueError("Missing PR base for the RPM release check")
    diff = subprocess.check_output(
        ["git", "diff", "--no-renames", "--name-status", "-z", base, "HEAD", "--", "packages", "scripts/build"],
        cwd=root, text=True,
    ).split("\0")[:-1]
    changes = dict(zip(diff[1::2], diff[::2], strict=True))
    if not changes:
        return
    stale = []
    for package in discover(root):
        directory = f'packages/{package["id"]}'
        spec = f'{directory}/{package["spec"]}'
        if changes.get(spec) == "A":
            continue
        current = (root / spec).read_text()
        shared = re.findall(r"^(?:Source|Patch)\d*:[ \t]+([^/\s]+)[ \t]*$", current, re.M)
        if (spec not in changes and not any(path.startswith(f"{directory}/src/") for path in changes)
                and not any(f"scripts/build/{name}" in changes for name in shared)):
            continue
        old = subprocess.check_output(["git", "show", f"{base}:{spec}"], cwd=root, text=True)
        if rpm.labelCompare(version(current, spec), version(old, spec)) <= 0:
            stale.append(spec)
    if stale:
        raise ValueError("Package inputs changed. Increase Version or Release in " + ", ".join(stale))


def plan(jobs, packages):
    if not isinstance(jobs, list) or len(jobs) != 1 or not isinstance(jobs[0], dict):
        raise ValueError("Expected one COPR job in .packit.yaml")
    job = jobs[0]
    if (job.get("job"), job.get("trigger"), job.get("branch")) != ("copr_build", "ignore", "main"):
        raise ValueError("Expected direct COPR publication from main")

    # A Packit edit alone must not redirect the publishing credential.
    if (job.get("owner"), job.get("project"), job.get("targets")) != (
        "ludohirst", "macbook12-extras-testing", ["fedora-45-x86_64"]
    ):
        raise ValueError("Unapproved COPR destination")
    names = job.get("packages")
    if not isinstance(names, list) or not names:
        raise ValueError("Explicitly select at least one package for publication")
    inventory = {p["id"]: p for p in packages}
    selected = {}
    for name in names:
        if not isinstance(name, str) or name not in inventory or name in selected:
            raise ValueError(f"Expected a unique registered package, got {name!r}")
        package = inventory[name]
        selected[name] = {"source": Path(package["spec"]).stem, "arch": package["arch"],
                          "install": package["binaries"]}
    return {"project": f'{job["owner"]}/{job["project"]}', "chroot": job["targets"][0],
            "packages": selected}
