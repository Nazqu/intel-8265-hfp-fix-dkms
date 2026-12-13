# intel-8265-hfp-fix-dkms

DKMS kernel module patch for the **Intel Dual Band Wireless-AC 8265** Bluetooth controller (`8087:0a2b`) on Linux.

## Problem

On Linux, two-way Bluetooth headset audio (HFP/HSP) fails on Intel 8265 (`8087:0a2b`) adapters with silent speaker output and `Bluetooth: hci0: corrupted SCO packet` spam in `dmesg`:

1. **Broken Enhanced SCO setup:** The controller requires `HCI_QUIRK_BROKEN_ENHANCED_SETUP_SYNC_CONN`.
2. **Mismatched USB isochronous alternate setting:** Firmware reports `sco_mtu = 64`, causing `btusb` to pick `Alt=4` (`MxPS=33`) instead of `Alt=2` (`MxPS=17`, which aligns cleanly with 51-byte CVSD packets) and corrupting SCO frames.
3. **Link-type mismatch (`0x2c`):** Synchronous Connection Complete arrives as `ESCO_LINK` while the kernel tracks `SCO_LINK`, preventing `btusb` from counting active voice links.
4. **Stalled eSCO TX credits:** The controller omits `Number of Completed Packets` (`0x13`) events for eSCO handles, draining `hdev->sco_cnt` to `0` and stalling outgoing speaker audio.

All changes in this module are strictly scoped to USB ID `8087:0a2b`.

## Installation

### Arch Linux / CachyOS (via PKGBUILD)

~~~bash
git clone https://github.com/Nazqu/intel-8265-hfp-fix-dkms.git
cd intel-8265-hfp-fix-dkms
makepkg -si
sudo modprobe -r btusb && sudo modprobe btusb
~~~

### Other Distributions (Manual DKMS)

Ensure kernel headers, `dkms`, and `python3` are installed:

~~~bash
sudo cp -r . /usr/src/btusb-intel-8265-1.0.0
sudo dkms add -m btusb-intel-8265 -v 1.0.0
sudo dkms build -m btusb-intel-8265 -v 1.0.0
sudo dkms install -m btusb-intel-8265 -v 1.0.0
sudo modprobe -r btusb && sudo modprobe btusb
~~~

## WirePlumber Auto-Switching

To switch automatically between A2DP stereo and HFP calls when an app opens your microphone:

~~~bash
wpctl settings --save bluetooth.autoswitch-to-headset-profile true
~~~

