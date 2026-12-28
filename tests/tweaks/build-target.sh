#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
src=packages/tweaks/src
diff -u <(awk '/^Source[0-9]+:/ {print $2}' packages/tweaks/macbook12-tweaks.spec | sort) \
        <(cd "$src" && printf '%s\n' * first-install-dracut.sh | sort)
grep -Fxq 'Copyright (c) 2026 Ludo Hirst' "$src/LICENSE"
grep -Fxq 'Copyright (c) David Heinemeier Hansson' "$src/LICENSE.omarchy"
for file in "$src"/{macbook12-nvme,macbook12-wifi-suspend,90-facetimehd-late-load.conf}; do
    bash -n "$file"
done

nvme=$src/macbook12-nvme.service
wifi=$src/macbook12-wifi-recovery.service
helpers=/usr/libexec/macbook12-tweaks
for unit in "$nvme" "$wifi"; do
    for setting in NoNewPrivileges=yes ProtectHome=yes PrivateTmp=yes ProtectSystem=full; do
        grep -Fxq "$setting" "$unit"
    done
done
grep -Fxq 'ConditionPathExists=!/etc/systemd/system/nvme-disable-d3cold.service' "$nvme"
grep -Fxq 'ConditionPathExists=!/etc/macbook12-tweaks/nvme.disabled' "$nvme"
grep -Fxq "ExecCondition=$helpers/macbook12-nvme check" "$nvme"
grep -Fxq "ExecStart=$helpers/macbook12-nvme apply" "$nvme"
grep -Fxq 'ConditionPathExists=!/etc/systemd/system/macbook12-wifi-suspend.service' "$wifi"
grep -Fxq 'ConditionPathExists=!/etc/macbook12-tweaks/wifi-suspend.disabled' "$wifi"
grep -Fxq "ExecCondition=$helpers/macbook12-wifi-suspend check" "$wifi"
grep -Fxq "ExecStart=$helpers/macbook12-wifi-suspend pre" "$wifi"
grep -Fxq "ExecStopPost=$helpers/macbook12-wifi-suspend post" "$wifi"
bash tests/tweaks/hardware.sh
