#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/../tweaks/install.sh"

install_tweak "$1"
verify_service "$name" systemd-suspend.service "$name"
verify_pending macbook12-efi-resume.pending EFI
remove_tweak
