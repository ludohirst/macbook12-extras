# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare verified SRPMs with COPR and submit only new versions."""

import configparser
import hashlib
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile

import rpm

BASE = "https://copr.fedorainfracloud.org"
SOURCES = Path("/sources")


def api(path, **params):
    import requests

    response = requests.get(f"{BASE}/api_3/{path}", params=params, timeout=30)
    response.raise_for_status()
    return response.json()


def candidate(package, filename, digest):
    path = SOURCES / filename
    if path.name != filename or path.is_symlink() or not path.is_file():
        raise ValueError(f"Invalid source RPM for {package}")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"Source RPM digest mismatch for {package}")
    info = subprocess.check_output(
        ["rpm", "-qp", "--qf", "%{NAME} %{SOURCEPACKAGE} %{EPOCHNUM} %{VERSION} %{RELEASE}", path],
        text=True, stdin=subprocess.DEVNULL,
    )
    name, srpm, epoch, version, release = info.split()
    if name != package or srpm != "1" or filename != f"{name}-{version}-{release}.src.rpm":
        raise ValueError(f"Unexpected source RPM for {package}")
    return path, (epoch, version, release)


def candidates(chroot):
    plan = SOURCES / "plan"
    if plan.is_symlink() or not plan.is_file():
        raise ValueError("Missing or unsafe publication plan")
    result = {}
    packages = set()
    for row in plan.read_text().splitlines():
        key, package, filename, digest, arch, *binaries = row.split()
        if (key in result or package in packages or not binaries
                or arch not in (chroot.rsplit("-", 1)[-1], "noarch")
                or (arch == "noarch" and package.endswith("-kmod"))
                or not all(re.fullmatch(r"[a-z0-9][a-z0-9_-]*", s) for s in (key, package, *binaries))):
            raise ValueError("Invalid or duplicate publication entry")
        path, evr = candidate(package, filename, digest)
        result[key] = (package, path, evr)
        packages.add(package)
    if not result:
        raise ValueError("Empty publication plan")
    return result


def published(package, chroot):
    builds = package["builds"]
    latest = builds["latest"]
    if latest and latest["state"] not in {"succeeded", "failed", "canceled", "skipped"}:
        raise ValueError(f'COPR build {latest["id"]} is still active or has an unknown state')
    success = builds["latest_succeeded"]
    if not success:
        if latest and latest["state"] == "succeeded":
            raise ValueError("Missing successful build metadata")
        return None
    if success["state"] != "succeeded" or chroot not in success["chroots"]:
        raise ValueError("Unexpected COPR build state or target")
    packages = api(f'build/built-packages/{int(success["id"])}')[chroot]["packages"]
    src, = [p for p in packages if p["arch"] == "src" and p["name"] == package["name"]]
    return str(src["epoch"] or 0), src["version"], src["release"]


def plan(project, chroot):
    verified = candidates(chroot)
    owner, name = project.split("/")
    result = api("package/list", ownername=owner, projectname=name,
                 with_latest_build="true", with_latest_succeeded_build="true")
    packages = {p["name"]: p for p in result["items"]}
    upload = []
    for key, (package, _, evr) in verified.items():
        old = published(packages[package], chroot) if package in packages else None
        comparison = rpm.labelCompare(evr, old) if old else 1
        if comparison < 0:
            raise ValueError(f"Refusing downgrade of {package} from {old} to {evr}")
        if comparison > 0:
            upload.append(key)
        decision = "submit" if comparison else "already built"
        print(f"{package}: tested {evr}, published {old}, {decision}", file=sys.stderr)
    return ",".join(upload)


def credential(raw, owner):
    import requests

    config = configparser.ConfigParser(interpolation=None)
    try:
        config.read_string(raw)
        section = config["copr-cli"]
        login, token = section["login"], section["token"]
        if section["copr_url"].rstrip("/") != BASE or section["username"] != owner:
            raise ValueError
        for value in (login, token):
            if not value or not value.isprintable():
                raise ValueError
            print("::add-mask::" + value.replace("%", "%25"), flush=True)
        response = requests.get(f"{BASE}/api_3/auth-check", auth=(login, token),
                                timeout=30, allow_redirects=False)
        if response.status_code != 200 or response.json()["name"] != owner:
            raise ValueError
    except (configparser.Error, KeyError, TypeError, ValueError, requests.RequestException):
        raise SystemExit(f"Check COPR_PUBLISH_CONFIG and its expiration for {owner}.") from None
    return f"[copr-cli]\nlogin = {login}\ntoken = {token}\nusername = {owner}\ncopr_url = {BASE}\n"


def submit(project, chroot, selected):
    verified = candidates(chroot)
    keys = selected.split(",")
    if not set(keys) <= verified.keys() or len(set(keys)) != len(keys):
        raise ValueError("Invalid COPR upload selection")
    with NamedTemporaryFile(mode="w") as config:
        config.write(credential(sys.stdin.read(), project.split("/")[0]))
        config.flush()
        failed = []
        for key in keys:
            print(f"Submitting {key} to {project}", flush=True)
            result = subprocess.run(
                ["copr-cli", "--config", config.name, "build", "--chroot", chroot, project, verified[key][1]],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=900,
            )
            match = re.search(r"Created builds: (\d+)", result.stdout)
            if match:
                print(f'{key}: {BASE}/coprs/build/{match[1]}/', flush=True)
            if result.returncode:
                failed.append(key)
        if failed:
            raise SystemExit(f"COPR submission or build failed for {failed}. Check {BASE}/coprs/{project}/builds/")


if __name__ == "__main__":
    project, chroot, action, *args = sys.argv[1:]
    if action == "plan":
        print("upload=" + plan(project, chroot))
    elif action == "submit":
        submit(project, chroot, *args)
    else:
        raise SystemExit("Expected plan or submit")
