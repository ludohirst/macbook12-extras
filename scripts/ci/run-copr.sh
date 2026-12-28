#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
unset COPR_CONFIG
if [[ $1 == verify ]]; then
    exec docker run --rm -v "$PWD/dist/publish:/sources:ro" \
        -v "$PWD/scripts/ci/verify-copr.sh:/verify.sh:ro" \
        macbook12-fedora45 /verify.sh "$PROJECT" "$CHROOT" /sources "$2"
fi
exec docker run -i --rm --user "$(id -u):$(id -g)" --read-only --cap-drop ALL \
    --security-opt=no-new-privileges --tmpfs /tmp:rw,noexec,nosuid -e HOME=/tmp \
    -v "$PWD/dist/publish:/sources:ro" macbook12-copr "$PROJECT" "$CHROOT" "$@"
