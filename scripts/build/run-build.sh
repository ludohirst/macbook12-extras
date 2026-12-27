#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail

[[ ${1:-} == build || ${1:-} == test ]] || { echo "Usage: $0 {build|test}" >&2; exit 2; }
mkdir -p /build/packages /ci-output/logs
cp -a /project/{scripts,tests} /build/
cp -a "/project/packages/$PACKAGE_ID" /build/packages/
cd /build

phase() {
    local step=$1 prefix=()
    if [[ $step != stage ]]; then prefix=(unshare --net --); fi
    echo "::group::$step"
    "${prefix[@]}" scripts/build/ci-fedora45.sh "$step" |& tee "/ci-output/logs/$step.log"
    echo '::endgroup::'
}

phase stage
phase mock
if [[ $1 == build ]]; then
    exit 0
fi
if [[ $PACKAGE_TYPE == akmod ]]; then
    phase akmods
else
    phase install
fi
unshare --net -- scripts/build/ci-fedora45.sh summary | tee /ci-output/summary.md
