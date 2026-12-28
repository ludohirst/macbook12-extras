# SPDX-License-Identifier: GPL-2.0-or-later
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml

from scripts.ci.fingerprint import WORKFLOW, image_scope, quick_only


class PullRequestChecks(unittest.TestCase):
    def test_required_check(self):
        workflow = yaml.load(Path(WORKFLOW).read_bytes(), Loader=yaml.BaseLoader)
        self.assertEqual(workflow["on"]["pull_request"], "")
        check = workflow["jobs"]["checks"]
        self.assertEqual(check["name"], "PR checks")
        self.assertIn("always()", check["if"])
        self.assertEqual(set(check["needs"]), {"security", "plan", "scan", "packages", "integration"})
        cancelled, verify = check["steps"]
        self.assertEqual((cancelled["if"], cancelled["run"]), ("cancelled()", "exit 1"))

        def passes(event="pull_request", **changes):
            env = dict(SECURITY="success", PLAN="success", SCAN_REQUIRED="true", SCAN="success",
                       QUICK="false", VERIFIED="false", MATRIX='[{"id":"audio"}]', PACKAGES="success",
                       INTEGRATION="success")
            self.assertEqual(env.keys(), verify["env"].keys())
            env["GITHUB_EVENT_NAME"] = event
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", verify["run"]], env=env | changes)
            return result.returncode == 0

        self.assertTrue(passes())
        for job in ("SECURITY", "PLAN", "SCAN", "PACKAGES", "INTEGRATION"):
            for status in ("failure", "cancelled", "skipped"):
                with self.subTest(job=job, status=status):
                    self.assertFalse(passes(**{job: status}))
        self.assertFalse(passes(PACKAGES="failure", INTEGRATION="skipped"))
        self.assertFalse(passes(SCAN_REQUIRED="", SCAN="skipped"))
        self.assertTrue(passes(SCAN_REQUIRED="false", SCAN="skipped"))
        self.assertTrue(passes(MATRIX="[]", PACKAGES="skipped"))
        self.assertFalse(passes(MATRIX="[]", PACKAGES="skipped", INTEGRATION="skipped"))
        skipped = dict(MATRIX="", PACKAGES="skipped", INTEGRATION="skipped", SCAN_REQUIRED="false", SCAN="skipped")
        self.assertFalse(passes(**skipped))
        self.assertTrue(passes(QUICK="true", **skipped))
        daily = skipped | {"MATRIX": "[]", "VERIFIED": "true"}
        self.assertTrue(passes("schedule", **daily))
        for event in ("pull_request", "push", "workflow_dispatch"):
            self.assertFalse(passes(event, **daily))
        self.assertFalse(passes("schedule", **(daily | {"VERIFIED": "false"})))
        self.assertFalse(passes("schedule", **(daily | {"MATRIX": '[{"id":"audio"}]'})))
        self.assertFalse(passes("schedule", **(daily | {"SECURITY": "failure"})))


class ImageScope(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init", "-q")
        config = Path(".github/workflows/container-security.yml")
        (self.root / config.parent).mkdir(parents=True)
        shutil.copy(config, self.root / config)
        self.env = {"GITHUB_EVENT_NAME": "pull_request", "BASE_SHA": self.commit()}

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                                        *args], cwd=self.root, text=True).strip()

    def commit(self, *paths):
        for name in paths:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def test_image_dependencies(self):
        for path, scope in {
            "packages/wifi/macbook12-wifi-kmod.spec": "none",
            "tests/audio/dependencies.txt": "integration",
            ".packit.yaml": "integration",
            "scripts/ci/packages.py": "integration",
            "scripts/ci/copr.py": "copr",
            "scripts/ci/copr_repo.py": "copr",
            "scripts/ci/driver-sources.sh": "source-check",
            "scripts/ci/build-test-image.sh": "copr integration source-check",
            "containers/fedora45/Dockerfile": "copr fedora45 integration source-check",
            "containers/audit/Dockerfile": "audit",
            "containers/mock/Dockerfile": "mock packit",
            "containers/packit/Dockerfile": "mock packit",
            "containers/grype/Dockerfile": "all",
            "containers/unknown/file": "all",
            "scripts/ci/fingerprint.py": "all",
            WORKFLOW: "all",
        }.items():
            with self.subTest(path=path):
                latest = self.commit(path)
                self.assertEqual(image_scope(self.root, self.env), scope)
                self.env["BASE_SHA"] = latest

    def test_full_diff_including_deletions(self):
        self.commit("README.txt")
        self.assertTrue(quick_only(self.root, self.env))
        self.assertEqual(image_scope(self.root, self.env), "none")
        self.commit("tests/audio/dependencies.txt", *(f"file-{i}" for i in range(305)))
        latest = self.commit("scripts/ci/copr_repo.py")
        self.assertFalse(quick_only(self.root, self.env))
        for event in ("pull_request", "push"):
            self.assertEqual(image_scope(self.root, self.env | {"GITHUB_EVENT_NAME": event}), "copr integration")
        (self.root / "scripts/ci/copr_repo.py").rename(self.root / "unmonitored.py")
        self.commit()
        self.assertEqual(image_scope(self.root, self.env | {"BASE_SHA": latest}), "copr")

    def test_full_scan_on_uncertainty_and_periodic_checks(self):
        for event in ("schedule", "workflow_dispatch"):
            self.assertEqual(image_scope(self.root, self.env | {"GITHUB_EVENT_NAME": event}), "all")
        for base in ("", "0" * 40):
            self.assertEqual(image_scope(self.root, self.env | {"BASE_SHA": base}), "all")
        (self.root / ".github/workflows/container-security.yml").unlink()
        self.assertEqual(image_scope(self.root, self.env), "all")

    def test_main_scans_separately_from_pr_gate(self):
        self.commit("containers/audit/Dockerfile")

        def cli(event, flag):
            env = dict(os.environ, **self.env, PYTHONPATH=str(Path.cwd()))
            env["GITHUB_EVENT_NAME"] = event
            return subprocess.check_output([sys.executable, "-m", "scripts.ci.fingerprint", flag],
                                           env=env, cwd=self.root, text=True).splitlines()

        self.assertEqual(cli("pull_request", "--classify"), ["quick=false", "scan=true", "images=audit"])
        self.assertEqual(cli("push", "--classify"), ["quick=false", "scan=false", "images=none"])
        self.assertEqual(cli("push", "--images"), ["audit"])
        self.assertEqual(cli("schedule", "--images"), ["all"])
