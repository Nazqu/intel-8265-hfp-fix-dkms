pkgname=btusb-intel-8265-dkms
pkgver=1.0.0
pkgrel=1
pkgdesc="DKMS btusb patch fixing two-way HFP/eSCO Bluetooth audio on Intel 8265 (8087:0a2b)"
arch=("x86_64")
license=("GPL-2.0-only")
depends=("dkms" "python")
source=("dkms.conf" "Makefile" "fetch-and-patch.py")
sha256sums=("SKIP" "SKIP" "SKIP")

package() {
  local dest="$pkgdir/usr/src/btusb-intel-8265-$pkgver"
  install -Dm644 dkms.conf "$dest/dkms.conf"
  install -Dm644 Makefile "$dest/Makefile"
  install -Dm755 fetch-and-patch.py "$dest/fetch-and-patch.py"
  cp -r "$startdir/upstream" "$dest/upstream"
}

