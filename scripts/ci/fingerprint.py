# SPDX-License-Identifier: GPL-2.0-or-later
"""Identify a package's build inputs and find a recent verified CI run."""

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

import yaml

from scripts.ci.packages import discover, packit_config

WORKFLOW = ".github/workflows/fedora45.yml"
TRUSTED_EVENTS = {"push", "workflow_dispatch", "schedule"}
MAX_AGE = dt.timedelta(days=7)
ARCHIVE_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
SHARED = (
    "scripts/build", "scripts/ci/packages.py", "scripts/ci/artifacts.py", "scripts/ci/setup-runner.sh",
    "containers/fedora45", "containers/packit", ":(exclude)containers/packit/grype.yaml", WORKFLOW,
)
DRIVER_ONLY = {"scripts/build/" + name for name in (
    "verify-module-signature.py", "kernel-cache.sh", "select-test-kernels.sh", "target.sh"
)}
PUBLICATION_FIELDS = {"job", "trigger", "branch", "owner", "project", "targets", "packages"}


def build_workflow_digest(path):
    # Integration and publication run against the selected artifacts, including reused ones.
    workflow = yaml.load(path.read_bytes(), Loader=yaml.BaseLoader)
    jobs = workflow["jobs"]
    return fingerprint({
        "env": workflow.get("env"), "defaults": workflow.get("defaults"),
        "permissions": workflow.get("permissions"),
        "plan": jobs["plan"], "packages": jobs["packages"],
    })


def inputs(root, target):
    package = target["id"]
    kernels = []
    extra = []
    if target["type"] == "akmod":
        kernels = (root / "dist/targets/kernels.txt").read_text().splitlines()
        if len(kernels) != 2 or kernels[0] == kernels[1] or not all(
            re.fullmatch(r"\d+\.\d+(?:\.\d+)?-\d+(?:\.\d+)*\.fc45\.x86_64", k) for k in kernels
        ):
            raise ValueError("Expected two distinct Fedora 45 x86_64 kernels")

        extra = ["scripts/ci/driver-sources.sh", "scripts/ci/audit.sh", ".gitleaks.toml", "containers/audit",
                 f"scripts/upstream/{package}*.sh"]
    paths = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard",
         "--", *SHARED, *extra, f"packages/{package}/{target['spec']}", f"packages/{package}/src/",
         f"tests/{package}/"], cwd=root, text=True,
    ).split("\0")
    files = {}
    for name in filter(None, paths):
        if target["type"] == "rpm" and name in DRIVER_ONLY:
            continue
        path = root / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Invalid build input: {name}")
        digest = build_workflow_digest(path) if name == WORKFLOW else hashlib.sha256(path.read_bytes()).hexdigest()
        files[name] = {"sha256": digest, "executable": bool(path.stat().st_mode & 0o100)}
    config = packit_config(root)
    # Only the ignored COPR job is publication metadata. Keep any new build settings.
    if all(job.get("job") == "copr_build" and job.get("trigger") == "ignore" and job.keys() <= PUBLICATION_FIELDS
           for job in config.get("jobs", [])):
        config.pop("jobs", None)
    config["packages"] = {package: config["packages"][package]}
    return {"package": target, "packit": config, "kernels": kernels, "files": files}


def fingerprint(data):
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def artifact_name(data):
    return f"{data['package']['id']}-fedora45-x86_64-rpms-{fingerprint(data)}"


def api(path):
    return json.loads(subprocess.check_output(["gh", "api", path], timeout=20))


def previous_build(name, env, now):
    if env.get("FORCE_BUILD") == "true" or env["GITHUB_RUN_ATTEMPT"] != "1":
        return None, "forced build or rerun"
    # A PR can consume an exact match from main, never supply a trusted artifact.
    event = env["GITHUB_EVENT_NAME"]
    if event == "pull_request":
        if env.get("GITHUB_BASE_REF") != "main":
            return None, "non-main base"
    elif env["GITHUB_REF"] != "refs/heads/main" or event not in TRUSTED_EVENTS:
        return None, "non-main ref"

    repo = env["GITHUB_REPOSITORY"]
    repo_id = int(env["GITHUB_REPOSITORY_ID"])
    base = f"repos/{repo}/actions"
    artifacts = api(f"{base}/artifacts?name={name}&per_page=20")["artifacts"]
    matches = {}
    for artifact in artifacts:
        run = artifact["workflow_run"]
        created = dt.datetime.fromisoformat(artifact["created_at"])
        if (artifact["name"] == name and artifact["expired"] is False
                and ARCHIVE_DIGEST.fullmatch(artifact.get("digest") or "")
                and artifact["size_in_bytes"] > 0 and dt.timedelta() <= now - created < MAX_AGE
                and dt.datetime.fromisoformat(artifact["expires_at"]) > now
                and run["repository_id"] == run["head_repository_id"] == repo_id
                and run["head_branch"] == "main"):
            matches[run["id"]] = {
                "run": run["id"], "id": int(artifact["id"]),
                "commit": run["head_sha"], "digest": artifact["digest"],
            }
    if not matches:
        return None, "no matching unexpired RPM artifact from the last seven days"

    # A newer failure must force a rebuild even if an older run passed.
    runs = api(f"{base}/workflows/fedora45.yml/runs?branch=main&per_page=50")["workflow_runs"]
    for run in runs:
        if (run["id"] >= int(env["GITHUB_RUN_ID"]) or run["path"] != WORKFLOW
                or run["event"] not in TRUSTED_EVENTS
                or run["head_branch"] != "main" or run["head_repository"]["id"] != repo_id):
            continue
        if run["status"] != "completed" or run["conclusion"] != "success":
            return None, "newer build did not complete successfully"
        if run["id"] in matches and matches[run["id"]]["commit"] == run["head_sha"]:
            return matches[run["id"]], "same inputs and verified RPMs"
    return None, "no trusted successful workflow matched the artifact"


def plan(name, env):
    try:
        return previous_build(name, env, dt.datetime.now(dt.timezone.utc))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        return None, f"build history unavailable ({type(error).__name__})"


def quick_only(root, env):
    if env.get("GITHUB_EVENT_NAME") not in ("push", "pull_request"):
        return False
    base = env.get("BASE_SHA", "")
    if not re.fullmatch("[a-f0-9]{40}", base):
        return False
    diff = subprocess.run(
        ["git", "diff", "--no-renames", "--name-only", "-z", base, "HEAD"],
        cwd=root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    paths = diff.stdout.rstrip("\0").split("\0")
    return diff.returncode == 0 and set(paths) <= {
        "README.txt", "tools/macbook12-diagnostics.sh", "tests/diagnostics.sh"
    }


def build_plan(root, env):
    matrix, selected = [], {}
    for package in discover(root):
        key = package["id"]
        name = artifact_name(inputs(root, package))
        previous, reason = plan(name, env)
        selected[key] = {"name": name, "run": int(env["GITHUB_RUN_ID"])}
        if previous:
            selected[key].update(previous)
            url = f'{env["GITHUB_SERVER_URL"]}/{env["GITHUB_REPOSITORY"]}/actions/runs/{previous["run"]}'
            print(f'- {key} reuses [verified RPMs from run {previous["run"]}]({url}).')
        else:
            matrix.append({"id": key, "type": package["type"], "artifact": name})
            print(f"- {key} requires a full build because of {reason}.")
    return matrix, selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", nargs="?")
    parser.add_argument("--expect", help="Require this artifact name before building")
    parser.add_argument("--quick-only", action="store_true")
    args = parser.parse_args()
    root = Path.cwd()
    if args.quick_only:
        print(str(quick_only(root, os.environ)).lower())
    elif args.package:
        target = next((p for p in discover(root) if p["id"] == args.package), None)
        if target is None:
            parser.error(f"Unknown package ID: {args.package}")
        data = inputs(root, target)
        if args.expect:
            if args.expect != artifact_name(data):
                raise SystemExit("Build inputs differ from the approved plan")
            directory = root / "dist/targets"
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "inputs.json").write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
        print(fingerprint(data))
    else:
        matrix, selected = build_plan(root, os.environ)
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print("matrix=" + json.dumps(matrix), file=output)
            print("selected=" + json.dumps(selected), file=output)
            drivers = any(p["type"] == "akmod" for p in matrix)
            print("drivers=" + str(drivers).lower(), file=output)


if __name__ == "__main__":
    main()
