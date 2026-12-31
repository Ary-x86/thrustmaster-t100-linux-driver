"""Minimal evdev access using only the standard library.

Only what the T100 needs is implemented: finding the wheel, reading axes and
buttons, and uploading force feedback effects.
"""
import array
import fcntl
import glob
import os
import select
import struct
import time

VENDOR = 0x044F
PRODUCT = 0xB65A  # The T100 identifies itself as an "F430 Force Feedback" wheel.

EV_SYN, EV_KEY, EV_ABS, EV_FF = 0x00, 0x01, 0x03, 0x15

ABS_X, ABS_Y, ABS_Z, ABS_RZ = 0x00, 0x01, 0x02, 0x05
ABS_HAT0X, ABS_HAT0Y = 0x10, 0x11
ABS_NAMES = {ABS_X: "X", ABS_Y: "Y", ABS_Z: "Z", ABS_RZ: "RZ",
             ABS_HAT0X: "HAT0X", ABS_HAT0Y: "HAT0Y"}

BTN_JOYSTICK = 0x120
BTN_TRIGGER_HAPPY1 = 0x2C0

EVENT = struct.Struct("llHHi")
ABSINFO = struct.Struct("6i")


def _ioc(direction, number, size):
    return (direction << 30) | (size << 16) | (ord("E") << 8) | number


def _ior(number, size):
    return _ioc(2, number, size)


def _iow(number, size):
    return _ioc(1, number, size)


def button_number(code):
    """Return the 1-based button number games show for a kernel key code."""
    if BTN_JOYSTICK <= code < BTN_JOYSTICK + 16:
        return code - BTN_JOYSTICK + 1
    if code >= BTN_TRIGGER_HAPPY1:
        return code - BTN_TRIGGER_HAPPY1 + 17
    return None


def find_wheels(vendor=VENDOR, product=PRODUCT, sysfs="/sys/class/input"):
    """Return /dev/input/eventN paths of every connected matching wheel."""
    found = []
    for path in glob.glob(os.path.join(sysfs, "event*")):
        try:
            with open(os.path.join(path, "device/id/vendor")) as f:
                vid = int(f.read(), 16)
            with open(os.path.join(path, "device/id/product")) as f:
                pid = int(f.read(), 16)
        except OSError:
            continue
        if (vid, pid) == (vendor, product):
            found.append("/dev/input/" + os.path.basename(path))
    return sorted(found, key=lambda p: int(p.rsplit("event", 1)[1]))


class Device:
    """An open evdev node."""

    def __init__(self, path, write=False):
        self.path = path
        self.fd = os.open(path, (os.O_RDWR if write else os.O_RDONLY) | os.O_NONBLOCK)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def fileno(self):
        return self.fd

    def close(self):
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def _read_ioctl(self, number, size):
        buf = array.array("B", bytes(size))
        fcntl.ioctl(self.fd, _ior(number, size), buf, True)
        return buf.tobytes()

    @property
    def name(self):
        return self._read_ioctl(0x06, 256).split(b"\0", 1)[0].decode(errors="replace")

    def bits(self, ev_type, size=96):
        """Return the set of supported codes for an event type."""
        raw = self._read_ioctl(0x20 + ev_type, size)
        return {i * 8 + b for i, byte in enumerate(raw) for b in range(8) if byte >> b & 1}

    def absinfo(self, axis):
        """Return value, min, max, fuzz, flat and resolution of an axis."""
        values = ABSINFO.unpack(self._read_ioctl(0x40 + axis, ABSINFO.size))
        return dict(zip(("value", "min", "max", "fuzz", "flat", "resolution"), values))

    def axes(self):
        return {axis: self.absinfo(axis) for axis in sorted(self.bits(EV_ABS, 8))}

    def pressed(self):
        raw = self._read_ioctl(0x18, 96)
        return {i * 8 + b for i, byte in enumerate(raw) for b in range(8) if byte >> b & 1}

    def read(self, timeout=0.0):
        """Return pending (type, code, value) events, waiting up to timeout seconds."""
        if not select.select([self.fd], [], [], timeout)[0]:
            return []
        try:
            data = os.read(self.fd, EVENT.size * 64)
        except BlockingIOError:
            return []
        return [ev[2:] for ev in EVENT.iter_unpack(data)]

    def drain(self):
        while self.read(0):
            pass

    def watch(self, seconds):
        """Yield events for a number of seconds."""
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            yield from self.read(min(left, 0.1))
