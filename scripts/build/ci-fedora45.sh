#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
export LC_ALL=C
source "$(dirname -- "${BASH_SOURCE[0]}")/target.sh"
shopt -s nullglob

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
: "${PACKAGE_ID:?}" "${PACKAGE_TYPE:?}" "${SPEC:?}"
package_dir="packages/$PACKAGE_ID"
tests="tests/$PACKAGE_ID"
if [[ $PACKAGE_TYPE == akmod ]]; then
    : "${KMOD_NAME:?}" "${MODULE_NAME:?}" "${KERNEL_BUILD:?}"
    module_id=${MODULE_NAME//-/_}
elif [[ $PACKAGE_TYPE != rpm ]]; then
    echo "Unknown package type: $PACKAGE_TYPE" >&2
    exit 2
fi
output=/ci-output
mock_options=(--no-bootstrap-chroot --isolation=simple -r fedora-45-x86_64)
offline_options=("${mock_options[@]}" --offline --no-clean --no-cleanup-after)

require_offline() {
    cat /proc/net/dev >&2
    if [[ $(awk 'NR > 2 { print $1 }' /proc/net/dev) != lo: ]]; then
        echo "Run this check in a network namespace with only loopback." >&2
        exit 1
    fi
}

read_targets() {
    mapfile -t kernels < "$output/kernels.txt"
    test "${#kernels[@]}" -eq 2
    test "${kernels[0]}" != "${kernels[1]}"
    local kernel
    for kernel in "${kernels[@]}"; do
        valid_kernel "$kernel"
    done
}

stage() {
    test "$(rpm -E '%fedora')" = 45
    test "$(uname -m)" = x86_64
    local deps=() tools=(kmod kmodtool gcc make elfutils-libelf-devel patch)
    if [[ -f $tests/dependencies.txt ]]; then
        mapfile -t deps < "$tests/dependencies.txt"
    fi
    if [[ $PACKAGE_TYPE == rpm ]]; then deps+=(diffutils grep); fi
    if (( ${#deps[@]} )); then
        dnf -y --setopt=install_weak_deps=False install "${deps[@]}"
    fi
    mkdir -p "$output"
    if [[ $PACKAGE_TYPE == akmod ]]; then
        (cd "$package_dir/src" && sha256sum --check --strict sources.lock)
    fi
    local sources=("$package_dir"/src/*)
    test "${#sources[@]}" -gt 0
    sha256sum "${sources[@]}" > "$output/source.sha256"

    local kernel devel=()
    if [[ $PACKAGE_TYPE == akmod ]]; then
        cp /targets/kernels.txt "$output/kernels.txt"
        unshare --net -- scripts/build/kernel-cache.sh verify "$output/kernels.txt" /kernel-cache
        read_targets
        printf 'Test kernel: %s\n' "${kernels[@]}"
        rpm -i --replacepkgs --noscripts --notriggers /kernel-cache/*.rpm
        for kernel in "${kernels[@]}"; do
            depmod -a "$kernel"
            devel+=("/kernel-cache/kernel-devel-$kernel.rpm")
        done
    fi
    mock "${mock_options[@]}" --init
    if (( ${#devel[@]} )); then
        mock "${mock_options[@]}" --install "${devel[@]}" "${tools[@]}"
    fi
}

source_rpm() {
    local files=("$output/srpm/"*.src.rpm)
    [[ ${#files[@]} == 1 && ${files[0]##*/} == "${SPEC%.spec}"-*.src.rpm ]] || return 1
    printf '%s\n' "${files[0]}"
}

verify_mock() {
    local srpm kernel digest file path
    sha256sum --check "$output/source.sha256"
    srpm=$(source_rpm)
    rpm -qp --qf '[%{FILEDIGESTS}  %{FILENAMES}\n]' "$srpm" | while read -r digest file; do
        [[ $file != */* ]]
        path="$package_dir/src/$file"
        if [[ $file == "$SPEC" ]]; then path="$package_dir/$SPEC"; fi
        if [[ $file == first-install-dracut.sh ]]; then path="scripts/build/$file"; fi
        printf '%s  %s\n' "$digest" "$path" | sha256sum --check --strict
    done
    sha256sum "$srpm" > "$output/tested-srpm.sha256"
    mock "${offline_options[@]}" --rebuild "$srpm" --resultdir "$output/mock-rpms"
    if [[ $PACKAGE_TYPE == akmod ]]; then
        case "$KERNEL_BUILD" in
            combined) build_kmods "$srpm" "$output/mock-kmods" "${kernels[@]}" ;;
            per-kernel)
                for kernel in "${kernels[@]}"; do
                    build_kmods "$srpm" "$output/mock-kmods/$kernel" "$kernel"
                done ;;
            *) echo "Unknown kernel build mode: $KERNEL_BUILD" >&2; exit 2 ;;
        esac
    fi
    sha256sum --check "$output/source.sha256"
}

build_kmods() {
    local srpm=$1 result=$2
    shift 2
    mock "${offline_options[@]}" --define "kernels $*" --rebuild "$srpm" --resultdir "$result"

    local kernel work module vermagic
    for kernel in "$@"; do
        local rpms=("$result/kmod-$KMOD_NAME-$kernel-"*.x86_64.rpm)
        test "${#rpms[@]}" -eq 1
        work=$(mktemp -d)
        (cd "$work"; rpm2cpio "${rpms[0]}" | cpio -idm --quiet)
        local modules=("$work"/{lib,usr/lib}/modules/"$kernel"/extra/"$KMOD_NAME/$MODULE_NAME".ko*)
        test "${#modules[@]}" -eq 1
        module=${modules[0]}
        vermagic=$(modinfo -F vermagic "$module")
        [[ ${vermagic%% *} == "$kernel" ]]
        printf 'Offline mock verified %s: %s\n' "$kernel" "$vermagic"
        rm -rf -- "$work"
    done
}

build_akmod() {
    local kernel=$1 certificate=$2 module
    shift 2
    if ! akmods --force "$@" --kernels "$kernel" --akmod "$KMOD_NAME" ||
       ! rpm -q "kmod-$KMOD_NAME-$kernel"; then
        local log
        for log in /var/cache/akmods/"$KMOD_NAME"/*.log; do
            cat "$log"
        done
        exit 1
    fi
    module=$(modinfo -k "$kernel" -F filename "$module_id")
    scripts/build/verify-module-signature.py "$module" "$certificate"
}

srpm_manifest() {
    local metadata
    rpmkeys --checksig --nosignature "$1" >&2 || return 1
    metadata=$(rpm -qp --qf '%{SOURCEPACKAGE} %{FILEDIGESTALGO}' "$1") || return 1
    if [[ $metadata != '1 8' ]]; then
        echo "Expected a source RPM with SHA-256 file digests: $1" >&2
        return 1
    fi
    rpm -qp --qf '[%{FILEDIGESTS} %{FILEMODES} %{FILENAMES}\n]' "$1" | sort
}

verify_akmods() {
    local kernel module vermagic signer
    local -A stocks digests
    for kernel in "${kernels[@]}"; do
        stocks[$kernel]=$(modinfo -k "$kernel" -F filename "$module_id")
        [[ ${stocks[$kernel]} == */kernel/* ]]
        digests[$kernel]=$(sha256sum "${stocks[$kernel]}")
    done
    local akmod=("$output/mock-rpms/akmod-$KMOD_NAME-"*.x86_64.rpm)
    local common=("$output/mock-rpms/$KMOD_NAME-"*.x86_64.rpm)
    test "${#akmod[@]}" -eq 1
    test "${#common[@]}" -eq 1
    local srpm expected actual
    sha256sum --check "$output/tested-srpm.sha256"
    srpm=$(source_rpm)
    expected=$(srpm_manifest "$srpm")
    kmodgenca -a
    # Pin the signer before installing candidate RPMs.
    local certificate
    certificate=$(mktemp)
    openssl x509 -inform DER -in /etc/pki/akmods/certs/public_key.der -out "$certificate"
    dnf -y --nogpgcheck --disablerepo='*' install "${akmod[0]}" "${common[0]}"
    local embedded="/usr/src/akmods/$KMOD_NAME-kmod.latest"
    sha256sum "$embedded" > "$output/embedded-srpm.sha256"
    actual=$(srpm_manifest "$embedded")
    if [[ -z $expected || $actual != "$expected" ]]; then
        echo "Installed akmod sources differ from the tested Packit SRPM" >&2
        exit 1
    fi
    for kernel in "${kernels[@]}"; do
        build_akmod "$kernel" "$certificate"
    done
    if [[ ${AKMOD_CHECK:-full} != pr ]]; then
        build_akmod "${kernels[0]}" "$certificate" --rebuild
    fi
    rm -f -- "$certificate"
    sha256sum --check "$output/embedded-srpm.sha256"

    local kmods=()
    for kernel in "${kernels[@]}"; do
        module=$(modinfo -k "$kernel" -F filename "$module_id")
        vermagic=$(modinfo -F vermagic "$module")
        signer=$(modinfo -F signer "$module")
        printf 'Selected module %s\nVermagic %s\nSigner %s\n' "$module" "$vermagic" "$signer"
        [[ $module == */extra/"$KMOD_NAME/$MODULE_NAME".ko* ]]
        [[ ${vermagic%% *} == "$kernel" && -n $signer ]]
        [[ $(sha256sum "${stocks[$kernel]}") == "${digests[$kernel]}" ]]
        local kmod="kmod-$KMOD_NAME-$kernel"
        kmods+=("$kmod")
        local built=(/var/cache/akmods/"$KMOD_NAME/$kmod"-*.x86_64.rpm)
        test "${#built[@]}" -eq 1
        install -D -m 0644 "${built[0]}" "$output/verification-kmod/${built[0]##*/}"
    done
    if [[ -x $tests/install.sh ]]; then
        "$tests/install.sh" installed "${kernels[@]}"
    fi
    rpm -e "${kmods[@]}" "akmod-$KMOD_NAME" "$KMOD_NAME"
    for kernel in "${kernels[@]}"; do
        [[ $(modinfo -k "$kernel" -F filename "$module_id") == "${stocks[$kernel]}" ]]
        printf 'Rollback selected %s\n' "${stocks[$kernel]}"
    done
    if [[ -x $tests/install.sh ]]; then
        "$tests/install.sh" removed "${kernels[@]}"
    fi
}

summary() {
    local srpm
    sha256sum --check "$output/tested-srpm.sha256" >&2
    srpm=$(source_rpm)
    printf '### Fedora 45 %s\n\n- Packaging commit: `%s`\n- Tested SRPM: `%s`\n' \
        "$PACKAGE_ID" "$BUILD_COMMIT" "${srpm##*/}"
    if [[ $PACKAGE_TYPE == akmod ]]; then
        printf -- '- Installed akmod sources match the tested SRPM by filename, mode and SHA-256.\n'
        printf -- '- Offline mock and akmods passed: `%s`\n' "${kernels[@]}"
        printf -- '- Verified module signatures for both kernels against the temporary akmods certificate.\n'
        if [[ ${AKMOD_CHECK:-full} == pr ]]; then
            printf -- '- PR checks skip the repeat build of the older kernel.\n'
        else
            printf -- '- Rebuilt the older kernel after the newer one and verified its signature again.\n'
        fi
        printf -- '- Removal restored both stock modules. Hardware and Secure Boot loading are not tested.\n'
    else
        local rpms=("$output/mock-rpms/"*.{noarch,x86_64}.rpm)
        test "${#rpms[@]}" -gt 0
        printf -- '- Offline mock, installation and removal passed for `%s`\n' "${rpms[@]##*/}"
    fi
}

(( $# == 1 )) || { echo "Usage: $0 {stage|mock|akmods|install|summary}" >&2; exit 2; }
if [[ $1 != stage ]]; then
    require_offline
    if [[ $PACKAGE_TYPE == akmod ]]; then read_targets; fi
fi
case "$1" in
    stage) stage ;;
    mock) verify_mock ;;
    akmods) verify_akmods ;;
    install) "$tests/install.sh" "$output/mock-rpms" ;;
    summary) summary ;;
    *) echo "Unknown build phase: $1" >&2; exit 2 ;;
esac
