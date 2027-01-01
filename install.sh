#!/usr/bin/env bash
# Installs the system files for the Thrustmaster T100.
set -euo pipefail

usage() {
	cat <<'EOF'
Usage: ./install.sh [--experimental-ffb] [--dry-run]

  (no option)          keep the wheel awake, fix the steering dead zone and allow
                       the bridge that City Car Driving 2.0 needs (two small
                       udev files and a systemd service)
  --experimental-ffb   also build and install the extended force feedback
                       module with DKMS. Needs dkms and kernel headers.
  --dry-run            only show what would be done

Run ./uninstall.sh to undo everything.
EOF
}

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
version=$(sed -n 's/^PACKAGE_VERSION="\(.*\)"/\1/p' "$repo/kernel/dkms.conf")
source_dir=/usr/src/thrustmaster-t100-$version
ffb=0
dry=0

for arg in "$@"; do
	case $arg in
	--experimental-ffb) ffb=1 ;;
	--dry-run) dry=1 ;;
	-h | --help) usage; exit ;;
	*) usage >&2; exit 2 ;;
	esac
done

run() {
	echo "+ $*"
	[ "$dry" = 1 ] || "$@"
}

# Check everything that can fail before asking for a password.
if [ "$ffb" = 1 ]; then
	command -v dkms >/dev/null || {
		echo "dkms is missing. Install it first (Arch: pacman -S dkms linux-headers," \
			"Debian/Ubuntu: apt install dkms linux-headers-generic, Fedora: dnf install dkms kernel-devel)." >&2
		exit 1
	}
	[ -e "/lib/modules/$(uname -r)/build/Makefile" ] || {
		echo "Headers for kernel $(uname -r) are missing. Install them, and reboot if the kernel was just updated." >&2
		exit 1
	}
fi

if [ "$dry" = 0 ] && [ "$(id -u)" != 0 ]; then
	echo "Root is needed to write to /etc and install modules."
	exec sudo -- "$repo/install.sh" "$@"
fi

run install -Dm644 "$repo/udev/61-thrustmaster-t100.hwdb" /etc/udev/hwdb.d/61-thrustmaster-t100.hwdb
run install -Dm644 "$repo/udev/70-thrustmaster-t100.rules" /etc/udev/rules.d/70-thrustmaster-t100.rules
run install -Dm644 "$repo/systemd/thrustmaster-t100@.service" /etc/systemd/system/thrustmaster-t100@.service
if [ -d /run/systemd/system ]; then
	run systemctl daemon-reload
fi
run systemd-hwdb update
run udevadm control --reload
# Without the module there is no /dev/uhid to give access to.
run modprobe uhid

if [ "$ffb" = 1 ]; then
	if dkms status "thrustmaster-t100/$version" 2>/dev/null | grep -q .; then
		run dkms remove "thrustmaster-t100/$version" --all
	fi
	run install -d "$source_dir"
	run install -m644 "$repo/kernel/hid-tmff.c" "$repo/kernel/Kbuild" \
		"$repo/kernel/Makefile" "$repo/kernel/dkms.conf" "$source_dir/"
	run dkms install "thrustmaster-t100/$version"
	if [ -d /sys/module/hid_tmff ]; then
		run modprobe -r hid_tmff
	fi
	run modprobe hid_tmff
fi

run udevadm trigger --action=change --subsystem-match=input
run udevadm trigger --action=change --subsystem-match=misc --sysname-match=uhid

echo
if [ "$dry" = 1 ]; then
	echo "Dry run, nothing was changed."
else
	echo "Done. Check the result with: ./bin/t100 doctor"
fi
