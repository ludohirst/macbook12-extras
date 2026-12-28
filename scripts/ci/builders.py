# SPDX-License-Identifier: GPL-2.0-or-later
"""Publish scanned builders and select one immutable pair for a Fedora run."""

import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from tempfile import TemporaryDirectory

from scripts.ci.fingerprint import TRUSTED_EVENTS, api, fingerprint, fresh

WORKFLOW = ".github/workflows/container-security.yml"
REPOSITORY = "ludohirst/macbook12-extras"
IMAGES = ("packit", "mock")
RECIPES = (WORKFLOW, "scripts/ci/scan-images.sh", "scripts/ci/builders.py",
           "containers/grype/Dockerfile", "containers/packit/grype.yaml",
           "containers/packit/Dockerfile", "containers/mock/Dockerfile")
TRANSIENT = re.compile(
    r"\b(?:429|500|502|503|504|too ?many ?requests|timeout|timed out|deadline exceeded|"
    r"service unavailable|bad gateway|connection reset by peer|connection refused|"
    r"temporary failure in name resolution|unexpected EOF)\b", re.I)


def reference(image):
    return f"ghcr.io/{REPOSITORY}/{image}"


def select(key, env, now, get, *, required=False):
    """Return a matching pair, [] for no match, or None while a release awaits a scan."""
    base = f"repos/{REPOSITORY}/actions"
    runs = get(f"{base}/workflows/container-security.yml/runs?branch=main&per_page=100")
    for run in runs["workflow_runs"]:
        if (run["path"] != WORKFLOW or run["event"] not in TRUSTED_EVENTS
                or run["head_branch"] != "main" or run["head_repository"]["id"] != int(env["GITHUB_REPOSITORY_ID"])):
            continue
        if run["status"] != "completed":
            if required:
                return None
            continue
        if run["conclusion"] != "success":
            break
        # Scans of unrelated images do not publish a new pair.
        artifacts = get(f'{base}/runs/{int(run["id"])}/artifacts')["artifacts"]
        if not artifacts:
            continue
        item, = artifacts
        match = re.fullmatch(rf"builders-{key}-([a-f0-9]{{64}})-([a-f0-9]{{64}})", item["name"])
        if match and fresh(item, now):
            return [f"{reference(image)}@sha256:{digest}" for image, digest in zip(IMAGES, match.groups())]
        break
    return []


def lookup(key, env, *, required=False):
    # The scan starts alongside Fedora on a push. Allow one poll for GitHub to list it.
    deadline = time.monotonic() + 20 * 60
    first = True
    while True:
        try:
            pair = select(key, env, dt.datetime.now(dt.timezone.utc), api, required=required)
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
            print(f"Builder history unavailable ({type(error).__name__})")
            pair = []
        if pair or not required:
            return pair
        if (pair is not None and not first) or time.monotonic() >= deadline:
            break
        first = False
        print("Waiting for Container security to publish verified builders...", flush=True)
        time.sleep(30)
    raise SystemExit("No fresh scanned builders for these inputs. Check Container security before releasing.")


def publish(key):
    digests = []
    for image in IMAGES:
        repo = reference(image)
        tag = f"{repo}:fedora45"
        subprocess.run(["docker", "tag", f"macbook12-{image}", tag], check=True)
        subprocess.run(["docker", "push", tag], check=True)
        refs = subprocess.check_output(["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", tag])
        prefix = repo + "@sha256:"
        digest, = [ref.removeprefix(prefix) for ref in json.loads(refs) if ref.startswith(prefix)]
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid registry digest")
        digests.append(digest)
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"receipt=builders-{key}-" + "-".join(digests), file=output)


def registry_step(args, *, timeout, token=None):
    for attempt in range(3):
        try:
            subprocess.run(args, input=token, text=True, check=True, timeout=timeout,
                           stdout=subprocess.DEVNULL if token is not None else None, stderr=subprocess.PIPE)
            return
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
            if attempt == 2 or (isinstance(error, subprocess.CalledProcessError)
                                and not TRANSIENT.search(error.stderr or "")):
                raise
            delay = 2 ** (attempt + 1)
            print(f"Transient docker {args[1]} failure, retrying in {delay}s", file=sys.stderr)
            time.sleep(delay)


def main(command):
    env = os.environ
    key = fingerprint({path: Path(path).read_text() for path in RECIPES})
    if command in ("select", "verify"):
        required = command == "verify" or env["GITHUB_EVENT_NAME"] in ("push", "schedule")
        pair = lookup(key, env, required=required)
        if command == "verify":
            if pair != env["RPM_BUILDERS"].split():
                raise SystemExit("The scanned builders changed. Rerun all jobs before publishing.")
            return
        print("Selected builders:", " ".join(pair) or "local Dockerfiles")
        with open(env["GITHUB_OUTPUT"], "a") as output:
            print("images=" + " ".join(pair), file=output)
        return
    if command == "publish" and env["GITHUB_EVENT_NAME"] == "push" and lookup(key, env):
        print("Scanned builders are already current.")
        return

    with TemporaryDirectory() as config:
        env["DOCKER_CONFIG"] = config
        login = ["docker", "login", "ghcr.io", "-u", env["GITHUB_ACTOR"], "--password-stdin"]
        registry_step(login, token=env.pop("GH_TOKEN"), timeout=30)
        if command == "publish":
            publish(key)
        elif command == "pull":
            packit, mock = env["RPM_BUILDERS"].split()
            for image, ref in zip(IMAGES, (packit, mock)):
                if not re.fullmatch(re.escape(reference(image)) + r"@sha256:[0-9a-f]{64}", ref):
                    raise ValueError("Expected a builder pinned by digest")
                registry_step(["docker", "pull", ref], timeout=180)
        else:
            raise ValueError(command)


if __name__ == "__main__":
    main(sys.argv[1])
