# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import tempfile
import unittest

import yaml

from scripts.ci.packages import discover, publication


class ManifestTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.packages = {}
        self.first = self.add("first", "driver-first-kmod", MODULE_NAME="codec")
        self.job = yaml.safe_load(Path(".packit.yaml").read_text())["jobs"][0] | {"packages": ["first"]}

    def add(self, name, spec, **env):
        self.packages[name] = {"paths": [f"packages/{name}"], "downstream_package_name": spec}
        directory = self.root / "packages" / name
        (directory / "src").mkdir(parents=True)
        path = directory / f"{spec}.spec"
        path.touch()
        tests = self.root / "tests" / name
        tests.mkdir(parents=True)
        (tests / "build-target.sh").touch()
        if env:
            self.packages[name]["env"] = env
            (directory / "src/sources.lock").touch()
        else:
            (tests / "dependencies.txt").touch()
            (tests / "install.sh").touch()
        return path

    def matrix(self, jobs=None):
        (self.root / ".packit.yaml").write_text(yaml.safe_dump({"packages": self.packages, "jobs": jobs or []}))
        return discover(self.root)

    def test_publication_requires_explicit_package_selection(self):
        self.add("second", "network-kmod", MODULE_NAME="wifi")
        self.add("camera", "sensor-kmod", MODULE_NAME="sensor")
        self.add("fix", "profiles").write_text("BuildArch: noarch\n%files -n one\n%files -n two\n%files -n three\n")
        ids = ["second", "first"]
        for names in (ids, ids + ["camera", "fix"]):
            packages = self.matrix([self.job | {"packages": names}])
            plan = publication(self.root, packages)
            self.assertEqual(list(plan["packages"]), names)
        self.assertEqual(plan["packages"]["camera"], {
            "source": "sensor-kmod", "arch": "x86_64", "install": ["akmod-sensor", "sensor", "kmod-sensor"]})
        self.assertEqual(plan["packages"]["fix"], {
            "source": "profiles", "arch": "noarch", "install": ["one", "two", "three"]})

    def test_invalid_publication(self):
        self.add("fix", "profiles").write_text("%files\n")
        invalid = [[], [self.job, self.job], [None]]
        for key, values in {
            "packages": [None, [], "first", ["first", "first"], ["unknown"], ["first", "missing"], [{}]],
            "job": ["tests"], "branch": ["dev"], "trigger": ["commit"],
            "owner": ["other"], "project": ["macbook12-extras"],
            "targets": [["fedora-45-x86_64", "other"], ["fedora-44-x86_64"]],
        }.items():
            invalid.extend([[self.job | {key: value}] for value in values])
        for jobs in invalid:
            with self.subTest(jobs=jobs), self.assertRaises(ValueError):
                publication(self.root, self.matrix(jobs))

    def test_duplicate_manifest_keys(self):
        self.matrix([self.job])
        with (self.root / ".packit.yaml").open("a") as config:
            config.write("jobs: []\n")
        with self.assertRaisesRegex(ValueError, "Duplicate key"):
            discover(self.root)

    def test_independent_drivers(self):
        self.add("second", "network-kmod", MODULE_NAME="wifi", KERNEL_BUILD="per-kernel")
        first, second = self.matrix()
        self.assertEqual(first, {"id": "first", "type": "akmod", "spec": "driver-first-kmod.spec",
                                 "module": "codec", "kernel_build": "combined", "kmod": "driver-first",
                                 "arch": "x86_64", "binaries": ["akmod-driver-first", "driver-first", "kmod-driver-first"]})
        self.assertEqual(second["kernel_build"], "per-kernel")
        self.assertEqual(second["kmod"], "network")

    def test_regular_rpm(self):
        spec = self.add("second", "profiles")
        spec.write_text("BuildArch: noarch\n%files -n one\n%files -n two\n")
        self.assertEqual(self.matrix()[1], {"id": "second", "type": "rpm", "spec": "profiles.spec",
                                           "arch": "noarch", "binaries": ["one", "two"]})
        spec.write_text("%files\n")
        self.assertEqual(self.matrix()[1]["binaries"], ["profiles"])
        self.assertEqual(self.matrix()[1]["arch"], "x86_64")
        (self.root / "tests/second/install.sh").unlink()
        with self.assertRaisesRegex(ValueError, "install.sh"):
            self.matrix()

    def test_unsupported_or_unsafe_declarations(self):
        spec = self.add("second", "profiles")
        for line in ("", "BuildArch: aarch64\n%files", "%files -n ../bad", "%files -n %{name}",
                     "%files sub", "%files -n $(touch bad)", "%files -n one\n%files -n one",
                     "%files -n akmod-driver-first"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                spec.write_text(line)
                self.matrix()

    def test_single_safe_spec(self):
        extra = self.first.with_name("another.spec")
        extra.touch()
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.matrix()
        self.first.unlink()
        self.packages["first"]["downstream_package_name"] = "another"
        with self.assertRaisesRegex(ValueError, "-kmod.spec"):
            self.matrix()
        extra.unlink()
        with self.assertRaisesRegex(ValueError, "exactly one"):
            self.matrix()
        self.first.with_name("unsafe name-kmod.spec").touch()
        self.packages["first"]["downstream_package_name"] = "unsafe name-kmod"
        with self.assertRaisesRegex(ValueError, "identifier"):
            self.matrix()

    def test_packit_paths_and_spec_must_match(self):
        config = self.packages["first"]
        for override in ({"paths": ["packages/other"]}, {"paths": ["packages/first", "."]},
                         {"downstream_package_name": "other-kmod"}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.packages["first"] = config | override
                self.matrix()

    def test_invalid_fields(self):
        config = self.packages["first"]
        for override in ({"type": "noarch"}, {"install": ["foo"]}, {"env": {}},
                         {"env": {"MODULE_NAME": "../x"}}, {"env": {"MODULE_NAME": "x", "kmod": "foo"}},
                         {"env": {"MODULE_NAME": "x", "KERNEL_BUILD": "first-only"}}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.packages["first"] = config | override
                self.matrix()

    def test_unsafe_package_path(self):
        self.packages["../first"] = self.packages.pop("first")
        with self.assertRaisesRegex(ValueError, "identifier"):
            self.matrix()

    def test_linked_spec(self):
        self.first.unlink()
        self.first.symlink_to(self.root / ".packit.yaml")
        with self.assertRaisesRegex(ValueError, "regular"):
            self.matrix()

    def test_unregistered_directory(self):
        (self.root / "packages" / "unregistered").mkdir()
        with self.assertRaisesRegex(ValueError, "Unregistered"):
            self.matrix()

    def test_missing_lock(self):
        (self.first.parent / "src/sources.lock").unlink()
        with self.assertRaisesRegex(ValueError, "sources.lock"):
            self.matrix()

    def test_empty_matrix(self):
        self.packages.clear()
        with self.assertRaisesRegex(ValueError, "At least one"):
            self.matrix()
