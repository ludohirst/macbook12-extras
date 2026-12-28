#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail

repo=$GITHUB_REPOSITORY
[[ $repo == ludohirst/macbook12-extras ]]
allowed=$(gh api graphql -f query='query($owner:String!, $name:String!) {
  repository(owner:$owner, name:$name) { autoMergeAllowed squashMergeAllowed }
}' -f owner="${repo%/*}" -f name="${repo#*/}" \
    --jq '.data.repository | .autoMergeAllowed and .squashMergeAllowed')

if [[ $allowed != true ]]; then
    echo 'Automatic merging is off. Enable auto-merge and squash merging in the repository settings.'
    exit 0
fi

# The branch endpoint returns only enforced rules. 15368 is GitHub Actions.
rules=$(gh api "repos/$repo/rules/branches/main")
if ! jq -e '
    any(.[]; .type == "pull_request") and
    any(.[]; .type == "required_status_checks" and .parameters.strict_required_status_checks_policy
        and any(.parameters.required_status_checks[]; .context == "PR checks" and .integration_id == 15368))
' <<< "$rules" >/dev/null; then
    echo 'Squash auto-merge is available but paused. Waiting for the strict PR checks rule on main.'
    exit 0
fi
echo 'Squash auto-merge is enabled and main requires up-to-date PR checks from GitHub Actions.'
if [[ $1 == verify ]]; then exit 0; fi

driver=$1
number=$2
sha=$3
[[ $driver == audio || $driver == wifi || $driver == dependabot ]]
[[ $number =~ ^[1-9][0-9]*$ && $sha =~ ^[0-9a-f]{40}$ ]]
pr=$(gh api "repos/$repo/pulls/$number")
if [[ $driver == dependabot ]]; then
    # Only merge an already-green SHA. A later push must be classified again.
    [[ $GITHUB_EVENT_NAME == schedule && $GITHUB_REF == refs/heads/main ]]
    if ! jq -e --arg repo "$repo" --arg sha "$sha" --arg main "$GITHUB_SHA" '
        .state == "open" and .draft == false and .auto_merge == null and .commits == 1 and
        .user.login == "dependabot[bot]" and .base.repo.full_name == $repo and
        .base.ref == "main" and .base.sha == $main and .head.repo.full_name == $repo and
        .head.sha == $sha and (.head.ref | startswith("dependabot/")) and .mergeable_state == "clean"
    ' <<< "$pr" >/dev/null; then
        echo "PR #$number changed or isn't ready to merge."
        exit 0
    fi
    if ! result=$(gh api --method PUT "repos/$repo/pulls/$number/merge" -f sha="$sha" -f merge_method=squash); then
        if jq -e '.head.ref | startswith("dependabot/github_actions/")' <<< "$pr" >/dev/null &&
            jq -e '.message | test("without .?workflows?.? permission"; "i")' <<< "$result" >/dev/null; then
            echo "::warning::GitHub requires workflow write access for PR #$number. Left open for manual review."
            exit 0
        fi
        exit 1
    fi
    jq -e '.merged == true' <<< "$result" >/dev/null
    echo "Merged verified Dependabot PR #$number at $sha."
    exit 0
fi

jq -e --arg repo "$repo" --arg branch "automation/upstream-$driver" --arg sha "$sha" \
    --arg main "$GITHUB_SHA" --argjson bot "$BOT_ID" '
    .state == "open" and .draft == false and .user.id == $bot and
    .base.repo.full_name == $repo and .base.ref == "main" and .base.sha == $main and
    .head.repo.full_name == $repo and .head.ref == $branch and .head.sha == $sha and
    .commits == 1 and .changed_files == 2
' <<< "$pr" >/dev/null || { echo "::error::PR #$number no longer matches the proposed update."; exit 1; }
if jq -e '.auto_merge != null' <<< "$pr" >/dev/null; then
    echo "Auto-merge already enabled for PR #$number."
    exit 0
fi

# Request auto-merge for this exact commit. Never fall back to an immediate merge.
id=$(jq -er '.node_id' <<< "$pr")
gh api graphql -f query='mutation($id:ID!, $sha:GitObjectID!) {
  enablePullRequestAutoMerge(input:{pullRequestId:$id, expectedHeadOid:$sha, mergeMethod:SQUASH}) {
    pullRequest { autoMergeRequest { mergeMethod } }
  }
}' -f id="$id" -f sha="$sha" |
    jq -e '.data.enablePullRequestAutoMerge.pullRequest.autoMergeRequest.mergeMethod == "SQUASH"' >/dev/null
echo "Enabled squash auto-merge for PR #$number at $sha."
