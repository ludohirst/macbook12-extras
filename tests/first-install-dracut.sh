#!/usr/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
sed -E "s#/(run|sys|etc|boot|usr/lib/modules)/#$work/\\1/#g" scripts/build/first-install-dracut.sh > "$work/hook"
cd "$work"
kernel=7.3.11-300.fc45.x86_64
image=boot/initramfs-$kernel.img
mkdir -p bin boot usr/lib/modules/"$kernel" run/systemd/system sys/class/dmi/id etc/{macbook12-tweaks,dracut.conf.d}
echo MacBook10,1 > sys/class/dmi/id/product_name
printf '/boot/vmlinuz-%s\n' "$kernel" > default
touch calls

# Only these commands are available to the scriptlet.
systemd-detect-virt() { [[ $2 == "${skip:-}" ]]; }
grubby() { echo "$(< default)"; }
uname() { echo 7.2.11-300.fc45.x86_64; }
lsinitrd() { echo "inspect $1" >> calls; echo "$(< "$1")"; }
dracut() { echo "rebuild $*" >> calls; : > "$4"; }
export -f systemd-detect-virt grubby uname lsinitrd dracut
run() { fix=$1 PATH="$work/bin" /usr/bin/bash hook "${2:-1}"; }

wifi=usr/lib/modules/$kernel/kernel/drivers/net/wireless/brcmfmac.ko.xz
camera=usr/lib/modules/$kernel/extra/facetimehd.ko.zst
printf '%s\n' "$wifi" "$camera" > "$image"
run wifi 2
run camera 2
skip=--chroot run camera
skip=--container run wifi
touch etc/macbook12-tweaks/camera.disabled etc/dracut.conf.d/50-macbook12-wifi.conf
run camera
run wifi
rm etc/macbook12-tweaks/camera.disabled etc/dracut.conf.d/50-macbook12-wifi.conf
[[ ! -s calls ]]

run wifi
run camera
diff -u <(printf '%s\n' "inspect $work/$image" "rebuild --force --kver $kernel $work/$image" "inspect $work/$image") calls

for path in "$camera" etc/modules-load.d/facetimehd.conf; do
    echo "$path" > "$image"
    run wifi
    [[ -s $image ]]
    run camera
    [[ ! -s $image ]]
done
for module in brcmfmac-wcc brcmfmac_wcc; do
    echo "${wifi/brcmfmac/$module}" > "$image"
    run camera
    [[ -s $image ]]
    run wifi
    [[ ! -s $image ]]
done
echo 'First-install dracut checks passed.'
