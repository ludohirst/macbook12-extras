#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
patch=$(realpath -- "${1:?Specify an output patch}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
updater=$PWD/scripts/upstream/audio.sh
mkdir "$work/packages"
cp -R packages/audio "$work/packages/"
git -C "$work" init -q
cd "$work/packages/audio/src"

old=bd8bf06258669f027fa0c0a0f3a8e830d881aa59
sha6=a54caa0bd4b0a6b579e4f79f569e98f44477e0206c23e3fb696a1ce8c8429cc1
sha7=a3d56bf0f20bc5d254c254eeb2d8851bc3df1033c3f03fa1be00f804525df482
spec=../macbook12-audio-kmod.spec
sed -i -E 's/^(Release:[[:blank:]]+)[0-9]+(%\{\?dist\})$/\16\2/' "$spec"
sed -i -e "s/^# driver_commit=.*/# driver_commit=$old/" \
    -e "s/^.*  driver\.tar\.gz$/$sha6  driver.tar.gz/" sources.lock
git add -- "$spec" .

bash "$updater" ..
driver_commit=$(sed -n 's/^# driver_commit=//p' sources.lock)
[[ $driver_commit =~ ^[0-9a-f]{40}$ && $driver_commit != "$old" ]]
grep -Eq '^Release:[[:blank:]]+7%\{\?dist\}$' "$spec"
if [[ $driver_commit == e204ce5649c9a48b2e73109a0d102139b75b66bb ]]; then
    grep -Fxq "$sha7  driver.tar.gz" sources.lock
fi
[[ ! -e driver.tar.gz && ! -e linux-hda.tar.xz ]]
git diff --check
git diff --no-relative > "$patch"
test -s "$patch"
