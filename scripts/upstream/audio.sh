#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
unset TAR_OPTIONS

sources=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/audio-sources.sh
cd -- "${1:-packages/audio}/src"
upstream=https://github.com/leifliddy/macbook12-audio-driver
archive_base=https://codeload.github.com/leifliddy/macbook12-audio-driver/tar.gz
spec=../macbook12-audio-kmod.spec

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
"$sources" driver "$work" ..
current=$(sed -n 's/^# driver_commit=//p' sources.lock)
files=(cs420x.c patch_cirrus_a1534_setup.h patch_cirrus_a1534_pcm.h Makefile_cs420x)

# Git and the archive come from separate downloads.
verify_archive() {
    local revision=$1 archive=$2 file entry
    tar -tzf "$archive" > "$work/files"
    for file in "${files[@]}"; do
        entry="macbook12-audio-driver-$revision/patch_cirrus/$file"
        git -C "$work/upstream" cat-file blob "$revision:patch_cirrus/$file" > "$work/expected"
        if [[ $(grep -Fxc "$entry" "$work/files") != 1 ]] ||
            ! tar -xOzf "$archive" -- "$entry" | cmp -s - "$work/expected"; then
            echo "::error::Audio archive does not match Git for $file at $revision." >&2
            exit 1
        fi
    done
}

git init -q --bare "$work/upstream"
git -C "$work/upstream" fetch --no-tags "$upstream" refs/heads/master
latest=$(git -C "$work/upstream" rev-parse FETCH_HEAD)
[[ $latest =~ ^[0-9a-f]{40}$ ]]
if ! git -C "$work/upstream" merge-base --is-ancestor "$current" "$latest"; then
    echo "::error::Upstream master no longer descends from the pinned commit. Review upstream history before changing the pin."
    exit 1
fi
verify_archive "$current" "$work/driver.tar.gz"
changes=$(git -C "$work/upstream" diff --name-only "$current" "$latest" -- "${files[@]/#/patch_cirrus/}")
if [[ -z $changes ]]; then
    echo "The packaged audio files at $current match upstream master at $latest."
    exit 0
fi
printf 'Upstream audio changes from %s to %s\n%s\n' "$current" "$latest" "$changes"

curl --fail --location --retry 3 --silent --show-error \
    --proto '=https' --proto-redir '=https' --output "$work/candidate.tar.gz" "$archive_base/$latest"
verify_archive "$latest" "$work/candidate.tar.gz"

release=$(sed -nE 's/^Release:[[:blank:]]+([0-9]+)%\{\?dist\}$/\1/p' "$spec")
[[ $release =~ ^[1-9][0-9]*$ ]]
digest=$(sha256sum < "$work/candidate.tar.gz")
sed -i -e "s/^# driver_commit=.*/# driver_commit=$latest/" \
    -e "s/^.*  driver\.tar\.gz$/${digest%% *}  driver.tar.gz/" sources.lock
sed -i -E "s/^(Release:[[:blank:]]+)$release(%\{\?dist\})$/\1$((release + 1))\2/" "$spec"
