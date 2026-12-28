# SPDX-License-Identifier: GPL-2.0-or-later
import datetime as dt
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import yaml

from scripts.ci.fingerprint import WORKFLOW, daily_verified, fingerprint
from scripts.ci.packages import discover, publication
from scripts.ci.schedule import receipt


class ScheduledChecks(unittest.TestCase):
    def setUp(self):
        self.root = Path(".")
        self.env = dict(GITHUB_EVENT_NAME="schedule", GITHUB_REF="refs/heads/main", GITHUB_RUN_ATTEMPT="1",
                        GITHUB_RUN_ID="43", GITHUB_SHA="a" * 40, GITHUB_REPOSITORY="o/r", GITHUB_REPOSITORY_ID="5")
        self.selected = {"audio": {"id": 10, "digest": "sha256:" + "b" * 64}}
        job = publication(self.root, discover(self.root))
        self.items = []
        for i, package in enumerate(job["packages"].values(), 1):
            build = {"id": i, "state": "succeeded", "chroots": [job["chroot"]]}
            self.items.append({"name": package["source"], "builds": {"latest": build, "latest_succeeded": build.copy()}})
        self.metadata = b"<repomd/>"
        self.read = self.enterContext(patch("scripts.ci.schedule.read", side_effect=self.copr))
        self.name = receipt(self.root, self.env["GITHUB_SHA"], fingerprint(self.selected))
        self.assertRegex(self.name, r"^signed-install-[a-f0-9]{64}$")
        self.read.reset_mock()
        now = dt.datetime.now(dt.timezone.utc)
        self.artifact = dict(name=self.name, id=123, size_in_bytes=500, expired=False, digest="sha256:" + "c" * 64,
                             created_at=(now - dt.timedelta(days=1)).isoformat(),
                             expires_at=(now + dt.timedelta(days=6)).isoformat(),
                             workflow_run=dict(id=41, head_sha=self.env["GITHUB_SHA"], head_branch="main",
                                               repository_id=5, head_repository_id=5))
        self.run = dict(id=41, head_sha=self.env["GITHUB_SHA"], path=WORKFLOW, head_branch="main",
                        head_repository={"id": 5}, event="push", status="completed", conclusion="success")

    def copr(self, url):
        if url.endswith("/repodata/repomd.xml"):
            return self.metadata
        return json.dumps({"items": self.items}).encode()

    def check(self, *, runs=None, matrix=None, selected=None, **changes):
        def github(path):
            if "/artifacts?" in path:
                return {"artifacts": [self.artifact] if self.name in path else []}
            return {"workflow_runs": runs or [self.run]}

        with patch("scripts.ci.fingerprint.api", side_effect=github):
            return daily_verified(self.root, self.env | changes, matrix or [],
                                  self.selected if selected is None else selected)

    def test_only_ordinary_main_schedules_consult_copr(self):
        for event in ("push", "pull_request", "workflow_dispatch"):
            self.assertFalse(self.check(GITHUB_EVENT_NAME=event))
        self.assertFalse(self.check(GITHUB_REF="refs/heads/dev"))
        self.assertFalse(self.check(GITHUB_RUN_ATTEMPT="2"))
        self.assertFalse(self.check(FORCE_BUILD="true"))
        self.assertFalse(self.check(matrix=[{"id": "audio"}]))
        self.assertFalse(self.check(selected={}))
        self.read.assert_not_called()
        self.assertTrue(self.check())

    def test_changed_inputs_or_repository_require_verification(self):
        self.assertFalse(self.check(GITHUB_SHA="d" * 40))
        self.assertFalse(self.check(selected={"audio": self.selected["audio"] | {"id": 11}}))
        self.assertFalse(self.check(selected={"audio": self.selected["audio"] | {"digest": "other"}}))
        self.metadata = b'<repomd revision="2"/>'
        self.assertFalse(self.check())
        self.metadata = b"<repomd/>"
        builds = self.items[0]["builds"]
        builds["latest"]["id"] = builds["latest_succeeded"]["id"] = 99
        self.assertFalse(self.check())

    def test_uncertain_copr_status_requires_verification(self):
        errors = self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        builds = self.items[0]["builds"]
        builds["latest_succeeded"]["chroots"] = []
        self.assertFalse(self.check())
        builds["latest_succeeded"] = builds["latest"].copy()
        for state in ("running", "failed", "canceled"):
            builds["latest"]["state"] = state
            self.assertFalse(self.check())
        builds["latest"]["state"] = "succeeded"
        builds["latest"]["id"] = builds["latest_succeeded"]["id"] = None
        self.assertFalse(self.check())
        self.items.pop(0)
        self.assertFalse(self.check())
        self.read.side_effect = TimeoutError
        self.assertFalse(self.check())
        self.assertIn("Full checks required", errors.getvalue())

    def test_only_fresh_successful_publication_is_proof(self):
        for change in ({"event": "pull_request"}, {"event": "workflow_dispatch"}, {"status": "in_progress"},
                       {"conclusion": "failure"}, {"head_repository": {"id": 6}}, {"path": "other"}):
            self.assertFalse(self.check(runs=[self.run | change]))
        failed = self.run | {"id": 42, "conclusion": "failure"}
        self.assertFalse(self.check(runs=[failed, self.run]))
        self.artifact["created_at"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).isoformat()
        self.assertFalse(self.check())

    def test_only_clean_scheduled_wifi_comparisons_are_remembered(self):
        path = Path(".github/workflows/upstream-wifi.yml")
        steps = yaml.load(path.read_bytes(), Loader=yaml.BaseLoader)["jobs"]["preview"]["steps"]
        lookup, = [s for s in steps if s.get("id") == "compared"]
        self.assertEqual(lookup["if"], "github.event_name == 'schedule' && github.run_attempt == '1'")
        self.assertEqual(lookup["with"]["lookup-only"], "true")
        for field in ("outputs.week", "outputs.kernel", "packages/wifi/", "packages/audio/src/sources.lock",
                      "scripts/ci/driver-sources.sh", "scripts/upstream/", "scripts/build/", str(path)):
            self.assertIn(field, lookup["with"]["key"])
        guarded = [s for s in steps if s.get("id") == "preview"
                   or s.get("with", {}).get("path", "").startswith(".cache/")]
        self.assertEqual([s["if"] for s in guarded], ["steps.compared.outputs.cache-hit != 'true'"] * 3)
        save, = [s for s in steps if s.get("uses", "").startswith("actions/cache/save@")]
        self.assertEqual(save["with"]["key"], "${{ steps.compared.outputs.cache-primary-key }}")
        self.assertEqual(save["with"]["path"], lookup["with"]["path"])
        self.assertEqual(save["if"], "steps.compared.outcome == 'success' && steps.preview.outcome == 'success' && "
                         "steps.preview.outputs.changed != 'true' && steps.preview.outputs.headers_changed != 'true'")
