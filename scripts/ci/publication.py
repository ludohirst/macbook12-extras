# SPDX-License-Identifier: GPL-2.0-or-later
"""Validate the COPR job against the packages discovered for this run."""

from pathlib import Path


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
