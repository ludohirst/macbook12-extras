fedora 45 rpms for the macbook10,1

enable the testing copr

sudo dnf install dnf5-plugins
sudo dnf copr enable ludohirst/macbook12-extras-testing

install whichever fixes you need

leifliddy's cs420x audio driver and wireplumber config
sudo dnf install akmod-macbook12-audio

eduroam fix for the BCM4350
sudo dnf install akmod-macbook12-wifi

disable d3cold on the apple ssd
sudo dnf install macbook12-nvme

reset wifi on suspend and resume
sudo dnf install macbook12-wifi-suspend

speed up wake from deep sleep by bringing the other cpus back online after resume
sudo dnf install macbook12-cpu-resume

rescan efi variables in the background after deep sleep (optional)
efi writes wait until the rescan finishes
sudo dnf install macbook12-efi-resume

keep facetime hd out of the initramfs and reload the idle camera in the background after deep sleep
the driver and firmware are needed separately
sudo dnf install macbook12-camera-config

the wifi akmod and camera config rebuild the initramfs on first install if needed

if you installed either akmod, wait for it to finish building before rebooting
