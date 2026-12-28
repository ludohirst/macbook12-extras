# SPDX-License-Identifier: GPL-2.0-or-later
import gzip
import hashlib
import io
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from scripts.ci import copr, copr_repo as repo

PROJECT = "ludohirst/macbook12-extras-testing"
CHROOT = "fedora-45-x86_64"
URL = f"https://download.copr.fedorainfracloud.org/results/{PROJECT}/{CHROOT}"
OLD = ("0", "1.2", "5.fc45")
NEW = ("0", "1.2", "6.fc45")
SOURCE = copr.Source("tweaks", Path("tweaks-1.2-6.fc45.src.rpm"), NEW, "noarch", ("nvme", "wifi-suspend"))
PUBLIC = {(name, arch, OLD): "a" * 64 for name, arch, _ in SOURCE.rpms()}
STAGED = PUBLIC | {key: "b" * 64 for key in SOURCE.rpms()}


class RepositoryTests(unittest.TestCase):
    def test_retry_missing_indexes_but_never_assume_they_are_empty(self):
        http = Mock()
        missing = Mock(status_code=404)
        missing.raise_for_status.side_effect = OSError("404")
        url = URL + "/repodata/repomd.xml"
        with patch.dict("sys.modules", requests=http), patch("time.sleep") as sleep:
            http.get.side_effect = [missing, Mock(status_code=200, content=b"index")]
            self.assertEqual(repo.download(url), b"index")
            sleep.assert_called_once()
            http.get.side_effect = [missing] * 3
            with self.assertRaisesRegex(OSError, "404"):
                repo.inventory(URL)
            self.assertEqual(sleep.call_count, 3)

    def test_only_valid_zero_package_metadata_is_empty(self):
        for xml in ('<metadata packages="0"/>', '<error packages="0"/>', '<metadata packages="1"/>'):
            archive = gzip.compress(xml.encode())
            digest = hashlib.sha256(archive).hexdigest()
            index = (f'<repomd><data type="primary"><checksum type="sha256">{digest}</checksum>'
                     f'<location href="repodata/{digest}-primary.xml.gz"/></data></repomd>')
            with self.subTest(xml=xml), patch.object(repo, "download", side_effect=[index, archive]):
                if xml == '<metadata packages="0"/>':
                    self.assertEqual(repo.inventory(URL), {})
                else:
                    with self.assertRaises(ValueError):
                        repo.inventory(URL)

    def test_primary_checksum_and_package_identity(self):
        xml = (f'<metadata xmlns="urn:test" packages="1"><package><name>tweaks</name><arch>src</arch>'
               f'<version epoch="0" ver="1.2" rel="5.fc45"/><checksum type="sha256">{"a"*64}</checksum>'
               f'</package></metadata>')
        archive = gzip.compress(xml.encode())
        checksum = hashlib.sha256(archive).hexdigest()
        index = (f'<repomd xmlns="urn:test"><data type="primary"><checksum type="sha256">{checksum}</checksum>'
                 f'<location href="repodata/{checksum}-primary.xml.gz"/></data></repomd>')
        http = Mock()
        with patch.dict("sys.modules", requests=http):
            http.get.side_effect = [Mock(content=index.encode()), Mock(content=archive)]
            self.assertEqual(repo.inventory(URL), {("tweaks", "src", OLD): "a" * 64})
            http.get.side_effect = [Mock(content=index.encode()), Mock(content=b"other")]
            with self.assertRaisesRegex(ValueError, "Checksum"):
                repo.inventory(URL)

    def test_allow_known_history_but_reject_other_changes(self):
        repo.check_inventory([SOURCE], PUBLIC, STAGED)
        repo.check_inventory([SOURCE], PUBLIC, {key: STAGED[key] for key in SOURCE.rpms()})
        for staged in (PUBLIC, STAGED | {("other", "src", NEW): "x"},
                       STAGED | {("nvme", "noarch", OLD): "x"},
                       STAGED | {("nvme", "noarch", ("0", "1.2", "4.fc45")): "x"}):
            with self.assertRaises(ValueError):
                repo.check_inventory([SOURCE], PUBLIC, staged)
        with self.assertRaisesRegex(ValueError, "downgrade"):
            repo.check_inventory([SOURCE], {("tweaks", "src", ("1", "1.0", "1")): "x"}, STAGED)

    def test_rebuilt_srpm_must_have_the_tested_spec_and_sources(self):
        with patch.object(repo, "download", return_value=b"rpm") as download, \
                patch.object(repo, "source_files", side_effect=[b"signed", b"tested"]):
            with self.assertRaisesRegex(ValueError, "sources differ"):
                repo.verify_build(URL, 42, SOURCE, STAGED)
            download.assert_called_once_with(f"{URL}-devel/Packages/t/{SOURCE.path.name}", "b" * 64)

    def test_retired_source_may_only_remain_unchanged_or_age_out(self):
        historical = {("macbook12-tweaks", "src", evr): digest for evr, digest in repo.TWEAKS_HISTORY.items()}
        public = PUBLIC | historical
        repo.check_inventory([SOURCE], public, STAGED | historical, split_tweaks=True)
        repo.check_inventory([SOURCE], public, STAGED, split_tweaks=True)
        with self.assertRaises(ValueError):
            repo.check_inventory([SOURCE], public, STAGED | historical)
        original = next(iter(historical))
        for baseline, staged in (
            (PUBLIC, STAGED | historical),
            (public, STAGED | {original: "a" * 64}),
            (public | {original: "a" * 64}, STAGED),
            (public | {("macbook12-tweaks", "src", ("0", "1.5", "1.fc45")): historical[original]}, STAGED),
            (public | {("macbook12-tweaks", "noarch", original[2]): historical[original]}, STAGED),
        ):
            with self.assertRaises(ValueError):
                repo.check_inventory([SOURCE], baseline, staged, split_tweaks=True)


class PromotionTests(unittest.TestCase):
    def setUp(self):
        self.inventory = self.enterContext(patch.object(repo, "inventory"))
        self.wait = self.enterContext(patch("time.sleep"))
        self.api = self.enterContext(patch.object(copr, "api"))
        self.api.return_value = {"items": [], "meta": {"limit": 100}}
        self.cli = self.enterContext(patch("subprocess.run", return_value=Mock(returncode=0)))
        self.auth = self.enterContext(patch.object(copr, "credential", return_value="example"))
        self.output = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.enterContext(patch("sys.stdin", io.StringIO()))
        self.enterContext(patch("sys.stderr", io.StringIO()))
        self.baseline, self.snapshot = map(repo.fingerprint, (PUBLIC, STAGED))

    def test_manual_mode_is_required_before_credentials(self):
        self.api.return_value = {"full_name": PROJECT, "storage": "pulp", "devel_mode": False,
                                 "chroot_repos": {CHROOT: f"{URL}/"}}
        for action in ("plan", "auth", "submit", "inspect", "promote", "confirm"):
            with self.assertRaisesRegex(ValueError, "manual COPR"):
                copr.main(PROJECT, CHROOT, action)
        self.auth.assert_not_called()
        self.cli.assert_not_called()

    def test_first_publication_requires_a_clean_install_without_an_upgrade(self):
        staged = {key: STAGED[key] for key in SOURCE.rpms()}
        self.inventory.side_effect = [{}, staged]
        packages = {"tweaks": {"builds": {"latest_succeeded": {"id": 42}}}}
        with patch.object(copr, "candidates", return_value={"tweaks": SOURCE}), \
                patch.object(copr, "packages_in", return_value=packages), \
                patch.object(copr, "built", return_value=NEW), patch.object(repo, "verify_build") as verify:
            copr.inspect(PROJECT, CHROOT, URL)
            verify.assert_called_once_with(URL, 42, SOURCE, staged)
            self.assertIn("promote=true\nupgrade=false", self.output.getvalue())

    def test_resume_waits_for_complete_set_even_without_uploads(self):
        packages = {"tweaks": {"builds": {"latest_succeeded": {"id": 42}}}}
        with patch.object(copr, "candidates", return_value={"tweaks": SOURCE}), \
                patch.object(copr, "packages_in", return_value=packages), \
                patch.object(copr, "built", return_value=NEW), patch.object(repo, "verify_build") as verify:
            self.assertEqual(copr.plan(PROJECT, CHROOT), "")
            self.inventory.side_effect = [PUBLIC, PUBLIC, STAGED]
            copr.inspect(PROJECT, CHROOT, URL)
            self.wait.assert_called_once()
            verify.assert_called_once_with(URL, 42, SOURCE, STAGED)
            self.assertIn("promote=true\nupgrade=true", self.output.getvalue())
            self.inventory.side_effect = [STAGED, STAGED]
            copr.inspect(PROJECT, CHROOT, URL)
            self.assertIn("promote=false\nupgrade=false", self.output.getvalue())
            self.assertEqual(verify.call_count, 2)
            self.inventory.side_effect = [STAGED, STAGED]
            verify.side_effect = ValueError("sources differ")
            with self.assertRaisesRegex(ValueError, "sources differ"):
                copr.inspect(PROJECT, CHROOT, URL)
        self.auth.assert_not_called()
        self.cli.assert_not_called()

    def test_changed_staging_baseline_or_active_submission_stop_before_auth(self):
        for old, new in ((STAGED, STAGED), (PUBLIC, PUBLIC)):
            self.inventory.side_effect = [old, new]
            with self.assertRaisesRegex(ValueError, "changed"):
                copr.promote(PROJECT, URL, self.baseline, self.snapshot)
        self.inventory.side_effect = [PUBLIC, STAGED]
        self.api.side_effect = [{"items": [{"state": "succeeded"}], "meta": {"limit": 1}},
                                {"items": [{"id": 43, "state": "pending"}], "meta": {"limit": 1}}]
        with self.assertRaisesRegex(ValueError, "active"):
            copr.promote(PROJECT, URL, self.baseline, self.snapshot)
        self.auth.assert_not_called()
        self.cli.assert_not_called()

    def test_promote_once_then_wait_for_public_visibility(self):
        self.inventory.side_effect = [PUBLIC, STAGED, PUBLIC, STAGED, STAGED]
        copr.promote(PROJECT, URL, self.baseline, self.snapshot)
        self.cli.assert_called_once()
        self.assertEqual(self.cli.call_args.args[0][3:], ["regenerate-repos", PROJECT])
        copr.confirm(URL, self.snapshot)
        self.wait.assert_called_once()

    def test_failed_or_stale_publication_never_confirms(self):
        self.inventory.return_value = PUBLIC
        with self.assertRaisesRegex(SystemExit, "converge"):
            copr.confirm(URL, self.snapshot)
        self.inventory.side_effect = [STAGED, PUBLIC]
        with self.assertRaisesRegex(ValueError, "changed"):
            copr.confirm(URL, self.snapshot)
