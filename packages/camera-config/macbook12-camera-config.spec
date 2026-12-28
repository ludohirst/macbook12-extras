%global tools %{_libexecdir}/macbook12-tweaks
%global units %{_prefix}/lib/systemd/system

Name:           macbook12-camera-config
Version:        1.4
Release:        2%{?dist}
Summary:        Defer FaceTime HD initialisation at boot and resume on MacBook10,1
License:        MIT
Source0:        macbook12-camera-resume
Source1:        macbook12-camera-resume.service
Source2:        LICENSE
Source3:        90-facetimehd-late-load.conf
Source4:        first-install-dracut.sh
BuildArch:      noarch
Requires:       bash coreutils dracut kmod systemd

%description
Omit the camera driver and its load request from newly generated boot images.
Unload an idle FaceTime HD driver before deep sleep and reload it in the
background after resume.
The driver and firmware are supplied separately.

%prep
%setup -q -T -c
cp -p %{SOURCE2} .

%install
install -Dm0755 %{SOURCE0} %{buildroot}%{tools}/macbook12-camera-resume
units=%{buildroot}%{units}
install -d "$units/systemd-suspend.service.wants"
install -m 0644 %{SOURCE1} "$units/"
ln -s ../macbook12-camera-resume.service "$units/systemd-suspend.service.wants/"
install -Dm0644 %{SOURCE3} %{buildroot}%{_prefix}/lib/dracut/dracut.conf.d/90-facetimehd-late-load.conf

%check
bash -n %{SOURCE0}
bash -n %{SOURCE3}

%posttrans -p /usr/bin/bash -f %{SOURCE4}
fix=camera

%preun
if [ "$1" = 0 ] && [ -e /run/macbook12-camera-resume.pending ]; then
    echo "Camera recovery pending. Reboot or run %{tools}/macbook12-camera-resume post before removal." >&2
    exit 1
fi

%files
%license LICENSE
%{_prefix}/lib/dracut/dracut.conf.d/90-facetimehd-late-load.conf
%dir %{tools}
%{tools}/macbook12-camera-resume
%{units}/macbook12-camera-resume.service
%dir %{units}/systemd-suspend.service.wants
%{units}/systemd-suspend.service.wants/macbook12-camera-resume.service

%changelog
* Mon Dec 28 2026 Ludo Hirst - 1.4-2
- Build macbook12-camera-config independently of the other MacBook fixes.
