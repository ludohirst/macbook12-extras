# SPDX-License-Identifier: GPL-2.0-or-later
import datetime as dt
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from scripts.ci.packages import discover
from scripts.ci.publication import check_releases
from scripts.ci.fingerprint import WORKFLOW, build_plan, fingerprint, inputs, plan, quick_only


class InputTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        subprocess.run(["git", "init", "-q", self.root], check=True)
        self.workflow = self.root / WORKFLOW
        self.workflow.parent.mkdir(parents=True)
        self.workflow.write_text("jobs: {plan: {}, packages: {}}\n")
        self.config = {"packages": {}, "jobs": []}
        for name in ("audio", "wifi"):
            self.config["packages"][name] = {
                "paths": [f"packages/{name}"], "downstream_package_name": f"{name}-kmod",
                "env": {"MODULE_NAME": name},
            }
            directory = self.root / "packages" / name
            (directory / "src").mkdir(parents=True)
            (directory / f"{name}-kmod.spec").touch()
            (directory / "src/sources.lock").touch()
            (self.root / "tests" / name).mkdir(parents=True)
            (self.root / "tests" / name / "build-target.sh").touch()
        self.targets = self.root / "dist/targets/kernels.txt"
        self.targets.parent.mkdir(parents=True)
        self.targets.write_text("7.2.11-300.fc45.x86_64\n7.3.11-300.fc45.x86_64\n")
        self.original = self.digest()

    def package_inputs(self, index=0):
        (self.root / ".packit.yaml").write_text(yaml.safe_dump(self.config))
        return inputs(self.root, discover(self.root)[index])

    def digest(self, index=0):
        return fingerprint(self.package_inputs(index))

    def commit(self):
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                        "commit", "--no-gpg-sign", "-qm", "fixture"], cwd=self.root, check=True)
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.root, text=True).strip()

    def test_releases_track_only_changed_package_inputs(self):
        spec = self.root / "packages/audio/audio-kmod.spec"
        spec.write_text("Version: 1.0\nRelease: 9%{?dist}\n")
        base = self.commit()
        (self.root / "tests/audio/build-target.sh").write_text("updated test")
        self.commit()
        check_releases(self.root, base)
        (self.root / "packages/audio/src/sources.lock").write_text("new pin")
        self.commit()
        with self.assertRaisesRegex(ValueError, "audio-kmod.spec"):
            check_releases(self.root, base)
        spec.write_text("Version: 1.0\nRelease: 8%{?dist}\n")
        self.commit()
        with self.assertRaisesRegex(ValueError, "Increase Version or Release"):
            check_releases(self.root, base)
        for version, release in (("1.0", 10), ("1.1", 1)):
            spec.write_text(f"Version: {version}\nRelease: {release}%{{?dist}}\n")
            self.commit()
            check_releases(self.root, base)

    def test_shared_source_requires_each_consumer_to_bump(self):
        packages = discover(self.root)
        shared = self.root / "scripts/build/shared.sh"
        shared.parent.mkdir(parents=True)
        shared.touch()
        for p in packages:
            spec = self.root / "packages" / p["id"] / p["spec"]
            spec.write_text("Version: 1\nRelease: 1%{?dist}\nSource2: shared.sh\n")
        base = self.commit()
        shared.write_text("changed")
        self.commit()
        with self.assertRaisesRegex(ValueError, "audio-kmod.spec.*wifi-kmod.spec"):
            check_releases(self.root, base)

    def test_ignore_other_packages_and_their_tests(self):
        (self.root / "packages/wifi/src/sources.lock").write_text("new pin")
        self.config["packages"]["wifi"]["env"]["MODULE_NAME"] = "changed"
        (self.root / "tests/wifi/install.sh").touch()
        self.assertEqual(self.original, self.digest())

    def test_shared_packit_settings_affect_all_packages(self):
        wifi = self.digest(1)
        self.config["srpm_build_deps"] = ["kmodtool"]
        self.assertNotEqual(self.original, self.digest())
        self.assertNotEqual(wifi, self.digest(1))

    def test_publication_and_integration_preserve_build_inputs(self):
        before = [self.package_inputs(i) for i in range(2)]
        self.config["jobs"] = [{
            "job": "copr_build", "trigger": "ignore", "packages": ["wifi"], "branch": "main",
            "owner": "owner", "project": "testing", "targets": ["fedora-45-x86_64"],
        }]
        self.workflow.write_text("""
jobs:
  plan: {}
  packages: {}
  integration:
    steps: [{run: test-install}]
  publish:
    steps: [{run: upload}]
""")
        self.assertEqual(before, [self.package_inputs(i) for i in range(2)])

    def test_unknown_packit_job_settings_still_invalidate_artifacts(self):
        self.config["jobs"] = [{"job": "copr_build", "trigger": "ignore", "actions": {"create-archive": "new"}}]
        self.assertNotEqual(self.original, self.digest())

    def test_build_workflow_changes_invalidate_artifacts(self):
        for change in ({"env": {"FLAGS": "new"}}, {"defaults": {"run": {"shell": "sh"}}},
                       {"permissions": {"contents": "read"}},
                       {"jobs": {"plan": {"runs-on": "new"}, "packages": {}}},
                       {"jobs": {"plan": {}, "packages": {"steps": [{"run": "build"}]}}}):
            with self.subTest(change=change):
                self.workflow.write_text(yaml.safe_dump({"jobs": {"plan": {}, "packages": {}}} | change))
                self.assertNotEqual(self.original, self.digest())

    def test_include_package_contents_modes_and_shared_infrastructure(self):
        for name in ("packages/audio/src/sources.lock", "tests/audio/install.sh",
                     "packages/audio/audio-kmod.spec", "scripts/build/kernel-cache.sh",
                     "scripts/ci/packages.py", "scripts/ci/artifacts.py", "scripts/ci/setup-runner.sh",
                     "containers/fedora45/Dockerfile", "containers/packit/Dockerfile",
                     "containers/mock/Dockerfile", "scripts/ci/builders.py"):
            with self.subTest(name=name):
                path = self.root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                before = self.digest()
                path.write_text("change")
                after = self.digest()
                self.assertNotEqual(before, after)
                path.chmod(0o755)
                self.assertNotEqual(after, self.digest())

    def test_builder_refresh_invalidates_verified_rpms(self):
        with patch.dict("os.environ", RPM_BUILDERS="packit-pin mock-pin"):
            before = self.digest()
        self.assertNotEqual(before, self.original)
        with patch.dict("os.environ", RPM_BUILDERS="packit-pin new-mock-pin"):
            self.assertNotEqual(before, self.digest())

    def test_driver_source_preparation(self):
        for script, affected in (("scripts/ci/driver-sources.sh", (0, 1)),
                                 ("scripts/ci/audit.sh", (0, 1)),
                                 (".gitleaks.toml", (0, 1)),
                                 ("containers/audit/Dockerfile", (0, 1)),
                                 ("scripts/upstream/audio-sources.sh", (0,)),
                                 ("scripts/upstream/wifi.sh", (1,))):
            path = self.root / script
            path.parent.mkdir(exist_ok=True, parents=True)
            before = [self.digest(i) for i in range(2)]
            path.touch()
            changed = tuple(i for i in range(2) if before[i] != self.digest(i))
            self.assertEqual(changed, affected, script)

    def test_rpm_does_not_require_or_track_kernels(self):
        self.config["packages"]["audio"] = {"paths": ["packages/audio"], "downstream_package_name": "profiles"}
        (self.root / "packages/audio/audio-kmod.spec").unlink()
        (self.root / "packages/audio/profiles.spec").write_text("BuildArch: noarch\n%files\n")
        for path in ("dependencies.txt", "install.sh"):
            (self.root / "tests/audio" / path).touch()
        before = self.digest()
        self.targets.unlink()
        (self.root / "scripts/ci").mkdir(parents=True)
        (self.root / "scripts/ci/driver-sources.sh").touch()
        self.assertEqual(before, self.digest())
        self.assertEqual(inputs(self.root, discover(self.root)[0])["kernels"], [])
        (self.root / "tests/audio/dependencies.txt").write_text("systemd")
        self.assertNotEqual(before, self.digest())

    def test_unrelated_checks_do_not_recompile_drivers(self):
        for name in ("tests/diagnostics.sh", "Justfile", "scripts/ci/integration.sh", "tools/check.sh",
                     "scripts/ci/build-test-image.sh", "scripts/ci/copr.py", "scripts/ci/publication.py",
                     "containers/packit/grype.yaml"):
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.touch()
        self.assertEqual(self.original, self.digest())

    def test_tweaks_only_share_the_common_test_helpers(self):
        for name in ("nvme", "efi-resume"):
            self.config["packages"][name] = {
                "paths": [f"packages/{name}"], "downstream_package_name": f"macbook12-{name}",
            }
            directory = self.root / "packages" / name
            (directory / "src").mkdir(parents=True)
            (directory / f"macbook12-{name}.spec").write_text("BuildArch: noarch\n%files\n")
            tests = self.root / "tests" / name
            tests.mkdir()
            for path in ("build-target.sh", "install.sh", "dependencies.txt"):
                (tests / path).touch()
        (self.root / "tests/tweaks").mkdir()
        for path, expected in (("packages/efi-resume/src/helper", {"efi-resume"}),
                               ("tests/nvme/install.sh", {"nvme"}),
                               ("tests/tweaks/fixture.sh", {"nvme", "efi-resume"})):
            before = [self.digest(i) for i in range(4)]
            (self.root / path).write_text("changed")
            changed = {p["id"] for i, p in enumerate(discover(self.root)) if self.digest(i) != before[i]}
            self.assertEqual(changed, expected, path)

    def test_plan_only_schedules_missing_builds(self):
        env = dict(GITHUB_RUN_ID="101", GITHUB_SERVER_URL="https://github.com", GITHUB_REPOSITORY="o/r")
        prior = {"run": 40, "id": 1001}
        with patch("scripts.ci.fingerprint.plan", side_effect=[(prior, ""), (None, "new inputs")]):
            matrix, selected = build_plan(self.root, env)
        self.assertEqual([row["id"] for row in matrix], ["wifi"])
        self.assertEqual(selected["audio"]["id"], 1001)
        self.assertEqual(selected["wifi"]["run"], 101)
        self.assertEqual(selected["wifi"]["name"], matrix[0]["artifact"])

    def test_schedule_reuses_same_kernel_pair_and_builds_changed_pair(self):
        env = dict(GITHUB_EVENT_NAME="schedule", GITHUB_RUN_ID="101", GITHUB_SERVER_URL="https://github.com",
                   GITHUB_REPOSITORY="o/r")
        with patch("scripts.ci.fingerprint.plan", return_value=(None, "first build")):
            _, previous = build_plan(self.root, env | {"GITHUB_RUN_ID": "100"})
        names = {entry["name"] for entry in previous.values()}

        def lookup(package, name, env, get):
            return ({"run": 100}, "") if name in names else (None, "new inputs")

        with patch("scripts.ci.fingerprint.plan", side_effect=lookup):
            self.assertEqual(build_plan(self.root, env)[0], [])
            self.targets.write_text("7.2.11-300.fc45.x86_64\n7.3.12-300.fc45.x86_64\n")
            matrix, _ = build_plan(self.root, env)
            self.assertEqual([row["id"] for row in matrix], ["audio", "wifi"])

    def test_quick_checks_only_for_an_entirely_safe_diff(self):
        env = {"GITHUB_EVENT_NAME": "push", "BASE_SHA": "a"*40}
        with patch("subprocess.run") as diff:
            diff.return_value.returncode = 0
            diff.return_value.stdout = "README.txt\0tests/diagnostics.sh\0"
            self.assertTrue(quick_only(self.root, env))
            self.assertFalse(quick_only(self.root, env | {"GITHUB_EVENT_NAME": "workflow_dispatch"}))
            self.assertFalse(quick_only(self.root, env | {"GITHUB_EVENT_NAME": "schedule"}))
            diff.return_value.returncode = 128
            self.assertFalse(quick_only(self.root, env))
            diff.return_value.returncode = 0
            diff.return_value.stdout += "packages/audio/audio-kmod.spec\0"
            self.assertFalse(quick_only(self.root, env))

    def test_include_target_config_and_kernel_pair(self):
        env = self.config["packages"]["audio"]["env"]
        env["KERNEL_BUILD"] = "per-kernel"
        self.assertNotEqual(self.digest(), self.original)
        del env["KERNEL_BUILD"]
        env["MODULE_NAME"] = "changed"
        self.assertNotEqual(self.digest(), self.original)
        env["MODULE_NAME"] = "audio"
        self.targets.write_text("7.2.11-300.fc45.x86_64\n7.3.12-300.fc45.x86_64\n")
        self.assertNotEqual(self.digest(), self.original)
        self.targets.write_text("7.2.11-300.fc45.x86_64\n")
        with self.assertRaises(ValueError):
            self.digest()


class BuildDecisionTest(unittest.TestCase):
    def setUp(self):
        self.env = dict(GITHUB_REF="refs/heads/main", GITHUB_EVENT_NAME="push", GITHUB_RUN_ID="42",
                        GITHUB_RUN_ATTEMPT="1", GITHUB_REPOSITORY="owner/repo", GITHUB_REPOSITORY_ID="11")
        now = dt.datetime.now(dt.timezone.utc)
        self.artifact = dict(id=1001, name="expected", expired=False, size_in_bytes=100, digest="sha256:" + "a"*64,
                             created_at=(now - dt.timedelta(days=1)).isoformat(),
                             expires_at=(now + dt.timedelta(days=6)).isoformat(),
                             workflow_run=dict(id=40, repository_id=11, head_repository_id=11,
                                               head_sha="old", head_branch="main"))
        self.run = dict(id=40, run_attempt=1, head_sha="old", path=WORKFLOW, head_branch="main",
                        head_repository={"id": 11}, status="completed", conclusion="success", event="push")
        self.choice = {"run": 40, "id": 1001, "commit": "old", "digest": self.artifact["digest"]}

    def previous(self, artifact=None, run=None, newer=None, jobs=None):
        runs = [newer] if newer else []
        runs.append(self.run | (run or {}))
        replies = [{"artifacts": [self.artifact | (artifact or {})]}, {"workflow_runs": runs}, jobs or {}]
        with patch("scripts.ci.fingerprint.api", side_effect=replies):
            return plan("audio", "expected", self.env)[0]

    def publish_failure(self, run_id=40, built=True):
        workflow = yaml.load(Path(WORKFLOW).read_text(), Loader=yaml.BaseLoader)["jobs"]
        job = dict(run_id=run_id, run_attempt=1, head_sha="old", status="completed", conclusion="success")
        jobs = [job | {"name": workflow[key]["name"]} for key in ("security", "plan", "integration")]
        matrix = workflow["packages"]["name"]
        if built:
            jobs.append(job | {"name": matrix.replace("${{ matrix.id }}", "audio")})
        else:
            jobs.append(job | {"name": matrix, "conclusion": "skipped"})
        stage, = [s for s in workflow["publish"]["steps"] if "integration_inputs --publish" in s.get("run", "")]
        jobs.append(job | {"name": workflow["publish"]["name"], "conclusion": "failure",
                           "steps": [{"name": stage["name"], "conclusion": "success"}]})
        return {"total_count": len(jobs), "jobs": jobs}

    def test_reuse_after_only_copr_failed(self):
        failed = {"conclusion": "failure"}
        response = self.publish_failure()
        self.assertEqual(self.previous(run=failed, jobs=response), self.choice)
        response["jobs"].append(response["jobs"][-1] | {"run_attempt": 2})
        response["total_count"] += 1
        self.assertEqual(self.previous(run=failed | {"run_attempt": 2}, jobs=response), self.choice)
        self.assertIsNone(self.previous(run=failed | {"run_attempt": 3}, jobs=response))

    def test_publish_failure_without_new_builds_does_not_hide_older_verified_rpms(self):
        failed = self.run | {"id": 41, "event": "schedule", "conclusion": "failure"}
        response = self.publish_failure(41, built=False)
        self.assertEqual(self.previous(newer=failed, jobs=response), self.choice)
        response["jobs"][2]["conclusion"] = "failure"
        self.assertIsNone(self.previous(newer=failed, jobs=response))

    def test_ambiguous_or_failed_verification_still_forces_a_build(self):
        failed = {"conclusion": "failure"}
        response = self.publish_failure()
        jobs = response["jobs"]
        self.assertIsNone(self.previous(run=failed, jobs=response | {"total_count": 101}))
        self.assertIsNone(self.previous(run=failed, jobs=self.publish_failure(built=False)))
        for index, change in (
            (0, {"conclusion": "failure"}), (1, {"status": "in_progress"}), (2, {"conclusion": "cancelled"}),
            (2, {"name": "unknown"}), (2, {"name": None}), (2, {"head_sha": "wrong"}), (2, {"run_id": 99}),
            (3, {"name": "Verify wifi"}), (3, {"run_attempt": 2}), (3, {"conclusion": "failure"}),
            (4, {"name": "Something else"}), (4, {"steps": []}), (4, {"conclusion": "success"}),
            (4, {"steps": [jobs[4]["steps"][0] | {"conclusion": "failure"}]}),
        ):
            with self.subTest(index=index, change=change):
                changed = jobs.copy()
                changed[index] = jobs[index] | change
                self.assertIsNone(self.previous(run=failed, jobs=response | {"jobs": changed}))
        for event in ("workflow_dispatch", "pull_request"):
            self.assertIsNone(self.previous(run=failed | {"event": event}, jobs=response))

    def test_reuse_verified_main_without_extending_age(self):
        skipped = self.run | {"id": 41, "head_sha": "docs-only"}
        self.assertEqual(self.previous(newer=skipped), self.choice)
        self.assertIsNone(self.previous(newer=skipped | {"conclusion": "failure"}))
        self.assertIsNone(self.previous(artifact={"created_at": "2000-01-01T00:00:00Z"}))

    def test_force_untrusted_bases_and_reruns_always_build(self):
        with patch("scripts.ci.fingerprint.api") as api:
            for override in ({"GITHUB_EVENT_NAME": "pull_request"}, {"GITHUB_REF": "refs/heads/test"},
                             {"FORCE_BUILD": "true"}, {"GITHUB_RUN_ATTEMPT": "2"}):
                self.assertIsNone(plan("audio", "expected", self.env | override)[0])
            api.assert_not_called()

    def test_schedule_can_supply_and_consume_only_on_main(self):
        self.assertEqual(self.previous(run={"event": "schedule"}), self.choice)
        self.assertIsNone(self.previous(run={"event": "schedule", "head_branch": "test"}))
        self.env.update(GITHUB_EVENT_NAME="schedule")
        self.assertEqual(self.previous(), self.choice)
        stale = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)
        self.assertIsNone(self.previous(artifact={"created_at": stale.isoformat()}))
        failed = self.run | {"id": 41, "event": "schedule", "conclusion": "failure"}
        self.assertIsNone(self.previous(newer=failed))
        self.env.update(GITHUB_REF="refs/heads/test")
        self.assertIsNone(self.previous())

    def test_pr_can_only_reuse_successful_main_outputs(self):
        self.env.update(GITHUB_EVENT_NAME="pull_request", GITHUB_BASE_REF="main", GITHUB_REF="refs/pull/7/merge")
        self.assertEqual(self.previous(), self.choice)
        self.assertIsNone(self.previous(run={"event": "pull_request"}))

    def test_ignore_invalid_artifacts_and_untrusted_runs(self):
        for change in ({"name": "other"}, {"expired": True}, {"size_in_bytes": 0},
                       {"digest": None}, {"digest": "sha256:incomplete"},
                       {"created_at": "2999-01-01T00:00:00Z"}, {"expires_at": "2000-01-01T00:00:00Z"},
                       {"workflow_run": self.artifact["workflow_run"] | {"head_repository_id": 99}}):
            self.assertIsNone(self.previous(artifact=change), change)
        for change in ({"path": "other"}, {"event": "pull_request"}, {"head_branch": "feature"},
                       {"head_repository": {"id": 99}}, {"head_sha": "different"},
                       {"conclusion": "cancelled"}, {"status": "in_progress"}):
            self.assertIsNone(self.previous(run=change), change)

    def test_missing_or_broken_history_requires_build(self):
        with patch("scripts.ci.fingerprint.api", side_effect=[
                {"artifacts": []}, {}, {"artifacts": [None]}, subprocess.TimeoutExpired("gh", 20)]):
            for _ in range(4):
                self.assertIsNone(plan("audio", "expected", self.env)[0])
