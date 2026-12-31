#!/usr/bin/env bash
# Tests the force feedback module in throwaway virtual machines.
# Needs qemu, gcc, cpio, zstd and headers for the running kernel. No root.
# Usage: run.sh [main|friction|spring|stock]...
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
kver=${KVERSION:-$(uname -r)}
kernel=${KERNEL_IMAGE:-/usr/lib/modules/$kver/vmlinuz}
work=$(mktemp -d "${TMPDIR:-/tmp}/t100-vm.XXXXXX")
trap 'rm -rf "$work"' EXIT

mkdir -p "$work/build" "$work/root/modules" "$work/root/dev"
cp "$repo"/kernel/{hid-tmff.c,Kbuild,Makefile} "$work/build/"
make -s -C "$work/build" KVERSION="$kver" W=1

unpack() { # module file, target
	case $1 in
	*.zst) zstd -qdc "$1" >"$2" ;;
	*.xz) xz -dc "$1" >"$2" ;;
	*.gz) gzip -dc "$1" >"$2" ;;
	*) cp "$1" "$2" ;;
	esac
}

# Everything the emulated wheel needs, in load order
names=()
for wanted in usbhid evdev ff-memless dummy_hcd raw_gadget; do
	while read -r action file _; do
		[ "$action" = insmod ] || continue
		name=$(basename "$file")
		name=${name%%.ko*}
		[[ " ${names[*]-} " == *" $name "* ]] && continue
		unpack "$file" "$work/root/modules/$name.ko"
		names+=("$name")
	done < <(/usr/bin/modprobe -S "$kver" --show-depends "$wanted")
done
# The kernel's own module. DKMS moves it to its archive when ours is installed.
stock=$(find "/usr/lib/modules/$kver/kernel/drivers/hid" "/var/lib/dkms/thrustmaster-t100/original_module/$kver" \
	-name 'hid-tmff.ko*' ! -name '*.origin' 2>/dev/null | head -n 1)
[ -n "$stock" ] || { echo "The kernel's own hid-tmff module was not found." >&2; exit 1; }
unpack "$stock" "$work/root/modules/stock-hid-tmff.ko"
cp "$work/build/hid-tmff.ko" "$work/root/modules/"
cp "$repo/tests/data/t100-report-descriptor.bin" "$work/root/rdesc.bin"

list=$(printf '"%s",' "${names[@]}")
gcc -O1 -Wall -Wextra -static -pthread -DMODULES="$list" -o "$work/root/init" "$here/init.c"
(cd "$work/root" && find . | cpio -o -H newc --quiet) >"$work/initrd"

accel=()
[ -w /dev/kvm ] && accel=(-enable-kvm -cpu host)
scenarios=("$@")
[ $# -gt 0 ] || scenarios=(main friction spring stock)
for scenario in "${scenarios[@]}"; do
	timeout "${VM_TIMEOUT:-40}" qemu-system-x86_64 "${accel[@]}" -m 512 -smp 2 \
		-kernel "$kernel" -initrd "$work/initrd" -nographic -no-reboot \
		-append "console=ttyS0 loglevel=6 panic=-1 oops=panic t100test=$scenario" \
		</dev/null >"$work/$scenario.log" 2>&1 &
done
wait

status=0
for scenario in "${scenarios[@]}"; do
	log=$work/$scenario.log
	echo "== $scenario"
	tr -d '\r' <"$log" | grep -E '^(PASS|FAIL|RESULT|  level|.*thrustmaster .*(cannot|spring|limited))' || true
	if ! grep -q 'RESULT: .* 0 failed' "$log" ||
		grep -qE 'BUG:|WARNING:|Oops|Call Trace|general protection' "$log"; then
		echo "-- $scenario failed, last kernel messages:"
		tail -n 40 "$log"
		status=1
	fi
done
exit $status
