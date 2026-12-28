#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
die() { echo "::error::$*" >&2; exit 1; }

driver=$1
case $driver in
    audio) label=audio ;;
    wifi) label=Wi-Fi ;;
    *) die 'Unknown driver.' ;;
esac
branch=automation/upstream-$driver
ref=refs/heads/$branch
repo=$GITHUB_REPOSITORY
bot="$APP_SLUG[bot]"
email="$BOT_ID+$bot@users.noreply.github.com"
spec=packages/$driver/macbook12-$driver-kmod.spec
lock=packages/$driver/src/sources.lock

refs=$(git ls-remote --refs origin refs/heads/main "$ref")
main=$(awk '$2 == "refs/heads/main" {print $1}' <<< "$refs")
head=$(awk -v ref="$ref" '$2 == ref {print $1}' <<< "$refs")
[[ $main == "$GITHUB_SHA" && $(git rev-parse HEAD) == "$main" ]] ||
    die 'Main changed during the preview. Rerun on the new revision.'

prs=$(gh api "repos/$repo/pulls?state=all&base=main&head=${repo%/*}:$branch&per_page=1")
open=$(jq -r '.[0] | select(.state == "open") | .number' <<< "$prs")
if [[ ${GITHUB_EVENT_NAME:-} == push && -z $open ]]; then
    echo 'The PR has already closed.'
    exit 0
fi
if [[ -n $open ]]; then
    jq -e --arg bot "$bot" --arg repo "$repo" --arg head "$head" \
        '.[0] | .user.login == $bot and .head.repo.full_name == $repo and .head.sha == $head' \
        <<< "$prs" >/dev/null || die "PR #$open does not match the App branch."
    if jq -e '.[0].draft or .[0].auto_merge == null' <<< "$prs" >/dev/null; then
        echo "Leaving draft or manually managed PR #$open for review."
        exit 0
    fi
fi

if [[ -n $head ]]; then
    git fetch --no-tags origin "$ref"
    [[ $(git rev-parse FETCH_HEAD) == "$head" ]] || die "$branch changed during the update."
    # Only replace a single App commit based on main. Never check out the PR branch.
    [[ $(git show -s --format='%ae %ce' "$head") == "$email $email" ]] &&
        [[ $(git show -s --format=%P "$head") =~ ^[0-9a-f]{40}$ ]] &&
        [[ $(git diff --name-only "$head^" "$head") == "$spec"$'\n'"$lock" ]] &&
        git merge-base --is-ancestor "$head^" HEAD || die "Review manual changes on $branch."
    if [[ -z $open ]] && jq -e --arg head "$head" \
        '.[0] | .head.sha == $head and .merged_at == null' <<< "$prs" >/dev/null; then
        die "The PR for $branch was closed without merging. Review it before proposing again."
    fi
fi

pin=$(sed -n '1s/.*=//p' "$lock")
preview="https://github.com/$repo/actions/runs/$GITHUB_RUN_ID"
if [[ $driver == audio ]]; then
    old=$(git show "HEAD:$lock" | sed -n '1s/.*=//p')
    preview="https://github.com/leifliddy/macbook12-audio-driver/compare/$old...$pin
$preview"
fi
if [[ -z $head || $(git rev-parse "$head^") != "$main" ]] || ! git diff --quiet "$head" -- "$lock" "$spec"; then
    git -c user.name="$bot" -c user.email="$email" commit --only \
        -m "update $driver driver to $pin" -m "$preview" -- "$lock" "$spec"
    git push --force-with-lease="$ref:$head" origin "HEAD:$ref"
    head=$(git rev-parse HEAD)
fi

if [[ -n $open ]]; then
    echo "Using existing PR #$open."
else
    open=$(gh api "repos/$repo/pulls" -f base=main -f head="$branch" -f title="Update the $label driver" \
        -f body="Refresh the $label source pin, checksums and RPM release.

See the latest commit for the source comparison. Eligible App updates squash merge after PR checks pass." \
        --jq .number)
    echo "Opened https://github.com/$repo/pull/$open"
fi
bash scripts/upstream/auto-merge.sh "$driver" "$open" "$head"
