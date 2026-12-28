#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/../tweaks/install.sh"

install_tweak "$1"
camera=/usr/lib/dracut/dracut.conf.d/90-facetimehd-late-load.conf
cmp <(printf 'fix=camera\n'; cat ../../../scripts/build/first-install-dracut.sh) \
    <(rpm -q --qf '%{POSTTRANS}' "$name")
verify_owner "$camera"
cmp "$camera" "${camera##*/}"
verify_service macbook12-camera-resume systemd-suspend.service macbook12-camera-resume
verify_pending macbook12-camera-resume.pending Camera
remove_tweak
