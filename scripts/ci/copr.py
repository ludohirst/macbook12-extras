# SPDX-License-Identifier: GPL-2.0-or-later
"""Submit tested SRPMs and release a verified COPR staging repository."""

import configparser
from contextlib import contextmanager
from dataclasses import dataclass
import datetime as dt
import hashlib
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile
import time

import rpm

from scripts.ci import copr_repo

BASE = "https://copr.fedorainfracloud.org"
SOURCES = Path("/sources")
TERMINAL = {"succeeded", "failed", "canceled", "skipped", "forked"}


@dataclass(frozen=True)
class Source:
    name: str
    path: Path
    evr: tuple
    arch: str
    binaries: tuple

    def rpms(self):
        yield self.name, "src", self.evr
        for name in self.binaries:
            yield name, self.arch, self.evr


def api(path, **params):
    return copr_repo.get(f"{BASE}/api_3/{path}", params=params).json()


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
        result[key] = Source(package, path, evr, arch, tuple(binaries))
        packages.add(package)
    if not result:
        raise ValueError("Empty publication plan")
    return result


def built(package, chroot, expected=None):
    builds = package["builds"]
    latest = builds["latest"]
    if latest and latest["state"] not in TERMINAL:
        raise ValueError(f'COPR build {latest["id"]} is still active or has an unknown state')
    success = builds["latest_succeeded"]
    if not success:
        if latest and latest["state"] == "succeeded":
            raise ValueError("Missing successful build metadata")
        return None
    if success["state"] != "succeeded" or chroot not in success["chroots"]:
        raise ValueError("Unexpected COPR build state or target")
    packages = api(f'build/built-packages/{int(success["id"])}')[chroot]["packages"]
    if expected is not None:
        actual = {(p["name"], p["arch"], (str(p["epoch"] or 0), p["version"], p["release"])) for p in packages}
        if actual != set(expected):
            raise ValueError(f'Unexpected RPMs in COPR build {success["id"]}')
    src, = [p for p in packages if p["arch"] == "src" and p["name"] == package["name"]]
    return str(src["epoch"] or 0), src["version"], src["release"]


def packages_in(project):
    owner, name = project.split("/")
    result = api("package/list", ownername=owner, projectname=name,
                 with_latest_build="true", with_latest_succeeded_build="true")
    packages = {p["name"]: p for p in result["items"]}
    if len(packages) != len(result["items"]):
        raise ValueError("Duplicate COPR packages")
    return packages


def plan(project, chroot):
    verified = candidates(chroot)
    packages = packages_in(project)
    upload = []
    for key, source in verified.items():
        package, evr = source.name, source.evr
        old = built(packages[package], chroot) if package in packages else None
        comparison = rpm.labelCompare(evr, old) if old else 1
        if comparison < 0:
            raise ValueError(f"Refusing downgrade of {package} from {old} to {evr}")
        if comparison > 0:
            upload.append(key)
        decision = "submit" if comparison else "already built"
        print(f"{package}: tested {evr}, last built {old}, {decision}", file=sys.stderr)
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
        if response.status_code in (401, 403):
            raise SystemExit("::error::COPR rejected the credential. Renew COPR_PUBLISH_CONFIG in copr-publish.")
        if response.status_code != 200:
            raise SystemExit(f"::error::COPR authentication service returned HTTP {response.status_code}.")
        if response.json()["name"] != owner:
            raise ValueError
    except requests.RequestException:
        raise SystemExit("::error::Cannot reach the COPR authentication service. Retry the job.") from None
    except (configparser.Error, KeyError, TypeError, ValueError):
        raise SystemExit(f"::error::Check COPR_PUBLISH_CONFIG in copr-publish for {owner}.") from None
    expiry = re.search(r"^#[ \t]*expiration date:[ \t]*(\d{4}-\d\d-\d\d)(?=[T\s]|$)", raw, re.M)
    try:
        days = (dt.date.fromisoformat(expiry[1]) - dt.datetime.now(dt.timezone.utc).date()).days if expiry else None
    except ValueError:
        days = None
    if days is None:
        print("::warning::COPR token expiry unknown. Include the expiration date comment in COPR_PUBLISH_CONFIG.")
    elif days <= 21:
        print("::warning::COPR token renewal due. Update COPR_PUBLISH_CONFIG in copr-publish.")
    else:
        print("::notice::COPR token valid for more than 21 days.")
    return f"[copr-cli]\nlogin = {login}\ntoken = {token}\nusername = {owner}\ncopr_url = {BASE}\n"


@contextmanager
def client(project):
    with NamedTemporaryFile(mode="w") as config:
        config.write(credential(sys.stdin.read(), project.split("/")[0]))
        config.flush()
        yield ["copr-cli", "--config", config.name]


def submit(project, chroot, selected):
    verified = candidates(chroot)
    keys = selected.split(",")
    if not set(keys) <= verified.keys() or len(set(keys)) != len(keys):
        raise ValueError("Invalid COPR upload selection")
    with client(project) as command:
        failed = []
        for key in keys:
            print(f"Submitting {key} to {project}", flush=True)
            result = subprocess.run(
                [*command, "build", "--chroot", chroot, project, verified[key].path],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=900,
            )
            match = re.search(r"Created builds: (\d+)", result.stdout)
            if match:
                print(f'{key}: {BASE}/coprs/build/{match[1]}/', flush=True)
            if result.returncode:
                failed.append(key)
        if failed:
            raise SystemExit(f"COPR submission or build failed for {failed}. Check {BASE}/coprs/{project}/builds/")


def idle(project):
    # A pending submission may not have a package yet.
    owner, name = project.split("/")
    offset = 0
    while True:
        page = api("build/list", ownername=owner, projectname=name, limit=100, offset=offset)
        for build in page["items"]:
            if build["state"] not in TERMINAL:
                raise ValueError(f'COPR build {build["id"]} is active or unknown')
        if len(page["items"]) < page["meta"]["limit"]:
            return
        offset += len(page["items"])


def check_packages(project, chroot, packages, sources):
    planned = {s.name: (s.arch, s.binaries) for s in sources}
    split = copr_repo.check_packages(project, chroot, packages, planned)
    if split and any(rpm.labelCompare(s.evr, ("0", "1.4", "1.fc45")) <= 0
                     for s in sources if s.name in copr_repo.TWEAKS_REPLACEMENTS):
        raise ValueError("Split packages must upgrade macbook12-tweaks 1.4-1")
    return split


def inspect(project, chroot, url):
    sources = candidates(chroot).values()
    idle(project)
    packages = packages_in(project)
    split_tweaks = check_packages(project, chroot, packages, sources)
    public = copr_repo.inventory(url)
    for attempt in range(10):
        staged = copr_repo.inventory(f"{url}-devel")
        try:
            copr_repo.check_inventory(sources, public, staged, split_tweaks=split_tweaks)
            break
        except copr_repo.IncompleteRepository:
            if attempt == 9:
                raise
            print("Waiting for staged COPR metadata", file=sys.stderr)
            time.sleep(15)
    for source in sources:
        package = packages[source.name]
        if built(package, chroot, source.rpms()) != source.evr:
            raise ValueError(f"Unexpected COPR version for {source.name}")
        build_id = int(package["builds"]["latest_succeeded"]["id"])
        copr_repo.verify_build(url, build_id, source, staged)
    print("baseline=" + copr_repo.fingerprint(public))
    print("snapshot=" + copr_repo.fingerprint(staged))
    print("promote=" + str(public != staged).lower())
    print("upgrade=" + str(bool(public) and public != staged).lower())


def promote(project, url, baseline, snapshot):
    if (baseline == snapshot or copr_repo.fingerprint(copr_repo.inventory(url)) != baseline
            or copr_repo.fingerprint(copr_repo.inventory(f"{url}-devel")) != snapshot):
        raise ValueError("COPR changed during validation or there is nothing to publish")
    idle(project)
    with client(project) as command:
        result = subprocess.run([*command, "regenerate-repos", project], timeout=90,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result.returncode:
            raise SystemExit(f"Failed to regenerate {project}. Check COPR project permissions.")
    print(f"Requested publication of {snapshot} in {project}")


def confirm(url, snapshot):
    for attempt in range(10):
        if copr_repo.fingerprint(copr_repo.inventory(url)) == snapshot:
            if copr_repo.fingerprint(copr_repo.inventory(f"{url}-devel")) != snapshot:
                raise ValueError("Staging changed during publication")
            print(f"Public RPM checksums match {snapshot}")
            return
        if attempt < 9:
            time.sleep(15)
    raise SystemExit("Public COPR repository did not converge on the verified RPMs")


def main(project, chroot, action, *args):
    owner, name = project.split("/")
    settings = api("project/", ownername=owner, projectname=name)
    url = copr_repo.validate_project(settings, project, chroot)
    if action == "plan":
        print("upload=" + plan(project, chroot))
    elif action == "auth":
        credential(sys.stdin.read(), owner)
        print("COPR credential verified. No new SRPMs to submit.")
    elif action == "submit":
        submit(project, chroot, *args)
    elif action == "inspect":
        inspect(project, chroot, url)
    elif action == "promote":
        promote(project, url, *args)
    elif action == "confirm":
        confirm(url, *args)
    else:
        raise SystemExit("Expected plan, auth, submit, inspect, promote or confirm")


if __name__ == "__main__":
    main(*sys.argv[1:])
