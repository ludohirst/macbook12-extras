# SPDX-License-Identifier: GPL-2.0-or-later
"""Keep test workflows credential-free and their external tools pinned."""

import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import yaml

from scripts.ci.packages import discover, publication


class SecurityPolicy(unittest.TestCase):
    def test_only_cancel_superseded_pull_requests(self):
        first_pr_run = "github.event_name == 'pull_request' && github.run_attempt == '1'"
        workflows = Path(".github/workflows")
        fedora = yaml.load((workflows / "fedora45.yml").read_text(), Loader=yaml.BaseLoader)
        scan = yaml.load((workflows / "container-security.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertIn("pull_request", fedora["on"])
        self.assertEqual(fedora["concurrency"], {
            "group": "${{ github.workflow }}-${{ " + first_pr_run + " && github.ref || github.run_id }}",
            "cancel-in-progress": "${{ " + first_pr_run + " }}",
        })
        self.assertEqual(set(scan["on"]), {"schedule", "workflow_dispatch", "push"})
        self.assertNotIn("concurrency", scan)

    def test_only_main_can_publish_scanned_builders(self):
        workflows = Path(".github/workflows")
        fedora = yaml.load((workflows / "fedora45.yml").read_text(), Loader=yaml.BaseLoader)
        scan = yaml.load((workflows / "container-security.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(scan["on"]["push"]["branches"], ["main"])
        self.assertEqual(scan["on"]["schedule"], [{"cron": "17 6 * * 0"}, {"cron": "17 6 * * 3"}])
        job = scan["jobs"]["scan"]
        self.assertEqual(job["if"], "github.repository == 'ludohirst/macbook12-extras' && github.ref == 'refs/heads/main'")
        self.assertEqual(job["permissions"], {"actions": "read", "contents": "read", "packages": "write"})
        check, push, record = job["steps"][-3:]
        self.assertEqual(job["steps"][0]["with"]["fetch-depth"], "0")
        self.assertEqual(check["env"]["BASE_SHA"], "${{ github.event.before }}")
        self.assertEqual(check["env"]["BUILDERS_ONLY"], "${{ github.event.schedule == '17 6 * * 3' }}")
        self.assertIn('images="mock packit"', check["run"])
        self.assertIn("python3 -m scripts.ci.fingerprint --images", check["run"])
        self.assertIn('scripts/ci/scan-images.sh "$images"', check["run"])
        self.assertNotIn("continue-on-error", check)
        self.assertEqual(push["run"], "python3 -m scripts.ci.builders publish")
        self.assertEqual(push["if"], f"steps.{check['id']}.outputs.builders == 'true'")
        self.assertEqual(record["if"], "steps.publish.outputs.receipt != ''")
        self.assertEqual(record["with"]["name"], "${{ steps.publish.outputs.receipt }}")
        pr = fedora["jobs"]["scan"]
        self.assertEqual(pr["if"], "needs.plan.outputs.scan == 'true'")
        self.assertEqual(pr["steps"][-1]["run"], 'scripts/ci/scan-images.sh "$IMAGES"')
        self.assertEqual(pr["steps"][-1]["env"]["IMAGES"], "${{ needs.plan.outputs.images }}")
        self.assertEqual(fedora["jobs"]["plan"]["outputs"]["images"], "${{ steps.check.outputs.images }}")
        self.assertEqual(fedora["jobs"]["packages"]["permissions"], {"contents": "read", "packages": "read"})

    def test_only_direct_publication_to_testing(self):
        config = yaml.safe_load(Path(".packit.yaml").read_text())
        self.assertTrue(config["preserve_spec"])
        job, = config["jobs"]
        self.assertEqual(job["job"], "copr_build")
        self.assertEqual(job["trigger"], "ignore")
        packages = discover(Path("."))
        plan = publication(Path("."), packages)
        self.assertEqual(list(plan["packages"]), job["packages"])
        for package in packages:
            if package["id"] in job["packages"]:
                self.assertEqual(plan["packages"][package["id"]]["install"], package["binaries"])
        self.assertEqual(plan["project"], "ludohirst/macbook12-extras-testing")
        self.assertEqual(plan["chroot"], "fedora-45-x86_64")
        workflow = yaml.load(Path(".github/workflows/fedora45.yml").read_text(), Loader=yaml.BaseLoader)
        publish = workflow["jobs"]["publish"]
        self.assertEqual(publish["environment"], "copr-publish")
        self.assertFalse({"PROJECT", "CHROOT"} & publish.get("env", {}).keys())
        stage, = [s for s in publish["steps"] if "integration_inputs --publish" in s.get("run", "")]
        self.assertEqual(stage["env"]["RPM_BUILDERS"], "${{ needs.plan.outputs.builders }}")
        self.assertLess(stage["run"].index("builders verify"), stage["run"].index("integration_inputs --publish"))
        self.assertNotIn("continue-on-error", stage)
        self.assertEqual(stage["env"]["EXPECTED_SRPMS"], "${{ needs.integration.outputs.srpms }}")
        self.assertEqual(set(publish["needs"]), {"plan", "integration"})
        self.assertEqual(publish["if"], (
            "!cancelled() && needs.integration.result == 'success' && "
            "github.repository == 'ludohirst/macbook12-extras' && github.ref == 'refs/heads/main' && "
            "(github.event_name == 'push' || github.event_name == 'schedule')"
        ))
        self.assertEqual(publish["concurrency"]["cancel-in-progress"], "false")
        submit, promote = [s for s in publish["steps"] if "COPR_CONFIG" in s.get("env", {})]
        self.assertLess(publish["steps"].index(stage), publish["steps"].index(submit))
        self.assertNotIn("if", submit)
        self.assertIn("if [[ -n $UPLOAD ]]", submit["run"])
        self.assertIn("scripts/ci/run-copr.sh auth", submit["run"])
        self.assertEqual(submit["env"]["COPR_CONFIG"], "${{ secrets.COPR_PUBLISH_CONFIG }}")
        self.assertIn("scripts/ci/run-copr.sh submit", submit["run"])
        self.assertEqual(promote["env"]["COPR_CONFIG"], submit["env"]["COPR_CONFIG"])
        self.assertEqual(promote["if"], "steps.staged.outputs.promote == 'true'")
        self.assertIn('scripts/ci/run-copr.sh promote "$BASELINE" "$SNAPSHOT"', promote["run"])
        steps = publish["steps"]
        inspect, install, upgrade, head = steps[steps.index(submit)+1:steps.index(promote)]
        self.assertIn("run-copr.sh inspect", inspect["run"])
        self.assertEqual(install["if"], promote["if"])
        self.assertIn("verify candidate", install["run"])
        self.assertEqual(upgrade["if"], "steps.staged.outputs.upgrade == 'true'")
        self.assertIn("verify upgrade", upgrade["run"])
        self.assertEqual(head["if"], promote["if"])
        self.assertIn('commits/main" --jq .sha)" = "$GITHUB_SHA"', head["run"])
        for gate in (inspect, install, upgrade, head):
            self.assertNotIn("continue-on-error", gate)
        public = steps[steps.index(promote)+1]["run"]
        self.assertLess(public.index('confirm "$SNAPSHOT"'), public.index("verify public"))

    def test_upstream_app(self):
        path = Path(".github/workflows/upstream-pr.yml")
        workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(set(workflow["on"]), {"workflow_dispatch", "workflow_call"})
        app = workflow["jobs"]["app"]
        self.assertEqual(app["environment"], "upstream-driver")
        self.assertEqual(app["if"], (
            "github.repository == 'ludohirst/macbook12-extras' && github.ref == 'refs/heads/main' && "
            "(github.event_name == 'schedule' || github.event_name == 'push' || github.event_name == 'workflow_dispatch')"
        ))
        token, = [s for s in app["steps"] if s.get("id") == "app"]
        self.assertTrue(token["uses"].startswith("actions/create-github-app-token@"))
        self.assertEqual(token["with"], {
            "client-id": "${{ vars.UPSTREAM_APP_CLIENT_ID }}",
            "private-key": "${{ secrets.UPSTREAM_APP_PRIVATE_KEY }}",
            "permission-contents": "write", "permission-pull-requests": "write",
        })
        verify, = [s for s in app["steps"] if s.get("id") == "verify"]
        self.assertIn(".total_count == 1", verify["run"])
        self.assertIn("git push --dry-run", verify["run"])
        propose, = [s for s in app["steps"] if "propose.sh" in s.get("run", "")]
        self.assertEqual(propose["if"], "github.event_name == 'schedule' || github.event_name == 'push'")
        self.assertLess(app["steps"].index(verify), app["steps"].index(propose))
        self.assertIn("auto-merge.sh verify", verify["run"])
        fedora = yaml.load((path.parent / "fedora45.yml").read_text(), Loader=yaml.BaseLoader)
        guard, = [s for s in fedora["jobs"]["plan"]["steps"] if "verify-pr" in s.get("run", "")]
        self.assertIn("github.event.pull_request.user.login == 'lh-mac12-upstream-driver[bot]'", guard["if"])
        self.assertIn('git show "$BASE_SHA:scripts/upstream/pins.py"', guard["run"])
        self.assertEqual(guard["env"]["BASE_SHA"], "${{ github.event.pull_request.base.sha }}")

    def test_dependabot_merge_runs_only_from_main(self):
        path = Path(".github/workflows/dependabot-merge.yml")
        workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(set(workflow["on"]), {"schedule", "workflow_dispatch"})
        self.assertFalse(workflow["on"]["workflow_dispatch"])
        job = workflow["jobs"]["merge"]
        self.assertEqual(job["if"], "github.repository == 'ludohirst/macbook12-extras' && github.ref == 'refs/heads/main'")
        self.assertEqual(job["environment"], "upstream-driver")
        checkout, plan, app, merge = job["steps"]
        self.assertEqual(checkout["with"], {"persist-credentials": "false"})
        self.assertEqual(plan["env"], {"GH_TOKEN": "${{ github.token }}"})
        self.assertIn("scripts/upstream/dependabot.py", plan["run"])
        self.assertTrue(app["uses"].startswith("actions/create-github-app-token@"))
        self.assertEqual(app["with"], {
            "client-id": "${{ vars.UPSTREAM_APP_CLIENT_ID }}",
            "private-key": "${{ secrets.UPSTREAM_APP_PRIVATE_KEY }}",
            "permission-contents": "write", "permission-pull-requests": "write",
        })
        self.assertEqual(merge["env"]["GH_TOKEN"], "${{ steps.app.outputs.token }}")
        self.assertIn('if [[ $GITHUB_EVENT_NAME == schedule ]]; then', merge["run"])
        self.assertIn('auto-merge.sh dependabot "$NUMBER" "$SHA"', merge["run"])
        self.assertIn('auto-merge.sh verify', merge["run"])

    def test_monitor_only_tracks_main_without_release_secrets(self):
        workflow = yaml.load(Path(".github/workflows/monitor.yml").read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(set(workflow["on"]), {"schedule", "workflow_dispatch", "push"})
        self.assertEqual(workflow["on"]["push"]["branches"], ["main"])
        self.assertEqual(workflow["concurrency"], {"group": "release-monitor", "cancel-in-progress": "false"})
        job, = workflow["jobs"].values()
        self.assertEqual(job["if"], "github.repository == 'ludohirst/macbook12-extras' && github.ref == 'refs/heads/main'")
        self.assertEqual(job["permissions"], {"actions": "read", "contents": "read", "checks": "read",
                                              "pull-requests": "read", "issues": "write"})
        self.assertEqual(job["steps"][-1]["run"], "/usr/bin/python3 -m scripts.ci.monitor")

    def test_workflows(self):
        privileged = {"fedora45.yml": "publish", "upstream-pr.yml": "app", "dependabot-merge.yml": "merge"}
        for path in Path(".github/workflows").glob("*.yml"):
            with self.subTest(path=path):
                content = path.read_text()
                workflow = yaml.load(content, Loader=yaml.BaseLoader)
                self.assertEqual(workflow["permissions"], {"contents": "read"})
                events = {"push", "pull_request", "workflow_dispatch", "schedule"}
                if path.name in {"upstream-pr.yml", "upstream-audio.yml", "upstream-wifi.yml"}:
                    events.add("workflow_call")
                self.assertLessEqual(set(workflow["on"]), events)
                references = re.findall(r"(?i)\bsecrets\s*[.\[]", content)
                self.assertEqual(len(references), 2 if path.name == "fedora45.yml" else int(path.name in privileged))
                calls = {}
                if path.name == "upstream-refresh.yml":
                    self.assertEqual(workflow["on"], {"push": {"branches": ["main"]}})
                    for driver in ("audio", "wifi"):
                        calls[driver] = {"needs": "pending", "if": f"needs.pending.outputs.{driver} == 'true'",
                                         "uses": f"$/.github/workflows/upstream-{driver}.yml"}
                elif path.name in {"upstream-audio.yml", "upstream-wifi.yml"}:
                    self.assertEqual(set(workflow["on"]), {"schedule", "workflow_dispatch", "workflow_call"})
                    calls["propose"] = {
                        "needs": "preview",
                        "if": "github.event_name != 'workflow_dispatch' && needs.preview.outputs.pins != ''",
                        "uses": "$/.github/workflows/upstream-pr.yml",
                        "with": {"driver": path.stem.removeprefix("upstream-"),
                                 "pins": "${{ needs.preview.outputs.pins }}"},
                    }
                self.assertEqual({k: j for k, j in workflow["jobs"].items() if "uses" in j}, calls)
                for name, job in workflow["jobs"].items():
                    if privileged.get(path.name) != name:
                        self.assertNotIn("environment", job)
                    self.assertNotIn("secrets", job)
                    if name in calls:
                        continue
                    self.assertNotIn("uses", job)
                    self.assertEqual(job["runs-on"], "ubuntu-24.04")
                    for permission, level in job.get("permissions", {}).items():
                        if permission == "issues":
                            self.assertEqual((path.name, name, level), ("monitor.yml", "monitor", "write"))
                            continue
                        if permission == "packages":
                            self.assertIn((path.name, name, level), {
                                ("container-security.yml", "scan", "write"),
                                ("fedora45.yml", "packages", "read"),
                            })
                            continue
                        allowed = {
                            "upstream-refresh.yml": ("pull-requests",),
                            "dependabot-merge.yml": ("contents", "pull-requests", "checks"),
                            "monitor.yml": ("contents", "pull-requests", "checks", "actions"),
                        }.get(path.name, ("contents", "actions"))
                        self.assertIn(permission, allowed)
                        self.assertEqual(level, "read")
                    for step in job["steps"]:
                        if "uses" in step:
                            self.assertRegex(step["uses"], r"^actions/[a-z/-]+@[a-f0-9]{40}$")
                            if step["uses"].startswith("actions/checkout@"):
                                self.assertEqual(step["with"]["persist-credentials"], "false")

    def test_daily_stable_kernel_check(self):
        path = Path(".github/workflows/fedora45.yml")
        workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        daily, weekly = workflow["on"]["schedule"]
        self.assertEqual(daily["cron"], "47 7 * * 1-6")
        self.assertEqual(weekly["cron"], "47 7 * * 0")
        steps = workflow["jobs"]["plan"]["steps"]
        schedule, = [s for s in steps if s.get("id") == "schedule"]
        self.assertIn(f"github.event.schedule == '{weekly['cron']}'", schedule["env"]["FORCE_BUILD"])
        targets, = [s for s in steps if s.get("id") == "targets"]
        self.assertIn("|| 'stable'", targets["env"]["CHANNEL"])

    def test_scanned_images_are_pinned_and_monitored(self):
        policy = yaml.safe_load(Path(".github/dependabot.yml").read_text())
        docker, = [u for u in policy["updates"] if u["package-ecosystem"] == "docker"]
        files = list(Path("containers").glob("*/Dockerfile"))
        self.assertEqual(set(docker["directories"]), {"/" + str(p.parent) for p in files})
        for path in files:
            bases = re.findall(r"(?im)^FROM\s+(\S+)", path.read_text())
            self.assertTrue(bases)
            for base in bases:
                self.assertRegex(base, r"@sha256:[a-f0-9]{64}$")

    def scan_images(self, *scope, failure=""):
        with tempfile.TemporaryDirectory() as tmp:
            engine = Path(tmp) / "engine"
            engine.write_text("""#!/usr/bin/env bash
set -eu
case $1 in
    build)
        echo "$*" >> "$0.builds"
        if [[ $* == *' -f - '* ]]; then grep -qx 'FROM macbook12-fedora45'; fi
        ;;
    save) echo "$2" > "$0.image" ;;
    run)
        if [[ $* == *docker-archive:* ]]; then
            image=$(<"$0.image")
            echo "$image $*" >> "$0.scans"
            [[ $image != "$FAIL_IMAGE" ]]
        fi
        ;;
esac
""")
            engine.chmod(0o700)
            output = Path(tmp) / "output"
            output.touch()
            result = subprocess.run(["scripts/ci/scan-images.sh", *scope], capture_output=True, text=True,
                                    env={**os.environ, "CONTAINER_ENGINE": str(engine), "GITHUB_OUTPUT": str(output),
                                         "FAIL_IMAGE": failure})
            self.assertEqual(result.returncode, int(bool(failure)), result.stderr)
            if failure:
                self.assertIn(f"finding in {failure}", result.stderr)
            builds = engine.with_suffix(".builds").read_text()
            scans = engine.with_suffix(".scans").read_text().splitlines()
            return re.findall(r"--tag (\S+)", builds), scans, output.read_text()

    def test_grype_scans_base_and_derived_images(self):
        builds, scans, output = self.scan_images()
        expected = [f"macbook12-{p.parent.name}" for p in Path("containers").glob("*/Dockerfile")]
        expected += ["macbook12-source-check", "macbook12-integration", "macbook12-copr"]
        self.assertCountEqual(builds, expected)
        self.assertEqual(output, "builders=true\n")
        self.assertCountEqual([line.split()[0] for line in scans], expected)
        for line in scans:
            self.assertIn("--network none", line)
            self.assertIn("--only-fixed --fail-on high", line)
            self.assertEqual("--config /grype.yaml" in line, line.startswith("macbook12-packit "))

    def test_grype_builds_only_selected_images_and_prerequisites(self):
        for scope, prerequisites in (("audit", []), ("integration", ["fedora45"]),
                                     ("copr integration source-check", ["fedora45"]),
                                     ("copr fedora45 integration source-check", []),
                                     ("mock", []), ("mock packit", [])):
            with self.subTest(scope=scope):
                builds, scans, output = self.scan_images(scope)
                expected = ["macbook12-" + name for name in scope.split()]
                self.assertCountEqual(builds, expected + ["macbook12-" + name for name in ["grype", *prerequisites]])
                self.assertCountEqual([line.split()[0] for line in scans], expected)
                self.assertEqual(output, "builders=true\n" if scope == "mock packit" else "")

    def test_any_scan_failure_blocks_publishing(self):
        for scope, failure in (("all", "macbook12-source-check"), ("mock packit", "macbook12-packit")):
            with self.subTest(failure=failure):
                _, _, output = self.scan_images(scope, failure=failure)
                self.assertEqual(output, "")
