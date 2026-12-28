# SPDX-License-Identifier: GPL-2.0-or-later
import base64
import io
import os
import unittest
from unittest.mock import patch

from scripts.upstream import dependabot as bot

DOCKER = "containers/audit/Dockerfile"
WORKFLOW = ".github/workflows/fedora45.yml"
BASE, HEAD = "a" * 40, "b" * 40


def image(tag, digit="a"):
    return f"FROM ghcr.io/zizmorcore/zizmor:{tag}@sha256:{digit * 64} AS zizmor\n"


class DependabotUpdates(unittest.TestCase):
    def test_select_one_ready_update_from_main(self):
        def pr(number, kind):
            return {"number": number, "head": {"ref": f"dependabot/{kind}/test", "sha": str(number) * 40}}

        prs = [pr(1, "github_actions"), pr(2, "docker"), pr(3, "docker")]
        responses = {f"{bot.REPO}/pulls?state=open&base=main&per_page=100": prs,
                     f"{bot.REPO}/pulls/2": {"mergeable_state": "blocked"},
                     f"{bot.REPO}/pulls/3": {"mergeable_state": "clean"}}
        with patch.dict(os.environ, GITHUB_REPOSITORY=bot.REPO, GITHUB_REF="refs/heads/main", GITHUB_SHA=BASE), \
                patch.object(bot, "api", side_effect=responses.__getitem__), \
                patch.object(bot, "candidate", return_value="docker"), \
                patch("sys.stdout", new_callable=io.StringIO) as outputs, patch("sys.stderr", io.StringIO()):
            bot.main()
            self.assertEqual(outputs.getvalue(), "kind=docker\nnumber=3\nsha=" + "3" * 40 + "\n")
            os.environ["GITHUB_REF"] = "refs/heads/other"
            with self.assertRaises(SystemExit):
                bot.main()

    def test_single_image_only(self):
        for old, new in (("45", "45"), ("latest", "latest"), ("1.2.3", "1.2.4"), ("1.2.3", "1.3.0")):
            files = [(f"containers/{name}/Dockerfile", image(old), image(new, "b")) for name in ("one", "two")]
            self.assertTrue(bot.eligible("docker", files))
        before = image("1.2.3")
        after = image("1.2.4", "b")
        for bad in (before, image("1.2.4"), image("2.0.0", "b"), image("1.2.2", "b"), image("latest", "b"),
                    image("1.3.0-rc1", "b"), after.replace("ghcr.io", "example.org"), after.replace(" AS", " as"),
                    after + "RUN true\n", after.rstrip()):
            with self.subTest(bad=bad):
                self.assertFalse(bot.eligible("docker", [(DOCKER, before, bad)]))
        self.assertFalse(bot.eligible("docker", [(DOCKER, image("45"), image("46", "b"))]))
        self.assertFalse(bot.eligible("docker", [(DOCKER, before * 2, after + image("1.3.0", "b"))]))

    def test_action_paths_and_release_tag(self):
        old = f"    - uses: actions/cache/restore@{BASE} # v6.1.0\n    with:\n"
        new = old.replace(BASE, HEAD).replace("6.1.0", "6.2.0")
        tags = {"actions/cache/commits/v6.1.0": {"sha": BASE}, "actions/cache/commits/v6.2.0": {"sha": HEAD}}
        with patch.object(bot, "api", side_effect=tags.__getitem__) as api:
            changes = [(WORKFLOW, old, new),
                       (WORKFLOW, old.replace("restore", "save"), new.replace("restore", "save"))]
            self.assertTrue(bot.eligible("github_actions", changes))
            self.assertEqual(api.call_count, 2)
            for bad in (new.replace("restore", "save"), new.replace("actions/", "someone/"),
                        new.replace("6.2.0", "7.0.0"), new.replace("6.2.0", "6.1.0"),
                        new.replace(HEAD, "v6"), new.replace("with:", "run: true")):
                self.assertFalse(bot.eligible("github_actions", [(WORKFLOW, old, bad)]))
            tags["actions/cache/commits/v6.2.0"] = {"sha": BASE}
            self.assertFalse(bot.eligible("github_actions", changes))

    def test_only_signed_dependabot_head_on_green_current_main(self):
        repo = {"full_name": bot.REPO}
        pr = dict(state="open", draft=False, auto_merge=None, user=dict(id=bot.BOT, login="dependabot[bot]"),
                  base=dict(repo=repo, ref="main", sha=BASE),
                  head=dict(repo=repo, ref="dependabot/docker/containers/audit/zizmor", sha=HEAD))
        commit = dict(author=dict(id=bot.BOT), committer=dict(login="web-flow"),
                      commit=dict(verification=dict(verified=True)), parents=[dict(sha=BASE)])
        check = dict(name="PR checks", app=dict(id=15368), head_sha=HEAD, conclusion="success")
        file = dict(path=DOCKER, type="blob", mode="100644")
        responses = {
            f"{bot.REPO}/commits/{HEAD}": commit,
            f"{bot.REPO}/commits/{HEAD}/check-runs?check_name=PR%20checks": dict(total_count=1, check_runs=[check]),
            f"{bot.REPO}/git/trees/{BASE}?recursive=1": dict(truncated=False, tree=[file | dict(sha="old")]),
            f"{bot.REPO}/git/trees/{HEAD}?recursive=1": dict(truncated=False, tree=[file | dict(sha="new")]),
            f"{bot.REPO}/git/blobs/old": dict(content=base64.b64encode(image("1.2.3").encode())),
            f"{bot.REPO}/git/blobs/new": dict(content=base64.b64encode(image("1.2.4", "b").encode())),
        }
        with patch.object(bot, "api", side_effect=responses.__getitem__):
            self.assertEqual(bot.candidate(pr, BASE), "docker")
            for obj, change in (
                (pr, dict(draft=True)), (pr["user"], dict(id=123)), (pr["head"], dict(repo=dict(full_name="fork"))),
                (pr["base"], dict(sha=HEAD)), (pr["head"], dict(ref="feature")),
                (commit, dict(author=None)), (commit, dict(committer=dict(login="someone"))),
                (commit, dict(parents=[dict(sha=BASE), dict(sha=HEAD)])),
                (commit["commit"]["verification"], dict(verified=False)),
                (check, dict(app=dict(id=42))), (check, dict(head_sha=BASE)), (check, dict(conclusion="skipped")),
                (check, dict(conclusion="failure")), (check, dict(conclusion=None)),
            ):
                with self.subTest(change=change), patch.dict(obj, change):
                    self.assertIsNone(bot.candidate(pr, BASE))
            listing = responses[f"{bot.REPO}/git/trees/{HEAD}?recursive=1"]
            changed = listing["tree"][0]
            for files in ([], [changed | dict(mode="100755")], [changed, changed | dict(path="other")]):
                with patch.dict(listing, tree=files):
                    self.assertIsNone(bot.candidate(pr, BASE))
            with patch.dict(listing, truncated=True), self.assertRaises(ValueError):
                bot.candidate(pr, BASE)
