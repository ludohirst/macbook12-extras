# SPDX-License-Identifier: GPL-2.0-or-later
import json
import os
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

    def test_verify_app_pr_against_base(self):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.root), "GIT_CONFIG_NOSYSTEM": "1",
               "GITHUB_EVENT_PATH": str(self.root / "event.json")}

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=self.root, env=env, text=True).strip()

        def commit(*parents):
            git("add", "packages", "scripts")
            return git("commit-tree", git("write-tree"), "-m", "fixture", *parents)

        git("init", "-q", "-b", "main")
        git("config", "user.name", "Fixture")
        git("config", "user.email", "fixture@example.com")
        base = commit()
        bot = "lh-mac12-upstream-driver[bot]"
        repo = {"full_name": "ludohirst/macbook12-extras"}
        event = {"sender": {"login": bot}, "pull_request": {
            "user": {"login": bot}, "base": {"repo": repo, "ref": "main", "sha": base},
            "head": {"repo": repo, "ref": "automation/upstream-audio"},
        }}
        head = event["pull_request"]["head"]

        def verify(sha, reject=False):
            head["sha"] = sha
            Path(env["GITHUB_EVENT_PATH"]).write_text(json.dumps(event))
            result = subprocess.run([sys.executable, "-I", "-", "verify-pr"],
                                    input=git("show", f"{base}:scripts/upstream/pins.py"),
                                    cwd=self.root, env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode == 0, not reject, result.stderr)

        self.pins("apply", "audio", "a" * 40 + " " + "b" * 64)
        good = commit("-p", base)
        verify(good)
        for obj, key, value in ((event["sender"], "login", "reviewer"),
                                (event["pull_request"]["user"], "login", "reviewer"),
                                (head, "repo", {"full_name": "fork/macbook12-extras"}),
                                (head, "ref", "unrelated"), (event["pull_request"]["base"], "ref", "other")):
            original = obj[key]
            obj[key] = value
            verify(good, reject=True)
            obj[key] = original
        verify(commit("-p", good), reject=True)
        spec = self.root / "packages/audio/macbook12-audio-kmod.spec"
        lock = self.root / "packages/audio/src/sources.lock"
        for path in (spec, lock, self.root / "scripts/upstream/pins.py"):
            original = path.read_bytes()
            path.write_bytes(original + b"# unrelated\n")
            verify(commit("-p", base), reject=True)
            path.write_bytes(original)
        spec.chmod(0o755)
        verify(commit("-p", base), reject=True)
        git("restore", "--source", base, "--staged", "--worktree", "packages", "scripts")
        self.pins("apply", "wifi", "7.3.10-300.fc45.x86_64 " + "c" * 64 + " " + "d" * 64)
        head["ref"] = "automation/upstream-wifi"
        verify(commit("-p", base))
