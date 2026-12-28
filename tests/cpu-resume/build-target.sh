#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
source "$(dirname -- "${BASH_SOURCE[0]}")/../tweaks/fixture.sh"

setup cpu-resume
cpu=$src/50-macbook12-cpu-resume.conf
grep -Fxq "ExecStartPre=$helpers/macbook12-cpu-resume pre" "$cpu"
grep -Fxq "ExecStopPost=$helpers/macbook12-cpu-resume post" "$cpu"

cpu() { PATH="$fixture/bin" /usr/bin/bash macbook12-cpu-resume "$@"; }
cpus=sys/devices/system/cpu
cpu_state=run/macbook12-cpu-resume.pending
mkdir -p "$cpus"/cpu{1..3}
echo 0-3 > "$cpus/online"
for n in 1 2 3; do echo 1 > "$cpus/cpu$n/online"; done
mask() { cat "$cpus"/cpu{1..3}/online | tr -d '\n'; }

check_skips cpu-resume cpu
[[ $(mask) == 111 && ! -e $cpu_state ]]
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
echo "cpu-resume fixture checks passed."
