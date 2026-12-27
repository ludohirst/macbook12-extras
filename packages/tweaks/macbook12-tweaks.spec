%global tools %{_libexecdir}/macbook12-tweaks
%global units %{_prefix}/lib/systemd/system

Name:           macbook12-tweaks
Version:        1.2
Release:        4%{?dist}
Summary:        Independent hardware fixes for MacBook10,1
# The original scripts have no declared license.
License:        LicenseRef-MacBook12-Tweaks
Source0:        macbook12-nvme
Source1:        macbook12-nvme.service
Source2:        macbook12-wifi-suspend
Source3:        macbook12-wifi-recovery.service
Source4:        90-facetimehd-late-load.conf
BuildArch:      noarch

%description
Independent NVMe, Wi-Fi resume and camera fixes for MacBook10,1.

%package -n macbook12-nvme
Summary:        Disable D3cold for the MacBook10,1 Apple SSD
Requires:       bash systemd

%description -n macbook12-nvme
Disable D3cold at boot only for the matching Apple SSD on MacBook10,1.

%package -n macbook12-camera-config
Summary:        Load FaceTime HD after switching root on MacBook10,1
Requires:       dracut

%description -n macbook12-camera-config
Omit the camera driver and its load request from newly generated boot images.
The driver and firmware are supplied separately.

%package -n macbook12-wifi-suspend
Summary:        Apple BCM4350 suspend and resume recovery
License:        LicenseRef-MacBook12-Tweaks AND MIT
Requires:       bash coreutils systemd

%description -n macbook12-wifi-suspend
Detach and rebind the MacBook10,1 Apple BCM4350 around suspend on supported
kernels. This package can be installed independently of the Wi-Fi akmod.

%prep
%setup -q -T -c
# Wi-Fi recovery adapts Omarchy PR 7333 (09fa041d) by Jared Ogden and
# contributors, building on Jake Pillai's PR 7180. Keep the upstream MIT notice.
cat > LICENSE.omarchy <<'MIT'
Copyright (c) David Heinemeier Hansson

Permission is hereby granted, free of charge, to any person obtaining
a copy of this software and associated documentation files (the
"Software"), to deal in the Software without restriction, including
without limitation the rights to use, copy, modify, merge, publish,
distribute, sublicense, and/or sell copies of the Software, and to
permit persons to whom the Software is furnished to do so, subject to
the following conditions:

The above copyright notice and this permission notice shall be
included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND
NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE
LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION
OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION
WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
MIT

%install
install -d %{buildroot}%{tools}
install -m 0755 %{SOURCE0} %{SOURCE2} %{buildroot}%{tools}/
install -Dm0644 %{SOURCE4} \
    %{buildroot}%{_prefix}/lib/dracut/dracut.conf.d/90-facetimehd-late-load.conf

# Static dependencies belong to the RPM and disappear with it.
units=%{buildroot}%{units}
install -d "$units/multi-user.target.wants" "$units/systemd-suspend.service.wants"
install -m 0644 %{SOURCE1} %{SOURCE3} "$units/"
ln -s ../macbook12-nvme.service "$units/multi-user.target.wants/"
ln -s ../macbook12-wifi-recovery.service "$units/systemd-suspend.service.wants/"

%check
for script in %{SOURCE0} %{SOURCE2} %{SOURCE4}; do
    bash -n "$script"
done

%preun -n macbook12-wifi-suspend
# A failed wake still needs the recovery helper. Never detach a device here.
if [ "$1" = 0 ] && [ -s /run/macbook12-wifi-suspend.device ]; then
    echo "Wi-Fi recovery pending. Reboot or run %{tools}/macbook12-wifi-suspend post before removal." >&2
    exit 1
fi

%files -n macbook12-nvme
%dir %{tools}
%{tools}/macbook12-nvme
%{units}/macbook12-nvme.service
%{units}/multi-user.target.wants/macbook12-nvme.service

%files -n macbook12-camera-config
%{_prefix}/lib/dracut/dracut.conf.d/90-facetimehd-late-load.conf

%files -n macbook12-wifi-suspend
%license LICENSE.omarchy
%dir %{tools}
%{tools}/macbook12-wifi-suspend
%{units}/macbook12-wifi-recovery.service
%dir %{units}/systemd-suspend.service.wants
%{units}/systemd-suspend.service.wants/macbook12-wifi-recovery.service

%changelog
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
