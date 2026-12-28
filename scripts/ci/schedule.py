# SPDX-License-Identifier: GPL-2.0-or-later
"""Identify the COPR repository checked by a successful signed install."""

import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlencode
from urllib.request import urlopen

from scripts.ci.copr_repo import check_packages, validate_project
from scripts.ci.packages import discover, publication

API = "https://copr.fedorainfracloud.org/api_3"


def read(url):
    with urlopen(url, timeout=10) as response:
        return response.read()


def metadata_hash(repo):
    metadata = read(f"{repo}/repodata/repomd.xml")
    if b"<repomd" not in metadata:
        raise ValueError("Missing repository metadata")
    return hashlib.sha256(metadata).hexdigest()


def repository_state(job):
    owner, project = job["project"].split("/")
    query = urlencode(dict(ownername=owner, projectname=project))
    settings = json.loads(read(f"{API}/project/?{query}"))
    repo = validate_project(settings, job["project"], job["chroot"])
    result = json.loads(read(f"{API}/package/list?{query}&with_latest_build=true&with_latest_succeeded_build=true"))
    packages = {p["name"]: p for p in result["items"]}
    if len(packages) != len(result["items"]):
        raise ValueError("Duplicate COPR packages")
    planned = {p["source"]: (p["arch"], tuple(p["install"])) for p in job["packages"].values()}
    check_packages(job["project"], job["chroot"], packages, planned)
    versions = {}
    for name, package in packages.items():
        latest = package["builds"]["latest"]
        successful = package["builds"]["latest_succeeded"]
        if (type(latest["id"]) is not int or latest["id"] <= 0 or latest["id"] != successful["id"]
                or any(b["state"] != "succeeded" or job["chroot"] not in b["chroots"] for b in (latest, successful))):
            raise ValueError("COPR build needs attention")
        versions[name] = latest["id"]
    return versions, metadata_hash(repo), metadata_hash(f"{repo}-devel")


def receipt(root, commit, artifacts):
    try:
        job = publication(root, discover(root))
        state = repository_state(job)
    except (OSError, HTTPException, KeyError, TypeError, ValueError) as error:
        print(f"Cannot confirm COPR state ({type(error).__name__}). Full checks required.", file=sys.stderr)
        return ""
    data = json.dumps([commit, artifacts, job, state], sort_keys=True).encode()
    return "signed-install-" + hashlib.sha256(data).hexdigest()


if __name__ == "__main__":
    print(receipt(Path.cwd(), os.environ["GITHUB_SHA"], os.environ["VERIFIED_INPUTS"]))
