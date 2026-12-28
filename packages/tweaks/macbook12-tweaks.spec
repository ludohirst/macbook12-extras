%global tools %{_libexecdir}/macbook12-tweaks
%global units %{_prefix}/lib/systemd/system

Name:           macbook12-tweaks
Version:        1.4
Release:        1%{?dist}
Summary:        Independent hardware fixes for MacBook10,1
License:        MIT
Source0:        macbook12-nvme
Source1:        macbook12-nvme.service
Source2:        macbook12-wifi-suspend
Source3:        macbook12-wifi-recovery.service
Source4:        90-facetimehd-late-load.conf
Source5:        LICENSE
Source6:        LICENSE.omarchy
Source7:        first-install-dracut.sh
Source8:        macbook12-cpu-resume
Source9:        50-macbook12-cpu-resume.conf
Source10:       macbook12-camera-resume
Source11:       macbook12-camera-resume.service
Source12:       macbook12-efi-resume
Source13:       macbook12-efi-resume.service
BuildArch:      noarch

%description
Independent NVMe, Wi-Fi, CPU, EFI and camera fixes for MacBook10,1.

%package -n macbook12-nvme
Summary:        Disable D3cold for the MacBook10,1 Apple SSD
Requires:       bash systemd

%description -n macbook12-nvme
Disable D3cold at boot only for the matching Apple SSD on MacBook10,1.

%package -n macbook12-camera-config
Summary:        Defer FaceTime HD initialisation at boot and resume on MacBook10,1
Requires:       bash coreutils dracut kmod systemd

%description -n macbook12-camera-config
Omit the camera driver and its load request from newly generated boot images.
Unload an idle FaceTime HD driver before deep sleep and reload it in the
background after resume.
The driver and firmware are supplied separately.

%package -n macbook12-cpu-resume
Summary:        Speed up deep sleep resume on MacBook10,1
Requires:       bash coreutils systemd systemd-udev

%description -n macbook12-cpu-resume
Take secondary CPUs offline before S3 and bring them back through normal
CPU hotplug after resume. Leave other sleep modes and CPU layouts alone.

%package -n macbook12-efi-resume
Summary:        Defer the EFI variable rescan after deep sleep on MacBook10,1
Requires:       bash coreutils systemd util-linux util-linux-core

%description -n macbook12-efi-resume
Keep efivarfs frozen across S3 and thaw it in the background after resume.
Writes through efivarfs wait until the firmware variable rescan completes.

%package -n macbook12-wifi-suspend
Summary:        Apple BCM4350 suspend and resume recovery
Requires:       bash coreutils systemd

%description -n macbook12-wifi-suspend
Detach and rebind the MacBook10,1 Apple BCM4350 around suspend on supported
kernels. This package can be installed independently of the Wi-Fi akmod.

%prep
%setup -q -T -c
cp -p %{SOURCE5} %{SOURCE6} .

%install
install -d %{buildroot}%{tools}
install -m 0755 %{SOURCE0} %{SOURCE2} %{SOURCE8} %{SOURCE10} %{SOURCE12} %{buildroot}%{tools}/
install -Dm0644 %{SOURCE4} \
    %{buildroot}%{_prefix}/lib/dracut/dracut.conf.d/90-facetimehd-late-load.conf

# Static dependencies belong to the RPM and disappear with it.
units=%{buildroot}%{units}
install -d "$units/multi-user.target.wants" "$units/systemd-suspend.service.wants"
install -m 0644 %{SOURCE1} %{SOURCE3} %{SOURCE11} %{SOURCE13} "$units/"
install -Dm0644 %{SOURCE9} "$units/systemd-suspend.service.d/50-macbook12-cpu-resume.conf"
ln -s ../macbook12-nvme.service "$units/multi-user.target.wants/"
ln -s ../macbook12-wifi-recovery.service "$units/systemd-suspend.service.wants/"
ln -s ../macbook12-camera-resume.service "$units/systemd-suspend.service.wants/"
ln -s ../macbook12-efi-resume.service "$units/systemd-suspend.service.wants/"

%check
for script in %{SOURCE0} %{SOURCE2} %{SOURCE4} %{SOURCE8} %{SOURCE10} %{SOURCE12}; do
    bash -n "$script"
done

%posttrans -n macbook12-camera-config -p /usr/bin/bash -f %{SOURCE7}
fix=camera

%preun -n macbook12-cpu-resume
if [ "$1" = 0 ] && [ -e /run/macbook12-cpu-resume.pending ]; then
    echo "CPU recovery pending. Reboot or run %{tools}/macbook12-cpu-resume post before removal." >&2
    exit 1
fi

%preun -n macbook12-efi-resume
if [ "$1" = 0 ] && [ -e /run/macbook12-efi-resume.pending ]; then
    echo "EFI recovery pending. Run %{tools}/macbook12-efi-resume recover before removal." >&2
    exit 1
fi

%preun -n macbook12-camera-config
if [ "$1" = 0 ] && [ -e /run/macbook12-camera-resume.pending ]; then
    echo "Camera recovery pending. Reboot or run %{tools}/macbook12-camera-resume post before removal." >&2
    exit 1
fi

%preun -n macbook12-wifi-suspend
# A failed wake still needs the recovery helper. Never detach a device here.
if [ "$1" = 0 ] && [ -s /run/macbook12-wifi-suspend.device ]; then
    echo "Wi-Fi recovery pending. Reboot or run %{tools}/macbook12-wifi-suspend post before removal." >&2
    exit 1
fi

%files -n macbook12-nvme
%license LICENSE
%dir %{tools}
%{tools}/macbook12-nvme
%{units}/macbook12-nvme.service
%{units}/multi-user.target.wants/macbook12-nvme.service

%files -n macbook12-camera-config
%license LICENSE
%{_prefix}/lib/dracut/dracut.conf.d/90-facetimehd-late-load.conf
%dir %{tools}
%{tools}/macbook12-camera-resume
%{units}/macbook12-camera-resume.service
%dir %{units}/systemd-suspend.service.wants
%{units}/systemd-suspend.service.wants/macbook12-camera-resume.service

%files -n macbook12-cpu-resume
%license LICENSE
%dir %{tools}
%{tools}/macbook12-cpu-resume
%dir %{units}/systemd-suspend.service.d
%{units}/systemd-suspend.service.d/50-macbook12-cpu-resume.conf

%files -n macbook12-efi-resume
%license LICENSE
%dir %{tools}
%{tools}/macbook12-efi-resume
%{units}/macbook12-efi-resume.service
%dir %{units}/systemd-suspend.service.wants
%{units}/systemd-suspend.service.wants/macbook12-efi-resume.service

%files -n macbook12-wifi-suspend
%license LICENSE
%license LICENSE.omarchy
%dir %{tools}
%{tools}/macbook12-wifi-suspend
%{units}/macbook12-wifi-recovery.service
%dir %{units}/systemd-suspend.service.wants
%{units}/systemd-suspend.service.wants/macbook12-wifi-recovery.service

%changelog
* Mon Dec 28 2026 Ludo Hirst - 1.4-1
- Add an optional background EFI variable rescan after deep sleep.

* Mon Dec 28 2026 Ludo Hirst - 1.3-1
- Restore secondary CPUs after deep sleep and reload idle FaceTime HD cameras in the background.

* Mon Dec 28 2026 Ludo Hirst - 1.2-6
- Remove early FaceTime HD loading from the boot image on first install.

* Sun Dec 27 2026 Ludo Hirst - 1.2-5
- License the tweaks under MIT and ship the license with each package.

* Sun Dec 27 2026 Ludo Hirst - 1.2-4
- Package the five source files directly and keep the Omarchy notice with Wi-Fi recovery.

* Sun Dec 27 2026 Ludo Hirst - 1.2-3
- Harden the NVMe and Wi-Fi services while preserving PCI and recovery access.

* Sun Dec 27 2026 Ludo Hirst - 1.2-2
- Retire development-only migrations. Keep existing local overrides and opt-outs.

* Sun Dec 27 2026 Ludo Hirst - 1.2-1
- Ship NVMe separately and retire the CLI and system preference templates.

* Sun Dec 27 2026 Ludo Hirst - 1.1-1
- Ship guarded RPM-owned services and a dracut drop-in. Fold four optional RPMs into the CLI.

* Sun Dec 27 2026 Ludo Hirst - 1.0-1
- Package the CLI and six independently selectable workarounds.
