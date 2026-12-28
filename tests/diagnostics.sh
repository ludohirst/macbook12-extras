#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
sed -E "s#/(sys|etc|run)/#$work/\1/#g" tools/macbook12-diagnostics.sh > "$work/check"
cd "$work"
mkdir bin
uname() { echo 7.2.11-test; }
export -f uname
out=$(PATH="$work/bin" /usr/bin/bash check)
grep -Fxq 'Model  unavailable' <<< "$out"
grep -Fxq 'RPM query unavailable' <<< "$out"
grep -Fxq 'brcmfmac  runtime=not seen  on disk=unavailable' <<< "$out"

ssd=sys/bus/pci/devices/0000:01:00.0
wifi=sys/bus/pci/drivers/brcmfmac/0000:02:00.0
mkdir -p "$ssd" "$wifi" sys/{class/dmi/id,module/snd_hda_codec_cs420x,power} \
    run etc/{macbook12-tweaks,systemd/system}
echo MacBook10,1 > sys/class/dmi/id/product_name
echo '[s2idle] deep' > sys/power/mem_sleep
echo 0x106b > "$ssd/vendor"
echo 0x2003 > "$ssd/device"
echo 0 > "$ssd/d3cold_allowed"
echo 0x14e4 > "$wifi/vendor"
echo 0x43a3 > "$wifi/device"
echo 0x106b > "$wifi/subsystem_vendor"
touch etc/macbook12-tweaks/camera.disabled etc/systemd/system/nvme-disable-d3cold.service
mkdir -p sys/devices/system/cpu
echo 0-3 > sys/devices/system/cpu/online
touch etc/macbook12-tweaks/{cpu,efi}-resume.disabled run/macbook12-{cpu,efi,camera}-resume.pending
echo pending > run/macbook12-wifi-suspend.device
rpm() { [[ $1 == -qa ]] && echo macbook12-nvme-1.2; }
modinfo() {
    [[ $1 == -F && $3 == brcmfmac ]] || return 1
    case $2 in filename) echo /extra/brcmfmac.ko ;; version) echo 1.0 ;; esac
}
export -f rpm modinfo
out=$(PATH="$work/bin" /usr/bin/bash check)
for expected in 'Model  MacBook10,1' '[s2idle] deep' 'Apple SSD D3cold allowed  0' \
    'bound to brcmfmac  0000:02:00.0' 'Wi-Fi recovery pending' 'macbook12-nvme-1.2' \
    'snd-hda-codec-cs420x  runtime=present' 'brcmfmac  runtime=not seen  on disk=/extra/brcmfmac.ko (1.0)' \
    'Online CPUs  0-3' 'CPU recovery pending' 'EFI recovery pending' 'Camera recovery pending' \
    'cpu-resume.disabled' 'efi-resume.disabled' 'camera.disabled' 'nvme-disable-d3cold.service'; do
    grep -Fq "$expected" <<< "$out"
done
echo 'Read-only diagnostic checks passed.'
