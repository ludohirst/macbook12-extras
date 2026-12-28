#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
shopt -s failglob
[[ $EUID == 0 && -d /ci-output && $1 == /ci-output/mock-rpms ]]
[[ $(awk 'NR > 2 { print $1 }' /proc/net/dev) == lo: ]]
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../packages/tweaks/src"
base=/usr/libexec/macbook12-tweaks
units=/usr/lib/systemd/system
camera=/usr/lib/dracut/dracut.conf.d/90-facetimehd-late-load.conf
rpms=("$1"/*.noarch.rpm)
test "${#rpms[@]}" -eq 5
rpm -qpl "${rpms[@]}" | awk '
    /^\/usr\/libexec\/macbook12-tweaks(\/macbook12-(nvme|wifi-suspend|camera-resume|cpu-resume|efi-resume))?$/ {next}
    /^\/usr\/(lib|share)\// {next}
    {print "Unexpected payload path", $0; exit 1}
'
for file in "${rpms[@]}"; do
    rpm -qp --requires "$file" | awk '
        /^(sudo|rpm|grubby|wpa_supplicant|diffutils|grep)([[:space:]]|$)/ || /^macbook12-/ {
            print "Unexpected dependency", $0; exit 1
        }
    '
done

verify_owner() {
    local path
    for path; do
        test "$(rpm -qf --qf '%{NAME}' "$path")" = "$name"
    done
}

verify_service() {
    local unit=$units/$1.service link=$units/$2.wants/$1.service helper=$base/$3
    verify_owner "$helper" "$unit" "$link"
    [[ -x $helper && -L $link && $link -ef $unit ]]
    cmp "$helper" "$3"
    cmp "$unit" "$1.service"
    systemd-analyze verify --man=no --recursive-errors=no "$unit"
}

verify_pending() {
    local state=/run/$1 result
    [[ ! -e $state && ! -L $state ]]
    printf '%s\n' pending > "$state"
    if result=$(rpm -e "$name" 2>&1) || [[ $result != *"$2 recovery pending"* ]]; then
        echo "Expected pending recovery to block removal, got: $result" >&2
        exit 1
    fi
    rpm -V "$name"
    test -s "$state"
    rm -- "$state"
    echo "Verified pending $2 recovery prevents removal."
}

for name in macbook12-{nvme,wifi-suspend,cpu-resume,efi-resume,camera-config}; do
    dnf -y --nogpgcheck --disablerepo='*' --setopt=install_weak_deps=False install "$1/$name"-*.noarch.rpm
    rpm -V "$name"
    test ! -e /etc/macbook12-tweaks
    test "$(rpm -q --qf '%{LICENSE}' "$name")" = MIT
    expected=(LICENSE)
    if [[ $name == macbook12-wifi-suspend ]]; then expected+=(LICENSE.omarchy); fi
    mapfile -t licenses < <(rpm -q --licensefiles "$name")
    [[ ${licenses[*]##*/} == "${expected[*]}" ]]
    for path in "${licenses[@]}"; do
        verify_owner "$path"
        cmp "$path" "${path##*/}"
    done
    case $name in
        macbook12-nvme)
            verify_service macbook12-nvme multi-user.target macbook12-nvme
            ;;
        macbook12-wifi-suspend)
            verify_service macbook12-wifi-recovery systemd-suspend.service macbook12-wifi-suspend
            verify_pending macbook12-wifi-suspend.device Wi-Fi
            ;;
        macbook12-cpu-resume)
            dropin=$units/systemd-suspend.service.d/50-macbook12-cpu-resume.conf
            verify_owner "$base/$name" "$dropin"
            test -x "$base/$name"
            cmp "$base/$name" "$name"
            cmp "$dropin" "${dropin##*/}"
            systemd-analyze verify --man=no --recursive-errors=no "$units/systemd-suspend.service"
            verify_pending macbook12-cpu-resume.pending CPU
            ;;
        macbook12-efi-resume)
            verify_service "$name" systemd-suspend.service "$name"
            verify_pending macbook12-efi-resume.pending EFI
            ;;
        macbook12-camera-config)
            cmp <(printf 'fix=camera\n'; cat ../../../scripts/build/first-install-dracut.sh) \
                <(rpm -q --qf '%{POSTTRANS}' "$name")
            verify_owner "$camera"
            cmp "$camera" "${camera##*/}"
            verify_service macbook12-camera-resume systemd-suspend.service macbook12-camera-resume
            verify_pending macbook12-camera-resume.pending Camera
            ;;
    esac
    files=$(rpm -q --qf '[%{FILEMODES:perms} %{FILENAMES}\n]' "$name")
    rpm -e "$name"
    while read -r mode path; do
        [[ $mode == d* || ( ! -e $path && ! -L $path ) ]]
    done <<< "$files"
    echo "Verified independent installation and rollback of $name"
done
