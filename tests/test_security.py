# SPDX-License-Identifier: GPL-2.0-or-later
"""Keep test workflows credential-free and their external tools pinned."""

import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import yaml


class SecurityPolicy(unittest.TestCase):
    def test_packit_builds_stay_local(self):
        config = yaml.safe_load(Path(".packit.yaml").read_text())
        self.assertTrue(config["preserve_spec"])
        job, = config["jobs"]
        self.assertEqual(job["job"], "copr_build")
        self.assertEqual(job["trigger"], "ignore")
        self.assertEqual(set(job["packages"]), {"audio", "wifi"})

    def test_workflows(self):
        for path in Path(".github/workflows").glob("*.yml"):
            with self.subTest(path=path):
                content = path.read_text()
                workflow = yaml.load(content, Loader=yaml.BaseLoader)
                self.assertEqual(workflow["permissions"], {"contents": "read"})
                self.assertLessEqual(set(workflow["on"]), {
                    "push", "pull_request", "workflow_dispatch", "schedule"
                })
                self.assertNotRegex(content, r"(?i)\bsecrets\s*[.\[]")
                for job in workflow["jobs"].values():
                    self.assertNotIn("environment", job)
                    self.assertNotIn("secrets", job)
                    self.assertNotIn("uses", job)
                    self.assertEqual(job["runs-on"], "ubuntu-24.04")
                    for permission, level in job.get("permissions", {}).items():
                        self.assertIn(permission, ("contents", "actions"))
                        self.assertEqual(level, "read")
                    for step in job["steps"]:
                        if "uses" in step:
                            self.assertRegex(step["uses"], r"^actions/[a-z/-]+@[a-f0-9]{40}$")
                            if step["uses"].startswith("actions/checkout@"):
                                self.assertEqual(step["with"]["persist-credentials"], "false")

    def test_daily_stable_kernel_check(self):
        path = Path(".github/workflows/fedora45.yml")
        workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
        self.assertRegex(workflow["on"]["schedule"][0]["cron"], r"^\d+ \d+ \* \* \*$")
        targets, = [s for s in workflow["jobs"]["plan"]["steps"] if s.get("id") == "targets"]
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

    def test_grype_scans_base_and_derived_images(self):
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
            [[ $image != macbook12-source-check ]]
        fi
        ;;
esac
""")
            engine.chmod(0o700)
            result = subprocess.run(["scripts/ci/scan-images.sh"], capture_output=True, text=True,
                                    env={**os.environ, "CONTAINER_ENGINE": str(engine)})
            self.assertEqual(result.returncode, 1)
            self.assertIn("finding in macbook12-source-check", result.stderr)
            builds = engine.with_suffix(".builds").read_text()
            scans = engine.with_suffix(".scans").read_text().splitlines()

        expected = [f"macbook12-{p.parent.name}" for p in Path("containers").glob("*/Dockerfile")]
        expected += ["macbook12-source-check", "macbook12-integration"]
        self.assertCountEqual(re.findall(r"--tag (\S+)", builds), expected)
        self.assertCountEqual([line.split()[0] for line in scans], expected)
        for line in scans:
            self.assertIn("--network none", line)
            self.assertIn("--only-fixed --fail-on high", line)
            self.assertEqual("--config /grype.yaml" in line, line.startswith("macbook12-packit "))
