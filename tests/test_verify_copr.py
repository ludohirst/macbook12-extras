# SPDX-License-Identifier: GPL-2.0-or-later
import hashlib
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
        self.plan = self.root / "plan"
        self.audio = self.driver("audio", "macbook12-audio", "0.1-9.fc45")
        self.wifi = self.driver("wifi", "macbook12-wifi", "1.0-6.fc45")
        self.plan.write_text(self.audio + self.wifi)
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
            "rpm": 'if [[ $1 == -qp ]]; then cat "${!#}"; else cat "$fixture/installed"; fi',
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

    def driver(self, ident, base, version, header=None):
        srpm = self.root / f"{base}-kmod-{version}.src.rpm"
        srpm.write_text(header or f"{base}-kmod 1 0:{version}\n")
        digest = hashlib.sha256(srpm.read_bytes()).hexdigest()
        return f"{ident} {base}-kmod {srpm.name} {digest} x86_64 akmod-{base} {base}\n"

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

    def test_only_selected_driver_with_unrelated_id(self):
        self.plan.write_text(self.driver("camera", "facetimehd", "2.0-1.fc45"))
        self.installed.write_text("facetimehd-0:2.0-1.fc45.x86_64\nakmod-facetimehd-0:2.0-1.fc45.x86_64\n")
        self.available.write_text(self.installed.read_text())
        run = self.verify()
        self.assertEqual(run.returncode, 0, run.stderr)
        calls = self.commands.read_text()
        self.assertIn(".includepkgs=akmod-facetimehd,facetimehd ", calls)
        self.assertNotIn("macbook12-", calls)

    def test_bad_plan_or_source_stops_before_dnf(self):
        for bad in ("", self.audio * 2, self.audio + "truncated", self.audio.replace("x86_64", "noarch"),
                    self.audio.replace("akmod-macbook12-audio", "--nogpgcheck"),
                    self.audio.replace("-0.1-9", "-../../0.1-9"),
                    self.driver("camera", "facetimehd", "2.0-1.fc45", "other-kmod 1 0:2.0-1.fc45")):
            with self.subTest(plan=bad):
                self.plan.write_text(bad)
                self.assertNotEqual(self.verify().returncode, 0)
                self.assertFalse(self.commands.exists())
        self.plan.write_text(self.audio)
        srpm = self.root / self.audio.split()[2]
        srpm.write_text(srpm.read_text() + "tampered payload\n")
        self.assertNotEqual(self.verify().returncode, 0)
        self.assertFalse(self.commands.exists())

    def test_stale_metadata_never_installs(self):
        self.available.write_text(self.available.read_text().replace("6.fc45", "5.fc45"))
        self.assertNotEqual(self.verify().returncode, 0)
        self.assertNotIn("--from-repo", self.commands.read_text())

    def test_missing_installed_rpm_fails(self):
        self.installed.write_text("")
        self.assertNotEqual(self.verify().returncode, 0)
        self.assertIn("--from-repo", self.commands.read_text())
