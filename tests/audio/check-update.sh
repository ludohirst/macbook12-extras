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
config=contrib/wireplumber/wireplumber.conf.d/51-macbook-cs4208-softvol.conf
mkdir -p tree/patch_cirrus "tree/${config%/*}" tree/contrib/wireplumber/main.lua.d
echo softvol > "tree/$config"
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

# Use real Git trees for file selection and archive verification.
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
echo legacy > tree/contrib/wireplumber/main.lua.d/51-macbook-cs4208-softvol.lua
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

check_update() {
    cp src/sources.lock original.lock
    cp "$spec" original.spec
    candidate=$(snapshot)
    archive "$candidate" > good.tar.gz
    tar -xzf good.tar.gz
    echo mismatch >> "macbook12-audio-driver-$candidate/$1"
    tar -czf "$candidate.tar.gz" "macbook12-audio-driver-$candidate"
    if bash "$updater" . > log 2>&1; then exit 1; fi
    grep -Fq 'does not match Git' log
    cmp original.lock src/sources.lock
    cmp original.spec "$spec"

    mv good.tar.gz "$candidate.tar.gz"
    bash "$updater" . > log
    digest=$(sha256sum < "$candidate.tar.gz")
    grep -Fxq "# driver_commit=$candidate" src/sources.lock
    grep -Fxq "${digest%% *}  driver.tar.gz" src/sources.lock
    cmp <(grep -v driver original.lock) <(grep -v driver src/sources.lock)
    release=$((release + 1))
    grep -Eq "^Release:[[:blank:]]+$release%\{\?dist\}$" "$spec"
    [[ ! -e src/driver.tar.gz && ! -e src/linux-hda.tar.xz ]]
}

echo change >> tree/patch_cirrus/cs420x.c
candidate=$(snapshot)
archive "$candidate" | tar -xzf -
echo extra > "macbook12-audio-driver-$candidate/${config%/*}/unexpected.conf"
tar -czf "$candidate.tar.gz" "macbook12-audio-driver-$candidate"
if bash "$updater" . > log 2>&1; then exit 1; fi
grep -Fq 'unexpected.conf' log
rm "macbook12-audio-driver-$candidate/${config%/*}/unexpected.conf"
check_update patch_cirrus/Makefile_cs420x
echo headset > tree/patch_cirrus/patch_cirrus_a1534_headset.h
check_update patch_cirrus/patch_cirrus_a1534_headset.h
echo change >> "tree/$config"
check_update "$config"
extra=${config%/*}/52-extra.conf
echo extra > "tree/$extra"
check_update "$extra"
rm "tree/$extra"
check_update "$config"
echo 'Audio upstream file selection and archive integrity checks passed.'
