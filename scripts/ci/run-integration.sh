#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
engine=${CONTAINER_ENGINE:-docker}
artifacts=$(realpath -e -- "${1:?Supply the batch output directory}")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
python3 scripts/ci/packages.py --integration > "$work/plan"
scripts/ci/build-test-image.sh integration
"$engine" run --rm --network none -v "$artifacts:/artifacts:ro,z" \
    -v "$work/plan:/integration.plan:ro,z" \
    -v "$PWD/scripts/ci/integration.sh:/integration.sh:ro,z" macbook12-integration /integration.sh
