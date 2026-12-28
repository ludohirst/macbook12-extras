# SPDX-License-Identifier: GPL-2.0-or-later
import datetime as dt
from dataclasses import replace
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts.ci import copr

PROJECT = "ludohirst/macbook12-extras-testing"
CHROOT = "fedora-45-x86_64"
AUDIO = "macbook12-audio-kmod"
CONFIG = f"""[copr-cli]
login = example
token = placeholder
username = ludohirst
copr_url = {copr.BASE}
"""


class CoprTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(copr, "SOURCES", self.root))
        self.plan = self.root / "plan"
        self.audio = self.stage("audio", "macbook12-audio")
        self.wifi = self.stage("wifi", "macbook12-wifi")
        self.api = self.enterContext(patch.object(copr, "api"))
        self.query = self.enterContext(patch("subprocess.check_output"))
        self.query.side_effect = lambda cmd, **kw: cmd[-1].name.split("-1.0")[0] + " 1 0 1.0 9.fc45"
        self.build = self.enterContext(patch("subprocess.run"))
        self.enterContext(patch("sys.stderr", new=io.StringIO()))

    def stage(self, driver, base):
        source = self.root / f"{base}-kmod-1.0-9.fc45.src.rpm"
        source.write_text(driver)
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        with self.plan.open("a") as stream:
            print(driver, f"{base}-kmod", source.name, digest, "x86_64", f"akmod-{base}", base, file=stream)
        return source

    def existing(self, release="9.fc45", state="succeeded"):
        success = {"id": 32, "state": "succeeded", "chroots": [CHROOT]}
        builds = {"latest": {"id": 33, "state": state}, "latest_succeeded": success}
        src = {"name": AUDIO, "arch": "src", "epoch": None, "version": "1.0", "release": release}
        self.api.side_effect = [{"items": [{"name": AUDIO, "builds": builds}]},
                                {CHROOT: {"packages": [src]}}]

    def test_first_publication(self):
        self.api.return_value = {"items": []}
        self.assertEqual(copr.plan(PROJECT, CHROOT), "audio,wifi")
        self.build.assert_not_called()

    def test_only_final_tweaks_build_can_coexist_with_all_five_replacements(self):
        names = ("nvme", "wifi-suspend", "cpu-resume", "efi-resume", "camera-config")
        sources = [copr.Source(f"macbook12-{name}", self.root, ("0", "1.4", "2.fc45"),
                               "noarch", (f"macbook12-{name}",)) for name in names]
        packages = {source.name: {} for source in sources}
        self.assertFalse(copr.check_packages(PROJECT, CHROOT, packages, sources))
        final = {"id": 11606047, "state": "succeeded", "chroots": [CHROOT]}
        builds = {"latest": final, "latest_succeeded": final}
        packages["macbook12-tweaks"] = {"builds": builds}
        self.assertTrue(copr.check_packages(PROJECT, CHROOT, packages, sources))
        for project, chroot, inventory, plan in (
            ("another/project", CHROOT, packages, sources),
            (PROJECT, "fedora-46-x86_64", packages, sources),
            (PROJECT, CHROOT, packages | {"other": {}}, sources),
            (PROJECT, CHROOT, {k: v for k, v in packages.items() if k != sources[-1].name}, sources[:-1]),
            (PROJECT, CHROOT, packages, [*sources[:-1], replace(sources[-1], binaries=("other",))]),
            (PROJECT, CHROOT, packages, [*sources[:-1], replace(sources[-1], evr=("0", "1.4", "1.fc45"))]),
        ):
            with self.assertRaises(ValueError):
                copr.check_packages(project, chroot, inventory, plan)
        for field in builds:
            for build in (None, final | {"id": 11606048}, final | {"state": "failed"}):
                with patch.dict(builds, {field: build}), self.assertRaises(ValueError):
                    copr.check_packages(PROJECT, CHROOT, packages, sources)

    def test_publish_only_new_noarch_tweaks(self):
        source = self.root / "macbook12-tweaks-1.0-9.fc45.src.rpm"
        source.write_text("tweaks")
        with self.plan.open("a") as stream:
            print("tweaks macbook12-tweaks", source.name, hashlib.sha256(source.read_bytes()).hexdigest(),
                  "noarch macbook12-nvme macbook12-camera-config macbook12-wifi-suspend", file=stream)
        entries, results = [], []
        for idx, package in enumerate((AUDIO, "macbook12-wifi-kmod")):
            build = {"id": idx + 1, "state": "succeeded", "chroots": [CHROOT]}
            entries.append({"name": package, "builds": {"latest": build, "latest_succeeded": build}})
            results.append({CHROOT: {"packages": [{"arch": "src", "name": package, "epoch": None,
                                                  "version": "1.0", "release": "9.fc45"}]}})
        self.api.side_effect = [{"items": entries}, *results]
        self.assertEqual(copr.plan(PROJECT, CHROOT), "tweaks")
        self.build.return_value = Mock(stdout="", returncode=0)
        with patch("sys.stdin", io.StringIO(CONFIG)), patch("sys.stdout", io.StringIO()), \
                patch.object(copr, "credential", return_value=CONFIG):
            copr.submit(PROJECT, CHROOT, "tweaks")
        self.build.assert_called_once()
        self.assertEqual(self.build.call_args.args[0][-1], source)

    def test_retry_after_partial_success(self):
        self.existing(state="failed")
        self.assertEqual(copr.plan(PROJECT, CHROOT), "wifi")
        self.api.assert_called_with("build/built-packages/32")

    def test_upgrade(self):
        self.existing("8.fc45")
        self.assertEqual(copr.plan(PROJECT, CHROOT), "audio,wifi")

    def test_failed_first_build_is_retried(self):
        builds = {"latest": {"id": 1, "state": "failed"}, "latest_succeeded": None}
        self.api.return_value = {"items": [{"name": AUDIO, "builds": builds}]}
        self.assertEqual(copr.plan(PROJECT, CHROOT), "audio,wifi")

    def test_downgrade_active_or_invalid_response_stops(self):
        self.existing("10.fc45")
        with self.assertRaisesRegex(ValueError, "downgrade"):
            copr.plan(PROJECT, CHROOT)
        self.existing(state="running")
        with self.assertRaisesRegex(ValueError, "active"):
            copr.plan(PROJECT, CHROOT)
        self.api.side_effect = [{}]
        with self.assertRaises(KeyError):
            copr.plan(PROJECT, CHROOT)
        self.build.assert_not_called()

    def test_unexpected_package(self):
        self.query.side_effect = None
        self.query.return_value = "other-package 1 0 1.0 9.fc45"
        with self.assertRaisesRegex(ValueError, "Unexpected source RPM"):
            copr.plan(PROJECT, CHROOT)
        self.api.assert_not_called()
        self.build.assert_not_called()

    def test_third_driver_with_independent_source_name(self):
        camera = self.stage("camera", "facetimehd")
        self.api.return_value = {"items": []}
        self.assertEqual(copr.plan(PROJECT, CHROOT), "audio,wifi,camera")
        self.build.return_value = Mock(stdout="", returncode=0)
        with patch("sys.stdin", io.StringIO(CONFIG)), patch("sys.stdout", io.StringIO()), \
                patch.object(copr, "credential", return_value=CONFIG):
            copr.submit(PROJECT, CHROOT, "camera")
        self.build.assert_called_once()
        self.assertEqual(self.build.call_args.args[0][-1], camera)

    def test_invalid_plan_or_selection_stops_before_credentials(self):
        original = self.plan.read_text()
        with patch.object(copr, "credential") as credential:
            for selection in ("tweaks", "wifi,wifi", "audio,tweaks", ""):
                with self.subTest(selection=selection), self.assertRaisesRegex(ValueError, "selection"):
                    copr.submit(PROJECT, CHROOT, selection)
            for data in ("", original * 2, original.replace("x86_64", "aarch64"),
                         original.replace(self.wifi.name, "../" + self.wifi.name)):
                self.plan.write_text(data)
                with self.assertRaises(ValueError):
                    copr.submit(PROJECT, CHROOT, "wifi")
            credential.assert_not_called()
        self.build.assert_not_called()

    def test_submission_rechecks_sources_before_any_upload(self):
        self.api.return_value = {"items": []}
        selection = copr.plan(PROJECT, CHROOT)
        with patch.object(copr, "credential") as credential:
            self.wifi.write_text("changed")
            with self.assertRaisesRegex(ValueError, "digest"):
                copr.submit(PROJECT, CHROOT, selection)
            self.wifi.unlink()
            with self.assertRaisesRegex(ValueError, "Invalid source RPM"):
                copr.submit(PROJECT, CHROOT, "wifi")
            self.wifi.symlink_to(self.audio)
            with self.assertRaisesRegex(ValueError, "Invalid source RPM"):
                copr.submit(PROJECT, CHROOT, "wifi")
            self.wifi.unlink()
            self.wifi.write_text("wifi")
            self.query.side_effect = lambda *a, **kw: "macbook12-audio-kmod 1 0 1.0 8.fc45"
            with self.assertRaisesRegex(ValueError, "Unexpected source RPM"):
                copr.submit(PROJECT, CHROOT, selection)
            credential.assert_not_called()
        self.build.assert_not_called()

    def test_only_selected_source_reaches_client(self):
        paths = []

        def upload(cmd, **kwargs):
            path = Path(cmd[2])
            paths.append(path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(cmd[3:], ["build", "--chroot", CHROOT, PROJECT, self.wifi])
            self.assertNotIn("placeholder", str(cmd))
            return Mock(stdout="Created builds: 123", returncode=0)

        self.build.side_effect = upload
        with patch("sys.stdin", io.StringIO(CONFIG)), patch("sys.stdout", io.StringIO()) as report, \
                patch.object(copr, "credential", return_value=CONFIG):
            copr.submit(PROJECT, CHROOT, "wifi")
        self.assertIn("/build/123/", report.getvalue())
        self.assertFalse(paths[0].exists())
        self.build.assert_called_once()

    def test_check_only_warns_near_expiry_and_never_calls_the_cli(self):
        self.api.return_value = {"full_name": PROJECT, "storage": "pulp", "devel_mode": True,
                                 "chroot_repos": {CHROOT: f"https://download.copr.fedorainfracloud.org/results/{PROJECT}/{CHROOT}/"}}
        http = Mock(RequestException=OSError)
        http.get.return_value.status_code = 200
        http.get.return_value.json.return_value = {"name": "ludohirst"}
        today = dt.datetime.now(dt.timezone.utc).date()
        for days in (None, 21, 30):
            raw = CONFIG if days is None else CONFIG + f"# expiration date: {today + dt.timedelta(days=days)}\n"
            with self.subTest(days=days), patch.dict("sys.modules", requests=http), \
                    patch("sys.stdin", io.StringIO(raw)), patch("sys.stdout", io.StringIO()) as output:
                copr.main(PROJECT, CHROOT, "auth")
                self.assertIn("credential verified", output.getvalue())
                self.assertEqual("::warning::" in output.getvalue(), days != 30)
                self.assertEqual("expiry unknown" in output.getvalue(), days is None)
                self.assertEqual("renewal due" in output.getvalue(), days == 21)
                self.assertEqual("::notice::COPR token valid" in output.getvalue(), days == 30)
        self.assertEqual(http.get.call_count, 3)
        self.build.assert_not_called()

    def test_credential_rejection_is_distinct_from_an_outage(self):
        http = Mock(RequestException=OSError)
        with patch.dict("sys.modules", requests=http), patch("sys.stdout", io.StringIO()):
            for code, message in ((401, "Renew COPR_PUBLISH_CONFIG"), (403, "Renew COPR_PUBLISH_CONFIG"),
                                  (503, "HTTP 503")):
                http.get.return_value.status_code = code
                with self.subTest(code=code), self.assertRaisesRegex(SystemExit, message) as exc:
                    copr.credential(CONFIG, "ludohirst")
                self.assertNotIn("placeholder", str(exc.exception))
            http.get.side_effect = OSError("placeholder")
            with self.assertRaisesRegex(SystemExit, "Cannot reach") as exc:
                copr.credential(CONFIG, "ludohirst")
            self.assertNotIn("placeholder", str(exc.exception))
        self.build.assert_not_called()

    def test_credentials_checked_before_submission(self):
        http = Mock(RequestException=OSError)
        http.get.return_value.status_code = 200
        http.get.return_value.json.return_value = {"name": "other"}
        with patch.dict("sys.modules", requests=http), patch("sys.stdout", io.StringIO()):
            for raw in (CONFIG.replace(copr.BASE, "https://example.com"), "invalid", CONFIG):
                with patch("sys.stdin", io.StringIO(raw)), self.assertRaises(SystemExit):
                    copr.submit(PROJECT, CHROOT, "audio")
            http.get.assert_called_once()
            http.get.return_value.json.return_value = {"name": "ludohirst"}
            self.assertIn("token = placeholder", copr.credential(CONFIG, "ludohirst"))
        self.build.assert_not_called()
