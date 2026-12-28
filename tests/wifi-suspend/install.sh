#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/../tweaks/install.sh"

install_tweak "$1" LICENSE.omarchy
verify_service macbook12-wifi-recovery systemd-suspend.service macbook12-wifi-suspend
verify_pending macbook12-wifi-suspend.device Wi-Fi
remove_tweak
