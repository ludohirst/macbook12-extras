#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
engine=${CONTAINER_ENGINE:-docker}

build_image() {
    "$engine" build --tag macbook12-source-check -f - containers/fedora45 <<'DOCKER'
FROM macbook12-fedora45
RUN dnf -y --setopt=install_weak_deps=False install cpio xz tar diffutils grep git-core gawk
DOCKER
}

case ${1:-} in
    image)
        build_image
        exit 0
        ;;
    audio)
        id=audio
        script=scripts/upstream/audio-sources.sh
        files=(driver.tar.gz linux-hda.tar.xz)
        ;;
    wifi|preview-wifi)
        id=wifi
        script=scripts/upstream/wifi.sh
        files=(brcmfmac.tar.xz)
        ;;
    *) echo "Usage: $0 {image|audio|wifi|preview-wifi}" >&2; exit 2 ;;
esac

hash=$("$script" check)
cache="$PWD/.cache/$id/$hash"
for path in .cache ".cache/$id" "$cache" "${files[@]/#/$cache/}"; do
    [[ ! -L $path ]] || { echo "Unsafe $id cache path: $path" >&2; exit 1; }
done
verify() {
    if [[ $id == wifi ]]; then
        "$script" verify "$1/brcmfmac.tar.xz"
    else
        "$script" verify "$1"
    fi
}

run=("$engine" run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp --cap-drop ALL
     --security-opt=no-new-privileges -v "$PWD/packages/$id:/packages/$id:ro,z"
     -v "$PWD/scripts:/scripts:ro,z")
temp=
if ! verify "$cache" >/dev/null 2>&1; then
    mkdir -p "$cache"
    temp=$(mktemp -d "$cache/new.XXXXXXXX")
    trap 'rm -rf -- "$temp"' EXIT
fi
if [[ $1 == preview-wifi && -z ${2:-} ]]; then scripts/build/fedora45.sh image; fi
if [[ -n $temp || $1 == preview-wifi ]]; then
    build_image >&2
fi
if [[ -n $temp ]]; then
    "${run[@]}" -v "$temp:/out:rw,z" macbook12-source-check "/$script" prepare /out >&2
    verify "$temp" >&2
    for file in "${files[@]}"; do mv -T "$temp/$file" "$cache/$file"; done
    echo "Prepared and verified $id sources." >&2
else
    echo "Reused and verified cached $id sources." >&2
fi
if [[ $1 != preview-wifi ]]; then
    printf '%s\n' "${files[@]/#/$cache/}"
    exit 0
fi

target=${2:-}
if [[ -z $target ]]; then
    targets=$("${run[@]}" macbook12-source-check /scripts/build/select-test-kernels.sh --stable)
    target=$(tail -n 1 <<< "$targets")
fi
archive=$cache/brcmfmac.tar.xz
audio_sources=$(scripts/ci/driver-sources.sh audio)
mapfile -t audio_files <<< "$audio_sources"
mkdir -p dist
out=$(mktemp -d "$PWD/dist/wifi-preview.XXXXXXXX")
echo "Fedora source preview in $out"
result=0
"${run[@]}" -v "$archive:/baseline.tar.xz:ro,z" -v "$out:/preview:rw,z" \
    -v "${audio_files[1]}:/linux-hda.tar.xz:ro,z" -v "$PWD/packages/audio/src:/packages/audio/src:ro,z" \
    macbook12-source-check /scripts/upstream/wifi.sh preview "$target" /preview /baseline.tar.xz /linux-hda.tar.xz \
    || result=$?
if [[ $result == 2 && -s $out/report.md ]]; then
    if [[ -n ${GITHUB_OUTPUT:-} ]]; then echo 'changed=true' >> "$GITHUB_OUTPUT"; fi
    echo '::warning::Wi-Fi sources or patches need review. See the source preview artifact.'
elif (( result )); then
    exit "$result"
fi
test -s "$out/report.md"
if [[ -s $out/audio-headers.diff ]]; then
    if [[ -n ${GITHUB_OUTPUT:-} ]]; then echo 'headers_changed=true' >> "$GITHUB_OUTPUT"; fi
    echo '::warning::Pinned audio headers differ from Fedora. See audio-headers.diff in the preview.'
fi
if [[ -n ${GITHUB_STEP_SUMMARY:-} ]]; then cat "$out/report.md" >> "$GITHUB_STEP_SUMMARY"; fi
if [[ -n ${GITHUB_OUTPUT:-} ]]; then echo "directory=$out" >> "$GITHUB_OUTPUT"; fi
