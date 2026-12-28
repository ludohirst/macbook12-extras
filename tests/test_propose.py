# SPDX-License-Identifier: GPL-2.0-or-later
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml


class UpstreamProposals(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.root = self.home / "checkout"
        self.attempt = 0
        self.env = dict(HOME=temp.name, PATH=f"{temp.name}:/usr/bin:/bin",
                        GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="file",
                        GITHUB_REPOSITORY="ludohirst/macbook12-extras", GITHUB_RUN_ID="1",
                        APP_SLUG="test-app", BOT_ID="123", GITHUB_EVENT_NAME="schedule")
        for path in ("scripts/upstream", "packages/audio", "packages/wifi"):
            shutil.copytree(path, self.root / path)
        (self.root / "scripts/build").mkdir()
        shutil.copy("scripts/build/target.sh", self.root / "scripts/build")
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Reviewer")
        self.git("config", "user.email", "reviewer@example.com")
        self.git("add", ".")
        self.git("commit", "-m", "baseline")
        self.env["GITHUB_SHA"] = self.git("rev-parse", "HEAD")
        self.git("clone", "--bare", ".", "../origin.git")
        self.git("remote", "add", "origin", "../origin.git")

        gh = self.home / "gh"
        gh.write_text("""#!/usr/bin/env bash
set -eu
branch=automation/upstream-$DRIVER
if [[ $* == "api repos/$GITHUB_REPOSITORY/pulls?state=all&base=main&head=ludohirst:$branch&per_page=1" ]]; then
    if [[ ! -f $HOME/created ]]; then echo '[]'; exit; fi
    sha=$(git --git-dir=../origin.git rev-parse "$branch")
    cat <<EOF
[{"state":"${STATE:-open}","number":1,"user":{"login":"${OWNER:-test-app[bot]}"},
  "auto_merge":${ARMED:-true},"draft":false,
  "merged_at":${MERGED:-null},"head":{"sha":"$sha","repo":{"full_name":"$GITHUB_REPOSITORY"}}}]
EOF
elif [[ $* == *"repos/$GITHUB_REPOSITORY/pulls "* && $* == *"head=$branch"* && $* == *"base=main"* ]]; then
    echo "$branch" >> "$HOME/created"
    echo 1
elif [[ $* == "api graphql "*autoMergeAllowed* ]]; then
    echo "${ALLOW:-true}"
elif [[ $* == "api repos/$GITHUB_REPOSITORY/rules/branches/main" ]]; then
    if [[ ${DISABLED:-} == true ]]; then echo '[]'; exit; fi
    cat <<EOF
[{"type":"pull_request"},{"type":"required_status_checks","parameters":{
  "strict_required_status_checks_policy":${STRICT:-true},
  "required_status_checks":[{"context":"${CHECK:-PR checks}","integration_id":${APP:-15368}}]}}]
EOF
elif [[ $* == "api repos/$GITHUB_REPOSITORY/pulls/2" ]]; then
    cat <<EOF
{"state":"open","draft":false,"user":{"login":"dependabot[bot]"},"commits":1,"auto_merge":null,
 "mergeable_state":"${READY:-clean}","base":{"ref":"main","sha":"$GITHUB_SHA","repo":{"full_name":"$GITHUB_REPOSITORY"}},
 "head":{"ref":"dependabot/${UPDATE:-docker/fedora-45}","sha":"$HEAD_SHA","repo":{"full_name":"$GITHUB_REPOSITORY"}}}
EOF
elif [[ $* == "api --method PUT repos/$GITHUB_REPOSITORY/pulls/2/merge -f sha=${HEAD_SHA:-} -f merge_method=squash" ]]; then
    echo "$HEAD_SHA" >> "$HOME/requests"
    if [[ -n ${REFUSAL:-} ]]; then
        jq -n --arg message "$REFUSAL" '{message:$message}'
        exit 1
    fi
    echo '{"merged":true}'
elif [[ $* == "api repos/$GITHUB_REPOSITORY/pulls/1" ]]; then
    sha=$(git --git-dir=../origin.git rev-parse "$branch")
    cat <<EOF
{"state":"open","draft":${DRAFT:-false},"number":1,"node_id":"PR_1","user":{"id":${AUTHOR:-123}},
 "base":{"ref":"main","sha":"$GITHUB_SHA","repo":{"full_name":"$GITHUB_REPOSITORY"}},
 "head":{"ref":"$branch","sha":"${HEAD_SHA:-$sha}","repo":{"full_name":"${SOURCE:-$GITHUB_REPOSITORY}"}},
 "commits":1,"changed_files":2,"auto_merge":${QUEUED:-null}}
EOF
elif [[ $* == "api graphql "*enablePullRequestAutoMerge* ]]; then
    sha=$(git --git-dir=../origin.git rev-parse "$branch")
    [[ $* == *'expectedHeadOid:$sha'* && $* == *'mergeMethod:SQUASH'* && $* == *"id=PR_1 -f sha=$sha" ]]
    echo "$sha" >> "$HOME/requests"
    echo '{"data":{"enablePullRequestAutoMerge":{"pullRequest":{"autoMergeRequest":{"mergeMethod":"SQUASH"}}}}}'
else
    echo "Unexpected gh call: $*" >&2
    exit 1
fi
""")
        gh.chmod(0o700)

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, env=self.env, capture_output=True,
                              text=True, check=True).stdout.strip()

    def propose(self, driver, digit, reject=False, count=1):
        self.git("switch", "--detach", "--discard-changes", "main")
        self.env.update(DRIVER=driver, GIT_COMMITTER_DATE=f"@170000000{self.attempt} +0000")
        self.attempt += 1
        pins = [digit * 40, digit * 64] if driver == "audio" else [
            f"99.0.{digit}-300.fc45.x86_64", digit * 64, digit * 64]
        subprocess.run(["python3", "scripts/upstream/pins.py", "apply", driver, " ".join(pins)],
                       cwd=self.root, env=self.env, check=True)
        result = subprocess.run(["bash", "scripts/upstream/propose.sh", driver], cwd=self.root,
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, not reject, result.stderr)
        branch = f"automation/upstream-{driver}"
        self.assertEqual((self.home / "created").read_text().splitlines(), [branch] * count)
        self.assertEqual(self.git("--git-dir=../origin.git", "rev-parse", "main"), self.env["GITHUB_SHA"])
        head = self.git("--git-dir=../origin.git", "rev-parse", branch)
        if not reject:
            self.git("diff", "--exit-code", head)
        return head

    def test_refresh_one_pr_and_protect_reviewer_changes(self):
        original = self.propose("audio", "1")
        self.assertEqual((self.home / "requests").read_text().splitlines(), [original])
        self.env["QUEUED"] = "true"
        self.assertEqual(self.propose("audio", "1"), original)
        updated = self.propose("audio", "2")
        self.assertNotEqual(updated, original)
        self.assertEqual((self.home / "requests").read_text().splitlines(), [original])
        self.git("switch", "--detach", updated)
        self.git("commit", "--allow-empty", "-m", "manual change")
        self.git("push", "origin", "HEAD:refs/heads/automation/upstream-audio")
        manual = self.git("rev-parse", "HEAD")
        self.assertEqual(self.propose("audio", "3", reject=True), manual)

    def test_refuse_unowned_or_closed_pr(self):
        original = self.propose("wifi", "1")
        self.env["OWNER"] = "reviewer"
        self.assertEqual(self.propose("wifi", "2", reject=True), original)
        del self.env["OWNER"]
        self.env["STATE"] = "closed"
        self.assertEqual(self.propose("wifi", "2", reject=True), original)

    def test_only_merge_the_checked_dependabot_revision(self):
        sha = "f" * 40
        self.env.update(DRIVER="dependabot", GITHUB_REF="refs/heads/main", HEAD_SHA=sha)
        for change in (dict(DISABLED="true"), dict(STRICT="false"), dict(HEAD_SHA="e" * 40),
                       dict(READY="blocked"), dict(GITHUB_EVENT_NAME="workflow_dispatch"), {}):
            with self.subTest(change=change):
                result = subprocess.run(["bash", "scripts/upstream/auto-merge.sh", "dependabot", "2", sha],
                                        cwd=self.root, env=self.env | change, capture_output=True, text=True)
                self.assertEqual(result.returncode == 0, "GITHUB_EVENT_NAME" not in change, result.stderr)
                self.assertEqual((self.home / "requests").exists(), not change)

    def test_actions_update_uses_the_checked_sha_and_leaves_permission_denials_open(self):
        sha = "a" * 40
        self.env.update(DRIVER="dependabot", GITHUB_REF="refs/heads/main", HEAD_SHA=sha,
                        UPDATE="github_actions/actions/cache-6.1.0")
        denied = "refusing to allow a GitHub App to update workflow without `workflows` permission"
        for refusal, expected in (("", "Merged verified"), (denied, "Left open"), ("Server error", None)):
            with self.subTest(refusal=refusal):
                result = subprocess.run(["bash", "scripts/upstream/auto-merge.sh", "dependabot", "2", sha],
                                        cwd=self.root, env=self.env | {"REFUSAL": refusal},
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode == 0, expected is not None, result.stderr)
                if expected:
                    self.assertIn(expected, result.stdout)
                if refusal:
                    self.assertNotIn("Merged verified", result.stdout)
        self.assertEqual((self.home / "requests").read_text().splitlines(), [sha] * 3)

    def test_no_auto_merge_without_enforced_rules(self):
        for i, change in enumerate((dict(DISABLED="true"), dict(ALLOW="false"), dict(STRICT="false"), dict(APP="42"),
                                    dict(CHECK="unrelated")), 1):
            with self.subTest(change=change):
                self.env.update(change)
                self.propose("wifi", str(i))
                self.assertFalse((self.home / "requests").exists())
                del self.env[next(iter(change))]

    def test_recheck_head_and_owner_before_request(self):
        for change in (dict(HEAD_SHA="0" * 40), dict(SOURCE="someone/fork"), dict(AUTHOR="999"),
                       dict(DRAFT="true")):
            with self.subTest(change=change):
                self.env.update(change)
                self.propose("audio", "1", reject=True)
                self.assertFalse((self.home / "requests").exists())
                del self.env[next(iter(change))]

    def test_new_main_refreshes_a_pending_pr_but_respects_opt_out(self):
        old = self.propose("audio", "1")
        self.git("switch", "main")
        self.git("commit", "--allow-empty", "-m", "other package")
        self.git("push", "origin", "main")
        self.env.update(GITHUB_SHA=self.git("rev-parse", "main"), GITHUB_EVENT_NAME="push")
        new = self.propose("audio", "1")
        self.assertNotEqual(old, new)
        self.assertEqual(self.git("rev-parse", new + "^"), self.env["GITHUB_SHA"])
        self.assertEqual((self.home / "requests").read_text().splitlines(), [old, new])
        self.env["ARMED"] = "null"
        self.assertEqual(self.propose("audio", "1"), new)
        self.assertEqual((self.home / "requests").read_text().splitlines(), [old, new])

    def test_select_only_pending_app_prs(self):
        workflow = yaml.safe_load(Path(".github/workflows/upstream-refresh.yml").read_text())
        script = workflow["jobs"]["pending"]["steps"][0]["run"]
        (self.home / "gh").write_text("""#!/usr/bin/env bash
set -eu
case $* in
    *head=ludohirst:automation/upstream-audio) echo "$PRS" ;;
    *head=ludohirst:automation/upstream-wifi) echo '[]' ;;
    *) exit 1 ;;
esac
""")
        output = self.home / "output"
        pr = {"user": {"login": "lh-mac12-upstream-driver[bot]"}, "draft": False,
              "auto_merge": {"merge_method": "squash"},
              "head": {"repo": {"full_name": self.env["GITHUB_REPOSITORY"]}}}
        for change in ({}, {"user": {"login": "dependabot[bot]"}}, {"draft": True}, {"auto_merge": None},
                       {"head": {"repo": {"full_name": "other/fork"}}}):
            output.write_text("")
            env = dict(self.env, GITHUB_OUTPUT=str(output), GITHUB_REPOSITORY_OWNER="ludohirst",
                       PRS=json.dumps([pr | change]))
            subprocess.run(["bash", "-eo", "pipefail", "-c", script], env=env, check=True)
            self.assertEqual(output.read_text(), "" if change else "audio=true\n")

    def test_reuse_merged_branch(self):
        original = self.propose("wifi", "1")
        self.git("switch", "main")
        self.git("merge", "--ff-only", original)
        self.git("push", "origin", "main")
        self.env.update(GITHUB_SHA=original, STATE="closed", MERGED='"2026-01-01T00:00:00Z"')
        self.assertNotEqual(self.propose("wifi", "2", count=2), original)
