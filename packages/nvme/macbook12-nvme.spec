%global tools %{_libexecdir}/macbook12-tweaks
%global units %{_prefix}/lib/systemd/system

Name:           macbook12-nvme
Version:        1.4
Release:        2%{?dist}
Summary:        Disable D3cold for the MacBook10,1 Apple SSD
License:        MIT
Source0:        macbook12-nvme
Source1:        macbook12-nvme.service
Source2:        LICENSE
BuildArch:      noarch
Requires:       bash systemd

%description
Disable D3cold at boot only for the matching Apple SSD on MacBook10,1.

%prep
%setup -q -T -c
cp -p %{SOURCE2} .

%install
install -Dm0755 %{SOURCE0} %{buildroot}%{tools}/macbook12-nvme
units=%{buildroot}%{units}
install -d "$units/multi-user.target.wants"
install -m 0644 %{SOURCE1} "$units/"
ln -s ../macbook12-nvme.service "$units/multi-user.target.wants/"

%check
bash -n %{SOURCE0}

%files
%license LICENSE
%dir %{tools}
%{tools}/macbook12-nvme
%{units}/macbook12-nvme.service
%{units}/multi-user.target.wants/macbook12-nvme.service

%changelog
* Mon Dec 28 2026 Ludo Hirst - 1.4-2
- Build macbook12-nvme independently of the other MacBook fixes.
