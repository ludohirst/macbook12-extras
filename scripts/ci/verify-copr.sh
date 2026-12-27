#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
export LC_ALL=C
shopt -s nullglob
project=${1:?Supply the COPR project}
chroot=${2:?Supply the target chroot}
sources=${3:?Supply the verified SRPM directory}
repo="copr:copr.fedorainfracloud.org:${project/\//:}"

names=()
nevras=()
for driver in macbook12-audio macbook12-wifi; do
    files=("$sources/$driver-kmod-"*.src.rpm)
    [[ ${#files[@]} == 1 ]] || { echo "Expected one $driver source RPM" >&2; exit 1; }
    header=$(rpm -qp --qf '%{NAME} %{SOURCEPACKAGE} %{EPOCHNUM}:%{VERSION}-%{RELEASE}' "${files[0]}")
    read -r name source evr <<< "$header"
    [[ $name == "$driver-kmod" && $source == 1 && -n $evr ]]
    names+=("akmod-$driver" "$driver")
    nevras+=("akmod-$driver-$evr.x86_64" "$driver-$evr.x86_64")
done
expected=$(printf '%s\n' "${nevras[@]}" | sort)

dnf -y install dnf5-plugins
dnf -y copr enable "$project" "$chroot"
allow=$(IFS=,; echo "${names[*]}")
options=("--setopt=$repo.pkg_gpgcheck=1" "--setopt=$repo.includepkgs=$allow")
# COPR may finish a build before repository metadata reaches its mirrors.
for attempt in {1..10}; do
    if available=$(timeout 30 dnf -q --refresh "${options[@]}" --repo="$repo" repoquery \
            --available --arch=x86_64 --latest-limit=1 --qf '%{full_nevra}\n' "${names[@]}" | sort) &&
            [[ $available == "$expected" ]]; then
        break
    fi
    if (( attempt == 10 )); then
        printf 'Expected from COPR:\n%s\nFound:\n%s\n' "$expected" "$available" >&2
        exit 1
    fi
    echo "Waiting for COPR metadata (attempt $attempt)"
    sleep 15
done

dnf -y "${options[@]}" install --from-repo="$repo" "${nevras[@]}"
installed=$(rpm -q --qf '%{NAME}-%{EPOCHNUM}:%{VERSION}-%{RELEASE}.%{ARCH}\n' "${names[@]}" | sort)
[[ $installed == "$expected" ]] || { echo "Unexpected installed RPMs: $installed" >&2; exit 1; }
printf 'Installed signed RPMs from %s:\n%s\n' "$project" "$installed"
