# SPDX-License-Identifier: GPL-2.0-or-later
"""Identify a package's build inputs and find a recent verified CI run."""

import argparse
import datetime as dt
from functools import cache
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

import yaml

from scripts.ci.packages import discover, packit_config
from scripts.ci.publication import check_releases
from scripts.ci.schedule import receipt

WORKFLOW = ".github/workflows/fedora45.yml"
TRUSTED_EVENTS = {"push", "workflow_dispatch", "schedule"}
VERIFICATION_JOBS = {"Audit workflow security", "Check sources and plan builds",
                     "Install drivers and tweaks together"}
PUBLISH_JOB = "Publish verified packages to COPR testing"
STAGE_STEP = "Validate the COPR target and stage the tested SRPMs"
MAX_AGE = dt.timedelta(days=7)
ARCHIVE_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
SHARED = (
    "scripts/build", "scripts/ci/packages.py", "scripts/ci/artifacts.py", "scripts/ci/setup-runner.sh",
    "containers/fedora45", "containers/packit", "containers/mock", "scripts/ci/builders.py",
    ":(exclude)containers/packit/grype.yaml", WORKFLOW,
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
    if target["type"] == "akmod":
        kernels = (root / "dist/targets/kernels.txt").read_text().splitlines()
        if len(kernels) != 2 or kernels[0] == kernels[1] or not all(
            re.fullmatch(r"\d+\.\d+(?:\.\d+)?-\d+(?:\.\d+)*\.fc45\.x86_64", k) for k in kernels
        ):
            raise ValueError("Expected two distinct Fedora 45 x86_64 kernels")

        extra = ["scripts/ci/driver-sources.sh", "scripts/ci/audit.sh", ".gitleaks.toml", "containers/audit",
                 f"scripts/upstream/{package}*.sh"]
    else:
        extra = ["tests/tweaks/"]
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
    return {"package": target, "packit": config, "kernels": kernels, "files": files,
            "builders": os.environ.get("RPM_BUILDERS", "").split()}


def fingerprint(data):
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def artifact_name(data):
    return f"{data['package']['id']}-fedora45-x86_64-rpms-{fingerprint(data)}"


def api(path):
    return json.loads(subprocess.check_output(["gh", "api", path], timeout=20))


def fresh(artifact, now):
    created = dt.datetime.fromisoformat(artifact["created_at"])
    return (artifact["expired"] is False and dt.timedelta() <= now - created < MAX_AGE
            and dt.datetime.fromisoformat(artifact["expires_at"]) > now)


def only_publish_failed(run, response, package):
    """Allow a verified first attempt followed only by retries of the COPR job."""
    jobs = response["jobs"]
    if response["total_count"] != len(jobs) or not 1 <= run["run_attempt"] <= len(jobs):
        return False
    checks = {}
    publish_attempts = []
    for job in jobs:
        if (job["run_id"] != run["id"] or job["head_sha"] != run["head_sha"]
                or job["status"] != "completed"):
            return False
        name = job["name"]
        if not isinstance(name, str):
            return False
        if name == PUBLISH_JOB:
            staged = [step["conclusion"] for step in job["steps"] if step["name"] == STAGE_STEP]
            if job["conclusion"] != "failure" or staged != ["success"]:
                return False
            publish_attempts.append(job["run_attempt"])
        elif job["run_attempt"] != 1 or name in checks or job["conclusion"] not in ("success", "skipped"):
            return False
        else:
            checks[name] = job["conclusion"]
    if sorted(publish_attempts) != list(range(1, run["run_attempt"] + 1)):
        return False
    if not all(checks.get(name) == "success" for name in VERIFICATION_JOBS):
        return False
    # A skipped matrix can point back to earlier builds but cannot supply an artifact.
    matrix = {name: result for name, result in checks.items() if name.startswith("Verify ")}
    if matrix == {"Verify ${{ matrix.id }}": "skipped"}:
        return package is None
    return (bool(matrix) and all(result == "success" for result in matrix.values())
            and (package is None or f"Verify {package}" in matrix))


def previous_build(package, name, env, now, get):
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
    artifacts = get(f"{base}/artifacts?name={name}&per_page=20")["artifacts"]
    matches = {}
    for artifact in artifacts:
        run = artifact["workflow_run"]
        if (artifact["name"] == name and fresh(artifact, now)
                and ARCHIVE_DIGEST.fullmatch(artifact.get("digest") or "")
                and artifact["size_in_bytes"] > 0
                and run["repository_id"] == run["head_repository_id"] == repo_id
                and run["head_branch"] == "main"):
            matches[run["id"]] = {
                "run": run["id"], "id": int(artifact["id"]),
                "commit": run["head_sha"], "digest": artifact["digest"],
            }
    if not matches:
        return None, "no matching unexpired RPM artifact from the last seven days"

    runs = get(f"{base}/workflows/fedora45.yml/runs?branch=main&per_page=50")["workflow_runs"]
    for run in runs:
        if (run["id"] >= int(env["GITHUB_RUN_ID"]) or run["path"] != WORKFLOW
                or run["event"] not in TRUSTED_EVENTS
                or run["head_branch"] != "main" or run["head_repository"]["id"] != repo_id):
            continue
        match = matches.get(run["id"])
        if run["status"] != "completed":
            return None, "newer build did not complete successfully"
        if package is not None and run["conclusion"] == "failure" and run["event"] in ("push", "schedule"):
            jobs = get(f'{base}/runs/{run["id"]}/jobs?filter=all&per_page=100')
            if not only_publish_failed(run, jobs, package if match else None):
                return None, "newer build verification did not succeed"
        elif run["conclusion"] != "success":
            return None, "newer build did not complete successfully"
        if match and match["commit"] == run["head_sha"]:
            if package is None and (run["event"] not in ("push", "schedule") or run["head_sha"] != env["GITHUB_SHA"]):
                return None, "signed install is for another revision or event"
            if run["conclusion"] == "failure":
                return match, "verification passed before COPR publication failed"
            return match, "same inputs and verified RPMs"
    return None, "no trusted verified build matched the artifact"


def plan(package, name, env, get=None):
    try:
        return previous_build(package, name, env, dt.datetime.now(dt.timezone.utc), get or api)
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


def image_scope(root, env):
    base = env.get("BASE_SHA", "")
    if env.get("GITHUB_EVENT_NAME") not in ("pull_request", "push") or not re.fullmatch("[a-f0-9]{40}", base):
        return "all"
    workflow = root / ".github/workflows/container-security.yml"
    try:
        paths = yaml.load(workflow.read_bytes(), Loader=yaml.BaseLoader)["on"]["push"]["paths"]
        if not isinstance(paths, list) or not paths:
            return "all"
        diff = subprocess.check_output(
            ["git", "diff", "--no-renames", "--name-only", "-z", base, "HEAD", "--",
             *(f":(top,glob){path}" for path in paths)], cwd=root, stderr=subprocess.DEVNULL, text=True,
        )
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError, yaml.YAMLError):
        return "all"

    images = set()
    derived = {"source-check", "integration", "copr"}
    for path in filter(None, diff.split("\0")):
        if path in (".packit.yaml", "scripts/ci/packages.py") or re.fullmatch(r"tests/[^/]+/dependencies\.txt", path):
            images.add("integration")
        elif path in ("scripts/ci/copr.py", "scripts/ci/copr_repo.py"):
            images.add("copr")
        elif path == "scripts/ci/driver-sources.sh":
            images.add("source-check")
        elif path == "scripts/ci/build-test-image.sh":
            images.update(derived)
        elif path == "containers/fedora45/Dockerfile":
            images.update(derived, {"fedora45"})
        elif path == "containers/audit/Dockerfile":
            images.add("audit")
        elif path in ("containers/mock/Dockerfile", "containers/packit/Dockerfile"):
            images.update({"mock", "packit"})
        else:
            return "all"
    return " ".join(sorted(images)) or "none"


def build_plan(root, env):
    matrix, selected = [], {}
    get = cache(api)
    for package in discover(root):
        key = package["id"]
        name = artifact_name(inputs(root, package))
        previous, reason = plan(key, name, env, get)
        selected[key] = {"name": name, "run": int(env["GITHUB_RUN_ID"])}
        if previous:
            selected[key].update(previous)
            url = f'{env["GITHUB_SERVER_URL"]}/{env["GITHUB_REPOSITORY"]}/actions/runs/{previous["run"]}'
            print(f'- {key} reuses [verified RPMs from run {previous["run"]}]({url}) ({reason}).')
        else:
            matrix.append({"id": key, "type": package["type"], "artifact": name})
            print(f"- {key} requires a full build because of {reason}.")
    return matrix, selected


def daily_verified(root, env, matrix, selected):
    if (env["GITHUB_EVENT_NAME"] != "schedule" or env["GITHUB_REF"] != "refs/heads/main"
            or env["GITHUB_RUN_ATTEMPT"] != "1" or env.get("FORCE_BUILD") == "true" or matrix or not selected):
        return False
    name = receipt(root, env["GITHUB_SHA"], fingerprint(selected))
    if not name:
        return False
    # A receipt requires a successful publication, even when the RPMs themselves are reusable.
    previous, _ = plan(None, name, env)
    if not previous:
        return False
    print(f'- COPR and the tested RPMs match the signed installation in run {previous["run"]}.')
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", nargs="?")
    parser.add_argument("--expect", help="Require this artifact name before building")
    parser.add_argument("--classify", action="store_true")
    parser.add_argument("--images", action="store_true")
    args = parser.parse_args()
    root = Path.cwd()
    if args.classify:
        # Main has a separate scan workflow. Only PR scans gate package checks here.
        scope = "none"
        if os.environ.get("GITHUB_EVENT_NAME") == "pull_request":
            check_releases(root, os.environ["BASE_SHA"])
            scope = image_scope(root, os.environ)
        print("quick=" + str(quick_only(root, os.environ)).lower())
        print("scan=" + str(scope != "none").lower())
        print("images=" + scope)
    elif args.images:
        print(image_scope(root, os.environ))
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
        verified = daily_verified(root, os.environ, matrix, selected)
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print("verified=" + str(verified).lower(), file=output)
            print("matrix=" + json.dumps(matrix), file=output)
            print("selected=" + json.dumps(selected), file=output)
            drivers = any(p["type"] == "akmod" for p in matrix)
            print("drivers=" + str(drivers).lower(), file=output)


if __name__ == "__main__":
    main()
