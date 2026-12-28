#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
engine=${CONTAINER_ENGINE:-docker}
image=macbook12-fedora45
targets=dist/targets/kernels.txt
scripts=(-v "$PWD/scripts:/project/scripts:ro,z")

kernel_key() {
    local digest
    digest=$(sha256sum "$targets" containers/fedora45/Dockerfile scripts/build/{kernel-cache,target}.sh | sha256sum)
    printf 'kernel-rpms-fc45-x86_64-%s\n' "${digest%% *}"
}

# CI and batch builds already selected their kernels.
prepare() {
    if [[ $1 == akmod ]]; then
        scripts/build/fedora45.sh image
        scripts/build/fedora45.sh select "$2"
        scripts/build/fedora45.sh fetch
    fi
}

case "${1:-}" in
    image)
        exec "$engine" build --pull --tag "$image" containers/fedora45
        ;;
    select)
        case "${2:-stable}" in
            stable|testing) ;;
            *) echo 'Expected stable or testing.' >&2; exit 2 ;;
        esac
        mkdir -p dist/targets
        "$engine" run --rm "${scripts[@]}" "$image" \
            /project/scripts/build/select-test-kernels.sh "--${2:-stable}" > "$targets"
        cat "$targets"
        exit 0
        ;;
    key) kernel_key; exit 0 ;;
    test-all)
        ids=$(python3 scripts/ci/packages.py --ids)
        prepare akmod "${2:-stable}"
        BATCH_OUTPUT=$(mktemp -d "$PWD/dist/batch.XXXXXXXX")
        export BATCH_OUTPUT
        for id in $ids; do scripts/build/fedora45.sh test "$id"; done
        exec scripts/ci/run-integration.sh "$BATCH_OUTPUT"
        ;;
    fetch|verify|build|test) ;;
    *) echo "Usage: $0 {image|select [stable|testing]|key|fetch|verify|build ID [channel]|test ID [channel]|test-all [channel]}" >&2; exit 2 ;;
esac

mounts=("${scripts[@]}")
kernel_mounts() {
    local key
    key=$(kernel_key)
    cache="$PWD/.cache/$key"
    mounts+=(-v "$PWD/dist/targets:/targets:ro,z")
}
if [[ $1 == fetch || $1 == verify ]]; then
    kernel_mounts
    if [[ $1 == fetch ]]; then
        mkdir -p "$cache"
        mounts+=(-v "$cache:/kernel-cache:rw,z")
    else
        test -d "$cache"
        mounts+=(--network none -v "$cache:/kernel-cache:ro,z")
    fi
    exec "$engine" run --rm "${mounts[@]}" "$image" \
        /project/scripts/build/kernel-cache.sh "$1" /targets/kernels.txt /kernel-cache
fi

export PACKAGE_ID=${2:?Specify a package ID}
metadata=$(python3 scripts/ci/packages.py --lookup "$PACKAGE_ID")
read -r PACKAGE_TYPE SPEC KMOD_NAME MODULE_NAME KERNEL_BUILD <<< "$metadata"
export PACKAGE_TYPE SPEC KMOD_NAME MODULE_NAME KERNEL_BUILD
export BUILD_COMMIT=${GITHUB_SHA:-$(git rev-parse HEAD)}
bash "tests/$PACKAGE_ID/build-target.sh"
if (( $# == 3 )); then prepare "$PACKAGE_TYPE" "$3"; fi
if [[ $PACKAGE_TYPE == akmod ]]; then
    kernel_mounts
    test -d "$cache"
    mounts+=(-v "$cache:/kernel-cache:ro")
    if [[ ${GITHUB_ACTIONS:-} == true && ${GITHUB_EVENT_NAME:-} == pull_request ]]; then
        mounts+=(--env AKMOD_CHECK=pr)
    fi
fi
mkdir -p dist
if [[ -n ${BATCH_OUTPUT:-} ]]; then
    output="$BATCH_OUTPUT/$PACKAGE_ID"
    mkdir "$output"
elif [[ ${GITHUB_ACTIONS:-} == true ]]; then
    output="$PWD/dist/ci"
    mkdir "$output"
else
    output=$(mktemp -d "$PWD/dist/$PACKAGE_ID.XXXXXXXX")
fi
echo "Build output: $output"
package="$PWD/packages/$PACKAGE_ID"
if [[ $PACKAGE_ID == audio || $PACKAGE_ID == wifi ]]; then
    prepared=$(scripts/ci/driver-sources.sh "$PACKAGE_ID")
    mapfile -t archives <<< "$prepared"
    package=$(mktemp -d "$PWD/dist/$PACKAGE_ID-input.XXXXXXXX")
    trap 'rm -rf -- "$package"' EXIT
    cp -a "packages/$PACKAGE_ID/." "$package/"
    cp -- "${archives[@]}" "$package/src/"
    scripts/ci/audit.sh "$package/src"
fi
package_mount="$package:/project/packages/$PACKAGE_ID:ro,z"
mkdir "$output/srpm" "$output/logs"
if [[ -n ${RPM_BUILDERS:-} ]]; then
    registry=ghcr.io/ludohirst/macbook12-extras
    read -r packit builder <<< "$RPM_BUILDERS"
    [[ $packit =~ ^"$registry/packit@sha256:"[0-9a-f]{64}$ &&
       $builder =~ ^"$registry/mock@sha256:"[0-9a-f]{64}$ ]] || {
        echo 'Expected Packit and Mock pinned by digest.' >&2
        exit 1
    }
else
    packit=macbook12-packit
    builder=macbook12-mock
    "$engine" build --pull --tag "$packit" containers/packit
    "$engine" build --pull --tag "$builder" containers/mock
fi
"$engine" run --rm --network none --user "$(id -u):$(id -g)" --cap-drop ALL \
    --security-opt=no-new-privileges --env HOME=/tmp --env PACKAGE_ID \
    "${scripts[@]}" -v "$package_mount" \
    -v "$PWD/.packit.yaml:/project/.packit.yaml:ro,z" -v "$output/srpm:/srpm:rw,z" \
    "$packit" /project/scripts/build/packit.sh |& tee "$output/logs/packit.log"

"$engine" run --rm --privileged "${mounts[@]}" \
    -v "$output:/ci-output:rw" \
    -v "$PWD/tests:/project/tests:ro" \
    -v "$package_mount" \
    --env PACKAGE_ID --env PACKAGE_TYPE --env SPEC --env KMOD_NAME --env MODULE_NAME \
    --env KERNEL_BUILD --env BUILD_COMMIT \
    "$builder" /project/scripts/build/run-build.sh "$1"
