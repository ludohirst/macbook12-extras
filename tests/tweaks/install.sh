# SPDX-License-Identifier: GPL-2.0-or-later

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

install_tweak() {
    shopt -s failglob
    [[ $EUID == 0 && -d /ci-output && $1 == /ci-output/mock-rpms ]]
    [[ $(awk 'NR > 2 { print $1 }' /proc/net/dev) == lo: ]]
    cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../packages/$PACKAGE_ID/src"
    base=/usr/libexec/macbook12-tweaks
    units=/usr/lib/systemd/system
    local rpms
    name=macbook12-$PACKAGE_ID
    rpms=("$1"/*.noarch.rpm)
    test "${#rpms[@]}" -eq 1
    test "$(rpm -qp --qf '%{NAME}' "${rpms[0]}")" = "$name"
    rpm -qpl "${rpms[0]}" | awk '
        /^\/usr\/libexec\/macbook12-tweaks(\/macbook12-(nvme|wifi-suspend|camera-resume|cpu-resume|efi-resume))?$/ {next}
        /^\/usr\/(lib|share)\// {next}
        {print "Unexpected payload path", $0; exit 1}
    '
    rpm -qp --requires "${rpms[0]}" | awk '
        /^(sudo|rpm|grubby|wpa_supplicant|diffutils|grep)([[:space:]]|$)/ || /^macbook12-/ {
            print "Unexpected dependency", $0; exit 1
        }
    '
    dnf -y --nogpgcheck --disablerepo='*' --setopt=install_weak_deps=False install "${rpms[0]}"
    rpm -V "$name"
    test ! -e /etc/macbook12-tweaks
    test "$(rpm -q --qf '%{LICENSE}' "$name")" = MIT
    shift
    local expected=(LICENSE "$@") licenses path
    mapfile -t licenses < <(rpm -q --licensefiles "$name")
    [[ ${licenses[*]##*/} == "${expected[*]}" ]]
    for path in "${licenses[@]}"; do
        verify_owner "$path"
        cmp "$path" "${path##*/}"
    done
}

remove_tweak() {
    local files mode path
    files=$(rpm -q --qf '[%{FILEMODES:perms} %{FILENAMES}\n]' "$name")
    rpm -e "$name"
    while read -r mode path; do
        [[ $mode == d* || ( ! -e $path && ! -L $path ) ]]
    done <<< "$files"
    echo "Verified independent installation and rollback of $name"
}
