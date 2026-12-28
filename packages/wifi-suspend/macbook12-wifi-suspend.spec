%global tools %{_libexecdir}/macbook12-tweaks
%global units %{_prefix}/lib/systemd/system

Name:           macbook12-wifi-suspend
Version:        1.4
Release:        2%{?dist}
Summary:        Apple BCM4350 suspend and resume recovery
License:        MIT
Source0:        macbook12-wifi-suspend
Source1:        macbook12-wifi-recovery.service
Source2:        LICENSE
Source3:        LICENSE.omarchy
BuildArch:      noarch
Requires:       bash coreutils systemd

%description
Detach and rebind the MacBook10,1 Apple BCM4350 around suspend on supported
kernels. This package can be installed independently of the Wi-Fi akmod.

%prep
%setup -q -T -c
cp -p %{SOURCE2} %{SOURCE3} .

%install
install -Dm0755 %{SOURCE0} %{buildroot}%{tools}/macbook12-wifi-suspend
units=%{buildroot}%{units}
install -d "$units/systemd-suspend.service.wants"
install -m 0644 %{SOURCE1} "$units/"
ln -s ../macbook12-wifi-recovery.service "$units/systemd-suspend.service.wants/"

%check
bash -n %{SOURCE0}

%preun
# A failed wake still needs the recovery helper. Never detach a device here.
if [ "$1" = 0 ] && [ -s /run/macbook12-wifi-suspend.device ]; then
    echo "Wi-Fi recovery pending. Reboot or run %{tools}/macbook12-wifi-suspend post before removal." >&2
    exit 1
fi

%files
%license LICENSE
%license LICENSE.omarchy
%dir %{tools}
%{tools}/macbook12-wifi-suspend
%{units}/macbook12-wifi-recovery.service
%dir %{units}/systemd-suspend.service.wants
%{units}/systemd-suspend.service.wants/macbook12-wifi-recovery.service

%changelog
* Mon Dec 28 2026 Ludo Hirst - 1.4-2
- Build macbook12-wifi-suspend independently of the other MacBook fixes.
