# SPDX-License-Identifier: GPL-2.0-or-later
import datetime as dt
import os
import unittest
from unittest.mock import patch

from scripts.ci import monitor


NOW = dt.datetime(2026, 12, 28, 12, tzinfo=dt.timezone.utc)


def run(hours, **fields):
    return dict(id=77, created_at=(NOW - dt.timedelta(hours=hours)).isoformat(),
                status="completed", event="schedule", conclusion="success") | fields


class Monitor(unittest.TestCase):
    def test_fresh_repository_late_schedules_and_recovery(self):
        with patch.object(monitor, "get") as get:
            get.side_effect = [{"workflow_runs": []}, run(24)]
            self.assertEqual(monitor.scheduled("fedora45", 36, NOW), {})
            self.assertIn("event=schedule", get.call_args_list[0].args[0])
            get.side_effect = [{"workflow_runs": []}, run(37)]
            self.assertIn("36 hours", monitor.scheduled("fedora45", 36, NOW)["fedora45"])
            get.side_effect = None
            get.return_value = {"workflow_runs": [run(40)]}
            self.assertIn("36 hours", monitor.scheduled("fedora45", 36, NOW)["fedora45"])
            get.return_value = {"workflow_runs": [run(1, status="in_progress"), run(25, conclusion="failure")]}
            self.assertIn("runs/77", monitor.scheduled("fedora45", 36, NOW)["fedora45"])
            get.return_value = {"workflow_runs": [run(1)]}
            self.assertIsNone(monitor.scheduled("fedora45", 36, NOW)["fedora45"])

    def test_only_old_open_driver_app_prs_are_reported(self):
        head = {"ref": "automation/upstream-audio", "repo": {"full_name": monitor.REPO}}
        pr = run(25, user={"login": "lh-mac12-upstream-driver[bot]"}, head=head, draft=False, number=21)
        with patch.object(monitor, "pages") as pages:
            pages.return_value = [pr]
            self.assertIn("#21", monitor.drivers(NOW)["audio driver PR"])
            pages.return_value = [pr | {"draft": True}, pr | {"user": {"login": "someone"}},
                                  pr | {"head": head | {"repo": {"full_name": "other/repo"}}},
                                  pr | {"head": head | {"ref": "feature"}}, pr | run(3)]
            self.assertFalse(any(monitor.drivers(NOW).values()))

    def test_skip_previews_and_receipt_only_runs_and_defer_during_publication(self):
        job = {"name": monitor.PUBLISH_JOB, "conclusion": "success"}
        with patch.object(monitor, "get") as get:
            get.side_effect = [{"workflow_runs": [run(1, event="workflow_dispatch"), run(4), run(8, id=58)]},
                               {"jobs": [job | {"conclusion": "skipped"}]}, {"jobs": [job]}]
            self.assertEqual(monitor.publisher(NOW), (58, job))
            get.side_effect = [{"workflow_runs": [run(1, status="in_progress"), run(24)]}]
            self.assertIsNone(monitor.publisher(NOW))

    def test_credential_recovery_needs_an_explicit_signal_and_never_quotes_annotations(self):
        job = {"check_run_url": "https://api.github.com/repos/owner/repo/check-runs/123"}
        with patch.object(monitor, "pages") as pages:
            pages.return_value = []
            self.assertEqual(monitor.credential(job), {})
            pages.assert_called_once_with("check-runs/123/annotations?per_page=100")
            for msg in ("COPR token renewal due.", "COPR token expiry unknown."):
                pages.return_value = [{"message": msg + " untrusted"}]
                alert = monitor.credential(job)["COPR credential"]
                self.assertIn("COPR_PUBLISH_CONFIG", alert)
                self.assertNotIn("untrusted", alert)
            pages.return_value = [{"message": "COPR token valid for more than 21 days."}]
            self.assertIsNone(monitor.credential(job)["COPR credential"])

    def test_inventory_compares_rpms_and_detects_two_identically_stale_repos(self):
        with patch.object(monitor.copr_repo, "get"), patch.object(monitor.copr_repo, "validate_project"), \
                patch.object(monitor.copr_repo, "inventory") as read:
            read.side_effect = [{}, {"extra": "staged"}]
            self.assertIn("differ", monitor.inventory())
            read.side_effect = [{}, {}]
            self.assertIn("missing", monitor.inventory())

    def test_publish_failure_is_reported_once_and_outages_do_not_close_issues(self):
        with patch.object(monitor, "scheduled", side_effect=lambda name, *_: {name: f"{monitor.URL}/actions/runs/77"}), \
                patch.object(monitor, "drivers", return_value={}), patch.object(monitor, "publisher") as publish, \
                patch.object(monitor, "credential", return_value={}), patch.object(monitor, "inventory") as inventory:
            publish.return_value = 77, {"conclusion": "failure"}
            inventory.return_value = "Staging differs"
            reports = monitor.collect(NOW)
            self.assertNotIn("fedora45", reports)
            self.assertIn("Staging differs", reports["COPR publishing"])
            publish.return_value = 78, {"conclusion": "success"}
            inventory.side_effect = OSError("private details")
            reports = monitor.collect(NOW)
            self.assertNotIn("COPR publishing", reports)
            self.assertIn("COPR packages", reports["release monitor"])
            self.assertIn("fedora45", reports)
            self.assertNotIn("private details", str(reports))

    def test_issue_writes_only_on_current_scheduled_main(self):
        with patch.dict(os.environ, GITHUB_REPOSITORY=monitor.REPO, GITHUB_REF="refs/heads/main", GITHUB_SHA="head"), \
                patch.object(monitor, "collect", return_value={"release monitor": None}) as collect, \
                patch.object(monitor, "get", return_value={"sha": "head"}), patch.object(monitor, "sync") as sync:
            for event in ("push", "workflow_dispatch", "schedule"):
                os.environ["GITHUB_EVENT_NAME"] = event
                monitor.main()
                sync.assert_called_once_with(collect.return_value, write=event == "schedule")
                sync.reset_mock()
            os.environ["GITHUB_SHA"] = "old"
            with self.assertRaises(SystemExit):
                monitor.main()
            os.environ["GITHUB_REF"] = "refs/heads/other"
            with self.assertRaises(SystemExit):
                monitor.main()
            sync.assert_not_called()
