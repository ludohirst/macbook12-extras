%global tools %{_libexecdir}/macbook12-tweaks
%global units %{_prefix}/lib/systemd/system

Name:           macbook12-cpu-resume
Version:        1.4
Release:        2%{?dist}
Summary:        Speed up deep sleep resume on MacBook10,1
License:        MIT
Source0:        macbook12-cpu-resume
Source1:        50-macbook12-cpu-resume.conf
Source2:        LICENSE
BuildArch:      noarch
Requires:       bash coreutils systemd systemd-udev

%description
Take secondary CPUs offline before S3 and bring them back through normal
CPU hotplug after resume. Leave other sleep modes and CPU layouts alone.

%prep
%setup -q -T -c
cp -p %{SOURCE2} .

%install
install -Dm0755 %{SOURCE0} %{buildroot}%{tools}/macbook12-cpu-resume
install -Dm0644 %{SOURCE1} %{buildroot}%{units}/systemd-suspend.service.d/50-macbook12-cpu-resume.conf

%check
bash -n %{SOURCE0}

%preun
if [ "$1" = 0 ] && [ -e /run/macbook12-cpu-resume.pending ]; then
    echo "CPU recovery pending. Reboot or run %{tools}/macbook12-cpu-resume post before removal." >&2
    exit 1
fi

%files
%license LICENSE
%dir %{tools}
%{tools}/macbook12-cpu-resume
%dir %{units}/systemd-suspend.service.d
%{units}/systemd-suspend.service.d/50-macbook12-cpu-resume.conf

%changelog
* Mon Dec 28 2026 Ludo Hirst - 1.4-2
- Build macbook12-cpu-resume independently of the other MacBook fixes.
