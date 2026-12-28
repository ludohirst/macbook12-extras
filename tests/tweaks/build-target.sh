#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
src=packages/tweaks/src
diff -u <(awk '/^Source[0-9]+:/ {print $2}' packages/tweaks/macbook12-tweaks.spec | sort) \
        <(cd "$src" && printf '%s\n' * first-install-dracut.sh | sort)
grep -Fxq 'Copyright (c) 2026 Ludo Hirst' "$src/LICENSE"
grep -Fxq 'Copyright (c) David Heinemeier Hansson' "$src/LICENSE.omarchy"
for file in "$src"/{macbook12-nvme,macbook12-wifi-suspend,macbook12-cpu-resume,macbook12-camera-resume,macbook12-efi-resume,90-facetimehd-late-load.conf}; do
    bash -n "$file"
done

nvme=$src/macbook12-nvme.service
wifi=$src/macbook12-wifi-recovery.service
camera=$src/macbook12-camera-resume.service
efi=$src/macbook12-efi-resume.service
cpu=$src/50-macbook12-cpu-resume.conf
helpers=/usr/libexec/macbook12-tweaks
for unit in "$nvme" "$wifi" "$camera" "$efi"; do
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
grep -Fxq "ExecStartPre=$helpers/macbook12-cpu-resume pre" "$cpu"
grep -Fxq "ExecStopPost=$helpers/macbook12-cpu-resume post" "$cpu"
for setting in Before=systemd-suspend.service StopWhenUnneeded=yes RefuseManualStart=yes; do
    grep -Fxq "$setting" "$camera"
    grep -Fxq "$setting" "$efi"
done
grep -Fxq 'RemainAfterExit=yes' "$camera"
grep -Fxq "ExecStart=$helpers/macbook12-camera-resume pre" "$camera"
grep -Fxq "ExecStopPost=$helpers/macbook12-camera-resume post" "$camera"
grep -Fxq 'Type=exec' "$efi"
grep -Fxq 'ExecStart=/usr/bin/sleep 30' "$efi"
grep -Fxq "ExecStartPre=$helpers/macbook12-efi-resume pre" "$efi"
grep -Fxq "ExecStop=-$helpers/macbook12-efi-resume post" "$efi"
grep -Fxq "ExecStopPost=$helpers/macbook12-efi-resume post" "$efi"
bash tests/tweaks/hardware.sh
