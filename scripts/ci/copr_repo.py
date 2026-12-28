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


TWEAKS_REPLACEMENTS = {
    "macbook12-" + name for name in ("nvme", "camera-config", "cpu-resume", "efi-resume", "wifi-suspend")
}


def check_packages(project, chroot, packages, planned):
    if packages.keys() == planned.keys():
        return False

    # COPR keeps the original source package after its five binaries move to separate specs.
    if ((project, chroot) == ("ludohirst/macbook12-extras-testing", "fedora-45-x86_64")
            and packages.keys() == planned.keys() | {"macbook12-tweaks"}
            and all(planned.get(name) == ("noarch", (name,)) for name in TWEAKS_REPLACEMENTS)):
        builds = packages["macbook12-tweaks"]["builds"]
        if all(b and type(b["id"]) is int and b["id"] == 11606047 and b["state"] == "succeeded"
               and b["chroots"] == [chroot] for b in (builds["latest"], builds["latest_succeeded"])):
            return True
    raise ValueError("COPR must contain exactly the planned packages")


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


# Only already-published source RPMs may survive the split. Staging still has to match public.
TWEAKS_HISTORY = {
    ("0", "1.2", "5.fc45"): "370e061220448d06e4c04926b68e172e2ee7ac96ca2b804b4c12c93d8e876c87",
    ("0", "1.2", "6.fc45"): "72ae5b70fcac941ced13864cce5375dbc5ee01640bcfffeb9d0552a56eef048b",
    ("0", "1.3", "1.fc45"): "94e32fb990ecf66dfe50cf73050ae561aeb2598f67f42eddc5abd2b558299556",
    ("0", "1.4", "1.fc45"): "283081555d2d6767fc886da2af01b0112bc9ed0f51907702bdc28663647ddd6a",
}


def check_inventory(sources, public, staged, *, split_tweaks=False):
    import rpm

    expected = {(name, arch): evr for source in sources for name, arch, evr in source.rpms()}
    for (name, arch, evr), digest in public.items():
        if split_tweaks and (name, arch) == ("macbook12-tweaks", "src") and TWEAKS_HISTORY.get(evr) == digest:
            continue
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
