#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
check="$repo/scripts/build/kernel-cache.sh"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
targets="$work/kernels.txt"
cache="$work/rpms"
first=7.2.11-300.fc45.x86_64
second=7.3.11-300.fc45.x86_64
printf '%s\n' "$first" "$second" > "$targets"
export CALLS="$work/calls" PATH="$work:$PATH"

# Fixture file contents represent the RPM metadata returned by rpm -qp.
cat > "$work/curl" <<'CURL'
#!/usr/bin/env bash
set -euo pipefail
url=${@: -3:1}
[[ $url == https://kojipkgs.fedoraproject.org/packages/kernel/*/data/signed/f577861e/x86_64/*.rpm ]]
[[ ${@: -2:1} == -o ]]
echo download >> "$CALLS"
file=${url##*/}
printf '0 %s\n' "${file%.rpm}" > "${!#}"
CURL
cat > "$work/rpmkeys" <<'KEYS'
#!/usr/bin/env bash
set -euo pipefail
[[ $1 == --dbpath ]]
if [[ $3 == --import ]]; then
    [[ $4 == /usr/share/distribution-gpg-keys/fedora/RPM-GPG-KEY-fedora-45-primary ]]
    [[ ! -e $2/key ]]
    touch "$2/key"
else
    [[ -f $2/key && $3 == --define && $4 == '_pkgverify_level all' && $5 == --checksig ]]
    echo signature >> "$CALLS"
    [[ ${BAD_SIGNATURE:-} != yes ]]
fi
KEYS
cat > "$work/rpm" <<'RPM'
#!/usr/bin/env bash
set -euo pipefail
[[ $1 == -qp && $2 == --qf && $3 == '%{EPOCHNUM} %{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}' ]]
cat "$4"
RPM
chmod +x "$work"/{curl,rpmkeys,rpm}

reject() {
    if "$check" "$1" "$targets" "$cache" > "$work/log" 2>&1; then
        echo "Unexpectedly accepted invalid kernel cache: $2" >&2
        exit 1
    fi
    grep -Fq "$2" "$work/log" || { cat "$work/log" >&2; exit 1; }
}

BAD_SIGNATURE=yes reject fetch 'Signature verification failed'
test -z "$(ls -A "$cache")"
: > "$CALLS"
"$check" fetch "$targets" "$cache"
"$check" verify "$targets" "$cache"
"$check" fetch "$targets" "$cache"
test "$(grep -c download "$CALLS")" -eq 10
test "$(grep -c signature "$CALLS")" -eq 30

BAD_SIGNATURE=yes reject verify 'Signature verification failed'
touch "$cache/.extra"
reject verify 'Unexpected files'
rm "$cache/.extra"
rpm="$cache/kernel-devel-$first.rpm"
mv "$rpm" "$work/original"
reject verify 'Missing or unsafe RPM'
ln -s "$work/original" "$rpm"
reject verify 'Missing or unsafe RPM'
reject fetch 'Missing or unsafe RPM'
rm "$rpm"
cp "$cache/kernel-devel-$second.rpm" "$rpm"
reject verify 'Expected 0 kernel-devel'
printf '1 kernel-devel-%s\n' "$first" > "$rpm"
reject verify 'Expected 0 kernel-devel'

printf '%s\n' "$first" "$first" > "$targets"
reject verify 'two distinct kernels'
printf '%s\n' "$first" 7.3.11-300.fc45.aarch64 > "$targets"
reject fetch 'Invalid Fedora 45 x86_64 kernel'
test "$(grep -c download "$CALLS")" -eq 10
printf 'Kernel cache regression checks passed.\n'
