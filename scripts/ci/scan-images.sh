#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
engine=${CONTAINER_ENGINE:-docker}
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

for file in containers/*/Dockerfile; do
    image=macbook12-$(basename "$(dirname "$file")")
    if [[ $image != macbook12-grype ]]; then
        "$engine" build --pull --tag "$image" "$(dirname "$file")"
    fi
    scan "$image"
done
for target in source-check integration copr; do
    scripts/ci/build-test-image.sh "$target"
    scan "macbook12-$target"
done
exit "$result"
