#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
export LC_ALL=C
project=${1:?Supply the COPR project}
chroot=${2:?Supply the target chroot}
sources=${3:?Supply the verified SRPM directory}
mode=${4-public}
case $mode in
    public|candidate|upgrade) ;;
    *) echo "Invalid COPR verification mode: $mode" >&2; exit 1 ;;
esac

invalid() { echo "Invalid COPR publication plan or source RPM: $1" >&2; exit 1; }
declare -A seen=()
names=()
nevras=()
[[ -f $sources/plan && ! -L $sources/plan ]] || invalid plan
mapfile -t plan < "$sources/plan"
for row in "${plan[@]}"; do
    read -r id srpm file digest arch outputs <<< "$row"
    read -ra binaries <<< "$outputs"
    (( ${#binaries[@]} )) || invalid "$id"
    for value in "$id" "$srpm" "${binaries[@]}"; do
        [[ $value =~ ^[a-z0-9][a-z0-9_-]*$ ]] || invalid "$id"
    done
    [[ $arch == "${chroot##*-}" || ( $arch == noarch && $srpm != *-kmod ) ]] || invalid "$id"
    [[ ! ${seen[$id]+x} && $file != */* && $file == "$srpm-"*.src.rpm &&
       -f $sources/$file && ! -L $sources/$file ]] || invalid "$id"
    seen[$id]=1
    [[ $(sha256sum < "$sources/$file") == "$digest  -" ]] || invalid "$id"
    header=$(rpm -qp --qf '%{NAME} %{SOURCEPACKAGE} %{EPOCHNUM}:%{VERSION}-%{RELEASE}' "$sources/$file")
    read -r name source evr <<< "$header"
    [[ $name == "$srpm" && $source == 1 && $evr =~ ^[0-9]+: &&
       $file == "$srpm-${evr#*:}.src.rpm" ]] || invalid "$id"
    names+=("${binaries[@]}")
    nevras+=("${binaries[@]/%/-$evr.$arch}")
done
(( ${#names[@]} )) || invalid plan
expected=$(printf '%s\n' "${nevras[@]}" | sort)

allow=$(IFS=,; echo "${names[*]}")
public="copr:copr.fedorainfracloud.org:${project/\//:}"

verify() {
    local phase=$1 repo url available installed attempt
    local options=() transaction=(install)
    if [[ $phase == public || $phase == baseline ]]; then
        repo=$public
        dnf -y install dnf5-plugins
        dnf -y copr enable "$project" "$chroot"
    else
        repo=copr-stage
        url="https://download.copr.fedorainfracloud.org/results/$project"
        options=("--repofrompath=$repo,$url/$chroot-devel/" "--setopt=$repo.gpgkey=$url/pubkey.gpg")
    fi
    options+=("--setopt=$repo.pkg_gpgcheck=1" "--setopt=$repo.skip_if_unavailable=0" "--setopt=$repo.includepkgs=$allow")

    # COPR may finish a build before repository metadata reaches its mirrors.
    for attempt in {1..10}; do
        if available=$(timeout 30 dnf -q --refresh "${options[@]}" --repo="$repo" repoquery \
                --available --arch="${chroot##*-},noarch" --latest-limit=1 --qf '%{full_nevra}\n' "${names[@]}" | sort) &&
                [[ $available == "$expected" || ( $phase == baseline && -n $available ) ]]; then
            break
        fi
        if (( attempt == 10 )); then
            printf 'Expected from COPR:\n%s\nFound:\n%s\n' "$expected" "$available" >&2
            exit 1
        fi
        echo "Waiting for COPR metadata (attempt $attempt)"
        sleep 15
    done

    local targets=("${nevras[@]}")
    if [[ $phase == baseline ]]; then
        [[ $(wc -l <<< "$available") == "${#names[@]}" ]] || { echo "Incomplete public repository" >&2; exit 1; }
        targets=("${names[@]}")
    elif [[ $phase == upgrade ]]; then
        transaction=("--disable-repo=$public" upgrade --no-allow-downgrade)
    fi
    dnf -y "${options[@]}" "${transaction[@]}" --from-repo="$repo" "${targets[@]}"
    installed=$(rpm -q --qf '%{NAME}-%{EPOCHNUM}:%{VERSION}-%{RELEASE}.%{ARCH}\n' "${names[@]}" | sort)
    [[ $installed == "$available" ]] || { echo "Unexpected installed RPMs: $installed" >&2; exit 1; }
    printf 'Installed signed RPMs from %s (%s):\n%s\n' "$project" "$phase" "$installed"
}

if [[ $mode == upgrade ]]; then
    verify baseline
fi
verify "$mode"
