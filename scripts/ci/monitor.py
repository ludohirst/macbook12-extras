# SPDX-License-Identifier: GPL-2.0-or-later
"""Report persistent release problems without reading any publishing credentials."""

import datetime as dt
import json
import os
from pathlib import Path
import subprocess

from scripts.ci import copr_repo
from scripts.ci.fingerprint import PUBLISH_JOB, api
from scripts.ci.packages import discover, publication
from scripts.ci.publication import version

REPO = "ludohirst/macbook12-extras"
URL = f"https://github.com/{REPO}"
# Allow for delayed cron jobs, including the four-day gap between builder scans.
INTERVALS = {"fedora45": 36, "upstream-wifi": 36, "upstream-audio": 192,
             "container-security": 120, "dependabot-merge": 9}


def get(path):
    return api(f"repos/{REPO}/{path}")


def pages(path):
    data = subprocess.check_output(["gh", "api", "--paginate", "--slurp", f"repos/{REPO}/{path}"], timeout=45)
    return [item for page in json.loads(data) for item in page]


def change(path, **fields):
    method = "POST" if path == "issues" else "PATCH"
    subprocess.run(["gh", "api", "--silent", "--method", method, f"repos/{REPO}/{path}", "--input", "-"],
                   input=json.dumps(fields), text=True, check=True, timeout=30)


def sync(reports, *, write):
    # Only explicitly healthy observations close issues. Missing observations mean unknown.
    managed = {}
    for issue in pages("issues?state=open&creator=github-actions%5Bbot%5D&per_page=100"):
        if ("pull_request" not in issue and issue["user"]["id"] == 41898282
                and issue["user"]["login"] == "github-actions[bot]"):
            managed[(issue["body"] or "").partition("\n")[0]] = issue
    for key, problem in reports.items():
        marker = f"<!-- macbook12-monitor:{key} -->"
        issue = managed.get(marker)
        print(f"{key}: {problem or 'ok'}")
        if not write:
            continue
        if problem:
            body = f"{marker}\n{problem}\n\nThis issue closes automatically when the check passes."
            if not issue:
                change("issues", title=f"Check {key} automation", body=body)
            elif issue["body"] != body:
                change(f'issues/{int(issue["number"])}', body=body)
        elif issue:
            change(f'issues/{int(issue["number"])}', state="closed")


def age(now, item):
    return now - dt.datetime.fromisoformat(item["created_at"])


def scheduled(name, hours, now):
    path = f"actions/workflows/{name}.yml"
    runs = get(f"{path}/runs?branch=main&event=schedule&per_page=3")["workflow_runs"]
    if age(now, runs[0] if runs else get(path)) > dt.timedelta(hours=hours):
        return {name: f"No [scheduled run]({URL}/{path}) in the last {hours} hours. Check the workflow is enabled."}
    for run in runs:
        if run["status"] == "completed":
            if run["conclusion"] != "success":
                return {name: f"The latest [scheduled run]({URL}/actions/runs/{int(run['id'])}) did not pass."}
            return {name: None}
    print(f"{name}: waiting for a completed scheduled run")
    return {}


def drivers(now):
    reports = {"audio driver PR": None, "wifi driver PR": None}
    for pr in pages("pulls?state=open&base=main&per_page=100"):
        head = pr["head"]
        if (pr["user"]["login"] != "lh-mac12-upstream-driver[bot]" or pr["draft"]
                or not head["repo"] or head["repo"]["full_name"] != REPO):
            continue
        for driver in ("audio", "wifi"):
            if head["ref"] == f"automation/upstream-{driver}" and age(now, pr) > dt.timedelta(days=1):
                reports[f"{driver} driver PR"] = (f"Driver PR #{int(pr['number'])} has been open for over a day. "
                                                  "Check its required checks and auto-merge status.")
    return reports


def inventory():
    root = Path.cwd()
    job = publication(root, discover(root))
    project, chroot = job["project"], job["chroot"]
    owner, name = project.split("/")
    settings = copr_repo.get("https://copr.fedorainfracloud.org/api_3/project/",
                             params={"ownername": owner, "projectname": name}).json()
    url = copr_repo.validate_project(settings, project, chroot)
    public = copr_repo.inventory(url)
    staged = copr_repo.inventory(f"{url}-devel")
    link = f"[COPR builds](https://copr.fedorainfracloud.org/coprs/{project}/builds/)"
    if public != staged:
        return f"Staging and the public RPMs differ. Check the {link} and the latest publishing job."
    for key, package in job["packages"].items():
        source = package["source"]
        spec = root / "packages" / key / f"{source}.spec"
        epoch, ver, release = version(spec.read_text(), spec)
        evr = epoch, ver, f"{release}.fc{chroot.split('-')[1]}"
        expected = [(source, "src")] + [(rpm, package["arch"]) for rpm in package["install"]]
        if any((rpm, arch, evr) not in public for rpm, arch in expected):
            return f"The current {key} release is missing from the public repository. Check the {link}."
    return None


def credential(job):
    # Only interpret fixed messages. Never forward logs or annotations into public issues.
    check = int(job["check_run_url"].split("/")[-1])
    for note in pages(f"check-runs/{check}/annotations?per_page=100"):
        if note["message"].startswith("COPR token renewal due."):
            return {"COPR credential": "COPR reports 21 days or less remaining. Renew COPR_PUBLISH_CONFIG in copr-publish."}
        if note["message"].startswith("COPR token expiry unknown."):
            return {"COPR credential": "Include the expiration date comment in COPR_PUBLISH_CONFIG in copr-publish."}
        if note["message"] == "COPR token valid for more than 21 days.":
            return {"COPR credential": None}
    print("No credential status reported. Leaving any existing warning open.")
    return {}


def publisher(now):
    runs = get("actions/workflows/fedora45.yml/runs?branch=main&per_page=50")["workflow_runs"]
    for run in runs:
        if run["event"] not in ("push", "schedule"):
            continue
        if run["status"] != "completed":
            if age(now, run) < dt.timedelta(hours=3):
                print("Fedora run in progress. Deferring COPR comparison.")
                return None
            continue
        number = int(run["id"])
        jobs = get(f"actions/runs/{number}/jobs?per_page=100")["jobs"]
        job = next((j for j in jobs if j["name"] == PUBLISH_JOB), None)
        if not job or job["conclusion"] == "skipped":
            continue
        return number, job
    return None, None


def collect(now):
    reports, errors = {}, []

    def observe(name, check, *args):
        try:
            return check(*args)
        except Exception as error:
            errors.append(name)
            print(f"Could not read {name} ({type(error).__name__})")

    for name, hours in INTERVALS.items():
        reports.update(observe(name, scheduled, name, hours, now) or {})
    reports.update(observe("driver PRs", drivers, now) or {})
    latest = observe("publishing jobs", publisher, now)
    if latest:
        number, job = latest
        if job:
            reports.update(observe("credential status", credential, job) or {})
        problem = observe("COPR packages", inventory)
        if not job:
            reports["COPR publishing"] = "No recent publishing job found. Check the Fedora workflow on main."
        elif job["conclusion"] != "success":
            link = f"{URL}/actions/runs/{number}"
            if link in (reports.get("fedora45") or ""):
                del reports["fedora45"]
            reports["COPR publishing"] = f"The [publishing job]({link}) did not pass." + (f" {problem}" if problem else "")
        elif "COPR packages" not in errors:
            reports["COPR publishing"] = problem
    reports["release monitor"] = "Could not check " + ", ".join(errors) + ". Check the monitor run." if errors else None
    return reports


def main():
    if os.environ["GITHUB_REPOSITORY"] != REPO or os.environ["GITHUB_REF"] != "refs/heads/main":
        raise SystemExit("Monitoring requires the public main branch")
    write = os.environ["GITHUB_EVENT_NAME"] == "schedule"
    if not write:
        print("Preview only. No issues will be changed.")
    reports = collect(dt.datetime.now(dt.timezone.utc))
    if write and get("commits/main")["sha"] != os.environ["GITHUB_SHA"]:
        raise SystemExit("Main has moved. Leaving existing issues alone.")
    sync(reports, write=write)
    if reports["release monitor"]:
        raise SystemExit("Some checks were unavailable.")


if __name__ == "__main__":
    main()
