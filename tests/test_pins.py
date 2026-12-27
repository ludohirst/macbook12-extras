# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


class SourcePins(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for path in ("scripts/upstream", "packages/audio", "packages/wifi"):
            shutil.copytree(path, self.root / path)
        (self.root / "scripts/build").mkdir()
        shutil.copy("scripts/build/target.sh", self.root / "scripts/build")
        lock = self.root / "packages/wifi/src/sources.lock"
        lock.write_text("# kernel_release=7.3.9-300.fc45.x86_64\n" + lock.read_text().split("\n", 1)[1])

    def pins(self, *args, reject=False):
        result = subprocess.run([sys.executable, "scripts/upstream/pins.py", *args],
                                cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, not reject, result.stderr)
        return result.stdout

    def test_only_driver_pins_and_release_change(self):
        for driver, proposed in (("audio", ["a" * 40, "b" * 64]),
                                 ("wifi", ["7.3.10-300.fc45.x86_64", "b" * 64, "c" * 64])):
            with self.subTest(driver=driver):
                directory = self.root / "packages" / driver
                spec = directory / f"macbook12-{driver}-kmod.spec"
                lock = directory / "src/sources.lock"
                original = spec.read_text()
                release = re.search(r"^Release:\s+([0-9]+)", original, re.M)[1]
                expected = lock.read_text().splitlines()
                if driver == "audio":
                    expected[0] = f"# driver_commit={proposed[0]}"
                    expected[3] = f"{proposed[1]}  driver.tar.gz"
                else:
                    expected[0] = f"# kernel_release={proposed[0]}"
                    expected[1] = f"# srpm_sha256={proposed[1]}"
                    expected[2] = f"{proposed[2]}  brcmfmac.tar.xz"

                self.pins("apply", driver, " ".join(proposed))
                self.assertEqual(self.pins("read", driver), " ".join(proposed) + "\n")
                self.assertEqual(lock.read_text(), "\n".join(expected) + "\n")
                bumped = original.replace(release + "%{?dist}", str(int(release) + 1) + "%{?dist}")
                self.assertEqual(spec.read_text(), bumped)

    def test_rejected_updates_leave_package_unchanged(self):
        audio = self.pins("read", "audio").strip()
        wifi = self.pins("read", "wifi").strip()
        original = {p: p.read_bytes() for p in (self.root / "packages").rglob("*") if p.is_file()}
        for driver, value in (
            ("audio", audio), ("audio", audio.split()[0] + " " + "a" * 64),
            ("audio", "c" * 40 + " " + "d" * 64 + "\nextra=output"),
            ("audio", "a" * 40 + " " + "b" * 63), ("audio", wifi),
            ("wifi", "7.3.8-301.fc45.x86_64 " + "a" * 64 + " " + "b" * 64),
            ("wifi", "7.3.10-300.fc46.x86_64 " + "a" * 64 + " " + "b" * 64),
        ):
            with self.subTest(driver=driver, value=value):
                self.pins("apply", driver, value, reject=True)
                for path, content in original.items():
                    self.assertEqual(path.read_bytes(), content)

    def test_reject_invalid_lock_and_release(self):
        directory = self.root / "packages/audio"
        lock = directory / "src/sources.lock"
        original = lock.read_text()
        spec = directory / "macbook12-audio-kmod.spec"
        spec.write_text("Release: %autorelease\n")
        self.pins("apply", "audio", "a" * 40 + " " + "b" * 64, reject=True)
        self.assertEqual(lock.read_text(), original)
        lock.write_text(original + "unexpected\n")
        self.pins("read", "audio", reject=True)
