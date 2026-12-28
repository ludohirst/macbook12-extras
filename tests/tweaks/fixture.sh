# SPDX-License-Identifier: GPL-2.0-or-later

helpers=/usr/libexec/macbook12-tweaks

setup() {
    local id=$1 file
    shift
    cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../packages/$id"
    src=$PWD/src
    diff -u <(awk '/^Source[0-9]+:/ {print $2}' "macbook12-$id.spec" | sort) \
            <(cd "$src" && printf '%s\n' * "$@" | sort)
    grep -Fxq 'Copyright (c) 2026 Ludo Hirst' "$src/LICENSE"

    fixture=$(mktemp -d /tmp/macbook12-hardware.XXXXXXXX)
    trap '/usr/bin/rm -rf -- "$fixture"' EXIT
    for file in "$src"/macbook12-* "$src"/90-*.conf; do
        [[ -f $file && $file != *.service ]] || continue
        bash -n "$file"
        sed -E "s#/(sys|etc|run)/#$fixture/\\1/#g" "$file" > "$fixture/${file##*/}"
    done
    cd "$fixture"
    mkdir -p bin run etc/macbook12-tweaks sys/class/dmi/id sys/power
    ln -s /usr/bin/{readlink,sort,rm,mv,flock} bin/
    model=sys/class/dmi/id/product_name
    echo MacBook10,1 > "$model"
    echo 's2idle [deep]' > sys/power/mem_sleep
}

check_service() {
    local unit=$src/$1.service setting
    shift
    for setting in NoNewPrivileges=yes ProtectHome=yes PrivateTmp=yes ProtectSystem=full "$@"; do
        grep -Fxq "$setting" "$unit"
    done
}

check_skips() {
    local disabled=etc/macbook12-tweaks/$1.disabled
    touch "$disabled"
    "$2" pre
    rm "$disabled"
    echo MacBook9,1 > "$model"
    "$2" pre
    echo MacBook10,1 > "$model"
    echo '[s2idle] deep' > sys/power/mem_sleep
    "$2" pre
    echo 's2idle [deep]' > sys/power/mem_sleep
}

reject() {
    local status=0
    "$@" &>/dev/null || status=$?
    [[ $status == 1 ]] || { echo "Expected rejection of $*, got status $status" >&2; exit 1; }
}
