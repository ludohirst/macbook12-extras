#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
export LC_ALL=C
shopt -s failglob
[[ $EUID == 0 && $(rpm -E '%fedora') == 45 && -s /integration.plan && -d /artifacts ]]
[[ $(awk 'NR > 2 { print $1 }' /proc/net/dev) == lo: ]]

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/repo"
mapfile -t plan < /integration.plan
# Keep kernel-specific test builds out of the install repo.
diff -u <(awk '{print $1}' /integration.plan | sort) <(cd /artifacts && printf '%s\n' */ | tr -d / | sort)
for row in "${plan[@]}"; do
    read -r id kind arch names <<< "$row"
    read -ra outputs <<< "$names"
    files=(/artifacts/"$id"/mock-rpms/*.rpm)
    rpm -qp --qf '%{NAME}.%{ARCH}\n' "${files[@]}" | sort > "$work/actual"
    printf "%s.$arch\n" "${outputs[@]}" | sort > "$work/expected"
    diff -u "$work/expected" "$work/actual"
    cp -- "${files[@]}" "$work/repo/"
done
createrepo_c --quiet "$work/repo"
offline=(dnf -y --nogpgcheck --setopt=install_weak_deps=False --repofrompath="fixes,file://$work/repo" --repo=fixes)
rpm -qa --qf '%{NAME}\n' > "$work/base"

verify() {
    { cat "$work/base"; for name; do echo "$name"; done; } | sort > "$work/expected"
    rpm -qa --qf '%{NAME}\n' | sort > "$work/actual"
    diff -u "$work/expected" "$work/actual"
    if (( $# )); then rpm -V "$@"; fi
}

erase() {
    local files mode path
    files=$(rpm -q --qf '[%{FILEMODES:perms} %{FILENAMES}\n]' "$@")
    rpm -e "$@"
    # Shared directories can outlive the package.
    while read -r mode path; do
        if [[ $mode != d* && ( -e $path || -L $path ) ]]; then
            echo "Unexpected file after removal: $path" >&2
            exit 1
        fi
    done <<< "$files"
}

standalone() {
    "${offline[@]}" install "$1"
    verify "$@"
    erase "$@"
    verify
    echo "Verified standalone DNF install of $1 and rollback (expected $*)."
}

regular=()
drivers=()
for row in "${plan[@]}"; do
    read -r id kind arch names <<< "$row"
    read -ra outputs <<< "$names"
    if [[ $kind == akmod ]]; then
        # DNF should pull in the common package automatically.
        standalone "${outputs[0]}" "${outputs[1]}"
        drivers+=("${outputs[@]}")
    else
        for name in "${outputs[@]}"; do standalone "$name"; done
        regular+=("${outputs[@]}")
    fi
done

remaining=("${regular[@]}" "${drivers[@]}")
"${offline[@]}" install "${remaining[@]}"
verify "${remaining[@]}"
echo "Installed and verified all ${#remaining[@]} RPMs from ${#plan[@]} packages together."
for name in "${regular[@]}"; do
    erase "$name"
    remaining=("${remaining[@]:1}")
    verify "${remaining[@]}"
    echo "Removing $name preserved all remaining packages."
done
if (( ${#drivers[@]} )); then erase "${drivers[@]}"; fi
verify
echo 'Driver and tweak package rollback passed.'
