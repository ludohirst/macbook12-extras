#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
export LC_ALL=C
source "$(dirname -- "${BASH_SOURCE[0]}")/target.sh"
mode=${1:---stable}
if (( $# > 1 )) || [[ $mode != --stable && $mode != --testing ]]; then
    echo "Usage: $0 [--stable|--testing]" >&2
    exit 2
fi

query() {
    dnf -q --refresh --releasever=45 --repo=fedora --repo=updates \
        repoquery "$@" --available --arch=x86_64 \
        --queryformat '%{version}-%{release}.%{arch}\n' kernel-devel
}

validate() {
    local kernel
    for kernel in "$@"; do
        if ! valid_kernel "$kernel"; then
            printf 'Invalid Fedora 45 kernel-devel result: %s\n' "$kernel" >&2
            exit 1
        fi
    done
}

# A process substitution would hide query failures from mapfile.
available=$(query --latest-limit=2)
mapfile -t stable < <(printf '%s\n' "$available" | sort -Vu)
validate "${stable[@]}"
if (( ${#stable[@]} != 2 )); then
    echo 'Expected two distinct stable kernels; refusing a one-kernel check.' >&2
    exit 1
fi

if [[ $mode == --testing ]]; then
    testing=$(query --repo=updates-testing --latest-limit=1)
    validate "$testing"
    if [[ $testing != "${stable[1]}" ]]; then
        printf '%s\n' "${stable[1]}" "$testing"
        exit 0
    fi
    echo 'No newer updates-testing kernel; checking both stable kernels.' >&2
fi
printf '%s\n' "${stable[@]}"
