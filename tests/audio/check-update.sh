#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
updater=$PWD/scripts/upstream/audio.sh
fixture=$(mktemp -d)
trap 'rm -rf -- "$fixture"' EXIT
cp -R packages/audio/{src,*.spec} "$fixture/"
cd "$fixture"
git init -q tree
mkdir tree/patch_cirrus
for file in cs420x.c patch_cirrus_a1534_setup.h patch_cirrus_a1534_pcm.h Makefile_cs420x; do
    echo "$file" > "tree/patch_cirrus/$file"
done
snapshot() {
    command git -C tree add .
    command git -C tree write-tree
}
archive() {
    command git -C tree archive --format=tar.gz --prefix="macbook12-audio-driver-$1/" "$1"
}
old=$(snapshot)
archive "$old" > "$old.tar.gz"
digest=$(sha256sum < "$old.tar.gz")
sed -i -e "s/^# driver_commit=.*/# driver_commit=$old/" \
    -e "s/^.*  driver\.tar\.gz$/${digest%% *}  driver.tar.gz/" src/sources.lock
cp src/sources.lock original.lock
spec=macbook12-audio-kmod.spec
cp "$spec" original.spec
release=$(awk '/^Release:/ {print $2 + 0}' "$spec")

# Use real Git trees for diff and cat-file.
git() {
    [[ $1 == -C ]] || return 0
    shift 2
    case $1 in
        fetch|merge-base) return 0 ;;
        rev-parse) echo "$candidate" ;;
        *) command git -C "$fixture/tree" "$@" ;;
    esac
}
curl() {
    local url=${!#}
    cp "$fixture/${url##*/}.tar.gz" "${@: -2:1}"
}
export -f git curl
export fixture candidate
echo docs > tree/notes.txt
candidate=$(snapshot)
mv "$old.tar.gz" baseline
echo corrupt > "$old.tar.gz"
if bash "$updater" . > log 2>&1; then exit 1; fi
grep -Fq 'checksum mismatch' log
mv baseline "$old.tar.gz"
bash "$updater" . > log
grep -Fq 'match upstream' log
cmp original.lock src/sources.lock
cmp original.spec "$spec"
echo change >> tree/patch_cirrus/cs420x.c
candidate=$(snapshot)
archive "$candidate" > good.tar.gz
tar -xzf good.tar.gz
echo mismatch >> "macbook12-audio-driver-$candidate/patch_cirrus/Makefile_cs420x"
tar -czf "$candidate.tar.gz" "macbook12-audio-driver-$candidate"
if bash "$updater" . > log 2>&1; then exit 1; fi
grep -Fq 'does not match Git for Makefile_cs420x' log
cmp original.lock src/sources.lock
cmp original.spec "$spec"
mv good.tar.gz "$candidate.tar.gz"
bash "$updater" . > log
digest=$(sha256sum < "$candidate.tar.gz")
grep -Fxq "# driver_commit=$candidate" src/sources.lock
grep -Fxq "${digest%% *}  driver.tar.gz" src/sources.lock
cmp <(grep -v driver original.lock) <(grep -v driver src/sources.lock)
grep -Eq "^Release:[[:blank:]]+$((release+1))%\{\?dist\}$" "$spec"
[[ ! -e src/driver.tar.gz && ! -e src/linux-hda.tar.xz ]]
echo 'Audio upstream file selection and archive integrity checks passed.'
