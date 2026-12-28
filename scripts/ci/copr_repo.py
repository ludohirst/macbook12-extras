# SPDX-License-Identifier: GPL-2.0-or-later
"""Check the complete Pulp publication, including RPMs outside the DNF transaction."""

import gzip
import hashlib
import json
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time
from xml.etree import ElementTree as ET


def validate_project(settings, project, chroot):
    repo = f"https://download.copr.fedorainfracloud.org/results/{project}/{chroot}"
    if (not isinstance(settings, dict) or settings.get("full_name") != project
            or settings.get("storage") != "pulp" or settings.get("devel_mode") is not True
            or settings.get("chroot_repos") != {chroot: f"{repo}/"}):
        raise ValueError(f"Expected manual COPR publication to a single Pulp repository at {repo}/")
    return repo


def get(url, **kwargs):
    import requests

    for attempt in range(3):
        response = requests.get(url, timeout=30, **kwargs)
        pending = response.status_code == 404 and url.endswith("/repodata/repomd.xml")
        if attempt == 2 or (not pending and response.status_code not in (429, 500, 502, 503, 504)):
            break
        time.sleep(5)
    response.raise_for_status()
    return response


def download(url, digest=None):
    response = get(url)
    if digest and hashlib.sha256(response.content).hexdigest() != digest:
        raise ValueError(f"Checksum mismatch for {url}")
    return response.content


def checksum(element):
    value = element.find("{*}checksum")
    if value.get("type") != "sha256" or not re.fullmatch("[0-9a-f]{64}", value.text):
        raise ValueError("Expected SHA-256 repository checksums")
    return value.text


def inventory(url):
    index = ET.fromstring(download(f"{url}/repodata/repomd.xml"))
    if index.tag.split("}")[-1] != "repomd":
        raise ValueError(f"Invalid repository index for {url}")
    primary, = index.findall("{*}data[@type='primary']")
    digest = checksum(primary)
    path = primary.find("{*}location").get("href")
    if path != f"repodata/{digest}-primary.xml.gz":
        raise ValueError("Unexpected COPR primary metadata path")
    metadata = ET.fromstring(gzip.decompress(download(f"{url}/{path}", digest)))
    if metadata.tag.split("}")[-1] != "metadata":
        raise ValueError(f"Invalid primary metadata for {url}")
    result = {}
    for package in metadata.findall("{*}package"):
        version = package.find("{*}version").attrib
        evr = version["epoch"], version["ver"], version["rel"]
        key = package.findtext("{*}name"), package.findtext("{*}arch"), evr
        if key in result:
            raise ValueError(f"Duplicate RPM in {url}: {key}")
        result[key] = checksum(package)
    if len(result) != len(metadata) or len(result) != int(metadata.attrib["packages"]):
        raise ValueError(f"Incomplete repository metadata for {url}")
    return result


def fingerprint(packages):
    # Pulp may regenerate revision numbers and timestamps without changing any RPM.
    return hashlib.sha256(json.dumps(sorted(packages.items())).encode()).hexdigest()


def source_files(path):
    # COPR rebuilds and signs the SRPM. Compare its spec, sources and file modes.
    query = r"%{FILEDIGESTALGO}\n[%{FILENAMES} %{FILEMODES} %{FILEDIGESTS}\n]"
    result = subprocess.check_output(["rpm", "-qp", "--qf", query, path], stdin=subprocess.DEVNULL)
    if not result.startswith(b"8\n") or result.count(b"\n") < 2:
        raise ValueError("Expected SHA-256 source file digests")
    return result


def verify_build(url, build_id, source, staged):
    path = f"{url}-devel/Packages/{source.name[0]}/{source.path.name}"
    with NamedTemporaryFile() as signed:
        signed.write(download(path, staged[source.name, "src", source.evr]))
        signed.flush()
        if source_files(signed.name) != source_files(source.path):
            raise ValueError(f"Staged sources differ from tested SRPM: {source.name}. Increase Version or Release.")
    print(f"Verified COPR build {build_id} against {source.path.name}", file=sys.stderr)


class IncompleteRepository(ValueError):
    """A finished build may not yet be visible in Pulp."""


def check_inventory(sources, public, staged):
    import rpm

    expected = {(name, arch): evr for source in sources for name, arch, evr in source.rpms()}
    for name, arch, evr in public:
        target = expected.get((name, arch))
        if not target or rpm.labelCompare(evr, target) > 0:
            raise ValueError(f"Unexpected package or downgrade: {name} {arch} {evr}")
    for key, digest in staged.items():
        name, arch, evr = key
        if key in public:
            if public[key] != digest:
                raise ValueError(f"Refusing replacement of published RPM: {key}")
        elif expected.get((name, arch)) != evr:
            raise ValueError(f"Unapproved staged RPM: {key}")
    missing = {(name, arch, evr) for (name, arch), evr in expected.items()} - staged.keys()
    if missing:
        raise IncompleteRepository(f"Missing staged RPMs: {sorted(missing)}")
