# SPDX-License-Identifier: GPL-2.0-or-later
"""Publish scanned builders and select one immutable pair for a Fedora run."""

import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from scripts.ci.fingerprint import TRUSTED_EVENTS, api, fingerprint, fresh

WORKFLOW = ".github/workflows/container-security.yml"
REPOSITORY = "ludohirst/macbook12-extras"
IMAGES = ("packit", "mock")
RECIPES = (WORKFLOW, "scripts/ci/scan-images.sh", "scripts/ci/builders.py",
           "containers/grype/Dockerfile", "containers/packit/grype.yaml",
           "containers/packit/Dockerfile", "containers/mock/Dockerfile")


def reference(image):
    return f"ghcr.io/{REPOSITORY}/{image}"


def select(key, env, now, get):
    base = f"repos/{REPOSITORY}/actions"
    runs = get(f"{base}/workflows/container-security.yml/runs?branch=main&per_page=10")
    for run in runs["workflow_runs"]:
        if (run["path"] != WORKFLOW or run["event"] not in TRUSTED_EVENTS
                or run["head_branch"] != "main" or run["head_repository"]["id"] != int(env["GITHUB_REPOSITORY_ID"])
                or run["status"] != "completed"):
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


def main(command):
    env = os.environ
    key = fingerprint({path: Path(path).read_text() for path in RECIPES})
    if command == "select" or (command == "publish" and env["GITHUB_EVENT_NAME"] == "push"):
        try:
            pair = select(key, env, dt.datetime.now(dt.timezone.utc), api)
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
            print(f"Builder history unavailable ({type(error).__name__})")
            pair = []
        if command == "select":
            print("Selected builders:", " ".join(pair) or "local Dockerfiles")
            with open(env["GITHUB_OUTPUT"], "a") as output:
                print("images=" + " ".join(pair), file=output)
            return
        if pair:
            print("Scanned builders are already current.")
            return

    with TemporaryDirectory() as config:
        env["DOCKER_CONFIG"] = config
        subprocess.run(["docker", "login", "ghcr.io", "-u", env["GITHUB_ACTOR"], "--password-stdin"],
                       input=env.pop("GH_TOKEN"), text=True, check=True)
        if command == "publish":
            publish(key)
        elif command == "pull":
            packit, mock = env["RPM_BUILDERS"].split()
            for image, ref in zip(IMAGES, (packit, mock)):
                if not re.fullmatch(re.escape(reference(image)) + r"@sha256:[0-9a-f]{64}", ref):
                    raise ValueError("Expected a builder pinned by digest")
                subprocess.run(["docker", "pull", ref], check=True)
        else:
            raise ValueError(command)


if __name__ == "__main__":
    main(sys.argv[1])
