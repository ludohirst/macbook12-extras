#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "$0")/../../packages/tweaks/src"
fixture=$(mktemp -d /tmp/macbook12-hardware.XXXXXXXX)
trap '/usr/bin/rm -rf -- "$fixture"' EXIT
for file in macbook12-nvme macbook12-wifi-suspend 90-facetimehd-late-load.conf; do
    sed -E "s#/(sys|etc|run)/#$fixture/\\1/#g" "$file" > "$fixture/$file"
done
cd "$fixture"
mkdir -p bin run etc/macbook12-tweaks sys/class/dmi/id
ln -s /usr/bin/{readlink,sort,rm} bin/
uname() { echo "${release:-7.2.11-300.fc45.x86_64}"; }
sleep() { :; } # Simulate timeout paths without delays.
export -f uname sleep
nvme() { PATH="$fixture/bin" /usr/bin/bash macbook12-nvme "$@"; }
wifi() { PATH="$fixture/bin" /usr/bin/bash macbook12-wifi-suspend "$@"; }
reject() {
    local status=0
    "$@" &>/dev/null || status=$?
    [[ $status == 1 ]] || { echo "Expected rejection of $*, got status $status" >&2; exit 1; }
}
camera() {
    local omit_drivers=existing remove_items=existing
    source ./90-facetimehd-late-load.conf
    if [[ $1 == enabled ]]; then
        [[ $omit_drivers == 'existing facetimehd ' && $remove_items == "existing $fixture/etc/modules-load.d/facetimehd.conf " ]]
    else
        [[ $omit_drivers == existing && $remove_items == existing ]]
    fi
}

model=sys/class/dmi/id/product_name
ssd=sys/bus/pci/devices/0000:01:00.0
address=0000:02:00.0
card=sys/bus/pci/devices/$address
driver=sys/bus/pci/drivers/brcmfmac
bus=sys/class/pci_bus/${address%:*}
state=run/macbook12-wifi-suspend.device
mkdir -p "$ssd" "$card/net/wlan0" "$driver" "$bus"
echo 0x106b > "$ssd/vendor"
echo 0x2003 > "$ssd/device"
echo 1 > "$ssd/d3cold_allowed"
ln -s "$fixture/$card" "$driver/$address"
ln -s "$fixture/$driver" "$card/driver"
echo 0x14e4 > "$card/vendor"
echo 0x43a3 > "$card/device"
echo 0x106b > "$card/subsystem_vendor"
echo MacBook9,1 > "$model"
reject nvme apply
reject wifi pre
camera disabled
echo MacBook10,1 > "$model"
camera enabled
touch etc/macbook12-tweaks/camera.disabled
camera disabled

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

echo 0xffff > "$card/subsystem_vendor"
reject wifi check
echo 0x106b > "$card/subsystem_vendor"
for kernel in 7.2.10 7.3.0-rc1; do
    release=$kernel reject wifi check
    release=$kernel wifi pre 2>/dev/null
done
wifi check
[[ ! -e $state && ! -e $driver/unbind ]]
echo invalid > "$state"
reject wifi pre
reject wifi post
[[ $(< "$state") == invalid && ! -e $driver/unbind ]]
rm "$state"
wifi pre
[[ $(< "$state") == "$address" && $(< "$driver/unbind") == "$address" ]]

# Never bind a different card at the saved address. Keep state for a retry.
rm "$card/driver"
echo 0xffff > "$card/device"
reject wifi post
[[ -s $state && ! -e $driver/bind ]]
echo 0x43a3 > "$card/device"
reject wifi post
[[ -s $state && $(< "$driver/bind") == "$address" ]]

# A bound device without an interface needs a bus-local reprobe.
ln -s "$fixture/$driver" "$card/driver"
touch "$bus/rescan"
reject wifi post
[[ -s $state && $(< "$card/remove") == 1 && $(< "$bus/rescan") == 1 ]]
touch "$card/net/wlan0/phy80211"
wifi post
test ! -e "$state"
wifi post
echo 'NVMe, Wi-Fi suspend and recovery, and camera fixture checks passed.'
