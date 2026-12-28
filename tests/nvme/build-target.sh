#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/../tweaks/fixture.sh"

setup nvme
check_service macbook12-nvme \
    'ConditionPathExists=!/etc/systemd/system/nvme-disable-d3cold.service' \
    'ConditionPathExists=!/etc/macbook12-tweaks/nvme.disabled' \
    "ExecCondition=$helpers/macbook12-nvme check" \
    "ExecStart=$helpers/macbook12-nvme apply"

nvme() { PATH="$fixture/bin" /usr/bin/bash macbook12-nvme "$@"; }
ssd=sys/bus/pci/devices/0000:01:00.0
mkdir -p "$ssd"
echo 0x106b > "$ssd/vendor"
echo 0x2003 > "$ssd/device"
echo 1 > "$ssd/d3cold_allowed"
echo MacBook9,1 > "$model"
reject nvme apply
echo MacBook10,1 > "$model"
echo 0xffff > "$ssd/device"
reject nvme apply
echo 0x2003 > "$ssd/device"
echo 0xffff > "$ssd/vendor"
reject nvme apply
echo 0x106b > "$ssd/vendor"
nvme check
grep -qx 1 "$ssd/d3cold_allowed"
nvme apply
grep -qx 0 "$ssd/d3cold_allowed"
echo "nvme fixture checks passed."
