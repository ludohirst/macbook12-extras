#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/../tweaks/install.sh"

install_tweak "$1"
dropin=$units/systemd-suspend.service.d/50-macbook12-cpu-resume.conf
verify_owner "$base/$name" "$dropin"
test -x "$base/$name"
cmp "$base/$name" "$name"
cmp "$dropin" "${dropin##*/}"
systemd-analyze verify --man=no --recursive-errors=no "$units/systemd-suspend.service"
verify_pending macbook12-cpu-resume.pending CPU
remove_tweak
