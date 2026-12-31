"""Makes the wheel usable in games that ignore negative axis values.

Proton describes every axis as -32768 to 32767. City Car Driving 2.0 drops everything
below 0: it cannot steer left and gets half gas at most. The bridge creates a second,
virtual wheel whose axes start at 0, copies all input to it and hands the force
feedback back to the real wheel. It is a complete HID device, because Proton passes
those on unchanged when asked to.
"""
import errno
import fcntl
import os
import select
import signal
import subprocess
import time

from . import evdev, ff, pid, uhid

PRODUCT = 0x0100  # not used by any real Thrustmaster device
NAME = b"Thrustmaster T100 (bridge)"
EVIOCGRAB = evdev._iow(0x90, 4)
SYN_DROPPED = 3
REPEAT = 1  # seconds. A game that just started has to learn where the pedals are.
IGNORE, HIDRAW = "SDL_GAMECONTROLLER_IGNORE_DEVICES", "PROTON_ENABLE_HIDRAW"
AXES = (evdev.ABS_X, evdev.ABS_Y, evdev.ABS_RZ)
HATS = (evdev.ABS_HAT0X, evdev.ABS_HAT0Y)


def scale(info, value):
    """Translate an axis value into 0 to AXIS_MAX."""
    size = info["max"] - info["min"]
    return min(max(value - info["min"], 0), size) * uhid.AXIS_MAX // size


class RealWheel:
    """Where the forces of the game end up."""

    def __init__(self, dev):
        self.dev = dev

    def upload(self, effect):
        fcntl.ioctl(self.dev.fd, ff.EVIOCSFF, effect, True)
        return ff.effect_id(effect)

    def erase(self, effect_id):
        fcntl.ioctl(self.dev.fd, ff.EVIOCRMFF, effect_id)

    def write(self, code, value):
        os.write(self.dev.fd, evdev.EVENT.pack(0, 0, evdev.EV_FF, code, value))


class Bridge:
    def __init__(self, path, **options):
        self.real = evdev.Device(path, write=True)
        try:
            self.info = self.real.axes()
            self.values = {code: info["value"] for code, info in self.info.items()}
            self.pressed = self.real.pressed()
            keys = self.real.bits(evdev.EV_KEY)
            self.button_count = max(filter(None, map(evdev.button_number, keys)))
            types = pid.supported_types(self.real.bits(evdev.EV_FF, 16))
            self.virtual = uhid.Device(NAME, PRODUCT, uhid.descriptor(self.button_count, types), **options)
        except BaseException:
            self.real.close()
            raise
        self.forces = pid.Forces(RealWheel(self.real), types,
                                 lambda flags, index: self.virtual.send(bytes((pid.STATE, flags, index))))
        fcntl.ioctl(self.real.fd, EVIOCGRAB, 1)  # other programs would see every input twice
        self.send()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.real.close()  # this also stops the motor
        self.virtual.close()

    def send(self):
        self.virtual.send(uhid.input_report(
            [scale(self.info[code], self.values[code]) for code in AXES],
            [self.values.get(code, 0) for code in HATS],
            set(filter(None, map(evdev.button_number, self.pressed))), self.button_count))
        self.sent = time.monotonic()

    def take(self, events):
        """Update the state from the real wheel and pass on every complete change."""
        for kind, code, value in events:
            if kind == evdev.EV_ABS:
                self.values[code] = value
            elif kind == evdev.EV_KEY:
                (self.pressed.add if value else self.pressed.discard)(code)
            elif kind == evdev.EV_SYN and code == SYN_DROPPED:  # events were lost, read everything again
                self.real.drain()
                self.values = {code: info["value"] for code, info in self.real.axes().items()}
                self.pressed = self.real.pressed()
                self.send()
                return
            elif kind == evdev.EV_SYN:
                self.send()

    def step(self, timeout):
        """Pass on whatever happens within the timeout."""
        ready = select.select([self.real.fd, self.virtual.fd], [], [], timeout)[0]
        if self.real.fd in ready:
            self.take(self.real.read())
        if self.virtual.fd in ready:
            message = self.virtual.receive()
            if message == "closed":
                self.forces.reset()
            elif message:
                self.forces.report(message)
        if time.monotonic() - self.sent > REPEAT:
            self.send()


def environment(environ):
    """Hide the real wheel from the game and let Proton pass the virtual one through."""
    result = dict(environ)
    for name, product in ((IGNORE, evdev.PRODUCT), (HIDRAW, PRODUCT)):
        if name == IGNORE or environ.get(name) != "1":  # "1" means every device
            ours = f"0x{evdev.VENDOR:04x}/0x{product:04x}"
            result[name] = ",".join(filter(None, (environ.get(name), ours)))
    return result


def attach(path=None):
    """Bridge the given or the first wheel. Returns None if there is none."""
    wheels = [path] if path else evdev.find_wheels()
    try:
        return Bridge(wheels[0]) if wheels else None
    except OSError as error:
        if error.errno in (errno.ENODEV, errno.ENOENT) and error.filename != uhid.PATH:
            return None
        raise


def run(path, command=()):
    """Bridge the wheel while command runs, or until Ctrl+C without a command."""
    environ, usable = environment(os.environ), True
    try:
        bridge = attach(path)  # the wheel has to exist before the game looks for it
        print("Wheel bridged." if bridge else "No T100 found, waiting for it.", flush=True)
    except OSError as error:
        if not command:
            raise
        print(f"Starting without the bridge: {error}. Run ./bin/t100 doctor", flush=True)
        bridge, environ, usable = None, None, False
    process = subprocess.Popen(command, env=environ) if command else None
    if process:
        signal.signal(signal.SIGTERM, lambda *_: process.terminate())
    try:
        while process is None or process.poll() is None:
            if bridge is None:
                time.sleep(1)
                bridge = attach(path) if usable else None
                continue
            try:
                bridge.step(0.2)
            except OSError as error:
                if error.errno != errno.ENODEV:
                    raise
                print("The wheel was unplugged, waiting for it.", flush=True)
                bridge.__exit__()
                bridge = None
    finally:
        if bridge:
            bridge.__exit__()
        if process and process.poll() is None:
            process.wait()
    return process.returncode if process else 0
