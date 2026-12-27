# SPDX-License-Identifier: GPL-2.0-or-later
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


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
                        APP_SLUG="test-app", BOT_ID="123")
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
  "merged_at":${MERGED:-null},"head":{"sha":"$sha","repo":{"full_name":"$GITHUB_REPOSITORY"}}}]
EOF
elif [[ $* == *"repos/$GITHUB_REPOSITORY/pulls "* && $* == *"head=$branch"* && $* == *"base=main"* ]]; then
    echo "$branch" >> "$HOME/created"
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
        self.assertEqual(self.propose("audio", "1"), original)
        updated = self.propose("audio", "2")
        self.assertNotEqual(updated, original)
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

    def test_reuse_merged_branch(self):
        original = self.propose("wifi", "1")
        self.git("switch", "main")
        self.git("merge", "--ff-only", original)
        self.git("push", "origin", "main")
        self.env.update(GITHUB_SHA=original, STATE="closed", MERGED='"2026-01-01T00:00:00Z"')
        self.assertNotEqual(self.propose("wifi", "2", count=2), original)
