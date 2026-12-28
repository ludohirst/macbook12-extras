# SPDX-License-Identifier: MIT
# Appended to the package's bash posttrans scriptlet. Both drop-ins are
# already installed when the two packages share a transaction.
[[ $1 == 1 && -d /run/systemd/system && ! -e /run/ostree-booted ]] || exit 0
model=/sys/class/dmi/id/product_name
[[ -r $model && $(< "$model") == MacBook10,1 ]] || exit 0
if systemd-detect-virt --quiet --container || systemd-detect-virt --quiet --chroot; then
    exit 0
fi

case $fix in
    wifi)
        config=50-macbook12-wifi.conf
        pattern='/brcmfmac([-_]wcc)?\.ko(\.|[[:space:]]|$)'
        ;;
    camera)
        [[ ! -e /etc/macbook12-tweaks/camera.disabled ]] || exit 0
        config=90-facetimehd-late-load.conf
        pattern='/facetimehd\.ko(\.|[[:space:]]|$)|(^|[[:space:]/])etc/modules-load\.d/facetimehd\.conf([[:space:]]|$)'
        ;;
    *) exit 0 ;;
esac
[[ ! -e /etc/dracut.conf.d/$config && ! -L /etc/dracut.conf.d/$config ]] || exit 0

# The next boot can use a newer kernel than the one running the transaction.
if command -v grubby >/dev/null; then
    if ! default=$(grubby --default-kernel); then
        echo "macbook12: could not identify the default kernel. Check the initramfs before rebooting." >&2
        exit 0
    fi
    kernel=${default##*/vmlinuz-}
else
    kernel=$(uname -r)
fi
image=/boot/initramfs-$kernel.img
[[ $kernel =~ ^[0-9][a-zA-Z0-9._+-]*$ && -d /usr/lib/modules/$kernel &&
   -f $image && ! -L $image ]] || exit 0

if ! contents=$(lsinitrd "$image"); then
    echo "macbook12: could not inspect $image. Check it before rebooting." >&2
    exit 0
fi
[[ $contents =~ $pattern ]] || exit 0
dracut --force --kver "$kernel" "$image" ||
    echo "macbook12: could not rebuild $image. Retry with sudo dracut --force --kver $kernel before rebooting." >&2
