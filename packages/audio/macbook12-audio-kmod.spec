%global kmodname macbook12-audio
%global debug_package %{nil}
%global AkmodsBuildRequires elfutils-libelf-devel, gcc, kmod, make

%define check_driver_conflicts() %{expand:
if [ -d /var/lib/dkms/macbook12-audio-driver ]; then
    echo "Remove the macbook12-audio-driver DKMS installation before installing %{kmodname}." >&2
    exit 1
fi
for module in /usr/lib/modules/*/updates/snd-hda-codec-cs420x.ko*; do
    if [ -e "$module" ]; then
        echo "Remove the manually installed CS420x module at $module first." >&2
        exit 1
    fi
done
}

Name:           %{kmodname}-kmod
Version:        0.1
Release:        10%{?dist}
Summary:        Replacement CS420x kernel module for the 12-inch MacBook
License:        GPL-2.0-or-later
URL:            https://github.com/leifliddy/macbook12-audio-driver
Source0:        driver.tar.gz
Source1:        linux-hda.tar.xz
Source2:        build-offline.sh

ExclusiveArch:  x86_64
BuildRequires:  elfutils-libelf-devel
BuildRequires:  gcc
BuildRequires:  kmod
BuildRequires:  kmodtool
BuildRequires:  make

# The normal build produces an akmod. akmodsbuild defines kernels when it
# rebuilds the embedded SRPM, which selects the per-kernel RPM template.
%{expand:%(kmodtool --target %{_target_cpu} --kmodname %{kmodname} --akmod %{?kernels:--for-kernels "%{kernels}"})}

%description
Build the replacement CS420x codec module for the 2016 and 2017 12-inch MacBook.

%if "%{?kernels}" == ""
%package -n %{kmodname}
Summary:        CS420x module selection and WirePlumber configuration for MacBook 12
Provides:       %{kmodname}-kmod-common = %{version}-%{release}

%description -n %{kmodname}
Prefer the packaged CS420x module and configure software volume and speaker
channel mapping in WirePlumber.
%endif

%prep
if [ "0%{?fedora}" -ne 45 ]; then
    echo "This source package targets Fedora 45 only." >&2
    exit 1
fi
%{?kmodtool_check}
%setup -q -c -T -n %{kmodname} -a 1
tar -xzf "%{SOURCE0}" --strip-components=1 --wildcards --no-wildcards-match-slash \
    'macbook12-audio-driver-*/patch_cirrus' \
    'macbook12-audio-driver-*/contrib/wireplumber/wireplumber.conf.d'
codec=sound/hda/codecs/cirrus
mv patch_cirrus "$codec"
mv "$codec/Makefile_cs420x" "$codec/Kbuild"
# Modern HDA uses the remove callback.
pcm="$codec/patch_cirrus_a1534_pcm.h"
grep -Fq '.free = cs_4208_free_explicit,' "$pcm"
sed -i 's/\.free = cs_4208_free_explicit,/\.remove = cs_4208_free_explicit,/' "$pcm"
%if "%{?kernels}" != ""
# Each target needs its own objects and final module, including in one build.
for kernel in %{kernel_versions}; do
    cp -a . "../build-${kernel%%___*}"
done
%endif

%build
%if "%{?kernels}" != ""
for kernel in %{kernel_versions}; do
    bash "%{SOURCE2}" "$PWD/../build-${kernel%%___*}" "${kernel##*___}"
done
%endif

%install
%if "%{?kernels}" == ""
install -d "%{buildroot}%{_prefix}/lib/depmod.d"
printf 'override snd-hda-codec-cs420x * extra/%s\n' '%{kmodname}' \
    > "%{buildroot}%{_prefix}/lib/depmod.d/%{kmodname}.conf"
install -D -m 0644 -t "%{buildroot}%{_datadir}/wireplumber/wireplumber.conf.d" \
    contrib/wireplumber/wireplumber.conf.d/*.conf
%{akmod_install}
%else
for kernel in %{kernel_versions}; do
    install -D -m 0644 "../build-${kernel%%___*}/sound/hda/codecs/cirrus/snd-hda-codec-cs420x.ko" \
        "%{buildroot}%{kmodinstdir_prefix}${kernel%%___*}%{kmodinstdir_postfix}snd-hda-codec-cs420x.ko"
done
%endif

%if "%{?kernels}" == ""
# The akmod subpackage exists only when kmodtool templates are expanded.
%if %{defined akmod_install}
%pre -n akmod-%{kmodname}
%check_driver_conflicts
%endif

%pre -n %{kmodname}
%check_driver_conflicts

%files -n %{kmodname}
%license LICENSES/preferred/GPL-2.0
%{_prefix}/lib/depmod.d/%{kmodname}.conf
%{_datadir}/wireplumber/wireplumber.conf.d/*.conf
%endif

%changelog
* Mon Dec 28 2026 Ludo Hirst - 0.1-10
- Update the driver for headset support and ship its WirePlumber configuration.

* Sun Dec 27 2026 Ludo Hirst - 0.1-9
- Build directly from the driver and header archives.

* Sun Dec 27 2026 Ludo Hirst - 0.1-8
- Bundle pinned audio inputs offline and document regeneration.

* Sun Nov 08 2026 MacBook 12 Audio Project - 0.1-5
- Package the plain-text README.

* Sun Nov 08 2026 MacBook 12 Audio Project - 0.1-4
- Reuse the prepared sources across compatible Fedora 45 x86_64 kernels.
- Isolate each kernel build and verify the same akmod against two kernels.

* Sun Nov 08 2026 MacBook 12 Audio Project - 0.1-3
- Verify automatic COPR submission after the Fedora 45 CI checks.

* Sun Nov 08 2026 MacBook 12 Audio Project - 0.1-2
- Build the source-carrying akmod in COPR and run the pinned compile check in CI.

* Sun Nov 08 2026 MacBook 12 Audio Project - 0.1-1
- Package the CS420x akmod for the pinned Fedora 45 kernel.
