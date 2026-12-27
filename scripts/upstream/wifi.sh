#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
export LC_ALL=C
unset XZ_DEFAULTS XZ_OPT TAR_OPTIONS
trap 'exit 1' ERR  # Only a completed preview needing review returns 2.
die() { echo "$*" >&2; exit 1; }
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
source "$root/scripts/build/target.sh"
src=$root/packages/wifi/src
lock=$src/sources.lock
archive=brcmfmac.tar.xz
hda=()

# Keep the lock usable by sha256sum during the offline build. Never source it.
write_lock() {
    printf '# kernel_release=%s\n# srpm_sha256=%s\n%s  %s\n' "$1" "$2" "$3" "$archive"
    (cd "$src" && sha256sum 0001-*.patch 0002-*.patch cfg80211-api.sh)
}
kernel_release=$(sed -n 's/^# kernel_release=//p' "$lock")
srpm_sha256=$(sed -n 's/^# srpm_sha256=//p' "$lock")
source_sha256=$(awk -v name="$archive" '$2 == name {print $1}' "$lock")
valid_kernel "$kernel_release" && [[ $srpm_sha256 =~ ^[0-9a-f]{64}$ && $source_sha256 =~ ^[0-9a-f]{64}$ ]] ||
    die 'Invalid Fedora source pin.'
write_lock "$kernel_release" "$srpm_sha256" "$source_sha256" | cmp - "$lock" ||
    die 'Wi-Fi source lock does not match the package inputs.'

check_archive() {
    [[ -f $1 && ! -L $1 ]] || die 'Expected a regular Wi-Fi source archive.'
    [[ $(sha256sum < "$1") == "$source_sha256  -" ]] || die 'Wi-Fi archive checksum mismatch.'
}

case ${1:-} in
    check) echo "$source_sha256"; exit 0 ;;
    verify) check_archive "$2" ;;
    prepare) target=$kernel_release; out=$2; srpm=${3:-} ;;
    preview)
        target=$2; out=$3; baseline=$4; headers=$5; srpm=${6:-}
        valid_kernel "$target" || die 'Invalid preview kernel.'
        check_archive "$baseline"
        baseline=$(realpath -e -- "$baseline")
        files=$("$root/scripts/upstream/audio-sources.sh" headers "$headers")
        mapfile -t hda <<< "$files"
        headers=$(realpath -e -- "$headers")
        ;;
    *) die "Usage: $0 check | verify ARCHIVE | prepare OUT [SRPM] | preview KERNEL OUT BASELINE HDA [SRPM]" ;;
esac

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
dir=drivers/net/wireless/broadcom/brcm80211

extract_driver() {
    local version=${target%%-*} release=${target#*-}
    release=${release%.x86_64}
    local koji="https://kojipkgs.fedoraproject.org/packages/kernel/$version/$release/data/signed/f577861e/src"
    if [[ -z $srpm ]]; then
        srpm=$work/kernel.src.rpm
        curl -fsSL --retry 3 --proto '=https' --proto-redir '=https' \
            "$koji/kernel-$version-$release.src.rpm" -o "$srpm"
    fi
    mkdir keys
    rpmkeys --dbpath "$work/keys" --import /usr/share/distribution-gpg-keys/fedora/RPM-GPG-KEY-fedora-45-primary
    rpmkeys --dbpath "$work/keys" --define '_pkgverify_level all' --checksig "$srpm"
    local actual digest series redhat patch
    actual=$(rpm -qp --qf '%{SOURCEPACKAGE} %{EPOCHNUM} %{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}' "$srpm")
    [[ $actual == "1 0 kernel-$target" ]] || die 'Unexpected source package.'
    digest=$(sha256sum < "$srpm")
    digest=${digest%% *}
    [[ $target != "$kernel_release" || $digest == "$srpm_sha256" ]] || die 'Pinned SRPM digest changed.'

    series=$(cut -d. -f1,2 <<< "$version")
    redhat=patch-$series-redhat.patch
    rpm2cpio "$srpm" | cpio -idm --quiet --no-preserve-owner --no-absolute-filenames \
        ./kernel.spec "./linux-$version.tar.xz" "./$redhat" ./linux-kernel-test.patch
    [[ $(grep -Ec '^Patch[0-9]*:' kernel.spec) == 2 ]] &&
        diff -u <(printf '%s\n' 'patch-%{patchversion}-redhat.patch' linux-kernel-test.patch) \
            <(awk '/^Apply(Optional)?Patch / {print $2}' kernel.spec) ||
        die 'Fedora patch layout changed. Review kernel.spec before refreshing.'
    mkdir macbook12-wifi
    tar -xJf "linux-$version.tar.xz" --no-same-owner -C macbook12-wifi --strip-components=1 \
        "linux-$version/$dir/brcmfmac" "linux-$version/$dir/include" \
        "linux-$version/LICENSES/preferred/GPL-2.0" "linux-$version/LICENSES/deprecated/ISC" \
        "${hda[@]/#/linux-$version/}"
    for patch in "$redhat" linux-kernel-test.patch; do
        [[ -f $patch ]] || die "Missing Fedora patch $patch"
        if [[ -s $patch ]]; then
            git -C macbook12-wifi apply --include="$dir/brcmfmac/*" --include="$dir/include/*" \
                --include=LICENSES/preferred/GPL-2.0 --include=LICENSES/deprecated/ISC \
                "${hda[@]/#/--include=}" "$work/$patch"
        fi
    done
    if (( ${#hda[@]} )); then
        mkdir pinned-hda fedora-hda
        mv macbook12-wifi/sound fedora-hda/
        tar -xJf "$headers" --no-same-owner -C pinned-hda "${hda[@]}"
        git diff --no-index -- pinned-hda fedora-hda > "$out/audio-headers.diff" || [[ $? == 1 ]]
    fi
    tar --format=gnu --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
        --mode='u=rwX,go=rX' -cf - macbook12-wifi | xz -6 -T1 > "$archive"
    if [[ $target == "$kernel_release" ]]; then check_archive "$archive"; fi
    local hash
    hash=$(sha256sum < "$archive")
    write_lock "$target" "$digest" "${hash%% *}" > sources.lock
}

if [[ $1 == verify ]]; then
    tar -xJf "$2" --no-same-owner -C "$work"
    cd "$work"
else
    mkdir -p "$out"
    out=$(realpath "$out")
    if [[ -n $srpm ]]; then srpm=$(realpath -e -- "$srpm"); fi
    cd "$work"
    extract_driver
fi
test -s macbook12-wifi/LICENSES/preferred/GPL-2.0
test -s macbook12-wifi/LICENSES/deprecated/ISC

status=0
if [[ $1 == preview ]]; then
    mkdir pinned
    tar -xJf "$baseline" --no-same-owner -C pinned --strip-components=1
    git diff --no-index -- pinned macbook12-wifi > "$out/source.diff" || status=$?
    (( status <= 1 )) || die 'Failed to compare source trees.'
fi

result=
if git -C macbook12-wifi apply --reverse --check "$src"/0001-*.patch 2>/dev/null; then
    result='Fedora appears to contain the authentication fix. Test retiring this akmod.'
elif ! git -C macbook12-wifi apply "$src"/0001-*.patch; then
    result='Authentication patch conflicts. Check for an equivalent upstream fix before rebasing.'
elif ! git -C macbook12-wifi apply --check "$src"/0002-*.patch; then
    result='The older-kernel compatibility patch needs review.'
fi
if [[ $1 != preview ]]; then
    [[ -z $result ]] || die "$result"
    if [[ $1 == prepare ]]; then cp "$archive" "$out/"; fi
    exit 0
fi

if (( status )) && [[ -z $result ]]; then
    spec=packages/wifi/macbook12-wifi-kmod.spec
    release=$(sed -nE 's/^Release:[[:blank:]]+([0-9]+)%\{\?dist\}$/\1/p' "$root/$spec")
    [[ $release =~ ^[1-9][0-9]*$ ]] || die 'Unrecognised Wi-Fi RPM release.'
    sed -E "s/^(Release:[[:blank:]]+)$release(%\{\?dist\})$/\1$((release + 1))\2/" "$root/$spec" > next.spec
    {
        diff -u --label a/packages/wifi/src/sources.lock --label b/packages/wifi/src/sources.lock \
            "$lock" sources.lock || [[ $? == 1 ]]
        diff -u --label "a/$spec" --label "b/$spec" "$root/$spec" next.spec || [[ $? == 1 ]]
    } > "$out/wifi-update.patch"
fi
{
    echo '### Fedora Wi-Fi source preview'
    echo
    echo "Compared $kernel_release with $target. ${result:-Both local patches apply.}"
    if (( status )); then
        echo 'Review source.diff and test both kernels before updating the pin.'
        if [[ -z $result ]]; then echo 'wifi-update.patch updates the lock and RPM release.'; fi
        echo
        echo '```'
        git apply --stat "$out/source.diff"
        echo '```'
    else
        echo 'The packaged driver and shared headers are unchanged.'
    fi
    echo
    version=$(sed -n 's/^# linux_version=//p' "$root/packages/audio/src/sources.lock")
    echo "### Audio headers from Linux $version compared with Fedora $target"
    echo
    if [[ -s $out/audio-headers.diff ]]; then
        echo 'Review audio-headers.diff. The audio pin stays unchanged.'
        echo '```'
        git apply --stat "$out/audio-headers.diff"
        echo '```'
    else
        echo 'The packaged HDA headers match Fedora.'
    fi
} | tee "$out/report.md"
for file in "$out"/{audio-headers,source}.diff; do
    if [[ ! -s $file ]]; then rm -- "$file"; fi
done
if (( status )) || [[ -n $result ]]; then exit 2; fi
