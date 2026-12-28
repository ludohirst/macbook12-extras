#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd -- "$(dirname -- "$0")/../../packages/tweaks/src"
fixture=$(mktemp -d /tmp/macbook12-hardware.XXXXXXXX)
trap '/usr/bin/rm -rf -- "$fixture"' EXIT
for file in macbook12-{nvme,wifi-suspend,cpu-resume,camera-resume,efi-resume} 90-facetimehd-late-load.conf; do
    sed -E "s#/(sys|etc|run)/#$fixture/\\1/#g" "$file" > "$fixture/$file"
done
cd "$fixture"
mkdir -p bin run etc/macbook12-tweaks sys/class/dmi/id
ln -s /usr/bin/{readlink,sort,rm,mv,flock} bin/
uname() { echo "${release:-7.2.11-300.fc45.x86_64}"; }
sleep() { :; } # Simulate timeout paths without delays.
export -f uname sleep
nvme() { PATH="$fixture/bin" /usr/bin/bash macbook12-nvme "$@"; }
wifi() { PATH="$fixture/bin" /usr/bin/bash macbook12-wifi-suspend "$@"; }
cpu() { PATH="$fixture/bin" /usr/bin/bash macbook12-cpu-resume "$@"; }
cam() { PATH="$fixture/bin" /usr/bin/bash macbook12-camera-resume "$@"; }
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
rm etc/macbook12-tweaks/camera.disabled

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

cpus=sys/devices/system/cpu
cpu_state=run/macbook12-cpu-resume.pending
cam_state=run/macbook12-camera-resume.pending
module=sys/module/facetimehd
binding=sys/bus/pci/drivers/facetimehd/0000:03:00.0
mkdir -p sys/power "$cpus"/cpu{1..3} "$module" "${binding%/*}"
echo 0-3 > "$cpus/online"
for n in 1 2 3; do echo 1 > "$cpus/cpu$n/online"; done
mask() { cat "$cpus"/cpu{1..3}/online | tr -d '\n'; }

# The fake driver binding disappears along with the module.
ln -s "$fixture/$module" "$binding"
echo 0 > "$module/refcnt"
touch facetimehd.ko
modinfo() { [[ $* == '-F filename facetimehd' ]] && echo "$PWD/facetimehd.ko"; }
rmmod() {
    echo "rmmod $*" >> calls
    [[ $* == facetimehd && ! -e busy ]] && mv sys/module/facetimehd unloaded
}
modprobe() {
    echo "modprobe $*" >> calls
    [[ $* == facetimehd && ! -e fail ]] && mv unloaded sys/module/facetimehd
}
export -f modinfo rmmod modprobe

echo 's2idle [deep]' > sys/power/mem_sleep
touch etc/macbook12-tweaks/{cpu-resume,camera}.disabled
cpu pre
cam pre
rm etc/macbook12-tweaks/{cpu-resume,camera}.disabled
echo MacBook9,1 > "$model"
cpu pre
cam pre
echo MacBook10,1 > "$model"
echo '[s2idle] deep' > sys/power/mem_sleep
cpu pre
cam pre
[[ $(mask) == 111 && ! -e $cpu_state && ! -e $cam_state && ! -e calls ]]
echo 's2idle [deep]' > sys/power/mem_sleep
echo 0-2 > "$cpus/online"
echo 0 > "$cpus/cpu3/online"
cpu pre
cpu post
[[ $(mask) == 110 && ! -e $cpu_state ]]
echo 0-3 > "$cpus/online"
echo 1 > "$cpus/cpu3/online"

fail_cpu2() {
    local path=$cpus/cpu2/online
    mv "$path" saved
    mkdir "$path" # Fail writes even when tested as root.
    reject cpu "$1"
    rmdir "$path"
    mv saved "$path"
}

# Failure partway through suspend must leave enough state for ExecStopPost.
fail_cpu2 pre
[[ -e $cpu_state && $(< "$cpus/cpu3/online") == 0 ]]
cpu post
[[ $(mask) == 111 && ! -e $cpu_state ]]
cpu pre
[[ $(mask) == 000 && -e $cpu_state ]]
reject cpu pre
fail_cpu2 post
[[ -e $cpu_state && $(< "$cpus/cpu3/online") == 1 ]]
cpu post
[[ $(mask) == 111 && ! -e $cpu_state ]]

# Do not load an absent camera or unload one that is busy or cannot reload.
mv "$module" unloaded
cam pre
cam post
mv unloaded "$module"
echo 1 > "$module/refcnt"
cam pre
echo 0 > "$module/refcnt"
rm facetimehd.ko
cam pre
[[ ! -e calls && ! -e $cam_state ]]
touch facetimehd.ko busy
cam pre
cam post
[[ $(< calls) == 'rmmod facetimehd' && ! -e $cam_state && -d $module ]]
rm busy calls
cam pre
[[ -e $cam_state && ! -d $module ]]
cam pre
touch fail
reject cam post
[[ -e $cam_state && ! -d $module ]]
rm fail
cam post
cam post
[[ ! -e $cam_state && -d $module ]]
diff -u <(printf '%s facetimehd\n' rmmod modprobe modprobe) calls

# A successful modprobe alone does not guarantee a bound camera.
rm calls
cam pre
mv "$binding" saved
reject cam post
[[ -e $cam_state && -d $module ]]
mv saved "$binding"
cam pre
cam post
[[ ! -e $cam_state && -d $module ]]
diff -u <(printf '%s facetimehd\n' rmmod modprobe) calls

efi_state=run/macbook12-efi-resume.pending
efi() { PATH="$fixture/bin" INVOCATION_ID=${owner:-11111111111111111111111111111111} /usr/bin/bash macbook12-efi-resume "$@"; }
findmnt() {
    [[ $* == "-rn -M $PWD/sys/firmware/efi/efivars -t efivarfs -o "* && ! -e absent ]] || return 1
    if [[ ${!#} == MAJ:MIN ]]; then
        echo "${efi_device:-0:33}"
    else
        echo "0:33 / ${options:-rw,nosuid,nodev,noexec,relatime rw}"
    fi
}
fsfreeze() {
    [[ $2 == "$PWD/sys/firmware/efi/efivars" ]] || return 1
    echo "$1" >> efi-calls
    case $1 in
        -f) [[ ! -e held ]] && echo ours > held ;;
        -u) [[ ! -e fail && -e held ]] && rm held ;;
        *) return 1 ;;
    esac
}
export -f fsfreeze findmnt
touch etc/macbook12-tweaks/efi-resume.disabled
efi pre
rm etc/macbook12-tweaks/efi-resume.disabled
echo MacBook9,1 > "$model"
efi pre
echo MacBook10,1 > "$model"
echo '[s2idle] deep' > sys/power/mem_sleep
efi pre
echo 's2idle [deep]' > sys/power/mem_sleep
touch absent
efi pre
rm absent
options='ro rw' efi pre
options='rw ro' efi pre
efi post
[[ ! -e efi-calls && ! -e $efi_state ]]

# Never release a pre-existing freeze, even when systemd calls ExecStopPost.
echo other > held
efi pre
efi post
[[ $(< held) == other && $(< efi-calls) == -f && ! -e $efi_state ]]
rm held efi-calls
efi pre
reject efi pre
owner=22222222222222222222222222222222 reject efi post
efi_device=0:34 reject efi post
[[ $(< efi-calls) == -f && -s $efi_state ]]
touch fail
reject efi post
[[ -e held && -s $efi_state ]]
rm fail
efi post
efi post
[[ ! -e held && ! -e $efi_state ]]
diff -u <(printf '%s\n' -f -u -u) efi-calls

efi pre
touch etc/macbook12-tweaks/efi-resume.disabled
owner=22222222222222222222222222222222 efi recover
[[ ! -e held && ! -e $efi_state ]]
echo 'NVMe, Wi-Fi, CPU, camera and EFI fixture checks passed.'
