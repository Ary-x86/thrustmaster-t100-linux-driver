"""Makes the wheel usable in games that ignore the negative half of an axis.

Proton describes every axis as -32768 to 32767. City Car Driving 2.0 only looks at
0 and up: it cannot steer left and has full gas at half the pedal. The bridge
creates a second, virtual wheel that only ever uses the upper half of its axes,
copies all input to it and hands the force feedback back to the real wheel.
"""
import errno
import fcntl
import os
import select
import signal
import subprocess
import time

from . import evdev, ff, virtual

PRODUCT = 0x0100  # not used by any real Thrustmaster device
NAME = b"Thrustmaster T100 (bridge)"
EVIOCGRAB = evdev._iow(0x90, 4)
SYN_DROPPED = 3
IGNORE = "SDL_GAMECONTROLLER_IGNORE_DEVICES"
HATS = (evdev.ABS_HAT0X, evdev.ABS_HAT0Y)


def upper_half(info):
    """Describe an axis so that its real range fills the upper half of the virtual one."""
    size = info["max"] - info["min"]
    return -size, size, info["value"] - info["min"]


class Bridge:
    def __init__(self, path):
        self.real = evdev.Device(path, write=True)
        try:
            self.axes = {code: info for code, info in self.real.axes().items() if code not in HATS}
            axes = {code: upper_half(info) for code, info in self.axes.items()}
            axes.update({hat: (-1, 1, 0) for hat in HATS})
            self.keys = self.real.bits(evdev.EV_KEY)
            self.effects = {}  # id on the virtual wheel -> id on the real one
            self.virtual = virtual.Wheel(axes, sorted(self.keys), sorted(self.real.bits(evdev.EV_FF, 16)),
                                         product=PRODUCT, name=NAME)
        except BaseException:
            self.real.close()
            raise
        fcntl.ioctl(self.real.fd, EVIOCGRAB, 1)  # other programs would see every input twice

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.real.close()  # this also stops the motor
        self.virtual.close()

    def translate(self, event):
        kind, code, value = event
        if kind == evdev.EV_ABS and code in self.axes:
            return kind, code, value - self.axes[code]["min"]
        return event

    def state(self):
        """Everything as it is now, for when events were lost."""
        pressed = self.real.pressed()
        events = [(evdev.EV_KEY, key, int(key in pressed)) for key in sorted(self.keys)]
        events += [(evdev.EV_ABS, code, info["value"]) for code, info in self.real.axes().items()]
        return events

    def upload(self, effect):
        effect = bytearray(effect)
        virtual_id = ff.effect_id(effect)
        ff.set_effect_id(effect, self.effects.get(virtual_id, -1))
        try:
            fcntl.ioctl(self.real.fd, ff.EVIOCSFF, effect, True)
        except OSError as error:
            return -error.errno
        self.effects[virtual_id] = ff.effect_id(effect)
        return 0

    def erase(self, virtual_id):
        real_id = self.effects.pop(virtual_id, None)
        if real_id is None:
            return 0
        try:
            fcntl.ioctl(self.real.fd, ff.EVIOCRMFF, real_id)
        except OSError as error:
            return -error.errno
        return 0

    def forward_force(self, request):
        if request["event"] in ("play", "stop"):
            code = self.effects.get(request["id"])
        else:
            code = request.get("code")  # gain, or None for uploads that are already done
        if code is not None:
            os.write(self.real.fd, evdev.EVENT.pack(0, 0, evdev.EV_FF, code, request["value"]))

    def step(self, timeout):
        """Pass on whatever happens within the timeout."""
        ready = select.select([self.real.fd, self.virtual.fd], [], [], timeout)[0]
        if self.virtual.fd in ready:
            for request in self.virtual.requests(0, self.upload, self.erase):
                self.forward_force(request)
        if self.real.fd in ready:
            events = self.real.read()
            if (evdev.EV_SYN, SYN_DROPPED, 0) in events:
                self.real.drain()
                events = self.state()
            packet = []
            for event in events:
                if event[0] in (evdev.EV_KEY, evdev.EV_ABS):
                    packet.append(self.translate(event))
                elif event[0] == evdev.EV_SYN and packet:
                    self.virtual.send(*packet)
                    packet = []
            if packet:
                self.virtual.send(*packet)


def environment(environ):
    """Hide the real wheel from the game, so that it only finds the virtual one."""
    result = dict(environ)
    ignored = f"0x{evdev.VENDOR:04x}/0x{evdev.PRODUCT:04x}"
    result[IGNORE] = ",".join(filter(None, (environ.get(IGNORE), ignored)))
    return result


def run(path, command=()):
    """Bridge the wheel while command runs, or until Ctrl+C without a command."""
    def attach():
        wheels = [path] if path else evdev.find_wheels()
        try:
            return Bridge(wheels[0]) if wheels else None
        except OSError as error:
            if error.errno in (errno.ENODEV, errno.ENOENT):
                return None
            raise

    bridge = attach()  # the wheel has to exist before the game looks for it
    print("Wheel bridged." if bridge else "No T100 found, waiting for it.", flush=True)
    process = subprocess.Popen(command, env=environment(os.environ)) if command else None
    if process:
        signal.signal(signal.SIGTERM, lambda *_: process.terminate())
    try:
        while process is None or process.poll() is None:
            if bridge is None:
                time.sleep(1)
                bridge = attach()
                continue
            try:
                bridge.step(0.5)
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
