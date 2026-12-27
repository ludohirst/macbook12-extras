#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
unset TAR_OPTIONS XZ_DEFAULTS XZ_OPT
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
fixture=$(mktemp -d)
trap 'rm -rf -- "$fixture"' EXIT
cd "$fixture"
mkdir -p scripts/{ci,upstream} packages/audio/src
cp "$root"/scripts/ci/{driver-sources,build-test-image}.sh scripts/ci/
cp "$root/scripts/upstream/audio-sources.sh" scripts/upstream/
script=scripts/upstream/audio-sources.sh
lock=packages/audio/src/sources.lock
commit=0123456789abcdef0123456789abcdef01234567
files=(LICENSES/preferred/GPL-2.0 sound/hda/codecs/generic.h
       sound/hda/common/{hda_auto_parser,hda_jack,hda_local}.h)
for file in "${files[@]}" sound/unused; do
    mkdir -p "linux-7.2.15/${file%/*}"
    echo "$file" > "linux-7.2.15/$file"
done
tar -cJf linux.tar.xz linux-7.2.15
tar -C linux-7.2.15 --format=gnu --mtime=@0 --owner=0 --group=0 --mode=0644 \
    --numeric-owner -cf - "${files[@]}" | xz -T1 -6 > linux-hda.tar.xz
echo driver > driver.tar.gz
{
    echo "# driver_commit=$commit"
    echo '# linux_version=7.2.15'
    echo "# linux_sha256=$(sha256sum linux.tar.xz | cut -d ' ' -f1)"
    sha256sum driver.tar.gz linux-hda.tar.xz
} > "$lock"
curl() {
    local file
    case ${!#} in
        "https://codeload.github.com/leifliddy/macbook12-audio-driver/tar.gz/$commit") file=driver.tar.gz ;;
        https://cdn.kernel.org/pub/linux/kernel/v7.x/linux-7.2.15.tar.xz) file=linux.tar.xz ;;
        *) return 1 ;;
    esac
    cp "$fixture/$file" "${@: -2:1}"
}
export fixture commit
export -f curl
reject() {
    if "$script" "$@" > log 2>&1; then echo "Accepted invalid sources: $*" >&2; exit 1; fi
}
cp "$lock" original
echo 'bad' >> "$lock"
reject check
cp original "$lock"
mv linux.tar.xz valid
echo broken > linux.tar.xz
reject prepare out
grep -q 'checksum mismatch.*linux.tar.xz' log
mv valid linux.tar.xz
sed -i "s/^.*  linux-hda.tar.xz$/$(printf '%064d' 0)  linux-hda.tar.xz/" "$lock"
reject prepare out
grep -q 'checksum mismatch.*linux-hda.tar.xz' log
cp original "$lock"
test ! -e out

cat > engine <<'SH'
#!/usr/bin/env bash
set -euo pipefail
if [[ $1 == build ]]; then cat >/dev/null; exit 0; fi
[[ $* == *'--cap-drop ALL'* && $* != *--privileged* ]]
for mount; do
    if [[ $mount == *:/out:rw,z ]]; then
        exec scripts/upstream/audio-sources.sh prepare "${mount%:/out:rw,z}"
    fi
done
exit 1
SH
chmod +x engine
export CONTAINER_ENGINE="$fixture/engine"
cached=$(scripts/ci/driver-sources.sh audio)
mapfile -t archives <<< "$cached"
test "${#archives[@]}" -eq 2
cmp "${archives[0]}" driver.tar.gz
cmp "${archives[1]}" linux-hda.tar.xz
test "$(CONTAINER_ENGINE=false scripts/ci/driver-sources.sh audio)" = "$cached"
echo broken > "${archives[1]}"
if CONTAINER_ENGINE=false scripts/ci/driver-sources.sh audio > log 2>&1; then exit 1; fi
scripts/ci/driver-sources.sh audio >/dev/null
cmp "${archives[1]}" linux-hda.tar.xz
ln -sf "$fixture/driver.tar.gz" "${archives[0]}"
if scripts/ci/driver-sources.sh audio > log 2>&1; then exit 1; fi
grep -q 'Unsafe audio cache path' log
echo 'Audio source extraction, integrity and cache checks passed.'
