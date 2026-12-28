# SPDX-License-Identifier: GPL-2.0-or-later
from itertools import dropwhile
import operator
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml


# Run the workflow's Bash with a persistent, offline COPR in place of Docker.
STUBS = r"""
gh() { echo "$GITHUB_SHA"; }
python3() { echo receipt; }
function scripts/ci/run-copr.sh {
    echo "$*" >> calls
    case "$*" in
        plan) if [[ -e staged ]]; then echo upload=; else echo upload=tweaks; fi ;;
        auth) read -r config && [[ $config == offline ]] ;;
        'submit tweaks') > staged ;;
        inspect)
            [[ -e staged ]]
            printf 'baseline=old\nsnapshot=new\npromote=true\nupgrade=true\n' ;;
        'verify candidate'|'verify upgrade') [[ $2 != "$FAIL" ]] || return 42 ;;
        'promote old new') > published ;;
        'confirm new'|'verify public') [[ -e published ]] ;;
        *) return 2 ;;
    esac
}
"""


class CoprRecovery(unittest.TestCase):
    def attempt(self, root, fail=""):
        workflow = yaml.load(Path(".github/workflows/fedora45.yml").read_bytes(), Loader=yaml.BaseLoader)
        values = {"github.token": "offline", "secrets.COPR_PUBLISH_CONFIG": "offline"}
        steps = workflow["jobs"]["publish"]["steps"]
        for step in dropwhile(lambda item: item.get("id") != "compare", steps):
            self.assertNotIn("continue-on-error", step)
            if "if" in step:
                key, op, expected = step["if"].split()
                compare = {"==": operator.eq, "!=": operator.ne}[op]
                if not compare(values[key], expected.strip("'")):
                    continue
            env = {name: values[expr.strip(" ${}")] for name, expr in step.get("env", {}).items()}
            output = root / "outputs"
            output.write_text("")
            result = subprocess.run(
                ["/bin/bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", STUBS + step["run"]],
                cwd=root, stdin=subprocess.DEVNULL, timeout=5,
                env=dict(env, PATH="", GITHUB_SHA="head", GITHUB_OUTPUT=str(output),
                         GITHUB_STEP_SUMMARY="summary", PROJECT="owner/project", FAIL=fail),
            )
            if result.returncode:
                return result.returncode
            for line in output.read_text().splitlines():
                name, value = line.split("=", 1)
                values[f"steps.{step['id']}.outputs.{name}"] = value
            if step.get("id") == "signed":
                return 0
        self.fail("Missing signed COPR verification")

    def test_failed_verification_leaves_staged_build_for_next_run(self):
        for failure in ("candidate", "upgrade"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self.assertEqual(self.attempt(root, failure), 42)
                self.assertFalse((root / "published").exists())
                calls = root / "calls"
                self.assertEqual(calls.read_text().splitlines(), [
                    "plan", "submit tweaks", "inspect", "verify candidate",
                ] + (["verify upgrade"] if failure == "upgrade" else []))
                calls.write_text("")
                self.assertEqual(self.attempt(root), 0)
                self.assertEqual(calls.read_text().splitlines(), [
                    "plan", "auth", "inspect", "verify candidate", "verify upgrade",
                    "promote old new", "confirm new", "verify public",
                ])
