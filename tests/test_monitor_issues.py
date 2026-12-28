# SPDX-License-Identifier: GPL-2.0-or-later
import unittest
from unittest.mock import patch

from scripts.ci import monitor


class MonitorIssues(unittest.TestCase):
    def setUp(self):
        self.open = []
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(monitor, "pages", return_value=self.open))
        self.change = self.enterContext(patch.object(monitor, "change"))
        self.failed = {"fedora45": "Build failed"}
        self.healthy = {"fedora45": None}

    def create(self):
        monitor.sync(self.failed, write=True)
        self.change.assert_called_once()
        self.assertEqual(self.change.call_args.args, ("issues",))
        fields = self.change.call_args.kwargs
        self.assertTrue(fields["title"])
        self.assertIn("Build failed", fields["body"])
        self.change.reset_mock()
        return dict(fields, number=42, user={"login": "github-actions[bot]", "id": 41898282})

    def test_one_issue_is_updated_then_closed(self):
        issue = self.create()
        self.open.append(issue)
        monitor.sync(self.failed, write=True)
        self.change.assert_not_called()
        monitor.sync({"fedora45": "Install failed"}, write=True)
        self.change.assert_called_once()
        self.assertEqual(self.change.call_args.args, ("issues/42",))
        self.assertIn("Install failed", self.change.call_args.kwargs["body"])
        issue.update(self.change.call_args.kwargs)
        self.change.reset_mock()
        monitor.sync(self.healthy, write=True)
        self.change.assert_called_once_with("issues/42", state="closed")

    def test_manual_runs_and_unknown_results_leave_issues_alone(self):
        monitor.sync(self.failed, write=False)
        self.change.assert_not_called()
        self.open.append(self.create())
        monitor.sync({"fedora45": "Another failure"}, write=False)
        monitor.sync(self.healthy, write=False)
        monitor.sync({"upstream-wifi": None}, write=True)
        self.change.assert_not_called()

    def test_copied_alerts_cannot_hide_failures_or_be_closed(self):
        issue = self.create()
        self.open.extend([dict(issue, user={"login": "human", "id": 7}),
                          dict(issue, number=43, pull_request={"url": "example"})])
        monitor.sync(self.healthy, write=True)
        self.change.assert_not_called()
        monitor.sync(self.failed, write=True)
        self.change.assert_called_once()
        self.assertEqual(self.change.call_args.args, ("issues",))
