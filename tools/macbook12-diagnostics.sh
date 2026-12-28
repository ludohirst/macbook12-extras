#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Read-only. Do not collect serials, network details, logs or the full command line.
set -euo pipefail

field() {
    local value=
    if [[ -r $1 ]]; then IFS= read -r value < "$1" || :; fi
    printf '%s' "${value:-unavailable}"
}

printf 'Model  %s\n' "$(field /sys/class/dmi/id/product_name)"
printf 'Kernel  %s\n' "$(uname -r || echo unavailable)"
printf 'Sleep modes (selected in brackets)  %s\n' "$(field /sys/power/mem_sleep)"
printf 'Online CPUs  %s\n' "$(field /sys/devices/system/cpu/online)"
if [[ -e /run/macbook12-cpu-resume.pending ]]; then echo 'CPU recovery pending'; fi
if [[ -e /run/macbook12-efi-resume.pending ]]; then echo 'EFI recovery pending'; fi
if [[ -e /run/macbook12-camera-resume.pending ]]; then echo 'Camera recovery pending'; fi
ssd=/sys/bus/pci/devices/0000:01:00.0
if [[ $(field "$ssd/vendor") == 0x106b && $(field "$ssd/device") == 0x2003 ]]; then
    printf 'Apple SSD D3cold allowed  %s\n' "$(field "$ssd/d3cold_allowed")"
fi
wifi='not detected'
for pci in /sys/bus/pci/drivers/brcmfmac/????:??:??.?; do
    if [[ $(field "$pci/vendor") == 0x14e4 && $(field "$pci/device") == 0x43a3 &&
          $(field "$pci/subsystem_vendor") == 0x106b ]]; then
        wifi=${pci##*/}
    fi
done
printf 'Apple BCM4350 bound to brcmfmac  %s\n' "$wifi"
if [[ -s /run/macbook12-wifi-suspend.device ]]; then echo 'Wi-Fi recovery pending'; fi

printf '\nInstalled MacBook and FaceTime HD RPMs\n'
if packages=$(rpm -qa '*macbook12*' '*facetimehd*' 2>/dev/null); then
    echo "${packages:-none}"
else
    echo 'RPM query unavailable'
fi

# modinfo resolves files for the running kernel. A loaded module can differ.
printf '\nKernel modules\n'
for module in snd-hda-codec-cs420x brcmfmac facetimehd; do
    loaded='not seen'
    if [[ -d /sys/module/${module//-/_} ]]; then loaded=present; fi
    path=$(modinfo -F filename "$module" 2>/dev/null || :)
    version=$(modinfo -F version "$module" 2>/dev/null || :)
    printf '%s  runtime=%s  on disk=%s%s\n' "$module" "$loaded" "${path:-unavailable}" "${version:+ ($version)}"
done

printf '\nLocal configuration files present\n'
found=no
for path in /etc/macbook12-tweaks/{nvme,camera,cpu-resume,efi-resume,wifi-suspend}.disabled \
    /etc/systemd/system/{nvme-disable-d3cold,macbook12-nvme,macbook12-wifi-suspend,macbook12-wifi-recovery}.service \
    /etc/dracut.conf.d/90-facetimehd-late-load.conf /etc/NetworkManager/conf.d/95-eduroam-wpa-supplicant.conf; do
    if [[ -e $path || -L $path ]]; then
        echo "$path"
        found=yes
    fi
done
if [[ $found == no ]]; then echo none; fi
