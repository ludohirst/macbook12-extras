#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/../tweaks/fixture.sh"

setup camera-config first-install-dracut.sh
check_service macbook12-camera-resume \
    Before=systemd-suspend.service StopWhenUnneeded=yes RefuseManualStart=yes \
    'RemainAfterExit=yes' \
    "ExecStart=$helpers/macbook12-camera-resume pre" \
    "ExecStopPost=$helpers/macbook12-camera-resume post"

camera() {
    local omit_drivers=existing remove_items=existing
    source ./90-facetimehd-late-load.conf
    if [[ $1 == enabled ]]; then
        [[ $omit_drivers == 'existing facetimehd ' && $remove_items == "existing $fixture/etc/modules-load.d/facetimehd.conf " ]]
    else
        [[ $omit_drivers == existing && $remove_items == existing ]]
    fi
}

echo MacBook9,1 > "$model"
camera disabled
echo MacBook10,1 > "$model"
camera enabled
touch etc/macbook12-tweaks/camera.disabled
camera disabled
rm etc/macbook12-tweaks/camera.disabled

cam() { PATH="$fixture/bin" /usr/bin/bash macbook12-camera-resume "$@"; }
cam_state=run/macbook12-camera-resume.pending
module=sys/module/facetimehd
binding=sys/bus/pci/drivers/facetimehd/0000:03:00.0
mkdir -p "$module" "${binding%/*}"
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

check_skips camera cam
[[ ! -e $cam_state && ! -e calls ]]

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
echo "camera-config fixture checks passed."
