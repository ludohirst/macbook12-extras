# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

from scripts.ci.fingerprint import WORKFLOW, quick_only, scan_required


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

    def test_scan_on_full_pull_request_diff(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = Path(".github/workflows/container-security.yml")
            (root / config.parent).mkdir(parents=True)
            shutil.copy(config, root / config)

            def git(*args):
                return subprocess.check_output(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                                                *args], cwd=root, text=True).strip()

            def commit():
                git("add", ".")
                git("commit", "-qm", "fixture")
                return git("rev-parse", "HEAD")

            git("init", "-q")
            env = {"GITHUB_EVENT_NAME": "pull_request", "BASE_SHA": commit()}
            (root / "README.txt").touch()
            commit()
            self.assertTrue(quick_only(root, env))
            self.assertFalse(scan_required(root, env))
            self.assertTrue(scan_required(root, {"GITHUB_EVENT_NAME": "pull_request"}))
            for index in range(305):
                (root / f"file-{index}").touch()
            spec = root / "packages/wifi/macbook12-wifi-kmod.spec"
            spec.parent.mkdir(parents=True)
            spec.touch()
            latest = commit()
            self.assertFalse(quick_only(root, env))
            self.assertTrue(scan_required(root, env))
            self.assertFalse(scan_required(root, env | {"GITHUB_EVENT_NAME": "push"}))
            spec.unlink()
            commit()
            self.assertTrue(scan_required(root, env | {"BASE_SHA": latest}))
