#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
export LC_ALL=C
source "$(dirname -- "${BASH_SOURCE[0]}")/target.sh"
shopt -s nullglob dotglob

die() { printf 'Kernel cache: %s\n' "$*" >&2; exit 1; }

if (( $# != 3 )) || [[ $1 != fetch && $1 != verify ]]; then
    echo "Usage: $0 {fetch|verify} TARGETS_FILE RPM_DIR" >&2
    exit 2
fi
mode=$1
targets=$2
cache=${3%/}
packages=(kernel-core kernel-modules-core kernel-modules kernel-devel kernel-devel-matched)

[[ -f $targets && ! -L $targets ]] || die "Missing or unsafe targets file: $targets"
mapfile -t kernels < "$targets"
(( ${#kernels[@]} == 2 )) && [[ ${kernels[0]} != "${kernels[1]}" ]] ||
    die "Expected two distinct kernels"
for kernel in "${kernels[@]}"; do
    valid_kernel "$kernel" ||
        die "Invalid Fedora 45 x86_64 kernel: $kernel"
done

[[ -n $cache && ! -L $cache ]] || die "Unsafe cache directory: $cache"
if [[ $mode == fetch ]]; then
    mkdir -p -- "$cache"
fi
[[ -d $cache ]] || die "Missing cache directory: $cache"

# Trust only the Fedora 45 key supplied by the image, never a cached keyring.
keyring=$(mktemp -d)
partial=
trap 'rm -rf -- "$keyring"; if [[ -n $partial ]]; then rm -f -- "$partial"; fi' EXIT
rpmkeys --dbpath "$keyring" --import /usr/share/distribution-gpg-keys/fedora/RPM-GPG-KEY-fedora-45-primary

verify_rpm() {
    local path=$1 expected=$2 actual
    [[ -f $path && -s $path && ! -L $path ]] || die "Missing or unsafe RPM: $expected"
    rpmkeys --dbpath "$keyring" --define '_pkgverify_level all' --checksig "$path" ||
        die "Signature verification failed: $expected"
    actual=$(rpm -qp --qf '%{EPOCHNUM} %{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}' "$path")
    [[ $actual == "0 $expected" ]] || die "Expected 0 $expected, got $actual"
}

for kernel in "${kernels[@]}"; do
    version=${kernel%%-*}
    release=${kernel#*-}
    koji="https://kojipkgs.fedoraproject.org/packages/kernel/$version/${release%.x86_64}/data/signed/f577861e/x86_64"
    for package in "${packages[@]}"; do
        name="$package-$kernel"
        path="$cache/$name.rpm"
        if [[ $mode == fetch && ! -e $path && ! -L $path ]]; then
            partial=$(mktemp -- "$cache/.download.XXXXXXXX")
            curl --fail --location --retry 3 --silent --show-error \
                --proto '=https' --proto-redir '=https' "$koji/$name.rpm" -o "$partial"
            verify_rpm "$partial" "$name"
            chmod 0644 "$partial"
            mv -T -- "$partial" "$path"
            partial=
        else
            verify_rpm "$path" "$name"
        fi
    done
done

entries=("$cache"/*)
(( ${#entries[@]} == ${#kernels[@]} * ${#packages[@]} )) || die "Unexpected files in $cache"
printf 'Verified %s signed kernel RPMs for %s\n' "${#entries[@]}" "${kernels[*]}"
