#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/../tweaks/fixture.sh"

setup wifi-suspend
grep -Fxq 'Copyright (c) David Heinemeier Hansson' "$src/LICENSE.omarchy"
check_service macbook12-wifi-recovery \
    'ConditionPathExists=!/etc/systemd/system/macbook12-wifi-suspend.service' \
    'ConditionPathExists=!/etc/macbook12-tweaks/wifi-suspend.disabled' \
    "ExecCondition=$helpers/macbook12-wifi-suspend check" \
    "ExecStart=$helpers/macbook12-wifi-suspend pre" \
    "ExecStopPost=$helpers/macbook12-wifi-suspend post"

uname() { echo "${release:-7.2.11-300.fc45.x86_64}"; }
sleep() { :; } # Simulate timeout paths without delays.
export -f uname sleep
wifi() { PATH="$fixture/bin" /usr/bin/bash macbook12-wifi-suspend "$@"; }

address=0000:02:00.0
card=sys/bus/pci/devices/$address
driver=sys/bus/pci/drivers/brcmfmac
bus=sys/class/pci_bus/${address%:*}
state=run/macbook12-wifi-suspend.device
mkdir -p "$card/net/wlan0" "$driver" "$bus"
ln -s "$fixture/$card" "$driver/$address"
ln -s "$fixture/$driver" "$card/driver"
echo 0x14e4 > "$card/vendor"
echo 0x43a3 > "$card/device"
echo 0x106b > "$card/subsystem_vendor"
echo MacBook9,1 > "$model"
reject wifi pre
echo MacBook10,1 > "$model"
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
echo "wifi-suspend fixture checks passed."
