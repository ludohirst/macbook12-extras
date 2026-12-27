# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare verified driver SRPMs with COPR and submit only new versions."""

import configparser
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile

import rpm

BASE = "https://copr.fedorainfracloud.org"
SOURCES = Path("/sources")
DRIVERS = ("audio", "wifi")


def api(path, **params):
    import requests

    response = requests.get(f"{BASE}/api_3/{path}", params=params, timeout=30)
    response.raise_for_status()
    return response.json()


def source(driver):
    name = f"macbook12-{driver}-kmod"
    path, = SOURCES.glob(f"{name}-*.src.rpm")
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Invalid source RPM for {driver}")
    return path


def candidate(driver):
    info = subprocess.check_output(
        ["rpm", "-qp", "--qf", "%{NAME} %{SOURCEPACKAGE} %{EPOCHNUM} %{VERSION} %{RELEASE}", source(driver)],
        text=True,
    )
    name, srpm, epoch, version, release = info.split()
    if name != f"macbook12-{driver}-kmod" or srpm != "1":
        raise ValueError(f"Unexpected source RPM for {driver}")
    return name, (epoch, version, release)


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
    owner, name = project.split("/")
    result = api("package/list", ownername=owner, projectname=name,
                 with_latest_build="true", with_latest_succeeded_build="true")
    packages = {p["name"]: p for p in result["items"]}
    upload = []
    for driver in DRIVERS:
        package, evr = candidate(driver)
        old = published(packages[package], chroot) if package in packages else None
        comparison = rpm.labelCompare(evr, old) if old else 1
        if comparison < 0:
            raise ValueError(f"Refusing downgrade of {package} from {old} to {evr}")
        if comparison > 0:
            upload.append(driver)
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
    drivers = selected.split(",")
    if not set(drivers) <= set(DRIVERS) or len(set(drivers)) != len(drivers):
        raise ValueError("Invalid COPR upload selection")
    with NamedTemporaryFile(mode="w") as config:
        config.write(credential(sys.stdin.read(), project.split("/")[0]))
        config.flush()
        failed = []
        for driver in drivers:
            print(f"Submitting {driver} to {project}", flush=True)
            result = subprocess.run(
                ["copr-cli", "--config", config.name, "build", "--chroot", chroot, project, source(driver)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=900,
            )
            match = re.search(r"Created builds: (\d+)", result.stdout)
            if match:
                print(f'{driver}: {BASE}/coprs/build/{match[1]}/', flush=True)
            if result.returncode:
                failed.append(driver)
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
