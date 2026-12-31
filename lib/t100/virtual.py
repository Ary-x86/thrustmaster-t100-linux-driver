"""A simulated T100. Shows what a game asks the wheel to do, without a motor."""
import array
import fcntl
import json
import os
import select
import struct
import time

from . import evdev, ff

NAME = b"Thrustmaster F430 Force Feedback"
AXES = {evdev.ABS_X: (-512, 511, 0), evdev.ABS_Y: (0, 255, 255), evdev.ABS_RZ: (0, 255, 255),
        evdev.ABS_HAT0X: (-1, 1, 0), evdev.ABS_HAT0Y: (-1, 1, 0)}
BUTTONS = [evdev.BTN_JOYSTICK + i for i in range(16)] + [evdev.BTN_TRIGGER_HAPPY1]

# What each driver offers to games
STOCK = (ff.FF_CONSTANT, ff.FF_GAIN)
EXTENDED = STOCK + (ff.FF_PERIODIC, ff.FF_SINE, ff.FF_SQUARE, ff.FF_TRIANGLE,
                    ff.FF_SAW_UP, ff.FF_SAW_DOWN, ff.FF_RUMBLE, ff.FF_SPRING)
EVERYTHING = EXTENDED + (ff.FF_DAMPER, ff.FF_FRICTION, ff.FF_INERTIA, ff.FF_RAMP)
DRIVERS = {"none": (), "stock": STOCK, "extended": EXTENDED, "everything": EVERYTHING}


def _io(direction, number, size=0):
    return (direction << 30) | (size << 16) | (ord("U") << 8) | number


UI_DEV_CREATE, UI_DEV_DESTROY = _io(0, 1), _io(0, 2)
UI_DEV_SETUP, UI_ABS_SETUP = _io(1, 3, 92), _io(1, 4, 28)
UI_SET_EVBIT, UI_SET_KEYBIT, UI_SET_ABSBIT, UI_SET_FFBIT = (_io(1, n, 4) for n in (100, 101, 103, 107))
UI_BEGIN_FF_UPLOAD, UI_END_FF_UPLOAD = _io(3, 200, 104), _io(1, 201, 104)
UI_BEGIN_FF_ERASE, UI_END_FF_ERASE = _io(3, 202, 12), _io(1, 203, 12)
EV_UINPUT, UI_FF_UPLOAD, UI_FF_ERASE = 0x0101, 1, 2
BUS_USB = 3


class Wheel:
    """A virtual wheel. axes is {code: (min, max, value)}."""

    def __init__(self, axes, buttons, effects, max_effects=16, product=evdev.PRODUCT, name=NAME):
        self.fd = os.open("/dev/uinput", os.O_RDWR | os.O_NONBLOCK)
        for kind in (evdev.EV_KEY, evdev.EV_ABS) + ((evdev.EV_FF,) if effects else ()):
            fcntl.ioctl(self.fd, UI_SET_EVBIT, kind)
        for button in buttons:
            fcntl.ioctl(self.fd, UI_SET_KEYBIT, button)
        for bit in effects:
            fcntl.ioctl(self.fd, UI_SET_FFBIT, bit)
        for axis, (low, high, value) in axes.items():
            fcntl.ioctl(self.fd, UI_SET_ABSBIT, axis)
            fcntl.ioctl(self.fd, UI_ABS_SETUP, struct.pack("H2x6i", axis, value, low, high, 0, 0, 0))
        setup = struct.pack("4H80sI", BUS_USB, evdev.VENDOR, product, 0x0110, name,
                            max_effects if effects else 0)
        fcntl.ioctl(self.fd, UI_DEV_SETUP, setup)
        fcntl.ioctl(self.fd, UI_DEV_CREATE)

    def close(self):
        fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        os.close(self.fd)

    def send(self, *events):
        """Send (type, code, value) events followed by a sync."""
        for event in events + ((evdev.EV_SYN, 0, 0),):
            os.write(self.fd, evdev.EVENT.pack(0, 0, *event))

    def requests(self, timeout, upload=lambda effect: 0, erase=lambda effect_id: 0):
        """Yield force feedback requests from the program using the wheel.

        upload(effect) and erase(id) may pass the request on. They return 0 or a
        negative error number for the program.
        """
        if not select.select([self.fd], [], [], timeout)[0]:
            return
        for _, _, kind, code, value in evdev.EVENT.iter_unpack(os.read(self.fd, evdev.EVENT.size * 64)):
            if kind == EV_UINPUT and code == UI_FF_UPLOAD:
                request = array.array("B", struct.pack("Ii", value, 0).ljust(104, b"\0"))
                fcntl.ioctl(self.fd, UI_BEGIN_FF_UPLOAD, request, True)
                effect = request.tobytes()[8:8 + ff.SIZE]
                request[4:8] = array.array("B", struct.pack("i", upload(effect)))
                fcntl.ioctl(self.fd, UI_END_FF_UPLOAD, request, True)
                yield {"event": "upload", **ff.decode(effect)}
            elif kind == EV_UINPUT and code == UI_FF_ERASE:
                request = array.array("B", struct.pack("IiI", value, 0, 0))
                fcntl.ioctl(self.fd, UI_BEGIN_FF_ERASE, request, True)
                effect_id = struct.unpack("IiI", request.tobytes())[2]
                request[4:8] = array.array("B", struct.pack("i", erase(effect_id)))
                fcntl.ioctl(self.fd, UI_END_FF_ERASE, request, True)
                yield {"event": "erase", "id": effect_id}
            elif kind == evdev.EV_FF and code in (ff.FF_GAIN, ff.FF_AUTOCENTER):
                yield {"event": ff.NAMES[code], "code": code, "value": value}
            elif kind == evdev.EV_FF:
                yield {"event": "play" if value else "stop", "id": code, "value": value}


def run(driver, log):
    wheel = Wheel(AXES, BUTTONS, DRIVERS[driver])
    start = time.monotonic()
    print(f"Simulated T100 ({driver} force feedback) is connected. Ctrl+C removes it.", flush=True)
    try:
        with open(log or os.devnull, "a") as out:
            while True:
                for request in wheel.requests(1):
                    line = json.dumps({"t": round(time.monotonic() - start, 3), **request})
                    print(line, flush=True)
                    out.write(line + "\n")
                    out.flush()
    except KeyboardInterrupt:
        print()
    finally:
        wheel.close()
    return 0
