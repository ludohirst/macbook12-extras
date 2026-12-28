%global kmodname macbook12-wifi
%global driverdir drivers/net/wireless/broadcom/brcm80211/brcmfmac
%global debug_package %{nil}
%global AkmodsBuildRequires elfutils-libelf-devel, gcc, kmod, make, patch

Name:           %{kmodname}-kmod
Version:        1.0
Release:        7%{?dist}
Summary:        MacBook10,1 BCM4350 rev 5 enterprise Wi-Fi fix
License:        ISC AND GPL-2.0-or-later
Source0:        brcmfmac.tar.xz
Source1:        cfg80211-api.sh
Source2:        first-install-dracut.sh
Patch0:         0001-brcmfmac-bcm4350-sha256-auth.patch
Patch1:         0002-brcmfmac-linux-7.2-cfg80211.patch
BuildRequires:  elfutils-libelf-devel, gcc, kmod, kmodtool, make, patch

%{expand:%(kmodtool --target %{_target_cpu} --kmodname %{kmodname} --akmod %{?kernels:--for-kernels "%{kernels}"})}

%description
Build brcmfmac with the BCM4350 rev 5 enterprise SHA256 authentication fix
for MacBook10,1 firmware 01-c45b39d6.

%if "%{?kernels}" == ""
%package -n %{kmodname}
Summary:        Prefer the MacBook Wi-Fi module when built for this kernel
Requires(posttrans): dracut
Provides:       %{kmodname}-kmod-common = %{version}-%{release}

%description -n %{kmodname}
Select the locally installed MacBook Wi-Fi module and load it after switch-root.
%endif

%prep
%{?kmodtool_check}
%autosetup -n %{kmodname} -N
%patch -P 0 -p1

%build
%if "%{?kernels}" != ""
# kmodtool signs and compresses for a single target per akmods build.
set -- %{kernel_versions}
if [ "$#" -ne 1 ]; then
    echo 'Build one kernel per akmods invocation.' >&2
    exit 1
fi
target=${1%___*}
devel=${1#*___}
api=$(bash "%{SOURCE1}" "$devel/include/net/cfg80211.h")
echo "Building brcmfmac for $target with $api cfg80211 cookies"
if [ "$api" = pointer ]; then
    patch --batch --fuzz=0 -p1 < "%{PATCH1}"
fi
make -C "$devel" M="$PWD/%{driverdir}" modules
modinfo -F alias %{driverdir}/brcmfmac.ko | grep -q '^pci:'
set -- $(modinfo -F vermagic %{driverdir}/brcmfmac.ko)
test "$1" = "$target"
%endif

%install
%if "%{?kernels}" == ""
install -d "%{buildroot}%{_prefix}/lib/depmod.d"
echo 'override brcmfmac * extra/%{kmodname}' > "%{buildroot}%{_prefix}/lib/depmod.d/%{kmodname}.conf"
# Keep Wi-Fi on the normal filesystem, as in Fedora's local-disk boot.
install -d "%{buildroot}%{_prefix}/lib/dracut/dracut.conf.d"
echo 'omit_drivers+=" brcmfmac brcmfmac_wcc "' > "%{buildroot}%{_prefix}/lib/dracut/dracut.conf.d/50-%{kmodname}.conf"
%{akmod_install}
%else
set -- %{kernel_versions}
install -Dm0644 %{driverdir}/brcmfmac.ko \
    "%{buildroot}%{kmodinstdir_prefix}${1%___*}%{kmodinstdir_postfix}brcmfmac.ko"
%endif

%if "%{?kernels}" == ""
%posttrans -n %{kmodname} -p /usr/bin/bash -f %{SOURCE2}
fix=wifi

%files -n %{kmodname}
%license LICENSES/preferred/GPL-2.0 LICENSES/deprecated/ISC
%{_prefix}/lib/depmod.d/%{kmodname}.conf
%{_prefix}/lib/dracut/dracut.conf.d/50-%{kmodname}.conf
%endif

%changelog
* Mon Dec 28 2026 Ludo Hirst - 1.0-7
- Remove early brcmfmac loading from the boot image on first install.

* Sun Dec 27 2026 Ludo Hirst - 1.0-6
- Generate the driver archive and licence files from the signed Fedora kernel SRPM.

* Sun Dec 27 2026 Ludo Hirst - 1.0-5
- Refresh brcmfmac and shared headers from the signed Fedora 7.3.11 SRPM.

* Sun Dec 27 2026 Ludo Hirst - 1.0-4
- Support pointer and value cfg80211 cookie callbacks in the same akmod.

* Tue Dec 22 2026 MacBook 12 Wi-Fi Project - 1.0-3
- Use the upstream submission patch with the existing Fedora 7.3.4 source.

* Thu Nov 19 2026 MacBook 12 Wi-Fi Project - 1.0-2
- Fix Wi-Fi boot loading.

* Thu Nov 19 2026 MacBook 12 Wi-Fi Project - 1.0-1
- Initial release.
