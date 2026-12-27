#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
export LC_ALL=C
unset TAR_OPTIONS XZ_DEFAULTS XZ_OPT
die() { echo "$*" >&2; exit 1; }

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
lock=$(realpath -e -- "${3:-$root/packages/audio}/src/sources.lock")
commit=$(sed -n 's/^# driver_commit=//p' "$lock")
version=$(sed -n 's/^# linux_version=//p' "$lock")
linux_sha=$(sed -n 's/^# linux_sha256=//p' "$lock")
driver_sha=$(awk '$2 == "driver.tar.gz" {print $1}' "$lock")
headers_sha=$(awk '$2 == "linux-hda.tar.xz" {print $1}' "$lock")
[[ $commit =~ ^[0-9a-f]{40}$ && $version =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || die 'Invalid audio source pin.'
for hash in "$linux_sha" "$driver_sha" "$headers_sha"; do
    [[ $hash =~ ^[0-9a-f]{64}$ ]] || die 'Invalid audio source digest.'
done
printf '# driver_commit=%s\n# linux_version=%s\n# linux_sha256=%s\n%s  driver.tar.gz\n%s  linux-hda.tar.xz\n' \
    "$commit" "$version" "$linux_sha" "$driver_sha" "$headers_sha" | cmp - "$lock" ||
    die 'Invalid audio source lock.'

verify() {
    [[ -f $1 && ! -L $1 && $(sha256sum < "$1") == "$2  -" ]] || die "Audio source checksum mismatch: $1"
}

headers=(sound/hda/codecs/generic.h sound/hda/common/{hda_auto_parser,hda_jack,hda_local}.h)
case ${1:-} in
    check) sha256sum < "$lock" | cut -d ' ' -f1; exit 0 ;;
    headers)
        verify "$2" "$headers_sha"
        printf '%s\n' "${headers[@]}"
        exit 0 ;;
    verify)
        verify "$2/driver.tar.gz" "$driver_sha"
        verify "$2/linux-hda.tar.xz" "$headers_sha"
        exit 0 ;;
    prepare|driver) out=${2:?Specify the output directory} ;;
    *) die "Usage: $0 check | verify DIR | headers ARCHIVE | prepare DIR | driver DIR [PACKAGE]" ;;
esac

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
fetch() {
    curl --fail --location --retry 3 --silent --show-error --proto '=https' --proto-redir '=https' \
        --output "$work/$1" "$2"
    verify "$work/$1" "$3"
}

fetch driver.tar.gz "https://codeload.github.com/leifliddy/macbook12-audio-driver/tar.gz/$commit" "$driver_sha"
if [[ $1 == prepare ]]; then
    fetch linux.tar.xz "https://cdn.kernel.org/pub/linux/kernel/v${version%%.*}.x/linux-$version.tar.xz" "$linux_sha"
    files=(LICENSES/preferred/GPL-2.0 "${headers[@]}")
    tar -xJf "$work/linux.tar.xz" -C "$work" --no-same-owner --strip-components=1 "${files[@]/#/linux-$version/}"
    tar -C "$work" --format=gnu --mtime=@0 --owner=0 --group=0 --numeric-owner \
        --mode=0644 -cf - "${files[@]}" | xz -T1 -6 > "$work/linux-hda.tar.xz"
    verify "$work/linux-hda.tar.xz" "$headers_sha"
    install -Dm0644 "$work/linux-hda.tar.xz" "$out/linux-hda.tar.xz"
fi
install -Dm0644 "$work/driver.tar.gz" "$out/driver.tar.gz"
