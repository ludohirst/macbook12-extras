# SPDX-License-Identifier: GPL-2.0-or-later
import datetime as dt
from io import StringIO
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

    def test_find_builders_beyond_ten_unrelated_scans_but_never_past_a_failure(self):
        runs = [self.run | {"id": i} for i in range(32, 19, -1)]

        def get(path):
            if path.endswith("/artifacts"):
                return {"artifacts": [self.item] if path.endswith("/runs/20/artifacts") else []}
            self.assertIn("per_page=100", path)
            return {"workflow_runs": runs}

        args = self.key, {"GITHUB_REPOSITORY_ID": "12"}, self.now, get
        self.assertEqual(builders.select(*args), self.pair)
        runs[5]["conclusion"] = "failure"
        self.assertEqual(builders.select(*args), [])

    def test_release_waits_for_publication_then_rechecks_the_planned_digests(self):
        pending = self.run | {"status": "in_progress", "conclusion": None}
        responses = [{"workflow_runs": [self.run]}, {"artifacts": [self.item]}]
        with tempfile.TemporaryDirectory() as tmp, patch("time.sleep") as sleep, \
                patch.object(builders, "fingerprint", return_value=self.key), \
                patch.object(builders, "api", side_effect=[{"workflow_runs": []}, {"workflow_runs": [pending]}]
                             + responses * 3), patch("sys.stdout", StringIO()), \
                patch.dict(os.environ, GITHUB_EVENT_NAME="push", GITHUB_REPOSITORY_ID="12",
                           GITHUB_OUTPUT=tmp + "/out", RPM_BUILDERS=" ".join(self.pair)):
            builders.main("select")
            self.assertEqual(sleep.call_count, 2)
            self.assertEqual(Path(tmp, "out").read_text(), "images=" + " ".join(self.pair) + "\n")
            builders.main("verify")
            os.environ["RPM_BUILDERS"] = " ".join(self.pair).replace(self.digests[1], "d" * 64)
            with self.assertRaisesRegex(SystemExit, "changed"):
                builders.main("verify")

    def test_no_local_release_when_history_fails_or_a_scan_never_finishes(self):
        with patch.dict(os.environ, GITHUB_EVENT_NAME="schedule", GITHUB_REPOSITORY_ID="12", RPM_BUILDERS=""), \
                patch("sys.stdout", StringIO()), patch("time.sleep"), patch.object(builders, "api") as get:
            get.side_effect = OSError()
            for command in ("select", "verify"):
                with self.assertRaisesRegex(SystemExit, "No fresh"):
                    builders.main(command)
            get.side_effect = None
            get.return_value = {"workflow_runs": [self.run | {"status": "queued"}]}
            with patch("time.monotonic", side_effect=[0, 0, 1201]), self.assertRaisesRegex(SystemExit, "No fresh"):
                builders.main("select")

    def test_only_non_publishing_runs_can_fall_back_to_local_builders(self):
        failed = {"workflow_runs": [self.run | {"conclusion": "failure"}]}
        for event in ("push", "schedule", "pull_request", "workflow_dispatch"):
            with self.subTest(event=event), tempfile.TemporaryDirectory() as tmp, \
                    patch.dict(os.environ, GITHUB_EVENT_NAME=event, GITHUB_REPOSITORY_ID="12", GITHUB_OUTPUT=tmp+"/out"), \
                    patch.object(builders, "api", return_value=failed), patch("time.sleep") as sleep, \
                    patch("sys.stdout", StringIO()):
                if event in ("push", "schedule"):
                    with self.assertRaisesRegex(SystemExit, "No fresh"):
                        builders.main("select")
                    self.assertFalse(Path(tmp, "out").exists())
                else:
                    builders.main("select")
                    sleep.assert_not_called()
                    self.assertEqual(Path(tmp, "out").read_text(), "images=\n")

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

    def test_pull_retries_transient_errors_using_the_same_token_and_pins(self):
        with patch.dict(os.environ, GITHUB_ACTOR="test", GH_TOKEN="secret", RPM_BUILDERS=" ".join(self.pair)), \
                patch("subprocess.run") as run, patch("time.sleep") as sleep, patch("sys.stderr", StringIO()) as log:
            run.side_effect = [subprocess.CalledProcessError(1, "docker", stderr="503 Unavailable secret"), None,
                               subprocess.TimeoutExpired("docker", 180),
                               subprocess.CalledProcessError(1, "docker", stderr="429 Too Many Requests"), None, None]
            builders.main("pull")
            first, retry, *pulls = run.call_args_list
            self.assertEqual(first, retry)
            self.assertEqual(first.kwargs["input"], "secret")
            self.assertEqual(first.kwargs["timeout"], 30)
            self.assertNotIn("secret", log.getvalue())
            expected = [self.pair[0]] * 3 + [self.pair[1]]
            self.assertEqual([c.args[0] for c in pulls], [["docker", "pull", ref] for ref in expected])
            self.assertTrue(all(c.kwargs["timeout"] == 180 and c.kwargs["input"] is None for c in pulls))
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [2, 2, 4])

    @patch("sys.stderr", StringIO())
    def test_pull_stops_after_three_timeouts_or_one_auth_failure(self):
        for error, attempts in ((subprocess.TimeoutExpired("docker", 30), 3),
                                (subprocess.CalledProcessError(1, "docker", stderr="unauthorized"), 1)):
            with patch.dict(os.environ, GITHUB_ACTOR="test", GH_TOKEN="test", RPM_BUILDERS=" ".join(self.pair)), \
                    patch("subprocess.run", side_effect=error) as run, patch("time.sleep") as sleep:
                with self.assertRaises(type(error)):
                    builders.main("pull")
                self.assertEqual(run.call_count, attempts)
                self.assertEqual(sleep.call_count, attempts - 1)
                self.assertFalse(Path(os.environ["DOCKER_CONFIG"]).exists())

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
