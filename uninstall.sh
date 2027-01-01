#!/usr/bin/env bash
# Removes everything install.sh added and restores the kernel's own driver.
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
if [ "$(id -u)" != 0 ]; then
	exec sudo -- "$repo/uninstall.sh"
fi

rm -fv /etc/udev/hwdb.d/61-thrustmaster-t100.hwdb
rm -fv /etc/udev/rules.d/70-thrustmaster-t100.rules
if [ -d /run/systemd/system ]; then
	systemctl stop 'thrustmaster-t100@*.service'
fi
rm -fv /etc/systemd/system/thrustmaster-t100@.service
if [ -d /run/systemd/system ]; then
	systemctl daemon-reload
fi
systemd-hwdb update
udevadm control --reload

had_module=0
for dir in /usr/src/thrustmaster-t100-*; do
	[ -f "$dir/dkms.conf" ] || continue
	had_module=1
	version=${dir##*/thrustmaster-t100-}
	if command -v dkms >/dev/null && dkms status "thrustmaster-t100/$version" | grep -q .; then
		dkms remove "thrustmaster-t100/$version" --all
	fi
	rm -fv "$dir"/{hid-tmff.c,Kbuild,Makefile,dkms.conf}
	rmdir "$dir"
done

if [ "$had_module" = 1 ] && [ -d /sys/module/hid_tmff ]; then
	modprobe -r hid_tmff
	modprobe hid_tmff
fi

echo "Removed. Replug the wheel to get the kernel's default dead zone back."
echo "Game profiles are separate: ./bin/t100 ccd remove"
