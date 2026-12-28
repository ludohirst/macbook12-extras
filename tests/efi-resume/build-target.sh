#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/../tweaks/fixture.sh"

setup efi-resume
check_service macbook12-efi-resume \
    Before=systemd-suspend.service StopWhenUnneeded=yes RefuseManualStart=yes \
    'Type=exec' \
    'ExecStart=/usr/bin/sleep 30' \
    "ExecStartPre=$helpers/macbook12-efi-resume pre" \
    "ExecStop=-$helpers/macbook12-efi-resume post" \
    "ExecStopPost=$helpers/macbook12-efi-resume post"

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

check_skips efi-resume efi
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
echo "efi-resume fixture checks passed."
