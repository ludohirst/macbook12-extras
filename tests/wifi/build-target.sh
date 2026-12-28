#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
src=$root/packages/wifi/src
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd -- "$work"

"$root/scripts/upstream/wifi.sh" check >/dev/null
spec=$root/packages/wifi/macbook12-wifi-kmod.spec
cmp <(awk '/^(Source|Patch)[0-9]+:/ {print $2}' "$spec" | sort) \
    <({ awk '!/^#/ {print $2}' "$src/sources.lock"; echo first-install-dracut.sh; } | sort)
if compgen -G "$src/brcmfmac*.tar.xz" >/dev/null; then
    echo 'The driver archive must be generated outside the package tree.' >&2
    exit 1
fi

header() {
    cat > cfg80211.h <<EOF
struct cfg80211_ops {
    int (*mgmt_tx)(struct wiphy *wiphy, struct wireless_dev *wdev,
                   struct cfg80211_mgmt_tx_params *params, $1);
    int (*remain_on_channel)(struct wiphy *wiphy, struct wireless_dev *wdev,
                            struct ieee80211_channel *chan, unsigned int duration,
                            $2, const u8 *rx_addr);
};
EOF
}
detect() { bash "$src/cfg80211-api.sh" cfg80211.h; }
reject() {
    if detect >log 2>&1; then
        echo 'Unexpectedly accepted an unsupported cfg80211 API' >&2
        exit 1
    fi
}
header 'u64 *cookie' 'u64 *cookie'
test "$(detect)" = pointer
header 'u64 cookie' 'u64 cookie'
test "$(detect)" = value
header 'u64 cookie' 'u64 *cookie'
reject
header 'u64 *cookie' 'u64 cookie'
reject
header 'u32 cookie' 'u32 cookie'
reject
header 'u64 cookie' 'u64 cookie'
sed -i 's/mgmt_tx)/missing)/' cfg80211.h
reject
bash "$root/tests/wifi/check-source.sh"
echo 'Wi-Fi source, patch and cfg80211 API checks passed.'
