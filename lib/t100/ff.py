"""Force feedback effects, matching struct ff_effect in <linux/input.h>."""
import fcntl
import os
import struct

from . import evdev

FF_RUMBLE, FF_PERIODIC, FF_CONSTANT, FF_SPRING = 0x50, 0x51, 0x52, 0x53
FF_FRICTION, FF_DAMPER, FF_INERTIA, FF_RAMP = 0x54, 0x55, 0x56, 0x57
FF_SQUARE, FF_TRIANGLE, FF_SINE, FF_SAW_UP, FF_SAW_DOWN = 0x58, 0x59, 0x5A, 0x5B, 0x5C
FF_GAIN, FF_AUTOCENTER = 0x60, 0x61

NAMES = {FF_RUMBLE: "rumble", FF_PERIODIC: "periodic", FF_CONSTANT: "constant",
         FF_SPRING: "spring", FF_FRICTION: "friction", FF_DAMPER: "damper",
         FF_INERTIA: "inertia", FF_RAMP: "ramp", FF_SQUARE: "square",
         FF_TRIANGLE: "triangle", FF_SINE: "sine", FF_SAW_UP: "saw-up",
         FF_SAW_DOWN: "saw-down", FF_GAIN: "gain", FF_AUTOCENTER: "autocenter"}
CONDITIONS = (FF_SPRING, FF_FRICTION, FF_DAMPER, FF_INERTIA)

LEFT, RIGHT = 0x4000, 0xC000  # direction values used by the Linux input layer

HEAD = struct.Struct("HhHHHHH2x")  # type, id, direction, trigger, replay
SIZE = 48
EVIOCSFF = evdev._iow(0x80, SIZE)
EVIOCRMFF = evdev._iow(0x81, 4)


def _effect(kind, direction, length, body):
    return bytearray((HEAD.pack(kind, -1, direction, 0, 0, length, 0) + body).ljust(SIZE, b"\0"))


def constant(level, length=0, direction=LEFT):
    """level is -1.0 to 1.0, length in ms (0 = until stopped)."""
    return _effect(FF_CONSTANT, direction, length, struct.pack("h", round(level * 0x7FFF)))


def sine(level, period, length=0):
    return _effect(FF_PERIODIC, LEFT, length,
                   struct.pack("HHh", FF_SINE, period, round(level * 0x7FFF)))


def spring(strength, length=0):
    coeff = round(strength * 0x7FFF)
    return _effect(FF_SPRING, 0, length, struct.pack("HHhhHh", 0xFFFF, 0xFFFF, coeff, coeff, 0, 0))


def effect_id(raw):
    return HEAD.unpack_from(raw)[1]


def set_effect_id(raw, value):
    struct.pack_into("h", raw, 2, value)


def decode(raw):
    """Describe a raw ff_effect in a readable way."""
    kind, effect_id, direction, _, _, length, delay = HEAD.unpack_from(raw)
    info = {"type": NAMES.get(kind, hex(kind)), "id": effect_id, "direction": direction,
            "length": length, "delay": delay}
    if kind == FF_CONSTANT:
        info["level"] = struct.unpack_from("h", raw, 16)[0]
    elif kind == FF_PERIODIC:
        wave, period, magnitude, offset, phase = struct.unpack_from("HHhhH", raw, 16)
        info.update(wave=NAMES.get(wave, hex(wave)), period=period, magnitude=magnitude,
                    offset=offset, phase=phase)
    elif kind == FF_RAMP:
        info.update(zip(("start", "end"), struct.unpack_from("hh", raw, 16)))
    elif kind in CONDITIONS:
        names = ("right_saturation", "left_saturation", "right_coeff", "left_coeff", "deadband", "center")
        info.update(zip(names, struct.unpack_from("HHhhHh", raw, 16)))
    return info


class Player:
    """Plays effects on an open device and always cleans up after itself."""

    def __init__(self, dev):
        self.dev = dev
        self.ids = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.stop_all()

    def _write(self, code, value):
        os.write(self.dev.fd, evdev.EVENT.pack(0, 0, evdev.EV_FF, code, value))

    def play(self, effect):
        fcntl.ioctl(self.dev.fd, EVIOCSFF, effect, True)
        new_id = effect_id(effect)
        self.ids.append(new_id)
        self._write(new_id, 1)
        return new_id

    def stop(self, playing):
        self._write(playing, 0)
        fcntl.ioctl(self.dev.fd, EVIOCRMFF, playing)
        self.ids.remove(playing)

    def stop_all(self):
        for playing in list(self.ids):
            self.stop(playing)
