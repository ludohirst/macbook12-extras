# SPDX-License-Identifier: GPL-2.0-or-later
"""Verify RPM artifacts for integration and stage the same SRPMs for publication."""

import argparse
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from scripts.ci.artifacts import artifact_files, manifest
from scripts.ci.fingerprint import ARCHIVE_DIGEST, api, artifact_name, fingerprint, fresh, inputs
from scripts.ci.packages import discover, publication

MAX_ARCHIVE_BYTES = 128 * 1024 * 1024


def resolve(base, choice, env):
    source = choice["run"]
    current = source == int(env["GITHUB_RUN_ID"])
    if current:
        results = api(f'{base}/runs/{source}/artifacts?name={choice["name"]}&per_page=100')
        item, = [a for a in results["artifacts"] if a["name"] == choice["name"]]
    else:
        item = api(f'{base}/artifacts/{int(choice["id"])}')
    run = item["workflow_run"]
    repo_id = int(env["GITHUB_REPOSITORY_ID"])
    if (not fresh(item, dt.datetime.now(dt.timezone.utc)) or item["name"] != choice["name"] or run["id"] != source
            or run["repository_id"] != repo_id or not ARCHIVE_DIGEST.fullmatch(item["digest"])):
        raise ValueError("Invalid or expired RPM artifact. Rerun all jobs.")
    if current:
        # The PR API can report the head SHA while CI builds the merge commit.
        commit = env["GITHUB_SHA"]
        if env["GITHUB_EVENT_NAME"] != "pull_request" and run["head_sha"] != commit:
            raise ValueError("Unexpected build revision")
    else:
        commit = choice["commit"]
        if (run["head_branch"] != "main" or run["head_repository_id"] != repo_id
                or run["head_sha"] != commit or item["id"] != choice["id"]
                or item["digest"] != choice["digest"]):
            raise ValueError("Selected RPM artifact changed. Rerun all jobs.")
    return item, commit


def download(base, item, directory, expected):
    if not 0 < item["size_in_bytes"] <= MAX_ARCHIVE_BYTES:
        raise ValueError("Invalid RPM archive size")
    archive = subprocess.check_output(["gh", "api", f'{base}/artifacts/{int(item["id"])}/zip'], timeout=120)
    if "sha256:" + hashlib.sha256(archive).hexdigest() != item["digest"]:
        raise ValueError("GitHub artifact SHA-256 mismatch")
    with ZipFile(io.BytesIO(archive)) as bundle:
        entries = bundle.infolist()
        names = [f.filename for f in entries if not f.is_dir()]
        allowed = artifact_files(expected, [n for n in names if n.startswith("srpm/")]) | {"manifest.json"}
        if (len(names) != len(allowed) or set(names) != allowed
                or any(stat.S_ISLNK(f.external_attr >> 16) for f in entries)
                or sum(f.file_size for f in entries) > MAX_ARCHIVE_BYTES):
            raise ValueError("Invalid RPM archive contents")
        # Only write independently derived paths, never archive-provided links or directories.
        directory.mkdir(parents=True)
        for name in allowed:
            path = directory / name
            path.parent.mkdir(exist_ok=True, parents=True)
            with path.open("xb") as output:
                output.write(bundle.read(name))


def stage_sources(root, selection, sources, digests):
    if not selection or not selection.keys() <= sources.keys() & digests.keys():
        raise ValueError("Missing verified sources for publication")
    target = root / "dist/publish"
    target.mkdir(parents=True)
    with (target / "plan").open("x") as plan:
        for name, package in selection.items():
            source = sources[name]
            source.rename(target / source.name)
            print(name, package["source"], source.name, digests[name],
                  package["arch"], *package["install"], file=plan)


def collect(root, output, env, *, publish=False):
    selected = json.loads(env["SELECTED_RPMS"])
    repo = env["GITHUB_REPOSITORY"]
    base = f"repos/{repo}/actions"
    packages = discover(root)
    if set(selected) != {p["id"] for p in packages}:
        raise ValueError("Build plan does not cover the current package manifest")
    summary, digests, sources = [], {}, {}
    for package in packages:
        name = package["id"]
        expected = inputs(root, package)
        choice = selected[name]
        if choice["name"] != artifact_name(expected):
            raise ValueError(f"Build plan has stale inputs for {name}")
        item, commit = resolve(base, choice, env)
        choice.update(id=item["id"], digest=item["digest"], commit=commit)
        output.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=output) as temporary:
            directory = Path(temporary) / name
            download(base, item, directory, expected)
            verified = manifest(directory, expected, repo, choice["run"], commit)
            if json.loads((directory / "manifest.json").read_bytes()) != verified:
                raise ValueError(f"RPM manifest or file digest mismatch for {name}")
            directory.rename(output / name)
        source = verified["srpm"]
        digests[name] = verified["sha256"][source]
        sources[name] = output / name / source
        summary.append(
            f"### Verified {name} RPMs\n"
            f'- Run {choice["run"]}, revision `{commit}`\n'
            f'- Artifact {item["id"]}, `{item["digest"]}`\n'
            f'- `{source}`, `sha256:{digests[name]}`\n')
    if publish:
        if json.loads(env["EXPECTED_SRPMS"]) != digests:
            raise ValueError("SRPMs differ from the verified integration run")
        job = publication(root, packages)
        stage_sources(root, job["packages"], sources, digests)
        with open(env["GITHUB_ENV"], "a") as settings:
            print(f'PROJECT={job["project"]}', file=settings)
            print(f'CHROOT={job["chroot"]}', file=settings)
            print(f'VERIFIED_INPUTS={fingerprint(selected)}', file=settings)
    elif env.get("GITHUB_OUTPUT"):
        with open(env["GITHUB_OUTPUT"], "a") as step:
            print("srpms=" + json.dumps(digests, separators=(",", ":")), file=step)
    report = "\n".join(summary)
    print(report)
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a") as step:
            print(report, file=step)
    return digests


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--publish", action="store_true")
    collect(Path.cwd(), Path("dist/integration"), os.environ, publish=parser.parse_args().publish)
