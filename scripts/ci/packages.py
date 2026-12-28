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


def is_driver(name, config):
    identifier(name)
    if (not isinstance(config, dict) or set(config) - {"paths", "downstream_package_name", "env"}
            or config.get("paths") != [f"packages/{name}"]):
        raise ValueError(f"{name}: expected a single Packit path packages/{name}")
    return identifier(config.get("downstream_package_name")).endswith("-kmod")


def describe(root, name, config):
    driver = is_driver(name, config)
    directory = root / "packages" / name
    specs = list(directory.glob("*.spec"))
    if len(specs) != 1 or not specs[0].is_file() or specs[0].is_symlink():
        raise ValueError(f"{name}: expected exactly one regular .spec file")
    spec = specs[0]
    identifier(spec.stem)
    if config["downstream_package_name"] != spec.stem:
        raise ValueError(f"{name}: Packit must select packages/{name}/{spec.name}")
    if not (directory / "src").is_dir():
        raise ValueError(f"{name}: missing src directory")
    tests = root / "tests" / name
    required = [tests / "build-target.sh"]
    if driver:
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


def integration_dependencies(root):
    dependencies = set()
    for name, config in packit_config(root)["packages"].items():
        driver = is_driver(name, config)
        path = root / "tests" / name / "dependencies.txt"
        if path.resolve() != path.absolute():
            raise ValueError(f"Unexpected symlink in {path}")
        if driver:
            dependencies.update(("akmods", "kmod", "kmodtool", "gcc", "make", "elfutils-libelf-devel", "patch"))
            if not path.exists():
                continue
        if not path.is_file():
            raise ValueError(f"Missing dependency list: {path}")
        dependencies.update(path.read_text().split())
    return sorted(dependencies)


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
    if __package__:
        from .publication import plan
    else:
        from publication import plan
    return plan(packit_config(root).get("jobs"), packages)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--ids", action="store_true", help="List one package ID per line")
    group.add_argument("--lookup", metavar="ID", help="Print build parameters for ID")
    group.add_argument("--integration", action="store_true", help="Print expected RPMs for installation")
    group.add_argument("--integration-dependencies", action="store_true", help="List dependencies for the test image")
    group.add_argument("--publish", action="store_true", help="Show the validated COPR destination and packages")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    try:
        if args.integration_dependencies:
            for dependency in integration_dependencies(root):
                print(dependency)
            raise SystemExit(0)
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
