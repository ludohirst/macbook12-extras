#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Resolve the Packit inventory for builds, installation and COPR testing."""

import argparse
import json
import re
from pathlib import Path

import yaml


class PackitLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        values = super().construct_mapping(node, deep=deep)
        if len(values) != len(node.value):
            raise ValueError("Duplicate key in .packit.yaml")
        return values


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", value):
        raise ValueError(f"Invalid package or module identifier: {value!r}")
    return value


def rpm_outputs(spec):
    """Read literal declarations only. Never expand spec macros on the CI host."""
    arch = "x86_64"
    names = []
    for line in spec.read_text().splitlines():
        match line.split():
            case ["BuildArch:", value] if value in ("noarch", "x86_64"):
                arch = value
            case ["%files"]:
                names.append(spec.stem)
            case ["%files", "-n", name]:
                names.append(identifier(name))
            case ["BuildArch:" | "%files", *_]:
                raise ValueError(f"{spec}: unsupported declaration: {line}")
    if not names:
        raise ValueError(f"{spec}: expected %files or %files -n NAME")
    return {"arch": arch, "binaries": names}


def describe(root, name, config):
    directory = root / "packages" / identifier(name)
    specs = list(directory.glob("*.spec"))
    if len(specs) != 1 or not specs[0].is_file() or specs[0].is_symlink():
        raise ValueError(f"{name}: expected exactly one regular .spec file")
    spec = specs[0]
    identifier(spec.stem)
    if (not isinstance(config, dict) or set(config) - {"paths", "downstream_package_name", "env"}
            or config.get("paths") != [f"packages/{name}"]
            or config.get("downstream_package_name") != spec.stem):
        raise ValueError(f"{name}: Packit must select packages/{name}/{spec.name}")
    if not (directory / "src").is_dir():
        raise ValueError(f"{name}: missing src directory")
    tests = root / "tests" / name
    required = [tests / "build-target.sh"]
    if spec.stem.endswith("-kmod"):
        env = config.get("env")
        if not isinstance(env, dict) or set(env) - {"KERNEL_BUILD"} != {"MODULE_NAME"}:
            raise ValueError(f"{name}: expected MODULE_NAME and optional KERNEL_BUILD in env")
        mode = env.get("KERNEL_BUILD", "combined")
        if mode not in ("combined", "per-kernel"):
            raise ValueError(f"{name}: kernel_build must be combined or per-kernel")
        base = identifier(spec.stem.removesuffix("-kmod"))
        details = {"type": "akmod", "kmod": base, "module": identifier(env["MODULE_NAME"]), "kernel_build": mode,
                   "arch": "x86_64", "binaries": [f"akmod-{base}", base, f"kmod-{base}"]}
        required.append(directory / "src/sources.lock")
    else:
        if "env" in config:
            raise ValueError(f"{name}: driver settings require a -kmod.spec")
        details = {"type": "rpm", **rpm_outputs(spec)}
        required.extend([tests / "dependencies.txt", tests / "install.sh"])
    for path in required:
        if not path.is_file():
            raise ValueError(f"{name}: missing {path}")
    return {"id": name, "spec": spec.name, **details}


def packit_config(root):
    config = yaml.load((root / ".packit.yaml").read_text(), Loader=PackitLoader)
    if not isinstance(config, dict) or not isinstance(config.get("packages"), dict) or not config["packages"]:
        raise ValueError("At least one package is required in .packit.yaml")
    return config


def discover(root):
    packages = packit_config(root)["packages"]
    matrix = [describe(root, name, config) for name, config in packages.items()]
    outputs = [rpm for package in matrix for rpm in package["binaries"]]
    if len(outputs) != len(set(outputs)):
        raise ValueError("Found duplicate RPM names")
    unregistered = {p.name for p in (root / "packages").iterdir() if p.is_dir()} - packages.keys()
    if unregistered:
        raise ValueError(f"Unregistered package directories: {sorted(unregistered)}")
    return matrix


def publication(root, packages):
    jobs = packit_config(root).get("jobs")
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
    drivers = {p["id"]: p for p in packages if p["type"] == "akmod"}
    selected = {}
    for name in names:
        if identifier(name) not in drivers or name in selected:
            raise ValueError(f"Expected a unique registered akmod, got {name!r}")
        package = drivers[name]
        selected[name] = {"source": Path(package["spec"]).stem, "arch": package["arch"],
                          "install": package["binaries"][:2]}
    return {"project": f'{job["owner"]}/{job["project"]}', "chroot": job["targets"][0],
            "packages": selected}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--ids", action="store_true", help="List one package ID per line")
    group.add_argument("--lookup", metavar="ID", help="Print build parameters for ID")
    group.add_argument("--integration", action="store_true", help="Print expected RPMs for installation")
    group.add_argument("--publish", action="store_true", help="Show the validated COPR destination and packages")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    try:
        packages = discover(root)
        if args.publish:
            packages = publication(root, packages)
    except (OSError, ValueError, yaml.YAMLError) as error:
        raise SystemExit(f"Package discovery failed: {error}") from error
    if args.lookup is not None:
        package = next((p for p in packages if p["id"] == args.lookup), None)
        if not package:
            parser.error(f"Unknown package ID: {args.lookup}")
        print(*(package[k] for k in ("type", "spec", "kmod", "module", "kernel_build") if k in package))
    elif args.integration:
        for package in packages:
            print(package["id"], package["type"], package["arch"], *package["binaries"])
    elif args.ids:
        for package in packages:
            print(package["id"])
    else:
        print(json.dumps(packages, indent=2 if args.publish else None))
