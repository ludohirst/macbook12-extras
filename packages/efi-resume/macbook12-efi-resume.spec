%global tools %{_libexecdir}/macbook12-tweaks
%global units %{_prefix}/lib/systemd/system

Name:           macbook12-efi-resume
Version:        1.4
Release:        2%{?dist}
Summary:        Defer the EFI variable rescan after deep sleep on MacBook10,1
License:        MIT
Source0:        macbook12-efi-resume
Source1:        macbook12-efi-resume.service
Source2:        LICENSE
BuildArch:      noarch
Requires:       bash coreutils systemd util-linux util-linux-core

%description
Keep efivarfs frozen across S3 and thaw it in the background after resume.
Writes through efivarfs wait until the firmware variable rescan completes.

%prep
%setup -q -T -c
cp -p %{SOURCE2} .

%install
install -Dm0755 %{SOURCE0} %{buildroot}%{tools}/macbook12-efi-resume
units=%{buildroot}%{units}
install -d "$units/systemd-suspend.service.wants"
install -m 0644 %{SOURCE1} "$units/"
ln -s ../macbook12-efi-resume.service "$units/systemd-suspend.service.wants/"

%check
bash -n %{SOURCE0}

%preun
if [ "$1" = 0 ] && [ -e /run/macbook12-efi-resume.pending ]; then
    echo "EFI recovery pending. Run %{tools}/macbook12-efi-resume recover before removal." >&2
    exit 1
fi

%files
%license LICENSE
%dir %{tools}
%{tools}/macbook12-efi-resume
%{units}/macbook12-efi-resume.service
%dir %{units}/systemd-suspend.service.wants
%{units}/systemd-suspend.service.wants/macbook12-efi-resume.service

%changelog
* Mon Dec 28 2026 Ludo Hirst - 1.4-2
- Build macbook12-efi-resume independently of the other MacBook fixes.
