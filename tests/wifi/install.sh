#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
selection=/usr/lib/depmod.d/macbook12-wifi.conf
dracut=/usr/lib/dracut/dracut.conf.d/50-macbook12-wifi.conf
case "$1" in
    installed)
        cmp <(printf 'fix=wifi\n'; cat scripts/build/first-install-dracut.sh) \
            <(rpm -q --qf '%{POSTTRANS}' macbook12-wifi)
        grep -Fxq 'override brcmfmac * extra/macbook12-wifi' "$selection"
        grep -Fxq 'omit_drivers+=" brcmfmac brcmfmac_wcc "' "$dracut"
        ;;
    removed)
        [[ ! -e $selection && ! -e $dracut ]]
        ;;
    *) exit 2 ;;
esac
state=$1
shift
for kernel in "$@"; do
    # BCM4350 PCI ID 14e4:43a3. Keep the Fedora vendor module in both states.
    modinfo -k "$kernel" -F alias brcmfmac | grep -i '^pci:v000014E4d000043A3'
    [[ $(modinfo -k "$kernel" -F filename brcmfmac_wcc) == */kernel/* ]]
    printf 'Verified BCM4350 PCI alias and stock WCC module for %s (%s)\n' "$kernel" "$state"
done
