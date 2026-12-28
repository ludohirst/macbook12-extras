# SPDX-License-Identifier: GPL-2.0-or-later
import datetime as dt
import hashlib
import io
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from scripts.ci.artifacts import artifact_files, record
from scripts.ci.fingerprint import artifact_name, fingerprint
from scripts.ci.integration_inputs import collect, stage_sources


class IntegrationInputsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = {"package": {"id": "fix", "type": "rpm", "spec": "fix.spec",
                                 "arch": "noarch", "binaries": ["fix"]},
                     "kernels": [], "files": {}}
        self.env = {"GITHUB_REPOSITORY": "owner/repo", "GITHUB_REPOSITORY_ID": "5",
                    "GITHUB_RUN_ID": "42", "GITHUB_RUN_ATTEMPT": "2", "GITHUB_SHA": "a" * 40,
                    "GITHUB_EVENT_NAME": "push", "GITHUB_STEP_SUMMARY": str(self.root / "summary")}
        self.build = self.env | {"GITHUB_RUN_ID": "41", "GITHUB_SHA": "b" * 40}
        self.srpm = "srpm/fix-1-2.fc45.src.rpm"
        self.rpm = "mock-rpms/fix-1-2.fc45.noarch.rpm"
        self.package = self.root / "build"
        self.payload = {"inputs.json": json.dumps(self.data).encode(), "source.sha256": b"sources",
                        self.srpm: b"tested source", self.rpm: b"binary"}
        for name, content in self.payload.items():
            path = self.package / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(content)
        self.source_digest = hashlib.sha256(self.payload[self.srpm]).hexdigest()
        (self.package / "tested-srpm.sha256").write_text(f"{self.source_digest}  /ci-output/{self.srpm}\n")
        now = dt.datetime.now(dt.timezone.utc)
        self.item = {
            "id": 123, "name": artifact_name(self.data), "expired": False,
            "created_at": (now - dt.timedelta(days=1)).isoformat(),
            "expires_at": (now + dt.timedelta(days=13)).isoformat(),
            "workflow_run": {"id": 41, "head_branch": "main", "head_sha": self.build["GITHUB_SHA"],
                             "repository_id": 5, "head_repository_id": 5},
        }

    def collect(self, *, fresh=False, metadata=None, plan=None, payload=None, tamper=False, publish=False):
        record(self.package, self.env if fresh else self.build)
        blob = io.BytesIO()
        with ZipFile(blob, "w") as zipfile:
            zipfile.write(self.package / "manifest.json", "manifest.json")
            files = self.payload | (payload or {})
            for link in (payload or {}):
                if isinstance(link, ZipInfo):
                    files.pop(link.filename)
            for path, data in files.items():
                zipfile.writestr(path, data)
        digest = "sha256:" + hashlib.sha256(blob.getvalue()).hexdigest()
        self.archive_digest = digest
        item = self.item | {"digest": digest, "size_in_bytes": len(blob.getvalue())} | (metadata or {})
        choice = {"name": self.item["name"], "run": 42 if fresh else 41}
        if fresh:
            item["workflow_run"] = item["workflow_run"] | {"id": 42, "head_sha": self.env["GITHUB_SHA"]}
            response = {"artifacts": [item]}
        else:
            choice.update(id=123, digest=digest, commit=self.build["GITHUB_SHA"])
            response = item
        self.env["SELECTED_RPMS"] = json.dumps({"fix": choice | (plan or {})})
        with patch("scripts.ci.integration_inputs.discover", return_value=[self.data["package"]]), \
             patch("scripts.ci.integration_inputs.inputs", return_value=self.data), \
             patch("scripts.ci.integration_inputs.api", return_value=response) as api, \
             patch("subprocess.check_output", return_value=b"bad" if tamper else blob.getvalue()) as gh:
            collect(self.root, self.root / "rpms", self.env, publish=publish)
        gh.assert_called_once_with(["gh", "api", "repos/owner/repo/actions/artifacts/123/zip"], timeout=120)
        return api

    def test_current_build_resolves_id_in_current_run(self):
        self.env["GITHUB_OUTPUT"] = str(self.root / "outputs")
        self.collect(fresh=True).assert_called_once_with(
            f'repos/owner/repo/actions/runs/42/artifacts?name={self.item["name"]}&per_page=100')
        self.assertIn(self.source_digest, (self.root / "summary").read_text())
        self.assertEqual((self.root / "outputs").read_text(), f'srpms={{"fix":"{self.source_digest}"}}\n')
        self.assertFalse((self.root / "dist/publish").exists())

    def test_publisher_rejects_valid_archive_with_different_integration_digest(self):
        self.env["EXPECTED_SRPMS"] = json.dumps({"fix": "0" * 64})
        with self.assertRaisesRegex(ValueError, "differ from the verified integration run"):
            self.collect(fresh=True, publish=True)
        self.assertFalse((self.root / "dist/publish").exists())

    def test_publisher_stages_verified_noarch_rpm(self):
        settings = self.root / "publish.env"
        self.env["GITHUB_ENV"] = str(settings)
        self.env["EXPECTED_SRPMS"] = json.dumps({"fix": self.source_digest})
        job = {"project": "owner/testing", "chroot": "fedora-45-x86_64", "packages": {
            "fix": {"source": "fix", "arch": "noarch", "install": ["fix"]}}}
        with patch("scripts.ci.integration_inputs.publication", return_value=job):
            self.collect(fresh=True, publish=True)
        target = self.root / "dist/publish"
        self.assertEqual((target / "fix-1-2.fc45.src.rpm").read_bytes(), self.payload[self.srpm])
        self.assertEqual((target / "plan").read_text(),
                         f"fix fix fix-1-2.fc45.src.rpm {self.source_digest} noarch fix\n")
        chosen = json.loads(self.env["SELECTED_RPMS"])
        chosen["fix"].update(commit=self.env["GITHUB_SHA"], id=123, digest=self.archive_digest)
        self.assertEqual(settings.read_text(), "PROJECT=owner/testing\nCHROOT=fedora-45-x86_64\n"
                         f"VERIFIED_INPUTS={fingerprint(chosen)}\n")

    def test_publication_stages_only_selected_verified_drivers(self):
        target = self.root / "dist/publish"
        drivers = {"camera": self.package / "sensor-kmod-1-2.fc45.src.rpm",
                   "extra": self.package / "other-kmod-1-2.fc45.src.rpm"}
        for name, source in drivers.items():
            source.write_text(name)
        digests = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in drivers.items()}
        selection = {"camera": {"source": "sensor-kmod", "arch": "x86_64",
                                "install": ["akmod-sensor", "sensor"]}}
        for args in (({}, drivers, digests), (selection, {}, digests), (selection, drivers, {})):
            with self.assertRaises(ValueError):
                stage_sources(self.root, *args)
        self.assertFalse(target.exists())
        stage_sources(self.root, selection, drivers, digests)
        self.assertEqual({p.name: p.read_text() for p in target.iterdir()}, {
            drivers["camera"].name: "camera",
            "plan": f'camera sensor-kmod {drivers["camera"].name} {digests["camera"]} x86_64 akmod-sensor sensor\n',
        })
        self.assertTrue(drivers["extra"].exists())
        with self.assertRaises(FileExistsError):
            stage_sources(self.root, selection, drivers, digests)

    def test_partial_retry_reuses_original_id_and_commit(self):
        self.collect().assert_called_once_with("repos/owner/repo/actions/artifacts/123")
        self.assertIn(self.build["GITHUB_SHA"], (self.root / "summary").read_text())
        self.assertEqual((self.root / "rpms/fix" / self.rpm).read_bytes(), self.payload[self.rpm])

    def test_retry_rechecks_age_even_when_github_still_retains_the_artifact(self):
        stale = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)
        for current in (True, False):
            with self.subTest(current=current), self.assertRaisesRegex(ValueError, "Rerun all jobs"):
                self.collect(fresh=current, metadata={"created_at": stale.isoformat()}, publish=True)
        self.assertFalse((self.root / "dist/publish").exists())

    def test_expired_replaced_or_untrusted_artifacts_are_rejected(self):
        for change in ({"expired": True}, {"id": 456}, {"name": "other"}, {"digest": "sha256:" + "c"*64},
                       *({"workflow_run": self.item["workflow_run"] | fields} for fields in
                         ({"id": 1}, {"head_sha": "c"*40}, {"head_branch": "feature"},
                          {"repository_id": 9}, {"head_repository_id": 9}))):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "Rerun all jobs"):
                self.collect(metadata=change)
        self.assertFalse((self.root / "rpms/fix").exists())

    def test_changed_archive_rejected_before_opening(self):
        with self.assertRaisesRegex(ValueError, "Invalid RPM archive size"):
            self.collect(metadata={"size_in_bytes": 1024**3})
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            self.collect(tamper=True)
        self.assertFalse((self.root / "rpms/fix").exists())

    def test_archive_paths_and_symlinks_rejected_before_writing(self):
        link = ZipInfo(self.rpm)
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for name in ("../../outside", "mock-rpms/extra.rpm", "srpm/another.src.rpm", link):
            with self.subTest(path=name), self.assertRaises(ValueError):
                self.collect(payload={name: b"unsafe"})
        self.assertFalse((self.root / "rpms/fix").exists())

    def test_changed_metadata_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unexpected build inputs"):
            self.collect(payload={"inputs.json": b"{}"})

    def test_stale_plan_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "stale inputs"):
            self.collect(plan={"name": "stale"})

    def test_changed_before_upload_is_rejected(self):
        (self.package / self.srpm).write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "Tested source RPM changed"):
            record(self.package, self.build)

    def test_manifest_catches_changed_source_or_binary(self):
        for name in (self.srpm, self.rpm):
            with self.subTest(path=name), self.assertRaisesRegex(ValueError, "manifest or file digest"):
                self.collect(payload={name: b"altered"})
            self.assertFalse((self.root / "rpms/fix").exists())

    def test_manifest_catches_mismatched_producer(self):
        self.build["GITHUB_RUN_ID"] = "99"
        with self.assertRaisesRegex(ValueError, "manifest or file digest"):
            self.collect()

    def test_rpm_architecture_is_checked_independently_of_build_kind(self):
        self.data["package"]["arch"] = "x86_64"
        allowed = artifact_files(self.data, [self.srpm])
        self.assertNotIn(self.rpm, allowed)
        self.assertIn("mock-rpms/fix-1-2.fc45.x86_64.rpm", allowed)

    def test_driver_archives_include_each_kernel_build(self):
        for mode in ("per-kernel", "combined"):
            data = {"package": {"type": "akmod", "spec": "fix-kmod.spec", "kmod": "fix",
                                "kernel_build": mode, "arch": "x86_64",
                                "binaries": ["akmod-fix", "fix", "kmod-fix"]}, "kernels": ["k1", "k2"]}
            files = artifact_files(data, ["srpm/fix-kmod-1-2.fc45.src.rpm"])
            for kernel in data["kernels"]:
                subdir = f"{kernel}/" if mode == "per-kernel" else ""
                rpm = f"kmod-fix-{kernel}-1-2.fc45.x86_64.rpm"
                self.assertIn(f"mock-kmods/{subdir}{rpm}", files)
                self.assertIn(f"verification-kmod/{rpm}", files)
            self.assertIn("mock-rpms/akmod-fix-1-2.fc45.x86_64.rpm", files)
