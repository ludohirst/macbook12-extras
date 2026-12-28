# SPDX-License-Identifier: GPL-2.0-or-later
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.ci import builders


class Builders(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime.now(dt.timezone.utc)
        self.key = "c" * 64
        self.digests = ["a" * 64, "b" * 64]
        self.pair = [f"{builders.reference(image)}@sha256:{digest}"
                     for image, digest in zip(builders.IMAGES, self.digests)]
        self.name = "-".join(["builders", self.key, *self.digests])
        self.run = dict(id=20, path=builders.WORKFLOW, event="schedule", head_branch="main",
                        head_repository={"id": 12}, status="completed", conclusion="success")
        self.item = dict(name=self.name, expired=False, created_at=self.now.isoformat(),
                         expires_at=(self.now + dt.timedelta(days=7)).isoformat())

    def select(self, run=None, item=None):
        def get(path):
            if path.endswith("/runs/20/artifacts"):
                return {"artifacts": [self.item | (item or {})]}
            self.assertIn("/workflows/container-security.yml/runs?branch=main", path)
            return {"workflow_runs": [self.run | (run or {})]}

        return builders.select(self.key, {"GITHUB_REPOSITORY_ID": "12"}, self.now, get)

    def test_only_use_a_fresh_scanned_pair_from_main(self):
        self.assertEqual(self.select(), self.pair)
        for change in (dict(path="other.yml"), dict(event="pull_request"), dict(head_branch="other"),
                       dict(head_repository={"id": 13}), dict(status="in_progress"), dict(conclusion="failure")):
            self.assertEqual(self.select(run=change), [])
        old = (self.now - dt.timedelta(days=7)).isoformat()
        for change in (dict(expired=True), dict(created_at=old), dict(name=self.name + "-extra"),
                       dict(name=self.name.replace(self.key, "d" * 64)), dict(name="builders-latest")):
            self.assertEqual(self.select(item=change), [])

    def test_publish_only_records_both_pushed_digests(self):
        with tempfile.TemporaryDirectory() as tmp, patch("subprocess.run") as run, \
                patch("subprocess.check_output") as inspect:
            output = Path(tmp) / "out"
            inspect.side_effect = [json.dumps([self.pair[0]]), subprocess.CalledProcessError(1, "docker")]
            with patch.dict(os.environ, GITHUB_OUTPUT=str(output)):
                with self.assertRaises(subprocess.CalledProcessError):
                    builders.publish(self.key)
                self.assertFalse(output.exists())
                run.reset_mock()
                inspect.side_effect = [json.dumps([ref]) for ref in self.pair]
                builders.publish(self.key)
            self.assertEqual(output.read_text(), f"receipt={self.name}\n")
            calls = [call.args[0] for call in run.call_args_list]
            expected = []
            for image in builders.IMAGES:
                tag = builders.reference(image) + ":fedora45"
                expected.extend([["docker", "tag", "macbook12-" + image, tag], ["docker", "push", tag]])
            self.assertEqual(calls, expected)

    def test_pull_uses_temporary_credentials_and_fails_on_missing_image(self):
        with patch.dict(os.environ, GITHUB_ACTOR="test", GH_TOKEN="test", RPM_BUILDERS=" ".join(self.pair)), \
                patch("subprocess.run") as run:
            run.side_effect = [None, None, subprocess.CalledProcessError(1, "docker")]
            with self.assertRaises(subprocess.CalledProcessError):
                builders.main("pull")
            login, first, second = run.call_args_list
            self.assertIn("--password-stdin", login.args[0])
            self.assertNotIn("GH_TOKEN", os.environ)
            self.assertFalse(Path(os.environ["DOCKER_CONFIG"]).exists())
            self.assertEqual([first.args[0], second.args[0]], [["docker", "pull", ref] for ref in self.pair])
