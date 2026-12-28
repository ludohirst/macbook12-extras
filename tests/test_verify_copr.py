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
        tweaks = self.root / "macbook12-tweaks-1.3-1.fc45.src.rpm"
        tweaks.write_text("macbook12-tweaks 1 0:1.3-1.fc45\n")
        digest = hashlib.sha256(tweaks.read_bytes()).hexdigest()
        self.plan.write_text(self.audio + self.wifi +
                             f"tweaks macbook12-tweaks {tweaks.name} {digest} noarch "
                             "macbook12-nvme macbook12-camera-config macbook12-cpu-resume macbook12-wifi-suspend\n")
        self.commands = self.root / "commands"
        self.installed = self.root / "installed"
        self.installed.write_text(
            "macbook12-audio-0:0.1-9.fc45.x86_64\nakmod-macbook12-audio-0:0.1-9.fc45.x86_64\n"
            "macbook12-wifi-0:1.0-6.fc45.x86_64\nakmod-macbook12-wifi-0:1.0-6.fc45.x86_64\n"
            "kmod-macbook12-audio-0:0.1-9.fc45.x86_64\nkmod-macbook12-wifi-0:1.0-6.fc45.x86_64\n"
            "macbook12-nvme-0:1.3-1.fc45.noarch\nmacbook12-camera-config-0:1.3-1.fc45.noarch\n"
            "macbook12-wifi-suspend-0:1.3-1.fc45.noarch\nmacbook12-cpu-resume-0:1.3-1.fc45.noarch\n"
        )
        self.available = self.root / "available"
        self.available.write_text(self.installed.read_text())
        self.baseline = self.root / "baseline"
        self.sources = self.root / "public-sources"
        self.sources.write_text(
            "macbook12-audio-kmod\nakmod-macbook12-audio = 0.1-9.fc45\nkmod-macbook12-audio = 0.1-9.fc45\n"
            "macbook12-audio = 0.1-9.fc45\n\nmacbook12-wifi-kmod\nakmod-macbook12-wifi = 1.0-6.fc45\n"
            "kmod-macbook12-wifi = 1.0-6.fc45\nmacbook12-wifi = 1.0-6.fc45\n\nmacbook12-tweaks\n"
            "macbook12-camera-config = 1.2-6.fc45\nmacbook12-nvme = 1.2-6.fc45\nmacbook12-wifi-suspend = 1.2-6.fc45\n"
        )
        for name, body in {
            "sleep": ":",
            "rpm": """
if [[ $1 == -qp ]]; then
    cat "${!#}"
elif [[ -e $fixture/baseline && ! -e $fixture/upgraded ]]; then
    cat "$fixture/baseline"
else
    cat "$fixture/installed"
fi""",
            "dnf": """
echo "$*" >> "$fixture/commands"
if [[ $* == *repoquery* ]]; then
    if [[ ! -e $fixture/retry ]]; then touch "$fixture/retry"; exit 1; fi
    if [[ $* == *--arch=src* && $* == *--repo=copr:* ]]; then
        cat "$fixture/public-sources"
    elif [[ -e $fixture/baseline && $* == *--repo=copr:* ]]; then
        cat "$fixture/baseline"
    else
        cat "$fixture/available"
    fi
elif [[ $* == *--from-repo=copr-stage* ]]; then
    if [[ -e $fixture/bad-signature ]]; then exit 1; fi
    if [[ $* == *" upgrade "* ]]; then touch "$fixture/upgraded"; fi
fi""",
        }.items():
            tool = self.root / name
            tool.write_text("#!/bin/bash\nset -eu\n" + body + "\n")
            tool.chmod(0o700)

    def driver(self, ident, base, version, header=None):
        srpm = self.root / f"{base}-kmod-{version}.src.rpm"
        srpm.write_text(header or f"{base}-kmod 1 0:{version}\n")
        digest = hashlib.sha256(srpm.read_bytes()).hexdigest()
        return f"{ident} {base}-kmod {srpm.name} {digest} x86_64 akmod-{base} {base} kmod-{base}\n"

    def verify(self, *args):
        return subprocess.run(
            ["scripts/ci/verify-copr.sh", "owner/project", "fedora-45-x86_64", self.root, *args],
            text=True, capture_output=True, timeout=10,
            env={"PATH": f"{self.root}:{os.environ['PATH']}", "fixture": str(self.root)},
        )

    def test_retry_then_signed_install_of_exact_versions(self):
        run = self.verify()
        self.assertEqual(run.returncode, 0, run.stderr)
        calls = self.commands.read_text()
        self.assertEqual(calls.count("repoquery"), 2)
        self.assertIn("--arch=x86_64,noarch", calls)
        self.assertIn("copr enable owner/project fedora-45-x86_64", calls)
        install, = [line for line in calls.splitlines() if "--from-repo" in line]
        self.assertIn("--from-repo=copr:copr.fedorainfracloud.org:owner:project", install)
        self.assertIn("--setopt=copr:copr.fedorainfracloud.org:owner:project.pkg_gpgcheck=1", install)
        self.assertNotIn("--nogpgcheck", install)
        for nevra in self.installed.read_text().splitlines():
            self.assertIn(nevra, install)

    def test_candidate_is_an_independent_signed_install(self):
        run = self.verify("candidate")
        self.assertEqual(run.returncode, 0, run.stderr)
        calls = self.commands.read_text()
        self.assertNotIn("copr enable", calls)
        url = "https://download.copr.fedorainfracloud.org/results/owner/project"
        for line in calls.splitlines():
            self.assertIn(f"--repofrompath=copr-stage,{url}/fedora-45-x86_64-devel/", line)
            self.assertIn(f"--setopt=copr-stage.gpgkey={url}/pubkey.gpg", line)
            self.assertIn("--setopt=copr-stage.pkg_gpgcheck=1", line)
            self.assertNotIn("--nogpgcheck", line)
        self.assertIn("--refresh", calls)
        self.assertIn("--repo=copr-stage repoquery", calls)
        install, = [line for line in calls.splitlines() if " install " in line]
        self.assertIn("--from-repo=copr-stage", install)
        for nevra in self.installed.read_text().splitlines():
            self.assertIn(nevra, install)

    def test_upgrade_checks_public_install_then_exact_candidate(self):
        self.baseline.write_text(self.installed.read_text().replace("6.fc45", "5.fc45"))
        run = self.verify("upgrade")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("wifi-0:1.0-5.fc45", run.stdout)
        self.assertIn("wifi-0:1.0-6.fc45", run.stdout)
        install, upgrade = [line for line in self.commands.read_text().splitlines() if "--from-repo" in line]
        self.assertIn("install --from-repo=copr:copr.fedorainfracloud.org:owner:project", install)
        self.assertIn(".pkg_gpgcheck=1", install)
        self.assertIn("--disable-repo=copr:copr.fedorainfracloud.org:owner:project", upgrade)
        self.assertIn("upgrade --no-allow-downgrade --from-repo=copr-stage", upgrade)
        self.assertIn("copr-stage.pkg_gpgcheck=1", upgrade)
        for nevra in self.installed.read_text().splitlines():
            self.assertIn(nevra, upgrade)

    def test_incomplete_baseline_stops_before_upgrade(self):
        self.baseline.write_text(self.installed.read_text().splitlines()[0] + "\n")
        self.assertNotEqual(self.verify("upgrade").returncode, 0)
        self.assertNotIn("copr-stage", self.commands.read_text())

    def test_upgrade_preserves_existing_packages_and_installs_new_cpu_rpm(self):
        cpu = "macbook12-cpu-resume-0:1.3-1.fc45.noarch"
        old = self.installed.read_text().replace(cpu + "\n", "").replace("1.3-1", "1.2-6")
        self.baseline.write_text(old)
        run = self.verify("upgrade")
        self.assertEqual(run.returncode, 0, run.stderr)
        initial, upgrade, add = [line for line in self.commands.read_text().splitlines() if "--from-repo" in line]
        self.assertNotIn("macbook12-cpu-resume", initial.split("--from-repo=")[1])
        self.assertNotIn(cpu, upgrade)
        self.assertIn("upgrade --no-allow-downgrade --from-repo=copr-stage", upgrade)
        for nevra in self.installed.read_text().splitlines():
            if nevra != cpu:
                self.assertIn(nevra, upgrade)
        self.assertIn("copr-stage.pkg_gpgcheck=1", add)
        self.assertIn("--disable-repo=copr:copr.fedorainfracloud.org:owner:project", add)
        self.assertTrue(add.endswith("install --no-allow-downgrade --from-repo=copr-stage " + cpu))
        self.installed.write_text(self.installed.read_text().replace(cpu + "\n", ""))
        (self.root / "upgraded").unlink()
        self.assertNotEqual(self.verify("upgrade").returncode, 0)

    def test_missing_rpm_rejected_when_already_declared_or_sources_inconsistent(self):
        self.baseline.write_text("".join(line for line in self.available.read_text().splitlines(True)
                                         if "cpu-resume" not in line).replace("1.3-1", "1.2-6"))
        public = self.sources.read_text()
        for metadata in (public + "macbook12-cpu-resume = 1.2-6.fc45\n", public + "other = 1.2-6.fc45\n",
                         public.split("macbook12-tweaks")[0], public.replace("macbook12-nvme", "different"), ""):
            with self.subTest(metadata=metadata):
                self.sources.write_text(metadata)
                self.assertNotEqual(self.verify("upgrade").returncode, 0)
                self.assertNotIn("--from-repo", self.commands.read_text())

    def test_upgrade_leaving_newer_installed_packages_fails(self):
        self.baseline.write_text(self.available.read_text().replace("6.fc45", "7.fc45"))
        self.installed.write_text(self.baseline.read_text())
        self.assertNotEqual(self.verify("upgrade").returncode, 0)

    def test_candidate_rejects_failed_transaction_or_stale_metadata(self):
        (self.root / "bad-signature").touch()
        self.assertNotEqual(self.verify("candidate").returncode, 0)
        self.assertIn("--from-repo=copr-stage", self.commands.read_text())
        self.commands.unlink()
        self.available.write_text(self.available.read_text().replace("6.fc45", "5.fc45"))
        self.assertNotEqual(self.verify("candidate").returncode, 0)
        self.assertNotIn("--from-repo", self.commands.read_text())

    def test_unknown_mode_is_rejected_before_dnf(self):
        self.assertNotEqual(self.verify("unknown").returncode, 0)
        self.assertFalse(self.commands.exists())

    def test_only_selected_driver_with_unrelated_id(self):
        self.plan.write_text(self.driver("camera", "facetimehd", "2.0-1.fc45"))
        self.installed.write_text("facetimehd-0:2.0-1.fc45.x86_64\nakmod-facetimehd-0:2.0-1.fc45.x86_64\n"
                                  "kmod-facetimehd-0:2.0-1.fc45.x86_64\n")
        self.available.write_text(self.installed.read_text())
        run = self.verify()
        self.assertEqual(run.returncode, 0, run.stderr)
        calls = self.commands.read_text()
        self.assertIn(".includepkgs=akmod-facetimehd,facetimehd,kmod-facetimehd ", calls)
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

    def test_missing_tweak_or_metapackage_never_installs(self):
        for name in ("macbook12-wifi-suspend", "kmod-macbook12-audio", "macbook12-cpu-resume"):
            with self.subTest(name=name):
                self.available.write_text("".join(line for line in self.installed.read_text().splitlines(True)
                                                  if not line.startswith(name + "-")))
                self.assertNotEqual(self.verify().returncode, 0)
                self.assertNotIn("--from-repo", self.commands.read_text())

    def test_missing_installed_rpm_fails(self):
        self.installed.write_text("")
        self.assertNotEqual(self.verify().returncode, 0)
        self.assertIn("--from-repo", self.commands.read_text())
