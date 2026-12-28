#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
engine=${CONTAINER_ENGINE:-docker}
scope=${1-all}
if (( $# > 1 )) || [[ ! $scope =~ ^[a-z0-9-]+(\ [a-z0-9-]+)*$ ]]; then
    echo "Expected all or a space-separated list of image names" >&2
    exit 2
fi
if [[ $scope == all ]]; then
    targets=()
    for file in containers/*/Dockerfile; do
        targets+=("$(basename "$(dirname "$file")")")
    done
    targets+=(source-check integration copr)
else
    read -r -a targets <<< "$scope"
fi
echo "Selected CI images: ${targets[*]}"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/db"
scanner=("$engine" run --rm --user "$(id -u):$(id -g)" --cap-drop ALL
         --security-opt=no-new-privileges --read-only --tmpfs /tmp:rw,noexec,nosuid
         -e HOME=/tmp -e GRYPE_DB_CACHE_DIR=/db -e GRYPE_CHECK_FOR_APP_UPDATE=false)
"$engine" build --pull --tag macbook12-grype containers/grype
"${scanner[@]}" -v "$work/db:/db:rw" macbook12-grype db update

result=0
scan() {
    local image=$1 mounts=() options=()
    echo "Scanning $image"
    "$engine" save "$image" > "$work/image.tar"
    if [[ $image == macbook12-packit ]]; then
        mounts=(-v "$PWD/containers/packit/grype.yaml:/grype.yaml:ro")
        options=(--config /grype.yaml --show-suppressed)
    fi
    if ! "${scanner[@]}" --network none -e GRYPE_DB_AUTO_UPDATE=false \
        -v "$work/db:/db:ro" -v "$work/image.tar:/image.tar:ro" "${mounts[@]}" macbook12-grype \
        docker-archive:/image.tar --only-fixed --fail-on high "${options[@]}"; then
        echo "Scan failed or a fix is available for a high or critical finding in $image." >&2
        result=1
    fi
}

base_built=false
for target in "${targets[@]}"; do
    if [[ $base_built == false && $target =~ ^(fedora45|source-check|integration|copr)$ ]]; then
        "$engine" build --pull --tag macbook12-fedora45 containers/fedora45
        base_built=true
    fi
    case "$target" in
        grype|fedora45) ;;
        source-check|integration|copr) scripts/ci/build-test-image.sh "$target" ;;
        *)
            test -f "containers/$target/Dockerfile"
            "$engine" build --pull --tag "macbook12-$target" "containers/$target"
            ;;
    esac
    scan "macbook12-$target"
done
if (( result )); then exit "$result"; fi
if [[ -n ${GITHUB_OUTPUT:-} && " ${targets[*]} " == *" mock "* && " ${targets[*]} " == *" packit "* ]]; then
    echo "builders=true" >> "$GITHUB_OUTPUT"
fi
