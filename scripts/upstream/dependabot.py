# SPDX-License-Identifier: GPL-2.0-or-later
"""Select a single verified Dependabot update without checking out PR code."""

import base64
import json
import os
import re
import subprocess
import sys

REPO = "ludohirst/macbook12-extras"
BOT = 49699333
PINS = {
    "docker": (
        r"containers/[\w-]+/Dockerfile",
        r"FROM ([\w./-]+):([\w.-]+)@sha256:([0-9a-f]{64})( AS [\w-]+)?",
    ),
    "github_actions": (
        r"\.github/workflows/[\w-]+\.ya?ml",
        r"( +(?:- )?uses: )(actions/[\w-]+)(/[\w/-]+)?@([0-9a-f]{40}) # v([\d.]+)",
    ),
}


def api(path):
    return json.loads(subprocess.check_output(["gh", "api", "repos/" + path], timeout=30))


def upgrade(old, new):
    if not all(re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", v) for v in (old, new)):
        return False
    before, after = (tuple(map(int, v.split("."))) for v in (old, new))
    return before[0] == after[0] and before < after


def pin(kind, before, after):
    old = re.fullmatch(PINS[kind][1], before)
    new = re.fullmatch(PINS[kind][1], after)
    if not old or not new:
        return None
    if kind == "docker":
        if old.group(1, 4) != new.group(1, 4) or old[3] == new[3]:
            return None
        if old[2] == new[2] or upgrade(old[2], new[2]):
            return old[1], old[2], old[3], new[2], new[3]
    elif (old.group(1, 2, 3) == new.group(1, 2, 3) and old[4] != new[4]
          and upgrade(old[5], new[5])):
        return old[2], old[5], old[4], new[5], new[4]
    return None


def eligible(kind, changes):
    updates = set()
    for path, before, after in changes:
        if not re.fullmatch(PINS[kind][0], path):
            return False
        old, new = before.split("\n"), after.split("\n")
        if len(old) != len(new):
            return False
        updates.update(pin(kind, a, b) for a, b in zip(old, new) if a != b)
    if len(updates) != 1 or None in updates:
        return False
    (project, old, previous, new, current), = updates
    return kind == "docker" or (
        api(f"{project}/commits/v{old}")["sha"] == previous
        and api(f"{project}/commits/v{new}")["sha"] == current
    )


def tree(ref):
    listing = api(f"{REPO}/git/trees/{ref}?recursive=1")
    if listing["truncated"]:
        raise ValueError("Incomplete repository tree")
    return {item["path"]: (item["mode"], item["sha"])
            for item in listing["tree"] if item["type"] != "tree"}


def blob(sha):
    data = api(f"{REPO}/git/blobs/{sha}")
    return base64.b64decode(data["content"]).decode()


def candidate(pr, base):
    head, target = pr["head"], pr["base"]
    prefix, _, path = head["ref"].partition("/")
    kind, _, name = path.partition("/")
    if (prefix != "dependabot" or kind not in PINS or not name
            or pr["user"]["id"] != BOT or pr["user"]["login"] != "dependabot[bot]"
            or pr["state"] != "open" or pr["draft"] or pr["auto_merge"]
            or not head["repo"] or head["repo"]["full_name"] != REPO
            or target["repo"]["full_name"] != REPO or target["ref"] != "main" or target["sha"] != base
            or not re.fullmatch("[0-9a-f]{40}", head["sha"])):
        return None
    sha = head["sha"]
    commit = api(f"{REPO}/commits/{sha}")
    if (not commit["commit"]["verification"]["verified"] or (commit["author"] or {}).get("id") != BOT
            or (commit["committer"] or {}).get("login") not in ("web-flow", "dependabot[bot]")
            or [p["sha"] for p in commit["parents"]] != [base]):
        return None
    checks = api(f"{REPO}/commits/{sha}/check-runs?check_name=PR%20checks")
    if checks["total_count"] != 1 or len(checks["check_runs"]) != 1:
        return None
    check = checks["check_runs"][0]
    if (check["app"]["id"] != 15368 or check["name"] != "PR checks" or check["head_sha"] != sha
            or check["conclusion"] != "success"):
        return None
    old, new = tree(base), tree(sha)
    if old.keys() != new.keys():
        return None
    paths = [path for path in new if old[path] != new[path]]
    if any(old[p][0] != "100644" or new[p][0] != "100644" or not re.fullmatch(PINS[kind][0], p)
           for p in paths):
        return None
    changes = ((p, blob(old[p][1]), blob(new[p][1])) for p in paths)
    return kind if eligible(kind, changes) else None


def main():
    if os.environ["GITHUB_REPOSITORY"] != REPO or os.environ["GITHUB_REF"] != "refs/heads/main":
        raise SystemExit("Requires the public main branch")
    prs = api(f"{REPO}/pulls?state=open&base=main&per_page=100")
    for pr in sorted(prs, key=lambda p: p["head"]["ref"].startswith("dependabot/github_actions/")):
        kind = candidate(pr, os.environ["GITHUB_SHA"])
        if kind and api(f"{REPO}/pulls/{pr['number']}")["mergeable_state"] == "clean":
            print(f"Eligible {kind} update in PR #{pr['number']}", file=sys.stderr)
            print(f"kind={kind}\nnumber={pr['number']}\nsha={pr['head']['sha']}")
            return
    print("No eligible Dependabot updates.", file=sys.stderr)


if __name__ == "__main__":
    main()
