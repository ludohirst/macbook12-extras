# SPDX-License-Identifier: GPL-2.0-or-later
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class VerifyCoprTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for driver in ("audio", "wifi"):
            (self.root / f"macbook12-{driver}-kmod-test.src.rpm").touch()
        self.commands = self.root / "commands"
        self.installed = self.root / "installed"
        self.installed.write_text(
            "macbook12-audio-0:0.1-9.fc45.x86_64\nakmod-macbook12-audio-0:0.1-9.fc45.x86_64\n"
            "macbook12-wifi-0:1.0-6.fc45.x86_64\nakmod-macbook12-wifi-0:1.0-6.fc45.x86_64\n"
        )
        self.available = self.root / "available"
        self.available.write_text(self.installed.read_text())
        for name, body in {
            "sleep": ":",
            "rpm": """
case "$*" in
    *audio-kmod-test*) echo 'macbook12-audio-kmod 1 0:0.1-9.fc45' ;;
    *wifi-kmod-test*) echo 'macbook12-wifi-kmod 1 0:1.0-6.fc45' ;;
    *) cat "$fixture/installed" ;;
esac""",
            "dnf": """
echo "$*" >> "$fixture/commands"
if [[ $* == *repoquery* ]]; then
    if [[ ! -e $fixture/retry ]]; then touch "$fixture/retry"; exit 1; fi
    cat "$fixture/available"
fi""",
        }.items():
            tool = self.root / name
            tool.write_text("#!/bin/bash\nset -eu\n" + body + "\n")
            tool.chmod(0o700)

    def verify(self):
        return subprocess.run(
            ["scripts/ci/verify-copr.sh", "owner/project", "fedora-45-x86_64", self.root],
            text=True, capture_output=True, timeout=10,
            env={"PATH": f"{self.root}:{os.environ['PATH']}", "fixture": str(self.root)},
        )

    def test_retry_then_signed_install_of_exact_versions(self):
        run = self.verify()
        self.assertEqual(run.returncode, 0, run.stderr)
        calls = self.commands.read_text()
        self.assertEqual(calls.count("repoquery"), 2)
        self.assertIn("copr enable owner/project fedora-45-x86_64", calls)
        install, = [line for line in calls.splitlines() if "--from-repo" in line]
        self.assertIn("--from-repo=copr:copr.fedorainfracloud.org:owner:project", install)
        self.assertIn("--setopt=copr:copr.fedorainfracloud.org:owner:project.pkg_gpgcheck=1", install)
        self.assertNotIn("--nogpgcheck", install)
        for nevra in self.installed.read_text().splitlines():
            self.assertIn(nevra, install)

    def test_stale_metadata_never_installs(self):
        self.available.write_text(self.available.read_text().replace("6.fc45", "5.fc45"))
        self.assertNotEqual(self.verify().returncode, 0)
        self.assertNotIn("--from-repo", self.commands.read_text())

    def test_missing_installed_rpm_fails(self):
        self.installed.write_text("")
        self.assertNotEqual(self.verify().returncode, 0)
        self.assertIn("--from-repo", self.commands.read_text())
