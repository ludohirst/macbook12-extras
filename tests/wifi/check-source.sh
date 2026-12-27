#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
fixture=$(mktemp -d)
trap 'rm -rf -- "$fixture"' EXIT
cd "$fixture"
export fixture
src=$fixture/packages/wifi/src
dir=drivers/net/wireless/broadcom/brcm80211
release=8.0-300.fc45.x86_64
mkdir -p srpm "$src" scripts/{upstream,build} "macbook12-wifi/$dir"/{brcmfmac,include} \
    macbook12-wifi/LICENSES/{deprecated,preferred}
cp "$root"/scripts/upstream/{audio-sources,wifi}.sh scripts/upstream/
cp "$root/scripts/build/target.sh" scripts/build/
echo 'Release:        6%{?dist}' > packages/wifi/macbook12-wifi-kmod.spec

# Fake only the SRPM envelope. The tar files, extraction, patches and digests are real.
rpmkeys() { [[ $* != *--checksig* || ${bad_signature:-} != yes ]]; }
rpm() { echo "1 0 kernel-${wrong_release:-8.0-300.fc45.x86_64}"; }
rpm2cpio() { tar -C "$fixture/srpm" -cf - .; }
cpio() { tar -xf -; }
export -f rpmkeys rpm rpm2cpio cpio
cat > srpm/kernel.spec <<'SPEC'
Patch1: patch-%{patchversion}-redhat.patch
Patch999999: linux-kernel-test.patch
ApplyOptionalPatch patch-%{patchversion}-redhat.patch
ApplyOptionalPatch linux-kernel-test.patch
SPEC
touch srpm/{patch-8.0-redhat,linux-kernel-test}.patch
echo fixture > source.rpm
echo 'echo value' > "$src/cfg80211-api.sh"
echo ISC > macbook12-wifi/LICENSES/deprecated/ISC
echo GPL > macbook12-wifi/LICENSES/preferred/GPL-2.0
make_patch() {
    echo original > "macbook12-wifi/$dir/$1"
    printf '%s\n' "--- a/$dir/$1" "+++ b/$dir/$1" '@@ -1 +1 @@' '-original' '+updated'
}
make_patch brcmfmac/auth.c > "$src/0001-auth.patch"
make_patch brcmfmac/compat.c > "$src/0002-compat.patch"
make_patch include/header.h > drift.patch
tar --format=gnu --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
    --mode='u=rwX,go=rX' -cf - macbook12-wifi | xz -6 -T1 > brcmfmac.tar.xz
mkdir -p packages/audio/src macbook12-wifi/sound/hda/{codecs,common}
for file in macbook12-wifi/sound/hda/{codecs/generic,common/hda_{auto_parser,jack,local}}.h; do
    echo original > "$file"
done
tar -cJf linux-hda.tar.xz -C macbook12-wifi sound
tar -cJf srpm/linux-8.0.tar.xz --transform='s|^macbook12-wifi|linux-8.0|' macbook12-wifi
{
    printf '# driver_commit=%040d\n# linux_version=7.2.15\n# linux_sha256=%064d\n' 1 2
    printf '%064d  driver.tar.gz\n' 3
    sha256sum linux-hda.tar.xz
} > packages/audio/src/sources.lock
{
    echo "# kernel_release=$release"
    echo "# srpm_sha256=$(sha256sum source.rpm | cut -d ' ' -f1)"
    sha256sum brcmfmac.tar.xz
    (cd "$src" && sha256sum *.patch cfg80211-api.sh)
} > "$src/sources.lock"

check() {
    local expected=$1 status=0
    shift
    scripts/upstream/wifi.sh "$@" "$fixture/source.rpm" > log 2>&1 || status=$?
    if [[ $status != "$expected" ]]; then
        echo "$* returned $status (expected $expected)" >&2
        cat log >&2
        exit 1
    fi
}
bad_signature=yes check 1 prepare unsigned
wrong_release=bogus check 1 prepare mismatched
echo tampered > source.rpm
check 1 prepare wrong-srpm
echo fixture > source.rpm
check 0 prepare prepared
cmp brcmfmac.tar.xz prepared/brcmfmac.tar.xz
preview() { check "$1" preview "$release" "$2" brcmfmac.tar.xz linux-hda.tar.xz; }
check 1 preview "$release" tampered brcmfmac.tar.xz source.rpm
grep -Fq 'Audio source checksum mismatch' log
preview 0 known
test ! -s known/audio-headers.diff
test ! -s known/source.diff
test ! -e known/wifi-update.patch
printf '%s\n' '--- a/sound/hda/common/hda_jack.h' '+++ b/sound/hda/common/hda_jack.h' \
    '@@ -1 +1 @@' '-original' '+updated' > srpm/linux-kernel-test.patch
preview 0 headers
grep -Fq hda_jack.h headers/audio-headers.diff
test ! -s headers/source.diff
test ! -e headers/wifi-update.patch
cp drift.patch srpm/linux-kernel-test.patch
check 1 prepare wrong-archive

sed -i 's/^# kernel_release=.*/# kernel_release=7.3.11-300.fc45.x86_64/' "$src/sources.lock"
preview 2 drift
grep -Fq 'include/header.h' drift/source.diff
test ! -e drift/brcmfmac.tar.xz
test ! -e drift/sources.lock
mkdir candidate
cp -a packages candidate/
git -C candidate apply --check "$fixture/drift/wifi-update.patch"
git -C candidate apply "$fixture/drift/wifi-update.patch"
grep -Fxq 'Release:        7%{?dist}' candidate/packages/wifi/macbook12-wifi-kmod.spec
grep -Fxq "# kernel_release=$release" candidate/packages/wifi/src/sources.lock
cp -a scripts candidate/
candidate/scripts/upstream/wifi.sh prepare candidate "$fixture/source.rpm" >/dev/null
candidate/scripts/upstream/wifi.sh verify candidate/brcmfmac.tar.xz
: > srpm/linux-kernel-test.patch
preview 0 clean
test ! -s clean/source.diff
test ! -e clean/wifi-update.patch
test ! -e clean/brcmfmac.tar.xz
cp "$src/0001-auth.patch" srpm/patch-8.0-redhat.patch
preview 2 backport
grep -Fq 'retiring this akmod' backport/report.md
test ! -e backport/wifi-update.patch
sed 's/^+updated$/+conflict/' "$src/0001-auth.patch" > srpm/patch-8.0-redhat.patch
preview 2 conflict
grep -Fq 'Authentication patch conflicts' conflict/report.md
test ! -e conflict/wifi-update.patch
echo 'Patch3: unexpected.patch' >> srpm/kernel.spec
preview 1 unsupported
echo 'Wi-Fi extraction, source drift and upstream patch checks passed.'

mkdir -p scripts/ci containers/fedora45
cp "$root"/scripts/ci/{driver-sources,build-test-image}.sh scripts/ci/
cat > engine <<'SH'
#!/usr/bin/env bash
set -euo pipefail
if [[ $1 == build ]]; then cat >/dev/null; exit 0; fi
[[ $* == *'--cap-drop ALL'* && $* != *--privileged* ]]
for mount; do
    if [[ $mount == *:/out:rw,z ]]; then
        cp "${source_file:-brcmfmac.tar.xz}" "${mount%:/out:rw,z}/brcmfmac.tar.xz"
        exit 0
    fi
done
exit 1
SH
chmod +x engine
export CONTAINER_ENGINE="$fixture/engine"
cached=$(scripts/ci/driver-sources.sh wifi)
cmp "$cached" brcmfmac.tar.xz
test "$(CONTAINER_ENGINE=false scripts/ci/driver-sources.sh wifi)" = "$cached"
echo bad > "$cached"
if source_file=source.rpm scripts/ci/driver-sources.sh wifi > log 2>&1; then exit 1; fi
grep -Fq 'checksum mismatch' log
scripts/ci/driver-sources.sh wifi >/dev/null
cmp "$cached" brcmfmac.tar.xz
ln -sf "$fixture/brcmfmac.tar.xz" "$cached"
if scripts/ci/driver-sources.sh wifi > log 2>&1; then exit 1; fi
grep -Fq 'Unsafe wifi cache path' log
echo 'Wi-Fi archive cache checks passed.'
